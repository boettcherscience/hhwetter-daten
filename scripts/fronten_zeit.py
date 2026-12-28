"""Verfolgung von Tiefs, Okklusionspunkten (x) und Wellenpunkten (y) über die Stunden der Zeitleiste.

Jeder Punkt bekommt eine feste Nummer, solange er sich verfolgen lässt (Zuordnung Stunde zu Stunde mit der
vorhergesagten Lage aus der bisherigen Verlagerung, Hungarian-Verfahren). Danach:
- Punkte, die nur in einer einzelnen Stunde auftauchen, fallen weg (Flackern),
- fehlt ein Punkt in einer Stunde, die Nachbarstunden haben ihn aber, wird er dort eingesetzt,
- die Lage wird über die Nachbarstunden geglättet (1/4 – 1/2 – 1/4).
Mit diesen Punkten werden die Fronten jeder Stunde neu gelegt, so dass sie von Karte zu Karte zusammenpassen.
"""
import datetime as dt
import math

import numpy as np


def km(a, b):
    la = math.radians((a[1] + b[1]) / 2)
    return 6371.0 * math.radians(math.hypot((a[0] - b[0]) * math.cos(la), a[1] - b[1]))


def _stunden_abstand(keys):
    t = [dt.datetime.strptime(k, "%Y%m%d%H") for k in keys]
    return [0.0] + [(t[i] - t[i - 1]).total_seconds() / 3600.0 for i in range(1, len(t))]


def verfolgen(keys, punkte, grund_km=150.0, je_stunde_km=70.0, glaetten=True, min_stunden=2):
    """keys: Stunden 'YYYYMMDDHH'; punkte: je Stunde eine Liste (lon, lat, nutzlast).
    Gibt je Stunde eine Liste (nr, lon, lat, nutzlast, eingesetzt) zurück."""
    from scipy.optimize import linear_sum_assignment
    dh = _stunden_abstand(keys)
    spuren = []          # je Spur: {h: (lon, lat, nutzlast)}
    aktiv = []           # Indizes in spuren
    for h, liste in enumerate(punkte):
        kand = [i for i in aktiv if max(spuren[i]) >= h - 2]       # höchstens eine Stunde Lücke
        pred = []
        for i in kand:
            s = spuren[i]; hs = sorted(s)
            p1 = s[hs[-1]]
            if len(hs) >= 2:
                p0 = s[hs[-2]]
                f = (h - hs[-1]) / max(hs[-1] - hs[-2], 1)
                pred.append((p1[0] + (p1[0] - p0[0]) * f * 0.8, p1[1] + (p1[1] - p0[1]) * f * 0.8))
            else:
                pred.append((p1[0], p1[1]))
        neu_aktiv = []
        benutzt = set()
        if kand and liste:
            C = np.full((len(kand), len(liste)), 1e6)
            for a, i in enumerate(kand):
                lim = grund_km + je_stunde_km * sum(dh[max(spuren[i]) + 1:h + 1])
                for b, q in enumerate(liste):
                    d = km(pred[a], q)
                    if d <= lim:
                        C[a, b] = d
            ra, cb = linear_sum_assignment(C)
            for a, b in zip(ra, cb):
                if C[a, b] < 1e6:
                    spuren[kand[a]][h] = liste[b]; benutzt.add(b); neu_aktiv.append(kand[a])
        for b, q in enumerate(liste):
            if b not in benutzt:
                spuren.append({h: q}); neu_aktiv.append(len(spuren) - 1)
        aktiv = neu_aktiv + [i for i in kand if i not in neu_aktiv]
    n = len(punkte)
    # Flackern weg, Lücken füllen, glätten
    gut = []
    for s in spuren:
        if len(s) < min_stunden and n >= 3:
            continue
        hs = sorted(s)
        voll = {}
        for h in range(hs[0], hs[-1] + 1):
            if h in s:
                voll[h] = (s[h][0], s[h][1], s[h][2], False)
            else:                                            # Lücke: zwischen den Nachbarn einsetzen
                a = max(k for k in hs if k < h); b = min(k for k in hs if k > h); f = (h - a) / (b - a)
                voll[h] = (s[a][0] + f * (s[b][0] - s[a][0]), s[a][1] + f * (s[b][1] - s[a][1]), s[a][2], True)
        if glaetten and len(voll) >= 3:
            g = {}
            for h, (x, y, pl, ein) in voll.items():
                if h - 1 in voll and h + 1 in voll:
                    x = 0.5 * x + 0.25 * (voll[h - 1][0] + voll[h + 1][0])
                    y = 0.5 * y + 0.25 * (voll[h - 1][1] + voll[h + 1][1])
                g[h] = (x, y, pl, ein)
            voll = g
        gut.append(voll)
    gut.sort(key=lambda v: (min(v), v[min(v)][0]))
    out = [[] for _ in range(n)]
    for nr, v in enumerate(gut, start=1):
        for h, (x, y, pl, ein) in v.items():
            out[h].append((nr, x, y, pl, ein))
    return out


def nummer_zu(punkt, liste, max_km=350.0):
    """Nummer des nächsten verfolgten Punkts (oder None)."""
    best = None
    for nr, x, y, *_ in liste:
        d = km(punkt, (x, y))
        if d < max_km and (best is None or d < best[0]):
            best = (d, nr)
    return best[1] if best else None


def anders(a, b, tol_km=40.0):
    """Unterscheiden sich zwei Punktlisten (Anzahl oder Lage > tol_km)?"""
    if len(a) != len(b):
        return True
    for p in a:
        if not b or min(km(p[1], q[1]) for q in b) > tol_km:
            return True
    return False
