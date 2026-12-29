"""Frontenverfahren W33.6 (Sandkasten-Serie W19–W33, abgenommen 29.12.2026) für den Livebetrieb (Datei hieß zuerst nach W28.4).

Erste Runde: ICON-EU 850 hPa → K4.7.3-Linien mit den Gewichten aus W16.2 (ÄPT-Gradient 0,35, Windsprung 0,15,
ÄPT-Glättung σ 7), Wellen-/Okklusionspunkte nach fronten_w5 (Tiefkerne ≤ 990 hPa sind Tiefs, Okklusionspunkt im
Niederschlagsmaximum). Danach das Regelwerk aus docs/fronten_kriterien.md (Regeln 1–24) in der Reihenfolge der Serie W28.
Zweite Runde: dieselben Regeln mit den über die Stunden verfolgten Punkten."""
import math
import numpy as np
from scipy.ndimage import gaussian_filter, gaussian_filter1d
import fronten_demo as FD
import fronten_regeln as FR
import fronten_w5 as W5
import fronten_runde8 as R8

AEPT_SIG = [7.0]
DRUCK = []                 # Hoch/Tief der Anzeige (druckkerne2) der gerade bearbeiteten Stunde
KETTE_KM = 80.0


def gew(a, s_):
    b = dict(A=.30, T8=.20, T2=.20, W=.10, N=.10, S=.05, V=.05); rest = 1 - a - s_
    alt = sum(v for k, v in b.items() if k not in ('A', 'S'))
    out = {k: round(v * rest / alt, 3) for k, v in b.items() if k not in ('A', 'S')}; out.update(A=a, S=s_); return out

P = {'AEPT_SIG': 7.0, 'S_MIN': 0.28, 'KA_MIN': 0.24, 'MIN_KM': 250, 'REICHWEITE': 700, 'DREH': 25, 'REIF_HPA': 990, 'REIF_KLAR': 2, 'SCHNITT': 0.15, 'BOGEN': [220, 150], 'ZIRK_KM': 600, 'ABFALL': 0.25, 'KERN_ALS_TIEF': 990, 'OKKL_KM': [200, 900], 'OKKL_PERZ': 80, 'WELLE_ABSTAND_TIEF': 300, 'MIN_WELLENTIEFE': 0.3, 'XMETH': 'regen', 'REGEL5': 1, 'WELLE_KM': 160, 'AST_KM': 250, 'BRUECKE': 'mitte', 'BAND_X': 1, 'BOGEN_KM': 150, 'DRUCK_DP': 0.0, 'XBOGEN': 250, 'XFEST': 1, 'LINKS': 0.1, 'WIND': 2.0, 'WIND_FREI': 1, 'KNICK': 45, 'KNICK_ART': 'schnitt', 'STROM': 0.15, 'DREH_MAX': 60, 'VERST': 0.25, 'DR_W': 60, 'DR_P': 3, 'DR_OKKL': 1, 'WSEITE': 2.0, 'WKETTE': 1, 'TH_KM': 150}
P["GEW"] = None                               # wird unten gesetzt (W33.6)


def _par():
    p = P
    return dict(REICHWEITE=p['REICHWEITE'], DREH=p['DREH'], REIF_HPA=p['REIF_HPA'], REIF_KLAR=p['REIF_KLAR'],
                SCHNITT=(p['SCHNITT'], 0.0, 0.0), BOGEN=tuple(p['BOGEN']), ZIRK_KM=p['ZIRK_KM'], ABFALL=p['ABFALL'],
                KERN_ALS_TIEF=p['KERN_ALS_TIEF'], OKKL_KM=tuple(p['OKKL_KM']), OKKL_PERZ=p['OKKL_PERZ'],
                WELLE_ABSTAND_TIEF=p['WELLE_ABSTAND_TIEF'], MIN_WELLENTIEFE=p['MIN_WELLENTIEFE'])


def erste_runde(t850, rh850, u850, v850, pmsl, rr, cl, kerne, t2m, anzeige):
    """Linien und Punkte einer Stunde (noch ohne Regelwerk). Rückgabe daten für legen():
    (F, lin4, t2k, xs, ys, xs, ys, alle, anzeige) – Index 5/6 wie bei live_fronten_daten für die Verfolgung."""
    F = FD.Felder(t850, rh850, u850, v850, pmsl, rr, cl, kerne)
    t2k = np.asarray(t2m, np.float32)[::FD.ST, ::FD.ST]
    R8.ZUG_MIX = 1.0; R8.TROG_GEW = 0.5; R8.TP_WAERME = False; R8.OKKL_GRAD_GEW = 1.0
    R8.WARM_TROG_GEW = 0.0; R8.WARM_KNICK_GEW = 1.0; R8.TP_KRIT = ("waerme", 6.0)
    R8.KNICK_INFO.clear(); R8.TP_INFO.clear(); R8.OKKL_KM_INFO.clear()
    alt = R8.kriterien8
    R8.kriterien8 = lambda F_, sigma=5.0, t2m=None: alt(F_, AEPT_SIG[0], t2m)
    try:
        lin4 = R8.verfahren8e(F, kerne, P['GEW'], t2k, {"T2": 1}, {"A": .6, "T2": .4}, 0, 1,
                              s_min=P['S_MIN'], ka_min=P['KA_MIN'], min_km=P['MIN_KM'])
    finally:
        R8.kriterien8 = alt
    alle, xs, ys, _, _ = W5.rechnen_mit_punkten(F, lin4, t2k, param=_par())
    if W5.REIF:
        xs_neu = okkl_punkte(F, alle, list(W5.REIF), P)
        if xs_neu:
            alle, xs, ys, _, _ = W5.rechnen_mit_punkten(F, lin4, t2k, fest=(xs_neu, [tuple(y) for y in ys]), param=_par())
    return (F, lin4, t2k, xs, ys, list(xs), list(ys), alle, anzeige)


def legen(daten, fest=None):
    """Regelwerk W28.4 auf eine Stunde anwenden (fest = verfolgte Punkte (xs, ys) oder None). Rückgabe (fc, xs, ys)."""
    F, lin4, t2k, xs, ys, _, _, alle, anzeige = daten
    if fest is not None:
        alle, xs, ys, _, _ = W5.rechnen_mit_punkten(F, lin4, t2k, fest=fest, param=_par())
    alle, xs, ys = regeln(F, alle, list(xs), list(ys), anzeige)
    return FD.fc_aus_linien(alle), xs, ys

def okkl_punkte(F, alle, reif, p):
    """Okklusionspunkt je reifem Tief, anders gesetzt: 'regen' = Front-Punkt mit dem meisten Niederschlag,
    'treff' = Stelle, an der sich Warm- und Kaltfront dieses Tiefs am nächsten kommen (Dreifachpunkt)."""
    Rs = gaussian_filter(F.R, 1.0); out = []
    lo_, hi_ = p['OKKL_KM']
    for t in reif:
        T = (t['lon'], t['lat'])
        nah = lambda q: lo_ < FR.km(q, T) < hi_ and min(reif, key=lambda s: FR.km(q, (s['lon'], s['lat']))) is t  # noqa: E731
        if p['XMETH'] == 'regen':
            kand = [(float(F.probe(Rs, *F.rc(*q))), q) for a, pp, *_ in alle if a in ('kalt', 'warm', 'okkl') for q in pp if nah(q)]
            if kand:
                w, q = max(kand); out.append((w, tuple(q), 'Regenmaximum'))
        else:
            K = [q for a, pp, *_ in alle if a == 'kalt' for q in pp if nah(q)]
            Wm = [q for a, pp, *_ in alle if a == 'warm' for q in pp if nah(q)]
            if K and Wm:
                d, a_, b_ = min((FR.km(a, b), a, b) for a in K[::2] for b in Wm[::2])
                out.append((1.0, ((a_[0] + b_[0]) / 2, (a_[1] + b_[1]) / 2), 'Dreifachpunkt'))
    return out


def km_(a, b): return FR.km(a, b)


def schritt(q, h, d):
    return (q[0] + h[0] * d / (111.2 * math.cos(math.radians(q[1]))), q[1] + h[1] * d / 111.2)


def rot(h, w):
    c, s = math.cos(w), math.sin(w); return (c * h[0] - s * h[1], s * h[0] + c * h[1])


def aeste_an(alle, Y, d=40):
    return [i for i, e in enumerate(alle) if e[0] in ('kalt', 'warm', 'okkl') and (km_(e[1][0], Y) <= d or km_(e[1][-1], Y) <= d)]


def vom_punkt(e, Y):
    a, p, st = e
    return (a, list(p), list(st)) if km_(p[0], Y) <= km_(p[-1], Y) else (a, list(p[::-1]), list(st[::-1]))


def bruecke(F, alle, ys, modus, sig):
    """Zwischen benachbarten Wellenpunkten (west/ost): Warmfront der westlichen Welle und Kaltfront der östlichen
    Welle verbinden. Lücke wird entlang des Frontsignals überbrückt, Typwechsel an der Stelle höchsten Drucks bzw. in der Mitte."""
    info = []
    Ys = sorted([tuple(q[1]) for q in ys], key=lambda q: q[0])
    for Yw, Ye in zip(Ys, Ys[1:]):
        if km_(Yw, Ye) > 2200 or abs(Yw[1] - Ye[1]) > 8 or min(Yw[1], Ye[1]) < 45: continue
        iw = [i for i in aeste_an(alle, Yw) if alle[i][0] == 'warm']; ie = [i for i in aeste_an(alle, Ye) if alle[i][0] == 'kalt']
        iw = [i for i in iw if vom_punkt(alle[i], Yw)[1][-1][0] > Yw[0]]; ie = [i for i in ie if vom_punkt(alle[i], Ye)[1][-1][0] < Ye[0]]
        if not iw or not ie: info.append(('keine Äste', Yw, Ye)); continue
        w = vom_punkt(alle[iw[0]], Yw); c = vom_punkt(alle[ie[0]], Ye)
        a, b = w[1][-1], c[1][-1]
        L = km_(a, b)
        if L > 1000: continue
        # Hermite-Kurve zwischen den freien Enden, dann quer auf das Frontsignal schieben
        ha = np.array(w[1][-1]) - np.array(w[1][max(0, len(w[1]) - 4)]); hb = np.array(c[1][-1]) - np.array(c[1][max(0, len(c[1]) - 4)])
        ha /= max(np.hypot(*ha), 1e-9); hb /= max(np.hypot(*hb), 1e-9)
        n = max(2, int(L / 30)); A_, B_ = np.array(a), np.array(b); sc = np.hypot(*(B_ - A_))
        pts = []
        for t in np.linspace(0, 1, n + 1)[1:-1]:
            h00, h10, h01, h11 = 2*t**3-3*t**2+1, t**3-2*t**2+t, -2*t**3+3*t**2, t**3-t**2
            q = h00 * A_ + h10 * ha * sc + h01 * B_ - h11 * hb * sc
            d = B_ - A_; nrm = np.array([-d[1], d[0]]) / max(np.hypot(*d), 1e-9)
            kand = [(sig(*(q + nrm * o / 111.2)) - 0.002 * abs(o), tuple(q + nrm * o / 111.2)) for o in range(-60, 61, 15)]
            pts.append(max(kand)[1])
        brueck = [tuple(a)] + pts + [tuple(b)]
        # Typwechsel-Stelle auf der gesamten Linie Yw→Ye
        ges = w[1] + brueck[1:-1] + c[1][::-1]
        dd = np.concatenate([[0], np.cumsum([km_(ges[i - 1], ges[i]) for i in range(1, len(ges))])])
        mitte = (dd > 0.25 * dd[-1]) & (dd < 0.75 * dd[-1])
        if modus == 'druck':
            pv = np.array([float(F.probe(F.P, *F.rc(*q))) for q in ges]); pv[~mitte] = -1e9; j = int(np.argmax(pv))
        else:
            j = int(np.argmin(np.abs(dd - dd[-1] / 2)))
        stw = list(np.interp(dd[:j + 1], dd[:len(w[1])], w[2]))
        stc = list(np.interp(dd[j:], dd[-len(c[1]):], c[2][::-1]))
        alle = [e for k, e in enumerate(alle) if k not in (iw[0], ie[0])]
        alle += [('warm', ges[:j + 1], stw), ('kalt', ges[j:], stc)]
        info.append(('verbunden', round(dd[-1]), 'Wechsel bei', round(float(dd[j])), 'km', modus))
    return alle, info


def regenband(F, alle, Y, extra):
    """Warmfront-Ast vom Wellenpunkt Y entlang des Niederschlagsbandes (Kamm des geglätteten Niederschlags) nach Osten,
    bis an die nächste Front (Anschluss) oder bis der Niederschlag endet."""
    Rs = gaussian_filter(F.R, 1.2); r = lambda q: float(F.probe(Rs, *F.rc(*q)))
    def mittel(q, h, L=250): return np.mean([r(schritt(q, h, s)) for s in range(40, L + 1, 40)])
    # Startrichtung: von Ost-Nordost bis Südost die regenreichste
    best = max(((mittel(Y, rot((1, 0), math.radians(w))), w) for w in range(-60, 41, 5)))
    h = rot((1, 0), math.radians(best[1])); q = tuple(Y); pts = [q]; r0 = max(best[0], 0.05); L = 0
    eigene = set(aeste_an(alle, Y, 60))
    ziel = None
    while L < 1600:
        kand = []
        for dw in range(-24, 25, 6):
            hh = rot(h, math.radians(dw)); qq = schritt(q, hh, 40)
            if hh[0] < 0.35: continue          # Warmfront läuft nach Osten, keine Umkehr
            kand.append((r(qq) - 0.0015 * abs(dw) * r0, qq, hh))
        # mit Vorausschau: Mittel über die nächsten 120 km, damit kurze Lücken im Band nicht abbrechen
        kand = [(np.mean([r(schritt(q, hh, s)) for s in (40, 80, 120)]) - 0.0015 * abs(dw) * r0, qq, hh) for (_, qq, hh) in kand]
        val, q, h = max(kand); pts.append(q); L += 40
        # Anschluss an eine andere Front?
        for k, e in enumerate(alle):
            if k in eigene or e[0] not in ('okkl', 'kalt', 'warm'): continue
            dmin, jj = min((km_(q, s), jj) for jj, s in enumerate(e[1]))
            if dmin < 160 and L > 250:
                ziel = (k, jj); pts.append(tuple(e[1][jj])); break
        if ziel or val < 0.06: break
    extra.append(('Regenband-Ast', round(L), 'km', 'Anschluss' if ziel else 'freies Ende', 'Startrichtung', best[1]))
    return pts, ziel


def ketten(alle):
    """Warm-/Kaltfronten, die Ende an Ende hängen, zu Ketten verbinden (jedes Ende höchstens ein Partner)."""
    idx = [i for i, e in enumerate(alle) if e[0] in ('kalt', 'warm') and len(e[1]) >= 2]
    enden = [(i, s) for i in idx for s in (0, 1)]
    pt = lambda i, s: alle[i][1][0] if s == 0 else alle[i][1][-1]
    paare = sorted((km_(pt(*a), pt(*b)), a, b) for x, a in enumerate(enden) for b in enden[x + 1:] if a[0] != b[0])
    nb = {}
    for d, a, b in paare:
        if d > KETTE_KM: break
        if a in nb or b in nb: continue
        nb[a] = b; nb[b] = a
    gesehen, out = set(), []
    for i in idx:
        if i in gesehen: continue
        # zum Kettenanfang laufen
        cur, s = i, 0
        seen_loop = set()
        while (cur, s) in nb and (cur, s) not in seen_loop:
            seen_loop.add((cur, s)); j, sj = nb[(cur, s)]; cur, s = j, 1 - sj
        # von (cur, s) aus: Front cur beginnt am Ende s
        kette = []
        while cur not in gesehen:
            gesehen.add(cur); kette.append((cur, s == 1))            # True = umgedreht durchlaufen
            ende = (cur, 1 - s)
            if ende not in nb: break
            cur, sj = nb[ende]; s = sj
        out.append(kette)
    return out


def gegenlaeufig(F, alle, info):
    th = gaussian_filter(F.the_roh, 3.0); theta = lambda lo, la: float(F.probe(th, *F.rc(lo, la)))
    alle = list(alle)
    for kette in ketten(alle):
        pts = []
        for i, um in kette:
            p = alle[i][1][::-1] if um else alle[i][1]; pts += list(p)
        d = 0.0
        if len(pts) >= 3:
            n = FR._links(pts); P_ = np.asarray(pts, float)
            for k in range(0, len(pts), max(1, len(pts) // 30)):
                c = math.cos(math.radians(P_[k, 1]))
                ql = (P_[k, 0] + n[k, 0] * 150 / (111.2 * c), P_[k, 1] + n[k, 1] * 150 / 111.2)
                qr = (P_[k, 0] - n[k, 0] * 150 / (111.2 * c), P_[k, 1] - n[k, 1] * 150 / 111.2)
                d += theta(*ql) - theta(*qr)
        links_warm = d > 0
        for i, um in kette:
            a, p, st = alle[i]
            p_k, st_k = (p[::-1], st[::-1]) if um else (list(p), list(st))     # in Kettenrichtung
            behalten = links_warm if a == 'kalt' else not links_warm
            alle[i] = (a, list(p_k) if behalten else list(p_k[::-1]), list(st_k) if behalten else list(st_k[::-1]))
        if len(kette) > 1: info.append(('Kette', len(kette), 'Typen', [alle[i][0] for i, _ in kette]))
    return alle


def pruef_gegen(alle):
    """Zählt Verbindungen Warm–Kalt, deren Symbole auf derselben Seite liegen (Verstoß)."""
    pt = lambda e, s: e[1][0] if s == 0 else e[1][-1]
    v = 0; idx = [i for i, e in enumerate(alle) if e[0] in ('kalt', 'warm')]
    for x, i in enumerate(idx):
        for j in idx[x + 1:]:
            if alle[i][0] == alle[j][0]: continue
            for si in (0, 1):
                for sj in (0, 1):
                    if km_(pt(alle[i], si), pt(alle[j], sj)) <= KETTE_KM:
                        # gut, wenn beide vom Knoten weg (si = sj = 0) oder beide zum Knoten hin gespeichert sind
                        if (si == 0) != (sj == 0): v += 1
    return v


def phasen(alle, xs, ys):
    """Phase je System (Stull, Abb. 13.3): 1 offene Welle; 2 geschlossenes Tief an Warm-/Kaltfront, >990 hPa;
    3 Tief ≤990 hPa, Warm- und Kaltfront treffen sich am Kern, noch keine Okklusion; 4 Okklusion bis 600 km lang;
    5 Okklusion länger als 600 km (Dreifachpunkt weit vom Kern, Spirale); 6 geschlossenes Tief ≤1000 hPa ohne Front im
    Umkreis von 300 km. Fronten ohne Anschluss an ein System: Einzelfront."""
    tiefs = [k for k in DRUCK if k['t'] == 'T']
    def fr_nah(q, d, typen=('kalt', 'warm', 'okkl')):
        return any(min(km_(q, s) for s in e[1]) <= d for e in alle if e[0] in typen)
    out = []; belegt = []
    for k in tiefs:
        T = (k['lon'], k['lat'])
        x = [q[1] for q in xs if km_(q[1], T) < 1100 and min(tiefs, key=lambda s: km_(q[1], (s['lon'], s['lat']))) is k]
        if x and k['hpa'] <= 990:
            d = km_(x[0], T); ph = 4 if d < 600 else 5
        elif fr_nah(T, 250, ('kalt',)) and fr_nah(T, 250, ('warm',)) and k['klar'] >= 1:   # Warm- UND Kaltfront am Kern
            ph = 3 if k['hpa'] <= 990 else 2
        elif not fr_nah(T, 300) and k['hpa'] <= 1000 and k['klar'] >= 2:
            ph = 6
        else:
            continue
        out.append((T, ph)); belegt.append(T)
    for q in ys:
        Y = tuple(q[1])
        if any(km_(Y, b) < 300 for b in belegt): continue
        out.append((Y, 1)); belegt.append(Y)
    # Einzelfronten: Fronten ohne Anschluss (300 km) an ein System
    frei = []
    for e in alle:
        if e[0] not in ('kalt', 'warm', 'okkl') or FR.laenge(e[1]) < 400: continue
        if any(min(km_(s, b) for s in e[1]) < 300 for b in belegt + [q[1] for q in xs]): continue
        frei.append(e[1][len(e[1]) // 2])
    return out, frei


def nachdruck(F, alle, X4, dp, extra):
    """Warmfront y2→x4 (endet an x4): ab dem Punkt, an dem der Bodendruck entlang der Front nach seinem Maximum um dp fällt,
    Kaltfront bis x4."""
    for k, e in enumerate(alle):
        if e[0] != 'warm' or min(km_(e[1][0], X4), km_(e[1][-1], X4)) > 40: continue
        a, p, st = vom_punkt(e, X4); p, st = p[::-1], st[::-1]           # Richtung y2 → x4
        pv = np.array([float(F.probe(F.P, *F.rc(*q))) for q in p])
        n = len(p); lo, hi = int(0.1 * n), int(0.9 * n)
        jm = lo + int(np.argmax(pv[lo:hi])); j = next((i for i in range(jm, hi) if pv[i] <= pv[jm] - dp), jm)
        alle[k] = ('warm', p[:j + 1], st[:j + 1]); alle.append(('kalt', p[j:], st[j:]))
        extra.append(('Druck entlang y2→x4: Max', round(pv[jm], 1), 'hPa, Wechsel bei', round(pv[j], 1), f'nach {j}/{n} Punkten'))
        return alle, p[j]
    return alle, None


def okkl_rest_warm(alle, X4, X3, extra):
    """Okklusion durch x4: Teil Richtung x3/Tief bleibt Okklusion, der Rest jenseits x4 wird Warmfront."""
    best = None
    for k, e in enumerate(alle):
        if e[0] != 'okkl': continue
        d, j = min((km_(q, X4), j) for j, q in enumerate(e[1]))
        if d < 170 and (best is None or d < best[0]): best = (d, k, j)
    if not best: extra.append(('keine Okklusion an x4',)); return alle
    _, k, j = best; a, p, st = alle[k]
    A_, B_ = (p[:j + 1], st[:j + 1]), (p[j:], st[j:])
    zu_x3 = min(km_(q, X3) for q in A_[0]) if len(A_[0]) > 1 else 1e9
    zu_x3b = min(km_(q, X3) for q in B_[0]) if len(B_[0]) > 1 else 1e9
    ok_, rest = (A_, B_) if zu_x3 < zu_x3b else (B_, A_)
    alle = [e for i, e in enumerate(alle) if i != k]
    if len(ok_[0]) > 2: alle.append(('okkl', [tuple(X4)] + list(ok_[0][1:]) if km_(ok_[0][0], X4) < km_(ok_[0][-1], X4) else list(ok_[0][:-1]) + [tuple(X4)], ok_[1]))
    if len(rest[0]) > 2:
        rp, rs = rest
        rp = [tuple(X4)] + list(rp[1:]) if km_(rp[0], X4) < km_(rp[-1], X4) else list(rp[:-1]) + [tuple(X4)]
        alle.append(('warm', rp, rs)); extra.append(('Okklusion jenseits x4 -> Warmfront', round(FR.laenge(rp)), 'km'))
    return alle


def weicher_bogen(alle, punkte, sig_km, extra):
    """Warm- und Kaltfront, die sich ohne Welle/Okklusionspunkt berühren: gemeinsame Linie glätten (Gauß, sig_km), Enden fest."""
    erledigt = []
    for _ in range(6):
        fertig = True
        for i, a in enumerate(alle):
            for j, b in enumerate(alle):
                if i >= j or {a[0], b[0]} != {'warm', 'kalt'}: continue
                for sa in (0, -1):
                    for sb in (0, -1):
                        J = a[1][sa]
                        if km_(J, b[1][sb]) > 30 or any(km_(J, q) < 150 for q in punkte) or any(km_(J, q) < 60 for q in erledigt): continue
                        pa = a[1] if sa == -1 else a[1][::-1]; ta = a[2] if sa == -1 else a[2][::-1]   # endet an J
                        pb = b[1] if sb == 0 else b[1][::-1]; tb = b[2] if sb == 0 else b[2][::-1]     # beginnt an J
                        ges = list(pa) + list(pb[1:]); stg = list(ta) + list(tb[1:])
                        dd = FR._dist(ges); s = np.arange(0, dd[-1], 15.0); s = np.append(s, dd[-1])
                        P_ = np.asarray(ges, float); X = np.interp(s, dd, P_[:, 0]); Y = np.interp(s, dd, P_[:, 1]); S_ = np.interp(s, dd, stg)
                        g = sig_km / 15.0
                        Xs, Ys = gaussian_filter1d(X, g, mode='nearest'), gaussian_filter1d(Y, g, mode='nearest')
                        w = np.clip(np.minimum(s, s[-1] - s) / (2 * sig_km), 0, 1)        # Enden fest
                        X, Y = X + w * (Xs - X), Y + w * (Ys - Y)
                        jj = int(np.argmin(np.abs(s - dd[len(pa) - 1])))
                        neu = list(zip(X, Y)); erledigt.append(neu[jj])
                        A2 = (a[0], neu[:jj + 1], list(S_[:jj + 1])); B2 = (b[0], neu[jj:], list(S_[jj:]))
                        alle = [e for k, e in enumerate(alle) if k not in (i, j)] + [A2, B2]
                        extra.append(('weicher Bogen', a[0], b[0], round(dd[-1]), 'km'))
                        fertig = False; break
                    if not fertig: break
                if not fertig: break
            if not fertig: break
        if fertig: break
    return alle


def _resample(p, st, d=15.0):
    dd = FR._dist(p); s = np.append(np.arange(0, dd[-1], d), dd[-1]); P_ = np.asarray(p, float)
    return s, np.interp(s, dd, P_[:, 0]), np.interp(s, dd, P_[:, 1]), np.interp(s, dd, np.asarray(st, float))


def okkl_links(F, alle, xs, A, nur_x, extra):
    """Okklusion von außen zum Tief hin (vom x-Punkt weg bzw. zum Ende mit tieferem Druck) leicht nach links biegen:
    Versatz nach links = A·L·(s/L)², Anfang tangential unverändert."""
    out = []
    for a, p, st in alle:
        if a != 'okkl' or len(p) < 4:
            out.append((a, p, st)); continue
        tiefs = [(k['lon'], k['lat']) for k in DRUCK if k['t'] == 'T' and k['hpa'] <= 1000]
        an_x = [q for q in xs if min(km_(p[0], q), km_(p[-1], q)) < 60]
        if nur_x and not an_x:
            out.append((a, p, st)); continue
        d0 = min([km_(p[0], T) for T in tiefs] or [1e9]); d1 = min([km_(p[-1], T) for T in tiefs] or [1e9])
        if min(d0, d1) < 700:
            vorw = d1 < d0                                   # zum Tief hin laufen
        elif an_x:
            vorw = km_(p[0], an_x[0]) <= km_(p[-1], an_x[0])   # vom x-Punkt weg
        else:
            vorw = float(F.probe(F.P, *F.rc(*p[-1]))) <= float(F.probe(F.P, *F.rc(*p[0])))   # zum tieferen Druck
        q = list(p) if vorw else list(p[::-1]); s_ = list(st) if vorw else list(st[::-1])
        s, X_, Y_, S_ = _resample(q, s_)
        L = s[-1]; n = FR._links(list(zip(X_, Y_)))
        off = A * L * (s / L) ** 2
        neu = FR._verschieben(list(zip(X_, Y_)), n * off[:, None])
        out.append((a, neu if vorw else neu[::-1], list(S_) if vorw else list(S_[::-1])))
        extra.append(('Okklusion links gebogen', round(L), 'km'))
    return out


def x_bogen(alle, xs, sig_km, fest, extra):
    """Am x-Punkt: Kaltfront (endet am x) + Okklusion (beginnt am x) gemeinsam glätten; bei fest=1 wird der Bogen
    örtlich so verschoben, dass er durch x läuft."""
    xs = list(xs)
    for ix, (w, X, txt) in enumerate(xs):
        k = [i for i, e in enumerate(alle) if e[0] == 'kalt' and min(km_(e[1][0], X), km_(e[1][-1], X)) < 60]
        o = [i for i, e in enumerate(alle) if e[0] == 'okkl' and min(km_(e[1][0], X), km_(e[1][-1], X)) < 60]
        if not k or not o: continue
        ka = vom_punkt(alle[k[0]], X); oa = vom_punkt(alle[o[0]], X)
        pk, sk = ka[1][::-1], ka[2][::-1]                       # Kaltfront endet am x
        ges = list(pk) + list(oa[1][1:]); stg = list(sk) + list(oa[2][1:])
        s, Xg, Yg, Sg = _resample(ges, stg)
        g = sig_km / 15.0
        Xs, Ys = gaussian_filter1d(Xg, g, mode='nearest'), gaussian_filter1d(Yg, g, mode='nearest')
        w_ = np.clip(np.minimum(s, s[-1] - s) / (2 * sig_km), 0, 1)
        Xn, Yn = Xg + w_ * (Xs - Xg), Yg + w_ * (Ys - Yg)
        sj = FR._dist(ges)[len(pk) - 1]; jj = int(np.argmin(np.abs(s - sj)))
        if fest:
            dx, dy = X[0] - Xn[jj], X[1] - Yn[jj]
            t = np.exp(-0.5 * ((s - s[jj]) / sig_km) ** 2)
            Xn, Yn = Xn + dx * t, Yn + dy * t
        neu = list(zip(Xn, Yn))
        alle = [e for i, e in enumerate(alle) if i not in (k[0], o[0])]
        alle += [('kalt', neu[:jj + 1], list(Sg[:jj + 1])), ('okkl', neu[jj:], list(Sg[jj:]))]
        if not fest: xs[ix] = (w, neu[jj], txt)
        extra.append(('Bogen am x-Punkt', round(float(X[0]), 1), round(float(X[1]), 1)))
    return alle, xs


def okkl_wie_kalt(alle, xs):
    """Symbole: Okklusion am x-Punkt setzt die Seite der ansetzenden Kaltfront fort (gleiche Laufrichtung der Kette)."""
    for (_, X, _) in xs:
        k = [i for i, e in enumerate(alle) if e[0] == 'kalt' and min(km_(e[1][0], X), km_(e[1][-1], X)) < 60]
        o = [i for i, e in enumerate(alle) if e[0] == 'okkl' and min(km_(e[1][0], X), km_(e[1][-1], X)) < 60]
        if not k or not o: continue
        kalt_endet_am_x = km_(alle[k[0]][1][-1], X) < km_(alle[k[0]][1][0], X)
        a, p, st = alle[o[0]]; okkl_beginnt_am_x = km_(p[0], X) < km_(p[-1], X)
        if kalt_endet_am_x != okkl_beginnt_am_x:
            alle[o[0]] = (a, list(p[::-1]), list(st[::-1]))
    return alle


def quer_wind(F, p, theta):
    """Mittlere 850-hPa-Windkomponente quer zur Front, positiv = zur warmen Seite (m/s), und Vorzeichen der warmen Seite."""
    n = FR._links(p); P_ = np.asarray(p, float); vn, dth = [], 0.0
    for k in range(0, len(p), max(1, len(p) // 20)):
        c = math.cos(math.radians(P_[k, 1]))
        ql = (P_[k, 0] + n[k, 0] * 150 / (111.2 * c), P_[k, 1] + n[k, 1] * 150 / 111.2)
        qr = (P_[k, 0] - n[k, 0] * 150 / (111.2 * c), P_[k, 1] - n[k, 1] * 150 / 111.2)
        dth += theta(*ql) - theta(*qr)
        rc = F.rc(*p[k]); u, w = float(F.probe(F.U, *rc)), float(F.probe(F.V, *rc))
        vn.append(u * n[k, 0] + w * n[k, 1])                       # Komponente nach links
    links_warm = dth > 0
    m = float(np.mean(vn)) if vn else 0.0
    return (m if links_warm else -m)


def windregel(F, alle, punkte, vmin, nur_frei, extra):
    th = gaussian_filter(F.the_roh, 3.0); theta = lambda lo, la: float(F.probe(th, *F.rc(lo, la)))
    out, umgedreht = [], []
    for a, p, st in alle:
        if a in ('kalt', 'warm') and len(p) >= 4:
            an_punkt = any(min(km_(p[0], q), km_(p[-1], q)) < 160 for q in punkte)
            vw = quer_wind(F, p, theta)
            soll = 'kalt' if vw > vmin else ('warm' if vw < -vmin else a)
            if soll != a and not (nur_frei and an_punkt):
                extra.append(('Windregel', a, '->', soll, round(vw, 1), 'm/s', round(p[len(p) // 2][0], 1), round(p[len(p) // 2][1], 1)))
                a = soll; umgedreht.append(len(out))
        out.append((a, p, st))
    return out, umgedreht


def _ang(X, Y, win_km=150):
    xy = np.array(FR._xy(list(zip(X, Y)))); h = max(1, int(win_km / 2 / 15)); ang = np.zeros(len(X))
    for i in range(h, len(X) - h):
        a1 = xy[i] - xy[i - h]; a2 = xy[i + h] - xy[i]
        ang[i] = abs(math.degrees(math.atan2(a1[0] * a2[1] - a1[1] * a2[0], a1 @ a2)))
    return ang


def _drehung(p, win_km=150):
    """Richtungsänderung (Grad) je Punkt über ±win_km/2."""
    s, X, Y, _ = _resample(p, [0] * len(p), 15.0)
    xy = np.array(FR._xy(list(zip(X, Y)))); h = max(1, int(win_km / 2 / 15))
    ang = np.zeros(len(s))
    for i in range(h, len(s) - h):
        a1 = xy[i] - xy[i - h]; a2 = xy[i + h] - xy[i]
        ang[i] = abs(math.degrees(math.atan2(a1[0] * a2[1] - a1[1] * a2[0], a1 @ a2)))
    return s, X, Y, ang


def knick(alle, grenze, art, punkte, extra):
    out = []
    for a, p, st in alle:
        if a not in ('kalt', 'warm', 'okkl') or len(p) < 6:
            out.append((a, p, st)); continue
        s, X, Y, ang = _drehung(p); L = s[-1]
        S_ = np.interp(s, FR._dist(p), np.asarray(st, float))
        if ang.max() <= grenze:
            out.append((a, p, st)); continue
        i = int(np.argmax(ang)); rand = min(s[i], L - s[i])
        fest0 = any(km_(p[0], q) < 60 for q in punkte); fest1 = any(km_(p[-1], q) < 60 for q in punkte)
        if art == 'schnitt' and rand < 0.35 * L:
            if s[i] < L / 2 and not fest0: X, Y, S_ = X[i:], Y[i:], S_[i:]
            elif s[i] >= L / 2 and not fest1: X, Y, S_ = X[:i + 1], Y[:i + 1], S_[:i + 1]
            else: art = 'glatt'
            if art == 'schnitt':
                extra.append(('Endhaken abgeschnitten', a, round(float(ang.max())), '°', round(L - (s[-1] if len(s) else 0))))
                out.append((a, list(zip(X, Y)), list(S_))); continue
        # glätten, bis die Knickgrenze eingehalten ist (Enden fest)
        for it in range(40):
            Xs = gaussian_filter1d(X, 2.0, mode='nearest'); Ys = gaussian_filter1d(Y, 2.0, mode='nearest')
            w = np.clip(ang / grenze - 0.6, 0, 1); w[0] = w[-1] = 0
            w = gaussian_filter1d(w, 3.0)
            X, Y = X + w * (Xs - X), Y + w * (Ys - Y)
            ang = _ang(X, Y)
            if ang.max() <= grenze: break
        extra.append(('Knick geglättet', a, round(float(ang.max())), '°'))
        out.append((a, list(zip(X, Y)), list(S_)))
    return out


def frei(e, punkte, d=160):
    return not any(min(km_(e[1][0], q), km_(e[1][-1], q)) < d for q in punkte)


def stroemungsbogen(F, alle, punkte, minb, extra, nur=None):
    """Freie Kalt-/Warmfront: Wölbung (Pfeilhöhe gegenüber der Sehne) muss in Windrichtung (850 hPa, quer zur Sehne)
    zeigen; zeigt sie gegen den Wind, wird sie gespiegelt; Mindestwölbung minb·Länge."""
    out = []
    for i_, (a, p, st) in enumerate(alle):
        if a not in ('kalt', 'warm') or len(p) < 5 or not frei((a, p, st), punkte) or (nur is not None and i_ not in nur):
            out.append((a, p, st)); continue
        s, X, Y, S_ = _resample(p, st)
        xy = np.array(FR._xy(list(zip(X, Y)))); A_, B_ = xy[0], xy[-1]; ch = B_ - A_; L = np.hypot(*ch)
        if L < 150: out.append((a, p, st)); continue
        cn = np.array([-ch[1], ch[0]]) / L                               # Sehnennormale (links)
        wn = np.mean([float(F.probe(F.U, *F.rc(x, y))) * cn[0] + float(F.probe(F.V, *F.rc(x, y))) * cn[1] for x, y in zip(X[::3], Y[::3])])
        t = np.clip(((xy - A_) @ ch) / L ** 2, 0, 1)
        off = (xy - A_) @ cn                                            # Abstand von der Sehne (km, + = links)
        sgn = 1.0 if wn >= 0 else -1.0                                  # Windseite
        sag = float(off[np.argmax(np.abs(off))])
        neu_off = off.copy()
        if sag * sgn < 0:
            neu_off = -off; extra.append(('gegen die Strömung gewölbt -> gespiegelt', a, round(sag), 'km', round(wn, 1), 'm/s'))
        ziel = minb * L; akt = float(np.max(neu_off * sgn))
        if akt < ziel:
            neu_off = neu_off + sgn * (ziel - akt) * 4 * t * (1 - t)
        dxy = (neu_off - off)[:, None] * cn[None, :]
        q = FR._verschieben(list(zip(X, Y)), dxy)
        out.append((a, q, list(S_)))
    return out


def drehung_begrenzen(alle, anker, grenze, glatt, extra):
    """Vom festen Ende (näher an Tief/Wellen-/Okklusionspunkt) aus die aufsummierte Richtungsänderung verfolgen;
    überschreitet sie die Grenze, wird der Rest (Haken, Kringel) abgeschnitten."""
    out = []
    for a, p, st in alle:
        if a not in ('kalt', 'warm', 'okkl') or len(p) < 6:
            out.append((a, p, st)); continue
        d0 = min([km_(p[0], q) for q in anker] or [1e9]); d1 = min([km_(p[-1], q) for q in anker] or [1e9])
        um = d1 < d0
        q, s_ = (list(p[::-1]), list(st[::-1])) if um else (list(p), list(st))
        s, X, Y, S_ = _resample(q, s_, 20.0)
        xy = np.array(FR._xy(list(zip(X, Y))))
        h = 4                                                            # Richtung über 80 km
        r = [math.atan2(*(xy[min(i + h, len(xy) - 1)] - xy[max(i - h, 0)])[::-1]) for i in range(len(xy))]
        cum = np.degrees(np.unwrap(r) - np.unwrap(r)[0])
        bad = np.where(np.abs(cum) > grenze)[0]
        if len(bad) and s[bad[0]] > max(200, 0.6 * s[-1]):          # nur Haken im äußeren Teil
            j = bad[0]; X, Y, S_ = X[:j], Y[:j], S_[:j]
            extra.append(('Drehung begrenzt', a, round(float(np.abs(cum).max())), '°', 'gekürzt um', round(float(s[-1] - s[j])), 'km'))
        if glatt and len(X) > 8:
            Xs, Ys = gaussian_filter1d(X, 3, mode='nearest'), gaussian_filter1d(Y, 3, mode='nearest')
            w = np.clip(np.minimum(np.arange(len(X)), np.arange(len(X))[::-1]) / 6, 0, 1)
            X, Y = X + w * (Xs - X), Y + w * (Ys - Y)
        neu = list(zip(X, Y)); S_ = list(S_)
        out.append((a, neu[::-1] if um else neu, S_[::-1] if um else S_))
    return out


def verstaerken(alle, anker, B, extra):
    """Signal (Stärke) der Fronten, die an Wellen-/Okklusionspunkten oder Tiefkernen hängen, anheben – am Punkt
    um B, nach 600 km auf ein Drittel abklingend; Mindeststärke nahe am Punkt 0,15 + B."""
    out = []
    for a, p, st in alle:
        if a not in ('kalt', 'warm', 'okkl') or len(p) < 2:
            out.append((a, p, st)); continue
        dd = FR._dist(p); L = dd[-1]; st = np.asarray(st, float)
        if len(st) != len(p): st = np.interp(np.linspace(0, 1, len(p)), np.linspace(0, 1, len(st)), st)
        add = np.zeros(len(p))
        for ende, ab in ((p[0], dd), (p[-1], L - dd)):
            if any(km_(ende, q) < 200 for q in anker):
                add = np.maximum(add, B * np.exp(-ab / 550))
        if add.max() > 0:
            st = np.clip(np.maximum(st + add, np.where(add > 0.5 * B, 0.15 + B, 0)), 0, 1)
            extra.append(('verstärkt', a, round(float(L))))
        out.append((a, list(p), list(st)))
    return out


def eindrehen(F, alle, fest, wmax, pot, mit_okkl, extra, f=0.30, druckfall=False):
    """Regel 23 (+26): letzte 30 % zum tiefen Ende gegen den Uhrzeigersinn, zum Ende zunehmend (wmax·u^pot).
    Mit druckfall: nur, wenn der Druck auf den letzten 30 % zum Ende hin fällt, und nur so weit, dass das neue Ende
    nicht in höheren Druck kommt (Winkel 100/66/33 %, sonst keine Biegung)."""
    out = []
    for a, p, st in alle:
        typen = ('kalt', 'warm', 'okkl') if mit_okkl else ('kalt', 'warm')
        if a not in typen or len(p) < 5:
            out.append((a, p, st)); continue
        p0 = float(F.probe(F.P, *F.rc(*p[0]))); p1 = float(F.probe(F.P, *F.rc(*p[-1])))
        if abs(p1 - p0) < 0.5:
            out.append((a, p, st)); continue
        vorw = p1 < p0
        q, s_ = (list(p), list(st)) if vorw else (list(p[::-1]), list(st[::-1]))
        if any(km_(q[-1], X) < 160 for X in fest):
            out.append((a, p, st)); continue
        s, X, Y, S_ = _resample(q, s_)
        L = s[-1]
        la0 = math.radians(float(np.mean(Y)))
        xy = np.c_[X * 111.2 * math.cos(la0), Y * 111.2]
        seg = np.diff(xy, axis=0); sm = 0.5 * (s[1:] + s[:-1])
        u = np.clip((sm - (1 - f) * L) / (f * L), 0, 1)
        pr = lambda lo, la: float(F.probe(F.P, *F.rc(lo, la)))  # noqa: E731
        j0 = int(np.searchsorted(s, (1 - f) * L))
        if druckfall and not (pr(X[j0], Y[j0]) - pr(X[-1], Y[-1]) >= 0.3):
            out.append((a, p, st)); extra.append(('kein Druckfall am Ende', a)); continue
        best = None
        for fak in ((1.0, 0.66, 0.33) if druckfall else (1.0,)):
            w = np.radians(wmax * fak) * u ** pot
            c, si = np.cos(w), np.sin(w)
            seg2 = np.c_[c * seg[:, 0] - si * seg[:, 1], si * seg[:, 0] + c * seg[:, 1]]
            xy2 = np.vstack([xy[0], xy[0] + np.cumsum(seg2, axis=0)])
            neu = list(zip(xy2[:, 0] / (111.2 * math.cos(la0)), xy2[:, 1] / 111.2))
            if not druckfall or pr(*neu[-1]) <= pr(X[-1], Y[-1]) + 0.05:
                best = (neu, fak); break
        if best is None:
            out.append((a, p, st)); extra.append(('Einbiegen würde in höheren Druck führen', a)); continue
        neu, fak = best; S_ = list(S_)
        out.append((a, neu if vorw else neu[::-1], S_ if vorw else S_[::-1]))
        extra.append(('eingedreht', a, round(L), 'km', round(wmax * fak), '°'))
    return out


def wind_quer(F, p):
    n = FR._links(p); v = []
    for k in range(0, len(p), max(1, len(p) // 20)):
        rc = F.rc(*p[k]); v.append(float(F.probe(F.U, *rc)) * n[k, 0] + float(F.probe(F.V, *rc)) * n[k, 1])
    return float(np.mean(v)) if v else 0.0


def theta_seite(F, p, km_off):
    th = gaussian_filter(F.the_roh, 3.0); n = FR._links(p); P_ = np.asarray(p, float); d = 0.0
    for k in range(0, len(p), max(1, len(p) // 20)):
        c = math.cos(math.radians(P_[k, 1]))
        ql = (P_[k, 0] + n[k, 0] * km_off / (111.2 * c), P_[k, 1] + n[k, 1] * km_off / 111.2)
        qr = (P_[k, 0] - n[k, 0] * km_off / (111.2 * c), P_[k, 1] - n[k, 1] * km_off / 111.2)
        d += float(F.probe(th, *F.rc(*ql))) - float(F.probe(th, *F.rc(*qr)))
    return d


def wind_seite(F, alle, punkte, vmin, kette, th_km, extra):
    """Regel 16 als Endprüfung: Die Symbole (Zugrichtung) zeigen immer zur Leeseite des 850-hPa-Querwinds.
    Zeigt eine Front gegen den Wind, wird sie umgedreht; ihr Typ folgt der Luftmasse auf der Leeseite
    (wärmer = Kaltfront, kälter = Warmfront). Mit kette=1 werden zusammenhängende Frontenketten gemeinsam gedreht,
    wenn der Wind über die ganze Kette (längengewichtet) gegen die Symbole weht; die Gegenläufigkeit bleibt dabei erhalten."""
    alle = list(alle)
    if kette:
        for k_ in ketten(alle):
            if len(k_) < 2: continue
            w = sum(FR.laenge(alle[i][1]) * wind_quer(F, alle[i][1]) for i, _ in k_) / max(sum(FR.laenge(alle[i][1]) for i, _ in k_), 1)
            if any(min(km_(alle[i][1][0], q), km_(alle[i][1][-1], q)) < 160 for i, _ in k_ for q in punkte): continue
            if w < -vmin:
                for i, _ in k_:
                    a, p, st = alle[i]; alle[i] = (a, list(p[::-1]), list(st[::-1]))
                extra.append(('Kette mit dem Wind gedreht', len(k_), round(w, 1)))
    in_kette = {i for k_ in ketten(alle) if len(k_) > 1 for i, _ in k_}
    for i, (a, p, st) in enumerate(alle):
        if a not in ('kalt', 'warm') or len(p) < 4 or i in in_kette: continue
        if any(min(km_(p[0], q), km_(p[-1], q)) < 160 for q in punkte): continue
        vq = wind_quer(F, p)
        if vq < -vmin:
            p2, st2 = list(p[::-1]), list(st[::-1])
            typ = 'kalt' if theta_seite(F, p2, th_km) > 0 else 'warm'      # Leeseite (jetzt links) wärmer = Kaltfront
            alle[i] = (typ, p2, st2)
            extra.append(('mit dem Wind gedreht', a, '->', typ, round(vq, 1), 'm/s', round(p[len(p) // 2][0], 1), round(p[len(p) // 2][1], 1)))
    return alle


def gw(A, S, N=None, T8=None, T2=None):
    """Gewichte: A (ÄPT-Gradient), S (Windsprung 850 hPa) fest, optional N (Niederschlag), T8/T2 (Temperaturgradient
    850 hPa/Boden) fest; die übrigen werden im alten Verhältnis auf den Rest verteilt. Summe = 1."""
    b = dict(T8=.20, T2=.20, W=.10, N=.10, V=.05)
    fest = dict(A=A, S=S); 
    for k, v in (('N', N), ('T8', T8), ('T2', T2)):
        if v is not None: fest[k] = v
    rest = 1 - sum(fest.values()); frei = {k: v for k, v in b.items() if k not in fest}; alt = sum(frei.values())
    out = {k: round(v * rest / alt, 3) for k, v in frei.items()}; out.update(fest); return out

def verbinden(alle, punkte, dmax, gleich, extra):
    """Regel 28: Liegt vor dem freien Ende einer Front in gleicher Ausrichtung (±25°) eine weitere Front, deren Ende
    zurück zeigt, werden beide über einen weichen Bogen verbunden. Gleicher Typ: eine Front; verschiedene: Übergang."""
    def richtung(p, ende):
        q = p[::-1] if ende == 0 else p
        dd = FR._dist(q); j = int(np.searchsorted(dd, max(dd[-1] - 150, 0)))
        xy = np.array(FR._xy([q[j], q[-1]])); v = xy[1] - xy[0]; n = np.hypot(*v)
        return v / n if n > 0 else None
    for _ in range(20):
        kand = []
        for i, e in enumerate(alle):
            if e[0] not in ('kalt', 'warm', 'okkl'): continue
            for ei in (0, 1):
                E1 = e[1][0] if ei == 0 else e[1][-1]
                if any(km_(E1, q) < 160 for q in punkte): continue
                r1 = richtung(e[1], ei)
                if r1 is None: continue
                for j, g in enumerate(alle):
                    if j == i or g[0] not in ('kalt', 'warm', 'okkl'): continue
                    if gleich and g[0] != e[0]: continue
                    for ej in (0, 1):
                        E2 = g[1][0] if ej == 0 else g[1][-1]
                        d = km_(E1, E2)
                        if d < 150 or d > dmax or any(km_(E2, q) < 160 for q in punkte): continue   # kürzere Lücken stammen aus den Regeln (Teilungen, 2×55 km)
                        v = np.array(FR._xy([E1, E2])); v = (v[1] - v[0]) / max(np.hypot(*(v[1] - v[0])), 1e-9)
                        r2 = richtung(g[1], ej)
                        if r2 is None: continue
                        if v @ r1 < math.cos(math.radians(25)) or (-v) @ r2 < math.cos(math.radians(25)): continue
                        kand.append((d, i, ei, j, ej))
        if not kand: break
        d, i, ei, j, ej = min(kand)
        a, p, sa = alle[i]; b, q, sb = alle[j]
        sa = list(sa) if len(sa) == len(p) else [float(np.mean(sa))] * len(p)
        sb = list(sb) if len(sb) == len(q) else [float(np.mean(sb))] * len(q)
        P1 = list(p) if ei == 1 else list(p[::-1]); S1 = sa if ei == 1 else sa[::-1]          # endet an E1
        P2 = list(q) if ej == 0 else list(q[::-1]); S2 = sb if ej == 0 else sb[::-1]          # beginnt an E2
        # Hermite-Brücke
        A_, B_ = np.array(P1[-1]), np.array(P2[0])
        ha = np.array(P1[-1]) - np.array(P1[max(0, len(P1) - 4)]); hb = np.array(P2[min(3, len(P2) - 1)]) - np.array(P2[0])
        ha /= max(np.hypot(*ha), 1e-9); hb /= max(np.hypot(*hb), 1e-9); sc = np.hypot(*(B_ - A_))
        br = []
        for t in np.linspace(0, 1, max(3, int(d / 30)) + 1)[1:-1]:
            h00, h10, h01, h11 = 2*t**3-3*t**2+1, t**3-2*t**2+t, -2*t**3+3*t**2, t**3-t**2
            br.append(tuple(h00 * A_ + h10 * ha * sc + h01 * B_ + h11 * hb * sc))
        sbr = list(np.linspace(S1[-1], S2[0], len(br) + 2)[1:-1])
        rest = [x for n, x in enumerate(alle) if n not in (i, j)]
        if a == b:
            rest.append((a, P1 + br + P2, S1 + sbr + S2))
        else:
            m = len(br) // 2
            rest += [(a, P1 + br[:m + 1], S1 + sbr[:m + 1]), (b, br[m:] + P2, sbr[m:] + S2)]
        alle = rest
        extra.append(('verbunden (fluchtend)', a, b, round(d), 'km'))
    return alle

def _schnitt(a, b, c, d):
    """Schnittpunkt der Strecken a-b und c-d (lon/lat, kleinräumig eben), sonst None."""
    r = (b[0] - a[0], b[1] - a[1]); s = (d[0] - c[0], d[1] - c[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-12: return None
    t = ((c[0] - a[0]) * s[1] - (c[1] - a[1]) * s[0]) / den
    v = ((c[0] - a[0]) * r[1] - (c[1] - a[1]) * r[0]) / den
    if 0 <= t <= 1 and 0 <= v <= 1: return t, v
    return None

def _pkt_strecke(q, a, b):
    """Abstand Punkt–Strecke in km (örtlich eben)."""
    c = math.cos(math.radians(q[1]))
    ax, ay = (a[0] - q[0]) * 111.2 * c, (a[1] - q[1]) * 111.2
    bx, by = (b[0] - q[0]) * 111.2 * c, (b[1] - q[1]) * 111.2
    dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy
    t = 0.0 if L2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / L2))
    return math.hypot(ax + t * dx, ay + t * dy)

def _abst_linie(q, P):
    return min(_pkt_strecke(q, P[k], P[k + 1]) for k in range(len(P) - 1)) if len(P) > 1 else km_(q, P[0])

def abstand_regel(alle, anker, dmin, extra, rand_km=30.0, knoten_km=60.0, min_km=150.0):
    """Regel 25 (neu): Zwei Fronten kommen sich nirgends näher als dmin km – damit sind Kreuzungen, Überlagerungen und
    Berührungen ausgeschlossen. Ausnahmen (erlaubte Anschlüsse): (a) beide Fronten enden am selben Wellen-/
    Okklusionspunkt bzw. Tiefkern (Umkreis knoten_km), (b) zwei Enden berühren sich (Übergang Warm/Kalt, ≤ 60 km).
    Sonst wird von der schwächeren Front (Länge × Stärke) jedes Stück gestrichen, das zu nah liegt, plus rand_km
    Rand; Reste unter min_km entfallen. Wiederholt, bis keine Verletzung bleibt."""
    def norm(e):
        a, p, st = e
        st = list(st) if len(st) == len(p) else list(np.interp(np.linspace(0, 1, len(p)), np.linspace(0, 1, max(len(st), 1)), st if len(st) else [0.5]))
        s, X, Y, S_ = _resample(list(p), st, 15.0)
        return (a, list(zip(X, Y)), list(S_))
    alle = [norm(e) if len(e[1]) >= 2 else e for e in alle]
    for runde in range(60):
        geaendert = False
        for i in range(len(alle)):
            for j in range(len(alle)):
                if i == j or i >= len(alle) or j >= len(alle): continue
                A_, B_ = alle[i], alle[j]
                if len(A_[1]) < 2 or len(B_[1]) < 2: continue
                gA, gB = FR._gewicht(FR._norm(A_)), FR._gewicht(FR._norm(B_))
                if gA > gB or (gA == gB and i < j): continue          # A_ ist die schwächere
                P, Q = A_[1], B_[1]
                # Knoten, an denen beide enden
                frei_um = []
                for X in anker:
                    if min(km_(P[0], X), km_(P[-1], X)) <= knoten_km and min(km_(Q[0], X), km_(Q[-1], X)) <= knoten_km:
                        frei_um.append(X)
                if {A_[0], B_[0]} == {'warm', 'kalt'}:          # nur der Übergang Warm↔Kalt darf Ende an Ende liegen
                    for ea in (P[0], P[-1]):
                        for eb in (Q[0], Q[-1]):
                            if km_(ea, eb) <= 60: frei_um.append(ea)
                zu_nah = np.array([_abst_linie(q, Q) < dmin and not any(km_(q, X) <= knoten_km for X in frei_um) for q in P])
                # echte Schnittpunkte sind nie erlaubt – außer zwei Enden treffen sich (≤ 30 km von beiden Enden)
                for ia in range(len(P) - 1):
                    for jb in range(len(Q) - 1):
                        r = _schnitt(P[ia], P[ia + 1], Q[jb], Q[jb + 1])
                        if r is None: continue
                        x = (P[ia][0] + r[0] * (P[ia + 1][0] - P[ia][0]), P[ia][1] + r[0] * (P[ia + 1][1] - P[ia][1]))
                        if min(km_(x, P[0]), km_(x, P[-1])) <= 30 and min(km_(x, Q[0]), km_(x, Q[-1])) <= 30: continue
                        zu_nah[ia] = zu_nah[ia + 1] = True
                if not zu_nah.any(): continue
                dd = FR._dist(P); weg = np.zeros(len(P), bool)
                for k in np.nonzero(zu_nah)[0]:
                    weg |= np.abs(dd - dd[k]) <= rand_km
                stuecke, cur = [], []
                for k in range(len(P)):
                    if weg[k]:
                        if cur: stuecke.append(cur); cur = []
                    else: cur.append(k)
                if cur: stuecke.append(cur)
                neu = [(A_[0], [P[k] for k in c], [A_[2][k] for k in c]) for c in stuecke if len(c) >= 2 and dd[c[-1]] - dd[c[0]] >= min_km]
                alle = [e for n, e in enumerate(alle) if n != i] + neu
                extra.append(('Abstand', A_[0], 'zu', B_[0], f'{int(zu_nah.sum() * 15)} km zu nah', f'{len(neu)} Rest'))
                geaendert = True
                break
            if geaendert: break
        if not geaendert: break
    return alle

def knoten_regel(alle, ys, extra, r_km=100.0, ab_km=150.0):
    """An einem Wellenpunkt höchstens eine Warm- und eine Kaltfront: Warmfront = Ast am weitesten nach Osten,
    Kaltfront = Ast am weitesten nach Südwesten/Westen; jeder weitere Ast wird vom Punkt gelöst (ab_km gekürzt)."""
    for (_, Y, _) in ys:
        aeste = []
        for i, e in enumerate(alle):
            if e is None or len(e[1]) < 2: continue
            if e[0] == 'okkl' and min(km_(e[1][0], Y), km_(e[1][-1], Y)) <= r_km:      # an einer Welle keine Okklusion
                a, pp, st = vom_punkt(e, Y); j = int(np.searchsorted(FR._dist(pp), ab_km))
                alle[i] = (a, pp[j:], st[j:]) if len(pp) - j > 3 else None
                extra.append(('Knoten: Okklusion vom Wellenpunkt gelöst',)); continue
            if e[0] not in ('kalt', 'warm'): continue
            if min(km_(e[1][0], Y), km_(e[1][-1], Y)) <= r_km:
                a, pp, st = vom_punkt(e, Y); aeste.append((i, a, pp, st))
        for typ, wert in (('warm', lambda pp: pp[-1][0] - Y[0]), ('kalt', lambda pp: -(pp[-1][0] - Y[0]) - (Y[1] - pp[-1][1]) * 0.5)):
            t = [x for x in aeste if x[1] == typ]
            if len(t) < 2: continue
            t.sort(key=lambda x: -wert(x[2]))
            for i, a, pp, st in t[1:]:
                j = int(np.searchsorted(FR._dist(pp), ab_km))
                alle[i] = (a, pp[j:], st[j:]) if len(pp) - j > 3 else None
                extra.append(('Knoten: zweite', typ, 'vom Wellenpunkt gelöst'))
    return [e for e in alle if e]


def bandaeste(F, alle, xs, ys, extra):
    """Regenband-Äste (W20/W21.5, verallgemeinert): an jedem Wellenpunkt nördlich 45° N wird versucht, eine Warmfront
    entlang des Niederschlagsbandes nach Osten zu legen. Angenommen nur, wenn sie an eine Okklusion anschließt (Anschluss = Okklusionspunkt) und nicht über weite Strecken neben einer vorhandenen Front herläuft."""
    xs, ys = list(xs), list(ys)
    for Y in sorted([tuple(q[1]) for q in ys if q[1][1] > 45], key=lambda q: q[0]):
        pts, ziel = regenband(F, alle, Y, extra)
        if not ziel or len(pts) < 6 or alle[ziel[0]][0] != 'okkl':      # nur Anschluss an eine Okklusion (wie x4)
            continue
        dd = FR._dist(pts); innen = [q for q, d in zip(pts, dd) if 150 < d < dd[-1] - 250]
        andere = [s for k, e in enumerate(alle) if k not in set(aeste_an(alle, Y, 60)) for s in e[1][::2]]
        if innen and andere and np.mean([min(km_(q, s) for s in andere) < 120 for q in innen]) > 0.3:
            extra.append(('Regenband-Ast verworfen (liegt neben vorhandener Front)', Y)); continue
        Rs_ = gaussian_filter(F.R, 1.2)
        neu_ast = ('warm', pts, [float(np.clip(F.probe(Rs_, *F.rc(*q)) / 0.3, .3, .8)) for q in pts])
        for k in aeste_an(alle, Y):
            a, pp, st = vom_punkt(alle[k], Y)
            if a == 'warm' and pp[-1][0] > Y[0] - 1:
                j = int(np.searchsorted(FR._dist(pp), 200))
                alle[k] = ('warm', pp[j:], st[j:]) if len(pp) - j > 3 else None
        alle = [e for e in alle if e]
        xs.append((1.0, pts[-1], 'Anschluss Regenband'))
        alle.append(neu_ast)
    return alle, xs, ys


def regeln(F, alle, xs, ys, anzeige):
    global DRUCK
    DRUCK = [k for k in (anzeige or []) if 't' in k and 'lon' in k]
    for k in DRUCK:
        k.setdefault('klar', 0.0); k.setdefault('hpa', 1013)
    p = P
    anker = [(k['lon'], k['lat']) for k in DRUCK if k['t'] == 'T'] + [q[1] for q in xs] + [q[1] for q in ys]
    wl = [q[1] for q in ys]
    FR.P.update(REGEL4=False, WELLE_KM=p['WELLE_KM'], AST_KM=p['AST_KM'], LUECKE=55.0)
    alle, info = FR.anwenden(alle, anker, wellen=wl)
    for _ in range(2):
        if sum(FR.pruefen(alle, anker, wl).values()) == 0: break
        alle, i2 = FR.anwenden(alle, anker, wellen=wl); info += i2
    extra = []
    Rs = gaussian_filter(F.R, 1.2); Rn = Rs / max(float(np.percentile(Rs[F.ok], 97)), 1e-6)
    gx_, gy_ = F.grad(gaussian_filter(F.the_roh, AEPT_SIG[0])); G_ = np.hypot(gx_, gy_); G_ /= max(float(np.percentile(G_[F.ok], 95)), 1e-9)
    SG = np.clip(G_, 0, 1) + np.clip(Rn, 0, 1)
    sig = lambda lo, la: float(F.probe(SG, *F.rc(lo, la)))  # noqa: E731
    alle, i3 = bruecke(F, alle, ys, p['BRUECKE'], sig); extra += i3
    x_vor = [q[1] for q in xs]
    alle, xs, ys = bandaeste(F, alle, xs, ys, extra)
    for X4 in [q[1] for q in xs if q[2] == 'Anschluss Regenband']:
        alle, _ = nachdruck(F, alle, X4, p['DRUCK_DP'], extra)
        if x_vor:
            alle = okkl_rest_warm(alle, X4, min(x_vor, key=lambda q: km_(q, X4)), extra)
    punkte = [q[1] for q in xs] + [q[1] for q in ys]
    alle = verbinden(alle, punkte, p['VERB_KM'], p.get('VERB_GLEICH'), extra)
    alle, umg = windregel(F, alle, punkte, p['WIND'], p.get('WIND_FREI'), extra)
    th = gaussian_filter(F.the_roh, 3.0)
    theta = lambda lo, la: float(F.probe(th, *F.rc(lo, la)))  # noqa: E731
    ziel = [i for i, e in enumerate(alle) if e[0] == 'kalt' and i in umg]
    if ziel:
        sub = FR.kaltfront_bogen(FR.ausrichten([alle[i] for i in ziel], theta), fest=punkte)
        for i, e in zip(ziel, sub): alle[i] = e
    alle = stroemungsbogen(F, alle, punkte, p['STROM'], extra, nur=set(umg))
    alle = weicher_bogen(alle, punkte, p['BOGEN_KM'], extra)
    alle = okkl_links(F, alle, [q[1] for q in xs], p['LINKS'], p.get('NUR_X'), extra)
    alle, xs = x_bogen(alle, xs, p['XBOGEN'], p['XFEST'], extra)
    alle = knick(alle, p['KNICK'], p['KNICK_ART'], [q[1] for q in xs] + [q[1] for q in ys], extra)
    anker2 = [(k['lon'], k['lat']) for k in DRUCK if k['t'] == 'T'] + [q[1] for q in xs] + [q[1] for q in ys]
    alle = drehung_begrenzen(alle, anker2, p['DREH_MAX'], p.get('DREH_GLATT'), extra)
    alle = eindrehen(F, alle, [q[1] for q in xs] + [q[1] for q in ys], p['DR_W'], p['DR_P'], p.get('DR_OKKL'), extra, druckfall=p.get('DRUCKFALL'))
    alle = verstaerken(alle, anker2, p['VERST'], extra)
    alle = knoten_regel(alle, ys, extra)
    alle = abstand_regel(alle, anker2, p['ABST'], extra)
    alle = gegenlaeufig(F, alle, [])
    alle = okkl_wie_kalt(alle, xs)
    alle = wind_seite(F, alle, [q[1] for q in xs] + [q[1] for q in ys], p['WSEITE'], p.get('WKETTE'), p.get('TH_KM', 300), extra)
    xs = sorted(xs, key=lambda q: q[1][0]); ys = sorted(ys, key=lambda q: q[1][0])
    LETZTE[:] = extra
    return alle, xs, ys


LETZTE = []


# Verfahren W33.6 (abgenommen 29.12.2026): Gewichte ÄPT 0,30 · Windsprung 0,15 · Temperatur 850 hPa 0,25 · Boden 0,10,
# Krümmungen halbiert, Einbiegen nur bei Druckfall, fluchtende Fronten verbinden, Knotenregel, Abstandsverfahren 45 km.
P["GEW"] = gw(.30, .15, T8=.25, T2=.10)
P.update(DR_W=30, STROM=0.08, LINKS=0.05, VERB_KM=400, DRUCKFALL=1, ABST=45)


def nach_glaettung(lin, anker, ys_punkte):
    """Nach der zeitlichen Glättung: Knotenregel und Abstandsverfahren noch einmal, damit sich auch die geglätteten
    Fronten nicht kreuzen. ys_punkte: [(lon, lat)] der Wellenpunkte, anker: Tiefkerne + alle Punkte."""
    ex = []
    lin = [e for e in lin if len(e[1]) >= 2]
    lin = knoten_regel(lin, [(1.0, tuple(y), '') for y in ys_punkte], ex)
    return abstand_regel(lin, [tuple(a) for a in anker], P['ABST'], ex)
