#!/usr/bin/env python3
"""
Wetterkarte für boettcher.science – Datenaufbereitung mit Zeitleiste.

Quellen (frei, Deutscher Wetterdienst, opendata.dwd.de):
  * ICON-D2-RUC (stündlicher Lauf, 2,2 km, bis +27 h): Niederschlagsraten nach Art,
    signifikantes Wetter (WW, u. a. Nebel), Gesamtbewölkung, 2-m-Temperatur
  * Radarkomposit RV (alle 5 min): Messung (+0) und Radar-Nowcast bis +120 min

Ergebnis (Ordner ./site), je Zeitschritt k:
  precip_k.png, fog_k.png, clouds_k.png   Kartenebenen (Web-Mercator)
  orte.json                               Temperatur und Zustand je Ort und Zeitschritt
  meta.json                               Zeitschritte, Kartenausschnitt, Prüfwerte
"""
import datetime as dt
import io
import json
import math
import os
import shutil
import re
import sys
import tarfile
import time
import urllib.error
import urllib.request

import numpy as np

BASE = "https://opendata.dwd.de"
NWP = BASE + "/weather/nwp/v1/m/icon-d2-ruc/p/"
RADAR = BASE + "/weather/radar/composite/rv/composite_rv_LATEST.tar"
POI = BASE + "/weather/weather_reports/poi/{id}-BEOB.csv"

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "site")

# Kartenausschnitt (ICON-D2-Gebiet), Web-Mercator
LON0, LON1 = -3.9, 20.3
LAT0, LAT1 = 43.3, 58.0
WIDTH = 2400          # Niederschlag, Nebel
CLOUD_DIV = 2         # Wolken in halber Auflösung (weich genug, kleinere Dateien)

# Zeitschritte in Minuten ab jetzt
NAH = list(range(0, 121, 15))                                                # Minuten ab jetzt
VIERTEL_BIS = 2 * 60                                                         # Viertelstunden nur bis +2 h
SCHRITTE = [h * 60 for h in range(2, 13)] + [15 * 60, 18 * 60, 21 * 60, 24 * 60]  # ab +2 h volle Stunden
KONV_DBZ = 40.0                                                              # Modell-Reflektivität für kräftige Schauer/Gewitter

# Niederschlagsstufen (mm/h): gering, leicht, mäßig, stark, sehr stark, sintflutartig
CACHE_VERSION = 8   # erhöhen, wenn sich die Darstellung der Modell-Zeitschritte ändert
STUFEN = [0.06, 0.4, 1.9, 8.1, 35.8, 150]
STUFEN_NAMEN = ["gering", "leicht", "mäßig", "stark", "sehr stark", "sintflutartig"]
STARK = 10.0  # ab „stark“: Temperatur −1 K, solange sie über 0 °C liegt

PALETTE = {
    "rain":     ["#aaffff", "#53d2ff", "#33adff", "#1f4fc8", "#0e2a85", "#06124a"],   # 1–3 wie WetterOnline, 4–6 dunkel-, sehr dunkel-, tiefblau
    "sleet":    ["#d4e0f8", "#a9b3f0", "#9986e8", "#f2677e", "#e4285e", "#931674"],   # Mitte zwischen Regen und Schnee
    "snow":     ["#ffc2f0", "#ff94e0", "#ff5fd0", "#f22fb8", "#c9128f", "#8e0a66"],   # kräftiges Rosa
    "freezing": ["#ff9e9e", "#ff6b6b", "#f03e3e", "#d01f1f", "#a30f0f", "#6e0606"],   # rötlicher
    "hail":     ["#fff07a", "#ffe033", "#ffcc00", "#f0a800", "#cc8500", "#996100"],   # kräftiges Gelb bis Ocker
}
TYPEN = ["rain", "sleet", "snow", "freezing", "hail"]  # aufsteigende Priorität
WORT = {"rain": "Regen", "sleet": "Schneeregen", "snow": "Schnee",
        "freezing": "gefrierender Regen", "hail": "Hagel/Graupel"}

# Wetterzustandstexte: nachts "klar" statt "heiter"/"wolkenlos", Niederschlag mit Stärke,
# Schnee mit Sturmböen als Schneesturm (ab 65 km/h), starker Schneesturm (ab 80), Blizzard (ab 100)
STAERKE_WORT = {"rain": ("leichter Regen", "mäßiger Regen", "starker Regen"),
                "sleet": ("leichter Schneeregen", "mäßiger Schneeregen", "starker Schneeregen"),
                "snow": ("leichter Schneefall", "mäßiger Schneefall", "starker Schneefall"),
                "freezing": ("leichter gefrierender Regen", "gefrierender Regen", "starker gefrierender Regen"),
                "hail": ("Graupel", "Hagel/Graupel", "Hagel/Graupel")}
ZUSTAENDE = ["wolkenlos", "heiter", "wolkig", "bedeckt", "Nebel", "klar"] + \
    [w for t in TYPEN for w in STAERKE_WORT[t]] + ["Schneesturm", "starker Schneesturm", "Blizzard"]


def sonnenhoehe_grad(lat, lon, zeit):
    lat, lon = np.radians(np.asarray(lat, float)), np.radians(np.asarray(lon, float))
    dekl = np.radians(-23.44) * np.cos(2 * np.pi * (zeit.timetuple().tm_yday + 10) / 365)
    stw = np.radians(15 * (zeit.hour + zeit.minute / 60 - 12)) + lon
    return np.degrees(np.arcsin(np.sin(lat) * np.sin(dekl) + np.cos(lat) * np.cos(dekl) * np.cos(stw)))


def schnee_code(cm):
    """Schneehöhe (cm) für das Wetterraster: bis 150 cm direkt, darüber 150 + (cm - 150) / 5 (bis 670 cm)."""
    cm = np.clip(np.nan_to_num(np.asarray(cm, dtype=np.float64), nan=0.0), 0, 670)
    return np.where(cm <= 150, np.round(cm), 150 + np.round((cm - 150) / 5)).astype(np.uint8)


def zustand_index(typ, rate, wolken, nebel, boe_kmh, nacht):
    """Index in ZUSTAENDE (arrays oder Zahlen). typ: Index in TYPEN oder -1; rate mm/h; wolken %."""
    typ, rate, wolken = np.asarray(typ), np.asarray(rate, float), np.asarray(wolken, float)
    nebel, boe, nacht = np.asarray(nebel, bool), np.asarray(boe_kmh, float), np.asarray(nacht, bool)
    z = np.where(wolken < 10, 0, np.where(wolken < 40, 1, np.where(wolken < 80, 2, 3)))
    z = np.where(nacht & (z <= 1), 5, z)                                   # nachts klar
    schnee = typ == TYPEN.index("snow")
    grenzen = np.where(schnee, 0.5, 1.0), np.where(schnee, 2.0, 4.0)
    stufe = np.where(rate < grenzen[0], 0, np.where(rate < grenzen[1], 1, 2))
    nied = (rate >= 0.85 * STUFEN[0]) & (typ >= 0)          # ab da ist der Niederschlag auf der Karte gut sichtbar (weicher Rand)
    z = np.where(nied, 6 + 3 * np.clip(typ, 0, len(TYPEN) - 1) + stufe, z)
    basis = 6 + 3 * len(TYPEN)
    z = np.where(nied & schnee & (boe >= 65), basis, z)
    z = np.where(nied & schnee & (boe >= 80), basis + 1, z)
    z = np.where(nied & schnee & (boe >= 100), basis + 2, z)
    z = np.where(nebel & ~nied, 4, z)
    return z.astype(int)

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


GRIBCACHE = os.path.join(HERE, "..", "gribcache")
GRIB_NEU = [0]
_PARALLEL = [None]


def _parallel_schritt(n, valid):
    """Läuft im geforkten Kindprozess: Ergebnis samt neuen Logzeilen an den Hauptprozess zurückgeben."""
    a, g = len(LOG), GRIB_NEU[0]
    return _PARALLEL[0](n, valid), LOG[a:], GRIB_NEU[0] - g


def get(url, tries=5):
    """HTTP-Abruf. Modelldateien eines festen Laufs (…/r/<Lauf>/…) ändern sich nicht mehr: sie werden auf der
    Platte zwischengespeichert (Ordner gribcache, im Workflow über Läufe hinweg aufbewahrt)."""
    fest = "/r/" in url and url.endswith(".grib2") and "/icon-d2-ruc/" in url
    if fest:
        import hashlib
        pfad = os.path.join(GRIBCACHE, hashlib.sha1(url.encode()).hexdigest() + ".bin")
        if os.path.exists(pfad):
            with open(pfad, "rb") as fh:
                return fh.read()
        daten = _get(url, tries)
        try:
            os.makedirs(GRIBCACHE, exist_ok=True)
            tmp = f"{pfad}.{os.getpid()}.tmp"           # eindeutig je Prozess (parallele Zeitschritte)
            with open(tmp, "wb") as fh:
                fh.write(daten)
            os.replace(tmp, pfad)
            GRIB_NEU[0] += 1
        except OSError:
            pass
        return daten
    return _get(url, tries)


def gribcache_aufraeumen(stunden=5):
    """Dateien älter als `stunden` löschen (ältere Modellläufe)."""
    try:
        grenze = time.time() - stunden * 3600
        for n in os.listdir(GRIBCACHE):
            p = os.path.join(GRIBCACHE, n)
            if os.path.getmtime(p) < grenze:
                os.remove(p)
    except OSError:
        pass


def _get(url, tries=5):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "boettcher.science-wetterkarte/1.0 (+https://boettcher.science)"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise
            last = e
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


def merc(lat):
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def gitter(width):
    y0, y1 = merc(LAT0), merc(LAT1)
    height = int(round(width * (y1 - y0) / math.radians(LON1 - LON0)))
    lons = LON0 + (np.arange(width) + 0.5) / width * (LON1 - LON0)
    ys = y1 - (np.arange(height) + 0.5) / height * (y1 - y0)
    lats = np.degrees(np.arctan(np.sinh(ys)))
    glon, glat = np.meshgrid(lons, lats)
    return glon, glat, ys


GLON, GLAT, _ys = gitter(WIDTH)
HEIGHT = GLAT.shape[0]

# Hochaufgelöster Niederschlag für ganz Deutschland (Radar HX 250 m): Ausschnitt des D2-Gitters,
# 3-fach verfeinert (≈ 220 m je Pixel), Schwellen nach Interpolation im Log-Raum
HH_BOX = (5.4, 15.6, 47.0, 55.4)   # lon0, lon1, lat0, lat1
HH_FAKTOR = 3


def hh_ausschnitt():
    dx = (LON1 - LON0) / WIDTH
    y0, y1 = merc(LAT0), merc(LAT1)
    dy = (y1 - y0) / HEIGHT
    i0 = int(math.floor((HH_BOX[0] - LON0) / dx))
    i1 = int(math.ceil((HH_BOX[1] - LON0) / dx))
    j0 = int(math.floor((y1 - merc(HH_BOX[3])) / dy))
    j1 = int(math.ceil((y1 - merc(HH_BOX[2])) / dy))
    lon_l, lon_r = LON0 + i0 * dx, LON0 + i1 * dx
    lat_o = math.degrees(math.atan(math.sinh(y1 - j0 * dy)))
    lat_u = math.degrees(math.atan(math.sinh(y1 - j1 * dy)))
    return (j0, j1, i0, i1), [[lon_l, lat_o], [lon_r, lat_o], [lon_r, lat_u], [lon_l, lat_u]]


HH_SL, HH_BOUNDS = hh_ausschnitt()


def d2_rampe(lon, lat, km=60.0):
    """Überblendgewicht zwischen Mitteleuropa- (D2-Rechteck) und Europabild: 0 am Rand des D2-Rechtecks und
    außerhalb, 1 ab `km` nach innen (weich). Mitteleuropa-Ebenen x w, Europa-Ebenen x (1 - w): keine Kante,
    keine doppelte Deckung."""
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    dx = np.minimum(lon - LON0, LON1 - lon) * 111.32 * np.cos(np.radians(lat))
    dy = np.minimum(lat - LAT0, LAT1 - lat) * 111.32
    x = np.clip(np.minimum(dx, dy) / km, 0, 1)
    return (x * x * (3 - 2 * x)).astype("float32")
CLON_, CLAT_, _ = gitter(WIDTH // CLOUD_DIV)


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


def lead_name(minutes):
    return "PT%03dH%02dM.grib2" % (minutes // 60, minutes % 60)


def pick_run(now):
    runs = sorted(h.rstrip("/") for h in listing(NWP + "T_2M/r/") if re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/", h))
    for run in reversed(runs[-4:]):
        t0 = dt.datetime.strptime(run, "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc)
        mins = (now - t0).total_seconds() / 60
        if mins < 0:
            continue
        h = max(60, int(math.floor(mins / 60.0 + 0.5)) * 60)
        try:
            for var in ("WW", "CLCT", "T_2M", "PRR_GSP"):
                if lead_name(h) not in listing(NWP + f"{var}/r/{run}/s/"):
                    raise FileNotFoundError(f"{var} {lead_name(h)}")
            return run, t0
        except Exception as e:  # noqa: BLE001
            log("Lauf", run, "unvollständig:", e)
    raise RuntimeError("kein vollständiger ICON-D2-RUC-Lauf gefunden")


# --------------------------------------------------------------------------- Radar RV
class Radar:
    """Radarkomposit RV: +0 (Messung) und Nowcast bis +120 min, als mm/h auf dem Zielgitter."""

    def __init__(self):
        raw = get(RADAR)
        self.tf = tarfile.open(fileobj=io.BytesIO(raw))
        self.members = {}
        for m in self.tf.getmembers():
            mm = re.search(r"_(\d{4})_(\d{3})-hd5$", m.name)
            if mm:
                self.members[int(mm.group(2))] = m
        self.cache = {}
        self.zeit = None
        self.map = None

    @staticmethod
    def _attr(h5, g, k, default=None):
        v = h5[g].attrs.get(k, default)
        return v.decode() if isinstance(v, bytes) else v

    def _prepare(self, h5):
        from pyproj import Transformer
        a = lambda k: self._attr(h5, "where", k)  # noqa: E731
        projdef = a("projdef")
        xsize, ysize = int(a("xsize")), int(a("ysize"))
        xscale, yscale = float(a("xscale")), float(a("yscale"))
        tr = Transformer.from_crs("EPSG:4326", projdef, always_xy=True)
        x0, y0 = tr.transform(float(a("UL_lon")), float(a("UL_lat")))
        gx, gy = tr.transform(GLON, GLAT)
        col = np.floor((gx - x0) / xscale).astype(int)
        row = np.floor((y0 - gy) / yscale).astype(int)
        ok = (col >= 0) & (col < xsize) & (row >= 0) & (row < ysize)
        self.map = (row, col, ok)

    def punkte(self, minutes, lats, lons):
        """Rate (mm/h) an einzelnen Orten, ohne das ganze Gitter zu berechnen."""
        import h5py
        from pyproj import Transformer
        if minutes not in self.members:
            return None
        h5 = h5py.File(io.BytesIO(self.tf.extractfile(self.members[minutes]).read()), "r")
        A = lambda g, k, d=None: self._attr(h5, g, k, d)  # noqa: E731
        tr = Transformer.from_crs("EPSG:4326", A("where", "projdef"), always_xy=True)
        x0, y0 = tr.transform(float(A("where", "UL_lon")), float(A("where", "UL_lat")))
        x, y = tr.transform(np.asarray(lons), np.asarray(lats))
        col = np.floor((x - x0) / float(A("where", "xscale"))).astype(int)
        row = np.floor((y0 - y) / float(A("where", "yscale"))).astype(int)
        what = "dataset1/data1/what"
        data = h5["dataset1/data1/data"][()].astype("float64")
        val = data * float(A(what, "gain", 1.0)) + float(A(what, "offset", 0.0))
        nod, und = A(what, "nodata"), A(what, "undetect")
        if nod is not None:
            val[data == float(nod)] = np.nan
        if und is not None:
            val[data == float(und)] = 0.0
        val = val if (A(what, "quantity", "") or "").upper() == "RATE" else val * 12.0
        out = np.full(len(col), np.nan)
        ok = (row >= 0) & (row < val.shape[0]) & (col >= 0) & (col < val.shape[1])
        for i in np.where(ok)[0]:  # 3×3-Umgebung (≈ 3 km), Maximum
            out[i] = np.nanmax(val[max(0, row[i] - 1):row[i] + 2, max(0, col[i] - 1):col[i] + 2])
        return out

    def rate(self, minutes):
        import h5py
        if minutes not in self.members:
            return None
        if minutes in self.cache:
            return self.cache[minutes]
        h5 = h5py.File(io.BytesIO(self.tf.extractfile(self.members[minutes]).read()), "r")
        A = lambda g, k, d=None: self._attr(h5, g, k, d)  # noqa: E731
        if self.map is None:
            self._prepare(h5)
        if minutes == 0:
            stamp = (A("dataset1/what", "enddate") or A("what", "date")) + (A("dataset1/what", "endtime") or A("what", "time"))
            self.zeit = dt.datetime.strptime(stamp[:12], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
        what = "dataset1/data1/what"
        gain, offset = float(A(what, "gain", 1.0)), float(A(what, "offset", 0.0))
        nodata, undetect = A(what, "nodata"), A(what, "undetect")
        quantity = (A(what, "quantity", "") or "").upper()
        data = h5["dataset1/data1/data"][()].astype("float64")
        val = data * gain + offset
        if nodata is not None:
            val[data == float(nodata)] = np.nan
        if undetect is not None:
            val[data == float(undetect)] = 0.0
        r = val if quantity == "RATE" else val * 12.0
        row, col, ok = self.map
        out = np.full(GLON.shape, np.nan, dtype="float32")
        out[ok] = r[row[ok], col[ok]]
        self.cache[minutes] = out
        return out


# --------------------------------------------------------------------------- HX (250 m)
HX_URL = "https://opendata.dwd.de/weather/radar/composite/hx/composite_hx_LATEST-hd5"


def hx_regenrate_fein(shape):
    """Aktueller Reflektivitätskomposit HX (250 m, 5 min) auf das feine Hamburg-Gitter,
    bilinear in dBZ interpoliert und mit Marshall-Palmer (Z = 200·R^1,6) in mm/h umgerechnet.
    Rückgabe: (Rate mm/h mit NaN außerhalb der Abdeckung, Zeitpunkt UTC)."""
    import h5py
    from pyproj import Transformer
    from scipy.ndimage import gaussian_filter, map_coordinates
    h5 = h5py.File(io.BytesIO(get(HX_URL)), "r")
    att = lambda g, k, d=None: (lambda v: v.decode() if isinstance(v, bytes) else v)(h5[g].attrs.get(k, d))  # noqa: E731
    w = "where"
    tr = Transformer.from_crs("EPSG:4326", att(w, "projdef"), always_xy=True)
    x0, y0 = tr.transform(float(att(w, "UL_lon")), float(att(w, "UL_lat")))
    xs, ys = float(att(w, "xscale")), float(att(w, "yscale"))
    what = "dataset1/data1/what"
    raw = h5["dataset1/data1/data"][()]
    dbz = raw.astype("float32") * float(att(what, "gain")) + float(att(what, "offset"))
    nodata = raw == int(att(what, "nodata"))
    dbz[raw == int(att(what, "undetect"))] = -32.0
    dbz[nodata] = -32.0
    stamp = (att("dataset1/what", "enddate") or att("what", "date")) + (att("dataset1/what", "endtime") or att("what", "time"))
    zeit = dt.datetime.strptime(stamp[:12], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
    # Zielgitter (Pixelmitten) im Hamburg-Ausschnitt, Web-Mercator-regelmäßig
    (lon_l, lat_o), (lon_r, _), (_, lat_u), _ = HH_BOUNDS
    hy, hx = shape
    lons = lon_l + (np.arange(hx) + 0.5) / hx * (lon_r - lon_l)
    yo, yu = merc(lat_o), merc(lat_u)
    lats = np.degrees(np.arctan(np.sinh(yo - (np.arange(hy) + 0.5) / hy * (yo - yu))))
    LO, LA = np.meshgrid(lons, lats)
    X, Y = tr.transform(LO, LA)
    col = (X - x0) / xs - 0.5
    row = (y0 - Y) / ys - 0.5
    # nur den benötigten Teil des Komposits glätten und abtasten
    r0, r1 = int(max(0, np.floor(row.min()) - 3)), int(min(dbz.shape[0], np.ceil(row.max()) + 4))
    c0, c1 = int(max(0, np.floor(col.min()) - 3)), int(min(dbz.shape[1], np.ceil(col.max()) + 4))
    teil = gaussian_filter(dbz[r0:r1, c0:c1], 0.6)
    fein_dbz = map_coordinates(teil, [row - r0, col - c0], order=1, mode="nearest").astype("float32")
    fehlt = map_coordinates(nodata[r0:r1, c0:c1].astype("float32"), [row - r0, col - c0], order=0, mode="constant", cval=1.0) > 0.5
    rate = np.where(fein_dbz > 0.0, (10.0 ** (fein_dbz / 10.0) / 200.0) ** (1 / 1.6), 0.0).astype("float32")
    rate[fehlt] = np.nan
    return rate, zeit


HYMEC_URL = "https://opendata.dwd.de/weather/radar/composite/hymecng/composite_HymecNG_LATEST_000-hd5"


def hymec_klassen():
    """Radar-Hydrometeorklassifikation HYMEC (1 km) auf dem D2-Zielgitter (nächster Nachbar).
    Klassen laut Legende: 0 kein Niederschlag, 1 nicht klassifiziert, 2 Niesel, 3 Regen,
    4 gefr. Niesel, 5 gefr. Regen, 6 Schneeregen, 7 Schnee, 8 Graupel, 9 Hagel, 10 großer Hagel."""
    import h5py
    from pyproj import Transformer
    h5 = h5py.File(io.BytesIO(get(HYMEC_URL)), "r")
    att = lambda g, k, d=None: (lambda v: v.decode() if isinstance(v, bytes) else v)(h5[g].attrs.get(k, d))  # noqa: E731
    tr = Transformer.from_crs("EPSG:4326", att("where", "projdef"), always_xy=True)
    x0, y0 = tr.transform(float(att("where", "UL_lon")), float(att("where", "UL_lat")))
    xs, ys = float(att("where", "xscale")), float(att("where", "yscale"))
    data = h5["dataset1/data1/data"][()]
    gx, gy = tr.transform(GLON, GLAT)
    col = np.floor((gx - x0) / xs).astype(int)
    row = np.floor((y0 - gy) / ys).astype(int)
    ok = (col >= 0) & (col < data.shape[1]) & (row >= 0) & (row < data.shape[0])
    out = np.full(GLON.shape, 255, dtype=np.uint8)
    out[ok] = data[row[ok], col[ok]]
    return out


# --------------------------------------------------------------------------- Sturmböen
BOE_MIN = 50.0  # km/h (Windsymbole: die Karte zeigt davon nur die stärksten ohne Überlappung)


def boeen_punkte(lat, lon, gust_kmh, u, v, abstand, behalten=None):
    """Pfeilpunkte für Böen >= 75 km/h: je Rasterzelle (abstand°) die stärkste Böe.
    Rückgabe: [[lon, lat, böe_kmh, richtung_grad_wohin], ...]"""
    m = np.isfinite(gust_kmh) & (gust_kmh >= BOE_MIN)
    if not m.any():
        return []
    la, lo, g, uu, vv = lat[m], lon[m], gust_kmh[m], u[m], v[m]
    order = np.argsort(-g)
    la, lo, g, uu, vv = la[order], lo[order], g[order], uu[order], vv[order]
    cell = np.stack([np.floor(la / abstand), np.floor(lo / (abstand * 1.6))], axis=1)
    _, first = np.unique(cell, axis=0, return_index=True)
    out = []
    for i in first:
        if behalten and not behalten(float(la[i]), float(lo[i])):
            continue
        richtung = (math.degrees(math.atan2(float(uu[i]), float(vv[i]))) + 360) % 360
        out.append([round(float(lo[i]), 3), round(float(la[i]), 3), int(round(float(g[i]))), int(round(richtung))])
    return out


# --------------------------------------------------------------------------- Ausgabe
_ZUG = None


def zugbahn_grad():
    """Zugbahn aus dem Satelliten (satfluss.npz bzw. sat_roh/satfluss.npz) als Verschiebung in Grad je 30 min
    auf dem D2-Gitter (dlon, dlat); ohne Daten 0."""
    global _ZUG
    if _ZUG is not None:
        return _ZUG
    _ZUG = (np.zeros(GLAT.shape, np.float32), np.zeros(GLAT.shape, np.float32))
    try:
        import cv2
        for f in (os.path.join(HERE, "..", "sat_roh", "satfluss.npz"), os.path.join(HERE, "..", "satfluss.npz")):
            if os.path.exists(f):
                Z = np.load(f)
                break
        else:
            return _ZUG
        flr, (EL0, EL1, EB0, EB1), (ew, eh) = Z["fl"], Z["box"], Z["wh"]
        fh, fw = flr.shape[:2]
        mer = lambda la: np.log(np.tan(np.pi / 4 + np.radians(la) / 2))  # noqa: E731
        ex = ((GLON - EL0) / (EL1 - EL0) * fw).astype(np.float32)
        ey = ((mer(EB1) - mer(GLAT)) / (mer(EB1) - mer(EB0)) * fh).astype(np.float32)
        fx = cv2.remap(np.ascontiguousarray(flr[..., 0]), ex, ey, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        fy = cv2.remap(np.ascontiguousarray(flr[..., 1]), ex, ey, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        dlo = fx * (EL1 - EL0) / ew
        dla = -np.degrees(fy * (mer(EB1) - mer(EB0)) / eh) * np.cos(np.radians(GLAT))
        _ZUG = (dlo.astype(np.float32), dla.astype(np.float32))
        log("Zugbahn für das Prognosemuster:", f"{float(np.hypot(dlo, dla).mean()) * 111 * 2:.0f} km/h im Mittel")
    except Exception as e:  # noqa: BLE001
        log("Zugbahn nicht verfügbar:", repr(e))
    return _ZUG


def hh_niederschlag(rate_roh, anteil, fein_rate=None, w_radar=None):
    """Feiner Niederschlag im Hamburg-Ausschnitt: Rate im Log-Raum leicht geglättet,
    kubisch auf 6-fache Auflösung interpoliert, dann scharf in die Farbstufen geschnitten.
    Die Niederschlagsart wird aus den (linear interpolierten) Typ-Anteilen bestimmt."""
    from scipy.ndimage import gaussian_filter, zoom
    j0, j1, i0, i1 = HH_SL
    rand = 4  # Randpixel gegen Randeffekte der Filter
    ja, jb = max(0, j0 - rand), min(rate_roh.shape[0], j1 + rand)
    ia, ib = max(0, i0 - rand), min(rate_roh.shape[1], i1 + rand)
    lr = np.log(rate_roh[ja:jb, ia:ib].astype("float32") + 0.01)
    lr = gaussian_filter(lr, 0.8)
    fein = zoom(lr, HH_FAKTOR, order=3, mode="nearest", grid_mode=True)
    an = np.stack([zoom(a[ja:jb, ia:ib], HH_FAKTOR, order=1, mode="nearest", grid_mode=True) for a in anteil])
    oy, ox = (j0 - ja) * HH_FAKTOR, (i0 - ia) * HH_FAKTOR
    hy, hx = (j1 - j0) * HH_FAKTOR, (i1 - i0) * HH_FAKTOR
    fein = fein[oy:oy + hy, ox:ox + hx]
    if fein_rate is not None and fein_rate.shape == fein.shape:
        # gemessene 250-m-Reflektivität, wo vorhanden; sonst die interpolierte Rate. Gewichtet mit der
        # Radar-Abdeckung (wie im groben Bild), damit am Radarrand kein harter Übergang zum Modell entsteht
        lf = np.log(np.nan_to_num(fein_rate) + 0.01)
        if w_radar is not None:
            wf = zoom(np.asarray(w_radar, np.float32)[ja:jb, ia:ib], HH_FAKTOR, order=1, mode="nearest", grid_mode=True)[oy:oy + hy, ox:ox + hx]
            wf = np.where(np.isfinite(fein_rate), np.clip(wf, 0, 1), 0)
            fein = wf * lf + (1 - wf) * fein
        else:
            fein = np.where(np.isfinite(fein_rate), lf, fein)
        # Pixelecken der 250-m-Messung runden (folgt den Formen, ca. 120 m)
        fein = gaussian_filter(fein, 1.0)
    typ = np.argmax(an[:, oy:oy + hy, ox:ox + hx], axis=0)
    st = np.digitize(fein, np.log(np.asarray(STUFEN, dtype="float32") + 0.01)) - 1
    lut = np.zeros((len(TYPEN) * len(STUFEN) + 1, 4), dtype=np.uint8)
    for ti, name in enumerate(TYPEN):
        for si, c in enumerate(PALETTE[name]):
            lut[ti * len(STUFEN) + si] = (*hexrgb(c), 235)
    code = np.where(st >= 0, typ * len(STUFEN) + np.clip(st, 0, len(STUFEN) - 1), len(lut) - 1)
    return lut[code]


def niederschlag_rgba(rate, typ, gewicht=None, up=2.0, formtreu=False):
    """Niederschlagsbild feiner gerechnet: Rate kubisch hochgerechnet und leicht geglättet, Art mitgeführt,
    äußerer Rand weich auslaufend. So verschwinden die Pixeltreppen an den Farbgrenzen.
    formtreu=True (V28): jede Stufe einzeln fein hochgerechnet und nur die Pixelecken gerundet –
    die Kanten folgen exakt den Formen der Stufen."""
    import cv2
    r = np.nan_to_num(np.asarray(rate, np.float32), nan=0.0)
    H, W = r.shape
    Wn, Hn = int(round(W * up)), int(round(H * up))
    if formtreu:
        c = np.digitize(r, STUFEN) - 1
        st = np.full((Hn, Wn), -1, np.int8)
        sig = max(0.35 * up, 0.5)
        for k in range(len(STUFEN)):
            m = (c >= k).astype(np.float32)
            if not m.any():
                continue
            mu = cv2.resize(m, (Wn, Hn), interpolation=cv2.INTER_NEAREST)
            st[cv2.GaussianBlur(mu, (0, 0), sig) > 0.5] = k
        tu = cv2.resize(np.asarray(typ, np.uint8), (Wn, Hn), interpolation=cv2.INTER_NEAREST)
        rgba = np.zeros((Hn, Wn, 4), dtype=np.uint8)
        for ti, name in enumerate(TYPEN):
            for si, col in enumerate(PALETTE[name]):
                m = (tu == ti) & (st == si)
                if m.any():
                    rgba[m, :3] = hexrgb(col)
        a = cv2.GaussianBlur((st >= 0).astype(np.float32), (0, 0), 0.5) * 235
        rand_ = (st < 0) & (a > 0)
        for ti, name in enumerate(TYPEN):
            m = rand_ & (tu == ti)
            if m.any():
                rgba[m, :3] = hexrgb(PALETTE[name][0])
        if gewicht is not None:
            a = a * cv2.resize(np.asarray(gewicht, np.float32), (Wn, Hn), interpolation=cv2.INTER_LINEAR)
        rgba[..., 3] = a.astype(np.uint8)
        return rgba
    ru = np.clip(cv2.resize(r, (Wn, Hn), interpolation=cv2.INTER_CUBIC), 0, None)
    ru = cv2.GaussianBlur(ru, (0, 0), 0.6 * up)
    tu = cv2.resize(np.asarray(typ, np.uint8), (Wn, Hn), interpolation=cv2.INTER_NEAREST)
    st = np.digitize(ru, STUFEN) - 1
    rgba = np.zeros((Hn, Wn, 4), dtype=np.uint8)
    for ti, name in enumerate(TYPEN):
        for si, c in enumerate(PALETTE[name]):
            m = (tu == ti) & (st == si)
            if m.any():
                rgba[m, :3] = hexrgb(c)
    # Farbe der schwächsten Stufe auch knapp darunter, damit der Rand weich auslaufen kann
    unter = (st < 0) & (ru > STUFEN[0] * 0.6)
    for ti, name in enumerate(TYPEN):
        m = unter & (tu == ti)
        if m.any():
            rgba[m, :3] = hexrgb(PALETTE[name][0])
    x = np.clip((ru - STUFEN[0] * 0.6) / (STUFEN[0] * 0.6), 0, 1)
    a = 235 * x * x * (3 - 2 * x)
    if gewicht is not None:
        a = a * cv2.resize(np.asarray(gewicht, np.float32), (Wn, Hn), interpolation=cv2.INTER_LINEAR)
    rgba[..., 3] = a.astype(np.uint8)
    return rgba


BOE_STUFEN = [50, 65, 75, 90, 105, 120]
BOE_FARBEN = [(246, 224, 94), (242, 163, 58), (234, 106, 43), (214, 40, 40), (157, 11, 58), (123, 44, 191)]


def boeen_rgba(kmh, gewicht=None):
    """Sturmböen als halbtransparente Farbflächen (ab 50 km/h), Ränder weich."""
    import cv2
    v = cv2.GaussianBlur(np.nan_to_num(np.asarray(kmh, np.float32), nan=0.0), (0, 0), 1.2)
    k = np.digitize(v, BOE_STUFEN) - 1
    rgba = np.zeros(v.shape + (4,), np.uint8)
    for i, c in enumerate(BOE_FARBEN):
        m = k == i
        rgba[m, :3] = c
    unter = (k < 0) & (v > BOE_STUFEN[0] - 6)
    rgba[unter, :3] = BOE_FARBEN[0]
    x = np.clip((v - (BOE_STUFEN[0] - 6)) / 6.0, 0, 1)
    a = 95 * x * x * (3 - 2 * x)
    if gewicht is not None:
        a = a * np.asarray(gewicht, np.float32)
    rgba[..., 3] = a.astype(np.uint8)
    return rgba


_WO_CACHE = {}


def _wo_textur(shape, sk):
    """Feste, wattige Mehrskalen-Textur (normiert), je Bildgröße einmal berechnet – flimmert nicht zwischen Bildern."""
    import cv2
    key = ("tex", shape, round(sk, 3))
    if key not in _WO_CACHE:
        rng = np.random.default_rng(4242)
        wn = rng.standard_normal(shape).astype(np.float32)
        t = np.zeros(shape, np.float32)
        for sig, gw in ((0.8, 0.2), (2.8, 0.3), (5.8, 0.3), (11.5, 0.2)):
            o = cv2.GaussianBlur(wn, (0, 0), max(0.5, sig * sk))
            t += gw * o / max(float(o.std()), 1e-6)
        _WO_CACHE[key] = t
    return _WO_CACHE[key]


def _wo_fasern(shape, sk, winkel):
    """Faserige Cirrus-Textur entlang einer Richtung (Grad, Bildkoordinaten), in 8 Richtungsstufen vorberechnet."""
    import cv2
    stufe = int(round((winkel % 180) / 22.5)) % 8
    key = ("fas", shape, round(sk, 3), stufe)
    if key not in _WO_CACHE:
        rng = np.random.default_rng(99)
        wn = rng.standard_normal(shape).astype(np.float32)
        out = []
        for sig, laenge in ((0.8, 37), (4.0, 57)):
            n = cv2.GaussianBlur(wn, (0, 0), max(0.5, sig * sk))
            L = max(5, int(laenge * sk) | 1)
            k = np.zeros((L, L), np.float32); k[L // 2, :] = 1.0
            M = cv2.getRotationMatrix2D((L / 2 - 0.5, L / 2 - 0.5), stufe * 22.5, 1.0)
            k = cv2.warpAffine(k, M, (L, L)); k /= max(float(k.sum()), 1e-6)
            f = cv2.filter2D(n, -1, k)
            out.append(f / max(float(f.std()), 1e-6))
        _WO_CACHE[key] = np.clip(0.55 + 0.35 * (0.6 * out[0] + 0.4 * out[1]), 0, 1).astype(np.float32)
    return _WO_CACHE[key]


def wolken_echt(c, gewicht=None, up=1.0, kv=None, hc=None, wind_winkel=None, km_px=0.7):
    """Modellwolken in der Optik des Testbildes 4.1.9.4 (RGBA, uint8), angelehnt an WetterOnline.

    - Bedeckung 0..1 im Logit-Raum hochgerechnet (Faktor `up`) und weich geglättet,
    - feste wattige Textur vor allem an den Rändern, leichtes Relief (Licht von Nordwesten),
    - dünn = durchscheinend grau, dicht = deckend hell (gleiche Farbformel wie das Satellitenbild, sat.py),
    - weicher Schatten der Wolken nach Südosten auf dem freien Kartengrund,
    - optional Cirrus-Schleier aus den hohen Wolken `hc` (0..1), Fasern entlang `wind_winkel`.
    `km_px` ist die Pixelgröße des Ergebnisbildes; die Testbilder hatten ca. 0,66 km je Pixel."""
    import cv2
    sk = 0.66 / max(km_px, 0.1)
    c = np.clip(np.nan_to_num(np.asarray(c, dtype=np.float32), nan=0.0), 0.007, 0.993)
    L = np.log(c / (1 - c))
    if up != 1.0:
        L = cv2.resize(L, None, fx=up, fy=up, interpolation=cv2.INTER_CUBIC)
    L = cv2.GaussianBlur(L, (0, 0), max(0.6, 2.8 * sk))
    c = 1 / (1 + np.exp(-L))
    shp = c.shape
    if kv is not None:
        k = cv2.resize(np.asarray(kv, np.float32), (shp[1], shp[0]), interpolation=cv2.INTER_LINEAR)
        c = np.clip(c + 0.08 * k * c, 0, 1)
    tex = _wo_textur(shp, sk)
    f = np.clip(c + 0.16 * tex * (0.4 + 4 * c * (1 - c)), 0, 1).astype(np.float32)
    # Relief: Helligkeitsgefälle von Nordwest nach Südost
    bf = cv2.GaussianBlur(f, (0, 0), max(0.6, 1.6 * sk))
    d = max(1, int(round(sk)))
    sh = np.zeros_like(bf)
    sh[d:-d, d:-d] = 170 * (bf[:-2 * d, :-2 * d] - bf[2 * d:, 2 * d:]) * min(1.0, 1.0 / d)
    a = np.power(np.clip((f - 0.08) / 0.55, 0, 1), 0.85) * 0.94
    # WetterOnline-Grau wie das Satellitenbild (S7.1): neutrales Mittelgrau ~175, dicht bis ~200, wenig Relief
    Lw = np.clip(140 + 60 * np.power(f, 0.85) + 0.4 * sh, 125, 228)
    # Schatten nach Südosten, nur auf dem freien Kartengrund
    fb = cv2.GaussianBlur(f, (0, 0), max(1.0, 8.2 * sk))
    o = max(1, int(round(9 * sk)))
    sch = np.zeros_like(fb); sch[o:, o:] = fb[:-o, :-o]
    A = 0.10 * sch * (1 - a)
    R = np.zeros_like(f); G = np.zeros_like(f); B = np.zeros_like(f)

    def ueber(cr, cg, cb, ca):
        nonlocal A, R, G, B
        na = ca + A * (1 - ca)
        m = na > 1e-6
        R = np.where(m, (cr * ca + R * A * (1 - ca)) / np.maximum(na, 1e-6), R)
        G = np.where(m, (cg * ca + G * A * (1 - ca)) / np.maximum(na, 1e-6), G)
        B = np.where(m, (cb * ca + B * A * (1 - ca)) / np.maximum(na, 1e-6), B)
        A = na

    ueber(Lw, Lw, Lw, a)
    if hc is not None:
        h = cv2.resize(np.clip(np.nan_to_num(np.asarray(hc, np.float32), nan=0.0), 0, 1), (shp[1], shp[0]),
                       interpolation=cv2.INTER_LINEAR)
        h = cv2.GaussianBlur(h, (0, 0), max(1.0, 5.8 * sk))
        fz = _wo_fasern(shp, sk, wind_winkel if wind_winkel is not None else 0.0)
        ueber(188.0, 190.0, 193.0, np.clip(1.2 * h, 0, 1) * 0.55 * fz)
    if gewicht is not None:
        gw = cv2.resize(np.asarray(gewicht, np.float32), (shp[1], shp[0]), interpolation=cv2.INTER_LINEAR)
        A = A * gw
    return np.dstack([R, G, B, A * 255]).clip(0, 255).astype(np.uint8)


def save_webp(rgba, name, q=70):
    """Große, weiche Bildebenen (Wolken) verlustbehaftet als WebP: ca. ein Zehntel der PNG-Größe."""
    from PIL import Image
    Image.fromarray(rgba, "RGBA").save(os.path.join(OUT, name), "WEBP", quality=q, alpha_quality=q, method=4)


def save_png(rgba, name):
    from PIL import Image
    Image.fromarray(rgba, "RGBA").save(os.path.join(OUT, name), optimize=False, compress_level=3)


ALPHA_STUFEN = np.array([0, 24, 48, 72, 96, 120, 144, 168, 192, 214, 235, 255], np.int16)


_ALPHA_LUT = None


def _palette(rgba):
    """RGBA → (Index-Bild, Palette, Transparenz) mit gerundeter Deckkraft; None bei über 256 Farben.
    Schnell: Deckkraft über Tabelle, Farben nur über die sichtbaren Pixel gezählt."""
    global _ALPHA_LUT
    if _ALPHA_LUT is None:
        _ALPHA_LUT = ALPHA_STUFEN[np.abs(np.arange(256)[:, None] - ALPHA_STUFEN[None, :]).argmin(axis=1)].astype(np.uint8)
    a = np.asarray(rgba, np.uint8)
    al = _ALPHA_LUT[a[..., 3]]
    sicht = al > 0
    code = np.zeros(a.shape[:2], np.uint32)
    if sicht.any():
        v = a[sicht]
        code[sicht] = (v[:, 0].astype(np.uint32) << 24) | (v[:, 1].astype(np.uint32) << 16) | (v[:, 2].astype(np.uint32) << 8) | al[sicht]
    werte, inv_s = np.unique(np.concatenate([[0], code[sicht]]), return_inverse=True)
    if len(werte) > 256:
        return None
    idx = np.zeros(a.shape[:2], np.uint8)
    idx[sicht] = inv_s[1:].astype(np.uint8)
    pal = np.zeros((256, 3), np.uint8); trns = np.full(256, 255, np.uint8)
    pal[:len(werte), 0] = werte >> 24; pal[:len(werte), 1] = (werte >> 16) & 255; pal[:len(werte), 2] = (werte >> 8) & 255
    trns[:len(werte)] = werte & 255
    return idx, pal, trns[:len(werte)]


def kacheln_pal(rgba, box, ziel, zmin=3, zmax=7):
    """Bild (Zeilen linear in Mercator, Grenzen box = lon0, lat0, lon1, lat1) in Kartenkacheln z/x/y.png (256 px,
    Farbtabelle) zerlegen; leere Kacheln entfallen. Gibt die Zahl der Kacheln zurück."""
    from PIL import Image
    import math as _m
    r = _palette(rgba)
    if r is None:
        return 0
    idx, pal, trns = r
    leer = int(np.where(trns == 0)[0][0])
    H, W = idx.shape
    lo0, la0, lo1, la1 = box
    mer = lambda la: _m.log(_m.tan(_m.pi / 4 + _m.radians(la) / 2))
    m0, m1 = mer(la0), mer(la1)
    sicht = trns > 0
    palb = pal.ravel().tolist(); trnsb = bytes(trns.tolist())
    n_k = 0
    i = (np.arange(256) + 0.5) / 256
    for z in range(zmin, zmax + 1):
        n = 2 ** z
        tx0, tx1 = int((lo0 + 180) / 360 * n), int((lo1 + 180) / 360 * n - 1e-9)
        yt = lambda la: (1 - mer(la) / _m.pi) / 2 * n
        ty0, ty1 = int(yt(la1)), int(yt(la0) - 1e-9)
        for tx in range(tx0, tx1 + 1):
            lon = (tx + i) / n * 360 - 180
            px = np.floor((lon - lo0) / (lo1 - lo0) * W).astype(int); okx = (px >= 0) & (px < W); px = np.clip(px, 0, W - 1)
            for ty in range(ty0, ty1 + 1):
                ym = _m.pi * (1 - 2 * (ty + i) / n)
                py = np.floor((m1 - ym) / (m1 - m0) * H).astype(int); oky = (py >= 0) & (py < H); py = np.clip(py, 0, H - 1)
                k = idx[py][:, px]
                k[~(oky[:, None] & okx[None, :])] = leer
                if not sicht[k].any():
                    continue
                d = os.path.join(ziel, str(z), str(tx)); os.makedirs(d, exist_ok=True)
                im = Image.fromarray(k, "P"); im.putpalette(palb)
                im.save(os.path.join(d, f"{ty}.png"), optimize=False, compress_level=6, transparency=trnsb)
                n_k += 1
    return n_k


def save_png_pal(rgba, name):
    """Bild mit wenigen Farben (Niederschlag) als PNG mit Farbtabelle: Deckkraft auf 12 Stufen gerundet
    (sichtbar nur am weichen Rand), Farben unverändert. Viel kleiner als RGBA; bei über 256 Farben RGBA."""
    from PIL import Image
    r = _palette(rgba)
    if r is None:
        return save_png(rgba, name)
    idx, pal, trns = r
    im = Image.fromarray(idx, "P")
    im.putpalette(pal.ravel().tolist())
    im.save(os.path.join(OUT, name), optimize=False, compress_level=6, transparency=bytes(trns.tolist()))


def station_temp(sid):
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
            try:
                t = dt.datetime.strptime(r[0] + " " + r[1], "%d.%m.%y %H:%M").replace(tzinfo=dt.timezone.utc)
                return float(r[col].strip().replace(",", ".")), t
            except ValueError:
                continue
    return None, None


# --------------------------------------------------------------------------- Hauptteil
def main():
    from scipy.ndimage import gaussian_filter
    from scipy.spatial import cKDTree

    os.makedirs(OUT, exist_ok=True)
    gribcache_aufraeumen()
    now = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    run, t0 = pick_run(now)
    log("ICON-D2-RUC Lauf", run)

    lat = grib_values(get(NWP + f"CLAT/r/{run}/s/PT000H00M.grib2"))
    lon = grib_values(get(NWP + f"CLON/r/{run}/s/PT000H00M.grib2"))
    tree = cKDTree(xyz(lat, lon))

    def zuordnung(glat, glon):
        d, i = tree.query(xyz(glat, glon).reshape(-1, 3), k=1, distance_upper_bound=4.0 / 6371.0)
        return np.isfinite(d).reshape(glat.shape), np.where(np.isfinite(d), i, 0).reshape(glat.shape)

    inside, idx = zuordnung(GLAT, GLON)
    cin, cidx = zuordnung(CLAT_, CLON_)
    # weicher Rand zum ICON-EU-Hintergrund: Deckkraft steigt über 30 km vom D2-Gebietsrand an
    from scipy.ndimage import distance_transform_edt
    px_km = (LON1 - LON0) / WIDTH * 111.2 * math.cos(math.radians(50))
    def rand(maske):
        m = maske.copy()
        m[0, :] = m[-1, :] = m[:, 0] = m[:, -1] = False  # auch am Bildrand ausblenden
        return distance_transform_edt(m)

    from scipy.ndimage import gaussian_filter as _gf
    # Treppenkanten des D2-Gebietsrands glätten, dann über 30 km einblenden
    w_d2 = np.clip(_gf(np.clip(rand(inside) * px_km / 30.0, 0, 1), 12), 0, 1) * inside
    w_d2c = np.clip(_gf(np.clip(rand(cin) * px_km * CLOUD_DIV / 30.0, 0, 1), 6), 0, 1) * cin
    # Nahtloser Übergang zu ICON-EU: am D2-Rand gelten die EU-Werte, nach innen wird über
    # UEBERGANG_KM auf ICON-D2 übergeblendet (Werte mischen, nicht Bilder übereinanderlegen)
    UEBERGANG_KM = 60.0
    D2R = d2_rampe(GLON, GLAT)                    # Rechteck-Rampe für den Nebel (EU-Nebel hat dort das Gegenstück)
    sstep = lambda x: x * x * (3 - 2 * x)  # noqa: E731
    w_ue = sstep(np.clip(_gf(np.clip(rand(inside) * px_km / UEBERGANG_KM, 0, 1), 8), 0, 1)) * inside
    w_uec = sstep(np.clip(_gf(np.clip(rand(cin) * px_km * CLOUD_DIV / UEBERGANG_KM, 0, 1), 4), 0, 1)) * cin
    eu_roh = {}

    # Satellitennebel Mitteleuropa (sat.py, Nebel-RGB nachts): Bildfolge im 15-min-Takt
    SATN = None
    try:
        from scipy.interpolate import RegularGridInterpolator as RGI
        zn = np.load(os.path.join(HERE, "..", "sat_roh", "d2_nebel.npz"))
        la_n, lo_n = zn["lat"].astype("float64")[::-1], zn["lon"].astype("float64")
        pts_n = np.stack([GLAT.ravel(), GLON.ravel()], -1)
        SATN = {"f": zn["f"], "zeit": dt.datetime.fromisoformat(str(zn["zeit"])),
                "auf": lambda a: RGI((la_n, lo_n), (a.astype("float32") / 255)[::-1], bounds_error=False, fill_value=0.0)(pts_n).reshape(GLAT.shape)}
        log("Satellitennebel:", SATN["zeit"].isoformat())
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001
        log("Satellitennebel: nicht verwendet:", repr(e))

    # Satelliten-Wolkenmaske (sat.py): "jetzt" aus Messung, über 2 Stunden ins Modell überblenden
    SAT = None
    try:
        from scipy.interpolate import RegularGridInterpolator as RGI
        z = np.load(os.path.join(HERE, "..", "sat_roh", "clm.npz"))
        la, lo = z["lat"][::-1], z["lon"]
        auf = lambda a: RGI((la, lo), a[::-1].astype("float32"), bounds_error=False, fill_value=0.0)(
            np.stack([CLAT_.ravel(), CLON_.ravel()], -1)).reshape(CLAT_.shape)
        g_ok = auf(z["gueltig"])
        s_cl = auf(z["wolke"] * z["gueltig"]) / np.maximum(g_ok, 1e-3)
        s_cl = np.clip(_gf(s_cl, 0.7), 0, 1)                      # Pixeltreppen leicht glätten
        rand_s = np.ones(CLAT_.shape, bool)
        w_s = sstep(np.clip(rand(rand_s) * px_km * CLOUD_DIV / 60.0, 0, 1)) * np.clip((g_ok - 0.5) * 2, 0, 1)
        SAT = {"cl": s_cl.astype("float32"), "w": w_s.astype("float32"),
               "zeit": dt.datetime.fromisoformat(str(z["zeit"]))}
        log("Satellit (EUMETSAT GeoColour):", SAT["zeit"].isoformat())
    except FileNotFoundError:
        pass                              # alte Wolkenmaske; die Satellitenwolken kommen heute direkt aus sat.py
    except Exception as e:  # noqa: BLE001
        log("Satellit: nicht verwendet:", repr(e))

    def eu_felder(key):
        """ICON-EU-Rohfelder (eu.py) auf das D2-Niederschlags- und Wolkengitter; None, wenn nicht da."""
        if key in eu_roh:
            return eu_roh[key]
        res = None
        try:
            from scipy.interpolate import RegularGridInterpolator as RGI
            z = np.load(os.path.join(OUT, "eu", "roh", key + ".npz"))
            la, lo = z["lat"].astype("float64")[::-1], z["lon"].astype("float64")
            def auf(a, glat, glon, art="linear"):
                f = RGI((la, lo), a.astype("float32")[::-1], method=art, bounds_error=False, fill_value=0.0)
                return f(np.stack([glat.ravel(), glon.ravel()], -1)).reshape(glat.shape).astype("float32")
            res = {"rr": np.clip(auf(z["rr"], GLAT, GLON), 0, None),
                   "typ": auf(z["typ"], GLAT, GLON, "nearest").astype(np.int8),
                   "fog": np.clip(auf(z["fog"], GLAT, GLON), 0, 1),
                   "cl": np.clip(auf(z["cl"], CLAT_, CLON_), 0, 1)}
            if "kw" in z.files:
                res["kw"] = np.clip(auf(z["kw"], GLAT, GLON), 0, 1)
            if "kv" in z.files:
                res["kv"] = np.clip(auf(z["kv"], CLAT_, CLON_), 0, 1)
        except Exception as e:  # noqa: BLE001
            log("EU-Rohfelder", key, "nicht verfügbar:", repr(e))
        eu_roh[key] = res
        return res

    # ICON-EU-Werte für Orte außerhalb des D2-Gebiets
    try:
        eu_orte = json.load(open(os.path.join(OUT, "eu", "orte.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        eu_orte = {}
    G = lambda a: np.where(inside, a[idx], np.nan)  # noqa: E731

    cache = {}

    def field(var, minutes):
        key = (var, minutes)
        if key not in cache:
            try:
                cache[key] = grib_values(get(NWP + f"{var}/r/{run}/s/{lead_name(minutes)}"))
            except Exception as e:  # noqa: BLE001
                log("fehlt:", var, lead_name(minutes), e)
                cache[key] = None
        return cache[key]

    try:
        radar = Radar()
    except Exception as e:  # noqa: BLE001
        log("Radar nicht verfügbar:", e)
        radar = None

    try:
        hymec = hymec_klassen()
        log("HYMEC Niederschlagsart geladen")
    except Exception as e:  # noqa: BLE001
        log("HYMEC nicht verfügbar:", repr(e))
        hymec = None

    orte_def = json.load(open(os.path.join(HERE, "orte.json"), encoding="utf-8"))
    orte = []
    for gruppe, liste in orte_def.items():
        for o in liste:
            la, lo = float(o[1]), float(o[2])
            dk, k = tree.query(xyz(la, lo))
            j = int(np.clip(np.searchsorted(-_ys, -merc(la)), 0, HEIGHT - 1))
            i = int(np.clip((lo - LON0) / (LON1 - LON0) * WIDTH, 0, WIDTH - 1))
            orte.append({"name": o[0], "gruppe": gruppe, "prio": int(o[3]) if len(o) > 3 else 3,
                         "lat": la, "lon": lo, "_k": int(k), "_ji": (j, i), "_aussen": dk * 6371.0 > 5.0,
                         "temp": [], "zustand": [], "schnee": []})

    # Zwischenspeicher für reine Modell-Zeitschritte (ab +3 h): hängen nur vom ICON-D2-RUC-Lauf und vom
    # ICON-EU-Lauf ab, nicht von Radar oder Satellit -> nur einmal je Modelllauf rechnen.
    D2CACHE = os.path.join(HERE, "..", "d2cache")
    try:
        eu_lauf = json.load(open(os.path.join(OUT, "eu", "meta.json"), encoding="utf-8")).get("lauf", "")
    except Exception:  # noqa: BLE001
        eu_lauf = ""
    ckey = re.sub(r"[^0-9A-Za-z_]", "", f"{run}_{eu_lauf}_{CACHE_VERSION}")
    cdir = os.path.join(D2CACHE, ckey)
    os.makedirs(cdir, exist_ok=True)
    for alt in os.listdir(D2CACHE):
        if alt != ckey and os.path.isdir(os.path.join(D2CACHE, alt)):
            shutil.rmtree(os.path.join(D2CACHE, alt), ignore_errors=True)
    open(os.path.join(D2CACHE, "KEY"), "w").write(ckey)
    cache_treffer = cache_neu = 0
    DATEIEN = ["precip_hh_{n}.png", "precip_{n}.png", "clouds_roh_{n}.png", "clouds_hoch_roh_{n}.png", "clouds_{n}.webp",
               "konv_{n}.png", "fog_{n}.png", "wind_{n}.json", "boeen_{n}.png", "wx_{n}.png"]

    SIG = 2.2
    # Radar auf den Jetztzustand vorausrechnen (nowcast_zellen.py): Glied des DWD-Nowcasts zur Anzeigezeit
    # (jetzt + VORLAUF), dazu Lebenszyklus der Schauer-/Gewitterzellen aus dem Radarverlauf und dem Modelltrend
    VORLAUF = 5                                         # Minuten: die Karte wird erst einige Minuten später angesehen
    alter, R00, K_zelle = 0, None, None
    if radar is not None:
        try:
            R00 = radar.rate(0)
            if radar.zeit is not None:
                alter = int(np.clip(round(((now - radar.zeit).total_seconds() / 60.0 + VORLAUF) / 5.0) * 5, 0, 60))
            log("Radar", radar.zeit.strftime("%H:%M UTC") if radar.zeit else "?", "-> Jetzt-Bild aus dem Nowcast +", alter, "min")
        except Exception as e:  # noqa: BLE001
            log("Radarzeit nicht lesbar:", repr(e))
        try:
            import nowcast_zellen as NZ
            if R00 is not None and radar.zeit is not None:
                NZ.verlauf_speichern(R00, radar.zeit)
                vk, vdt = NZ.vorher_laden(radar.zeit)
                l0 = (radar.zeit - t0).total_seconds() / 60.0
                q0 = max(15, int(round(l0 / 15.0)) * 15)
                def _rr(qq):
                    rs = [field(v_, qq) for v_ in ("PRR_GSP", "PRS_GSP", "PRG_GSP", "PRH_GSP")]
                    rs = [r_ for r_ in rs if r_ is not None]
                    return G(sum(rs) * 3600.0) if rs else None
                rr0, rr1 = _rr(q0), _rr(q0 + 60)
                if rr0 is not None and rr1 is not None:
                    k_mod = (np.log(np.nan_to_num(rr1, nan=0.0) + 0.1) - np.log(np.nan_to_num(rr0, nan=0.0) + 0.1)) / 60.0
                    k_mod = gaussian_filter(k_mod.astype(np.float32), 20)
                else:
                    k_mod = np.zeros(GLAT.shape, np.float32)
                dbz0 = field("DBZ_CMAX", q0)
                konv0 = np.nan_to_num(R00, nan=0.0) >= STUFEN[3]
                if dbz0 is not None:
                    konv0 |= np.nan_to_num(G(dbz0), nan=-99.0) >= KONV_DBZ - 5
                konv0 = gaussian_filter(konv0.astype(np.float32), 3) > 0.1
                K_zelle = NZ.trend(R00, vk, vdt, konv0, k_mod)
                log("Zellentrend:", "Radarverlauf %.0f min" % vdt if vdt else "ohne Radarverlauf (nur Modell)",
                    "| Zellen wachsend/schwächer werdend:", int((K_zelle > 0.004).sum()), "/", int((K_zelle < -0.004).sum()), "Felder")
        except Exception as e:  # noqa: BLE001
            log("Zellentrend fehlgeschlagen:", repr(e)); K_zelle = None

    # Zelltracking: Gewitterzellen im Radar verfolgen, Zugbahn für die nächsten 2 Stunden (zellen.json)
    if R00 is not None and radar.zeit is not None:
        try:
            import zelltracking as ZT
            t850f = None
            try:
                zf = np.load(os.path.join(OUT, "eu", "felder_alle.npz"))
                st_ = json.loads(str(zf["meta"]))["stunden"]
                kk = min(st_, key=lambda s_: abs((dt.datetime.strptime(s_, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc) - radar.zeit).total_seconds()))
                t8 = np.asarray(zf[kk + "_t8"], np.float32)
                import eu as _EU
                _lo, _la = _EU.gitter(); _lo1, _la1 = _lo[0, ::8], _la[::8, 0]
                t850f = lambda lo_, la_: float(t8[int(np.argmin(abs(_la1 - la_))), int(np.argmin(abs(_lo1 - lo_)))])  # noqa: E731
            except Exception as e:  # noqa: BLE001
                log("Zelltracking: T850 nicht verfügbar:", repr(e))
            R15 = radar.rate(15)
            fc = ZT.verfolgen(R00, R15, radar.zeit, GLAT, GLON, px_km,
                              [dict(name=o["name"], lat=o["lat"], lon=o["lon"], prio=o["prio"]) for o in orte], t850f, log)
            json.dump(fc, open(os.path.join(OUT, "zellen.json"), "w", encoding="utf-8"), ensure_ascii=False)
        except Exception as e:  # noqa: BLE001
            log("Zelltracking fehlgeschlagen:", repr(e))

    # Übergabe an das Europa-Radar (OPERA): außerhalb der DWD-Abdeckung, wo OPERA misst, wird das D2-Bild
    # durchsichtig (dort zeigt die Europa-Ebene das OPERA-Radar); umgekehrt spart OPERA die DWD-Abdeckung aus.
    G_D2 = None
    if R00 is not None:
        try:
            import opera as OP
            od = os.path.join(HERE, "..", "radar_verlauf", "opera")
            fs = sorted(f for f in os.listdir(od) if f.endswith(".h5")) if os.path.isdir(od) else []
            if fs:
                o_ = OP.lesen(os.path.join(od, fs[-1]))
                _, gop = OP.auf_gitter(o_, GLON, GLAT)
                wop = sstep(np.clip(_gf(np.clip(rand(gop) * px_km / 50.0, 0, 1), 4), 0, 1))
                wdw = sstep(np.clip(_gf(np.clip(rand(np.isfinite(R00)) * px_km / 50.0, 0, 1), 4), 0, 1))
                G_D2 = (inside.astype("float32") * (1 - wop * (1 - wdw))).astype("float32")
                np.savez_compressed(os.path.join(HERE, "..", "radar_verlauf", "d2_gewicht.npz"),
                                    g=G_D2[::4, ::4].astype(np.float16), box=np.array([LON0, LAT0, LON1, LAT1]))
                log(f"OPERA-Übergabe: D2-Bild außerhalb der DWD-Abdeckung durchsichtig ({float((G_D2 < 0.5).mean()):.0%} des Rechtecks)")
        except Exception as e:  # noqa: BLE001
            log("OPERA-Übergabe fehlgeschlagen:", repr(e)); G_D2 = None

    _T850 = {}
    def t850_gitter(valid):
        """Temperatur 850 hPa (°C) auf dem Kartengitter aus eu/felder_alle.npz (nächste volle Stunde), sonst None."""
        try:
            zf = np.load(os.path.join(OUT, "eu", "felder_alle.npz"))
            st_ = json.loads(str(zf["meta"]))["stunden"]
            kk = min(st_, key=lambda s_: abs((dt.datetime.strptime(s_, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc) - valid).total_seconds()))
            if kk not in _T850:
                from scipy.interpolate import RegularGridInterpolator as _RGI
                import eu as _EU
                _lo, _la = _EU.gitter(); lo1, la1 = _lo[0, ::8], _la[::8, 0]
                a = np.nan_to_num(np.asarray(zf[kk + "_t8"], np.float32), nan=0.0)
                if la1[0] > la1[-1]:
                    a, la1 = a[::-1], la1[::-1]
                f = _RGI((la1, lo1), a, bounds_error=False, fill_value=None)
                _T850.clear(); _T850[kk] = f(np.stack([GLAT, GLON], -1)).astype(np.float32)
            return _T850[kk]
        except Exception:  # noqa: BLE001
            return None

    schritte = []
    # Zeitschritte: jetzt, +15 … +120 min (Radar-Nowcast), danach volle Stunden
    h0 = now.replace(minute=0)
    # Zeitachse auf 5-Minuten-Marken: jetzt = nächste volle 5 Minuten (Anzeigezeit), danach +15 … +120 min im
    # 15-Minuten-Takt ab dort, später volle Stunden
    basis5 = now + dt.timedelta(minutes=(-now.minute) % 5)
    zeiten = [basis5 + dt.timedelta(minutes=m) for m in NAH]
    # danach Viertelstunden (ICON-D2-RUC) bis +6 h, dann volle Stunden
    v = (now + dt.timedelta(minutes=NAH[-1] + 5))
    v = v.replace(minute=(v.minute // 15) * 15) + dt.timedelta(minutes=15)
    while v <= now + dt.timedelta(minutes=VIERTEL_BIS):
        zeiten.append(v)
        v += dt.timedelta(minutes=15)
    zeiten += [z for z in (h0 + dt.timedelta(minutes=m) for m in SCHRITTE) if z > zeiten[-1] + dt.timedelta(minutes=5)]
    aufgaben = []
    for n, valid in enumerate(zeiten):
        if (valid - t0).total_seconds() / 60 > 27 * 60:
            break
        aufgaben.append((n, valid))

    def _schritt(n, valid):
        """Ein Zeitschritt. Unabhängig von den anderen Schritten, deshalb parallel rechenbar (eigener Prozess)."""
        _erg = {"schritt": None, "treffer": 0, "neu": 0, "L": len(orte[0]["temp"]) if orte else 0}
        import nowcast_zellen as NZ  # noqa: F811  (im Schritt auch lokal importiert; vor der ersten Nutzung bereitstellen)
        off = int(round((valid - now).total_seconds() / 60))
        lead = (valid - t0).total_seconds() / 60
        if lead > 27 * 60:
            return None
        cachebar = off >= 180
        sdir = os.path.join(cdir, valid.strftime("%Y%m%d%H%M"))
        if cachebar and os.path.exists(os.path.join(sdir, "schritt.json")):
            try:
                sj = json.load(open(os.path.join(sdir, "schritt.json"), encoding="utf-8"))
                if len(sj["orte"]) == len(orte):
                    for muster in DATEIEN:
                        q_ = os.path.join(sdir, muster.replace("_{n}", ""))
                        if os.path.exists(q_):
                            shutil.copyfile(q_, os.path.join(OUT, muster.format(n=n)))
                    for o, (tt_, zz_, ss_) in zip(orte, sj["orte"]):
                        o["temp"].append(tt_); o["zustand"].append(zz_); o["schnee"].append(ss_)
                    st_ = sj["schritt"]; st_.update({"n": n, "min": int(round((valid - basis5).total_seconds() / 60))})
                    _erg["schritt"] = st_
                    _erg["treffer"] = 1
                    return _fertig(_erg)
            except Exception as e:  # noqa: BLE001
                log("Zwischenspeicher unbrauchbar:", valid.isoformat(), repr(e))
        q = int(round(lead / 15.0)) * 15
        h = max(60, int(math.floor(lead / 60.0 + 0.5)) * 60)
        ww, clct, t2m = field("WW", h), field("CLCT", h), field("T_2M", h)
        if ww is None or clct is None or t2m is None:
            log("Schritt", off, "übersprungen")
            return None
        # Wolken und Nebel liegen nur stündlich vor: zwischen den vollen Stunden linear interpolieren
        h1 = max(60, int(math.floor(lead / 60.0)) * 60)
        a = float(np.clip((lead - h1) / 60.0, 0.0, 1.0))
        ww1, ww2 = field("WW", h1), (field("WW", h1 + 60) if a > 0.01 else None)
        c1, c2 = field("CLCT", h1), (field("CLCT", h1 + 60) if a > 0.01 else None)
        if ww1 is None:
            ww1, a = ww, 0.0
        if c1 is not None and c2 is not None:
            clct = (1 - a) * c1 + a * c2
        elif c1 is not None:
            clct = c1
        nebel = lambda x: np.isin(np.nan_to_num(x, nan=-1).astype(int), [45, 48]).astype("float32")  # noqa: E731
        fogf = nebel(ww1) if (ww2 is None or a <= 0.01) else (1 - a) * nebel(ww1) + a * nebel(ww2)
        t2m = t2m - 273.15
        hsnow = field("H_SNOW", h)   # Schneehöhe (m), stündlich
        rates = {v: field(v, q) for v in ("PRR_GSP", "PRS_GSP", "PRG_GSP", "PRH_GSP")}
        rates = {v: (r * 3600.0 if r is not None else np.zeros_like(t2m)) for v, r in rates.items()}
        total = sum(rates.values())
        WW, T2, RR = G(ww), G(t2m), G(total)
        FR = {v: G(r) for v, r in rates.items()}

        eu_key = (valid + dt.timedelta(minutes=30)).replace(minute=0).strftime("%Y%m%d%H")
        EU = eu_felder(eu_key)

        # Intensität: Radar (Messung bzw. Nowcast bis +120 min), sonst Modell
        zell_feld, zell_mus, zell_mus2 = None, None, None
        quelle = "Modell"
        m_nc = (min(120, int(round((valid - radar.zeit).total_seconds() / 300.0)) * 5) if (radar is not None and radar.zeit is not None)
                else int(round(off / 5.0)) * 5 + alter)  # Nowcast-Glied ab der Radarzeit (auf 5-min-Marken)
        R = radar.rate(m_nc) if (radar and m_nc <= 120) else None
        if R is not None and K_zelle is not None and m_nc > 0:
            try:                                           # Zellentrend auf die Lage des Nowcast-Glieds schieben
                f_ = NZ.fluss(R, R00)
                R = np.where(np.isfinite(R), R * NZ.faktor(NZ.schieben(K_zelle, f_), m_nc, R.shape), R).astype("float32")
            except Exception as e:  # noqa: BLE001
                log("Zellentrend Schritt", off, "fehlgeschlagen:", repr(e))

        if R is not None:
            # Radar-Abdeckungsrand: über 50 km weich ins Modell übergehen statt harter Kante
            wr = sstep(np.clip(_gf(np.clip(rand(np.isfinite(R)) * px_km / 50.0, 0, 1), 4), 0, 1))
        if R is not None and off == 0:
            rate = np.where(np.isfinite(R), wr * np.nan_to_num(R, nan=0.0) + (1 - wr) * np.nan_to_num(RR, nan=0.0), RR)
            quelle = "Radar"
        elif R is not None:
            # bis +60 min Radar-Nowcast, dann über +60…+120 min gleitend zum Modell (im Log-Raum)
            wm = float(np.clip((m_nc - 60) / 60.0, 0.0, 1.0))
            lm = np.log(np.nan_to_num(RR, nan=0.0) + 0.01)
            lr = np.where(np.isfinite(R), (1 - wm) * np.log(np.nan_to_num(R, nan=0.0) + 0.01) + wm * lm, lm)
            lr = wr * lr + (1 - wr) * lm
            # kräftige Schauer/Gewitter im Modell schon ab +15 min einsetzen und weiterführen
            dbz = field("DBZ_CMAX", q)
            konv = (np.nan_to_num(RR, nan=0.0) >= STUFEN[3])
            if dbz is not None:
                konv |= np.nan_to_num(G(dbz), nan=-99.0) >= KONV_DBZ
            if konv.any():
                try:                                       # Radaroptik: zerfranster Umriss + abgestufter Hof
                    import radar_textur as RT
                    import niederschlag_nach as NN
                    la_z, lo_z = NN.muster_koordinaten(GLAT, GLON, valid)
                    sd = NN.MUSTER_SEED                    # gleiches Muster wie sonst (Zwischenspeicher), 2. Probe versetzt
                    zell_mus = RT.muster_geo(la_z, lo_z, sd)
                    zell_mus2 = RT.muster_geo(la_z + 0.37, lo_z + 0.53, sd)
                    lr, zell_feld = NZ.zelle_einsetzen(lr, lm, konv, px_km, zell_mus, zell_mus2, NN.zug(GLAT, GLON))
                except Exception as e:  # noqa: BLE001
                    log("Zellen in Radaroptik fehlgeschlagen:", repr(e))
                    konv_s = gaussian_filter(konv.astype("float32"), 1.5) > 0.3
                    lr = np.where(konv_s, np.maximum(lr, lm), lr)
            rate = np.exp(lr) - 0.01
            rate[rate < 0.005] = 0.0
            quelle = "Radar-Nowcast" if wm == 0 else ("Radar/Modell" if wm < 1 else "Modell")
            if konv.any():
                quelle += " + Konvektion"
        else:
            rate = RR
        rate_roh = np.nan_to_num(rate, nan=0.0).astype("float32")
        if EU is not None:
            rate_roh = np.where(inside, w_ue * rate_roh + (1 - w_ue) * EU["rr"], EU["rr"]).astype("float32")
        rate = gaussian_filter(rate_roh, SIG)
        jetzt_formtreu = False
        # Verfahren S1 (Jetzt): außerhalb der Radarabdeckung radarartige Struktur statt glatter Modellsummen.
        # Erst nach Glättung und ICON-EU-Mischung, damit nichts Glattes übrig bleibt; randloser Übergang über 80 km,
        # die echte Radarstruktur läuft ins Muster weiter; Muster in festen Koordinaten (gleich wie im ICON-EU-Bild)
        if R is not None and off == 0:
            try:
                import radar_textur as RT
                w80 = 1.0 - sstep(np.clip(_gf(np.clip(rand(np.isfinite(R)) * px_km / 80.0, 0, 1), 4), 0, 1))
                import niederschlag_nach as NN
                seed = NN.MUSTER_SEED
                la_s, lo_s = NN.muster_koordinaten(GLAT, GLON, valid)
                # Satbild auf die Radarzeit verschoben; Konvektion aus Modell (WW) und Satbild
                bed, bed_zeit = NN.bedeckung_zu("d2", GLAT, GLON, valid)
                if bed is None:
                    bed, bed_zeit = NN.bedeckung_zu("eu", GLAT, GLON, valid)
                konv = NN.modell_konv(WW, rate, px_km)
                if EU is not None and "kw" in EU:
                    konv = np.where(inside, w_ue * konv + (1 - w_ue) * EU["kw"], EU["kw"]).astype(np.float32)
                bias = None
                if bed is not None:
                    zelle, KRs = NN.zellsignal(bed, px_km)
                    konv = np.maximum(konv, KRs)
                    bias = 1.2 * (2 * zelle - 1) * konv      # Schauer auf die Schauerwolken des Satbilds
                rate = RT.textur(rate, R, w80, px_km, seed, lat=la_s, lon=lo_s, konv=konv, bias=bias)
                rate_roh = rate
                log("Radartextur S1 eingesetzt")
                try:  # V28: Schauerwolken/wolkenfrei, stratiform flächig, Stufen ohne Sprung, Radar wie gemessen
                    rate = NN.nachbearbeiten(rate, px_km, w80, bed, seed=seed, konv=konv)
                    rate_roh = rate
                    jetzt_formtreu = True
                    log("Nachbearbeitung V28 eingesetzt, Satellit:", bed_zeit)
                except Exception as e:  # noqa: BLE001
                    log("Nachbearbeitung V28 fehlgeschlagen:", repr(e))
            except Exception as e:  # noqa: BLE001
                log("Radartextur S1 fehlgeschlagen:", repr(e))
        elif off > 0:
            # Prognose: gleiches Verfahren (S1 + V28 ohne Satellitenfilter)
            try:
                import radar_textur as RT
                import niederschlag_nach as NN
                if R is not None:
                    w80 = 1.0 - sstep(np.clip(_gf(np.clip(rand(np.isfinite(R)) * px_km / 80.0, 0, 1), 4), 0, 1))
                else:
                    w80 = np.ones(GLAT.shape, np.float32)
                # festes Muster, mit der Zugbahn verschoben (gleich wie im ICON-EU-Bild derselben Zeit)
                seed = NN.MUSTER_SEED
                la_s, lo_s = NN.muster_koordinaten(GLAT, GLON, valid)
                konv = NN.modell_konv(WW, rate, px_km)
                if EU is not None and "kw" in EU:
                    konv = np.where(inside, w_ue * konv + (1 - w_ue) * EU["kw"], EU["kw"]).astype(np.float32)
                # bis +60 min: Satbild mit der Zugbahn verschoben (Schauer auf Wolken, wolkenfrei ohne Schauer)
                bed, bias = None, None
                if off <= 60:
                    bed, _ = NN.bedeckung_zu("d2", GLAT, GLON, valid)
                    if bed is None:
                        bed, _ = NN.bedeckung_zu("eu", GLAT, GLON, valid)
                    if bed is not None:
                        zelle, KRs = NN.zellsignal(bed, px_km)
                        konv = np.maximum(konv, KRs)
                        bias = 1.2 * (2 * zelle - 1) * konv
                rate = RT.textur(rate, R, w80, px_km, seed, lat=la_s, lon=lo_s, konv=konv, bias=bias)
                rate = NN.nachbearbeiten(rate, px_km, w80, bed, seed=seed, konv=konv)
                rate_roh = rate
                jetzt_formtreu = True
            except Exception as e:  # noqa: BLE001
                log(f"Prognose +{off} min: Radartextur/V28 fehlgeschlagen:", repr(e))

        # Art: Modell-WW und Ratenanteile, sonst Temperatur
        w = np.nan_to_num(WW, nan=-1).astype(int)
        typ = np.zeros(GLAT.shape, dtype=np.int8)
        typ[T2 <= 1.5] = TYPEN.index("sleet")   # nur, wo RUC trocken ist (sonst entscheiden die RUC-Anteile)
        typ[T2 <= 0.5] = TYPEN.index("snow")
        with np.errstate(invalid="ignore", divide="ignore"):
            tot = np.where(RR > 0.02, RR, np.nan)
            snow_f = FR["PRS_GSP"] / tot
            grau_f = (FR["PRG_GSP"] + FR["PRH_GSP"]) / tot
        mp = RR > 0.02
        typ[mp & (snow_f < 0.2)] = TYPEN.index("rain")
        typ[mp & (snow_f >= 0.2) & (snow_f < 0.8)] = TYPEN.index("sleet")
        typ[mp & (snow_f >= 0.8)] = TYPEN.index("snow")
        typ[np.isin(w, [71, 73, 75, 77, 85, 86])] = TYPEN.index("snow")
        typ[np.isin(w, [56, 57, 66, 67])] = TYPEN.index("freezing")
        # Feinregeln (Schneeregen, Hagel/Graupel) nur, wo bis hierher Regen herauskommt: Schnee aus ICON-D2-RUC bleibt Schnee
        regen = typ == TYPEN.index("rain")
        typ[regen & np.isin(w, [68, 69, 83, 84])] = TYPEN.index("sleet")
        typ[regen & ((mp & (grau_f >= 0.5)) | (FR["PRH_GSP"] > 0.05) | np.isin(w, [96, 99]))] = TYPEN.index("hail")
        if off == 0 and hymec is not None:
            # Radar-Klassifikation (HYMEC) nur als Ergänzung: Wo ICON-D2-RUC Niederschlag rechnet, entscheidet RUC.
            # HYMEC klassifiziert in der Höhe und meldete z. B. am 01.01.2027 über Hamburg Schneeregen, während
            # RUC (Schneeanteil 0) und die Station Fuhlsbüttel (Regen, 2,2 °C) Regen hatten.
            hk = hymec  # Klassen auf dem Zielgitter
            for klassen, name in (((2, 3), "rain"), ((6,), "sleet"), ((7,), "snow")):
                typ[~mp & np.isin(hk, klassen)] = TYPEN.index(name)              # nur, wo RUC trocken ist
            typ[np.isin(hk, (4, 5))] = TYPEN.index("freezing")                   # gefrierender Regen immer (Glatteis)
            regen = typ == TYPEN.index("rain")
            typ[regen & np.isin(hk, (8, 9, 10))] = TYPEN.index("hail")           # Graupel/Hagel nur, wo Regen herauskam
        if zell_feld is not None:                   # Kernart der eingesetzten Zellen nach 850 hPa (Z1.T)
            try:
                typ = np.where(typ == TYPEN.index("rain"),        # Zellregeln nur, wo Regen herauskam
                               NZ.kern_art(typ, zell_feld, t850_gitter(valid), zell_mus, STUFEN, TYPEN, zell_mus2), typ).astype(np.int8)
            except Exception as e:  # noqa: BLE001
                log("Kernart fehlgeschlagen:", repr(e))
        if EU is not None:
            typ = np.where(inside, typ, EU["typ"]).astype(np.int8)
        anteil = np.stack([gaussian_filter((typ == ti).astype("float32"), SIG * 2) for ti in range(len(TYPEN))])
        if EU is not None:
            a_eu = np.stack([gaussian_filter((EU["typ"] == ti).astype("float32"), SIG * 2) for ti in range(len(TYPEN))])
            anteil = w_ue * anteil + (1 - w_ue) * a_eu
        anteil[TYPEN.index("freezing")] *= 2.0
        anteil[TYPEN.index("hail")] *= 2.0
        vor = typ
        typ = np.argmax(anteil, axis=0).astype(np.int8)
        typ[(vor == TYPEN.index("snow")) & np.isin(typ, [TYPEN.index("sleet"), TYPEN.index("hail")])] = TYPEN.index("snow")   # Glätten macht aus Schnee nichts anderes

        g_bild = (G_D2 if (G_D2 is not None and off <= 125) else (inside if EU is not None else w_d2)).astype("float32")
        rgba = niederschlag_rgba(rate, typ, g_bild, up=1.5,
                                 formtreu=jetzt_formtreu)
        # Hamburg-Ausschnitt fein: dort im groben Bild aussparen, damit nichts doppelt liegt
        try:
            fr = None
            if off == 0 and quelle == "Radar":
                try:
                    j0, j1, i0, i1 = HH_SL
                    fr, hxzeit = hx_regenrate_fein(((j1 - j0) * HH_FAKTOR, (i1 - i0) * HH_FAKTOR))
                    log("HX 250 m eingesetzt,", hxzeit.strftime("%H:%M UTC"))
                    # HX auf die Anzeigezeit weiterschieben (Zug aus dem Radar-Nowcast im Hamburger Ausschnitt)
                    if R is not None and alter > 0 and R00 is not None:
                        try:
                            import nowcast_zellen as NZ
                            from scipy.ndimage import shift as _shift
                            bx = (max(0, j0 // NZ.F - 40), j1 // NZ.F + 40, max(0, i0 // NZ.F - 40), i1 // NZ.F + 40)
                            dxk, dyk, resp = NZ.verschiebung_phase(R00, R, bx)
                            if resp < 0.05: raise ValueError("Zugrichtung unsicher (Güte %.2f)" % resp)
                            a_hx = ((now - hxzeit).total_seconds() / 60.0 + VORLAUF) / float(alter)
                            sy, sx = dyk * NZ.F * HH_FAKTOR * a_hx, dxk * NZ.F * HH_FAKTOR * a_hx
                            ok_ = np.isfinite(fr)
                            fr2 = _shift(np.nan_to_num(fr, nan=0.0), (sy, sx), order=1, mode="nearest")
                            ok2 = _shift(ok_.astype(np.float32), (sy, sx), order=1, mode="nearest") > 0.5
                            fr = np.where(ok2, fr2, np.nan).astype(np.float32)
                            log("HX weitergeschoben um %.1f km Ost / %.1f km Süd (Güte %.2f)" % (sx * px_km / HH_FAKTOR, sy * px_km / HH_FAKTOR, resp))
                        except Exception as e:  # noqa: BLE001
                            log("HX weiterschieben fehlgeschlagen:", repr(e))
                except Exception as e:  # noqa: BLE001
                    log("HX nicht verfügbar:", repr(e))
            hh = hh_niederschlag(rate_roh, anteil, fr, w_radar=(wr if R is not None else None))
            save_png_pal(hh, f"precip_hh_{n}.png")
            j0, j1, i0, i1 = HH_SL
            f_ = rgba.shape[0] / GLAT.shape[0]
            rgba[int(j0 * f_):int(j1 * f_), int(i0 * f_):int(i1 * f_), 3] = 0
            hh_ok = True
        except Exception as e:  # noqa: BLE001
            log("Feinausschnitt fehlgeschlagen:", repr(e))
            hh_ok = False
        save_png_pal(rgba, f"precip_{n}.png")

        # Wolken wie WetterOnline: grau, je dichter desto deckender
        cl0 = clct[cidx] / 100.0
        if EU is not None:
            # Lücken im D2-Gitter (Gebietsrand) mit ICON-EU füllen statt mit 0 – sonst dunkle Linie im Übergang
            cl0 = np.where(np.isfinite(cl0), cl0, EU["cl"])
            cl0 = np.where(cin, w_uec * cl0 + (1 - w_uec) * EU["cl"], EU["cl"])
        else:
            cl0 = np.where(cin, np.nan_to_num(cl0, nan=0.0), 0.0)
        if SAT is not None:
            # bis 30 min nach der Satellitenzeit ganz Messung, dann bis +150 min linear ins Modell
            alt = (valid - SAT["zeit"]).total_seconds() / 60
            ws = float(np.clip((150 - alt) / 120, 0, 1))
            if ws > 0:
                wk = ws * SAT["w"]
                cl0 = wk * SAT["cl"] + (1 - wk) * cl0
        cl = np.clip(gaussian_filter(cl0, 1.0), 0, 1)
        # Darstellung wie die Satellitenwolken: doppelte Auflösung, geschärfte Ränder
        gw_ = (cin if EU is not None else w_d2c).astype("float32")
        # Testebene: Modellbedeckung unbearbeitet (weiß, Deckkraft = Bedeckungsgrad)
        if (valid - now).total_seconds() <= 4 * 3600:
            roh = np.zeros(cl0.shape + (4,), np.uint8); roh[..., :3] = 255
            roh[..., 3] = (np.clip(cl0, 0, 1) * 230 * gw_).astype(np.uint8)
            save_png(roh, f"clouds_roh_{n}.png")
            # Testebene: hohe Wolken (Cirrus, CLCH) für Schleier-Versuche
            try:
                hc = field("CLCH", h1)
                if hc is not None:
                    hc0 = np.where(cin, np.nan_to_num(hc[cidx], nan=0.0) / 100.0, 0.0)
                    rh = np.zeros(hc0.shape + (4,), np.uint8); rh[..., :3] = 255
                    rh[..., 3] = (np.clip(hc0, 0, 1) * 230 * gw_).astype(np.uint8)
                    save_png(rh, f"clouds_hoch_roh_{n}.png")
            except Exception as e:  # noqa: BLE001
                log("CLCH nicht verfügbar:", repr(e))
        # Cirrus-Schleier: hohe Wolken (CLCH) zwischen den vollen Stunden interpoliert; Faserrichtung aus dem
        # Bodenwind, um 40° nach rechts gedreht (Näherung für den Wind in Cirrus-Höhe)
        hc_, ww_ = None, None
        try:
            h_1, h_2 = field("CLCH", h1), (field("CLCH", h1 + 60) if a > 0.01 else None)
            if h_1 is not None:
                hcv = (1 - a) * h_1 + a * h_2 if h_2 is not None else h_1
                hc_ = np.where(cin, np.nan_to_num(hcv[cidx], nan=0.0) / 100.0, 0.0)
            uu, vv = field("U_10M", h), field("V_10M", h)
            if uu is not None and vv is not None:
                wk = np.arctan2(-np.nan_to_num(vv), np.nan_to_num(uu))        # Bildkoordinaten (y nach unten)
                # Achse im Bild (im Uhrzeigersinn positiv), +40° = nach rechts gedreht; cv2 dreht gegen den Uhrzeigersinn
                ww_ = -(float(np.degrees(0.5 * np.arctan2(np.nanmean(np.sin(2 * wk)), np.nanmean(np.cos(2 * wk))))) + 40.0)
        except Exception as e:  # noqa: BLE001
            log("Cirrus nicht verwendet:", repr(e))
        save_webp(wolken_echt(cl, gw_, up=1.0, hc=hc_, wind_winkel=ww_, km_px=1.44), f"clouds_{n}.webp")

        # Datentextur für die Wolkenstruktur-Varianten im Browser: R = Bedeckung (wie oben), G = Konvektion
        try:
            def konv(x):
                xi = np.nan_to_num(x, nan=-1).astype(int)
                return np.where(np.isin(xi, [95, 96, 97, 98, 99]), 1.0, np.where(np.isin(xi, [80, 81, 82, 83, 84, 85, 86]), 0.55, 0.0))
            kv = konv(ww1) if (ww2 is None or a <= 0.01) else (1 - a) * konv(ww1) + a * konv(ww2)
            kv0 = kv[cidx]
            if EU is not None and "kv" in EU:
                kv0 = np.where(cin, w_uec * kv0 + (1 - w_uec) * EU["kv"], EU["kv"])
            else:
                kv0 = np.where(cin, kv0, 0.0)
            kv0 = np.clip(gaussian_filter(kv0.astype("float32"), 1.0) * 1.5, 0, 1)
            kt = np.zeros(CLAT_.shape + (4,), dtype=np.uint8)
            kt[..., 0] = (cl * 255).astype(np.uint8)
            kt[..., 1] = (kv0 * 255).astype(np.uint8)
            kt[..., 3] = np.where(cin | (EU is not None), 255, 0).astype(np.uint8)
            save_png(kt, f"konv_{n}.png")
        except Exception as e:  # noqa: BLE001
            log("Konvektionstextur fehlgeschlagen:", repr(e))


        # Nebel: Anteil (zeitlich interpoliert) weichzeichnen, weicher Außenrand statt harter Pixelkante
        f0 = np.where(inside, fogf[idx], 0.0).astype("float32")
        if EU is not None:
            # EU-Nebelanteil ist schon geglättet; D2 erst glätten, dann mischen
            f0 = np.where(inside, w_ue * gaussian_filter(f0, SIG * 1.8) + (1 - w_ue) * EU["fog"], EU["fog"])
            ff = gaussian_filter(f0.astype("float32"), 1.0)
        else:
            ff = gaussian_filter(f0, SIG * 1.8)
        # Satellitennebel (Nebel-RGB, nachts; sat.py): gleiche Skala 0..1, zum Modellnebel addieren, dann ein
        # gemeinsamer weicher Rand. Bis 1 h nach der Satellitenzeit voll, bis +3 h ausgeblendet.
        if SATN is not None:
            try:
                alt_n = (valid - SATN["zeit"]).total_seconds() / 60
                wsn = 1.0 if alt_n <= 60 else max(0.0, (180 - alt_n) / 120)
                if wsn > 0 and alt_n >= -15:
                    kn = int(np.clip(round(alt_n / 15), 0, SATN["f"].shape[0] - 1))
                    sn = SATN["auf"](SATN["f"][kn])
                    ff = np.clip(ff + wsn * _gf(sn, 1.5), 0, 1)
            except Exception as e:  # noqa: BLE001
                log("Satellitennebel nicht verwendet:", repr(e))
        edge = np.clip((ff - 0.25) / 0.35, 0.0, 1.0)
        edge = edge * edge * (3 - 2 * edge)                     # smoothstep
        rgba = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
        rgba[..., 0], rgba[..., 1], rgba[..., 2] = 255, 214, 10
        rgba[..., 3] = (edge * 175 * (D2R if EU is not None else w_d2)).astype(np.uint8)
        save_png(rgba, f"fog_{n}.png")

        # Sturmböen (Modell ICON-D2-RUC): Pfeile auf 0,15°-Raster
        vmax, u10, v10 = field("VMAX_10M", h), field("U_10M", h), field("V_10M", h)
        pts = boeen_punkte(lat, lon, vmax * 3.6, u10, v10, 0.35, lambda la, lo: LON0 <= lo <= LON1 and LAT0 <= la <= LAT1) if all(x is not None for x in (vmax, u10, v10)) else []
        json.dump(pts, open(os.path.join(OUT, f"wind_{n}.json"), "w"), separators=(",", ":"))
        try:                                               # Böen als Farbflächen (halbe Auflösung reicht)
            if vmax is not None:
                sl2 = (slice(None, None, 2), slice(None, None, 2))
                gw2 = (inside if EU is not None else w_d2)[sl2].astype("float32")
                save_png(boeen_rgba(np.nan_to_num(vmax[idx[sl2]], nan=0.0) * 3.6, gw2), f"boeen_{n}.png")
        except Exception as e:  # noqa: BLE001
            log("Böenflächen fehlgeschlagen:", repr(e))

        # Nebel für Ortstexte aus derselben Fläche wie die Karte (inkl. Satellitennebel), Ortsbereich ±5 km
        try:
            import cv2 as _cv2
            _r = max(1, int(round(5.0 / (111.32 * float(abs(GLON[0, 1] - GLON[0, 0])) * 0.6))))
            ff_ort = _cv2.dilate(ff.astype(np.float32), np.ones((2 * _r + 1, 2 * _r + 1), np.uint8))
        except Exception:  # noqa: BLE001
            ff_ort = ff
        for o in orte:
            if o["_aussen"]:
                e = eu_orte.get(o["name"], {})
                o["temp"].append(e.get("temp", {}).get(eu_key))
                o["zustand"].append(e.get("zustand", {}).get(eu_key))
                o["schnee"].append(e.get("schnee", {}).get(eu_key))
                continue
            k = o["_k"]
            j, i = o["_ji"]
            t = float(t2m[k])
            r_here = float(rate[j, i])
            if r_here >= STARK and t > 0:
                t = max(t - 1.0, 0.0)
            boe = float(vmax[k]) * 3.6 if vmax is not None and np.isfinite(vmax[k]) else 0.0
            z = ZUSTAENDE[int(zustand_index(int(typ[j, i]), r_here, float(np.nan_to_num(clct[k])), float(ff_ort[j, i]) >= 0.37,
                                            boe, sonnenhoehe_grad(o["lat"], o["lon"], valid) < -1))]
            o["temp"].append(round(t, 1))
            o["zustand"].append(z)
            sh = float(hsnow[k]) * 100.0 if hsnow is not None and np.isfinite(hsnow[k]) else None   # m -> cm
            o["schnee"].append(int(round(sh)) if sh is not None and sh >= 0.5 else 0)

        # Wetterraster für weitere Orte (Ortsverzeichnis der Karte): jede 4. Bildzeile/-spalte,
        # R = (Temperatur + 50) * 2, G = Zustand (Index in ZUSTAENDE), A = 255 im ICON-D2-Gebiet
        try:
            sl = (slice(None, None, 4), slice(None, None, 4))
            k4 = idx[sl]
            tt = np.nan_to_num(t2m[k4], nan=-99.0)
            rr4 = rate[sl]
            tt = np.where((rr4 >= STARK) & (tt > 0), np.maximum(tt - 1.0, 0.0), tt)
            cc = np.nan_to_num(clct[k4], nan=0.0)
            bo4 = np.nan_to_num(vmax[k4], nan=0.0) * 3.6 if vmax is not None else np.zeros(k4.shape)
            zc = zustand_index(typ[sl].astype(int), rr4, cc, np.nan_to_num(ff[sl], nan=0.0) >= 0.37, bo4,
                               sonnenhoehe_grad(GLAT[sl], GLON[sl], valid) < -1)
            wx = np.zeros(k4.shape + (4,), dtype=np.uint8)
            wx[..., 0] = np.clip(np.round((tt + 50.0) * 2.0), 0, 254).astype(np.uint8)
            wx[..., 1] = zc.astype(np.uint8)
            wx[..., 2] = schnee_code(hsnow[k4] * 100.0 if hsnow is not None else np.zeros(k4.shape))
            wx[..., 3] = np.where(inside[sl] & (tt > -98), 255, 0).astype(np.uint8)
            save_png(wx, f"wx_{n}.png")
        except Exception as e:  # noqa: BLE001
            log("Wetterraster fehlgeschlagen:", repr(e))
        min_anz = int(round((valid - basis5).total_seconds() / 60))       # Anzeige: 0, 15, 30 … ab dem Jetzt-Bild
        _erg["schritt"] = ({"hh": hh_ok, "n": n, "min": min_anz, "zeit": valid.isoformat(), "quelle": quelle, "eu": eu_key})
        log("Schritt +%d min fertig (%s, Modell +%d min)" % (off, quelle, h))
        if cachebar:
            try:
                os.makedirs(sdir, exist_ok=True)
                for muster in DATEIEN:
                    q_ = os.path.join(OUT, muster.format(n=n))
                    if os.path.exists(q_):
                        shutil.copyfile(q_, os.path.join(sdir, muster.replace("_{n}", "")))
                json.dump({"schritt": {"hh": hh_ok, "zeit": valid.isoformat(), "quelle": quelle, "eu": eu_key},
                           "orte": [[o["temp"][-1], o["zustand"][-1], o["schnee"][-1]] for o in orte]},
                          open(os.path.join(sdir, "schritt.json"), "w", encoding="utf-8"))
                _erg["neu"] = 1
            except Exception as e:  # noqa: BLE001
                log("Zwischenspeicher schreiben fehlgeschlagen:", repr(e))
        return _fertig(_erg)

    def _fertig(erg):
        # Ortswerte dieses Schritts herausnehmen; eingefügt wird danach in der Reihenfolge der Schritte
        a = erg.pop("L")
        erg["orte"] = [(o["temp"][a:], o["zustand"][a:], o["schnee"][a:]) for o in orte]
        for o in orte:
            del o["temp"][a:], o["zustand"][a:], o["schnee"][a:]
        return erg

    anzahl = max(1, min(int(os.environ.get("HHW_KARTE_PARALLEL", "1") or 1), len(aufgaben)))
    t_par = time.time()
    if anzahl > 1:
        import multiprocessing as _mp
        _PARALLEL[0] = _schritt
        try:
            with _mp.get_context("fork").Pool(anzahl, maxtasksperchild=1) as pool:
                roh = pool.starmap(_parallel_schritt, aufgaben, chunksize=1)
            for _e, zeilen, neu_grib in roh:
                LOG.extend(zeilen)
                GRIB_NEU[0] += neu_grib
            ergebnisse = [_e for _e, _, _ in roh]
        except Exception as e:  # noqa: BLE001
            log("Parallelrechnung fehlgeschlagen, rechne nacheinander:", repr(e))
            anzahl = 1
    if anzahl == 1:
        ergebnisse = [_schritt(n, valid) for n, valid in aufgaben]
    for _e in ergebnisse:
        if _e is None:
            continue
        for o, (tt_, zz_, ss_) in zip(orte, _e["orte"]):
            o["temp"] += tt_
            o["zustand"] += zz_
            o["schnee"] += ss_
        schritte.append(_e["schritt"])
        cache_treffer += _e["treffer"]
        cache_neu += _e["neu"]
    log(f"Zeitschritte: {len(schritte)} in {time.time() - t_par:.0f} s mit {anzahl} Prozess(en)")

    log(f"Zwischenspeicher {ckey}: {cache_treffer} Schritte übernommen, {cache_neu} neu gerechnet")
    if cache_neu or GRIB_NEU[0] > 20:
        open(os.path.join(D2CACHE, "NEU"), "w").write(str(cache_neu))

    # Nächster Niederschlag je Ort in den kommenden 6 h: Radar-Nowcast (5 min) bis +120 min, danach Modell (15 min)
    def art(k, minutes):
        lead = (now + dt.timedelta(minutes=minutes) - t0).total_seconds() / 60
        q = int(round(lead / 15.0)) * 15
        hh = max(60, int(math.floor(lead / 60.0 + 0.5)) * 60)
        wwf, t2f = field("WW", hh), field("T_2M", hh)
        wk = int(wwf[k]) if wwf is not None and np.isfinite(wwf[k]) else -1
        if wk in (56, 57, 66, 67):
            return "gefrierender Regen"
        r = {v: (field(v, q)[k] * 3600 if field(v, q) is not None else 0.0) for v in ("PRR_GSP", "PRS_GSP", "PRG_GSP", "PRH_GSP")}
        tot = sum(r.values())
        if tot > 0.02:
            sf = r["PRS_GSP"] / tot
            if sf >= 0.8:
                return "Schnee"
            if sf >= 0.2:
                return "Schneeregen"
            return "Hagel/Graupel" if (r["PRG_GSP"] + r["PRH_GSP"]) / tot >= 0.5 else "Regen"
        t = float(t2f[k]) - 273.15 if t2f is not None else 5.0
        return "Schnee" if t <= 0.5 else "Schneeregen" if t <= 1.5 else "Regen"

    innen = [o for o in orte if not o["_aussen"]]
    offen = {id(o): None for o in innen}
    if radar:
        for m in range(0, 121, 5):
            werte = radar.punkte(m, [o["lat"] for o in innen], [o["lon"] for o in innen])
            if werte is None:
                continue
            for o, v in zip(innen, werte):
                if offen[id(o)] is None and np.isfinite(v) and v >= STUFEN[0]:
                    basis = radar.zeit or now  # Nowcast läuft ab der Radarzeit
                    mm = max(0, int(round(((basis + dt.timedelta(minutes=m)) - now).total_seconds() / 60)))
                    offen[id(o)] = (mm, art(o["_k"], mm))
    for m in range(135, 361, 15):
        lead = (now + dt.timedelta(minutes=m) - t0).total_seconds() / 60
        if lead > 27 * 60:
            break
        q = int(round(lead / 15.0)) * 15
        fr = [field(v, q) for v in ("PRR_GSP", "PRS_GSP", "PRG_GSP", "PRH_GSP")]
        if any(x is None for x in fr):
            continue
        tot = sum(fr) * 3600
        for o in innen:
            if offen[id(o)] is None and tot[o["_k"]] >= STUFEN[0]:
                offen[id(o)] = (m, art(o["_k"], m))
    for o in orte:
        if id(o) not in offen:  # außerhalb ICON-D2: keine Minutenangabe möglich
            o.pop("_k"), o.pop("_ji"), o.pop("_aussen")
            continue
        n_ = offen[id(o)]
        o["naechster"] = None if n_ is None else {"zeit": (now + dt.timedelta(minutes=n_[0])).isoformat(), "min": n_[0], "art": n_[1]}
        o.pop("_k")
        o.pop("_ji")
        o.pop("_aussen")
    json.dump(orte, open(os.path.join(OUT, "orte.json"), "w", encoding="utf-8"), ensure_ascii=False)

    # Prüfung der Modelltemperatur an DWD-Stationen (aktuelle Stunde)
    t_now = field("T_2M", max(60, int(math.floor((now - t0).total_seconds() / 3600 + 0.5)) * 60))
    pruef = []
    for sid, name, la, lo in STATIONEN:
        try:
            obs, ot = station_temp(sid)
        except Exception as e:  # noqa: BLE001
            log("Station", sid, e)
            obs, ot = None, None
        _, k = tree.query(xyz(la, lo))
        mod = float(t_now[k]) - 273.15
        pruef.append({"id": sid, "name": name, "gemessen": obs, "zeit": ot.isoformat() if ot else None,
                      "modell": round(mod, 1), "diff": None if obs is None else round(mod - obs, 1)})
    diffs = [p["diff"] for p in pruef if p["diff"] is not None]
    bias = round(float(np.mean(diffs)), 2) if diffs else None
    mae = round(float(np.mean(np.abs(diffs))), 2) if diffs else None
    log("Temperaturprüfung: mittlere Abweichung", bias, "K, mittlerer Betrag", mae, "K,", len(diffs), "Stationen")

    meta = {
        "erstellt": now.isoformat(),
        "modelllauf": t0.isoformat(),
        "radarzeit": radar.zeit.isoformat() if radar and radar.zeit else None,
        "radar_voraus_min": alter,
        "schritte": schritte,
        "bounds": [[LON0, LAT1], [LON1, LAT1], [LON1, LAT0], [LON0, LAT0]],
        "hh_bounds": HH_BOUNDS,
        "stufen_mm_h": STUFEN,
        "stufen_namen": STUFEN_NAMEN,
        "zustaende": ZUSTAENDE,
        "palette": PALETTE,
        "pruefung": {"bias_K": bias, "mae_K": mae, "stationen": pruef},
        "eu": json.load(open(os.path.join(OUT, "eu", "meta.json"), encoding="utf-8")) if os.path.exists(os.path.join(OUT, "eu", "meta.json")) else None,
        "sat": {"zeit": SAT["zeit"].isoformat(), "quelle": "EUMETSAT Meteosat GeoColour"} if SAT is not None else None,
        "log": LOG[-60:],
    }
    json.dump(meta, open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log("fertig:", len(schritte), "Zeitschritte")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        log("FEHLER:", repr(e))
        sys.exit(1)
