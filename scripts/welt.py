#!/usr/bin/env python3
"""
Weltkarte rund um Europa: Satellitenwolken (NOAA GMGSI) und ICON global (DWD), als Kartenkacheln.

Europa hat Vorrang: Im Gebiet von ICON-EU (eu.py) blendet die Weltkarte auf 400 km weich aus,
dort bleiben EUMETSAT, ICON-EU, ICON-D2 und Radar.

Ergebnis je volle Stunde (UTC) JJJJMMTTHH, Web-Mercator bis ±85°, Zoom 0–4 (ca. 10 km):
  welt/<h>/w/<z>/<x>/<y>.webp   Wolken (Satellit nahe „jetzt“, gleitend ins Modell, danach Modell)
  welt/<h>/n/<z>/<x>/<y>.webp   Niederschlag der Stunde bis <h> (Farben wie die Karte, Regen/Schnee)
  welt/meta.json                Lauf, Satellitenzeit, Stunden
Rechnet nur, was sich geändert hat (neuer Modelllauf oder neues Satellitenbild).
"""
import concurrent.futures as cf
import datetime as dt
import json
import math
import os
import re
import shutil
import sys
import urllib.request

import numpy as np
from PIL import Image
from scipy.ndimage import distance_transform_edt, gaussian_filter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build as B  # noqa: E402

NWP = B.BASE + "/weather/nwp/v1/m/icon/p/"
GMGSI = "https://noaa-gmgsi-pds.s3.amazonaws.com/"
OUT = os.path.join(B.OUT, "welt")
ROH = os.path.join(B.HERE, "..", "welt_roh")
N = 4096                      # Pixel der Weltkarte (= Zoom 4)
ZMAX = 4
STUNDEN = int(os.environ.get("HHW_WELT_STUNDEN", "28"))   # ab der aktuellen vollen Stunde
# Einstellbar
EU = (-23.5, 45.0, 29.5, 70.5)   # Gebiet von ICON-EU (eu.py)
UEBERGANG_KM = 400
WOLKE_AB_K, WOLKE_VOLL_K = 10.0, 32.0   # Satellit: so viel kälter als der Boden = Wolke (ab / deckend)
DECKKRAFT = 0.92
SCHNEE_UNTER_C = 0.5
VERSION = 1                   # erhöhen, wenn sich die Darstellung ändert (rechnet alles neu)

jetzt = dt.datetime.now(dt.timezone.utc)
log = lambda *a: print("[Welt]", *a, flush=True)


def laden(url, tries=4):
    return B._get(url, tries)


# ---------- Gitter ----------
def gitter():
    x = -180 + (np.arange(N) + .5) * 360 / N
    y = math.pi - (np.arange(N) + .5) * 2 * math.pi / N
    return np.meshgrid(x.astype("float32"), np.degrees(np.arctan(np.sinh(y))).astype("float32"))


LON, LAT = gitter()


def xyz(la, lo):
    la, lo = np.radians(la), np.radians(lo)
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], -1)


def icon_index(lauf):
    """Nächster ICON-Punkt je Kartenpixel (einmal berechnet, dann aus der Datei)."""
    p = os.path.join(ROH, f"index_{N}.npy")
    if os.path.exists(p):
        return np.load(p)
    from scipy.spatial import cKDTree
    clat = B.grib_values(laden(f"{NWP}CLAT/r/{lauf}/s/PT000H00M.grib2"))
    clon = B.grib_values(laden(f"{NWP}CLON/r/{lauf}/s/PT000H00M.grib2"))
    if np.abs(clat).max() < 3.2:                     # Bogenmaß
        clat, clon = np.degrees(clat), np.degrees(clon)
    baum = cKDTree(xyz(clat, clon))
    idx = np.empty(LON.shape, np.int32)
    for i in range(0, N, 256):                       # zeilenweise, spart Speicher
        idx[i:i + 256] = baum.query(xyz(LAT[i:i + 256].ravel(), LON[i:i + 256].ravel()), workers=4)[1].reshape(-1, N)
    os.makedirs(ROH, exist_ok=True)
    np.save(p, idx)
    return idx


def gewicht():
    """1 außerhalb Europas, im Gebiet von ICON-EU weich auf 0 (Europa hat Vorrang)."""
    inn = (LON >= EU[0]) & (LON <= EU[1]) & (LAT >= EU[2]) & (LAT <= EU[3])
    km_px = 40075.0 / N * np.cos(np.radians(LAT))
    w = np.clip(distance_transform_edt(inn) * km_px / UEBERGANG_KM, 0, 1)
    return np.where(inn, 1 - w * w * (3 - 2 * w), 1.0).astype("float32")


# ---------- Quellen ----------
def neuester_lauf():
    t = laden(NWP + "TOT_PREC/r/").decode("utf-8", "replace")
    for lauf in sorted(set(re.findall(r"(\d{4}-\d\d-\d\dT\d\d:\d\d)", t)), reverse=True)[:3]:
        r = dt.datetime.fromisoformat(lauf).replace(tzinfo=dt.timezone.utc)
        letzte = int((jetzt - r).total_seconds() // 3600) + STUNDEN
        try:                                         # vollständig, wenn die letzte nötige Stunde da ist
            urllib.request.urlopen(urllib.request.Request(f"{NWP}TOT_PREC/r/{lauf}/s/PT{letzte:03d}H00M.grib2", method="HEAD"), timeout=30)
            return lauf, r
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("kein vollständiger ICON-global-Lauf gefunden")


def feld(lauf, var, lead, idx):
    p = os.path.join(ROH, lauf.replace(":", ""), f"{var}_{lead:03d}.npy")
    if os.path.exists(p):
        return np.load(p)
    v = B.grib_values(laden(f"{NWP}{var}/r/{lauf}/s/PT{lead:03d}H00M.grib2"))
    a = v[idx].astype("float32")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    np.save(p + ".tmp.npy", a)
    os.replace(p + ".tmp.npy", p)
    return a


def satellit():
    """Neuestes GMGSI-Infrarotbild (Helligkeitstemperatur K auf dem Kartengitter) und seine Zeit."""
    schluessel = []
    for tag in (jetzt, jetzt - dt.timedelta(days=1)):
        t = laden(f"{GMGSI}?list-type=2&prefix=GMGSI_LW/{tag:%Y/%m/%d}/").decode()
        schluessel += re.findall(r"<Key>([^<]+\.nc)</Key>", t)
        if schluessel:
            break
    k = sorted(schluessel, key=lambda s: re.search(r"_s(\d{14})", s).group(1))[-1]
    zeit = dt.datetime.strptime(re.search(r"_s(\d{12})", k).group(1), "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
    p = os.path.join(ROH, "sat_" + zeit.strftime("%Y%m%d%H%M") + ".npy")
    if not os.path.exists(p):
        import h5py, io
        f = h5py.File(io.BytesIO(laden(GMGSI + k)), "r")
        d = f["data"][0].astype("float32")
        la = f["lat"][:, 0].astype("float64")
        lo0 = float(f["lon"][0, 0])
        d[d < 0] = np.nan
        nx = d.shape[1]
        ci = (np.floor(((LON - lo0) % 360) / (360.0 / nx)).astype(np.int32)) % nx
        ri = np.interp(-LAT, -la, np.arange(len(la))).round().astype(np.int32)
        g = d[ri, ci]
        g[np.abs(LAT) > np.abs(la).max()] = np.nan
        tb = np.where(g <= 176, 330 - g / 2, 418 - g).astype("float32")   # GMGSI-Stufe -> Helligkeitstemperatur
        np.save(p, tb)
        for alt in os.listdir(ROH):
            if alt.startswith("sat_") and alt != os.path.basename(p):
                os.remove(os.path.join(ROH, alt))
    return np.load(p), zeit


_RAND = {}


def sat_rand(tb):
    """1 im Satellitenbild, zu seinem Rand und zu Lücken hin auf 500 km weich auf 0."""
    if "w" not in _RAND:
        hat = ~np.isnan(tb)
        km_px = 40075.0 / N * np.cos(np.radians(LAT))
        w = np.clip(distance_transform_edt(hat) * km_px / 500.0, 0, 1)
        _RAND["w"] = (w * w * (3 - 2 * w)).astype("float32")
    return _RAND["w"]


# ---------- Darstellung ----------
def hexrgb(h):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def wolken_bild(deck, w):
    a = np.zeros((N, N, 4), np.uint8)
    a[..., :3] = 244
    a[..., 3] = np.clip(np.nan_to_num(deck) * w * DECKKRAFT * 255, 0, 255).astype(np.uint8)
    return a


def nied_bild(rate, schnee, w):
    a = np.zeros((N, N, 4), np.uint8)
    k = np.digitize(rate, B.STUFEN) - 1
    for i in range(6):
        m = k == i
        a[m & ~schnee, :3] = hexrgb(B.PALETTE["rain"][i])
        a[m & schnee, :3] = hexrgb(B.PALETTE["snow"][i])
        a[m, 3] = 230
    a[..., 3] = (a[..., 3] * w).astype(np.uint8)
    return a


def kacheln(a, ziel):
    """RGBA-Weltbild (N×N) -> Kacheln Zoom 0…ZMAX als WebP; leere Kacheln werden winzig."""
    im = Image.fromarray(a, "RGBA").convert("RGBa")       # vormultipliziert verkleinern: keine dunklen Ränder
    for z in range(ZMAX + 1):
        n = 2 ** z
        b = im if n * 256 == N else im.resize((n * 256, n * 256), Image.LANCZOS)
        b = b.convert("RGBA")
        for x in range(n):
            os.makedirs(os.path.join(ziel, str(z), str(x)), exist_ok=True)
            for y in range(n):
                k = b.crop((x * 256, y * 256, x * 256 + 256, y * 256 + 256))
                k.save(os.path.join(ziel, str(z), str(x), f"{y}.webp"), "WEBP", quality=80, alpha_quality=70, method=4)


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(ROH, exist_ok=True)
    meta_p = os.path.join(OUT, "meta.json")
    alt = json.load(open(meta_p, encoding="utf-8")) if os.path.exists(meta_p) else {}
    lauf, rz = neuester_lauf()
    try:
        tb, satzeit = satellit()
    except Exception as e:  # noqa: BLE001
        log("Satellit nicht verfügbar:", repr(e))
        tb, satzeit = None, None
    idx = icon_index(lauf)
    w = gewicht()
    h0 = jetzt.replace(minute=0, second=0, microsecond=0)
    stunden = [h0 + dt.timedelta(hours=i) for i in range(STUNDEN + 1)]
    leads = sorted({int((h - rz).total_seconds() // 3600) for h in stunden} | {int((h - rz).total_seconds() // 3600) - 1 for h in stunden})
    with cf.ThreadPoolExecutor(8) as ex:                  # Downloads parallel
        list(ex.map(lambda a: feld(lauf, *a, idx), [(v, l) for l in leads for v in ("CLCT", "TOT_PREC", "T_2M") if l >= 0]))
    fertig = {s["h"]: s for s in alt.get("stunden", [])}
    neu = []
    for h in stunden:
        key = h.strftime("%Y%m%d%H")
        lead = int((h - rz).total_seconds() // 3600)
        min_sat = (h - satzeit).total_seconds() / 60 if satzeit else 1e9
        ws = 1.0 if min_sat <= 60 else max(0.0, min(1.0, (180 - min_sat) / 120))
        stempel = f"{VERSION}|{lauf}|{satzeit.isoformat() if (satzeit and ws > 0) else ''}"
        if fertig.get(key, {}).get("stempel") == stempel and os.path.isdir(os.path.join(OUT, key)):
            neu.append(fertig[key])
            continue
        t2 = feld(lauf, "T_2M", lead, idx)
        deck = gaussian_filter(feld(lauf, "CLCT", lead, idx) / 100.0, 1.0)
        if ws > 0 and tb is not None:
            tsat = feld(lauf, "T_2M", max(0, int(round((satzeit - rz).total_seconds() / 3600))), idx)
            d = np.clip((tsat - tb - WOLKE_AB_K) / (WOLKE_VOLL_K - WOLKE_AB_K), 0, 1)
            d = np.maximum(d, np.clip((250 - tb) / 25, 0, 1) * (tsat > 250))
            d = gaussian_filter(np.nan_to_num(d), .6)
            g = ws * sat_rand(tb)                    # weich ins Modell, wo das Satellitenbild endet oder Lücken hat
            deck = g * d + (1 - g) * deck
        rate = np.clip(feld(lauf, "TOT_PREC", lead, idx) - (feld(lauf, "TOT_PREC", lead - 1, idx) if lead > 0 else 0), 0, None)
        rate = gaussian_filter(rate, .8)
        tmp = os.path.join(OUT, key + ".neu")
        shutil.rmtree(tmp, ignore_errors=True)
        kacheln(wolken_bild(deck, w), os.path.join(tmp, "w"))
        kacheln(nied_bild(rate, (t2 - 273.15) < SCHNEE_UNTER_C, w), os.path.join(tmp, "n"))
        shutil.rmtree(os.path.join(OUT, key), ignore_errors=True)
        os.replace(tmp, os.path.join(OUT, key))
        neu.append({"h": key, "zeit": h.isoformat(), "stempel": stempel, "sat": round(ws, 2)})
        log(f"{key} gerechnet (Lauf {lauf}, +{lead} h, Satellit {ws:.0%})")
    m = {"lauf": lauf, "sat": satzeit.isoformat() if satzeit else None, "zmax": ZMAX, "eu": EU, "stunden": neu,
         "erstellt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    with open(meta_p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(m, f)
    os.replace(meta_p + ".tmp", meta_p)
    behalten = {s["h"] for s in neu}
    for d in os.listdir(OUT):                             # alte Stunden und Läufe entfernen
        if re.fullmatch(r"\d{10}(\.neu)?", d) and d not in behalten:
            shutil.rmtree(os.path.join(OUT, d), ignore_errors=True)
    for d in os.listdir(ROH):
        if re.fullmatch(r"\d{4}-\d\d-\d\dT\d{4}", d) and d != lauf.replace(":", ""):
            shutil.rmtree(os.path.join(ROH, d), ignore_errors=True)
    log(f"fertig: {len(neu)} Stunden, Lauf {lauf}, Satellit {satzeit}")


if __name__ == "__main__":
    main()
