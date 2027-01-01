"""Echte Stationsmeldungen: Abruf, 10-Stunden-Verlauf (SQLite, 10-Minuten-Takt) und ergänzte Niederschlagsechos.

Quellen
- DWD Open Data, 10-Minuten-Niederschlag "now" (Deutschland, ca. 480 Stationen, RWS_10 in mm je 10 min)
- METAR der Flughäfen (aviationweather.gov, NOAA), ganz Europa, Wettergeschehen (wxString), meist alle 30 min

Ergebnis (im Ordner site/stationen)
- verlauf.json : letzte 10 h je Station im 10-Minuten-Raster (Niederschlag mm/10 min bzw. Meldung)
- aktuell.json : neueste Meldung je Station
- echo_d2.png / echo_eu.png / echo.json : Niederschlagsechos in dunklen Grautönen (Testdarstellung) dort,
  wo eine Station aktuell Niederschlag meldet, die Karte (Radar/Modell) im Umkreis aber keinen zeigt.
Die Datenbank (stationen/stationen.db) wird im Workflow über den Cache von Lauf zu Lauf weitergegeben.
"""
import datetime as dt
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor

import urllib.parse
import urllib.request

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
DBDIR = os.path.join(HERE, "..", "stationen")
SITE = os.path.join(HERE, "..", "site")
ZIEL = os.path.join(SITE, "stationen")
DWD10 = "https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/10_minutes/precipitation/now/"
METAR = "https://aviationweather.gov/api/data/metar"
EU_BOX = (-23.5, 45.0, 29.5, 70.5)          # wie ICON-EU auf der Karte
STUNDEN = 10
TAKT = 600                                  # 10 min
UA = {"User-Agent": "boettcher.science Wetterkarte (Hamburg-Wetter)"}


def holen(url, params=None, timeout=40):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read()


def log(*a):
    print("stationen:", *a, flush=True)


def slot(t):
    return int(t // TAKT * TAKT)


def db_oeffnen():
    os.makedirs(DBDIR, exist_ok=True)
    con = sqlite3.connect(os.path.join(DBDIR, "stationen.db"))
    con.executescript("""
        CREATE TABLE IF NOT EXISTS station (quelle TEXT, id TEXT, name TEXT, lat REAL, lon REAL, PRIMARY KEY (quelle, id));
        CREATE TABLE IF NOT EXISTS messung (quelle TEXT, id TEXT, t INTEGER, rr10 REAL, ww TEXT, art TEXT, staerke INTEGER,
                                            PRIMARY KEY (quelle, id, t));
        CREATE TABLE IF NOT EXISTS info (k TEXT PRIMARY KEY, v TEXT);
    """)
    return con


def info(con, k, v=None):
    if v is None:
        r = con.execute("SELECT v FROM info WHERE k=?", (k,)).fetchone()
        return r[0] if r else None
    con.execute("INSERT OR REPLACE INTO info VALUES (?,?)", (k, str(v)))


# ---------------------------------------------------------------- METAR (Europa)
PRECIP = re.compile(r"^(-|\+|VC)?(MI|PR|BC|DR|BL|SH|TS|FZ)*((DZ|RA|SN|SG|IC|PL|GR|GS|UP)+)$")


def metar_wetter(wx):
    """wxString -> (art, staerke 1..3, Kurztext) oder (None, 0, Text)."""
    if not wx:
        return None, 0, ""
    best = (None, 0)
    for tok in wx.split():
        m = PRECIP.match(tok)
        if not m or (m.group(1) == "VC"):
            continue
        ph = m.group(3)
        st = 1 if m.group(1) == "-" else 3 if m.group(1) == "+" else 2
        if ph == "DZ":
            st = 1
        if "FZ" in tok:
            art = "freezing"
        elif "GR" in ph or "GS" in ph:
            art = "hail"
        elif ("SN" in ph or "SG" in ph) and ("RA" in ph or "DZ" in ph) or "PL" in ph:
            art = "sleet"
        elif "SN" in ph or "SG" in ph or "IC" in ph:
            art = "snow"
        else:
            art = "rain"
        if st > best[1]:
            best = (art, st)
    return best[0], best[1], wx


def metar_holen(con):
    lo0, lo1, la0, la1 = EU_BOX
    # die Schnittstelle liefert höchstens 400 Meldungen je Abfrage: Europa in Felder teilen
    daten, gesehen = [], set()
    for a in np.linspace(la0, la1, 5)[:-1]:
        for b in np.linspace(lo0, lo1, 6)[:-1]:
            a1, b1 = a + (la1 - la0) / 4, b + (lo1 - lo0) / 5
            try:
                teil = json.loads(holen(METAR, {"bbox": f"{a:.2f},{b:.2f},{a1:.2f},{b1:.2f}", "format": "json", "hours": 2}) or b"[]")
            except Exception as e:  # noqa: BLE001
                log("METAR-Feld fehlgeschlagen:", repr(e)); continue
            if len(teil) >= 400:
                log(f"METAR: Feld {a:.0f}/{b:.0f} hat 400 Meldungen (evtl. gekappt)")
            for d in teil:
                k = (d.get("icaoId"), d.get("obsTime"))
                if k not in gesehen:
                    gesehen.add(k); daten.append(d)
    n = 0
    for d in daten:
        try:
            sid = d.get("icaoId")
            t = d.get("obsTime")
            if isinstance(t, str):
                t = dt.datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp()
            if not sid or t is None or d.get("lat") is None:
                continue
            art, st, txt = metar_wetter(d.get("wxString") or "")
            con.execute("INSERT OR REPLACE INTO station VALUES ('metar',?,?,?,?)", (sid, d.get("name") or sid, float(d["lat"]), float(d["lon"])))
            con.execute("INSERT OR REPLACE INTO messung VALUES ('metar',?,?,?,?,?,?)", (sid, slot(t), None, txt, art, st))
            n += 1
        except Exception:  # noqa: BLE001
            continue
    log(f"METAR: {len(daten)} Meldungen, {n} gespeichert")


# ---------------------------------------------------------------- DWD 10-Minuten-Niederschlag (Deutschland)
def dwd_stationen(con):
    """Stationsliste (Koordinaten) aus der Beschreibungsdatei, einmal am Tag."""
    if info(con, "dwd_liste") == dt.date.today().isoformat():
        return
    idx = holen(DWD10).decode("latin-1")
    m = re.search(r'href="([^"]*Beschreibung_Stationen[^"]*\.txt)"', idx)
    if not m:
        log("DWD: Stationsliste nicht gefunden"); return
    txt = holen(DWD10 + m.group(1)).decode("latin-1")
    n = 0
    for z in txt.splitlines()[2:]:
        p = z.split()
        if len(p) < 7 or not p[0].isdigit():
            continue
        try:
            sid, lat, lon = p[0].zfill(5), float(p[4]), float(p[5])
        except ValueError:
            continue
        name = " ".join(p[6:-2]) if len(p) > 8 else p[6]
        con.execute("INSERT OR REPLACE INTO station VALUES ('dwd',?,?,?,?)", (sid, name, lat, lon)); n += 1
    info(con, "dwd_liste", dt.date.today().isoformat())
    log(f"DWD: Stationsliste {n} Stationen")


def dwd_holen(con):
    jetzt = time.time()
    letzt = float(info(con, "dwd_abruf") or 0)
    if jetzt - letzt < 9 * 60:
        log("DWD: letzter Abruf vor < 10 min, übersprungen"); return
    dwd_stationen(con)
    idx = holen(DWD10).decode("latin-1")
    dateien = sorted(set(re.findall(r'href="(10minutenwerte_nieder_\d+_now\.zip)"', idx)))
    grenze = slot(jetzt - STUNDEN * 3600)

    def eine(name):
        try:
            zf = zipfile.ZipFile(io.BytesIO(holen(DWD10 + name, timeout=30)))
            prod = [n for n in zf.namelist() if n.startswith("produkt")]
            if not prod:
                return []
            zeilen = zf.read(prod[0]).decode("latin-1").splitlines()
            kopf = [k.strip().upper() for k in zeilen[0].split(";")]
            iz, ir = kopf.index("MESS_DATUM"), kopf.index("RWS_10")
            iid = kopf.index("STATIONS_ID")
            aus = []
            for z in zeilen[-80:]:              # 80 x 10 min > 10 h
                p = [x.strip() for x in z.split(";")]
                if len(p) <= ir or not p[iz].isdigit():
                    continue
                t = dt.datetime.strptime(p[iz][:12], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc).timestamp()
                v = float(p[ir])
                if t < grenze or v < 0:          # -999: fehlt
                    continue
                aus.append((p[iid].zfill(5), int(t), v))
            return aus
        except Exception:  # noqa: BLE001
            return None

    with ThreadPoolExecutor(16) as pool:
        erg = list(pool.map(eine, dateien))
    n = fehl = 0
    for e in erg:
        if e is None:
            fehl += 1; continue
        for sid, t, v in e:
            con.execute("INSERT OR REPLACE INTO messung VALUES ('dwd',?,?,?,?,?,?)", (sid, t, v, None, None, 2 if v >= 0.5 else 1 if v > 0 else 0))
            n += 1
    info(con, "dwd_abruf", jetzt)
    log(f"DWD: {len(dateien)} Dateien, {n} Werte, {fehl} Fehler")


# ---------------------------------------------------------------- Ausgabe
def verlauf_schreiben(con):
    os.makedirs(ZIEL, exist_ok=True)
    jetzt = time.time()
    t1 = slot(jetzt); t0 = t1 - STUNDEN * 3600 + TAKT
    zeiten = list(range(t0, t1 + 1, TAKT))
    st = {f"{q}:{i}": (n, la, lo) for q, i, n, la, lo in con.execute("SELECT quelle,id,name,lat,lon FROM station")}
    reihen, akt = {}, {}
    for q, i, t, rr, ww, art, s in con.execute("SELECT quelle,id,t,rr10,ww,art,staerke FROM messung WHERE t>=? ORDER BY t", (t0,)):
        k = f"{q}:{i}"
        if k not in st:
            continue
        r = reihen.setdefault(k, [None] * len(zeiten))
        j = (t - t0) // TAKT
        if 0 <= j < len(zeiten):
            r[j] = round(rr, 2) if q == "dwd" else (ww or "")
        akt[k] = {"t": t, "rr10": rr, "ww": ww, "art": art, "st": s}
    json.dump({"takt_min": 10, "zeiten": [dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ") for t in zeiten],
               "stationen": {k: {"name": st[k][0], "lat": st[k][1], "lon": st[k][2]} for k in reihen},
               "werte": reihen}, open(os.path.join(ZIEL, "verlauf.json"), "w"), separators=(",", ":"), ensure_ascii=False)
    json.dump({k: dict(v, name=st[k][0], lat=st[k][1], lon=st[k][2]) for k, v in akt.items()},
              open(os.path.join(ZIEL, "aktuell.json"), "w"), separators=(",", ":"), ensure_ascii=False)
    log(f"Verlauf: {len(reihen)} Stationen, {len(zeiten)} Zeitschritte")
    return st, akt


def merc(la):
    return math.log(math.tan(math.pi / 4 + math.radians(la) / 2))


class Raster:
    """Bild (PNG mit Alpha) mit Mercator-Grenzen [[W,N],[E,N],[E,S],[W,S]]."""
    def __init__(self, pfad, b, w=None):
        self.b = b
        self.lo0, self.la1, self.lo1, self.la0 = b[0][0], b[0][1], b[1][0], b[2][1]
        if pfad:
            self.a = np.asarray(Image.open(pfad).convert("RGBA"))[..., 3]
            self.h, self.w = self.a.shape
        else:
            self.w = w
            self.h = int(round(w * (merc(self.la1) - merc(self.la0)) / math.radians(self.lo1 - self.lo0)))
            self.a = None

    def drin(self, la, lo):
        return self.lo0 <= lo <= self.lo1 and self.la0 <= la <= self.la1

    def px(self, la, lo):
        return ((lo - self.lo0) / (self.lo1 - self.lo0) * self.w,
                (merc(self.la1) - merc(la)) / (merc(self.la1) - merc(self.la0)) * self.h)

    def km_px(self, la):
        return (self.lo1 - self.lo0) / self.w * 111.32 * math.cos(math.radians(la))

    def max_um(self, la, lo, km):
        x, y = self.px(la, lo); r = max(1, int(km / self.km_px(la)))
        x, y = int(x), int(y)
        if self.a is None or not (0 <= x < self.w and 0 <= y < self.h):
            return 0
        return int(self.a[max(0, y - r):y + r + 1, max(0, x - r):x + r + 1].max())


RAD_KM = 17.0
PX_KM = 0.2                                    # 200 m


def art_aus_temperatur(temp_raster, la, lo):
    for R, im in temp_raster:
        if not R.drin(la, lo):
            continue
        h, w = im.shape[:2]
        x = int((lo - R.lo0) / (R.lo1 - R.lo0) * w); y = int((merc(R.la1) - merc(la)) / (merc(R.la1) - merc(R.la0)) * h)
        x, y = min(max(x, 0), w - 1), min(max(y, 0), h - 1)
        if im[y, x, 3] < 128:
            continue
        t = im[y, x, 0] / 2.0 - 50.0
        return "snow" if t <= 0.5 else "sleet" if t <= 1.5 else "rain"   # Schneeregen erst ab 1,5 °C abwärts (Fuhlsbüttel: Regen bei 2,2 °C)
    return "rain"


def konturen(vektor, palette, stufen, faktor=1.0, versatz=None, deckkraft=0.92):
    """Gefüllte Konturen (GeoJSON) der Echofelder in den Radarfarben, je Stufe ein Band."""
    import contourpy
    feats = []
    for i, e in enumerate(vektor):
        f = e["f"] * faktor
        if f.max() < stufen[0]:
            continue
        n = f.shape[0]; c0 = n // 2
        la, lo = e["la"], e["lo"]
        if versatz is not None:
            dlo, dla = versatz[i]; la, lo = la + dla, lo + dlo
        kx = PX_KM / (111.32 * math.cos(math.radians(la))); ky = PX_KM / 110.57
        gen = contourpy.contour_generator(z=np.pad(f, 1), fill_type=contourpy.FillType.OuterOffset)
        farben = palette.get(e["art"]) or palette["rain"]
        for si in range(len(stufen)):
            unten = stufen[si]; oben = stufen[si + 1] if si + 1 < len(stufen) else 1e9
            if f.max() < unten:
                break
            punkte, offs = gen.filled(unten, oben)
            polys = []
            for pts, of in zip(punkte, offs):
                ringe = []
                for r0, r1 in zip(of[:-1], of[1:]):
                    ring = pts[r0:r1]
                    if len(ring) < 4:
                        continue
                    xs = lo + (ring[:, 0] - 1 - c0) * kx; ys = la - (ring[:, 1] - 1 - c0) * ky
                    ringe.append([[round(float(a), 5), round(float(b), 5)] for a, b in zip(xs, ys)])
                if ringe:
                    polys.append(ringe)
            if polys:
                feats.append({"type": "Feature", "properties": {"c": farben[min(si, len(farben) - 1)], "a": deckkraft},
                              "geometry": {"type": "MultiPolygon", "coordinates": polys}})
    return {"type": "FeatureCollection", "features": feats}


def echos(st, akt):
    meta_p = os.path.join(SITE, "meta.json")
    if not os.path.exists(meta_p):
        log("Echos: meta.json fehlt"); return
    meta = json.load(open(meta_p))
    s0 = meta["schritte"][0]
    karte = []
    for pfad, b in ((os.path.join(SITE, "precip_hh_0.png"), meta.get("hh_bounds")), (os.path.join(SITE, "precip_0.png"), meta.get("bounds")),
                    (os.path.join(SITE, "eu", f"{s0.get('eu')}_precip.png"), (meta.get("eu") or {}).get("bounds"))):
        if b and os.path.exists(pfad):
            try:
                karte.append(Raster(pfad, b))
            except Exception as e:  # noqa: BLE001
                log("Echos: Kartenbild nicht lesbar", pfad, repr(e))
    d2 = Raster(None, meta["bounds"], 2400)
    eu = Raster(None, meta["eu"]["bounds"], 2400) if meta.get("eu") else None
    felder = {"d2": np.zeros((d2.h, d2.w), np.float32)}
    arten = {"d2": np.zeros((d2.h, d2.w), np.uint8)}
    if eu:
        felder["eu"] = np.zeros((eu.h, eu.w), np.float32)
        arten["eu"] = np.zeros((eu.h, eu.w), np.uint8)
    ART = {"rain": 1, "sleet": 2, "snow": 3, "freezing": 4, "hail": 5}
    vektor = []
    temp_raster = []
    for pfad, b in ((os.path.join(SITE, "wx_0.png"), meta.get("bounds")),
                    (os.path.join(SITE, "eu", f"{s0.get('eu')}_wx.png"), (meta.get("eu") or {}).get("bounds"))):
        if b and os.path.exists(pfad):
            try:
                temp_raster.append((Raster(None, b, 10), np.asarray(Image.open(pfad).convert("RGBA"))))
            except Exception as e:  # noqa: BLE001
                log("Echos: Wetterraster nicht lesbar", pfad, repr(e))
    jetzt = time.time()
    n_meld = n_echo = 0
    for k, a in akt.items():
        q = k.split(":")[0]
        alter = jetzt - a["t"]
        if q == "dwd":
            if alter > 40 * 60 or not a["rr10"] or a["rr10"] < 0.1:
                continue
            rate = a["rr10"] * 6.0
        else:
            if alter > 75 * 60 or not a["art"]:
                continue
            rate = {1: 0.5, 2: 2.0, 3: 6.0}.get(a["st"], 1.0)
        n_meld += 1
        _, la, lo = st[k]
        # zeigt die Karte hier schon Niederschlag? (Radar bzw. Modell im Umkreis 6 km)
        if any(r.drin(la, lo) and r.max_um(la, lo, 6) >= 60 for r in karte):
            continue
        ziel = "d2" if d2.drin(la, lo) else "eu" if eu and eu.drin(la, lo) else None
        if not ziel:
            continue
        R = d2 if ziel == "d2" else eu
        F = felder[ziel]
        kp = R.km_px(la)
        # Niederschlagsart: Meldung (METAR), sonst aus der Temperatur am Ort (Wetterraster des Modells)
        art = a["art"] or art_aus_temperatur(temp_raster, la, lo)
        seed = int(hashlib.md5(f"{k}{slot(a['t'])}".encode()).hexdigest()[:8], 16)
        rng = np.random.default_rng(seed)
        # Feld im 200-m-Raster (34 km x 34 km um die Station): 3–6 Zellen, feiner unregelmäßiger Rand
        n = int(2 * RAD_KM / PX_KM) + 1
        km = (np.arange(n) - n // 2) * PX_KM
        gx, gy = np.meshgrid(km, km)
        import cv2
        ww_ = (a.get("ww") or "") if q == "metar" else ""
        # ergänzte ("erfundene") Echos immer nur Stufe 1: klein, aufgebrochen, im Nieselregenmuster eines Radarbilds
        nur_niesel = True
        if nur_niesel:
            # Sprühregen / Schneegriesel: nur Stufe 1, als offenes, lückiges Muster aus vielen kleinen Flecken
            env = np.exp(-((gx / rng.uniform(3.5, 5.5)) ** 2 + (gy / rng.uniform(3.5, 5.5)) ** 2) / 2)
            bp = cv2.GaussianBlur(rng.normal(0, 1, gx.shape).astype(np.float32), (0, 0), 0.7 / PX_KM) \
                - 0.6 * cv2.GaussianBlur(rng.normal(0, 1, gx.shape).astype(np.float32), (0, 0), 2.5 / PX_KM)
            bp /= (bp.std() + 1e-6)
            fein = cv2.GaussianBlur(rng.normal(0, 1, gx.shape).astype(np.float32), (0, 0), 0.25 / PX_KM)
            bp += 0.35 * fein / (fein.std() + 1e-6)
            schwelle = 1.6 - 1.2 * env                      # innen dichter, außen nur noch einzelne Flecken
            f = np.where(bp > schwelle, 1.0, 0.0).astype(np.float32) * (env > 0.2)
            f = cv2.GaussianBlur(f, (0, 0), 0.12 / PX_KM)
            st0, st1 = (meta.get("stufen_mm_h") or [0.06, 0.4])[:2]
            f = np.where(f > 0.5, st0 * 1.0 + (st1 - st0) * 0.5 * f, f * st0 * 1.9).astype(np.float32)
            f = np.minimum(f, st1 * 0.9)
            if re.search(r"(DZ|SG)", ww_) and not re.search(r"(RA|SN|PL|GR|GS|IC|UP)", ww_):
                art = "snow" if "SG" in ww_ and "DZ" not in ww_ else ("freezing" if "FZDZ" in ww_ else art)
            vektor.append({"la": la, "lo": lo, "f": f, "art": art})
            rate = 0
        f = np.zeros(gx.shape, np.float32) if not nur_niesel else f
        for _ in range(0 if nur_niesel else rng.integers(3, 7)):
            d = rng.normal(0, 4.5); w = rng.uniform(0, 2 * math.pi)
            cx, cy = d * math.cos(w), d * math.sin(w)
            rr = rng.uniform(1.5, 4.0)
            sx, sy = rr * rng.uniform(0.7, 1.4), rr * rng.uniform(0.7, 1.4)
            f += rng.uniform(0.6, 1.0) * np.exp(-(((gx - cx) / sx) ** 2 + ((gy - cy) / sy) ** 2) / 2)
        rau = np.zeros_like(f)
        for sig_km, gew in ((3.0, 0.8), (1.0, 0.35), (0.3, 0.15)):       # grobe bis feine Unregelmäßigkeit
            r_ = cv2.GaussianBlur(rng.normal(0, 1, f.shape).astype(np.float32), (0, 0), sig_km / PX_KM)
            rau += gew * r_ / (r_.std() + 1e-6)
        if not nur_niesel:
            f = np.clip(f * (1 + 0.45 * rau), 0, None) * rate
            vektor.append({"la": la, "lo": lo, "f": f, "art": art})
        # grobes Raster (Ortstexte, Art im Blaukanal)
        x0, y0 = R.px(la, lo)
        m_ = max(3, int(round(2 * RAD_KM / kp)) | 1)
        fr = cv2.resize(f, (m_, m_), interpolation=cv2.INTER_AREA)
        xs0, ys0 = int(round(x0)) - m_ // 2, int(round(y0)) - m_ // 2
        y_0, y_1, x_0, x_1 = max(0, ys0), min(F.shape[0], ys0 + m_), max(0, xs0), min(F.shape[1], xs0 + m_)
        if y_1 <= y_0 or x_1 <= x_0:
            continue
        teil = fr[y_0 - ys0:y_1 - ys0, x_0 - xs0:x_1 - xs0]
        hoeher = teil > F[y_0:y_1, x_0:x_1]
        F[y_0:y_1, x_0:x_1] = np.where(hoeher, teil, F[y_0:y_1, x_0:x_1])
        arten[ziel][y_0:y_1, x_0:x_1] = np.where(hoeher, ART.get(art, 0), arten[ziel][y_0:y_1, x_0:x_1])
        n_echo += 1
    os.makedirs(ZIEL, exist_ok=True)
    aus = {"zeit": s0["zeit"], "meldungen": n_meld, "ergaenzt": n_echo, "schritte": []}
    for name, R in (("d2", d2), ("eu", eu)):
        if R is None:
            continue
        bild_schreiben(name, R, felder[name], arten[name], d2, f"echo_{name}.png")
        aus[name] = {"bounds": R.b}
    PAL, STF = meta.get("palette") or {}, meta.get("stufen_mm_h") or [0.06, 0.4, 1.9, 8.1, 35.8, 150]
    json.dump(konturen(vektor, PAL, STF), open(os.path.join(ZIEL, "echo_vec.geojson"), "w"), separators=(",", ":"))
    aus["vec"] = True
    # Folgeschritte: mit der Zugbahn (Satellit, Europa) verschieben und bis +2 h ins Modell ausblenden
    fl = os.path.join(HERE, "..", "satfluss.npz")
    if not os.path.exists(fl):
        fl = os.path.join(HERE, "..", "sat_roh", "satfluss.npz")
    if n_echo and os.path.exists(fl):
        try:
            import cv2
            Z = np.load(fl)
            flr, (EL0, EL1, EB0, EB1), (ew, eh) = Z["fl"], Z["box"], Z["wh"]
            fh, fw = flr.shape[:2]
            t0 = dt.datetime.fromisoformat(s0["zeit"])
            for s in meta["schritte"][1:]:
                mn = (dt.datetime.fromisoformat(s["zeit"]) - t0).total_seconds() / 60
                if mn <= 0 or mn >= 115:
                    continue
                w_ = max(0.0, 1 - mn / 120)
                for name, R in (("d2", d2), ("eu", eu)):
                    if R is None:
                        continue
                    yy = merc(R.la1) - (np.arange(R.h, dtype=np.float64) + 0.5) / R.h * (merc(R.la1) - merc(R.la0))
                    lo_ = R.lo0 + (np.arange(R.w) + 0.5) / R.w * (R.lo1 - R.lo0)
                    ex = ((lo_ - EL0) / (EL1 - EL0) * fw).astype(np.float32)
                    ey = ((merc(EB1) - yy) / (merc(EB1) - merc(EB0)) * fh).astype(np.float32)
                    mx, my = np.meshgrid(ex, ey)
                    fx = cv2.remap(np.ascontiguousarray(flr[..., 0]), mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                    fy = cv2.remap(np.ascontiguousarray(flr[..., 1]), mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
                    # Europa-Satellitenpixel -> Pixel dieses Bildes
                    fx *= (R.w / (R.lo1 - R.lo0)) / (ew / (EL1 - EL0))
                    fy *= (R.h / (merc(R.la1) - merc(R.la0))) / (eh / (merc(EB1) - merc(EB0)))
                    gx, gy = np.meshgrid(np.arange(R.w, dtype=np.float32), np.arange(R.h, dtype=np.float32))
                    k = mn / 30.0
                    F = cv2.remap(felder[name], gx - fx * k, gy - fy * k, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
                    Ar = cv2.remap(arten[name], gx - fx * k, gy - fy * k, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
                    bild_schreiben(name, R, F * w_, Ar, d2, f"echo_{name}_{s['n']}.png", alpha=215 * math.sqrt(w_))
                # Vektor-Echos: Verschiebung je Station aus der Zugbahn am Stationsort
                vs = []
                for e in vektor:
                    px_ = min(max(int((e["lo"] - EL0) / (EL1 - EL0) * fw), 0), fw - 1)
                    py_ = min(max(int((merc(EB1) - merc(e["la"])) / (merc(EB1) - merc(EB0)) * fh), 0), fh - 1)
                    fx_, fy_ = float(flr[py_, px_, 0]), float(flr[py_, px_, 1])
                    dlo = fx_ * (EL1 - EL0) / ew * (mn / 30.0)
                    dla = -math.degrees(fy_ * (merc(EB1) - merc(EB0)) / eh * (mn / 30.0)) * math.cos(math.radians(e["la"]))
                    vs.append((dlo, dla))
                json.dump(konturen(vektor, PAL, STF, faktor=w_, versatz=vs, deckkraft=0.92 * math.sqrt(w_)),
                          open(os.path.join(ZIEL, f"echo_vec_{s['n']}.geojson"), "w"), separators=(",", ":"))
                aus["schritte"].append(s["n"])
        except Exception as e:  # noqa: BLE001
            log("Echos: Folgeschritte fehlgeschlagen:", repr(e))
    json.dump(aus, open(os.path.join(ZIEL, "echo.json"), "w"))
    log(f"Echos: {n_meld} Stationen melden Niederschlag, {n_echo} ohne Niederschlag auf der Karte -> ergänzt, "
        f"{len(aus['schritte'])} Folgeschritte")


def bild_schreiben(name, R, F, arten, d2, datei, alpha=215):
    if True:
        stufe = np.digitize(F, [0.06, 1.0, 3.0, 8.0])          # 0 = nichts, 1..4 = schwach … stark
        grau = np.array([0, 120, 92, 64, 38], np.uint8)[stufe]
        # Blau = Grau + Art (0 unbekannt, 1 Regen, 2 Schneeregen, 3 Schnee, 4 gefrierend, 5 Hagel): unsichtbar, für Ortstexte
        # nur noch Datenbild für die Ortstexte (sichtbar sind die Vektorflächen): deckend, damit der Browser
        # beim Lesen nichts rundet; R = Stärke (Grauwert), B = Art x 40 (1 Regen, 2 Schneeregen, 3 Schnee, 4 gefrierend, 5 Hagel)
        rgba = np.dstack([grau, np.zeros_like(grau), np.where(stufe > 0, arten.astype(np.uint16) * 40, 0).astype(np.uint8),
                          np.where(stufe > 0, 255, 0).astype(np.uint8)])
        if name == "eu":                                       # im D2-Gebiet liegt das feinere D2-Echobild
            yy = (merc(R.la1) - (np.arange(R.h) + 0.5) / R.h * (merc(R.la1) - merc(R.la0)))
            la_ = np.degrees(np.arctan(np.sinh(yy)))
            lo_ = R.lo0 + (np.arange(R.w) + 0.5) / R.w * (R.lo1 - R.lo0)
            innen = ((la_ >= d2.la0) & (la_ <= d2.la1))[:, None] & ((lo_ >= d2.lo0) & (lo_ <= d2.lo1))[None, :]
            rgba[innen, 3] = 0
        Image.fromarray(rgba, "RGBA").save(os.path.join(ZIEL, datei))


def main():
    con = db_oeffnen()
    for name, f in (("METAR", metar_holen), ("DWD", dwd_holen)):
        try:
            f(con); con.commit()
        except Exception as e:  # noqa: BLE001
            log(f"{name} fehlgeschlagen:", repr(e))
    con.execute("DELETE FROM messung WHERE t < ?", (slot(time.time() - STUNDEN * 3600 - 3600),))
    con.commit()
    st, akt = verlauf_schreiben(con)
    try:
        echos(st, akt)
    except Exception as e:  # noqa: BLE001
        log("Echos fehlgeschlagen:", repr(e))
    con.execute("VACUUM"); con.close()


if __name__ == "__main__":
    sys.exit(main())
