"""Fronten Runde 7: Lage aus gewichteten Kriterien (ÄPT-Drängung, Wolkenband, Niederschlagsband, Windsprung),
Strichstärke nach Zahl der erfüllten Kriterien, am Okklusionspunkt höchstens eine Kalt- und eine Warmfront."""
import math, numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates
import fronten_demo as FD
from fronten_demo import tfp_linien, _zerlegen, glaetten, warmrand, typ_wind, richtungsregel, niederschlagsachsen, \
    chaikin, vereinfachen, kreuzungsfrei, laenge, knicke_trennen, tiefs_mit_rand, Hilfsfelder, _pkm, _normale
import fronten_runde6 as R6
NACH = None

def _n95(a):
    return np.clip(a / max(float(np.percentile(a, 95)), 1e-9), 0, 1)

def kriterien(F, sigma=5.0):
    th = gaussian_filter(F.the_roh, sigma)
    gx, gy = F.grad(th)
    KA = _n95(np.hypot(gx, gy))                                       # ÄPT-Drängung
    KW = np.clip((F.C - 0.6) / 0.35, 0, 1)                            # dichtes Wolkenband
    KN = np.clip(gaussian_filter(F.R, 1.0) / 0.5, 0, 1)               # Niederschlagsband
    sp = np.hypot(F.U, F.V) + 0.5
    ux, uy = F.U / sp, F.V / sp
    a1, a2 = F.grad(ux); b1, b2 = F.grad(uy)
    dreh = np.hypot(np.hypot(a1, a2), np.hypot(b1, b2))              # Richtungsänderung des Windes
    vx, _ = F.grad(F.V); _, uy_ = F.grad(F.U)
    zeta = np.clip(vx - uy_, 0, None)                                 # zyklonale Scherung
    KS = np.clip(0.5 * _n95(gaussian_filter(dreh, 1.5)) + 0.5 * _n95(gaussian_filter(zeta, 1.5)), 0, 1)
    return th, {"A": KA, "W": KW, "N": KN, "S": KS}

SCHWELLE = {"A": 0.5, "W": 0.6, "N": 0.35, "S": 0.45}

def proben(F, K, p, quer_km=80):
    """Kriterien an einem Linienpunkt: ÄPT am Punkt, Wolken/Niederschlag/Wind als Maximum quer zur Linie (±80 km)."""
    out = []
    for k in range(len(p)):
        nx, ny = _normale(p, k)
        rc0 = F.rc(*p[k])
        w = {key: F.probe(K[key], *rc0) for key in K if key not in ("W", "N", "S")}
        for key in ("W", "N", "S"):
            m = 0.0
            for off in (-quer_km, -quer_km / 2, 0, quer_km / 2, quer_km):
                m = max(m, F.probe(K[key], *F.rc(*_pkm(p[k], nx * off, ny * off))))
            w[key] = m
        out.append(w)
    return out

def klassen(F, K, p, n=7):
    pr = proben(F, K, p)
    z = [sum(w[k] >= SCHWELLE[k] for k in SCHWELLE) for w in pr]
    kl = [3 if v == 4 else 2 if v == 3 else 1 for v in z]
    # Mehrheit über ±n Punkte (ca. ±175 km), damit die Stärke nicht flackert
    return [int(round(np.median(kl[max(0, i - n):i + n + 1]))) for i in range(len(kl))]

def verfahren7(F, kerne, gew, sigma=5.5, perz=60, min_km=400, ka_min=0.35, s_min=0.42, para_km=120, min_rest=350,
               anschluss_km=650, verb_km=350, okkl_km=450):
    F.tiefs = tiefs_mit_rand(F, kerne); tiefs = F.tiefs
    H = Hilfsfelder(F, F.theta(2.5)); F._H = H
    th, K = kriterien(F, sigma)
    F._K = K
    lines, th2 = tfp_linien(F, sigma, perz, min_km)
    H.the = th2
    gx, gy = F.grad(th2); G = np.hypot(gx, gy)
    F._Gn = np.clip(G / max(float(np.percentile(G, 95)), 1e-9), 0, 1)
    lin = []
    for p in lines:
        q = _zerlegen(F, glaetten(F, _zerlegen(F, p, 25.0), 4), 25.0)
        q = warmrand(F, th2, q, anteil=0.75, max_km=100)
        pr = proben(F, K, q)
        s = [sum(gew[k] * w[k] for k in gew) for w in pr]
        beh = [w["A"] >= ka_min and si >= s_min for w, si in zip(pr, s)]       # keine Fronten bei geringem ÄPT-Delta
        for st in R6._teilen(q, beh, 6):
            if laenge(F, st) < 300: continue
            segs = typ_wind(F, th2, st)
            lin += richtungsregel(F, segs)
    lin = [(a, _zerlegen(F, chaikin(vereinfachen(p, 0.08), 3), 25.0)) for a, p in lin]
    lin = R6.parallele_entfernen(F, lin, para_km, min_rest)
    lin = R6.begleiter_entfernen(F, lin)
    lin = kalt_warm_verbinden(F, lin, verb_km)
    lin = okkl_am_tief(F, lin, tiefs, okkl_km=okkl_km)
    okk = [(a, p) for a, p in lin if a == "okkl"]
    rest = [(a, p) for a, p in lin if a != "okkl"]
    lin = okk + [x for x in R6.parallele_entfernen(F, okk + rest, 60, min_rest) if x[0] != "okkl"]
    lin = R6.an_tripelpunkte(F, lin, warm_km=anschluss_km)
    lin = nur_zwei_am_tripelpunkt(F, lin)
    lin = schleifen_weg(F, lin)
    # zum Schluss nochmals: keine Fronten nebeneinander (Okklusion hat Vorrang)
    okk = [(a, p) for a, p in lin if a == "okkl"]
    lin = okk + [x for x in R6.parallele_entfernen(F, okk + [(a, p) for a, p in lin if a != "okkl"], 90, min_rest) if x[0] != "okkl"]
    if NACH is not None:
        lin = NACH(F, lin)
    lin = [(a, t) for a, p in lin for t in (knicke_trennen(p) if a in KNICK_TYPEN else [p])]
    lin = kreuzungsfrei(F, lin)
    lin = R6.ausrichten(F, lin)
    return [(a, p, klassen(F, K, p)) for a, p in lin]

def kalt_warm_verbinden(F, lin, gap_km=350.0, winkel=50.0):
    """Kalt- und Warmfront, die sich nur durch die Zugrichtung unterscheiden und nahe beieinander enden, verbinden
    (glatter Bogen über die Lücke)."""
    lin = [list(x) for x in lin]
    for i in range(len(lin)):
        for j in range(len(lin)):
            if i == j or {lin[i][0], lin[j][0]} != {"kalt", "warm"}: continue
            A, B = lin[i][1], lin[j][1]
            for ea in (0, -1):
                for eb in (0, -1):
                    d = F.km(A[ea], B[eb])
                    if 25 < d < gap_km:
                        ra = FD.richtung_ende(F, A, ea == -1); rb = FD.richtung_ende(F, B, eb == -1) + 180
                        if abs((ra - rb + 180) % 360 - 180) < winkel:
                            lin[i][1] = R6._bezier_an(F, A, B[eb], am_ende=(ea == -1), anker_km=150)
                            A = lin[i][1]
    return [(a, p) for a, p in lin]

def nur_zwei_am_tripelpunkt(F, lin, radius_km=450.0, kappen_km=450.0, min_km=300.0):
    """Am Okklusionspunkt setzen höchstens eine Kaltfront und eine Warmfront an (jeweils die längste)."""
    tps = [p[-1] for a, p in lin if a == "okkl"]
    out = list(lin)
    for tp in tps:
        an = [(i, a, p) for i, (a, p) in enumerate(out) if a in ("kalt", "warm") and min(F.km(p[0], tp), F.km(p[-1], tp)) < radius_km]
        behalten = set()
        for typ in ("kalt", "warm"):
            k = [x for x in an if x[1] == typ]
            if k: behalten.add(max(k, key=lambda x: laenge(F, x[2]))[0])
        neu = []
        for i, (a, p) in enumerate(out):
            if any(i == x[0] for x in an) and i not in behalten:
                q = [x for x in p if F.km(x, tp) > kappen_km]
                for st in R6._teilen(p, [F.km(x, tp) > kappen_km for x in p], 3):
                    if laenge(F, st) >= min_km: neu.append((a, st))
            else:
                neu.append((a, p))
        out = neu
    return out

def okkl_am_tief(F, lin, tiefs, okkl_km=450.0, nah_km=250.0, rest_min=1e9):
    """Okklusion = der Abschnitt der Hauptfront, der vom Tiefkern bis ~450 km nach außen reicht; dort ist der
    Okklusionspunkt. Je Tief nur eine Okklusion. Was jenseits des Kerns weiterläuft, entfällt (außer sehr lang)."""
    out = [list(x) for x in lin if x[0] != "okkl"]
    neu = []
    for t in sorted([t for t in tiefs if t["hpa"] <= 1000], key=lambda t: t["hpa"]):
        T = (t["lon"], t["lat"])
        kand = [(i, min(range(len(p)), key=lambda k: F.km(p[k], T))) for i, (a, p) in enumerate(out) if a in ("kalt", "warm")]
        kand = [(i, k) for i, k in kand if F.km(out[i][1][k], T) < nah_km]
        if not kand:
            continue
        i, k = max(kand, key=lambda x: laenge(F, out[x[0]][1]))
        a, p = out[i]
        A, Bp = p[:k + 1][::-1], p[k:]            # beide Richtungen vom Kern weg
        haupt, neben = (A, Bp) if laenge(F, A) >= laenge(F, Bp) else (Bp, A)
        j = 0
        while j < len(haupt) - 1 and F.km(haupt[j], T) < okkl_km:
            j += 1
        if j < 3 or len(haupt) - j < 4:
            continue
        okk = [T] + haupt[1:j + 1]
        front = haupt[j:]
        out[i] = [a, front]
        if laenge(F, neben) >= rest_min:
            q = [x for x in neben if F.km(x, T) > 250]
            if len(q) > 3: out.append([a, q])
        neu.append(("okkl", okk))
    return [(a, p) for a, p in out] + neu


KNICK_TYPEN = ("warm",)   # nur Warmfronten werden an scharfen Knicken getrennt

def schleifen_weg(F, lin, max_dreh=150.0):
    """Linien, die sich stark einrollen (Gesamtdrehung > 150°), an der Stelle der stärksten Krümmung kürzen."""
    out = []
    for a, p in lin:
        if a not in KNICK_TYPEN or len(p) < 6:          # Kaltfronten und Okklusionen dürfen sich frei drehen
            out.append((a, p)); continue
        ri = [FD.richtung_ende(F, p[:k + 2], True, n=1) for k in range(len(p) - 1)]
        dr = [((ri[k + 1] - ri[k] + 180) % 360 - 180) for k in range(len(ri) - 1)]
        cum = np.cumsum(dr)
        if np.ptp(cum) <= max_dreh:
            out.append((a, p)); continue
        # längsten Abschnitt behalten, in dem die Drehung unter der Grenze bleibt
        best = (0, 0)
        for i in range(len(cum)):
            j = i
            while j + 1 < len(cum) and np.ptp(cum[i:j + 2]) <= max_dreh * 0.6: j += 1
            if j - i > best[1] - best[0]: best = (i, j)
        q = p[best[0]:best[1] + 2]
        if laenge(F, q) >= 300: out.append((a, q))
    return out
