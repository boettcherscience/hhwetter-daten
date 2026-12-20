#!/usr/bin/env python3
"""
Aktuelle Wetterkarte für boettcher.science – Datenaufbereitung.

Quellen (alle frei, Deutscher Wetterdienst, opendata.dwd.de):
  * ICON-D2-RUC (stündlicher Lauf, 2,2 km): Niederschlagsraten nach Art,
    signifikantes Wetter (WW, u. a. Nebel), Gesamtbewölkung, 2-m-Temperatur
  * Radarkomposit RV (alle 5 Minuten): gemessene Niederschlagsmenge

Ergebnis (Ordner ./site):
  precip.png, clouds.png, fog.png  – Kartenebenen in Web-Mercator
  orte.json                        – Temperatur und Zustand ausgewählter Orte
  meta.json                        – Zeiten, Kartenausschnitt, Prüfwerte
"""
import datetime as dt
import io
import json
import math
import os
import re
import sys
import tarfile
import time
import urllib.request

import numpy as np

BASE = "https://opendata.dwd.de"
NWP = BASE + "/weather/nwp/v1/m/icon-d2-ruc/p/"
RADAR = BASE + "/weather/radar/composite/rv/composite_rv_LATEST.tar"
POI = BASE + "/weather/weather_reports/poi/{id}-BEOB.csv"

OUT = os.path.join(os.path.dirname(__file__), "..", "site")
HERE = os.path.dirname(__file__)

# Kartenausschnitt (ICON-D2-Gebiet), Web-Mercator
LON0, LON1 = -3.9, 20.3
LAT0, LAT1 = 43.3, 58.0
WIDTH = 2400

# Niederschlagsstufen in mm/h (Farbstufen) – angelehnt an die Legende von wetter3.de
STUFEN = [0.1, 0.5, 1, 2, 5, 10, 20, 50]
STARK = 10.0  # mm/h: ab hier „starker Niederschlag“ (WMO) -> Temperatur −1 K, solange > 0 °C

PALETTE = {
    "rain":     ["#b4e1fa", "#82c8f5", "#50aaf0", "#2882dc", "#1e5fbe", "#1e3c9b", "#5a28a0", "#a0147d"],
    "sleet":    ["#c8f0e6", "#a0e6d2", "#78dcbe", "#50c8a5", "#32b48c", "#1e9673", "#14785a", "#0a5a46"],
    "snow":     ["#f4f4ff", "#e2e2fb", "#cdcdf4", "#b4b4ea", "#9b9be0", "#8282d6", "#6c6cc8", "#5555b9"],
    "graupel":  ["#ffe0b4", "#ffc88c", "#ffb064", "#fa963c", "#f07d1e", "#dc640a", "#be5000", "#a03c00"],
    "freezing": ["#ffc8c8", "#ffa0a0", "#ff7878", "#f05050", "#dc2d2d", "#be1414", "#a00a0a", "#780000"],
    "hail":     ["#fff5a0", "#fff078", "#ffe650", "#ffdc28", "#ffd200", "#f0c000", "#e1ad00", "#d29b00"],
}
TYPEN = ["rain", "sleet", "snow", "graupel", "freezing", "hail"]  # aufsteigende Priorität
WORT = {"rain": "Regen", "sleet": "Schneeregen", "snow": "Schnee", "graupel": "Graupel",
        "freezing": "gefrierender Regen", "hail": "Hagel"}

# DWD-Stationen zur Prüfung der Modelltemperatur (Stationskennung, Name, Breite, Länge)
STATIONEN = [
    ("10147", "Hamburg-Fuhlsbüttel", 53.633, 9.988),
    ("10146", "Quickborn", 53.733, 9.877),
    ("10046", "Kiel-Holtenau", 54.378, 10.144),
    ("10156", "Lübeck-Blankensee", 53.803, 10.700),
    ("10020", "List auf Sylt", 55.011, 8.413),
    ("10042", "Schleswig", 54.529, 9.549),
    ("10131", "Cuxhaven", 53.871, 8.706),
    ("10161", "Boizenburg", 53.391, 10.689),
    ("10224", "Bremen", 53.045, 8.798),
    ("10338", "Hannover", 52.464, 9.679),
    ("10170", "Rostock-Warnemünde", 54.180, 12.081),
    ("10384", "Berlin-Tempelhof", 52.468, 13.402),
]

LOG = []


def log(*a):
    s = " ".join(str(x) for x in a)
    LOG.append(s)
    print(s, flush=True)


def get(url, tries=5):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "boettcher.science-wetterkarte/1.0 (+https://boettcher.science)"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 + 10 * i)
    raise RuntimeError(f"{url}: {last}")


def listing(url):
    from urllib.parse import unquote
    html = get(url).decode("utf-8", "replace")
    return [unquote(h) for h in re.findall(r'href="([^"?/][^"]*)"', html)]


def hexrgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


# --------------------------------------------------------------------------- Zielgitter
def merc(lat):
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


Y0, Y1 = merc(LAT0), merc(LAT1)
HEIGHT = int(round(WIDTH * (Y1 - Y0) / math.radians(LON1 - LON0)))
_lons = LON0 + (np.arange(WIDTH) + 0.5) / WIDTH * (LON1 - LON0)
_ys = Y1 - (np.arange(HEIGHT) + 0.5) / HEIGHT * (Y1 - Y0)
_lats = np.degrees(np.arctan(np.sinh(_ys)))
GLON, GLAT = np.meshgrid(_lons, _lats)


def xyz(lat, lon):
    la, lo = np.radians(lat), np.radians(lon)
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1)


# --------------------------------------------------------------------------- ICON-D2-RUC
def grib_values(raw):
    import eccodes
    gid = eccodes.codes_new_from_message(raw)
    try:
        vals = eccodes.codes_get_values(gid).astype("float32")
        if eccodes.codes_get(gid, "bitmapPresent"):
            vals[vals == eccodes.codes_get(gid, "missingValue")] = np.nan
    finally:
        eccodes.codes_release(gid)
    return vals


def run_dirs(var="T_2M"):
    runs = [h.rstrip("/") for h in listing(NWP + var + "/r/") if re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/", h)]
    return sorted(runs)


def lead_name(minutes):
    return "PT%03dH%02dM.grib2" % (minutes // 60, minutes % 60)


def nwp_file(var, run, minutes):
    return NWP + f"{var}/r/{run}/s/{lead_name(minutes)}"


def pick_run(now):
    """Neuester Lauf, für den die benötigten Felder zur aktuellen Zeit vorliegen."""
    for run in reversed(run_dirs()[-4:]):
        t0 = dt.datetime.strptime(run, "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc)
        mins = (now - t0).total_seconds() / 60
        if mins < 0:
            continue
        q = int(round(mins / 15.0)) * 15          # 15-min-Felder (Niederschlagsraten)
        h = max(60, int(round(mins / 60.0)) * 60)  # Stundenfelder (WW ab +1 h)
        need = [("WW", h), ("CLCT", h), ("T_2M", h), ("PRR_GSP", q)]
        try:
            for var, m in need:
                names = listing(NWP + f"{var}/r/{run}/s/")
                if lead_name(m) not in names:
                    raise FileNotFoundError(f"{var} {lead_name(m)}")
            return run, q, h
        except Exception as e:  # noqa: BLE001
            log("Lauf", run, "unvollständig:", e)
    raise RuntimeError("kein vollständiger ICON-D2-RUC-Lauf gefunden")


# --------------------------------------------------------------------------- Radar RV
def radar_rate():
    """Radarkomposit RV (Analyse, +0 min) als mm/h auf dem Zielgitter, dazu Zeitstempel."""
    import h5py
    from pyproj import Transformer

    raw = get(RADAR)
    tf = tarfile.open(fileobj=io.BytesIO(raw))
    member = next(m for m in tf.getmembers() if re.search(r"_000-hd5$", m.name))
    h5 = h5py.File(io.BytesIO(tf.extractfile(member).read()), "r")

    def attr(g, k, default=None):
        v = h5[g].attrs.get(k, default)
        return v.decode() if isinstance(v, bytes) else v

    where = "where"
    projdef = attr(where, "projdef")
    xsize, ysize = int(attr(where, "xsize")), int(attr(where, "ysize"))
    xscale, yscale = float(attr(where, "xscale")), float(attr(where, "yscale"))
    ul_lon, ul_lat = float(attr(where, "UL_lon")), float(attr(where, "UL_lat"))

    d = "dataset1/data1"
    what = d + "/what"
    gain = float(attr(what, "gain", 1.0))
    offset = float(attr(what, "offset", 0.0))
    nodata = attr(what, "nodata", None)
    undetect = attr(what, "undetect", None)
    quantity = (attr(what, "quantity", "") or attr("dataset1/what", "quantity", "") or "").upper()
    data = h5[d + "/data"][()].astype("float64")
    stamp = (attr("dataset1/what", "enddate") or attr("what", "date")) + (attr("dataset1/what", "endtime") or attr("what", "time"))

    val = data * gain + offset
    if nodata is not None:
        val[data == float(nodata)] = np.nan
    if undetect is not None:
        val[data == float(undetect)] = 0.0

    if quantity in ("ACRR", ""):
        rate = val * 12.0          # 5-min-Summe (mm) -> mm/h
    elif quantity == "RATE":
        rate = val
    elif quantity.startswith("DBZ"):
        rate = np.where(val > 5, (10 ** (val / 10) / 256.0) ** (1 / 1.42), 0.0)
    else:
        rate = val * 12.0
    log("Radar:", member.name, "Größe", quantity, "Gain", gain, "Raster", xsize, "x", ysize)

    tr = Transformer.from_crs("EPSG:4326", projdef, always_xy=True)
    x0, y0 = tr.transform(ul_lon, ul_lat)
    gx, gy = tr.transform(GLON, GLAT)
    col = np.floor((gx - x0) / xscale).astype(int)
    row = np.floor((y0 - gy) / yscale).astype(int)
    ok = (col >= 0) & (col < xsize) & (row >= 0) & (row < ysize)
    out = np.full(GLON.shape, np.nan, dtype="float32")
    out[ok] = rate[row[ok], col[ok]]
    t = dt.datetime.strptime(stamp[:12], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
    return out, t


# --------------------------------------------------------------------------- Bilder
def save_png(rgba, name):
    from PIL import Image
    Image.fromarray(rgba, "RGBA").save(os.path.join(OUT, name), optimize=False)


def stufe(r):
    return np.digitize(r, STUFEN) - 1  # -1 = unter 0,1 mm/h


# --------------------------------------------------------------------------- Stationen
def station_temp(sid):
    """Letzte gemessene 2-m-Temperatur einer DWD-Station (stündliche Meldung)."""
    rows = [r.split(";") for r in get(POI.format(id=sid)).decode("latin-1").splitlines() if r.strip()]
    col = None
    for r in rows[:4]:
        for i, c in enumerate(r):
            if c.strip().lower() in ("temperatur (2m)", "temperature (2m)", "dry_bulb_temperature_at_2_meter_above_ground"):
                col = i
    if col is None:
        return None, None
    for r in rows[3:]:
        if len(r) > col and re.match(r"\d{2}\.\d{2}\.\d{2}", r[0]):
            v = r[col].strip().replace(",", ".")
            try:
                t = dt.datetime.strptime(r[0] + " " + r[1], "%d.%m.%y %H:%M").replace(tzinfo=dt.timezone.utc)
                return float(v), t
            except ValueError:
                continue
    return None, None


# --------------------------------------------------------------------------- Hauptteil
def main():
    from scipy.spatial import cKDTree

    os.makedirs(OUT, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    run, q, h = pick_run(now)
    log("ICON-D2-RUC Lauf", run, "Raten +%d min, Stundenfelder +%d min" % (q, h))

    lat = grib_values(get(NWP + f"CLAT/r/{run}/s/PT000H00M.grib2"))
    lon = grib_values(get(NWP + f"CLON/r/{run}/s/PT000H00M.grib2"))
    tree = cKDTree(xyz(lat, lon))
    dist, idx = tree.query(xyz(GLAT, GLON).reshape(-1, 3), k=1, distance_upper_bound=4.0 / 6371.0)
    inside = np.isfinite(dist).reshape(GLAT.shape)
    idx = np.where(np.isfinite(dist), idx, 0).reshape(GLAT.shape)

    def field(var, minutes):
        return grib_values(get(nwp_file(var, run, minutes)))

    ww = field("WW", h)
    clct = field("CLCT", h)
    t2m = field("T_2M", h) - 273.15
    rates = {}
    for var in ("PRR_GSP", "PRS_GSP", "PRG_GSP", "PRH_GSP"):
        try:
            rates[var] = field(var, q) * 3600.0
        except Exception as e:  # noqa: BLE001
            log("fehlt:", var, e)
            rates[var] = np.zeros_like(t2m)
    total_m = sum(rates.values())

    G = lambda a: np.where(inside, a[idx], np.nan)  # noqa: E731 – Modellfeld auf Zielgitter
    WW, CL, T2, RR = G(ww), G(clct), G(t2m), G(total_m)
    FR = {k: G(v) for k, v in rates.items()}

    # Radar (gemessen); außerhalb des Radarverbunds Modellrate
    try:
        R, rtime = radar_rate()
    except Exception as e:  # noqa: BLE001
        log("Radar nicht verfügbar:", e)
        R, rtime = np.full(GLAT.shape, np.nan, "float32"), None
    rate = np.where(np.isfinite(R), R, RR)
    rate = np.where(np.isfinite(rate), rate, 0.0)
    # Glätten: runde Außenlinien statt Pixelkanten (σ ≈ 1,5 km)
    from scipy.ndimage import gaussian_filter
    SIG = 2.2
    rate = gaussian_filter(rate.astype("float32"), SIG)

    # Niederschlagsart: Modell-WW und Ratenanteile, sonst Temperatur
    w = np.nan_to_num(WW, nan=-1).astype(int)
    typ = np.zeros(GLAT.shape, dtype=np.int8)  # Index in TYPEN
    typ[T2 <= 2.0] = TYPEN.index("sleet")
    typ[T2 <= 0.5] = TYPEN.index("snow")
    with np.errstate(invalid="ignore", divide="ignore"):
        tot = np.where(RR > 0.02, RR, np.nan)
        snow_f = FR["PRS_GSP"] / tot
        grau_f = FR["PRG_GSP"] / tot
    m_precip = RR > 0.02
    typ[m_precip & (snow_f < 0.2)] = TYPEN.index("rain")
    typ[m_precip & (snow_f >= 0.2) & (snow_f < 0.8)] = TYPEN.index("sleet")
    typ[m_precip & (snow_f >= 0.8)] = TYPEN.index("snow")
    typ[np.isin(w, [68, 69, 83, 84])] = TYPEN.index("sleet")
    typ[np.isin(w, [71, 73, 75, 77, 85, 86])] = TYPEN.index("snow")
    typ[m_precip & (grau_f >= 0.5)] = TYPEN.index("graupel")
    typ[np.isin(w, [56, 57, 66, 67])] = TYPEN.index("freezing")
    typ[(FR["PRH_GSP"] > 0.05) | np.isin(w, [96, 99])] = TYPEN.index("hail")

    # Niederschlagsart glätten: je Art Anteil weichzeichnen, dann häufigste Art
    anteil = np.stack([gaussian_filter((typ == ti).astype("float32"), SIG * 2) for ti in range(len(TYPEN))])
    # gefährliche Arten (gefrierender Regen, Hagel) behalten Vorrang, wenn sie deutlich vorkommen
    anteil[TYPEN.index("freezing")] *= 2.0
    anteil[TYPEN.index("hail")] *= 2.0
    typ = np.argmax(anteil, axis=0).astype(np.int8)

    # --- Niederschlagsebene
    st = stufe(rate)
    rgba = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
    for ti, name in enumerate(TYPEN):
        for si, col in enumerate(PALETTE[name]):
            m = (typ == ti) & (st == si)
            if m.any():
                rgba[m, :3] = hexrgb(col)
                rgba[m, 3] = 225
    save_png(rgba, "precip.png")

    # --- Wolken: wolkenfrei durchsichtig, bis 40 % weiß, 40–80 % zunehmend grau, ab 80 % dunkelgrau
    cl = np.clip(gaussian_filter(np.nan_to_num(CL, nan=0.0), 1.2) / 100.0, 0, 1)
    grau = np.where(cl < 0.4, 248, np.where(cl < 0.8, 248 - (cl - 0.4) / 0.4 * 118, 95)).astype(np.uint8)
    rgba = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
    rgba[..., 0] = grau
    rgba[..., 1] = grau
    rgba[..., 2] = np.clip(grau.astype(int) + 4, 0, 255).astype(np.uint8)
    a = np.where(cl < 0.05, 0, np.where(cl < 0.8, 60 + cl * 170, 240))
    rgba[..., 3] = np.clip(a, 0, 240).astype(np.uint8)
    save_png(rgba, "clouds.png")

    # --- Nebel (gelb, Modell-WW 45/48)
    fog = gaussian_filter(np.isin(w, [45, 48]).astype("float32"), SIG * 1.5) >= 0.5
    rgba = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
    rgba[fog] = (255, 210, 0, 165)
    save_png(rgba, "fog.png")

    # --- Stationsprüfung der Modelltemperatur
    pruef = []
    for sid, name, la, lo in STATIONEN:
        try:
            obs, ot = station_temp(sid)
        except Exception as e:  # noqa: BLE001
            log("Station", sid, e)
            obs, ot = None, None
        _, k = tree.query(xyz(la, lo))
        mod = float(t2m[k])
        pruef.append({"id": sid, "name": name, "lat": la, "lon": lo,
                      "gemessen": obs, "zeit": ot.isoformat() if ot else None,
                      "modell": round(mod, 1), "diff": None if obs is None else round(mod - obs, 1)})
    diffs = [p["diff"] for p in pruef if p["diff"] is not None]
    bias = round(float(np.mean(diffs)), 2) if diffs else None
    mae = round(float(np.mean(np.abs(diffs))), 2) if diffs else None
    log("Temperaturprüfung: mittlere Abweichung", bias, "K, mittlerer Betrag", mae, "K,", len(diffs), "Stationen")

    # --- Orte
    orte_def = json.load(open(os.path.join(HERE, "orte.json"), encoding="utf-8"))
    orte = []
    for gruppe, liste in orte_def.items():
        for o in liste:
            name, la, lo = o[0], float(o[1]), float(o[2])
            prio = int(o[3]) if len(o) > 3 else 3
            _, k = tree.query(xyz(la, lo))
            t = float(t2m[k])
            # Radar/Rate am Ort (Gitterpunkt)
            j = int(np.clip(np.searchsorted(-_ys, -merc(la)), 0, HEIGHT - 1))
            i = int(np.clip((lo - LON0) / (LON1 - LON0) * WIDTH, 0, WIDTH - 1))
            r_here = float(rate[j, i])
            korr = False
            if r_here >= STARK and t > 0:
                t = max(t - 1.0, 0.0)
                korr = True
            wwk = int(ww[k]) if np.isfinite(ww[k]) else -1
            if wwk in (45, 48):
                zustand = "Nebel"
            elif r_here >= 0.1:
                zustand = WORT[TYPEN[int(typ[j, i])]]
            else:
                c = float(clct[k])
                zustand = "wolkenlos" if c < 10 else "heiter" if c < 40 else "wolkig" if c < 80 else "bedeckt"
            orte.append({"name": name, "gruppe": gruppe, "prio": prio, "lat": la, "lon": lo,
                         "temp": round(t, 1), "zustand": zustand, "niederschlag": round(r_here, 2),
                         "korrigiert": korr})
    json.dump(orte, open(os.path.join(OUT, "orte.json"), "w", encoding="utf-8"), ensure_ascii=False)

    run_t = dt.datetime.strptime(run, "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc)
    meta = {
        "erstellt": now.isoformat(timespec="seconds"),
        "modelllauf": run_t.isoformat(),
        "modellzeit_niederschlag": (run_t + dt.timedelta(minutes=q)).isoformat(),
        "modellzeit_stunde": (run_t + dt.timedelta(minutes=h)).isoformat(),
        "radarzeit": rtime.isoformat() if rtime else None,
        "bounds": [[LON0, LAT1], [LON1, LAT1], [LON1, LAT0], [LON0, LAT0]],
        "groesse": [WIDTH, HEIGHT],
        "stufen_mm_h": STUFEN,
        "palette": PALETTE,
        "pruefung": {"bias_K": bias, "mae_K": mae, "stationen": pruef},
        "log": LOG[-40:],
    }
    json.dump(meta, open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("fertig:", WIDTH, "x", HEIGHT)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        log("FEHLER:", repr(e))
        os.makedirs(OUT, exist_ok=True)
        json.dump({"fehler": repr(e), "log": LOG[-40:]}, open(os.path.join(OUT, "fehler.json"), "w"), ensure_ascii=False)
        sys.exit(1)
