"""Runde 8: H2-Basis, zusätzliche Kriterien Temperaturgradient 2 m und 850 hPa, Gradient der Windstärke;
Strichstärke fließend aus der gewichteten Bewertung, zu den Enden hin dünner werdend."""
import math, numpy as np
from scipy.ndimage import gaussian_filter, zoom
import fronten_demo as FD
from fronten_demo import _normale, _pkm, laenge
import fronten_runde7 as R7

def _n95(a): return np.clip(a / max(float(np.percentile(a, 95)), 1e-9), 0, 1)

def kriterien8(F, sigma=5.0, t2m=None):
    th, K = R7.kriterien(F, sigma)
    tx, ty = F.grad(F.T); K["T8"] = _n95(gaussian_filter(np.hypot(tx, ty), 1.5))
    sp = np.hypot(F.U, F.V); vx, vy = F.grad(sp); K["V"] = _n95(gaussian_filter(np.hypot(vx, vy), 1.5))
    if t2m is not None:
        t = np.where(np.isfinite(t2m), t2m, np.nanmean(t2m))
        f = (F.la.shape[0] / t.shape[0], F.la.shape[1] / t.shape[1])
        t = zoom(t, f, order=1)[:F.la.shape[0], :F.la.shape[1]]
        t = gaussian_filter(t, 2.0); gx, gy = F.grad(t); K["T2"] = _n95(gaussian_filter(np.hypot(gx, gy), 1.5))
    else:
        K["T2"] = np.zeros_like(K["A"])
    return th, K

def staerke(F, K, gew, p, quer_km=80, ende_km=350, frei=(True, True)):
    pr = []
    for k in range(len(p)):
        nx, ny = _normale(p, k); rc0 = F.rc(*p[k])
        w = {key: F.probe(K[key], *rc0) for key in ("A", "T8", "T2", "V")}
        for key in ("W", "N", "S"):
            w[key] = max(F.probe(K[key], *F.rc(*_pkm(p[k], nx * o, ny * o))) for o in (-quer_km, -quer_km / 2, 0, quer_km / 2, quer_km))
        pr.append(sum(gew[g] * w[g] for g in gew))
    s = np.array(pr)
    s = np.convolve(np.pad(s, 6, mode="edge"), np.ones(13) / 13, mode="valid")          # fließend entlang der Linie
    s = np.clip((s - 0.25) / 0.5, 0.05, 1.0)
    # zu den Enden hin dünner
    d = np.concatenate([[0], np.cumsum([F.km(p[i - 1], p[i]) for i in range(1, len(p))])])
    big = 1e9
    rand = np.minimum(d if frei[0] else big, (d[-1] - d) if frei[1] else big)
    fak = np.clip(rand / ende_km, 0, 1) ** 0.8
    return list(np.maximum(0.06, s * (0.15 + 0.85 * fak)))

def verfahren8(F, kerne, gew, t2m, **kw):
    th, K = kriterien8(F, 5.5, t2m)
    alt = R7.kriterien
    R7.kriterien = lambda F_, s_: (th, K)          # gleiche Kriterien auch für Lage/Auswahl verwenden
    try:
        lin = R7.verfahren7(F, kerne, gew, **kw)
    finally:
        R7.kriterien = alt
    # Enden, die an eine andere Front anschließen (Okklusionspunkt, Verbindungen), nicht ausdünnen
    enden = [(i, e, (p[0] if e == 0 else p[-1])) for i, (a, p, _) in enumerate(lin) for e in (0, 1)]
    def frei(i, e, q):
        return not any(j != i and F.km(q, r) < 80 for j, _, r in enden) and \
               not any(j != i and min(F.km(q, x) for x in lin[j][1][::2]) < 60 for j in range(len(lin)))
    return [(a, p, staerke(F, K, gew, p, frei=(frei(i, 0, p[0]), frei(i, 1, p[-1])))) for i, (a, p, _) in enumerate(lin)]

def ausrichten8(F, lin, wseite, t2f=None, abstand_km=150.0):
    """Wie R6.ausrichten, aber die warme Seite aus gewichteten Unterschieden von ÄPT, T850 und T2m (je ±250 km)."""
    out = []
    for e in lin:
        a, p = e[0], e[1]
        zug, warm = 0.0, 0.0
        for k in range(0, len(p), 2):
            nx, ny = FD._normale(p, k)
            for s in (-1, 1):
                rr, cc = F.rc(*FD._pkm(p[k], s * nx * abstand_km, s * ny * abstand_km))
                zug += F.probe(F.U, rr, cc) * nx + F.probe(F.V, rr, cc) * ny
            L = F.rc(*FD._pkm(p[k], nx * 250, ny * 250)); R = F.rc(*FD._pkm(p[k], -nx * 250, -ny * 250))
            d = wseite.get("A", 0) * (F.probe(F.the_roh, *L) - F.probe(F.the_roh, *R)) / 5.0
            d += wseite.get("T8", 0) * (F.probe(F.T, *L) - F.probe(F.T, *R)) / 3.0
            if t2f is not None:
                d += wseite.get("T2", 0) * (F.probe(t2f, *L) - F.probe(t2f, *R)) / 3.0
            warm += d
        if a in ("kalt", "warm"):
            a = "kalt" if (zug >= 0) == (warm >= 0) else "warm"
        if zug < 0:
            p = p[::-1]
        out.append((a, p) + tuple(e[2:]))
    return out

def t2_feld(F, t2m):
    t = np.where(np.isfinite(t2m), t2m, np.nanmean(t2m))
    t = zoom(t, (F.la.shape[0] / t.shape[0], F.la.shape[1] / t.shape[1]), order=1)[:F.la.shape[0], :F.la.shape[1]]
    return gaussian_filter(t, 2.0)

def verfahren8b(F, kerne, gew, t2m, wseite, verb_km=600, verb_winkel=70, **kw):
    alt_aus, alt_verb = FD_R6().ausrichten, R7.kalt_warm_verbinden
    t2f = t2_feld(F, t2m)
    import fronten_runde6 as R6
    R6.ausrichten = lambda F_, lin: ausrichten8(F_, lin, wseite, t2f)
    R7.kalt_warm_verbinden = lambda F_, lin, gap: alt_verb(F_, lin, verb_km, verb_winkel)
    R7.NACH = lambda F_, lin: an_naechste_front(F_, lin, 350.0)
    try:
        return verfahren8(F, kerne, gew, t2m, **kw)
    finally:
        R6.ausrichten = alt_aus; R7.kalt_warm_verbinden = alt_verb; R7.NACH = None

def FD_R6():
    import fronten_runde6 as R6
    return R6

def an_naechste_front(F, lin, max_km=350.0):
    """Freie Front-Enden, die nahe an einer anderen Front enden, glatt an deren nächsten Punkt heranführen
    (Frontenwelle: Warmfront setzt an der Kaltfront an)."""
    lin = [list(x) for x in lin]
    for i in range(len(lin)):
        a, p = lin[i][0], lin[i][1]
        if a != "warm": continue                 # nur Warmfronten setzen an einer Kaltfront an (Welle)
        tps = [x[1][-1] for x in lin if x[0] == "okkl"]
        for am_ende in (True, False):
            e = p[-1] if am_ende else p[0]
            best = None
            for j in range(len(lin)):
                if j == i or lin[j][0] != "kalt": continue
                q = lin[j][1]
                if min(F.km(e, q[0]), F.km(e, q[-1])) < 60 or min(F.km(x, y) for x in p[::4] for y in (q[0], q[-1])) < 60:
                    continue    # schon verbunden
                k = min(range(len(q)), key=lambda k: F.km(e, q[k]))
                d = F.km(e, q[k])
                # nur, wenn die Front ohnehin ungefähr dorthin zeigt (kein Haken)
                r_end = FD.richtung_ende(F, p, am_ende)
                r_ziel = math.degrees(math.atan2(q[k][1] - e[1], (q[k][0] - e[0]) * math.cos(math.radians(e[1]))))
                if abs((r_end - r_ziel + 180) % 360 - 180) > 75:
                    continue
                if any(F.km(q[k], t) < 500 for t in tps):
                    continue                     # nicht in der Nähe eines Okklusionspunkts
                if d < max_km and (best is None or d < best[0]):
                    best = (d, q[k])
            if best and best[0] > 30:
                p = __import__("fronten_runde6")._bezier_an(F, p, best[1], am_ende, anker_km=180)
        lin[i][1] = p
    return [tuple(x) for x in lin]

def ausrichten_adv(F, lin, wadv, t2f=None, band_km=150.0):
    """Typ aus der Temperaturadvektion im Frontband (gewichtet aus ÄPT, T850, T2m): Kaltluftadvektion -> Kaltfront,
    Warmluftadvektion -> Warmfront. Symbole immer in Zugrichtung (Querwind)."""
    felder = {"A": F.the_roh, "T8": F.T}
    if t2f is not None: felder["T2"] = t2f
    adv = np.zeros_like(F.T)
    for k, w in wadv.items():
        if k not in felder or not w: continue
        f = gaussian_filter(felder[k], 2.0)
        gx, gy = F.grad(f)
        a = -(F.U * gx + F.V * gy) * 3600.0                       # K je Stunde
        adv += w * a / max(float(np.percentile(np.abs(a), 90)), 1e-9)
    out = []
    for e in lin:
        a, p = e[0], e[1]
        zug, av = 0.0, 0.0
        for k in range(0, len(p), 2):
            nx, ny = FD._normale(p, k)
            for s in (-1, -0.5, 0, 0.5, 1):
                rr, cc = F.rc(*FD._pkm(p[k], s * nx * band_km, s * ny * band_km))
                zug += F.probe(F.U, rr, cc) * nx + F.probe(F.V, rr, cc) * ny
                av += F.probe(adv, rr, cc)
        if a in ("kalt", "warm"):
            a = "kalt" if av < 0 else "warm"
        if zug < 0:
            p = p[::-1]
        out.append((a, p) + tuple(e[2:]))
    return out

def stoesse_kappen(F, lin, nah_km=130.0, kappen_km=220.0, min_km=300.0):
    """Keine T-Stöße: Ein freies Ende, das auf das Innere einer anderen Front trifft (nicht deren Ende, nicht der
    Okklusionspunkt), wird um 220 km zurückgenommen (z. B. Warmfront, die in der Biskaya auf die Kaltfront stößt)."""
    lin = [list(x) for x in lin]
    for i in range(len(lin)):
        a, p = lin[i][0], lin[i][1]
        if a == "okkl": continue
        for am_ende in (True, False):
            e = p[-1] if am_ende else p[0]
            stoss = False
            okk_nah = any(lin[j][0] == "okkl" and min(F.km(e, x) for x in lin[j][1]) < 150 for j in range(len(lin)))
            for j in ([] if okk_nah else range(len(lin))):            # Anschluss am Okklusionspunkt ist gewollt
                if j == i: continue
                q = lin[j][1]
                if min(F.km(e, q[0]), F.km(e, q[-1])) < 90:      # Ende an Ende: gewollte Verbindung
                    continue
                if min(F.km(e, x) for x in q) < nah_km:
                    stoss = True; break
            if stoss:
                d = 0.0; q = p if am_ende else p[::-1]
                while len(q) > 2 and d < kappen_km:
                    d += F.km(q[-1], q[-2]); q = q[:-1]
                p = q if am_ende else q[::-1]
        lin[i][1] = p
    return [tuple(x) for x in lin if laenge(F, x[1]) >= min_km or x[0] == "okkl"]

def verfahren8c(F, kerne, gew, t2m, wadv, verb_km=600, verb_winkel=70, tief_sperre_km=700, **kw):
    import fronten_runde6 as R6
    t2f = t2_feld(F, t2m)
    tiefs = [k for k in kerne if k.get("t") == "T" and k["hpa"] <= 1000]
    alt_aus, alt_verb = R6.ausrichten, R7.kalt_warm_verbinden
    def verb(F_, lin, gap):
        # keine Kalt-Warm-Verbindungen in der Nähe tiefer Tiefs (dort gilt nur Okklusion + 1 Kalt + 1 Warm)
        frei = [x for x in lin if all(min(F_.km(x[1][0], (t["lon"], t["lat"])), F_.km(x[1][-1], (t["lon"], t["lat"]))) > tief_sperre_km for t in tiefs)]
        rest = [x for x in lin if x not in frei]
        return alt_verb(F_, frei, verb_km, verb_winkel) + rest
    R6.ausrichten = lambda F_, lin: ausrichten_adv(F_, lin, wadv, t2f)
    R7.kalt_warm_verbinden = verb
    R7.NACH = lambda F_, lin: enden_verbinden(F_, stoesse_kappen(F_, lin), tiefs=tiefs)
    try:
        return verfahren8(F, kerne, gew, t2m, **kw)
    finally:
        R6.ausrichten = alt_aus; R7.kalt_warm_verbinden = alt_verb; R7.NACH = None

def enden_verbinden(F, lin, max_km=420.0, max_winkel=60.0, tiefs=()):
    """Freie Enden einer Kalt- und einer Warmfront, die aufeinander zeigen, mit einem glatten Bogen verbinden."""
    import fronten_runde6 as R6
    lin = [list(x) for x in lin]
    def zeigt(p, am_ende, ziel):
        e = p[-1] if am_ende else p[0]
        r = FD.richtung_ende(F, p, am_ende)
        rz = math.degrees(math.atan2(ziel[1] - e[1], (ziel[0] - e[0]) * math.cos(math.radians(e[1]))))
        return abs((r - rz + 180) % 360 - 180) <= max_winkel
    fertig = set()
    for i in range(len(lin)):
        for j in range(len(lin)):
            if i == j or (i, j) in fertig or {lin[i][0], lin[j][0]} != {"kalt", "warm"}: continue
            for ea in (True, False):
                for eb in (True, False):
                    A, Bq = lin[i][1], lin[j][1]
                    pa, pb = (A[-1] if ea else A[0]), (Bq[-1] if eb else Bq[0])
                    d = F.km(pa, pb)
                    if 40 < d <= max_km and zeigt(A, ea, pb) and zeigt(Bq, eb, pa) and \
                            all(F.km(pa, (t["lon"], t["lat"])) > 700 for t in tiefs):
                        lin[i][1] = R6._bezier_an(F, A, pb, am_ende=ea, anker_km=150)
                        fertig.add((i, j)); fertig.add((j, i))
    return [tuple(x) for x in lin]

def _adv_feld(F, wadv, t2f):
    felder = {"A": F.the_roh, "T8": F.T, "T2": t2f}
    adv = np.zeros_like(F.T)
    for k, w in wadv.items():
        if not w: continue
        gx, gy = F.grad(gaussian_filter(felder[k], 2.0))
        a = -(F.U * gx + F.V * gy) * 3600.0
        adv += w * a / max(float(np.percentile(np.abs(a), 90)), 1e-9)
    return adv

ZUG_KALTE_SEITE = True
ZUG_MIX = 1.0
TIEFS = []
TIEF_KM = 700.0

def ausrichten_hyb(F, lin, wadv, wseite, t2f, m_adv, m_seite, band_km=150.0):
    """Typ aus Mischung: m_adv x Temperaturadvektion + m_seite x Seitenregel (zieht die Front zur wärmeren Seite -> kalt).
    Symbole in Zugrichtung."""
    adv = _adv_feld(F, wadv, t2f)
    out = []
    for e in lin:
        a, p = e[0], e[1]
        zug, av, warm, n = 0.0, 0.0, 0.0, 0
        for k in range(0, len(p), 2):
            nx, ny = FD._normale(p, k)
            for s in (-1, -0.5, 0, 0.5, 1):
                rr, cc = F.rc(*FD._pkm(p[k], s * nx * band_km, s * ny * band_km))
                zug += F.probe(F.U, rr, cc) * nx + F.probe(F.V, rr, cc) * ny
                av += F.probe(adv, rr, cc)
            L = F.rc(*FD._pkm(p[k], nx * 250, ny * 250)); R = F.rc(*FD._pkm(p[k], -nx * 250, -ny * 250))
            d = wseite.get("A", 0) * (F.probe(F.the_roh, *L) - F.probe(F.the_roh, *R)) / 5.0
            d += wseite.get("T8", 0) * (F.probe(F.T, *L) - F.probe(F.T, *R)) / 3.0
            d += wseite.get("T2", 0) * (F.probe(t2f, *L) - F.probe(t2f, *R)) / 3.0
            warm += d; n += 1
        if ZUG_KALTE_SEITE:
            # Zug = Querwind auf der kalten Seite (100–300 km): die Front bewegt sich mit der Kaltluft
            zug_band = zug / 5.0; zug = 0.0
            for k in range(0, len(p), 2):
                nx, ny = FD._normale(p, k)
                s_k = -1.0 if warm >= 0 else 1.0           # warm>=0: links wärmer -> kalte Seite rechts
                for o in (100, 200, 300):
                    rr, cc = F.rc(*FD._pkm(p[k], s_k * nx * o, s_k * ny * o))
                    zug += F.probe(F.U, rr, cc) * nx + F.probe(F.V, rr, cc) * ny
            nah_tief = any(min(F.km(q, (t["lon"], t["lat"])) for q in p[::3]) < TIEF_KM for t in TIEFS)
            zm = 0.0 if nah_tief else ZUG_MIX
            zug = zm * zug / 3.0 + (1 - zm) * zug_band
        c_adv = float(np.clip(-av / (5 * n), -1, 1))
        c_seite = float(np.clip(np.sign(zug) * warm / n, -1, 1))
        kalt_wert = m_adv * c_adv + m_seite * c_seite
        if a in ("kalt", "warm"):
            a = "kalt" if kalt_wert > 0 else "warm"
        if zug < 0:
            p = p[::-1]
        out.append((a, p) + tuple(e[2:]) if len(e) > 2 else (a, p))
    return out

def _umdrehen(e):
    return (e[0], e[1][::-1]) + ((list(e[2])[::-1],) if len(e) > 2 else ())

def tripel_typen(F, lin, km_=120.0):
    """Am Okklusionspunkt höchstens eine Kalt- und eine Warmfront: setzen zwei gleiche an, wird die schwächer
    begründete umgetypt (die mit dem geringeren Abstand der warmen Seite)."""
    lin = list(lin)
    for o in [x for x in lin if x[0] == "okkl"]:
        tp = o[1][-1] if True else None
        tps = (o[1][0], o[1][-1])
        idx = [i for i, x in enumerate(lin) if x[0] in ("kalt", "warm") and
               min(F.km(q, t) for q in (x[1][0], x[1][-1]) for t in tps) < km_]
        if len(idx) == 2 and lin[idx[0]][0] == lin[idx[1]][0]:
            # Kaltfront ist die, die stärker zur wärmeren ÄPT-Seite zieht
            def kaltgrad(e):
                p = e[1]; s = 0.0
                for k in range(0, len(p), 2):
                    nx, ny = FD._normale(p, k)
                    L = F.rc(*FD._pkm(p[k], nx * 250, ny * 250)); R = F.rc(*FD._pkm(p[k], -nx * 250, -ny * 250))
                    s += F.probe(F.the_roh, *L) - F.probe(F.the_roh, *R)   # Symbole links: links wärmer -> kalt
                return s / max(1, len(p) // 2)
            i, j = idx
            ki, kj = kaltgrad(lin[i]), kaltgrad(lin[j])
            ic, iw = (i, j) if ki >= kj else (j, i)
            lin[ic] = ("kalt",) + tuple(lin[ic][1:]); lin[iw] = ("warm",) + tuple(lin[iw][1:])
    return lin

def seitenwechsel(F, lin, km_=120.0):
    """Wo eine Kalt- und eine Warmfront Ende an Ende zusammenstoßen (Welle, Okklusionspunkt), müssen die Symbole
    die Seite wechseln. Ist das nicht so, wird die Front gedreht, die der ÄPT-Regel widerspricht
    (Kaltfront-Zacken zur wärmeren, Warmfront-Halbkreise zur kälteren Seite)."""
    lin = list(lin)
    def links_waermer(p, vom_ende):
        q = p[::-1][:12][::-1] if vom_ende else p[:12]
        s = 0.0
        for k in range(len(q)):
            nx, ny = FD._normale(q, k)
            L = F.rc(*FD._pkm(q[k], nx * 250, ny * 250)); R = F.rc(*FD._pkm(q[k], -nx * 250, -ny * 250))
            s += F.probe(F.the_roh, *L) - F.probe(F.the_roh, *R)
        return s
    for i in range(len(lin)):
        for j in range(len(lin)):
            if i >= j or {lin[i][0], lin[j][0]} != {"kalt", "warm"}: continue
            A, B = lin[i][1], lin[j][1]
            best = min(((F.km(a, b), ea, eb) for ea, a in ((True, A[-1]), (False, A[0]))
                        for eb, b in ((True, B[-1]), (False, B[0]))), key=lambda t: t[0])
            if best[0] > km_: continue
            _, ea, eb = best
            # Laufrichtung A -> Verknüpfung -> B; Symbole links der gespeicherten Richtung
            sa = +1 if ea else -1            # A endet an der Verknüpfung -> Symbole links in Laufrichtung
            sb = +1 if not eb else -1        # B beginnt an der Verknüpfung -> links
            if sa != sb: continue            # Seiten wechseln schon
            # wer verletzt die ÄPT-Regel?
            def verletzt(e, vom_ende):
                lw = links_waermer(e[1], vom_ende)
                return lw < 0 if e[0] == "kalt" else lw > 0        # Symbole links: kalt braucht links wärmer
            vi, vj = verletzt(lin[i], ea), verletzt(lin[j], eb)
            k = i if (vi and not vj) else j if (vj and not vi) else (i if laenge(F, A) < laenge(F, B) else j)
            lin[k] = _umdrehen(lin[k])
    return lin

def verfahren8d(F, kerne, gew, t2m, wadv, wseite, m_adv, m_seite, verb_km=600, verb_winkel=70, tief_sperre_km=700, **kw):
    import fronten_runde6 as R6
    t2f = t2_feld(F, t2m)
    tiefs = [k for k in kerne if k.get("t") == "T" and k["hpa"] <= 1000]
    global TIEFS; TIEFS = tiefs
    alt_aus, alt_verb = R6.ausrichten, R7.kalt_warm_verbinden
    def verb(F_, lin, gap):
        frei = [x for x in lin if all(min(F_.km(x[1][0], (t["lon"], t["lat"])), F_.km(x[1][-1], (t["lon"], t["lat"]))) > tief_sperre_km for t in tiefs)]
        rest = [x for x in lin if x not in frei]
        return alt_verb(F_, frei, verb_km, verb_winkel) + rest
    R6.ausrichten = lambda F_, lin: ausrichten_hyb(F_, lin, wadv, wseite, t2f, m_adv, m_seite)
    R7.kalt_warm_verbinden = verb
    R7.NACH = lambda F_, lin: enden_verbinden(F_, stoesse_kappen(F_, lin), tiefs=tiefs)
    try:
        lin = verfahren8(F, kerne, gew, t2m, **kw)
    finally:
        R6.ausrichten = alt_aus; R7.kalt_warm_verbinden = alt_verb; R7.NACH = None
    return warmsektor_regel(F, seitenwechsel(F, tripel_typen(F, lin)))

# ---------------- Runde K4: Regeln aus der Rückmeldung zu K3.1 ----------------
def _rand(q):
    return q[0] <= -23.0 or q[0] >= 44.5 or q[1] <= 30.0 or q[1] >= 70.0

def naeherung_kappen(F, lin, km_=170.0, ende_km=200.0):
    """Warmfront, die im Inneren bis auf < 170 km an eine andere Front herankommt (nicht Ende an Ende):
    an der engsten Stelle abschneiden; Reststücke ohne Niederschlag fallen weg."""
    out = []
    for e in lin:
        a, p = e[0], e[1]
        if a != "warm": out.append(e); continue
        d0 = np.concatenate([[0], np.cumsum([F.km(p[i - 1], p[i]) for i in range(1, len(p))])])
        best = None
        for j, f in enumerate(lin):
            if f is e: continue
            q = f[1]
            dq = np.concatenate([[0], np.cumsum([F.km(q[i - 1], q[i]) for i in range(1, len(q))])])
            qi = [q[i] for i in range(len(q)) if ende_km < dq[i] < dq[-1] - ende_km]
            if not qi: continue
            for k in range(len(p)):
                if d0[k] < ende_km or d0[k] > d0[-1] - ende_km: continue
                d = min(F.km(p[k], x) for x in qi[::2])
                if d < km_ and (best is None or d < best[0]): best = (d, k)
        if best is None: out.append(e); continue
        k = best[1]
        for teil in (p[:k + 1], p[k:]):
            if laenge(F, teil) < 300: continue
            nied = np.mean([F.probe(F.R, *F.rc(*q)) > 0.1 for q in teil])
            if nied < 0.1 and laenge(F, teil) < 0.5 * laenge(F, p): continue
            out.append((a, teil))
    return out

def warm_an_tripel(F, lin, km_=300.0):
    """Je Okklusionspunkt wird höchstens eine Warm- und eine Kaltfront genau an ihn herangeführt: jeweils die, deren
    Ende am nächsten liegt. Nie quer durch den Tiefkern (Anfang der Okklusion)."""
    import fronten_runde6 as R6
    okk = [x[1] for x in lin if x[0] == "okkl"]
    out = [[x[0], list(x[1])] for x in lin]
    for o in okk:
        tp, kern = o[-1], o[0]
        for typ in ("warm", "kalt"):
            kand = []
            for i, x in enumerate(out):
                if x[0] != typ: continue
                for am_ende in (False, True):
                    d = F.km(x[1][-1] if am_ende else x[1][0], tp)
                    if d < km_: kand.append((d, i, am_ende))
            if not kand: continue
            d, i, am_ende = min(kand)
            if d <= 5: continue
            neu = R6._bezier_an(F, out[i][1], tp, am_ende=am_ende, anker_km=200)
            if min(F.km(q, kern) for q in neu[::2]) < 120: continue     # nicht durch den Tiefkern
            out[i][1] = neu
    return [tuple(x) for x in out]

A_LUECKE = 0.35
VERL_TIEFS = []
VERL_TYPEN = ("warm",)
LUECKE_KM = 400.0
MAX_DREH = 70.0

def verlaengern(F, lin, K, schritt=30.0, max_km=1500.0, p_max=1022.0):
    """Freie Enden weiterführen, solange dort ein Niederschlagsband liegt (±60 km), die Luftmassengrenze (ÄPT-Gradient)
    erkennbar ist und der Druck unter 1022 hPa bleibt."""
    Rs = gaussian_filter(F.R, 1.5); Ps = gaussian_filter(F.P, 2.0)
    lin = [list(x[:2]) for x in lin]
    for i in range(len(lin)):
        a = lin[i][0]
        if a not in VERL_TYPEN: continue
        for am_ende in (True, False):
            p = lin[i][1]; e = p[-1] if am_ende else p[0]
            if _rand(e): continue
            if any(j != i and min(F.km(e, lin[j][1][0]), F.km(e, lin[j][1][-1])) < 120 for j in range(len(lin))): continue
            if max(F.probe(Rs, *F.rc(*FD._pkm(e, dx, dy))) for dx in (-60, 0, 60) for dy in (-60, 0, 60)) < 0.1:
                continue                                    # nur Enden, die im Niederschlag liegen, werden weitergeführt
            r = math.radians(FD.richtung_ende(F, p, am_ende)); r0 = r; neu = []; gesamt = 0.0; luecke = 0.0
            while gesamt < max_km:
                best = None
                for dg in range(-10, 11, 5):
                    rr = r + math.radians(dg)
                    if abs((math.degrees(rr - r0) + 180) % 360 - 180) > MAX_DREH: continue     # keine Schleifen
                    if neu and min(F.km(FD._pkm(e, schritt * math.cos(rr), schritt * math.sin(rr)), x) for x in neu[:-2] + (p[-6:] if am_ende else p[:6])) < schritt * 0.8: continue
                    q = FD._pkm(e, schritt * math.cos(rr), schritt * math.sin(rr))
                    if _rand(q): continue
                    nx, ny = -math.sin(rr), math.cos(rr)
                    nied = max(F.probe(Rs, *F.rc(*FD._pkm(q, nx * o, ny * o))) for o in (-60, -30, 0, 30, 60))
                    s = F.probe(K["A"], *F.rc(*q)) + 0.3 * min(nied, 1.0)
                    a_q = F.probe(K["A"], *F.rc(*q))
                    ok = F.probe(Ps, *F.rc(*q)) < p_max and ((nied > 0.1 and a_q > 0.15) or a_q > A_LUECKE)
                    if ok and (best is None or s > best[0]):
                        best = (s, q, rr, nied > 0.1)
                if best is None: break
                luecke = 0.0 if best[3] else luecke + schritt
                if luecke > LUECKE_KM: break
                if any(j != i and min(F.km(best[1], x) for x in lin[j][1][::2]) < 120 for j in range(len(lin))): break
                if any(F.km(best[1], (t["lon"], t["lat"])) < 450 for t in VERL_TIEFS): break   # nicht in fremde Tiefkerne
                e, r = best[1], best[2]; neu.append(e); gesamt += schritt
            if len(neu) >= 4:
                lin[i][1] = (p + neu) if am_ende else (neu[::-1] + p)
    return [tuple(x) for x in lin]

def tief_anschluss(F, lin, kerne, max_km=1300.0, winkel=70.0):
    """Tiefs mit Niederschlag, an denen noch keine Front endet: die nächste freie Kaltfront, die ungefähr darauf zeigt,
    wird bis ins Zentrum geführt."""
    import fronten_runde6 as R6
    lin = [list(x[:2]) for x in lin]
    for t in kerne:
        if t.get("t") != "T" or t["hpa"] <= 1000: continue      # tiefe Tiefs haben ihre eigene Okklusionslogik
        c = (t["lon"], t["lat"])
        if any(min(F.km(c, x[1][0]), F.km(c, x[1][-1])) < 300 for x in lin): continue
        rr, cc = F.rc(*c)
        if max(F.probe(F.R, *F.rc(*FD._pkm(c, dx, dy))) for dx in (-200, 0, 200) for dy in (-200, 0, 200)) < 0.1: continue
        best = None
        for i, x in enumerate(lin):
            if x[0] != "kalt": continue
            for am_ende in (True, False):
                e = x[1][-1] if am_ende else x[1][0]
                if _rand(e): continue
                d = F.km(e, c)
                if d > max_km: continue
                r_e = FD.richtung_ende(F, x[1], am_ende)
                r_z = math.degrees(math.atan2(c[1] - e[1], (c[0] - e[0]) * math.cos(math.radians(e[1]))))
                if abs((r_e - r_z + 180) % 360 - 180) <= winkel and (best is None or d < best[0]):
                    best = (d, i, am_ende)
        if best:
            _, i, am_ende = best
            lin[i][1] = R6._bezier_an(F, lin[i][1], c, am_ende=am_ende, anker_km=350)
    return [tuple(x) for x in lin]

def okklusion_durch_tief(F, lin, km_=150.0):
    """Eine Front, die mitten durch einen (auch schwachen) geschlossenen Tiefkern läuft, ist eine Okklusion."""
    from scipy.ndimage import minimum_filter
    P = gaussian_filter(F.P, 2.0); mn = np.argwhere(P == minimum_filter(P, size=25))
    kerne = []
    for r, c in mn:
        if 2 < r < P.shape[0] - 3 and 2 < c < P.shape[1] - 3:
            lo = float(F.lo[r, c] if F.lo.ndim == 2 else F.lo[c]); la = float(F.la[r, c] if F.la.ndim == 2 else F.la[r])
            kerne.append((lo, la))
    okk_pkt = [q for f in lin if f[0] == "okkl" for q in f[1][::2]]
    kerne = [k for k in kerne if not okk_pkt or min(F.km(k, q) for q in okk_pkt) > 400]
    out = []
    for e in lin:
        a, p = e[0], e[1]
        if a in ("warm", "kalt"):
            d0 = np.concatenate([[0], np.cumsum([F.km(p[i - 1], p[i]) for i in range(1, len(p))])])
            innen = [p[k] for k in range(len(p)) if 200 < d0[k] < d0[-1] - 200]
            if innen and any(min(F.km(k, q) for q in innen) < km_ for k in kerne):
                a = "okkl"
        out.append((a,) + tuple(e[1:]))
    return out

def staerke_neu(F, lin, gew, t2m):
    th, K = kriterien8(F, 5.5, t2m)
    enden = [(i, (p[0] if e == 0 else p[-1])) for i, (a, p, *_) in enumerate(lin) for e in (0, 1)]
    def frei(i, q):
        return not any(j != i and F.km(q, r) < 80 for j, r in enden) and \
               not any(j != i and min(F.km(q, x) for x in lin[j][1][::2]) < 60 for j in range(len(lin)))
    return [(a, p, staerke(F, K, gew, p, frei=(frei(i, p[0]), frei(i, p[-1])))) for i, (a, p, *_) in enumerate(lin)]

def verfahren8e(F, kerne, gew, t2m, wadv, wseite, m_adv, m_seite, regeln=("kappen", "tripel", "verl", "tief", "okkl"), **kw):
    alt_okkl = R7.okkl_am_tief
    if TP_WAERME: R7.okkl_am_tief = okkl_am_tief_waerme2
    _okkl_basis = R7.okkl_am_tief
    R7.okkl_am_tief = lambda F_, lin_, tiefs_, **kw_: _okkl_basis(F_, lin_, tiefs_ein_system(tiefs_), **kw_)
    try:
        lin = verfahren8d(F, kerne, gew, t2m, wadv, wseite, m_adv, m_seite, **kw)
    finally:
        R7.okkl_am_tief = alt_okkl
    th, K = kriterien8(F, 5.5, t2m)
    if TROG_GEW > 0:
        lin = trog_verschieben(F, lin, [k for k in kerne if k.get("t") == "T" and k["hpa"] <= 1000], TROG_GEW)
        lin = warm_an_tripel(F, lin)
    lin = warm_durch_knicke(F, lin, kerne, WARM_KNICK_GEW)
    if "kappen" in regeln: lin = naeherung_kappen(F, lin)
    if "tripel" in regeln: lin = warm_an_tripel(F, lin)
    global VERL_TIEFS; VERL_TIEFS = [k for k in kerne if k.get("t") == "T"]
    if "verl" in regeln: lin = verlaengern(F, lin, K)
    if "tief" in regeln: lin = tief_anschluss(F, lin, kerne)
    if "okkl" in regeln: lin = okklusion_durch_tief(F, lin)
    lin = [x for x in lin if laenge(F, x[1]) >= 250 or x[0] == "okkl"]
    if OKKL_GRAD_GEW > 0:
        lin = okkl_in_gradientarm(F, [(x[0], x[1]) for x in lin], OKKL_GRAD_GEW)
    lin = tp_verlegen(F, lin, TP_KRIT)
    lin = [(a, glaetten(F, p) if a == "okkl" else p) + tuple(r) for a, p, *r in lin]   # Okklusionen ohne harte Knicke
    lin = kaltfront_eindrehen(F, lin)
    lin = endbereinigung(F, lin)
    lin = staerke_neu(F, lin, gew, t2m)
    return warmsektor_regel(F, seitenwechsel(F, tripel_typen(F, lin)))

def warmsektor_regel(F, lin, km_=300.0, ende_km=150.0):
    """Liegt eine freie Warmfront vor einer Kaltfront (auf deren Symbolseite, < 300 km), ist die Luft dazwischen
    Warmsektor: die Halbkreise der Warmfront zeigen von der Kaltfront weg."""
    out = list(lin)
    for i, e in enumerate(lin):
        if e[0] != "warm": continue
        p = e[1]
        if any(j != i and min(F.km(q, r) for q in (p[0], p[-1]) for r in (f[1][0], f[1][-1])) < ende_km
               for j, f in enumerate(lin) if f[0] == "kalt"):
            continue                                   # an eine Kaltfront angeschlossen: Seitenwechsel-Regel gilt
        best = None
        for f in lin:
            if f[0] != "kalt": continue
            for k in range(0, len(p), 2):
                for m in range(0, len(f[1]), 2):
                    d = F.km(p[k], f[1][m])
                    if d < km_ and (best is None or d < best[0]): best = (d, k, f[1], m)
        if not best: continue
        _, k, q, m = best
        m = min(max(m, 1), len(q) - 2)
        # liegt die Warmfront auf der Symbolseite (links) der Kaltfront?
        qx, qy = (q[m + 1][0] - q[m - 1][0]) * math.cos(math.radians(q[m][1])), q[m + 1][1] - q[m - 1][1]
        wx, wy = (p[k][0] - q[m][0]) * math.cos(math.radians(q[m][1])), p[k][1] - q[m][1]
        if qx * wy - qy * wx <= 0: continue            # Warmfront liegt hinter der Kaltfront
        # Halbkreise (links der Warmfront) dürfen nicht zur Kaltfront zeigen
        k2 = min(max(k, 1), len(p) - 2)
        px, py = (p[k2 + 1][0] - p[k2 - 1][0]) * math.cos(math.radians(p[k2][1])), p[k2 + 1][1] - p[k2 - 1][1]
        cx, cy = (q[m][0] - p[k][0]) * math.cos(math.radians(p[k][1])), q[m][1] - p[k][1]
        if px * cy - py * cx > 0:
            out[i] = _umdrehen(e)
    return out

def glaetten(F, p, sigma_km=90.0, schritt_km=20.0):
    """Linie entlang der Bogenlänge gleichmäßig neu abtasten und mit Gauß (sigma ~90 km) glätten; Endpunkte bleiben fest."""
    P = np.array(p, float)
    d = np.concatenate([[0], np.cumsum([F.km(p[i - 1], p[i]) for i in range(1, len(p))])])
    if d[-1] < 3 * schritt_km: return p
    s = np.linspace(0, d[-1], max(4, int(d[-1] / schritt_km) + 1))
    x = np.interp(s, d, P[:, 0]); y = np.interp(s, d, P[:, 1])
    from scipy.ndimage import gaussian_filter1d
    sg = sigma_km / (s[1] - s[0])
    # Ränder spiegeln, damit die Enden nicht wandern
    xs = gaussian_filter1d(x, sg, mode="nearest"); ys = gaussian_filter1d(y, sg, mode="nearest")
    w = np.clip(np.minimum(s, s[-1] - s) / (2 * sigma_km), 0, 1)        # zu den Enden hin auf Original zurück
    xs = w * xs + (1 - w) * x; ys = w * ys + (1 - w) * y
    return [(float(a), float(b)) for a, b in zip(xs, ys)]

# ---------------- K4.4: Isobarenknick (Trog) und Okklusionspunkt an der Spitze des Warmsektors ----------------
TROG_GEW = 0.0
WARM_TROG_GEW = 0.0
TP_WAERME = False

def trog_feld(F, tiefs, radius_km=1000.0):
    L = np.clip(gaussian_filter(F.LAP, 1.5), 0, None)
    L = np.clip(L / max(float(np.percentile(L, 95)), 1e-9), 0, 1)
    lo = F.lo if F.lo.ndim == 2 else np.meshgrid(F.lo, F.la)[0]
    la = F.la if F.la.ndim == 2 else np.meshgrid(F.lo, F.la)[1]
    w = np.zeros_like(L)
    for t in tiefs:
        d = 6371 * np.radians(np.hypot((lo - t["lon"]) * np.cos(np.radians(t["lat"])), la - t["lat"]))
        w = np.maximum(w, np.clip(1.3 - d / radius_km, 0, 1))
    return L * w, w

def trog_verschieben(F, lin, tiefs, g, quer_km=150.0):
    """Nahe tiefer Tiefs jeden Frontpunkt quer zur Linie dorthin schieben, wo (1-g)*ÄPT-Drängung + g*Trog am größten ist."""
    if g <= 0: return lin
    L, w = trog_feld(F, tiefs)
    G = F._Gn
    from scipy.ndimage import gaussian_filter1d
    out = []
    for e in lin:
        a, p = e[0], list(e[1])
        if a not in ("kalt", "warm") or len(p) < 5: out.append(e); continue
        tps = [f[1][-1] for f in lin if f[0] == "okkl"]
        if not any(min(F.km(p[0], t), F.km(p[-1], t)) < 300 for t in tps): out.append(e); continue   # nur Fronten am Okklusionspunkt
        off = np.zeros(len(p))
        tp_nah = min(tps, key=lambda t: min(F.km(p[0], t), F.km(p[-1], t)))
        for k in range(len(p)):
            wk = F.probe(w, *F.rc(*p[k]))
            if wk <= 0.01: continue
            nx, ny = FD._normale(p, k)
            best, bo = -1, 0.0
            gk, qk = g, quer_km
            if a == "warm" and WARM_TROG_GEW > g:        # Warmfront zum Tief hin: Isobarenkrümmung vor ÄPT
                nah = float(np.clip(1 - F.km(p[k], tp_nah) / 800.0, 0, 1))
                gk = g + (WARM_TROG_GEW - g) * nah; qk = quer_km + 80 * nah
            for o in np.arange(-qk, qk + 1, 15):
                q = FD._pkm(p[k], nx * o, ny * o)
                s = (1 - gk) * F.probe(G, *F.rc(*q)) + gk * F.probe(L, *F.rc(*q)) - 0.0015 * abs(o)
                if s > best: best, bo = s, o
            off[k] = bo * min(1.0, wk)
        off = gaussian_filter1d(off, 3, mode="nearest")
        neu = []
        for k in range(len(p)):
            nx, ny = FD._normale(p, k); neu.append(FD._pkm(p[k], nx * off[k], ny * off[k]))
        out.append((a, neu) + tuple(e[2:]))
    return out

def okkl_am_tief_waerme(F, lin, tiefs, okkl_km=450.0, nah_km=250.0, rest_min=1e9, abzug_k=4.0):
    """Wie R7.okkl_am_tief, aber der Okklusionspunkt liegt dort, wo die Luft auf der warmen Seite (200 km quer)
    erstmals Warmsektor-Werte erreicht (ÄPT des Warmsektors minus 4 K) – also an der Spitze des Warmsektors."""
    th = gaussian_filter(F.the_roh, 2.0)
    out = [list(x) for x in lin if x[0] != "okkl"]
    neu = []
    for t in sorted([t for t in tiefs if t["hpa"] <= 1000], key=lambda t: t["hpa"]):
        T = (t["lon"], t["lat"])
        kand = [(i, min(range(len(p)), key=lambda k: F.km(p[k], T))) for i, (a, p) in enumerate(out) if a in ("kalt", "warm")]
        kand = [(i, k) for i, k in kand if F.km(out[i][1][k], T) < nah_km]
        if not kand: continue
        i, k = max(kand, key=lambda x: laenge(F, out[x[0]][1]))
        a, p = out[i]
        A, Bp = p[:k + 1][::-1], p[k:]
        haupt, neben = (A, Bp) if laenge(F, A) >= laenge(F, Bp) else (Bp, A)
        def warmseite(j):
            nx, ny = FD._normale(haupt, j)
            return max(F.probe(th, *F.rc(*FD._pkm(haupt[j], s * nx * 200, s * ny * 200))) for s in (-1, 1))
        ws = [warmseite(j) for j in range(len(haupt)) if 300 < F.km(haupt[j], T) < 1200]
        if not ws: continue
        ziel = float(max(ws)) - abzug_k                      # Warmsektor-Kern minus 4 K
        j = 0
        while j < len(haupt) - 1 and (warmseite(j) < ziel or F.km(haupt[j], T) < 250) and F.km(haupt[j], T) < 700:
            j += 1
        if j < 3 or len(haupt) - j < 4: continue
        out[i] = [a, haupt[j:]]
        if laenge(F, neben) >= rest_min:
            q = [x for x in neben if F.km(x, T) > 250]
            if len(q) > 3: out.append([a, q])
        neu.append(("okkl", [T] + haupt[1:j + 1]))
    return [(a, p) for a, p in out] + neu

KF_DREH = 20.0

def kaltfront_eindrehen(F, lin, winkel=None, anteil=0.4):
    """Freie polwärtige Enden von Kaltfronten drehen leicht nach links (zyklonal) ein: das polwärtige Drittel wird
    zunehmend gegen den Uhrzeigersinn gedreht, am Ende um bis zu 20°."""
    winkel = KF_DREH if winkel is None else winkel
    if winkel <= 0: return lin
    out = list(lin)
    for i, e in enumerate(lin):
        if e[0] != "kalt": continue
        p = list(e[1]); umgedreht = p[0][1] > p[-1][1]
        q = p[::-1] if umgedreht else p                      # polwärtiges Ende zuletzt
        end = q[-1]
        if any(j != i and min(F.km(end, x) for x in f[1][::2]) < 150 for j, f in enumerate(lin)): continue
        d = np.concatenate([[0], np.cumsum([F.km(q[k - 1], q[k]) for k in range(1, len(q))])])
        if d[-1] < 500: continue
        s0 = d[-1] * (1 - anteil); k0 = int(np.searchsorted(d, s0)); piv = q[k0]
        r1 = FD.richtung_ende(F, q[:k0 + 2], True); r2 = FD.richtung_ende(F, q, True)
        if abs((r2 - r1 + 180) % 360 - 180) > 15: continue   # nur annähernd gerade polwärtige Enden eindrehen
        c = math.cos(math.radians(piv[1])); neu = q[:k0 + 1]
        for k in range(k0 + 1, len(q)):
            t = (d[k] - s0) / (d[-1] - s0); w = math.radians(winkel * t * t)
            x, y = (q[k][0] - piv[0]) * c, q[k][1] - piv[1]
            xr, yr = x * math.cos(w) - y * math.sin(w), x * math.sin(w) + y * math.cos(w)
            neu.append((piv[0] + xr / c, piv[1] + yr))
        p = neu[::-1] if umgedreht else neu
        out[i] = (e[0], p) + tuple(e[2:])
    return out

def okkl_am_tief_waerme2(F, lin, tiefs, okkl_km=450.0, **kw):
    """Original-Okklusion (R7), aber die Länge je Tief bis zur Spitze des Warmsektors (Warmsektor-Kern minus 4 K)."""
    th = gaussian_filter(F.the_roh, 2.0)
    alt = OKKL_ORIG
    okk_alt = []; cur = list(lin); kandidaten = []
    for t in sorted([t for t in tiefs if t["hpa"] <= 1000], key=lambda t: t["hpa"]):
        T = (t["lon"], t["lat"]); km_t = okkl_km
        kand = [(i, min(range(len(p)), key=lambda k: F.km(p[k], T))) for i, (a, p) in enumerate(cur) if a in ("kalt", "warm")]
        kand = [(i, k) for i, k in kand if F.km(cur[i][1][k], T) < 250]
        if kand:
            i, k = max(kand, key=lambda x: laenge(F, cur[x[0]][1])); p = cur[i][1]
            A, Bp = p[:k + 1][::-1], p[k:]; h = A if laenge(F, A) >= laenge(F, Bp) else Bp
            def ws(j):
                nx, ny = FD._normale(h, j)
                return max(F.probe(th, *F.rc(*FD._pkm(h[j], s * nx * 200, s * ny * 200))) for s in (-1, 1))
            v = [ws(j) for j in range(len(h)) if 300 < F.km(h[j], T) < 1200]
            if v:
                ziel = max(v) - 4.0
                for j in range(len(h)):
                    if F.km(h[j], T) >= 250 and ws(j) >= ziel:
                        km_t = min(okkl_km, max(250.0, F.km(h[j], T))); break
        if kand:
            dmin = min(F.km(cur[i][1][k], T) for i, k in kand)
            kandidaten.append((dmin, t["hpa"], km_t))
    if kandidaten:
        dmin, hpa, km_t = min(kandidaten)                 # Tief, durch dessen Kern die Hauptfront läuft
        OKKL_KM_INFO.append((hpa, round(km_t)))
        return alt(F, lin, tiefs, okkl_km=km_t, **kw)
    return alt(F, lin, tiefs, okkl_km=okkl_km, **kw)
OKKL_ORIG = R7.okkl_am_tief
OKKL_KM_INFO = []

OKKL_GRAD_GEW = 0.0

def okkl_in_gradientarm(F, lin, w, quer_km=150.0, rand_km=120.0):
    """Okklusionen quer zur Linie dorthin legen, wo der ÄPT-Gradient gering ist (Wesen der Okklusion), möglichst
    im Niederschlagsband. Tiefkern und Okklusionspunkt bleiben fest, dazwischen weicher Übergang."""
    if w <= 0: return lin
    G = F._Gn; Rn = np.clip(gaussian_filter(F.R, 1.5) / 0.5, 0, 1)
    from scipy.ndimage import gaussian_filter1d
    out = []
    for e in lin:
        a, p = e[0], list(e[1])
        if a != "okkl" or len(p) < 5: out.append(e); continue
        d = np.concatenate([[0], np.cumsum([F.km(p[k - 1], p[k]) for k in range(1, len(p))])])
        off = np.zeros(len(p))
        for k in range(len(p)):
            nx, ny = FD._normale(p, k); best, bo = -9, 0.0
            for o in np.arange(-quer_km, quer_km + 1, 10):
                q = FD._pkm(p[k], nx * o, ny * o)
                s = w * (1 - F.probe(G, *F.rc(*q))) + 0.25 * F.probe(Rn, *F.rc(*q)) - (1 - w) * abs(o) / quer_km
                if s > best: best, bo = s, o
            off[k] = bo
        off = gaussian_filter1d(off, 3, mode="nearest")
        rampe = np.clip(np.minimum(d, d[-1] - d) / rand_km, 0, 1)
        off *= rampe
        neu = [FD._pkm(p[k], FD._normale(p, k)[0] * off[k], FD._normale(p, k)[1] * off[k]) for k in range(len(p))]
        out.append((a, neu) + tuple(e[2:]))
    return out

WARM_KNICK_GEW = 0.0

def isobaren_knicke(F, T, p_kern, bereich_km=1300.0):
    """Trogknicke der Isobaren um ein Tief: je Isobare (Kerndruck+4 … +24 hPa) die Stellen, an denen sie scharf
    abknickt und die Spitze vom Tief weg zeigt (Trog)."""
    import contourpy
    P = gaussian_filter(F.P, 2.0)
    lo = F.lo if F.lo.ndim == 2 else np.meshgrid(F.lo, F.la)[0]; la = F.la if F.la.ndim == 2 else np.meshgrid(F.lo, F.la)[1]
    gen = contourpy.contour_generator(lo, la, np.nan_to_num(P, nan=1013.0)); out = []
    for lev in np.arange(math.ceil(p_kern) + 4, p_kern + 25, 2):
        for sg in gen.lines(float(lev)):
            a = np.array([q for q in sg if F.km(q, T) < bereich_km])
            if len(a) < 9: continue
            for i in range(4, len(a) - 4):
                v1 = a[i] - a[i - 4]; v2 = a[i + 4] - a[i]; c = np.cos(np.radians(a[i, 1]))
                v1 = v1 * [c, 1]; v2 = v2 * [c, 1]
                ang = abs(np.degrees(np.arctan2(v1[0] * v2[1] - v1[1] * v2[0], v1 @ v2)))
                if ang < 15: continue
                mid = (a[i - 4] + a[i + 4]) / 2
                # Spitze zeigt vom Tief weg?
                if F.km(tuple(a[i]), T) <= F.km(tuple(mid), T): continue
                out.append((float(ang), (float(a[i, 0]), float(a[i, 1])), float(lev)))
    # je Isobare nur den schärfsten Knick in einem 300-km-Umkreis
    out.sort(key=lambda t: -t[0]); keep = []
    for ang, q, lev in out:
        if all(F.km(q, k[1]) > 300 or k[2] != lev for k in keep): keep.append((ang, q, lev))
    return keep

def warm_durch_knicke(F, lin, kerne, g, such_km=250.0):
    """Warmfront zum Tief hin durch die Trogknicke der Isobaren führen (Gewicht g: Anteil der Verschiebung)."""
    if g <= 0: return lin
    from scipy.ndimage import gaussian_filter1d
    tps = [f[1][-1] for f in lin if f[0] == "okkl"]
    out = []
    for e in lin:
        a, p = e[0], list(e[1])
        if a != "warm" or not tps: out.append(e); continue
        tp = min(tps, key=lambda t: min(F.km(p[0], t), F.km(p[-1], t)))
        if min(F.km(p[0], tp), F.km(p[-1], tp)) > 150: out.append(e); continue
        tief = min([k for k in kerne if k.get("t") == "T" and k["hpa"] <= 1000], key=lambda k: F.km(tp, (k["lon"], k["lat"])))
        T = (tief["lon"], tief["lat"])
        if F.km(p[-1], tp) < F.km(p[0], tp): p = p[::-1]; umg = True
        else: umg = False
        d = np.concatenate([[0], np.cumsum([F.km(p[k - 1], p[k]) for k in range(1, len(p))])])
        anker = [(0.0, 0.0)]                                       # am Okklusionspunkt fest
        for ang, q, lev in isobaren_knicke(F, T, tief["hpa"]):
            k = min(range(len(p)), key=lambda k: F.km(q, p[k]))
            dist = F.km(q, p[k])
            if dist > such_km or d[k] < 80 or d[k] > 1200: continue
            nx, ny = FD._normale(p, k)
            cx, cy = (q[0] - p[k][0]) * 111.32 * math.cos(math.radians(p[k][1])), (q[1] - p[k][1]) * 110.57
            v = cx * nx + cy * ny
            th_l = F.probe(F.the_roh, *F.rc(*FD._pkm(p[k], nx * 150, ny * 150)))
            th_r = F.probe(F.the_roh, *F.rc(*FD._pkm(p[k], -nx * 150, -ny * 150)))
            if (v > 0) != (th_l < th_r): continue                     # nur Knicke auf der kalten Seite (Warmfront rückt dorthin)
            anker.append((float(d[k]), v))                            # gewünschter Querversatz (km)
        if len(anker) < 2: out.append(e); continue
        anker.sort(); letzte = anker[-1][0]
        anker.append((letzte + 300.0, 0.0))                          # danach wieder auf die ÄPT-Lage
        off = np.interp(d, [x for x, _ in anker], [y for _, y in anker]) * g
        off = gaussian_filter1d(off, 2, mode="nearest")
        neu = [FD._pkm(p[k], FD._normale(p, k)[0] * off[k], FD._normale(p, k)[1] * off[k]) for k in range(len(p))]
        if umg: neu = neu[::-1]
        out.append((a, neu) + tuple(e[2:]))
        KNICK_INFO.append([(round(x), round(y)) for x, y in anker])
    return out
KNICK_INFO = []

TP_KRIT = None      # None | ("grad", 0.8) | ("waerme", 4.0)

def tp_verlegen(F, lin, krit):
    """Okklusionspunkt entlang der Okklusion zum Tief hin verlegen. Kriterium:
    ("grad", g): erster Punkt (ab 150 km vom Kern), an dem die ÄPT-Drängung g erreicht (die Front beginnt);
    ("waerme", dk): erster Punkt, an dem die warme Seite (200 km quer) den Warmsektor-Wert minus dk erreicht.
    Die Kaltfront übernimmt das freiwerdende Stück, die Warmfront wird weich an den neuen Punkt geführt."""
    import fronten_runde6 as R6
    if not krit: return lin
    th = gaussian_filter(F.the_roh, 2.0)
    lin = [list(x[:2]) for x in lin]
    for oi in [i for i, x in enumerate(lin) if x[0] == "okkl"]:
        o = lin[oi][1]; alt_tp = o[-1]
        kalt = [i for i, x in enumerate(lin) if x[0] == "kalt" and min(F.km(x[1][0], alt_tp), F.km(x[1][-1], alt_tp)) < 60]
        warm = [i for i, x in enumerate(lin) if x[0] == "warm" and min(F.km(x[1][0], alt_tp), F.km(x[1][-1], alt_tp)) < 60]
        if not kalt or not warm: continue
        d = np.concatenate([[0], np.cumsum([F.km(o[k - 1], o[k]) for k in range(1, len(o))])])
        def ws(k):
            nx, ny = FD._normale(o, k)
            return max(F.probe(th, *F.rc(*FD._pkm(o[k], s * nx * 200, s * ny * 200))) for s in (-1, 1))
        j = None
        if krit[0] == "grad":
            j = next((k for k in range(len(o)) if d[k] >= 150 and F.probe(F._Gn, *F.rc(*o[k])) >= krit[1]), None)
        else:
            ziel = max(ws(k) for k in range(len(o))) - krit[1]
            j = next((k for k in range(len(o)) if d[k] >= 150 and ws(k) >= ziel), None)
        if j is None or d[-1] - d[j] < 40: continue
        neu_tp = o[j]; TP_INFO.append((round(d[j]), round(d[-1])))
        lin[oi][1] = o[:j + 1]
        stueck = o[j:]                                         # neuer Okklusionspunkt -> alter
        ci = kalt[0]; c = lin[ci][1]
        lin[ci][1] = (stueck[::-1][:-1] + c[::-1])[::-1] if F.km(c[-1], alt_tp) < F.km(c[0], alt_tp) else stueck[:-1] + c
        if F.km(c[-1], alt_tp) < F.km(c[0], alt_tp):
            lin[ci][1] = c + stueck[::-1][1:]
        wi = warm[0]; w = lin[wi][1]
        am_ende = F.km(w[-1], alt_tp) < F.km(w[0], alt_tp)
        # Warmfront: die ersten ~150 km am alten Punkt weg, dann weich an den neuen Punkt
        dw = np.concatenate([[0], np.cumsum([F.km(w[k - 1], w[k]) for k in range(1, len(w))])])
        if am_ende: w = [w[k] for k in range(len(w)) if dw[-1] - dw[k] > 150]
        else: w = [w[k] for k in range(len(w)) if dw[k] > 150]
        lin[wi][1] = R6._bezier_an(F, w, neu_tp, am_ende=am_ende, anker_km=200)
    return [tuple(x) for x in lin]
TP_INFO = []

# ---------------- Sicherheitsregeln (27.12.2026): ein Frontensystem je Tiefgebiet, keine Kreuzungen ----------------
SYSTEM_KM = 600.0

def tiefs_ein_system(tiefs, km_=SYSTEM_KM):
    """Liegen zwei Tiefs (<= 1000 hPa) näher als 600 km beieinander, gehören sie zu einem System: nur das tiefere
    bekommt eine Okklusion."""
    tief = sorted([t for t in tiefs if t.get("t", "T") == "T"], key=lambda t: t["hpa"])
    out = []
    for t in tief:
        if t["hpa"] <= 1000 and any(o["hpa"] <= 1000 and _km_ll(t, o) < km_ for o in out):
            continue
        out.append(t)
    return out + [t for t in tiefs if t.get("t", "T") != "T"]

def _km_ll(a, b):
    la = math.radians((a["lat"] + b["lat"]) / 2)
    return 6371 * math.radians(math.hypot((a["lon"] - b["lon"]) * math.cos(la), a["lat"] - b["lat"]))

def endbereinigung(F, lin):
    """Zum Schluss: Fronten dürfen sich nicht kreuzen und nicht übereinander liegen. Okklusionen haben Vorrang,
    sonst die längere Linie. Selbstkreuzungen (Schleifen) werden abgeschnitten."""
    import fronten_runde6 as R6
    okk = [(a, p) for a, p, *_ in lin if a == "okkl"]
    rest = [(a, p) for a, p, *_ in lin if a != "okkl"]
    # Okklusionen untereinander: nur die längste, wenn sie sich überlagern
    okk = sorted(okk, key=lambda x: -laenge(F, x[1])); okk2 = []
    for a, p in okk:
        if any(np.mean([min(F.km(q, r) for r in o[1][::2]) < 120 for q in p[::2]]) > 0.25 for o in okk2):
            continue
        okk2.append((a, p))
    # Keine Front (außer Okklusion) läuft quer durch einen Tiefkern: dort abschneiden, längeres Stück bleibt
    kerne = [o[1][0] for o in okk2]
    rest2 = []
    for a, p in rest:
        for k in kerne:
            d = [F.km(q, k) for q in p]
            i = int(np.argmin(d))
            if d[i] < 100 and 2 < i < len(p) - 3:
                aa, bb = p[:max(1, i - 3)], p[min(len(p) - 1, i + 3):]
                p = aa if laenge(F, aa) >= laenge(F, bb) else bb
        rest2.append((a, p))
    alle = kreuzungsfrei2(F, okk2 + rest2)
    # Okklusionen zuerst behalten
    okk3 = [x for x in alle if x[0] == "okkl"]
    andere = [x for x in alle if x[0] != "okkl"]
    # Ringe und Haarnadeln (Enden liegen dicht beieinander) sind keine Fronten
    andere = [x for x in andere if not (laenge(F, x[1]) > 400 and F.km(x[1][0], x[1][-1]) < 0.25 * laenge(F, x[1]))]
    out = okk3 + uebereinander_weg(F, okk3, andere)
    return [x for x in out if laenge(F, x[1]) >= (200 if x[0] == "okkl" else 250)]

def uebereinander_weg(F, okk, andere, abstand_km=60.0, anschluss_km=150.0, min_km=250.0):
    """Teile einer Front, die näher als 60 km an einer anderen (längeren) Front oder einer Okklusion verlaufen, fallen
    weg – außer im Anschlussbereich (150 km um die Enden der anderen Linie, z. B. am Okklusionspunkt)."""
    import fronten_runde6 as R6
    andere = sorted(andere, key=lambda x: -laenge(F, x[1]))
    fertig = list(okk); out = []
    for a, p in andere:
        behalten = []
        for q in p:
            ok = True
            for _, r in fertig:
                if min(F.km(q, r[0]), F.km(q, r[-1])) < anschluss_km: continue
                if min(F.km(q, x) for x in r[::2]) < abstand_km: ok = False; break
            behalten.append(ok)
        for st in R6._teilen(p, behalten, 3):
            if laenge(F, st) >= min_km:
                out.append((a, st)); fertig.append((a, st))
    return out


def kreuzungsfrei2(F, linien, ende_km=25.0):
    """Wie FD.kreuzungsfrei, aber Okklusionen zuerst und Kreuzungen nur bis 25 km an einem Linienende erlaubt
    (Anschluss Ende an Ende). Von einer kreuzenden Linie bleibt das längere Stück."""
    linien = sorted(linien, key=lambda t: (0 if t[0] == "okkl" else 1, -laenge(F, t[1])))
    fertig = []
    for art, pts in linien:
        pts = list(pts)
        cut = len(pts)                                            # Schleifen abschneiden
        for i in range(len(pts) - 1):
            for j in range(i + 2, min(cut, len(pts)) - 1):
                if FD.schneiden(pts[i], pts[i + 1], pts[j], pts[j + 1]):
                    cut = min(cut, j + 1)
        pts = pts[:cut]
        geaendert = True
        while geaendert and len(pts) >= 3:
            geaendert = False
            for _, q in fertig:
                for i in range(len(pts) - 1):
                    for j in range(len(q) - 1):
                        if FD.schneiden(pts[i], pts[i + 1], q[j], q[j + 1]):
                            x = pts[i]
                            if min(F.km(x, e) for e in (pts[0], pts[-1], q[0], q[-1])) <= ende_km: continue
                            # Anschluss Ende an Ende (Welle, Okklusionspunkt): Kreuzung nahe den Enden beider Linien erlaubt
                            if min(F.km(x, pts[0]), F.km(x, pts[-1])) <= 70 and min(F.km(x, q[0]), F.km(x, q[-1])) <= 70: continue
                            a, b = pts[:i + 1], pts[i + 1:]
                            pts = a if laenge(F, a) >= laenge(F, b) else b
                            geaendert = True; break
                    if geaendert: break
                if geaendert: break
        if len(pts) >= 3 and laenge(F, pts) >= (200 if art == "okkl" else 250):
            fertig.append((art, pts))
    return fertig
