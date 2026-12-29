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
        self.R, self.C = R, C
        self.T = gaussian_filter(np.where(ok, T, np.nanmean(T)), 2.0)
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
    prio = {"okkl": 1, "kalt": 1, "warm": 1, "stat": 2}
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
        enden = lambda q: [q[0], q[-1]]  # noqa: E731
        for _, q in fertig:
            for i in range(len(pts) - 1):
                if any(schneiden(pts[i], pts[i + 1], q[j], q[j + 1]) and
                       min(F.km(pts[i], e) for e in enden(q) + enden(pts)) > 60 for j in range(len(q) - 1)):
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
    m = (P == minimum_filter(P, size=int(220 / km) | 1, mode="nearest"))
    umfeld = uniform_filter(P, size=int(1400 / km) | 1, mode="nearest")
    out = [dict(k) for k in kerne if k.get("t") == "T"]
    for i, j in zip(*np.nonzero(m)):
        v = float(P[i, j])
        ring = []
        for d in range(0, 360, 30):
            q = _pkm((float(F.lo[i, j]), float(F.la[i, j])), math.cos(math.radians(d)) * 300, math.sin(math.radians(d)) * 300)
            rr_, cc_ = F.rc(*q)
            ring.append(F.probe(P, rr_, cc_))
        if v <= 1012 and (float(umfeld[i, j]) - v >= 2.0 or float(np.median(ring)) - v >= 2.0):
            k = {"t": "T", "lat": round(float(F.la[i, j]), 2), "lon": round(float(F.lo[i, j]), 2), "hpa": int(round(v))}
            if all(F.km((k["lon"], k["lat"]), (q["lon"], q["lat"])) > 350 for q in out):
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
# Runde 3 (ausgehend von V1.1): V3.1 … V3.4
# ----------------------------------------------------------------------------------------------
def _pkm(p, dxk, dyk):
    return (p[0] + dxk / (111.32 * math.cos(math.radians(p[1]))), p[1] + dyk / 111.32)


def _normale(pts, k):
    a, b = pts[max(0, k - 2)], pts[min(len(pts) - 1, k + 2)]
    tx = (b[0] - a[0]) * math.cos(math.radians((a[1] + b[1]) / 2)) * 111.32
    ty = (b[1] - a[1]) * 111.32
    n = math.hypot(tx, ty) or 1e-9
    return -ty / n, tx / n                                   # links der Laufrichtung


def _zerlegen(F, pts, schritt=30.0):
    """Linie in gleich lange Schritte (km) zerlegen."""
    out = [pts[0]]
    rest = 0.0
    for a, b in zip(pts, pts[1:]):
        d = F.km(a, b)
        t = schritt - rest
        while t <= d:
            out.append((a[0] + (b[0] - a[0]) * t / d, a[1] + (b[1] - a[1]) * t / d))
            t += schritt
        rest = d - (t - schritt)
    if F.km(out[-1], pts[-1]) > 5:
        out.append(pts[-1])
    return out


class Hilfsfelder:
    """Warmluftadvektion (T850 und theta_e), Wolken-/Regennähe, zyklonale Scherung (Windsprung)."""
    def __init__(self, F, the):
        from scipy.ndimage import gaussian_filter, maximum_filter
        km = float(np.median(F.dy))
        tx, ty = F.grad(F.T)
        ex, ey = F.grad(the)
        # K je Stunde, > 0: Warmluft wird herangeführt
        self.ADV = gaussian_filter(-(F.U * tx + F.V * ty) * 3600 * 0.6 - (F.U * ex + F.V * ey) * 3600 * 0.4, 2.0)
        ux, uy = F.grad(F.U); vx, vy = F.grad(F.V)
        self.VORT = gaussian_filter(vx - uy, 2.0) * 1e3          # 1/s * 1e3 je km -> ca. 1e-5/s-Größenordnung
        self.BN = maximum_filter(F.B, size=int(200 / km) | 1)     # Wolkenband innerhalb ~100 km
        self.RN = maximum_filter(F.R, size=int(400 / km) | 1)     # Niederschlag innerhalb ~200 km
        self.the = the


def typisieren(F, H, pts, tiefs, mit_scherung=False):
    """Je Punkt: Okklusion (theta_e-Rücken nahe einem Tief), sonst Kalt-/Warmfront nach Temperaturadvektion,
    stationär bei schwacher Advektion. Danach Mehrheitsfilter und Mindestlänge 250 km je Abschnitt."""
    typ = []
    for k, p in enumerate(pts):
        nx, ny = _normale(pts, k)
        r, c = F.rc(*p)
        th = lambda q: F.probe(H.the, *F.rc(*q))  # noqa: E731
        tl, tr, tc = th(_pkm(p, nx * 150, ny * 150)), th(_pkm(p, -nx * 150, -ny * 150)), F.probe(H.the, r, c)
        nah_tief = any(F.km(p, (t["lon"], t["lat"])) < 1300 for t in tiefs if t["hpa"] <= 1000)
        a = F.probe(H.ADV, r, c)
        if nah_tief and tc - max(tl, tr) > 0.6:
            typ.append("okkl")
        elif abs(a) < 0.08:
            typ.append("stat")
        else:
            typ.append("warm" if a > 0 else "kalt")
    n = len(typ)
    # Mehrheitsfilter (Fenster 9 Punkte = 270 km)
    gl = []
    for k in range(n):
        w = typ[max(0, k - 4):k + 5]
        gl.append(max(set(w), key=w.count))
    # Abschnitte < 250 km dem längeren Nachbarn zuschlagen
    def laeufe(t):
        out, s0 = [], 0
        for k in range(1, len(t) + 1):
            if k == len(t) or t[k] != t[s0]:
                out.append([t[s0], s0, k]); s0 = k
        return out
    for _ in range(4):
        L = laeufe(gl)
        for i, (a, s0, e0) in enumerate(L):
            if (e0 - s0) * 30 < 250 and len(L) > 1:
                nb = L[i - 1] if i > 0 and (i == len(L) - 1 or L[i - 1][2] - L[i - 1][1] >= L[i + 1][2] - L[i + 1][1]) else L[i + 1]
                for k in range(s0, e0):
                    gl[k] = nb[0]
                break
    segs = []
    for a, s0, e0 in laeufe(gl):
        seg = pts[s0:min(n, e0 + 1)]
        if len(seg) >= 3:
            segs.append((a, seg))
    return segs


def aktiv_trimmen(F, H, linien, min_anteil=0.6):
    """Wetterinaktive Teile weg: Enden ohne dichtes Wolkenband/Niederschlag in der Nähe abschneiden, ganze Linie
    verwerfen, wenn weniger als min_anteil aktiv ist."""
    out = []
    for a, pts in linien:
        akt = [F.probe(H.BN, *F.rc(*p)) > 0.45 and F.probe(H.RN, *F.rc(*p)) > 0.08 for p in pts]
        if not any(akt):
            continue
        i0 = akt.index(True); i1 = len(akt) - 1 - akt[::-1].index(True)
        seg, ak = pts[i0:i1 + 1], akt[i0:i1 + 1]
        if len(seg) >= 4 and sum(ak) / len(ak) >= min_anteil and laenge(F, seg) >= 250:
            out.append((a, seg))
    return out


def niederschlagsachsen(F, H, min_km=1000.0):
    """Jedes Niederschlagsgebiet, das länger als min_km ist, bekommt eine Linie längs durch seine Mitte."""
    from scipy.ndimage import gaussian_filter, label
    Rg = gaussian_filter(F.R, 2.5)
    mask = Rg > 0.12
    lab, n = label(mask)
    out = []
    for i in range(1, n + 1):
        m = lab == i
        if m.sum() < 20:
            continue
        rr, cc = np.nonzero(m)
        xs = F.lo[rr, cc] * 111.32 * np.cos(np.radians(F.la[rr, cc])); ys = F.la[rr, cc] * 111.32
        X = np.stack([xs - xs.mean(), ys - ys.mean()])
        w, v = np.linalg.eigh(np.cov(X))
        ax = v[:, 1]
        proj = ax @ X
        if proj.max() - proj.min() < min_km:
            continue
        Rm = np.where(m, Rg, 0)
        k = int(np.argmax(np.where(m, gaussian_filter(Rm, 4), -1)))
        r0, c0 = np.unravel_index(k, m.shape)
        wert_f = gaussian_filter(Rm, 3.0)
        wert_f = wert_f / max(float(wert_f.max()), 1e-6)
        sc = lambda r, c: F.probe(wert_f, r, c) + 0.3 * F.probe(m.astype(float), r, c)  # noqa: E731
        ri = math.degrees(math.atan2(ax[1], ax[0]))
        a1, _ = spur(F, r0, c0, ri, sc, schritt_km=30, max_km=3000, max_dreh=8, min_wert=0.22)
        a2, _ = spur(F, r0, c0, ri + 180, sc, schritt_km=30, max_km=3000, max_dreh=8, min_wert=0.22)
        pts = a2[::-1] + a1[1:]
        if laenge(F, pts) >= 0.6 * min_km:
            out.append(pts)
    return out


def glaetten(F, pts, n=4):
    """Gleitendes Mittel (n Punkte je Seite) + Chaikin: ruhige, geglättete Linien wie in V1.1."""
    if len(pts) < 5:
        return pts
    P = np.array(pts)
    Q = P.copy()
    for k in range(len(P)):
        a, b = max(0, k - n), min(len(P), k + n + 1)
        Q[k] = P[a:b].mean(axis=0)
    Q[0], Q[-1] = P[0], P[-1]
    return [tuple(q) for q in Q]


def warm_an_warm(F, linien, tiefs):
    """Regel: Warmfront schließt nie an Warmfront an. Treffen sich zwei Warmfront-Enden (< 300 km), wird der
    obere (polwärtige bzw. dem Tief nähere) Abschnitt zur Okklusion, der andere zur Kaltfront."""
    lin = [[a, p] for a, p in linien]
    for i in range(len(lin)):
        for j in range(i + 1, len(lin)):
            if lin[i][0] != "warm" or lin[j][0] != "warm":
                continue
            A, Bp = lin[i][1], lin[j][1]
            d = min(F.km(x, y) for x in (A[0], A[-1]) for y in (Bp[0], Bp[-1]))
            if d > 300:
                continue
            def naehe(pts):
                m = (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))
                dt_ = min([F.km(m, (t["lon"], t["lat"])) for t in tiefs] or [9e9])
                return dt_ - 30 * m[1]                       # Tiefnähe, polwärts bevorzugt
            mitte = lambda pts: (sum(q[0] for q in pts) / len(pts), sum(q[1] for q in pts) / len(pts))  # noqa: E731
            tief_nah = any(t["hpa"] <= 1000 and min(F.km(mitte(X), (t["lon"], t["lat"])) for X in (A, Bp)) < 1500
                           for t in tiefs)
            if not tief_nah:
                # Welle ohne Okklusion: der westliche Abschnitt wird Kaltfront
                if mitte(A)[0] < mitte(Bp)[0]:
                    lin[i][0] = "kalt"
                else:
                    lin[j][0] = "kalt"
            elif naehe(A) < naehe(Bp):
                lin[i][0], lin[j][0] = "okkl", "kalt"
            else:
                lin[i][0], lin[j][0] = "kalt", "okkl"
    return [(a, p) for a, p in lin]


def tripelpunkte(F, H, linien, tiefs):
    """Treffen sich ein Kalt- und ein Warmfront-Ende (< 250 km) in höchstens 1500 km Abstand zu einem Tief, wird
    vom Treffpunkt eine Okklusion entlang des Wolkenbandes zum Tief gelegt. Ohne Treffpunkt keine Okklusion."""
    neu = []
    kalt = [p for a, p in linien if a == "kalt"]; warm = [p for a, p in linien if a == "warm"]
    hat = [p for a, p in linien if a == "okkl"]
    for K in kalt:
        for W in warm:
            for x in (K[0], K[-1]):
                for y in (W[0], W[-1]):
                    if F.km(x, y) > 250:
                        continue
                    tp = ((x[0] + y[0]) / 2, (x[1] + y[1]) / 2)
                    # V-Form: die Fronten laufen vom Treffpunkt in deutlich verschiedene Richtungen
                    rk = richtung_ende(F, K, x is K[-1]) + 180
                    rw = richtung_ende(F, W, y is W[-1]) + 180
                    if abs((rk - rw + 180) % 360 - 180) < 50:
                        continue
                    kand = [t for t in tiefs if t["hpa"] <= 1000 and 150 < F.km(tp, (t["lon"], t["lat"])) < 1500]
                    if not kand or any(F.km(tp, o[0]) < 300 or F.km(tp, o[-1]) < 300 for o in hat + neu):
                        continue
                    t = min(kand, key=lambda t: F.km(tp, (t["lon"], t["lat"])))
                    ziel = (t["lon"], t["lat"])
                    rt = math.degrees(math.atan2(ziel[1] - tp[1], (ziel[0] - tp[0]) * math.cos(math.radians(tp[1]))))
                    if min(abs((rt - r_ + 180) % 360 - 180) for r_ in (rk, rw)) < 50:
                        continue
                    pts = [tp]
                    for _ in range(80):
                        p = pts[-1]
                        if F.km(p, ziel) < 120:
                            break
                        dx = (ziel[0] - p[0]) * math.cos(math.radians(p[1])); dy = ziel[1] - p[1]
                        g = math.atan2(dy, dx)
                        best = None
                        for d in np.radians(np.linspace(-35, 35, 9)):
                            q = _pkm(p, math.cos(g + d) * 30, math.sin(g + d) * 30)
                            w = F.probe(F.B, *F.rc(*q)) - 0.004 * abs(math.degrees(d))
                            if best is None or w > best[0]:
                                best = (w, q)
                        pts.append(best[1])
                    if len(pts) >= 5:
                        neu.append(pts)
    return [("okkl", p) for p in neu]


def seite_bestimmen(F, H, a, pts):
    """Symbolseite (+1 links, -1 rechts der Linienrichtung): Kaltfront zur wärmeren, Warmfront zur kälteren Luft,
    Okklusion/stationär in Richtung der Querströmung."""
    s = 0.0
    for k in range(0, len(pts), 2):
        nx, ny = _normale(pts, k)
        p = pts[k]
        if a in ("kalt", "warm"):
            # warme/kalte Seite aus der Temperatur in 850 hPa (250 km beiderseits); theta_e hat im feuchten
            # Frontband oft ein Maximum und taugt dafür schlechter
            tl = F.probe(F.T, *F.rc(*_pkm(p, nx * 250, ny * 250)))
            tr = F.probe(F.T, *F.rc(*_pkm(p, -nx * 250, -ny * 250)))
            s += (tl - tr) * (1 if a == "kalt" else -1)
        else:
            r, c = F.rc(*p)
            s += F.probe(F.U, r, c) * nx + F.probe(F.V, r, c) * ny
    return 1 if s >= 0 else -1


def geojson3(F, H, linien):
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"typ": a, "seite": seite_bestimmen(F, H, a, p)},
         "geometry": {"type": "LineString", "coordinates": [[round(x, 2), round(y, 2)] for x, y in p]}}
        for a, p in linien]}


def systeme(F, H, tiefs):
    """Konzeptmodell je ausgeprägtem Tief (mind. 8 hPa unter dem Umfeld in 1200 km): Okklusion vom Tief entlang
    theta_e-Rücken + Wolkenband bis zum Tripelpunkt (Eintritt in die Frontalzone), von dort Warmfront (ca. 30°
    rechts der Okklusionsrichtung) und Kaltfront (ca. 70° links davon) entlang theta_e-Gradient und Wolkenband."""
    from scipy.ndimage import uniform_filter
    km = float(np.median(F.dy))
    lam, _, _, _ = F.ruecken(H.the)
    sk = float(np.percentile(-lam[lam < 0], 90)) or 1e-9
    RUE = np.clip(-lam / sk, 0, 1)
    gx, gy = F.grad(H.the)
    G = np.hypot(gx, gy) * 100
    g75 = float(np.percentile(G, 85))
    GN = np.clip(G / (2 * g75), 0, 1)
    umfeld = uniform_filter(F.P, size=int(2400 / km) | 1, mode="nearest")
    out = []
    for t in tiefs:
        r0, c0 = F.rc(t["lon"], t["lat"])
        tiefe = F.probe(umfeld, r0, c0) - t["hpa"]
        if tiefe < 10 or t["hpa"] > 1000:
            continue
        # Okklusionsrichtung: bester Strahl (200–500 km) nach Wolkenband + theta_e-Rücken
        best = None
        for d in range(0, 360, 10):
            w = 0.0
            for dist in (200, 300, 400, 500):
                q = _pkm((t["lon"], t["lat"]), math.cos(math.radians(d)) * dist, math.sin(math.radians(d)) * dist)
                rr, cc = F.rc(*q)
                if not (0 < rr < F.la.shape[0] - 1 and 0 < cc < F.la.shape[1] - 1) or not (-23.5 < q[0] < 45 and 29.5 < q[1] < 70.5):
                    w -= 1; continue
                w += 0.6 * F.probe(F.B, rr, cc) + 0.4 * F.probe(RUE, rr, cc)
            if best is None or w > best[0]:
                best = (w, d)
        if best[0] < 1.6:
            continue
        sc = lambda rr, cc: 0.55 * F.probe(F.B, rr, cc) + 0.45 * F.probe(RUE, rr, cc)  # noqa: E731
        okk, _ = spur(F, r0, c0, best[1], sc, schritt_km=30, max_km=1100, max_dreh=10, min_wert=0.3)
        # Tripelpunkt: erster Punkt (ab 250 km) in der starken Frontalzone
        tp_i = None
        for i, q in enumerate(okk):
            if i * 30 >= 250 and F.probe(GN, *F.rc(*q)) > 0.55:
                tp_i = i; break
        if tp_i is None or tp_i < 6:
            continue
        okk = okk[:tp_i + 1]
        tp = okk[-1]
        rd = richtung_ende(F, okk, True)
        out.append(("okkl", okk))
        rtp, ctp = F.rc(*tp)
        scf = lambda rr, cc: 0.55 * F.probe(GN, rr, cc) + 0.45 * F.probe(F.B, rr, cc)  # noqa: E731
        for art, dreh, mx in (("warm", 0, 1500), ("kalt", -95, 2200)):
            # Startrichtung im Fächer ±40° um die Konzeptrichtung nach dem Feld wählen
            bw = None
            for dd in range(-40, 41, 5):
                ri = rd + dreh + dd
                w = sum(scf(*F.rc(*_pkm(tp, math.cos(math.radians(ri)) * x, math.sin(math.radians(ri)) * x))) for x in (100, 200, 300))
                if bw is None or w > bw[0]:
                    bw = (w, ri)
            pts, _ = spur(F, rtp, ctp, bw[1], scf, schritt_km=30, max_km=mx, max_dreh=8, min_wert=0.33, sperre=okk[:-4])
            if len(pts) >= 8:
                out.append((art, pts))
    return out


def verfahren_runde3(F, kerne):
    F.tiefs = tiefs_mit_rand(F, kerne)
    tiefs = F.tiefs
    the = F.theta(2.5)
    H = Hilfsfelder(F, the)

    def v11_linien():
        basis = hewson(F, the, min_g=2.8, maske_band=0.25, min_km=250)
        return [p for _, p in verlaengern(F, verbinden(F, basis), the)]

    def typ_alle(lines, scher=False):
        out = []
        for p in lines:
            q = _zerlegen(F, glaetten(F, _zerlegen(F, p), 3))
            out += typisieren(F, H, q, tiefs, scher)
        return out

    sys_lin = systeme(F, H, tiefs)
    sys_pts = [p for _, p in sys_lin]

    def abschluss(lin):
        lin = aktiv_trimmen(F, H, lin)
        lin = warm_an_warm(F, lin, tiefs)
        if sys_pts:
            rest = ohne_nahe([p for _, p in lin], sys_pts, 220)
            typ_von = lambda q: min(lin, key=lambda l: min(F.km(q[len(q) // 2], x) for x in l[1][::2]))[0]  # noqa: E731
            lin = [(typ_von(p), p) for p in rest] + aktiv_trimmen(F, H, sys_lin, 0.5)
        lin = lin + tripelpunkte(F, H, lin, tiefs)
        lin = [(a, _zerlegen(F, chaikin(vereinfachen(p, 0.12), 2), 25.0)) for a, p in lin]
        return kreuzungsfrei(F, lin)

    v11 = v11_linien()
    achsen = niederschlagsachsen(F, H)

    def ohne_nahe(lines, ref, d=250):
        out = []
        for p in lines:
            ok = [min(F.km(q, r) for R_ in ref for r in R_[::2]) > d if ref else True for q in p]
            # nur die Teile behalten, die nicht an einer Niederschlagsachse liegen
            cur = []
            for q, o in zip(p, ok):
                if o:
                    cur.append(q)
                elif len(cur) >= 6:
                    out.append(cur); cur = []
                else:
                    cur = []
            if len(cur) >= 6:
                out.append(cur)
        return out

    erg = {}
    # V3.1: V1.1-Linien, je Punkt neu typisiert (Advektion T850/theta_e, theta_e-Rücken), nur aktive Teile,
    #       Warm-an-Warm-Regel, Okklusion nur vom Tripelpunkt zum Tief
    erg["v1"] = abschluss(typ_alle(v11))
    # V3.2: nur Niederschlagsachsen (Gebiete > 1000 km, Linie längs durch die Mitte), gleich typisiert
    erg["v2"] = abschluss(typ_alle(achsen))
    # V3.3: Niederschlagsachsen haben Vorrang, dazu die übrigen aktiven V1.1-Linien
    erg["v3"] = abschluss(typ_alle(achsen + ohne_nahe(v11, achsen)))
    # V3.4: wie V3.3, V1.1-Linien schwach auf theta_e-Gradient eingerastet und stärker geglättet; zusätzlich
    #       Windsprung (zyklonale Scherung) und Bodentrog als Bedingung
    ein = [p for _, p in einrasten(F, [("kalt", p) for p in v11], the)]
    ein = [glaetten(F, _zerlegen(F, p), 5) for p in ein]
    lin4 = typ_alle(achsen + ohne_nahe(ein, achsen))
    lin4 = [(a, p) for a, p in lin4 if a == "okkl" or
            np.mean([F.probe(H.VORT, *F.rc(*q)) > 0 or F.probe(F.LAP, *F.rc(*q)) > 0 for q in p]) >= 0.6]
    erg["v4"] = abschluss(lin4)
    F._H = H
    return erg


# ----------------------------------------------------------------------------------------------
# Runde 4: Thermischer Frontparameter (TFP) auf geglättetem theta_e850 (Renard/Clarke, Hewson)
# ----------------------------------------------------------------------------------------------
def tfp_linien(F, sigma=5.0, perz=75.0, min_km=400.0):
    """Frontlinien = TFP-Nulllinien (Achse der stärksten theta_e-Zone) dort, wo der Gradient stark ist."""
    import contourpy
    from scipy.ndimage import gaussian_filter
    th = gaussian_filter(F.the_roh, sigma)
    gx, gy = F.grad(th)
    G = np.hypot(gx, gy) + 1e-12
    Gx, Gy = F.grad(G)
    tfp = -(Gx * gx + Gy * gy) / G
    maske = G > np.percentile(G, perz)
    gen = contourpy.contour_generator(np.arange(th.shape[1]), np.arange(th.shape[0]), np.where(maske, tfp, np.nan),
                                      line_type="Separate")
    out = []
    for L in gen.lines(0.0):
        pts = [F.lonlat(r, c) for c, r in L]
        if len(pts) >= 3 and laenge(F, pts) >= min_km:
            out.append(pts)
    return out, th


def typ_wind(F, th, pts, schwelle=2.0, tiefs_okkl=None):
    """Kaltfront, wenn der Wind (850 hPa) quer zur Front von der kalten zur warmen Seite weht, Warmfront umgekehrt,
    sonst stationär. Mehrheitsfilter und Mindestlänge 300 km je Abschnitt."""
    gx, gy = F.grad(th)
    typ = []
    for p in pts:
        r, c = F.rc(*p)
        ex, ey = F.probe(gx, r, c), F.probe(gy, r, c)
        n = math.hypot(ex, ey) or 1e-12
        vn = (F.probe(F.U, r, c) * ex + F.probe(F.V, r, c) * ey) / n
        if tiefs_okkl and any(F.km(p, (t["lon"], t["lat"])) < 650 for t in tiefs_okkl):
            typ.append("okkl")
        else:
            # keine quasistationären Fronten: immer für Kalt- oder Warmfront entscheiden
            typ.append("kalt" if vn >= 0 else "warm")
    n = len(typ)
    gl = []
    for k in range(n):
        w = typ[max(0, k - 5):k + 6]
        gl.append(max(set(w), key=w.count))
    for _ in range(6):
        laeufe, s0 = [], 0
        for k in range(1, n + 1):
            if k == n or gl[k] != gl[s0]:
                laeufe.append([gl[s0], s0, k]); s0 = k
        kurz = [i for i, (a, s0_, e0) in enumerate(laeufe) if (e0 - s0_) * 25 < 300 and len(laeufe) > 1]
        if not kurz:
            break
        i = kurz[0]
        a, s0_, e0 = laeufe[i]
        nb = laeufe[i - 1] if i > 0 and (i == len(laeufe) - 1 or laeufe[i - 1][2] - laeufe[i - 1][1] >= laeufe[i + 1][2] - laeufe[i + 1][1]) else laeufe[i + 1]
        for k in range(s0_, e0):
            gl[k] = nb[0]
    segs, s0 = [], 0
    for k in range(1, n + 1):
        if k == n or gl[k] != gl[s0]:
            seg = pts[s0:min(n, k + 1)]
            if len(seg) >= 3:
                segs.append((gl[s0], seg))
            s0 = k
    return segs


def warmrand(F, th, pts, anteil=0.6, max_km=150):
    """Linie geglättet zur warmen Kante der Zone verschieben (Gradient fällt auf `anteil`), wie in Bodenanalysen."""
    gx, gy = F.grad(th)
    G = np.hypot(gx, gy)
    vers = []
    for p in pts:
        r, c = F.rc(*p)
        ex, ey = F.probe(gx, r, c), F.probe(gy, r, c)
        n = math.hypot(ex, ey) or 1e-12
        ex, ey = ex / n, ey / n
        g0 = F.probe(G, r, c)
        d = 0
        for off in range(10, max_km + 1, 10):
            q = _pkm(p, ex * off, ey * off)
            if F.probe(G, *F.rc(*q)) < anteil * g0:
                d = off; break
        vers.append((ex * d, ey * d))
    V = np.array(vers)
    k = 10
    Vs = np.array([V[max(0, i - k):i + k + 1].mean(axis=0) for i in range(len(V))])   # stark geglättet
    return [_pkm(p, v[0], v[1]) for p, v in zip(pts, Vs)]


def verfahren_runde4(F, kerne):
    F.tiefs = tiefs_mit_rand(F, kerne)
    tiefs = F.tiefs
    H = Hilfsfelder(F, F.theta(2.5))
    F._H = H
    erg = {}

    def bauen(sigma, perz, warm=False, okkl=False):
        lines, th = tfp_linien(F, sigma, perz)
        H.the = th                                     # Symbolseite nach derselben Zone
        lin = []
        for p in lines:
            q = _zerlegen(F, glaetten(F, _zerlegen(F, p, 25.0), 4), 25.0)
            if warm:
                q = warmrand(F, th, q, anteil=0.75, max_km=100)
            lin += typ_wind(F, th, q, tiefs_okkl=[t for t in tiefs if t["hpa"] <= 1000] if okkl else None)
        # nur Fronten mit Bewölkung in der Nähe (mild)
        lin = aktiv_trimmen_mild(F, H, lin)
        lin = [(a, _zerlegen(F, chaikin(vereinfachen(p, 0.1), 2), 25.0)) for a, p in lin]
        return kreuzungsfrei(F, lin)

    erg["v1"] = bauen(4.0, 75)
    erg["v2"] = bauen(5.5, 72)
    erg["v3"] = bauen(5.5, 72, warm=True)
    erg["v4"] = bauen(5.5, 72, okkl=True)
    return erg


def aktiv_trimmen_mild(F, H, linien):
    out = []
    for a, pts in linien:
        akt = [F.probe(H.BN, *F.rc(*p)) > 0.3 for p in pts]
        if any(akt):
            i0 = akt.index(True); i1 = len(akt) - 1 - akt[::-1].index(True)
            seg = pts[i0:i1 + 1]
            if len(seg) >= 4 and laenge(F, seg) >= 300:
                out.append((a, seg))
    return out


# ----------------------------------------------------------------------------------------------
# Runde 5 (ausgehend von V4.3)
# ----------------------------------------------------------------------------------------------
def zugseite(F, pts):
    """Zugrichtung quer zur Linie: +1 = nach links (bezogen auf die Linienrichtung), -1 = nach rechts."""
    s = 0.0
    for k in range(0, len(pts), 2):
        nx, ny = _normale(pts, k)
        r, c = F.rc(*pts[k])
        s += F.probe(F.U, r, c) * nx + F.probe(F.V, r, c) * ny
    return 1 if s >= 0 else -1


def richtungsregel(F, segs):
    """Ein Wechsel Kalt <-> Warm entlang einer Linie ist nur erlaubt, wenn sich dabei auch die Zugrichtung
    umkehrt (retrograde Front). Sonst übernimmt der kürzere Abschnitt den Typ des längeren."""
    segs = [[a, p] for a, p in segs]
    for _ in range(len(segs)):
        geaendert = False
        for i in range(len(segs) - 1):
            a, b = segs[i], segs[i + 1]
            if {a[0], b[0]} == {"kalt", "warm"} and zugseite(F, a[1]) == zugseite(F, b[1]):
                if laenge(F, a[1]) >= laenge(F, b[1]):
                    b[0] = a[0]
                else:
                    a[0] = b[0]
                geaendert = True
        # gleiche Nachbarn zusammenlegen
        neu = []
        for a, p in segs:
            if neu and neu[-1][0] == a:
                neu[-1][1] = neu[-1][1] + p[1:]
            else:
                neu.append([a, p])
        segs = neu
        if not geaendert:
            break
    return [(a, p) for a, p in segs]


def trog_ziehen(F, pts, gew=0.5, max_km=150):
    """Linie quer verschieben zum besten Punkt aus Bodentrog (Isobarenknick, LAP > 0) und theta_e-Zone."""
    from scipy.ndimage import gaussian_filter
    if not hasattr(F, "_LAPn"):
        L = gaussian_filter(F.LAP, 1.5)
        F._LAPn = np.clip(L / max(float(np.percentile(L, 95)), 1e-6), 0, 1)
    vers = []
    for k, p in enumerate(pts):
        nx, ny = _normale(pts, k)
        best, bo = -1e9, 0
        for off in range(-max_km, max_km + 1, 15):
            q = _pkm(p, nx * off, ny * off)
            r, c = F.rc(*q)
            w = gew * F.probe(F._LAPn, r, c) + (1 - gew) * F.probe(F._Gn, r, c) - 0.0015 * abs(off)
            if w > best:
                best, bo = w, off
        vers.append((nx * bo, ny * bo))
    V = np.array(vers)
    k = 8
    Vs = np.array([V[max(0, i - k):i + k + 1].mean(axis=0) for i in range(len(V))])
    return [_pkm(p, v[0], v[1]) for p, v in zip(pts, Vs)]


def okkl_regengebiete(F, H, tiefs, max_abstand=1300):
    """Regengebiet eines tiefen Tiefs (<= 1000 hPa) als Okklusion: Achse längs durch das Niederschlagsfeld,
    das in der Nähe des Tiefs liegt (Gebiete ab 500 km Länge)."""
    tief = [t for t in tiefs if t["hpa"] <= 1000]
    out = []
    if not tief:
        return out
    for p in niederschlagsachsen(F, H, min_km=500):
        m = p[len(p) // 2]
        d = min(min(F.km(q, (t["lon"], t["lat"])) for q in p[::3]) for t in tief)
        if d < 500 and min(F.km(m, (t["lon"], t["lat"])) for t in tief) < max_abstand:
            out.append(glaetten(F, _zerlegen(F, p, 25.0), 4))
    return out


def geojson5(F, linien):
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"typ": a, "seite": zugseite(F, p)},
         "geometry": {"type": "LineString", "coordinates": [[round(x, 2), round(y, 2)] for x, y in p]}}
        for a, p in linien]}


def verfahren_runde5(F, kerne, nur=None):
    F.tiefs = tiefs_mit_rand(F, kerne)
    tiefs = F.tiefs
    H = Hilfsfelder(F, F.theta(2.5))
    F._H = H
    tief_ok = [t for t in tiefs if t["hpa"] <= 1000]

    def bauen(sigma, perz, min_km, trog=None, okkl_nah=False):
        lines, th = tfp_linien(F, sigma, perz, min_km)
        H.the = th
        gx, gy = F.grad(th)
        G = np.hypot(gx, gy)
        F._Gn = np.clip(G / max(float(np.percentile(G, 95)), 1e-9), 0, 1)
        okk = okkl_regengebiete(F, H, tiefs)
        lin = []
        for p in lines:
            q = _zerlegen(F, glaetten(F, _zerlegen(F, p, 25.0), 4), 25.0)
            q = warmrand(F, th, q, anteil=0.75, max_km=100)
            if trog is not None:
                q = trog_ziehen(F, q, gew=trog)
            # Teile, die im Okklusions-Regengebiet liegen, gehören zur Okklusion
            if okk:
                q_ = [x for x in q if min(F.km(x, y) for o in okk for y in o[::3]) > 180]
                if len(q_) < len(q):
                    # zusammenhängende Reststücke
                    stuecke, cur = [], []
                    for x in q:
                        if min(F.km(x, y) for o in okk for y in o[::3]) > 180:
                            cur.append(x)
                        else:
                            if len(cur) >= 8: stuecke.append(cur)
                            cur = []
                    if len(cur) >= 8: stuecke.append(cur)
                else:
                    stuecke = [q]
            else:
                stuecke = [q]
            for st in stuecke:
                segs = typ_wind(F, th, st, tiefs_okkl=tief_ok if okkl_nah else None)
                lin += richtungsregel(F, segs)
        lin = aktiv_trimmen_mild(F, H, lin)
        lin += [("okkl", o) for o in okk]
        lin = [(a, _zerlegen(F, chaikin(vereinfachen(p, 0.08), 2), 25.0)) for a, p in lin]
        return kreuzungsfrei(F, lin)

    rezepte = {"v1": lambda: bauen(5.5, 72, 400),
               "v2": lambda: bauen(4.5, 68, 300),
               "v3": lambda: bauen(4.5, 68, 300, trog=0.5),
               "v4": lambda: bauen(4.5, 68, 300, trog=0.7, okkl_nah=True)}
    return {k: f() for k, f in rezepte.items() if nur is None or k in nur}


def knicke_trennen(p, max_winkel=60.0, fenster_km=60.0, luecke_km=70.0, min_km=150.0):
    """Keine scharfen Kurven: dreht die Front (gemessen über ±60 km) um mehr als 60°, endet sie dort
    und setzt nach einer Lücke neu an. Zu kurze Reststücke entfallen."""
    p = [tuple(q) for q in p]
    if len(p) < 3:
        return [p]
    la0 = math.radians(sum(q[1] for q in p) / len(p))
    xy = np.array([[q[0] * 111.32 * math.cos(la0), q[1] * 110.57] for q in p])
    d = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(xy, axis=0).T))])
    n = len(p)
    winkel = np.zeros(n)
    for i in range(n):
        a = np.searchsorted(d, d[i] - fenster_km); b = np.searchsorted(d, d[i] + fenster_km)
        a = max(0, min(a, i - 1)); b = min(n - 1, max(b, i + 1))
        if a >= i or b <= i:
            continue
        v1 = xy[i] - xy[a]; v2 = xy[b] - xy[i]
        if np.hypot(*v1) < 1e-6 or np.hypot(*v2) < 1e-6:
            continue
        cw = np.clip(np.dot(v1, v2) / (np.hypot(*v1) * np.hypot(*v2)), -1, 1)
        winkel[i] = math.degrees(math.acos(cw))
    schnitte = []
    i = 0
    while i < n:
        if winkel[i] > max_winkel:
            j = i
            while j + 1 < n and winkel[j + 1] > max_winkel:
                j += 1
            k = i + int(np.argmax(winkel[i:j + 1]))
            schnitte.append(k)
            i = j + 1
        else:
            i += 1
    if not schnitte:
        return [p]
    teile, start = [], 0
    for k in schnitte:
        ende = np.searchsorted(d, d[k] - luecke_km / 2)
        if ende - start >= 2:
            teile.append((start, ende))
        start = np.searchsorted(d, d[k] + luecke_km / 2)
    if n - start >= 2:
        teile.append((start, n))
    return [p[a:b] for a, b in teile if b - a >= 2 and d[b - 1] - d[a] >= min_km]


def live_fronten(t850, rh850, u850, v850, pmsl, rr, cl, kerne):
    """Fronten für die Wetterkarte (Verfahren V5.4). Jede Linie ist so ausgerichtet, dass ihre Zugrichtung links
    der Linienrichtung liegt (dort zeichnet die Karte die Symbole)."""
    F = Felder(t850, rh850, u850, v850, pmsl, rr, cl, kerne)
    lin = verfahren_runde5(F, kerne, nur=("v4",))["v4"]
    feats = []
    lin = [(a, t) for a, p in lin for t in knicke_trennen(p)]
    for a, p in lin:
        # Kaltfront zur warmen, Warmfront zur kalten Seite (theta_e der Frontzone); Okklusion/stationär nach dem Wind
        if seite_bestimmen(F, F._H, a, p) < 0:
            p = p[::-1]
        feats.append({"type": "Feature", "properties": {"typ": a},
                      "geometry": {"type": "LineString", "coordinates": [[round(x, 3), round(y, 3)] for x, y in p]}})
    return {"type": "FeatureCollection", "features": feats}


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
    try:
        t2 = G(get("T_2M", lead)) - 273.15
    except Exception:  # noqa: BLE001
        t2 = np.full(GLAT.shape, np.nan, np.float32)
    np.savez_compressed(os.path.join(ZIEL, "felder.npz"), t2=np.asarray(t2)[::8, ::8].astype(np.float32),
                        t8=t8[::8, ::8].astype(np.float32), r8=r8[::8, ::8].astype(np.float32),
                        u8=u8[::8, ::8].astype(np.float32), v8=v8[::8, ::8].astype(np.float32), pm=pm[::8, ::8].astype(np.float32),
                        rr=rr[::8, ::8].astype(np.float32), cl=cl[::8, ::8].astype(np.float32), kerne=json.dumps(kerne))
    erg = verfahren_runde5(F, kerne)
    for k, lin in erg.items():
        json.dump(geojson5(F, lin), open(os.path.join(ZIEL, f"fronten_{k}.json"), "w"), separators=(",", ":"))
    json.dump({"lauf": run, "gueltig": valid.isoformat(), "eu_key": valid.strftime("%Y%m%d%H"),
               "tiefs": F.tiefs, "runde": 5,
               "anzahl": {k: len(v) for k, v in erg.items()}}, open(os.path.join(ZIEL, "fronten_meta.json"), "w"))
    B.log("Fronten-Demo:", valid.isoformat(), {k: len(v) for k, v in erg.items()})


if __name__ == "__main__":
    main()


# ----------------------------------------------------------------------------------------------
# Verfahren K4.7.3 (abgenommen am 27.12.2026): Lage aus ÄPT/T850/T2m/Wolken/Niederschlag/Wind, Typ aus der warmen Seite
# (ÄPT 60 %, T2m 40 %) und Zug auf der Kaltluftseite, Regeln für Anschlüsse, Isobarenknicke, Okklusion im gradientarmen
# Bereich, Okklusionspunkt an der Warmsektorspitze (minus 6 K), fließende Strichstärke.
def live_fronten_k4(t850, rh850, u850, v850, pmsl, rr, cl, kerne, t2m):
    import fronten_runde8 as R8
    F = Felder(t850, rh850, u850, v850, pmsl, rr, cl, kerne)
    R8.ZUG_MIX = 1.0; R8.TROG_GEW = 0.5; R8.TP_WAERME = False; R8.OKKL_GRAD_GEW = 1.0
    R8.WARM_TROG_GEW = 0.0; R8.WARM_KNICK_GEW = 1.0; R8.TP_KRIT = ("waerme", 6.0)
    R8.KNICK_INFO.clear(); R8.TP_INFO.clear(); R8.OKKL_KM_INFO.clear()
    gew = {"A": .30, "T8": .20, "T2": .20, "W": .10, "N": .10, "S": .05, "V": .05}
    lin = R8.verfahren8e(F, kerne, gew, t2m, {"T2": 1}, {"A": .6, "T2": .4}, 0, 1, s_min=0.28, ka_min=0.24, min_km=250)
    # Verfahren W9.4 (abgenommen 27.12.2026): Okklusions-/Wellenpunkte, Wellenkette, Bandokklusionen, schwache Enden weg
    try:
        import fronten_w5 as W5
        lin = W5.rechnen(F, lin, t2m)
    except Exception as e:  # noqa: BLE001
        print("Fronten W9.4 fehlgeschlagen, K4.7.3 bleibt:", repr(e))
    return fc_aus_linien(lin)


def live_fronten_daten(t850, rh850, u850, v850, pmsl, rr, cl, kerne, t2m):
    """Wie live_fronten_k4 (K4.7.3 + W9.4), gibt zusätzlich alles zurück, was für die zweite Runde mit über die
    Stunden verfolgten Punkten nötig ist: (fc, daten) mit daten = (F, lin_k4, t2_klein, xs, ys, xs0, ys0)."""
    import fronten_runde8 as R8
    import fronten_w5 as W5
    F = Felder(t850, rh850, u850, v850, pmsl, rr, cl, kerne)
    t2k = np.asarray(t2m, np.float32)[::ST, ::ST]
    R8.ZUG_MIX = 1.0; R8.TROG_GEW = 0.5; R8.TP_WAERME = False; R8.OKKL_GRAD_GEW = 1.0
    R8.WARM_TROG_GEW = 0.0; R8.WARM_KNICK_GEW = 1.0; R8.TP_KRIT = ("waerme", 6.0)
    R8.KNICK_INFO.clear(); R8.TP_INFO.clear(); R8.OKKL_KM_INFO.clear()
    gew = {"A": .30, "T8": .20, "T2": .20, "W": .10, "N": .10, "S": .05, "V": .05}
    lin4 = R8.verfahren8e(F, kerne, gew, t2k, {"T2": 1}, {"A": .6, "T2": .4}, 0, 1, s_min=0.28, ka_min=0.24, min_km=250)
    alle, xs, ys, xs0, ys0 = W5.rechnen_mit_punkten(F, lin4, t2k)
    return fc_aus_linien(alle), (F, lin4, t2k, xs, ys, xs0, ys0)


def fronten_zweite_runde(daten, fest):
    """Fronten einer Stunde mit vorgegebenen (verfolgten) Punkten neu legen: (fc, xs, ys)."""
    import fronten_w5 as W5
    F, lin4, t2k = daten[0], daten[1], daten[2]
    alle, xs, ys, _, _ = W5.rechnen_mit_punkten(F, lin4, t2k, fest=fest)
    return fc_aus_linien(alle), xs, ys


def symbol_punkte(lin, basis_km=45.0, okkl_km=75.0):
    """Frontsymbole als Punkte – wie im Sandkasten (karte.symbole): links der Linienrichtung, Größe aus der örtlichen
    Stärke. Eigenschaften: sym (dreieck/halb/okkl), rot (Drehung in Grad für die Karte), g (Stärke 0…1),
    s (Dichtestufe: 0 = jedes 8. Symbol … 3 = alle; die Karte zeigt je Zoomstufe mehr Stufen)."""
    import math
    M = lambda la: math.degrees(math.log(math.tan(math.pi / 4 + math.radians(max(min(la, 85), -85)) / 2)))  # noqa: E731
    out = []
    for e in lin:
        a, p = e[0], [tuple(q) for q in e[1]]
        if a not in ("kalt", "warm", "okkl") or len(p) < 2:
            continue
        st = list(e[2]) if len(e) > 2 and len(e[2]) == len(p) else [float(np.mean(e[2])) if len(e) > 2 and len(e[2]) else 0.6] * len(p)
        d = np.concatenate([[0], np.cumsum([float(_kmv([p[i - 1]], p[i])[0]) for i in range(1, len(p))])])
        ab = okkl_km if a == "okkl" else basis_km
        k = 0
        for sp in np.arange(ab / 2, d[-1], ab):
            i = min(max(int(np.searchsorted(d, sp)), 1), len(p) - 1); j = i - 1
            f = (sp - d[j]) / max(d[i] - d[j], 1e-9)
            lo = p[j][0] + f * (p[i][0] - p[j][0]); la = p[j][1] + f * (p[i][1] - p[j][1])
            dx = p[i][0] - p[j][0]; dy = M(p[i][1]) - M(p[j][1])
            rot = (math.degrees(math.atan2(dx, dy)) - 90.0) % 360.0
            g = float(st[j] + f * (st[i] - st[j]))
            stufe = 0 if k % 8 == 0 else (1 if k % 4 == 0 else (2 if k % 2 == 0 else 3))
            sym = "dreieck" if a == "kalt" else ("halb" if a == "warm" else "okkl")
            out.append({"type": "Feature", "properties": {"typ": a, "sym": sym, "rot": round(rot, 1), "g": round(g, 2), "s": stufe},
                        "geometry": {"type": "Point", "coordinates": [round(float(lo), 3), round(float(la), 3)]}})
            k += 1
    return out


def fc_aus_linien(lin, symbole=False):
    feats = []
    for e in lin:
        a, p = e[0], e[1]
        st = list(e[2]) if len(e) > 2 else [0.6] * len(p)
        koord = [[round(float(x), 3), round(float(y), 3)] for x, y in p]
        feats.append({"type": "Feature", "properties": {"typ": a, "bm": round(float(np.mean(st)) if len(st) else 0.6, 2)},
                      "geometry": {"type": "LineString", "coordinates": koord}})
        # Strichstärke fließend: kurze überlappende Stücke mit eigener Breite (0,06 … 1)
        for i in range(0, len(koord) - 1, 2):
            j = min(len(koord), i + 3)
            b = float(np.mean(st[i:j]))
            feats.append({"type": "Feature", "properties": {"typ": a, "b": round(b, 2)},
                          "geometry": {"type": "LineString", "coordinates": koord[i:j]}})
    if symbole:
        feats += symbol_punkte(lin)
    return {"type": "FeatureCollection", "features": feats}


def linien_aus_fc(fc):
    """Umkehrung von fc_aus_linien: Linien mit Stärke je Punkt (aus den Teilstücken)."""
    out = []
    for f in fc.get("features", []):
        pr = f.get("properties", {}); c = f["geometry"]["coordinates"]
        if "sym" in pr or f["geometry"].get("type") != "LineString":
            continue
        if "b" not in pr:
            out.append([pr.get("typ", "kalt"), [tuple(x) for x in c], [0.0] * len(c), [0] * len(c), 0])
        elif out:
            L = out[-1]; i0 = L[4]
            for k in range(len(c)):
                if i0 + k < len(L[2]): L[2][i0 + k] += pr["b"]; L[3][i0 + k] += 1
            L[4] = i0 + 2
    res = []
    for a, p, s, n, _ in out:
        st = [s[k] / n[k] if n[k] else 0.6 for k in range(len(p))]
        res.append((a, p, st))
    return res


# ---------------- Zeitliche Glättung über die Stunden der Zeitleiste ----------------
def _kmv(P, q):
    P = np.asarray(P, float); la = np.radians((P[:, 1] + q[1]) / 2)
    return 6371 * np.radians(np.hypot((P[:, 0] - q[0]) * np.cos(la), P[:, 1] - q[1]))

def _laenge_ll(p):
    return float(sum(_kmv([p[i - 1]], p[i])[0] for i in range(1, len(p))))

def _passung(f, g):
    """Mittlerer Abstand der Punkte von f zur Linie g und Anteil der Punkte von f, die nahe an g liegen."""
    d = np.array([_kmv(g, q).min() for q in f[::2]])
    return float(d.mean()), float((d < 250).mean())

def _partner(f, kand):
    best = None
    for g in kand:
        m, ant = _passung(f[1], g[1])
        if m < 200 and ant >= 0.5 and (best is None or m < best[0]): best = (m, g)
    return best[1] if best else None

def _gleichsinnig(f, g):
    """Laufen f und g in dieselbe Richtung? (mittleres Skalarprodukt der Richtungen an nahen Punkten)"""
    s = 0.0; P = np.asarray(g, float)
    for k in range(1, len(f) - 1, 2):
        j = int(np.argmin(_kmv(P, f[k]))); j = min(max(j, 1), len(P) - 2)
        a = np.subtract(f[k + 1], f[k - 1]); b = P[j + 1] - P[j - 1]; s += float(a @ b)
    return s >= 0

def zeit_glaetten(stunden, flacker_km=800.0, nah_km=150.0):
    """stunden: Liste (eine je Stunde) von Linien (typ, punkte, staerke). Vergleicht jede Stunde mit der vorherigen und
    der nächsten: (1) Fronten, die nur eine Stunde lang auftauchen und kürzer als 800 km sind, fallen weg;
    (2) haben beide Nachbarstunden an derselben Stelle denselben Fronttyp, wird er übernommen; die Laufrichtung (Seite der
    Symbole) richtet sich nach den Nachbarn; (3) die Lage wird mit den Nachbarstunden gemittelt (1/4 – 1/2 – 1/4),
    an den Enden (100 km) weich auf die eigene Lage zurück, damit Anschlüsse erhalten bleiben."""
    out = []
    for h, lin in enumerate(stunden):
        vor = stunden[h - 1] if h > 0 else None
        nach = stunden[h + 1] if h + 1 < len(stunden) else None
        neu = []
        for f in lin:
            a, p, st = f[0], list(f[1]), list(f[2])
            gv = _partner(f, vor) if vor else None
            gn = _partner(f, nach) if nach else None
            if vor is not None and nach is not None and gv is None and gn is None and _laenge_ll(p) < flacker_km:
                continue
            nb = [g for g in (gv, gn) if g is not None]
            # Typ und Symbolseite: Mehrheit über ±2 Stunden (eigene Stunde zählt mit)
            weit = [g for g in nb]
            for dh in (-2, 2):
                if 0 <= h + dh < len(stunden):
                    g = _partner(f, stunden[h + dh])
                    if g is not None: weit.append(g)
            if weit:
                from collections import Counter
                z = Counter([a] + [g[0] for g in weit]).most_common()
                if z[0][0] != a and z[0][1] > Counter([a] + [g[0] for g in weit])[a]:
                    a = z[0][0]
                gegen = sum(1 for g in weit if not _gleichsinnig(p, g[1]))
                if gegen * 2 > len(weit) + 1:
                    p, st = p[::-1], st[::-1]
            if len(nb) == 2:
                d = np.concatenate([[0], np.cumsum([_kmv([p[i - 1]], p[i])[0] for i in range(1, len(p))])])
                G = [np.asarray(g[1], float) for g in nb]; q2 = []
                for k, q in enumerate(p):
                    w = min(1.0, min(d[k], d[-1] - d[k]) / 100.0)
                    zs = []
                    for P in G:
                        dd = _kmv(P, q); j = int(np.argmin(dd))
                        if dd[j] < nah_km: zs.append(P[j])
                    if len(zs) == 2 and w > 0:
                        m = 0.5 * np.asarray(q) + 0.25 * zs[0] + 0.25 * zs[1]
                        q2.append((float(q[0] + w * (m[0] - q[0])), float(q[1] + w * (m[1] - q[1]))))
                    else:
                        q2.append(tuple(q))
                p = q2
            neu.append((a, p, st))
        out.append(neu)
    return out

def zeit_glaetten_mehrfach(stunden, runden=2):
    for _ in range(runden):
        stunden = zeit_glaetten(stunden)
    return stunden

def zeit_glaetten_dateien(ordner, stunden):
    import json, os
    pfade = [os.path.join(ordner, f"{k}_fronten.json") for k in stunden]
    da = [os.path.exists(x) for x in pfade]
    lin = [linien_aus_fc(json.load(open(x))) if ok else [] for x, ok in zip(pfade, da)]

    def sauber(l):                                   # nur Linien mit ≥ 3 Punkten und passender Stärkeliste
        out = []
        for a, p, st in l:
            p = [tuple(q) for q in p]
            if len(p) < 3 or _laenge_ll(p) < 50: continue
            st = list(st) if len(st) == len(p) else [float(np.mean(st)) if len(st) else 0.6] * len(p)
            out.append((a, p, st))
        return out
    lin = [sauber(l) for l in lin]
    try:
        neu = zeit_glaetten_mehrfach(lin)
    except Exception:  # noqa: BLE001
        import traceback
        print("Zeitliche Glättung: Fehler", traceback.format_exc(limit=-3).replace("\n", " | ")[-600:], flush=True)
        raise
    for x, ok, l in zip(pfade, da, neu):
        if ok:
            json.dump(fc_aus_linien(l, symbole=True), open(x, "w"), separators=(",", ":"))
    return sum(len(l) for l in lin), sum(len(l) for l in neu)
