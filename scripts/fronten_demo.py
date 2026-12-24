#!/usr/bin/env python3
"""
Fronten-Versuche (Demo) für den ganzen Europa-Ausschnitt: vier Verfahren nebeneinander, damit wir sie
auf der Karte vergleichen können. Läuft nur, solange scripts/fronten_demo.aktiv existiert.

Ergebnis: site/demo/fronten_v1.json … fronten_v4.json (GeoJSON, typ = kalt/warm/stat/okkl) und
site/demo/fronten_meta.json (Gültigkeitszeit, Beschreibung der Verfahren).

Gemeinsame Grundlage (ICON-EU, aktuelle volle Stunde):
  theta_e in 850 hPa, Wind 850 hPa, Bodendruck, Niederschlag (1 h) und Gesamtbedeckung.
  Wolken-/Regenband B = geglättete Mischung aus Bedeckung und Niederschlag (0..1).

V1  Okklusion als „Spur“: vom Tiefkern schrittweise entlang des theta_e-Rückens und des Wolkenbands
    nach außen, je Schritt höchstens 12° Richtungsänderung -> kann sich nicht kringeln oder kreuzen.
    Kalt-/Warmfronten nach Hewson (theta_e-Gradient) wie bisher, aber nur im Wolkenband.
V2  Wolkenband-Achsen: Mittellinien der Wolken-/Regenbänder sind die Fronten. Art nach der
    Temperaturadvektion (Warmluft- bzw. Kaltluftzufuhr), nahe dem Tief im theta_e-Rücken: Okklusion.
V3  Hewson mit stärkerer Glättung und Wolkenband-Maske, Linien vereinfacht und geglättet;
    Okklusion wie V1.
V4  Konzeptmodell (norwegisches Zyklonenmodell): je Tief Okklusion als Spur bis zum Okklusionspunkt,
    von dort Warmfront und Kaltfront als Spuren entlang der stärksten Frontalzone im Wolkenband
    (Warmfront nach Osten/Süden ausholend, Kaltfront nach Süden/Südwesten).
"""
import datetime as dt
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build as B  # noqa: E402
import eu as E  # noqa: E402

AKTIV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fronten_demo.aktiv")
ZIEL = os.path.join(B.OUT, "demo")
ST = 8                                                    # Rechengitter: jedes 8. EU-Bildpixel (ca. 22 km)


# ----------------------------------------------------------------------------------------------
# Felder
# ----------------------------------------------------------------------------------------------
class Felder:
    def __init__(self, t850, rh850, u850, v850, pmsl, rr, cl, kerne):
        from scipy.ndimage import gaussian_filter
        GLON, GLAT = E.gitter()
        self.la, self.lo = GLAT[::ST, ::ST], GLON[::ST, ::ST]
        s = (slice(None, None, ST), slice(None, None, ST))
        T, RH = t850[s], rh850[s]
        ok = np.isfinite(T) & np.isfinite(RH)
        self.ok = ok
        tc = np.where(ok, T, np.nanmean(T)) - 273.15
        e = np.clip(np.where(ok, RH, 50.0), 1, 100) / 100 * 6.112 * np.exp(17.67 * tc / (tc + 243.5))
        r = 0.622 * e / (850.0 - e)
        self.the_roh = (tc + 273.15 + 2.5e6 * r / 1004.0) * (1000.0 / 850.0) ** 0.2854
        self.U = gaussian_filter(np.nan_to_num(u850[s]), 2.0)
        self.V = gaussian_filter(np.nan_to_num(v850[s]), 2.0)
        P = pmsl[s]
        self.P = gaussian_filter(np.where(np.isfinite(P), P, np.nanmean(P)), 2.0)
        R = gaussian_filter(np.nan_to_num(rr[s], nan=0.0), 1.5)
        C = gaussian_filter(np.nan_to_num(cl[s], nan=0.0), 1.5)
        # Wolken-/Regenband: dichte Bewölkung zählt, Niederschlag verstärkt
        self.B = np.clip(gaussian_filter(0.65 * np.clip((C - 0.55) / 0.4, 0, 1) + 0.6 * np.clip(R / 0.6, 0, 1), 1.5), 0, 1)
        self.dx = np.radians(self.lo[0, 1] - self.lo[0, 0]) * 6371.0 * np.cos(np.radians(self.la))   # km je Spalte
        self.dy = np.abs(np.gradient(self.la, axis=0)) * np.pi / 180 * 6371.0                     # km je Zeile
        self.tiefs = [k for k in kerne if k.get("t") == "T"]
        px_, py_ = self.grad(self.P)
        pxx, _ = self.grad(px_); _, pyy = self.grad(py_)
        self.LAP = (pxx + pyy) * 1e4                       # hPa je (100 km)^2, > 0 in Rinnen

    def grad(self, a):
        gy_, gx_ = np.gradient(a)
        return gx_ / self.dx, -gy_ / self.dy               # je km, y nach Norden

    def theta(self, sigma):
        from scipy.ndimage import gaussian_filter
        return gaussian_filter(self.the_roh, sigma)

    def ruecken(self, a):
        """Hesse-Analyse: stärkste Krümmung quer zum Rücken (lam < 0 am Rücken), Richtung quer dazu, und
        R = Ableitung quer zur Achse (= 0 auf der Achse)."""
        ax, ay = self.grad(a)
        axx, axy = self.grad(ax); _, ayy = self.grad(ay)
        sp = (axx + ayy) / 2
        wurz = np.sqrt(((axx - ayy) / 2) ** 2 + axy ** 2)
        lam = sp - wurz
        ang = 0.5 * np.arctan2(2 * axy, axx - ayy) + np.pi / 2
        ex, ey = np.cos(ang), np.sin(ang)
        return lam, ex, ey, ax * ex + ay * ey

    def probe(self, a, r, c):
        from scipy.ndimage import map_coordinates
        return float(map_coordinates(a, [[r], [c]], order=1, mode="nearest")[0])

    def lonlat(self, r, c):
        return self.probe(self.lo, r, c), self.probe(self.la, r, c)

    def rc(self, lon, lat):
        r = float(np.argmin(np.abs(self.la[:, 0] - lat)))
        c = float(np.argmin(np.abs(self.lo[0, :] - lon)))
        return r, c

    def km(self, a, b):
        return math.hypot((a[0] - b[0]) * 111.32 * math.cos(math.radians((a[1] + b[1]) / 2)), (a[1] - b[1]) * 111.32)


# ----------------------------------------------------------------------------------------------
# Spurverfolgung (Richtung in Grad, mathematisch: 0 = Osten, 90 = Norden)
# ----------------------------------------------------------------------------------------------
def spur(F, r, c, richtung, wert, schritt_km=30.0, max_km=1200.0, max_dreh=12.0, min_wert=0.25, sperre=None):
    """Folgt dem Feld `wert` (0..1) von (r, c) aus. Je Schritt höchstens `max_dreh` Grad Richtungsänderung,
    daher keine Kringel. `sperre`: Punkte (lon, lat), denen die Spur nicht näher als 120 km kommen darf."""
    pts = [F.lonlat(r, c)]
    weg, schwach = 0.0, 0
    while weg < max_km:
        best = None
        for d in np.linspace(-max_dreh, max_dreh, 7):
            a = math.radians(richtung + d)
            dxk, dyk = math.cos(a) * schritt_km, math.sin(a) * schritt_km
            rr = r - dyk / max(F.probe(F.dy, r, c), 1e-3)
            cc = c + dxk / max(F.probe(F.dx, r, c), 1e-3)
            if not (1 <= rr < F.la.shape[0] - 2 and 1 <= cc < F.la.shape[1] - 2):
                continue
            w = wert(rr, cc) - 0.004 * abs(d)            # leichte Vorliebe für gerade Linien
            if best is None or w > best[0]:
                best = (w, rr, cc, richtung + d)
        if best is None:
            break
        w, r, c, richtung = best
        p = F.lonlat(r, c)
        if sperre and any(F.km(p, q) < 120 for q in sperre):
            break
        schwach = schwach + 1 if w < min_wert else 0
        if schwach >= 2:                                  # zwei schwache Schritte hintereinander: Ende
            pts = pts[:-1]
            break
        pts.append(p)
        weg += schritt_km
    return pts, richtung


def okklusionen(F, the, gew_band=0.45):
    """Je Tief (<= 1005 hPa) eine Okklusion als Spur vom Kern entlang theta_e-Rücken und Wolkenband."""
    lam, ex, ey, R = F.ruecken(the)
    LAM = -lam * 1e4                                       # > 0 am Rücken
    ruck = np.clip(LAM / 0.8, 0, 1)
    score = (1 - gew_band) * ruck + gew_band * F.B + 0.15 * np.clip(F.LAP / 0.6, 0, 1)
    out = []
    for k in F.tiefs:
        if k["hpa"] > 1005:
            continue
        r0, c0 = F.rc(k["lon"], k["lat"])
        # Startrichtung: Kreis mit 200 km Radius absuchen
        best = None
        for d in range(0, 360, 15):
            a = math.radians(d)
            rr = r0 - math.sin(a) * 200 / max(F.probe(F.dy, r0, c0), 1e-3)
            cc = c0 + math.cos(a) * 200 / max(F.probe(F.dx, r0, c0), 1e-3)
            if not (1 <= rr < F.la.shape[0] - 2 and 1 <= cc < F.la.shape[1] - 2):
                continue
            # Okklusionen zeigen auf der Nordhalbkugel vom Tief meist nach Süden bis Osten
            w = F.probe(score, rr, cc) + (0.1 if 200 <= d <= 360 else 0.0)
            if best is None or w > best[0]:
                best = (w, d)
        if best is None or best[0] < 0.35:
            continue
        pts, rich = spur(F, r0, c0, best[1], lambda r, c: F.probe(score, r, c), max_km=1000, max_dreh=12, min_wert=0.3)
        if len(pts) >= 9:                                  # mindestens ca. 250 km
            out.append({"tief": k, "pts": pts, "richtung": rich})
    return out


def hewson(F, the, min_g=3.0, maske_band=0.0, min_km=350.0):
    """Kalt-/Warm-/stationäre Fronten nach Hewson (Maximum des theta_e-Gradienten), optional nur im Wolkenband."""
    import contourpy
    from scipy.ndimage import map_coordinates
    gx, gy = F.grad(the)
    G = np.hypot(gx, gy) * 100
    nx, ny = gx / np.maximum(G / 100, 1e-9), gy / np.maximum(G / 100, 1e-9)
    Gx, Gy = F.grad(G)
    D = Gx * nx + Gy * ny
    Dx, Dy = F.grad(D)
    DD = Dx * nx + Dy * ny
    rinne = np.clip(F.LAP / 0.6, 0, 1)
    MG = min_g - 1.0 * rinne - 1.0 * F.B
    zul = (F.LAP > -0.3) & (F.P < 1030) & (F.B >= maske_band)
    gen = contourpy.contour_generator(np.arange(D.shape[1]), np.arange(D.shape[0]), np.where(F.ok, D, np.nan), line_type="Separate")
    out = []
    for seg in gen.lines(0.0):
        if len(seg) < 4:
            continue
        cc, rr = seg[:, 0], seg[:, 1]
        smp = lambda a: map_coordinates(a, [rr, cc], order=1, mode="nearest")  # noqa: E731
        gut = (smp(G) > smp(MG)) & (smp(DD) < 0) & (smp(zul.astype(float)) > 0.5)
        vn = smp(F.U) * smp(nx) + smp(F.V) * smp(ny)
        typ = np.where(vn > 1.5, 1, np.where(vn < -1.5, 2, 3)) * gut
        lon_s, lat_s = smp(F.lo), smp(F.la)
        i = 0
        while i < len(typ):
            j = i
            while j + 1 < len(typ) and typ[j + 1] == typ[i]:
                j += 1
            if typ[i] and j - i >= 2:
                pts = list(zip(lon_s[i:j + 1].tolist(), lat_s[i:j + 1].tolist()))
                if laenge(F, pts) >= min_km:
                    out.append(({1: "kalt", 2: "warm", 3: "stat"}[int(typ[i])], pts))
            i = j + 1
    return out


def bandachsen(F, the, min_km=300.0):
    """V2: Mittellinien der Wolken-/Regenbänder; Art nach Temperaturadvektion, Okklusion nahe Tiefs im theta_e-Rücken."""
    import contourpy
    from scipy.ndimage import map_coordinates
    lamb, exb, eyb, Rb = F.ruecken(F.B)
    LAMB = -lamb * 1e4
    gx, gy = F.grad(the)
    G = np.hypot(gx, gy) * 100
    adv = -(F.U * gx + F.V * gy) * 3600 * 3                 # K je 3 h (> 0: Warmluftzufuhr)
    lam_t, *_ = F.ruecken(the)
    ruck_t = -lam_t * 1e4
    nah = np.full(F.B.shape, np.inf)
    for k in F.tiefs:
        d = np.hypot((F.lo - k["lon"]) * 111.32 * np.cos(np.radians(F.la)), (F.la - k["lat"]) * 111.32)
        nah = np.minimum(nah, d)
    gen = contourpy.contour_generator(np.arange(Rb.shape[1]), np.arange(Rb.shape[0]), np.where(F.ok, Rb, np.nan), line_type="Separate")
    out = []
    for seg in gen.lines(0.0):
        if len(seg) < 4:
            continue
        cc, rr = seg[:, 0], seg[:, 1]
        smp = lambda a: map_coordinates(a, [rr, cc], order=1, mode="nearest")  # noqa: E731
        band = (smp(F.B) > 0.45) & (smp(LAMB) > 0.15) & (smp(G) > 1.2)
        okk = (smp(nah) < 700) & (smp(ruck_t) > 0.25)
        a_ = smp(adv)
        typ = np.where(okk, 4, np.where(a_ > 0.6, 2, np.where(a_ < -0.6, 1, 3))) * band
        lon_s, lat_s = smp(F.lo), smp(F.la)
        i = 0
        while i < len(typ):
            j = i
            while j + 1 < len(typ) and typ[j + 1] == typ[i]:
                j += 1
            if typ[i] and j - i >= 2:
                pts = list(zip(lon_s[i:j + 1].tolist(), lat_s[i:j + 1].tolist()))
                if laenge(F, pts) >= (220 if typ[i] == 4 else min_km):
                    out.append(({1: "kalt", 2: "warm", 3: "stat", 4: "okkl"}[int(typ[i])], pts))
            i = j + 1
    return out


def konzeptmodell(F, the):
    """V4: je Tief Okklusion (Spur) bis zum Okklusionspunkt, von dort Warm- und Kaltfront als Spuren."""
    gx, gy = F.grad(the)
    G = np.hypot(gx, gy) * 100
    Gn = np.clip(G / 4.0, 0, 1)
    score = 0.6 * Gn + 0.4 * F.B
    linien = []
    belegt = []
    for o in okklusionen(F, the):
        pts = o["pts"]
        linien.append(("okkl", pts))
        tp = pts[-1]
        r, c = F.rc(*tp)
        # Warmfront holt links aus (in Zugrichtung gesehen), Kaltfront rechts
        for art, dreh, mx in (("warm", 75, 1500), ("kalt", -55, 2000)):
            wpts, _ = spur(F, r, c, o["richtung"] + dreh, lambda rr, cc: F.probe(score, rr, cc),
                           schritt_km=30, max_km=mx, max_dreh=10, min_wert=0.35, sperre=belegt)
            if len(wpts) >= 8:
                linien.append((art, wpts))
        belegt += pts
    if not linien:                                         # kein ausgeprägtes Tief: Hewson als Rückfall
        linien = hewson(F, F.theta(3.5), maske_band=0.35)
    return linien


# ----------------------------------------------------------------------------------------------
# Nachbearbeitung
# ----------------------------------------------------------------------------------------------
def laenge(F, pts):
    return sum(F.km(pts[k], pts[k + 1]) for k in range(len(pts) - 1))


def chaikin(pts, n=2):
    p = [tuple(x) for x in pts]
    for _ in range(n):
        if len(p) < 3:
            break
        q = [p[0]]
        for a, b in zip(p[:-1], p[1:]):
            q += [(0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]), (0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1])]
        q.append(p[-1])
        p = q
    return p


def vereinfachen(pts, tol=0.15):
    """Douglas-Peucker in Grad."""
    if len(pts) < 3:
        return pts
    a, b = np.array(pts[0]), np.array(pts[-1])
    ab = b - a
    n = np.hypot(*ab) or 1e-9
    d = [abs(ab[0] * (p[1] - a[1]) - ab[1] * (p[0] - a[0])) / n for p in pts[1:-1]]
    i = int(np.argmax(d)) + 1
    if d[i - 1] > tol:
        return vereinfachen(pts[:i + 1], tol)[:-1] + vereinfachen(pts[i:], tol)
    return [pts[0], pts[-1]]


def schneiden(p1, p2, q1, q2):
    d = (p2[0] - p1[0]) * (q2[1] - q1[1]) - (p2[1] - p1[1]) * (q2[0] - q1[0])
    if abs(d) < 1e-12:
        return False
    t = ((q1[0] - p1[0]) * (q2[1] - q1[1]) - (q1[1] - p1[1]) * (q2[0] - q1[0])) / d
    u = ((q1[0] - p1[0]) * (p2[1] - p1[1]) - (q1[1] - p1[1]) * (p2[0] - p1[0])) / d
    return 0 < t < 1 and 0 < u < 1


def kreuzungsfrei(F, linien):
    """Linien, die eine längere Linie kreuzen, werden an der Kreuzung abgeschnitten (kürzeres Stück weg);
    Okklusionen haben Vorrang. Selbstkreuzungen werden ebenfalls abgeschnitten."""
    prio = {"okkl": 0, "kalt": 1, "warm": 1, "stat": 2}
    linien = sorted(linien, key=lambda t: (prio[t[0]], -laenge(F, t[1])))
    fertig = []
    for art, pts in linien:
        # Selbstkreuzung: ab der ersten Kreuzung abschneiden
        cut = len(pts)
        for i in range(len(pts) - 1):
            for j in range(i + 2, min(cut, len(pts)) - 1):
                if schneiden(pts[i], pts[i + 1], pts[j], pts[j + 1]):
                    cut = min(cut, j + 1)
        pts = pts[:cut]
        # Kreuzung mit schon gesetzten Linien (Berühren an den Enden ist erlaubt)
        for _, q in fertig:
            for i in range(len(pts) - 1):
                if any(schneiden(pts[i], pts[i + 1], q[j], q[j + 1]) for j in range(len(q) - 1)):
                    pts = pts[:i + 1]
                    break
        if len(pts) >= 3 and laenge(F, pts) >= (200 if art == "okkl" else 250):
            fertig.append((art, pts))
    return fertig


def geojson(linien):
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"typ": a},
         "geometry": {"type": "LineString", "coordinates": [[round(x, 2), round(y, 2)] for x, y in p]}}
        for a, p in linien]}


def fertigmachen(F, linien, tol=0.12):
    linien = [(a, chaikin(vereinfachen(p, tol), 2)) for a, p in linien]
    return kreuzungsfrei(F, linien)


def verfahren(F):
    ergebnisse = {}
    # V1: Okklusion als Spur + Hewson im Wolkenband
    the = F.theta(2.5)
    okk = okklusionen(F, the)
    fr = [(a, p) for a, p in hewson(F, the, maske_band=0.3)
          if not any(min(F.km(x, y) for x in p for y in o["pts"][::3]) < 150 for o in okk)]
    ergebnisse["v1"] = fertigmachen(F, [("okkl", o["pts"]) for o in okk] + fr)
    # V2: Wolkenband-Achsen
    ergebnisse["v2"] = fertigmachen(F, bandachsen(F, F.theta(3.0)), tol=0.15)
    # V3: Hewson stark geglättet + Bandmaske, Okklusion wie V1
    the3 = F.theta(4.0)
    okk3 = okklusionen(F, the3)
    fr3 = [(a, p) for a, p in hewson(F, the3, min_g=2.6, maske_band=0.4, min_km=450)
           if not any(min(F.km(x, y) for x in p for y in o["pts"][::3]) < 150 for o in okk3)]
    ergebnisse["v3"] = fertigmachen(F, [("okkl", o["pts"]) for o in okk3] + fr3, tol=0.2)
    # V4: Konzeptmodell
    ergebnisse["v4"] = fertigmachen(F, konzeptmodell(F, F.theta(3.0)), tol=0.15)
    return ergebnisse


# ----------------------------------------------------------------------------------------------
# Verfeinerung von V1 (Runde 2): V1.1 … V1.4
# ----------------------------------------------------------------------------------------------
def tiefs_mit_rand(F, kerne):
    """Tiefkerne auch am Rand des Ausschnitts (dort lässt druckkerne() nichts zu); Schwelle 1012 hPa."""
    from scipy.ndimage import minimum_filter, uniform_filter
    P = F.P
    km = float(np.median(F.dy))
    m = (P == minimum_filter(P, size=int(900 / km) | 1, mode="nearest"))
    umfeld = uniform_filter(P, size=int(1400 / km) | 1, mode="nearest")
    out = [dict(k) for k in kerne if k.get("t") == "T"]
    for i, j in zip(*np.nonzero(m)):
        v = float(P[i, j])
        if v <= 1012 and float(umfeld[i, j]) - v >= 2.0:
            k = {"t": "T", "lat": round(float(F.la[i, j]), 2), "lon": round(float(F.lo[i, j]), 2), "hpa": int(round(v))}
            if all(F.km((k["lon"], k["lat"]), (q["lon"], q["lat"])) > 500 for q in out):
                out.append(k)
    return out


def richtung_ende(F, pts, am_ende=True, n=4):
    a, b = (pts[-1 - n] if len(pts) > n else pts[0], pts[-1]) if am_ende else (pts[n] if len(pts) > n else pts[-1], pts[0])
    dx = (b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2))
    return math.degrees(math.atan2(b[1] - a[1], dx))


def verbinden(F, linien, gap=400.0, winkel=55.0):
    """Gleichartige Stücke verbinden, wenn die Enden nahe beieinander liegen und die Richtung passt."""
    lin = [[a, list(p)] for a, p in linien]
    geaendert = True
    while geaendert:
        geaendert = False
        for i in range(len(lin)):
            for j in range(len(lin)):
                if i == j or lin[i][0] != lin[j][0]:
                    continue
                A, Bp = lin[i][1], lin[j][1]
                for rev in (False, True):
                    Bq = Bp[::-1] if rev else Bp
                    if F.km(A[-1], Bq[0]) < gap:
                        d1 = richtung_ende(F, A, True)
                        d2 = richtung_ende(F, Bq, False) + 180
                        diff = abs((d1 - d2 + 180) % 360 - 180)
                        if diff < winkel:
                            lin[i][1] = A + Bq
                            del lin[j]
                            geaendert = True
                            break
                if geaendert:
                    break
            if geaendert:
                break
    return [(a, p) for a, p in lin]


def verlaengern(F, linien, the, max_km=900.0):
    """Fronten an beiden Enden entlang der stärksten theta_e-Zone im Wolkenband weiterführen."""
    gx, gy = F.grad(the)
    G = np.hypot(gx, gy) * 100
    score = 0.7 * np.clip(G / 4.0, 0, 1) + 0.3 * F.B
    out = []
    alle = [q for _, p in linien for q in p[::2]]
    for art, pts in linien:
        if art == "okkl":
            out.append((art, pts))
            continue
        fremd = [q for q in alle if q not in pts[::2]]
        for am_ende in (True, False):
            p0 = pts[-1] if am_ende else pts[0]
            r, c = F.rc(*p0)
            neu, _ = spur(F, r, c, richtung_ende(F, pts, am_ende), lambda rr, cc: F.probe(score, rr, cc),
                          schritt_km=30, max_km=max_km, max_dreh=10, min_wert=0.4, sperre=fremd)
            if len(neu) > 2:
                pts = pts + neu[1:] if am_ende else neu[:0:-1] + pts
        out.append((art, pts))
    return out


def einrasten(F, linien, the, warmrand=False):
    """Punkte quer zur Linie auf das Maximum des theta_e-Gradienten schieben (±100 km); mit warmrand an die
    warme Kante der Frontalzone (Gradient fällt auf die Hälfte), wie in Bodenanalysen üblich."""
    gx, gy = F.grad(the)
    G = np.hypot(gx, gy) * 100
    out = []
    for art, pts in linien:
        if art == "okkl" or len(pts) < 3:
            out.append((art, pts))
            continue
        neu = []
        for k, p in enumerate(pts):
            a, b = pts[max(0, k - 1)], pts[min(len(pts) - 1, k + 1)]
            tx = (b[0] - a[0]) * math.cos(math.radians(p[1])); ty = b[1] - a[1]
            n = math.hypot(tx, ty) or 1e-9
            nx, ny = -ty / n, tx / n                     # quer zur Linie (in km-Richtung)
            best, bp = -1, p
            for off in range(-100, 101, 10):
                q = (p[0] + nx * off / (111.32 * math.cos(math.radians(p[1]))), p[1] + ny * off / 111.32)
                r, c = F.rc(*q)
                g = F.probe(G, r, c)
                if g > best:
                    best, bp = g, q
            if warmrand and best > 0:
                r, c = F.rc(*bp)
                wx, wy = F.probe(gx, r, c), F.probe(gy, r, c)
                wn = math.hypot(wx, wy) or 1e-9
                wx, wy = wx / wn, wy / wn                     # zur warmen Seite
                for off in range(10, 160, 10):
                    q = (bp[0] + wx * off / (111.32 * math.cos(math.radians(bp[1]))), bp[1] + wy * off / 111.32)
                    r, c = F.rc(*q)
                    if F.probe(G, r, c) < 0.5 * best:
                        bp = q
                        break
            neu.append(bp)
        out.append((art, neu))
    return out


def an_okklusion(F, linien, okk, the):
    """Kalt- und Warmfront am Okklusionspunkt ansetzen: nächstes Frontende (< 450 km) heranführen, sonst die
    Front als Spur entlang der Frontalzone neu ansetzen (Warmfront links, Kaltfront rechts ausholend)."""
    gx, gy = F.grad(the)
    G = np.hypot(gx, gy) * 100
    score = 0.6 * np.clip(G / 4.0, 0, 1) + 0.4 * F.B
    lin = [[a, list(p)] for a, p in linien]
    belegt = [q for o in okk for q in o["pts"]]
    for o in okk:
        tp = o["pts"][-1]
        for art, dreh, mx in (("warm", 75, 1500), ("kalt", -55, 2000)):
            beste = None
            for L in lin:
                if L[0] != art:
                    continue
                for ende in (0, -1):
                    d = F.km(L[1][ende], tp)
                    if d < 450 and (beste is None or d < beste[0]):
                        beste = (d, L, ende)
            if beste:
                _, L, ende = beste
                if ende == 0:
                    L[1].insert(0, tp)
                else:
                    L[1].append(tp)
            else:
                r, c = F.rc(*tp)
                pts, _ = spur(F, r, c, o["richtung"] + dreh, lambda rr, cc: F.probe(score, rr, cc),
                              schritt_km=30, max_km=mx, max_dreh=10, min_wert=0.35, sperre=belegt)
                if len(pts) >= 8:
                    lin.append([art, pts])
    return [(a, p) for a, p in lin]


def verfahren_runde2(F, kerne):
    erg = {}
    F.tiefs = tiefs_mit_rand(F, kerne)
    the = F.theta(2.5)

    def okk_holen(th, schwelle):
        alt = [k for k in F.tiefs]
        F.tiefs = [k for k in alt if k["hpa"] <= schwelle]
        for k in F.tiefs:
            k["hpa_orig"] = k["hpa"]; k["hpa"] = min(k["hpa"], 1005)   # okklusionen() prüft <= 1005
        o = okklusionen(F, th)
        for k in F.tiefs:
            k["hpa"] = k.pop("hpa_orig")
        F.tiefs = alt
        return o

    def ohne_okkl_naehe(fr, okk):
        return [(a, p) for a, p in fr if not any(min(F.km(x, y) for x in p[::2] for y in o["pts"][::3]) < 150 for o in okk)]

    okk = okk_holen(the, 1010)
    basis = ohne_okkl_naehe(hewson(F, the, min_g=2.8, maske_band=0.25, min_km=250), okk)
    # V1.1: Rand-Tiefs, Okklusionen bis 1010 hPa, Stücke verbinden, Enden entlang der Frontalzone verlängern
    l11 = verlaengern(F, verbinden(F, basis), the)
    erg["v1"] = fertigmachen(F, [("okkl", o["pts"]) for o in okk] + l11)
    # V1.2: wie V1.1, Lage auf das Maximum des theta_e-Gradienten eingerastet
    l12 = einrasten(F, l11, the)
    erg["v2"] = fertigmachen(F, [("okkl", o["pts"]) for o in okk] + l12)
    # V1.3: empfindlicher (schwächere Zonen, schwächeres Band), längere Verlängerung
    the3 = F.theta(3.0)
    okk3 = okk_holen(the3, 1012)
    b3 = ohne_okkl_naehe(hewson(F, the3, min_g=2.3, maske_band=0.15, min_km=200), okk3)
    l13 = einrasten(F, verlaengern(F, verbinden(F, b3, gap=500), the3, max_km=1300), the3)
    erg["v3"] = fertigmachen(F, [("okkl", o["pts"]) for o in okk3] + l13)
    # V1.4: wie V1.2, Fronten an die warme Kante der Zone und am Okklusionspunkt angesetzt
    l14 = an_okklusion(F, einrasten(F, l11, the, warmrand=True), okk, the)
    erg["v4"] = fertigmachen(F, [("okkl", o["pts"]) for o in okk] + l14)
    return erg


# ----------------------------------------------------------------------------------------------
def main():
    if not os.path.exists(AKTIV):
        return
    from scipy.spatial import cKDTree
    os.makedirs(ZIEL, exist_ok=True)
    run = E.neuester_lauf()
    t0 = dt.datetime.strptime(run, "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc)
    now = dt.datetime.now(dt.timezone.utc)
    h = now.replace(minute=0, second=0, microsecond=0)
    lead = max(1, int(round((h - t0).total_seconds() / 3600)))
    valid = t0 + dt.timedelta(hours=lead)
    get = lambda var, ld: B.grib_values(B.get(E.NWP_EU + f"{var}/r/{run}/s/{B.lead_name(ld * 60)}"))  # noqa: E731
    lat, lon = get("CLAT", 0), get("CLON", 0)
    tree = cKDTree(B.xyz(lat, lon))
    GLON, GLAT = E.gitter()
    d, idx = tree.query(B.xyz(GLAT, GLON).reshape(-1, 3), k=1, distance_upper_bound=9.0 / 6371.0)
    inside = np.isfinite(d).reshape(GLAT.shape)
    idx = np.where(np.isfinite(d), idx, 0).reshape(GLAT.shape)
    G = lambda a: np.where(inside, a[idx], np.nan)  # noqa: E731
    pl = lambda var: G(get(f"{var}/lvt1/100/lv1/85000", lead))  # noqa: E731
    t8, r8, u8, v8 = pl("T"), pl("RELHUM"), pl("U"), pl("V")
    pm = G(get("PMSL", lead)) / 100.0
    rr = np.clip(G(get("TOT_PREC", lead)) - G(get("TOT_PREC", lead - 1)), 0, None)
    cl = G(get("CLCT", lead)) / 100.0
    kerne = E.druckkerne(pm)
    F = Felder(t8, r8, u8, v8, pm, rr, cl, kerne)
    erg = verfahren_runde2(F, kerne)
    for k, lin in erg.items():
        json.dump(geojson(lin), open(os.path.join(ZIEL, f"fronten_{k}.json"), "w"), separators=(",", ":"))
    json.dump({"lauf": run, "gueltig": valid.isoformat(), "eu_key": valid.strftime("%Y%m%d%H"),
               "tiefs": F.tiefs, "runde": 2,
               "anzahl": {k: len(v) for k, v in erg.items()}}, open(os.path.join(ZIEL, "fronten_meta.json"), "w"))
    B.log("Fronten-Demo:", valid.isoformat(), {k: len(v) for k, v in erg.items()})


if __name__ == "__main__":
    main()
