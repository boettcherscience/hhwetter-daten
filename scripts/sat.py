"""Satellitenwolken für ganz Europa mit Kurzfrist-Verlagerung (Nowcasting).

Quelle: GeoColour-Bild von Meteosat-12 (MTG, 0°) über EUMETSAT EUMETView (WMS).
EUMETView-Bildprodukte sind EUMETSAT-"Core"-Produkte (CC BY 4.0); Quellenangabe:
"Enthält veränderte EUMETSAT-Meteosat-Daten <Jahr>".

Ablauf
  1. Neuestes Bild (T) und das Bild 30 min davor (T-30) für den ICON-EU-Kartenausschnitt holen,
     direkt in Web-Mercator (EPSG:3857), damit es genau auf die Karte passt.
  2. Aus der Helligkeit einen Bedeckungsgrad 0..1 ableiten (nachts: helle Wolken über dunklem
     Boden, warme Stadtlichter zählen nicht; tags: helle, farbarme Flächen).
  3. Die Zugbewegung der Wolken aus T-30 -> T schätzen (optischer Fluss, großräumig geglättet).
  4. Das Wolkenbild damit in 15-min-Schritten bis +3 h weiterschieben (semi-Lagrange).
  5. Jeden Schritt im selben Stil wie die Modellwolken als PNG ausgeben: site/sat/f<k>.png,
     dazu site/sat/meta.json (Zeiten, Ausschnitt). Die Karte blendet diese Bilder über die
     ersten Stunden ins Modell über.
Schlägt etwas fehl, wird nichts geschrieben – die Karte zeigt dann nur das Modell.
"""
import datetime as dt
import io
import json
import math
import os
import re
import sys
import urllib.request

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ZIEL = os.path.join(HERE, "..", "site", "sat")
WMS = "https://view.eumetsat.int/geoserver/mtg_fd/rgb_geocolour/wms"
EBENE = "rgb_geocolour"
# Europa (wie ICON-EU) mit ca. 2 km und Mitteleuropa (wie ICON-D2) mit ca. 0,7 km je Pixel
BEREICHE = {"d2": ((-3.9, 20.3, 43.3, 58.0), 2400, "d2_"), "eu": ((-23.5, 45.0, 29.5, 70.5), 2400, "")}
D2_BOX = BEREICHE["d2"][0]
SCHRITT_MIN, SCHRITTE = 15, 12                         # bis +3 h
R = 6378137.0


def merc(la):
    return math.log(math.tan(math.pi / 4 + math.radians(la) / 2))


def holen(url, timeout=90):
    req = urllib.request.Request(url, headers={"User-Agent": "boettcher.science Wetterkarte (GitHub Actions)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def bild(zeit, w, h, box, ebene=None, wms=None):
    """Satellitenbild (Standard: GeoColour) für den ganzen Ausschnitt in 2x2 Kacheln (kleinere Anfragen sind robuster)."""
    LON0, LON1, LAT0, LAT1 = box
    x0, x1 = R * math.radians(LON0), R * math.radians(LON1)
    y0, y1 = R * merc(LAT0), R * merc(LAT1)
    out = np.zeros((h, w, 3), np.float32)
    for j in range(2):
        for i in range(2):
            cw, ch = w // 2, h // 2
            bx0 = x0 + (x1 - x0) * i / 2; bx1 = x0 + (x1 - x0) * (i + 1) / 2
            by1 = y1 - (y1 - y0) * j / 2; by0 = y1 - (y1 - y0) * (j + 1) / 2
            url = ((wms or WMS) + f"?service=WMS&version=1.3.0&request=GetMap&layers={ebene or EBENE}&styles=&crs=EPSG:3857"
                   f"&bbox={bx0:.1f},{by0:.1f},{bx1:.1f},{by1:.1f}&width={cw}&height={ch}&format=image/jpeg"
                   f"&time={zeit.strftime('%Y-%m-%dT%H:%M:%SZ')}")
            for versuch in range(4):                  # Server antwortet bei Last gelegentlich mit Fehlertext oder 503
                try:
                    daten = holen(url)
                except Exception as e:  # noqa: BLE001
                    daten = str(e).encode()
                try:
                    a = np.asarray(Image.open(io.BytesIO(daten)).convert("RGB"), np.float32)
                    break
                except Exception:  # noqa: BLE001
                    if versuch == 3:
                        raise RuntimeError("WMS-Antwort kein Bild: " + daten[:300].decode("utf-8", "replace"))
                    import time as _t; _t.sleep(3 + 5 * versuch)
            out[j * ch:(j + 1) * ch, i * cw:(i + 1) * cw] = a
    return out


def bedeckung(a, zeit, lat, lon):
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    L = (r + g + b) / 3
    gueltig = L > 5                                   # schwarz = außerhalb der Erdscheibe / keine Daten
    LA, LO = np.meshgrid(np.radians(lat), np.radians(lon), indexing="ij")
    dekl = np.radians(-23.44) * np.cos(2 * np.pi * (zeit.timetuple().tm_yday + 10) / 365)
    stw = np.radians(15 * (zeit.hour + zeit.minute / 60 - 12)) + LO
    hoehe = np.degrees(np.arcsin(np.sin(LA) * np.sin(dekl) + np.cos(LA) * np.cos(dekl) * np.cos(stw)))
    tag = np.clip((hoehe + 6) / 12, 0, 1)
    warm = np.clip((r - b) / 25.0, 0, 1)
    nacht = np.clip((L - 52) / 65.0, 0, 1) * (1 - warm)
    mx, mn = a.max(-1), a.min(-1)
    satt = (mx - mn) / np.maximum(mx, 1)
    tags = np.clip((L - 115) / 75.0, 0, 1) * np.clip(1 - (satt - 0.12) / 0.25, 0, 1)
    return np.clip(tag * tags + (1 - tag) * nacht, 0, 1) * gueltig, gueltig, float(tag.mean())


VIS_WMS = "https://view.eumetsat.int/geoserver/mtg_fd/wms"


def sonnenhoehe(zeit, lat, lon):
    LA, LO = np.meshgrid(np.radians(lat), np.radians(lon), indexing="ij")
    dekl = np.radians(-23.44) * np.cos(2 * np.pi * (zeit.timetuple().tm_yday + 10) / 365)
    stw = np.radians(15 * (zeit.hour + zeit.minute / 60 - 12)) + LO
    return np.degrees(np.arcsin(np.sin(LA) * np.sin(dekl) + np.cos(LA) * np.cos(dekl) * np.cos(stw)))


def tiefe_wolken(fog):
    """Nebel-/Tiefe-Wolken-RGB (nachts): tiefe Wolken und Nebel sind grün, freier Boden violett/rot."""
    if fog is None:
        return 0.0
    import cv2
    r, g, b = fog[..., 0], fog[..., 1], fog[..., 2]
    tw = np.clip((g - np.maximum(r, b) - 15) / 60.0, 0, 1).astype(np.float32)
    # Das Nebel-RGB rauscht nachts stark (3,9-µm-Kanal): nur zusammenhängende Flächen zählen
    tw = cv2.GaussianBlur(tw, (0, 0), 2.0)
    tw = cv2.morphologyEx(tw, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    flaeche = cv2.blur((tw > 0.4).astype(np.float32), (25, 25))
    return tw * np.clip((flaeche - 0.25) / 0.25, 0, 1)


def nebel_aus_rgb(fog, zeit, lat, lon):
    """Nebel und Hochnebel (tiefe Wolken) aus dem Nebel-RGB, nur nachts (Sonne mehr als 1° unter dem Horizont).
    Blassblau bis weiß = tiefe Wolke/Nebel; dunkel (hohe, kalte Wolken) und rot (dicke Wolken) zählen nicht."""
    if fog is None:
        return None
    import cv2
    ng = np.clip((-sonnenhoehe(zeit, lat, lon) - 1) / 4, 0, 1)
    if np.max(ng) <= 0:
        return None
    r, g, b = fog[..., 0], fog[..., 1], fog[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    tief = np.clip((np.minimum(g, b) - 120) / 70, 0, 1) * np.clip((g - r + 40) / 60, 0, 1)
    hoch = np.clip((70 - mx) / 40, 0, 1)
    dick = np.clip((r - b - 30) / 60, 0, 1)
    n = (tief * (1 - hoch) * (1 - dick) * ng).astype(np.float32)
    # Rauschen des 3,9-µm-Kanals: nur zusammenhängende Flächen
    n = cv2.GaussianBlur(n, (0, 0), 2.5)
    n = cv2.morphologyEx(n, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    flaeche = cv2.blur((n > 0.3).astype(np.float32), (15, 15))
    n = n * np.clip((flaeche - 0.15) / 0.2, 0, 1)
    print(f"sat: Nebel-RGB-Nebel {float((n > 0.3).mean()):.1%} der Fläche")
    return n.astype(np.float32)


ROH = os.path.join(HERE, "..", "sat_roh")
EU_ROH = os.path.join(HERE, "..", "site", "eu", "roh")
_MOD = {}


def modellnebel(t, w, h):
    """ICON-EU-Nebelanteil (0..1) zur Zeit t, zeitlich linear zwischen den Stunden, auf das Europa-Satellitengitter
    (gleicher Ausschnitt, beide Web-Mercator). None, wenn die Rohfelder fehlen."""
    import cv2
    t0 = t.replace(minute=0, second=0, microsecond=0)
    out, gew = None, 0.0
    for tt, a in ((t0, 1 - (t - t0).total_seconds() / 3600), (t0 + dt.timedelta(hours=1), (t - t0).total_seconds() / 3600)):
        if a <= 0:
            continue
        key = tt.strftime("%Y%m%d%H")
        if key not in _MOD:
            try:
                f = np.load(os.path.join(EU_ROH, key + "_nebel.npz"))["f"].astype(np.float32) / 255
                _MOD[key] = cv2.resize(f, (w, h), interpolation=cv2.INTER_LINEAR)
            except Exception:  # noqa: BLE001
                _MOD[key] = None
        if _MOD[key] is not None:
            out = (0 if out is None else out) + a * _MOD[key]; gew += a
    return None if out is None else out / max(gew, 1e-6)


STRECKUNG = {}                                                # gemeinsame Helligkeitsstreckung für alle Bereiche


_VERSATZ = (0, 0)
_EU_FLUSS = None


def nacht_75(ir, fog, km_px):
    """Nachtwolken wie Testbild 7.5: Maximum aus Nebel-RGB-Signal (Empfindlichkeit wie 2.2) und Infrarot 10,5 µm
    (Wolke ab 1 Graustufe unter, voll ab 31 über dem örtlichen Klarhimmel), plus Infrarot-Feinstruktur."""
    import cv2
    v = ir.mean(-1).astype(np.float32)
    # örtlicher Klarhimmel: 12-%-Wert in Kacheln von ca. 60 km, weich geglättet
    k = max(8, int(round(60 / km_px)))
    h, w = v.shape
    ref = np.zeros_like(v)
    oy, ox = (-_VERSATZ[0]) % k, (-_VERSATZ[1]) % k             # Zellraster am Gesamtbild ausrichten (Kacheln)
    for y0 in range(oy - k if oy else 0, h, k):
        for x0 in range(ox - k if ox else 0, w, k):
            ya, xa = max(0, y0), max(0, x0)
            blk = v[ya:y0 + k:2, xa:x0 + k:2]
            if blk.size:
                ref[ya:y0 + k, xa:x0 + k] = np.percentile(blk, 12)
    sg = 45 * 60 / 90 / km_px                                   # wie im Testbild (2 x 45 px bei 0,67 km/px)
    ref = cv2.GaussianBlur(ref, (0, 0), sg)
    t_ir = np.clip((v - ref + 1) / 32, 0, 1)
    px = 1.0 / km_px * 0.66                                     # Testbild: 1 px ≈ 0,66 km
    irs = cv2.GaussianBlur(t_ir, (0, 0), max(0.5, 2 * px))
    ir_l = cv2.GaussianBlur(irs, (0, 0), max(1.0, 10 * px))
    if fog is not None:
        r, g, b = fog[..., 0], fog[..., 1], fog[..., 2]
        m = np.maximum(np.maximum(r, g), b)
        tief = np.clip((np.minimum(g, b) - 88) / 80, 0, 1) * np.clip((g - r + 50) / 60, 0, 1)
        hoch = np.clip((105 - m) / 50, 0, 1)
        dick = np.clip((r - b - 8) / 70, 0, 1)
        sv = np.maximum(np.maximum(0.6 * tief, 0.8 * hoch), dick).astype(np.float32)
        sv = cv2.GaussianBlur(sv, (0, 0), max(0.8, 3 * px))
    else:
        sv = 0.0
    basis = cv2.GaussianBlur(np.maximum(0.75 * sv, irs).astype(np.float32), (0, 0), max(0.5, 3 * px))
    return np.clip(basis + 0.35 * (irs - ir_l), 0, 1)


def textur(a_geo, vis, fog, zeit, lat, lon, ir=None, km_px=2.0):
    """Helligkeit 0..1 für die Darstellung "Wolken echt".
    Tags: Sichtkanal 0,6 µm, durch den Sonnenstand geteilt (sonst wirkt tiefstehende Sonne wie wolkenfrei),
    gestreckt vom dunkelsten Boden (3 %) bis 99,5 %; die Streckung wird vom ersten Bereich (Mitteleuropa)
    übernommen, damit am Übergang zu Europa keine Kante entsteht.
    Nachts und in der Dämmerung: Helligkeit des GeoColour-Bildes, ergänzt um tiefe Wolken/Hochnebel aus dem
    Nebel-RGB (im Infrarot-GeoColour oft unsichtbar, z. B. Stratus mit Sprühregen)."""
    r, g, b = a_geo[..., 0], a_geo[..., 1], a_geo[..., 2]
    L = (r + g + b) / 3
    hoehe = sonnenhoehe(zeit, lat, lon)
    tag = np.clip((hoehe - 3) / 7, 0, 1)                      # Sichtkanal ab ca. 3–10° Sonnenhöhe
    warm = np.clip((r - b) / 25.0, 0, 1)
    nacht = np.clip((L - 42) / 105.0, 0, 1) * (1 - warm)
    if ir is not None:
        try:
            nacht = nacht_75(ir, fog, km_px)
            tw = 0.0
        except Exception as e:  # noqa: BLE001
            print("sat: Nachtwolken 7.5 fehlgeschlagen:", repr(e)); tw = tiefe_wolken(fog)
    else:
        tw = tiefe_wolken(fog)
    if not np.isscalar(tw):
        nachtgueltig = np.clip((-hoehe - 1) / 4, 0, 1)        # Nebel-RGB nur bei Sonne unter dem Horizont
        nacht = np.maximum(nacht, 0.55 * tw * nachtgueltig)
    t_tag = np.zeros_like(L)
    if vis is not None and (tag > 0.5).mean() > 0.02:
        v = vis.mean(-1) / np.maximum(np.sin(np.radians(np.maximum(hoehe, 3))), 0.05)
        hell = (tag > 0.5) & (vis.mean(-1) > 2)
        if "lo" not in STRECKUNG:
            STRECKUNG["lo"], STRECKUNG["hi"] = float(np.percentile(v[hell], 3)), float(np.percentile(v[hell], 99.5))
        lo, hi = STRECKUNG["lo"], STRECKUNG["hi"]
        t_tag = np.clip((v - lo) / max(hi - lo, 1), 0, 1)
    else:
        tag = np.zeros_like(tag)
    return np.clip(tag * t_tag + (1 - tag) * nacht, 0, 1)

def main():
    import cv2
    cap = holen(WMS + "?service=WMS&version=1.3.0&request=GetCapabilities").decode("utf-8", "replace")
    m = re.search(r'<Dimension name="time"[^>]*default="([^"]+)"', cap)
    if not m:
        print("sat: keine Zeitangabe gefunden"); return
    zeit = dt.datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
    alter = (dt.datetime.now(dt.timezone.utc) - zeit).total_seconds() / 60
    print(f"sat: GeoColour {zeit.isoformat()} ({alter:.0f} min alt)")
    if alter > 90:
        print("sat: zu alt, nicht verwendet"); return
    # unverändert (gleiche Satellitenzeit wie im Zwischenspeicher): nichts neu rechnen
    try:
        with open(os.path.join(ZIEL, "meta.json")) as f:
            alt = json.load(f).get("zeit")
        with open(os.path.join(ZIEL, "kacheln.json")) as f:
            altk = json.load(f).get("zeit")
        if alt == zeit.isoformat() and altk == zeit.isoformat() and os.environ.get("SAT_IMMER") != "1":
            print("sat: Satellitenzeit unverändert, Bilder aus dem Zwischenspeicher")
            return
    except (OSError, ValueError):
        pass
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write("neu=1\n")
    d2_ok = False
    for name, (box, breite, vor) in BEREICHE.items():
        try:
            ok = bereich(zeit, box, breite, vor, name, loch=(name == "eu" and d2_ok))
            d2_ok = d2_ok or (name == "d2" and ok)
        except Exception as e:  # noqa: BLE001
            print(f"sat[{name}]: fehlgeschlagen:", repr(e))
    if not d2_ok:
        try:
            os.remove(os.path.join(ZIEL, "d2_meta.json"))
        except OSError:
            pass
    try:
        kacheln_jetzt(zeit)
    except Exception as e:  # noqa: BLE001
        print("sat[kacheln]: fehlgeschlagen:", repr(e))
        try:
            os.remove(os.path.join(ZIEL, "kacheln.json"))
        except OSError:
            pass


# ------------------------------------------------------------------------------------------------
# „Jetzt“-Satellitenbild für ganz Europa in hoher Auflösung als Kartenkacheln (Web-Mercator, Zoom 3–7)
# ------------------------------------------------------------------------------------------------
KZ = 7                       # feinste Kachelstufe: ca. 0,8 km je Pixel bei 50° N
KBLOCK = 8                   # Kacheln je Block-Seite (2048 px)
KRAND = 48                   # Überlappung je Seite in Pixeln (Filter brauchen Nachbarn)


def _kx(lon, z):
    return (lon + 180) / 360 * 2 ** z


def _ky(lat, z):
    return (1 - merc(lat) / math.pi) / 2 * 2 ** z


def _klon(x, z):
    return x / 2 ** z * 360 - 180


def _klat(y, z):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / 2 ** z))))


def _fasern_periodisch(sk, winkel, n=1024):
    """Periodische Faserstruktur (nahtlos kachelbar): gleiche Struktur an jedem Ort, unabhängig vom Block."""
    import cv2
    rng = np.random.default_rng(99)
    wn = rng.standard_normal((n, n)).astype(np.float32)
    stufe = int(round((winkel % 180) / 22.5)) % 8
    out = []
    rd = int(70 * sk + 20)                      # periodisch fortsetzen, filtern, wieder ausschneiden
    wp = np.pad(wn, rd, mode="wrap")
    for sig, laenge in ((0.8, 37), (4.0, 57)):
        g = cv2.GaussianBlur(wp, (0, 0), max(0.5, sig * sk))
        L = max(5, int(laenge * sk) | 1)
        k = np.zeros((L, L), np.float32); k[L // 2, :] = 1.0
        M = cv2.getRotationMatrix2D((L / 2 - 0.5, L / 2 - 0.5), stufe * 22.5, 1.0)
        k = cv2.warpAffine(k, M, (L, L)); k /= max(float(k.sum()), 1e-6)
        f = cv2.filter2D(g, -1, k)[rd:rd + n, rd:rd + n]
        out.append(f / max(float(f.std()), 1e-6))
    return np.clip(0.55 + 0.35 * (0.6 * out[0] + 0.4 * out[1]), 0, 1).astype(np.float32)


def _textur_periodisch(sk, n=1024):
    """Wattige Mehrskalen-Textur wie die Modellwolken (build._wo_textur), aber nahtlos kachelbar."""
    import cv2
    rng = np.random.default_rng(4242)
    wn = rng.standard_normal((n, n)).astype(np.float32)
    rd = int(40 * sk + 20)
    wp = np.pad(wn, rd, mode="wrap")
    t = np.zeros_like(wp)
    for sig, gw in ((0.8, 0.2), (2.8, 0.3), (5.8, 0.3), (11.5, 0.2)):
        o = cv2.GaussianBlur(wp, (0, 0), max(0.5, sig * sk))
        t += gw * o / max(float(o.std()), 1e-6)
    return t[rd:rd + n, rd:rd + n]


def modell_bedeckung(zeit):
    """ICON-EU-Gesamtbedeckung (0..1) zur Satellitenzeit aus eu/<Stunde>_bed.png, mit Grenzen; sonst None."""
    import glob
    meta_eu = os.path.join(ZIEL, "..", "eu", "meta.json")
    kand = []
    for d in (0, -1, 1, -2, 2):
        k = (zeit + dt.timedelta(minutes=30) + dt.timedelta(hours=d)).strftime("%Y%m%d%H")
        kand.append(os.path.join(ZIEL, "..", "eu", f"{k}_bed.png"))
    for pf in kand:
        if os.path.exists(pf):
            try:
                b = json.load(open(meta_eu))["bounds"] if os.path.exists(meta_eu) else None
            except Exception:  # noqa: BLE001
                b = None
            if b is None:
                LON0, LON1, LAT0, LAT1 = BEREICHE["eu"][0]
                b = [[LON0, LAT1], [LON1, LAT1], [LON1, LAT0], [LON0, LAT0]]
            c = np.asarray(Image.open(pf).convert("L"), np.float32) / 255.0
            print("sat: Modellbedeckung für die Nacht aus", os.path.basename(pf))
            return c, b
    print("sat: keine Modellbedeckung gefunden", glob.glob(os.path.join(ZIEL, "..", "eu", "*_bed.png"))[:3])
    return None


def schnee_entfernen(rgba, schnee, tg_, km_px):
    """B1.2: Schneeflächen aus dem Satbild nehmen. Snow RGB: Schnee hell im Rot (0,8 µm), dunkel im Grün (1,6 µm)
    und nicht lavendel (Eiswolken). Weiche Schwelle, Ränder um 1,5 km erweitert, nur bei Tageslicht."""
    import cv2
    R, G, B = schnee[..., 0], schnee[..., 1], schnee[..., 2]
    def ss(x):
        x = np.clip(x, 0, 1); return x * x * (3 - 2 * x)
    w = ss((R - G - 40) / 60) * ss((R - 110) / 50) * (1 - ss((B - 140) / 40))
    r = max(1, int(round(1.5 / km_px)))
    w = cv2.dilate(w.astype(np.float32), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1)))
    w = cv2.GaussianBlur(w, (0, 0), 0.8 / km_px)
    w = np.clip(w, 0, 1) * np.clip(tg_ * 2, 0, 1)        # in der Dämmerung auslaufend
    out = rgba.copy()
    out[..., 3] = rgba[..., 3] * (1 - w)
    return out


def nacht_auffuellen(rgba, lat, lon, tg_, bed, tex):
    """N2.4: nachts dort, wo das Modell ab 6/8 bedeckt ist (voll bei 8/8), Lücken im Satbild mit Wolken
    in der Optik der Modellwolken füllen; das vorhandene Satsignal bleibt obenauf."""
    import cv2
    c_img, b = bed
    lo0, la1, lo1, la0 = b[0][0], b[0][1], b[1][0], b[2][1]
    h, w = c_img.shape
    mx = ((lon - lo0) / (lo1 - lo0) * w).astype(np.float32)
    ys = np.array([merc(v) for v in lat])
    my = ((merc(la1) - ys) / (merc(la1) - merc(la0)) * h).astype(np.float32)
    MX, MY = np.meshgrid(mx, my)
    c = cv2.remap(cv2.GaussianBlur(c_img, (0, 0), 0.8), MX, MY, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    x = np.clip((c - 0.75) / 0.25, 0, 1); wgt = x * x * (3 - 2 * x) * (1 - tg_)
    if wgt.max() < 0.01:
        return rgba
    f = np.clip(c + 0.16 * tex * (0.4 + 4 * c * (1 - c)), 0, 1)
    af = np.power(np.clip((f - 0.08) / 0.55, 0, 1), 0.85) * 0.94 * wgt
    Lf = np.clip(140 + 60 * np.power(f, 0.85), 125, 228)
    a_s = rgba[..., 3] / 255.0
    A = a_s + af * (1 - a_s)
    out = rgba.copy()
    for i in range(3):
        out[..., i] = np.where(A > 1e-4, (rgba[..., i] * a_s + Lf * af * (1 - a_s)) / np.maximum(A, 1e-4), rgba[..., i])
    out[..., 3] = A * 255
    return out


def kacheln_jetzt(zeit):
    import cv2
    from concurrent.futures import ThreadPoolExecutor
    LON0, LON1, LAT0, LAT1 = BEREICHE["eu"][0]
    x0, x1 = int(math.floor(_kx(LON0, KZ))), int(math.floor(_kx(LON1, KZ) - 1e-9))
    y0, y1 = int(math.floor(_ky(LAT1, KZ))), int(math.floor(_ky(LAT0, KZ) - 1e-9))
    nx, ny = x1 - x0 + 1, y1 - y0 + 1
    km_px = 40075.0 / 2 ** KZ / 256 * math.cos(math.radians(50))
    sk = 0.77 / km_px
    # einheitlicher IR-Bezug je Breite aus einem groben Gesamtbild
    gw = 1024
    gh = int(round(gw * (merc(LAT1) - merc(LAT0)) / math.radians(LON1 - LON0)))
    irg = bild(zeit, gw, gh, (LON0, LON1, LAT0, LAT1), "ir105_hrfi", VIS_WMS).mean(-1)
    gys = merc(LAT1) - (np.arange(gh) + 0.5) / gh * (merc(LAT1) - merc(LAT0))
    band = max(8, int(gh * 300 / 4600))
    zeilen, mitten = [], []
    for r0 in range(0, gh, band):
        t = irg[r0:r0 + band]; t = t[t > 3]
        if t.size > 50:
            zeilen.append(float(np.percentile(t, 4))); mitten.append(float(gys[min(gh - 1, r0 + band // 2)]))
    zeilen, mitten = np.array(zeilen)[::-1], np.array(mitten)[::-1]
    winkel = _FASER if _FASER is not None else 40
    FZ = _fasern_periodisch(sk, winkel)
    BED = modell_bedeckung(zeit)
    TX = _textur_periodisch(sk * 0.66 / 0.77) if BED is not None else None
    ziel = os.path.join(ZIEL, "kacheln")
    import shutil
    shutil.rmtree(ziel, ignore_errors=True)
    # Zoom 6 als Gesamtbild für die gröberen Stufen
    z6 = np.zeros((ny * 128, nx * 128, 4), np.uint8)
    leer = None
    n_kach = 0
    def speichern(z, x, y, kachel):
        nonlocal leer, n_kach
        d = os.path.join(ziel, str(z), str(x)); os.makedirs(d, exist_ok=True)
        pfad = os.path.join(d, f"{y}.webp")
        if kachel[..., 3].max() < 4:
            if leer is None:
                b = io.BytesIO(); Image.fromarray(np.zeros((256, 256, 4), np.uint8), "RGBA").save(b, "WEBP", quality=50); leer = b.getvalue()
            open(pfad, "wb").write(leer); return
        Image.fromarray(kachel, "RGBA").save(pfad, "WEBP", quality=72, method=4)
        n_kach += 1
    bloecke = [(bx, by) for by in range(y0, y1 + 1, KBLOCK) for bx in range(x0, x1 + 1, KBLOCK)]
    def holen_block(b):
        bx, by = b
        ex, ey = min(bx + KBLOCK, x1 + 1), min(by + KBLOCK, y1 + 1)
        r = KRAND / 256
        box = (_klon(bx - r, KZ), _klon(ex + r, KZ), _klat(ey + r, KZ), _klat(by - r, KZ))
        w, h = (ex - bx) * 256 + 2 * KRAND, (ey - by) * 256 + 2 * KRAND
        geo = bild(zeit, w, h, box)
        ir = bild(zeit, w, h, box, "ir105_hrfi", VIS_WMS)
        ys = merc(box[3]) - (np.arange(h) + 0.5) / h * (merc(box[3]) - merc(box[2]))
        lat = np.degrees(np.arctan(np.sinh(ys))); lon = box[0] + (np.arange(w) + 0.5) / w * (box[1] - box[0])
        hoehe = sonnenhoehe(zeit, lat, lon)
        tagant = float(np.clip((hoehe + 6) / 12, 0, 1).mean())
        def opt(ebene, bed):
            if not bed:
                return None
            try:
                return bild(zeit, w, h, box, ebene, VIS_WMS)
            except Exception as e:  # noqa: BLE001
                print(f"sat[kacheln]: {ebene} fehlt ({str(e)[:80]})"); return None
        vis = opt("vis06_hrfi", tagant > 0.02)
        fog = opt("rgb_fog", tagant < 0.98)          # Nebel-RGB gibt es tagsüber nicht
        schnee = opt("rgb_snow", tagant > 0.05)      # Snow RGB (0,8 / 1,6 / 3,9 µm): Schnee rot-orange
        return b, (ex, ey), box, w, h, lat, lon, ys, geo, ir, vis, fog, tagant, schnee
    with ThreadPoolExecutor(2) as pool:
        for b, (ex, ey), box, w, h, lat, lon, ys, geo, ir, vis, fog, tagant, schnee in pool.map(holen_block, bloecke):
            bx, by = b
            global _VERSATZ
            _VERSATZ = ((by - y0) * 256 - KRAND, (bx - x0) * 256 - KRAND)
            t0_ = textur(geo, vis, fog, zeit, lat, lon, ir=ir if tagant < 0.98 else None, km_px=km_px).astype(np.float32)
            tg_ = np.clip((sonnenhoehe(zeit, lat, lon) - 3) / 7, 0, 1).astype(np.float32)
            ok = (geo.mean(-1) > 5).astype(np.float32)
            gx = (bx - x0) * 256 - KRAND + np.arange(w); gy = (by - y0) * 256 - KRAND + np.arange(h)
            fz = FZ[np.ix_(gy % FZ.shape[0], gx % FZ.shape[1])]
            irb = np.interp(ys, mitten, zeilen)
            rgba = wolken_s64(geo, ir, t0_, tg_, ok, km_px, km_filter=True, fz_extern=fz, ir_bg=irb)
            if schnee is not None:
                try:
                    rgba = schnee_entfernen(rgba, schnee, tg_, km_px)
                except Exception as e:  # noqa: BLE001
                    print("sat[kacheln]: Schneefilter fehlgeschlagen:", repr(e))
            if BED is not None and tagant < 0.98:
                try:
                    rgba = nacht_auffuellen(rgba, lat, lon, tg_, BED, TX[np.ix_(gy % TX.shape[0], gx % TX.shape[1])])
                except Exception as e:  # noqa: BLE001
                    print("sat[kacheln]: Nacht-Auffüllung fehlgeschlagen:", repr(e))
            rgba = rgba[KRAND:-KRAND, KRAND:-KRAND].clip(0, 255)
            # nur innerhalb des Europa-Datengebiets (wie Niederschlag/Modell), sonst ragt das Satbild darüber hinaus
            lo_c, la_c = lon[KRAND:-KRAND], lat[KRAND:-KRAND]
            drin = ((la_c >= LAT0) & (la_c <= LAT1))[:, None] & ((lo_c >= LON0) & (lo_c <= LON1))[None, :]
            rgba[..., 3] *= drin
            rgba = rgba.astype(np.uint8)
            for j in range(ey - by):
                for i in range(ex - bx):
                    speichern(KZ, bx + i, by + j, np.ascontiguousarray(rgba[j * 256:(j + 1) * 256, i * 256:(i + 1) * 256]))
            klein = cv2.resize(rgba, (rgba.shape[1] // 2, rgba.shape[0] // 2), interpolation=cv2.INTER_AREA)
            oy, ox = (by - y0) * 128, (bx - x0) * 128
            z6[oy:oy + klein.shape[0], ox:ox + klein.shape[1]] = klein
            print(f"sat[kacheln]: Block {bx},{by} fertig", flush=True)
        _VERSATZ = (0, 0)
    # gröbere Stufen 6 … 3: Kachelraster der Stufe z beginnt bei x0 >> (KZ - z)
    bild_z, z = z6, KZ - 1
    while z >= 3:
        f = 2 ** (KZ - z)
        ox_px, oy_px = (x0 % f) * 256 // f, (y0 % f) * 256 // f     # Versatz des Gesamtbildes im Raster der Stufe z
        X0, Y0 = x0 // f, y0 // f
        H_, W_ = bild_z.shape[:2]
        tx = (ox_px + W_ + 255) // 256; ty = (oy_px + H_ + 255) // 256
        voll = np.zeros((ty * 256, tx * 256, 4), np.uint8); voll[oy_px:oy_px + H_, ox_px:ox_px + W_] = bild_z
        for j in range(ty):
            for i in range(tx):
                speichern(z, X0 + i, Y0 + j, np.ascontiguousarray(voll[j * 256:(j + 1) * 256, i * 256:(i + 1) * 256]))
        bild_z = cv2.resize(bild_z, (max(1, W_ // 2), max(1, H_ // 2)), interpolation=cv2.INTER_AREA); z -= 1
    # Folgebilder +15 min … +3 h aus demselben einheitlichen Gesamtbild (Stufe 6), mit der Zugbahn verschoben
    folge = None
    try:
        if _EU_FLUSS is not None:
            fl, (EL0, EL1, EB0, EB1), ew, eh = _EU_FLUSS
            H6, W6 = z6.shape[:2]
            gl0, gl1 = _klon(x0, KZ), _klon(x1 + 1, KZ)
            gm1, gm0 = merc(_klat(y0, KZ)), merc(_klat(y1 + 1, KZ))
            gx6, gy6 = np.meshgrid(np.arange(W6, dtype=np.float32), np.arange(H6, dtype=np.float32))
            lon6 = gl0 + (gx6 + 0.5) / W6 * (gl1 - gl0)
            m6 = gm1 - (gy6 + 0.5) / H6 * (gm1 - gm0)
            ex = ((lon6 - EL0) / (EL1 - EL0) * ew).astype(np.float32)
            ey = ((merc(EB1) - m6) / (merc(EB1) - merc(EB0)) * eh).astype(np.float32)
            flx = cv2.remap(fl[..., 0], ex, ey, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            fly = cv2.remap(fl[..., 1], ex, ey, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            # Europa-Pixel -> Gesamtbild-Pixel
            flx *= (W6 / (gl1 - gl0)) / (ew / (EL1 - EL0)); fly *= (H6 / (gm1 - gm0)) / (eh / (merc(EB1) - merc(EB0)))
            basis = z6.astype(np.float32)
            ziel_w = 2400
            for k in range(1, SCHRITTE + 1):
                sf = k * SCHRITT_MIN / 30.0
                b = cv2.remap(basis, gx6 - flx * sf, gy6 - fly * sf, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
                b = cv2.resize(b, (ziel_w, int(round(H6 * ziel_w / W6))), interpolation=cv2.INTER_AREA)
                Image.fromarray(b.clip(0, 255).astype(np.uint8), "RGBA").save(os.path.join(ZIEL, f"k_f{k}.webp"), "WEBP",
                                                                                quality=70, alpha_quality=70, method=4)
            folge = {"n": SCHRITTE, "bounds": [[gl0, _klat(y0, KZ)], [gl1, _klat(y0, KZ)], [gl1, _klat(y1 + 1, KZ)], [gl0, _klat(y1 + 1, KZ)]]}
            print(f"sat[kacheln]: {SCHRITTE} Folgebilder aus dem Gesamtbild geschrieben")
    except Exception as e:  # noqa: BLE001
        print("sat[kacheln]: Folgebilder fehlgeschlagen:", repr(e))
    json.dump({"zeit": zeit.isoformat(), "minzoom": 3, "maxzoom": KZ, "folge": folge,
               "bounds": [_klon(x0, KZ), _klat(y1 + 1, KZ), _klon(x1 + 1, KZ), _klat(y0, KZ)]},
              open(os.path.join(ZIEL, "kacheln.json"), "w"))
    print(f"sat[kacheln]: {n_kach} Kacheln mit Wolken, Stufen 3–{KZ}, {nx}x{ny} Kacheln auf Stufe {KZ}")


_FASER = None


# Farbwelt der Satellitenwolken. "s64": bisher (hell, Relief, leicht bläulich);
# Werte nach WetterOnline: neutrales Mittelgrau (~180), dichte Wolken bis ~225, wenig Relief, dünne Wolken durchscheinend
FARBEN = {
    "s64": dict(L0=150, LS=100, LE=0.75, HP=1.4, REL=2.5, LO=120, HI=250, TINT=1.0, CI=(236, 241, 250), CA=1.0, AE=0.5),
    "wo1": dict(L0=140, LS=56, LE=0.85, HP=0.7, REL=1.0, LO=125, HI=228, TINT=0.0, CI=(188, 190, 193), CA=0.85, AE=0.5),
    "wo2": dict(L0=145, LS=62, LE=0.85, HP=1.2, REL=1.8, LO=125, HI=235, TINT=0.0, CI=(196, 198, 201), CA=0.9, AE=0.5),
    "wo3": dict(L0=140, LS=56, LE=0.85, HP=0.7, REL=1.0, LO=125, HI=228, TINT=0.0, CI=(188, 190, 193), CA=0.75, AE=0.8),
}
FARBWELT = "wo1"   # S7.1 (WetterOnline-Grau)


def wolken_s64(geo, ir, t0_, tg_, ok, km_px, km_filter=False, fz_extern=None, ir_bg=None):
    """Satellitenwolken in der Optik des Testbildes S6.4 (RGBA float, 0..255):
    - nachts: GeoColour-Helligkeit über dem dunklen Grund (Stadtlichter entfernt), tags: Wolkenhelligkeit t0_,
    - kantenerhaltend entrauscht, Schwelle 0,5 x Bildrauschen, Tonwertkompression (starke Signale behalten Struktur),
    - Feinstruktur in dichten Wolken verstärkt, leichtes Relief (Licht von Nordwesten), WetterOnline-Grautöne,
    - Cirrus aus IR 10,5 µm als faseriger Schleier (Faserrichtung aus den Streifen im IR-Bild)."""
    import cv2
    sk = 0.77 / max(km_px, 0.1)                       # Testbilder: ca. 0,77 km je Pixel
    px = lambda v: max(0.6, v * sk)                   # noqa: E731
    ip = (lambda v: max(3, int(round(v * sk)) | 1)) if km_filter else (lambda v: v)   # Fenstergrößen in km  # noqa: E731
    R, Bc = geo[..., 0], geo[..., 2]
    L = geo.mean(-1).astype(np.float32)
    m15 = cv2.medianBlur(np.clip(L, 0, 255).astype(np.uint8), ip(15)).astype(np.float32)
    gelb = ((R - Bc) > 12) & (L > 30)
    licht = gelb | ((L - m15) > 22) & ((R - Bc) > 0)
    # weiß übersteuerte Kerne großer Städte (z. B. Hamburg, Berlin): deutlich heller als die Umgebung (15/41 km)
    # und in der Nähe gelber Lichter – sonst bleibt nachts ein heller „Klops“ über der Wolkendecke
    m41 = cv2.medianBlur(np.clip(L, 0, 255).astype(np.uint8), ip(41)).astype(np.float32)
    nahe = cv2.dilate(gelb.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ip(5), ip(5)))) > 0
    licht = licht | ((((L - m15) > 15) | ((L - m41) > 25)) & nahe)
    licht = cv2.dilate(licht.astype(np.uint8), np.ones((ip(7), ip(7)), np.uint8)) > 0
    Lc = L.copy()
    for k in (9, 21, 41, 61):
        med = cv2.medianBlur(np.clip(np.where(licht, m15, Lc), 0, 255).astype(np.uint8), ip(k)).astype(np.float32)
        Lc = np.where(licht, med, Lc)
    gueltig = ok > 0.5
    # feste Bezugswerte für alle Ausschnitte (Europa und Mitteleuropa gleich, keine Kante an der Grenze)
    bg = 18.0
    bd = ip(5)
    den = cv2.bilateralFilter(Lc, bd, 6, 3 * (sk if km_filter else 1))
    s_n = np.clip(den - bg, 0, None)
    hpn = Lc - cv2.GaussianBlur(Lc, (0, 0), 2)
    sig = 3.6
    s_t = np.clip(t0_, 0, 1) * 160.0                  # tagsüber: Wolkenhelligkeit aus dem Sichtkanal
    sg = (1 - tg_) * s_n + tg_ * s_t
    t0, t1 = 0.5 * sig, 55.0
    P = FARBEN[FARBWELT]
    a = np.clip((sg - t0) / (t1 - t0), 0, 1) ** P["AE"] * 0.95
    v = 1 - np.exp(-sg / 70.0)
    Lw = P["L0"] + P["LS"] * np.power(v, P["LE"])
    hp = sg - cv2.GaussianBlur(sg, (0, 0), px(5))
    stark = np.clip((sg - 40) / 60, 0, 1)
    Lw = Lw + P["HP"] * stark * hp
    d = max(1, int(round(2 * sk)))
    bf = cv2.GaussianBlur(sg, (0, 0), px(2))
    sh = np.zeros_like(bf); sh[d:-d, d:-d] = bf[:-2 * d, :-2 * d] - bf[2 * d:, 2 * d:]
    Lw = np.clip(Lw + P["REL"] * np.clip((sg - 30) / 60, 0, 1) * sh, P["LO"], P["HI"])
    tint = np.clip((Bc - R) / 40, -0.3, 1) * 0.5 * (1 - tg_) * P["TINT"]
    rgb = np.dstack([Lw - 4 * tint, Lw - 1 * tint, np.minimum(255, Lw + 3 * tint + 3)])
    A = a
    if ir is not None:
        I = ir.mean(-1).astype(np.float32)
        # klarer Grund im IR schwankt mit der Breite: unteres Perzentil je Breitenstreifen (~300 km) als Bezug
        n = max(16, int(300 / km_px))
        zeilen = [] if ir_bg is None else None
        if ir_bg is None:
            for r0 in range(0, I.shape[0], n):
                teil = I[r0:r0 + n][gueltig[r0:r0 + n]]
                zeilen.append(float(np.percentile(teil, 4)) if teil.size > 100 else np.nan)
            zeilen = np.array(zeilen); zeilen = np.where(np.isfinite(zeilen), zeilen, np.nanmedian(zeilen))
            mitte = np.arange(len(zeilen)) * n + n / 2
            bgi = np.interp(np.arange(I.shape[0]), mitte, zeilen).astype(np.float32)[:, None]
        else:
            bgi = np.asarray(ir_bg, np.float32).reshape(-1, 1)          # Bezug von außen (ganz Europa einheitlich)
        sir = np.clip(cv2.bilateralFilter(I, bd, 6, 3) - bgi, 0, None)
        h = cv2.GaussianBlur(np.clip((sir - 10) / 60, 0, 1) ** 1.1, (0, 0), px(1.2))
        h = h * (1 - 0.6 * np.clip((sg - 40) / 60, 0, 1)) * gueltig
        try:
            if fz_extern is not None:
                raise StopIteration
            import build as B
            # Faserrichtung: Ausrichtung der IR-Streifen (Strukturtensor auf 1/4 Auflösung)
            hpI = I - cv2.GaussianBlur(I, (0, 0), px(8))
            hh_, ww_ = hpI.shape; c0_ = max(0, hh_ // 2 - 256); c1_ = max(0, ww_ // 2 - 256)
            fen = np.ascontiguousarray(hpI[c0_:c0_ + 512, c1_:c1_ + 512])
            def ori(x):
                x = cv2.resize(x, None, fx=0.5, fy=0.5)
                gx_ = cv2.Sobel(x, cv2.CV_32F, 1, 0); gy_ = cv2.Sobel(x, cv2.CV_32F, 0, 1)
                return float(np.degrees(0.5 * np.arctan2(2 * (gx_ * gy_).mean(), (gx_ * gx_).mean() - (gy_ * gy_).mean())))
            global _FASER
            o_ir = ori(cv2.resize(hpI, None, fx=0.5, fy=0.5))
            best = _FASER if _FASER is not None else min(range(0, 180, 10), key=lambda wk: abs((ori(B._wo_fasern(fen.shape, sk, wk)) - o_ir + 90) % 180 - 90))
            print('sat: Cirrus-Faserrichtung', best, round(o_ir, 1))
            _FASER = best                     # gleiche Faserrichtung für alle Ausschnitte
            fz = B._wo_fasern(I.shape, sk, best)
            av = np.clip(0.55 * 0.6 * h + 0.55 * h * fz, 0, 0.8)
        except StopIteration:
            av = np.clip(0.55 * 0.6 * h + 0.55 * h * fz_extern, 0, 0.8)
        except Exception as e:  # noqa: BLE001
            print("sat: Cirrusfasern nicht möglich:", repr(e)); av = 0.5 * h
        av = av[..., None] * P["CA"]; A3 = A[..., None]
        na = av + A3 * (1 - av)
        rgb = np.where(na > 1e-6, (np.array(P["CI"], np.float32) * av + rgb * A3 * (1 - av)) / np.maximum(na, 1e-6), rgb)
        A = na[..., 0]
    return np.dstack([rgb, A * 255 * gueltig]).clip(0, 255).astype(np.float32)


def bereich(zeit, box, breite, vor, name, loch=False):
    import cv2
    LON0, LON1, LAT0, LAT1 = box
    w = breite
    h = int(round(breite * (merc(LAT1) - merc(LAT0)) / math.radians(LON1 - LON0)))
    h -= h % 2
    ys = merc(LAT1) - (np.arange(h) + 0.5) / h * (merc(LAT1) - merc(LAT0))
    lat = np.degrees(np.arctan(np.sinh(ys)))
    lon = LON0 + (np.arange(w) + 0.5) / w * (LON1 - LON0)

    geo0 = bild(zeit, w, h, box)
    c0, ok0, tagant = bedeckung(geo0, zeit, lat, lon)
    try:  # Bedeckung "jetzt" für die Niederschlags-Nachbearbeitung (V28: Schauerwolken / wolkenfrei)
        os.makedirs(ROH, exist_ok=True)
        np.savez_compressed(os.path.join(ROH, f"{name}_bed.npz"), c=(np.clip(c0, 0, 1) * 255).astype(np.uint8)[::2, ::2],
                            lat=lat[::2].astype("float32"), lon=lon[::2].astype("float32"), zeit=zeit.isoformat())
    except Exception as e:  # noqa: BLE001
        print(f"sat[{name}]: Bedeckung nicht gespeichert:", repr(e))
    try:
        vis0 = bild(zeit, w, h, box, "vis06_hrfi", VIS_WMS) if tagant > 0.02 else None
    except Exception as e:  # noqa: BLE001
        print(f"sat[{name}]: Sichtkanal fehlt:", repr(e)); vis0 = None
    try:
        fog0 = bild(zeit, w, h, box, "rgb_fog", VIS_WMS) if tagant < 0.98 else None
    except Exception as e:  # noqa: BLE001
        print(f"sat[{name}]: Nebel-RGB fehlt:", repr(e)); fog0 = None
    import cv2 as _cv
    nebel0 = nebel_aus_rgb(fog0, zeit, lat, lon)
    km_px = (LON1 - LON0) / w * 111.32 * math.cos(math.radians(50))
    try:
        ir0 = bild(zeit, w, h, box, "ir105_hrfi", VIS_WMS)
    except Exception as e:  # noqa: BLE001
        print(f"sat[{name}]: Infrarot fehlt:", repr(e)); ir0 = None
    t0_ = textur(geo0, vis0, fog0, zeit, lat, lon, ir=ir0 if tagant < 0.98 else None, km_px=km_px).astype(np.float32)
    if ir0 is None or tagant >= 0.98:
        # Einzelne helle/dunkle Pixel (Rauschen im Nebel-RGB, Stadtlichter) entfernen: Median, bevor geglättet wird
        t0_ = _cv.medianBlur((t0_ * 255).astype(np.uint8), 5 if km_px < 1.2 else 3).astype(np.float32) / 255
    # Bedeckung für die Zugbahn auch um tiefe Wolken ergänzen
    c0g = c0.copy()                                           # nur GeoColour: für die Zugbahn (vergleichbar mit T-30)
    c0 = np.maximum(c0, np.clip((t0_ - 0.10) / 0.30, 0, 1) * ok0)
    t0_ = _cv.GaussianBlur(t0_, (0, 0), 0.8)
    print(f"sat[{name}]: {w}x{h} Pixel, mittlere Bedeckung {c0[ok0].mean():.0%}, gültig {ok0.mean():.0%}, Tag-Anteil {tagant:.0%}")
    if ok0.mean() < 0.5:
        print(f"sat[{name}]: zu wenig gültige Pixel"); return

    # Zugbewegung aus dem Bild 30 min vorher (optischer Fluss auf 1/4-Auflösung, stark geglättet)
    fluss = np.zeros((h, w, 2), np.float32)
    try:
        zv = zeit - dt.timedelta(minutes=30)
        c1, ok1, _ = bedeckung(bild(zv, w, h, box), zv, lat, lon)
        f = 4
        a1 = cv2.resize((c1 * 255).astype(np.uint8), (w // f, h // f), interpolation=cv2.INTER_AREA)
        a0 = cv2.resize((c0g * 255).astype(np.uint8), (w // f, h // f), interpolation=cv2.INTER_AREA)
        fl = cv2.calcOpticalFlowFarneback(a1, a0, None, 0.5, 4, 25, 5, 7, 1.5, 0)   # Pixel je 30 min
        fl = cv2.GaussianBlur(fl, (0, 0), 6)
        betrag = np.hypot(fl[..., 0], fl[..., 1])
        fl *= np.minimum(1, 15 / np.maximum(betrag, 1e-6))[..., None]              # max. ca. 80 km/30 min
        fluss = cv2.resize(fl, (w, h), interpolation=cv2.INTER_LINEAR) * f
        km_px = (LON1 - LON0) / w * 111.32 * math.cos(math.radians(50))
        print(f"sat[{name}]: Zugbewegung im Mittel {np.hypot(fluss[...,0], fluss[...,1]).mean() * km_px * 2:.0f} km/h")
    except Exception as e:  # noqa: BLE001
        print(f"sat[{name}]: keine Zugbewegung (nur Standbild):", repr(e))

    os.makedirs(ZIEL, exist_ok=True)
    if name == "eu":
        global _EU_FLUSS
        _EU_FLUSS = (fluss.astype(np.float32), (LON0, LON1, LAT0, LAT1), w, h)
        try:   # Zugbahn (Pixel je 30 min) für die Stationsechos (stationen.py), auf 1/4 verkleinert
            for _ziel in (os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "satfluss.npz"), os.path.join(ROH, "satfluss.npz")):
                os.makedirs(os.path.dirname(_ziel), exist_ok=True)
                np.savez_compressed(_ziel, fl=fluss[::4, ::4].astype(np.float32), box=np.array([LON0, LON1, LAT0, LAT1]),
                                    wh=np.array([w, h]), zeit=np.array(zeit.timestamp()))
        except Exception as e:  # noqa: BLE001
            print("sat: Zugbahn nicht gespeichert:", repr(e))
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    rampe = np.clip(np.minimum.reduce([gx, gy, w - 1 - gx, h - 1 - gy]) / 40.0, 0, 1)
    try:
        import build as _B
        LO2, LA2 = np.meshgrid(lon, lat)
        if vor:
            rampe = _B.d2_rampe(LO2, LA2)           # gleiche Rampe wie Nebel/Europa-Gegenstück (60 km)
    except Exception as e:  # noqa: BLE001
        print("sat: Rechteck-Rampe nicht verfügbar:", repr(e)); _B = None
    if loch and _B is not None:
        aussen = 1.0 - _B.d2_rampe(LO2, LA2)
    elif loch:
        # Im Mitteleuropa-Ausschnitt liegt das feine Bild darüber: dort das Europabild aussparen (weicher Rand)
        dl0, dl1, db0, db1 = D2_BOX
        px = (gx + 0.5) / w * (LON1 - LON0) + LON0
        py = merc(LAT1) - (gy + 0.5) / h * (merc(LAT1) - merc(LAT0))
        sx = w / (LON1 - LON0); sy = h / (merc(LAT1) - merc(LAT0))
        innen = np.minimum.reduce([(px - dl0) * sx, (dl1 - px) * sx, (py - merc(db0)) * sy, (merc(db1) - py) * sy])
        rand_eu = 40.0 * (D2_BOX[1] - D2_BOX[0]) / BEREICHE["d2"][1] * sx    # gleiche Breite wie die Rampe des feinen Bildes
        aussen = (innen < rand_eu * 1.05).astype(np.float32)          # unter der Randrampe des feinen Bildes bleibt Europa voll
    else:
        aussen = 1.0
    zeiten = []
    nebel_frames = []
    tg_ = np.clip((sonnenhoehe(zeit, lat, lon) - 3) / 7, 0, 1).astype(np.float32)   # Tagesanteil (Sichtkanal)
    try:
        s64 = wolken_s64(geo0, ir0, t0_, tg_, ok0.astype(np.float32), km_px)
        print(f"sat[{name}]: Darstellung S6.4")
    except Exception as e:  # noqa: BLE001
        print(f"sat[{name}]: S6.4 fehlgeschlagen, bisherige Darstellung:", repr(e)); s64 = None
    for k in range(SCHRITTE + 1):
        s = k * SCHRITT_MIN / 30.0
        mx_, my_ = gx - fluss[..., 0] * s, gy - fluss[..., 1] * s
        ck = cv2.remap(c0.astype(np.float32), mx_, my_, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        gk = cv2.remap(ok0.astype(np.float32), mx_, my_, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        # gleicher Stil wie die Modellwolken (build.py)
        grau = np.clip(205 - 35 * ck, 0, 255)
        alpha = np.where(ck < 0.05, 0, np.clip(30 + np.power(ck, 0.8) * 205, 0, 235)) * (gk > 0.5)
        if vor:                                    # feines Bild am Rand weich ins Europabild übergehen lassen
            alpha = alpha * rampe
        alpha = alpha * aussen
        # "Wolken 2" (Vorschlag A): echte Helligkeit als Wolke, Alpha aus der Helligkeit
        tk = cv2.remap(t0_, mx_, my_, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
        # Deckkraft: nachts wie Testbild 7.5, tagsüber (Sichtkanal) kräftiger, damit geschlossene Felder deckend sind
        a_n = np.power(np.clip((tk - 0.08) / 0.55, 0, 1), 0.85) * 0.94
        a_t = np.power(np.clip((tk - 0.10) / 0.30, 0, 1), 0.7) * 0.94
        a2 = ((1 - tg_) * a_n + tg_ * a_t) * 255 * (gk > 0.5)
        if vor:
            a2 = a2 * rampe
        a2 = a2 * aussen
        L2 = 165 + 70 * np.power(np.clip(tk, 0, 1), 0.7)          # dünn = durchscheinend grau, dicht = deckend hell
        bild_w2 = np.dstack([L2, L2, np.minimum(255, L2 + 4), a2]).astype(np.uint8)
        if s64 is not None:
            b64 = cv2.remap(s64, mx_, my_, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            b64[..., 3] *= (gk > 0.5)
            if vor:
                b64[..., 3] *= rampe
            b64[..., 3] *= aussen
            bild_w2 = b64.clip(0, 255).astype(np.uint8)
        if w > 1800 and k > 0:                     # Ladezeit: Folgebilder auf ca. 1,4 km je Pixel, „jetzt“ in voller Auflösung
            bild_w2 = cv2.resize(bild_w2, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        Image.fromarray(bild_w2, "RGBA").save(os.path.join(ZIEL, f"{vor}w2_f{k}.webp"), "WEBP",
                                              quality=70, alpha_quality=70, method=4)
        if nebel0 is not None:
            # Satellitennebel (0..1) mit der Zugbahn verschieben
            nk = cv2.remap(nebel0, mx_, my_, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0) * (gk > 0.5)
            tk_ = zeit + dt.timedelta(minutes=k * SCHRITT_MIN)
            if vor:
                # Mitteleuropa: build.py addiert ihn zum ICON-D2-Nebel (gleiches Gitter wie dort), hier nur sammeln
                nebel_frames.append(cv2.resize(nk, (w // 4, h // 4), interpolation=cv2.INTER_AREA))
            else:
                # Europa: Modellnebel (ICON-EU, 0..1) und Satellitennebel auf eine Skala, addieren, dann gemeinsam
                # weichzeichnen und wie der Modellnebel darstellen – ein Datensatz, ein weicher Rand
                mod = modellnebel(tk_, w, h)
                f_ = np.clip(nk + (mod if mod is not None else 0.0), 0, 1).astype(np.float32)
                f_ = cv2.GaussianBlur(f_, (0, 0), 2.0)
                e = np.clip((f_ - 0.25) / 0.35, 0, 1); e = e * e * (3 - 2 * e)
                an = e * 175 * aussen
                nb = np.zeros((h, w, 4), np.uint8); nb[..., 0], nb[..., 1], nb[..., 2] = 255, 214, 10
                nb[..., 3] = an.astype(np.uint8)
                Image.fromarray(nb, "RGBA").save(os.path.join(ZIEL, f"nebel_f{k}.png"), compress_level=6)
        zeiten.append((zeit + dt.timedelta(minutes=k * SCHRITT_MIN)).isoformat())
    if vor and nebel_frames:
        os.makedirs(ROH, exist_ok=True)
        np.savez_compressed(os.path.join(ROH, "d2_nebel.npz"), f=(np.stack(nebel_frames) * 255).astype(np.uint8),
                            lat=lat[:h // 4 * 4].reshape(-1, 4).mean(1).astype("float32"), lon=lon[:w // 4 * 4].reshape(-1, 4).mean(1).astype("float32"),
                            zeit=zeit.isoformat())
    elif vor:
        try:
            os.remove(os.path.join(ROH, "d2_nebel.npz"))
        except OSError:
            pass
    json.dump({"zeit": zeit.isoformat(), "zeiten": zeiten,
               "bounds": [[LON0, LAT1], [LON1, LAT1], [LON1, LAT0], [LON0, LAT0]],
               "quelle": "EUMETSAT Meteosat-12 GeoColour", "nebel": (nebel0 is not None) and not vor},
              open(os.path.join(ZIEL, vor + "meta.json"), "w", encoding="utf-8"))
    print(f"sat[{name}]: {SCHRITTE + 1} Bilder geschrieben")
    return True


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("sat: fehlgeschlagen:", repr(e))
    sys.exit(0)
