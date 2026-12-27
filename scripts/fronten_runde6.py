import math, numpy as np
import fronten_demo as FD
from fronten_demo import tfp_linien, _zerlegen, glaetten, warmrand, trog_ziehen, typ_wind, richtungsregel, \
    aktiv_trimmen_mild, niederschlagsachsen, chaikin, vereinfachen, kreuzungsfrei, laenge, knicke_trennen, \
    tiefs_mit_rand, Hilfsfelder, verbinden

def _teilen(pts, behalten, min_n=8):
    st, cur = [], []
    for x, b in zip(pts, behalten):
        if b: cur.append(x)
        else:
            if len(cur) >= min_n: st.append(cur)
            cur = []
    if len(cur) >= min_n: st.append(cur)
    return st

def parallele_entfernen(F, lin, abstand_km=50.0, min_km=200.0):
    """Keine Fronten nebeneinander: Teile einer kürzeren Linie, die näher als `abstand_km` an einer längeren liegen, entfallen."""
    lin = sorted(lin, key=lambda x: -laenge(F, x[1]))
    out = []
    for a, p in lin:
        ref = [q for _, r in out for q in r]
        if not ref:
            out.append((a, p)); continue
        R = np.array(ref)
        beh = []
        for q in p:
            d = np.hypot((R[:, 0] - q[0]) * 111.32 * math.cos(math.radians(q[1])), (R[:, 1] - q[1]) * 110.57).min()
            beh.append(d > abstand_km)
        for st in _teilen(p, beh, 3):
            if laenge(F, st) >= min_km:
                out.append((a, st))
    return out

def warm_bis_kaltspitze(F, lin, max_km=700.0):
    """Warmfront nach Westen bis an die Spitze (Nordende) der nächsten Kaltfront bzw. an den Tripelpunkt führen."""
    kalt_enden = []
    for a, p in lin:
        if a in ("kalt", "okkl"):
            kalt_enden += [p[0], p[-1]]
    out = []
    for a, p in lin:
        if a != "warm" or not kalt_enden:
            out.append((a, p)); continue
        west_am_ende = p[-1][0] < p[0][0]
        w = p[-1] if west_am_ende else p[0]
        ziel = min(kalt_enden, key=lambda q: F.km(w, q))
        d = F.km(w, ziel)
        if 50 < d <= max_km and ziel[0] < w[0] + 2:
            n = max(2, int(d / 25))
            neu = [(w[0] + (ziel[0] - w[0]) * t, w[1] + (ziel[1] - w[1]) * t) for t in np.linspace(0, 1, n)[1:]]
            p = (p + neu) if west_am_ende else (neu[::-1] + p)
        out.append((a, p))
    return out

def verfahren6(F, kerne, sigma=4.5, perz=68, min_km=300, trog=0.7, okkl_km=450, verb_gap=450, para_km=50,
               warm_km=700, okkl_tief=1000, tripel=True, achse=False, min_rest=200, verl=0, anschluss_km=650, glatt=2):
    F.tiefs = tiefs_mit_rand(F, kerne)
    tiefs = F.tiefs
    H = Hilfsfelder(F, F.theta(2.5)); F._H = H
    tief_ok = [t for t in tiefs if t["hpa"] <= okkl_tief]
    lines, th = tfp_linien(F, sigma, perz, min_km)
    H.the = th
    gx, gy = F.grad(th); G = np.hypot(gx, gy)
    F._Gn = np.clip(G / max(float(np.percentile(G, 95)), 1e-9), 0, 1)
    def nah_tief(x):
        return any(F.km(x, (t["lon"], t["lat"])) < okkl_km for t in tief_ok)
    lin = []
    # Regenbänder der Tiefs: nur der Teil nahe am Kern ist Okklusion, der Rest ist Front (Typ nach dem Wind)
    okk = []
    for p in niederschlagsachsen(F, H, min_km=500):
        q = glaetten(F, _zerlegen(F, p, 25.0), 4)
        nah = [nah_tief(x) for x in q]
        for st in _teilen(q, nah): okk.append(st)
        for st in _teilen(q, [not b for b in nah]):
            if laenge(F, st) >= 300:
                lines.append(st)
    for p in lines:
        q = _zerlegen(F, glaetten(F, _zerlegen(F, p, 25.0), 4), 25.0)
        q = warmrand(F, th, q, anteil=0.75, max_km=100)
        if trog: q = trog_ziehen(F, q, gew=trog)
        beh = [not any(min(F.km(x, y) for y in o[::3]) < 120 for o in okk) for x in q] if okk else [True] * len(q)
        for st in _teilen(q, beh):
            segs = typ_wind(F, th, st)
            # Typ "okkl" nur nahe am Tiefkern
            segs = [("okkl" if all(nah_tief(x) for x in s[::4]) else a, s) for a, s in segs]
            lin += richtungsregel(F, segs)
    lin = aktiv_trimmen_mild(F, H, lin)
    lin += [("okkl", o) for o in okk if laenge(F, o) >= 200]
    lin = [(a, _zerlegen(F, chaikin(vereinfachen(p, 0.08), 2), 25.0)) for a, p in lin]
    lin = parallele_entfernen(F, lin, para_km)
    lin = verbinden(F, lin, gap=verb_gap, winkel=50.0)
    lin = warm_bis_kaltspitze(F, lin, warm_km)
    if verl:
        lin = FD.verlaengern(F, lin, th, max_km=verl)
    lin = parallele_entfernen(F, lin, para_km, min_rest)
    lin = begleiter_entfernen(F, lin)
    if tripel:
        lin = tripel_okklusion(F, lin, tiefs, achse=achse)
        # Okklusion hat Vorrang: andere Linien nahe der neuen Okklusion entfallen dort
        okk = [(a, p) for a, p in lin if a == "okkl"]
        rest = [(a, p) for a, p in lin if a != "okkl"]
        lin = okk + [x for x in parallele_entfernen(F, okk + rest, 60, min_rest) if x[0] != "okkl"]
        lin = an_tripelpunkte(F, lin, warm_km=anschluss_km)
    lin = [(a, t) for a, p in lin for t in (knicke_trennen(p) if a != "okkl" else [p])]
    lin = [(a, _zerlegen(F, chaikin(p, glatt), 25.0) if a != "okkl" else p) for a, p in lin]
    lin = kreuzungsfrei(F, lin)
    return ausrichten(F, lin)

def tripel_okklusion(F, lin, tiefs, max_km=1000.0, nah_km=350.0, achse=False):
    """Okklusion vom Tiefkern zum Tripelpunkt: dort, wo eine Kaltfront und eine Warmfront in der Nähe eines Tiefs
    (<= 1000 hPa) zusammenlaufen. Andere Okklusionsstücke an diesem Tief entfallen."""
    out = [list(x) for x in lin]
    neu = []
    for t in [t for t in tiefs if t["hpa"] <= 1000]:
        T = (t["lon"], t["lat"])
        kand = []
        for i, (a, p) in enumerate(out):
            if a not in ("kalt", "warm"): continue
            for e in (0, -1):
                if F.km(p[e], T) < max_km: kand.append((a, i, e, p[e]))
        best = None
        for ka in [k for k in kand if k[0] == "kalt"]:
            for wa in [k for k in kand if k[0] == "warm"]:
                d = F.km(ka[3], wa[3])
                if d < nah_km and (best is None or d < best[0]): best = (d, ka, wa)
        if not best: continue
        _, ka, wa = best
        tp = ((ka[3][0] + wa[3][0]) / 2, (ka[3][1] + wa[3][1]) / 2)
        # beide Fronten genau am Tripelpunkt enden lassen
        for k in (ka, wa):
            p = out[k[1]][1]
            if k[2] == 0: out[k[1]][1] = [tp] + p
            else: out[k[1]][1] = p + [tp]
        d = F.km(T, tp)
        if d < 150: continue
        start = _pkm_rand(T, tp, 80)      # nicht ganz bis in den Kern
        n = max(3, int(d / 25))
        ok = [(start[0] + (tp[0] - start[0]) * s, start[1] + (tp[1] - start[1]) * s) for s in np.linspace(0, 1, n)]
        if achse:   # leicht zur Regenachse (Niederschlag) hin gebogen
            ok = FD.trog_ziehen(F, ok, gew=0.0, max_km=80)
            ok[-1] = tp
        neu.append(["okkl", ok, T])
    # alte Okklusionen nahe dieser Tiefs entfernen
    erg = []
    for a, p in out:
        if a == "okkl" and any(min(F.km(q, x[2]) for q in p[::3]) < 600 for x in neu):
            continue
        erg.append((a, p))
    return erg + [(a, p) for a, p, _ in neu]

def _pkm_rand(T, ziel, km):
    dx = (ziel[0] - T[0]) * 111.32 * math.cos(math.radians(T[1])); dy = (ziel[1] - T[1]) * 110.57
    n = math.hypot(dx, dy) or 1
    return (T[0] + dx / n * km / (111.32 * math.cos(math.radians(T[1]))), T[1] + dy / n * km / 110.57)


def begleiter_entfernen(F, lin, max_km=220.0, winkel=35.0, anteil=0.6):
    """Kurze Begleitlinien neben einer längeren, gleich ausgerichteten Front entfernen (kein Parallelverlauf)."""
    lin = sorted(lin, key=lambda x: -laenge(F, x[1]))
    out = []
    for a, p in lin:
        weg = False
        for b, q in out:
            Q = np.array(q)
            nah, gleich = 0, 0
            for k in range(0, len(p), 2):
                x = p[k]
                d = np.hypot((Q[:, 0] - x[0]) * 111.32 * math.cos(math.radians(x[1])), (Q[:, 1] - x[1]) * 110.57)
                j = int(d.argmin())
                if d[j] < max_km:
                    nah += 1
                    k2 = min(k + 1, len(p) - 1); k1 = max(k - 1, 0)
                    j2 = min(j + 1, len(q) - 1); j1 = max(j - 1, 0)
                    a1 = math.atan2(p[k2][1] - p[k1][1], (p[k2][0] - p[k1][0]) * math.cos(math.radians(x[1])))
                    a2 = math.atan2(q[j2][1] - q[j1][1], (q[j2][0] - q[j1][0]) * math.cos(math.radians(x[1])))
                    dd = abs((math.degrees(a1 - a2) + 90) % 180 - 90)
                    gleich += dd < winkel
            n = len(range(0, len(p), 2))
            if n and nah / n >= anteil and gleich / n >= anteil * 0.8 and laenge(F, p) < 0.8 * laenge(F, q):
                weg = True; break
        if not weg:
            out.append((a, p))
    return out

def _bezier_an(F, p, ziel, am_ende=True, anker_km=220.0):
    """Linie ohne Knick an `ziel` heranführen: ab einem Ankerpunkt ~220 km vor dem Ende eine quadratische Kurve,
    die die bisherige Richtung aufnimmt."""
    q = p if am_ende else p[::-1]
    d = 0.0; i = len(q) - 1
    while i > 0 and d < anker_km:
        d += F.km(q[i], q[i - 1]); i -= 1
    i = max(0, min(i, len(q) - 2))
    A = q[i]; B = q[min(i + 2, len(q) - 1)] if i + 2 < len(q) else q[-1]
    if i > 0: B0 = q[i - 1]
    else: B0 = A
    tx, ty = A[0] - B0[0], A[1] - B0[1]
    if tx == 0 and ty == 0: tx, ty = B[0] - A[0], B[1] - A[1]
    n = math.hypot(tx * math.cos(math.radians(A[1])), ty) or 1
    L = math.hypot((ziel[0] - A[0]) * math.cos(math.radians(A[1])), ziel[1] - A[1]) * 0.5
    C = (A[0] + tx / n * L, A[1] + ty / n * L * 1.0) if True else A
    m = max(4, int(F.km(A, ziel) / 25))
    kurve = [((1 - s) ** 2 * A[0] + 2 * (1 - s) * s * C[0] + s * s * ziel[0],
              (1 - s) ** 2 * A[1] + 2 * (1 - s) * s * C[1] + s * s * ziel[1]) for s in np.linspace(0, 1, m)]
    q = list(q[:i]) + kurve
    return q if am_ende else q[::-1]

def an_tripelpunkte(F, lin, warm_km=650.0):
    """Am Okklusionspunkt (Ende der Okklusion) glatt anschließen; Warm-/Kaltfronten, die in der Nähe enden, heranführen."""
    tps = [p[-1] for a, p in lin if a == "okkl"]
    out = []
    for a, p in lin:
        if a in ("kalt", "warm") and tps:
            for am_ende in (True, False):
                e = p[-1] if am_ende else p[0]
                tp = min(tps, key=lambda t: F.km(e, t))
                d = F.km(e, tp)
                grenze = warm_km if a == "warm" else 300.0
                if d <= grenze:
                    p = _bezier_an(F, p, tp, am_ende)
        out.append((a, p))
    return out

def ausrichten(F, lin, abstand_km=150.0):
    """Symbole immer in Zugrichtung (Querkomponente des 850-hPa-Windes); Kaltfront, wenn sie zur wärmeren Seite zieht,
    sonst Warmfront. Linien so drehen, dass die Symbole links der Linienrichtung liegen (wie auf der Karte)."""
    out = []
    for a, p in lin:
        zug, warm = 0.0, 0.0
        for k in range(0, len(p), 2):
            nx, ny = FD._normale(p, k)
            r, c = F.rc(*p[k])
            for s in (-1, 1):
                rr, cc = F.rc(*FD._pkm(p[k], s * nx * abstand_km, s * ny * abstand_km))
                zug += F.probe(F.U, rr, cc) * nx + F.probe(F.V, rr, cc) * ny
            tl = F.probe(F.T, *F.rc(*FD._pkm(p[k], nx * 250, ny * 250)))
            tr = F.probe(F.T, *F.rc(*FD._pkm(p[k], -nx * 250, -ny * 250)))
            warm += tl - tr
        if a in ("kalt", "warm"):
            a = "kalt" if (zug >= 0) == (warm >= 0) else "warm"
        if zug < 0:
            p = p[::-1]
        out.append((a, p))
    return out
