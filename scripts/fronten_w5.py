"""Frontenverfahren W5.1 (abgenommen 27.12.2026), aufbauend auf K4.7.3:
- Tief-/Hochkerne neu (auch schwache, mit Klarheit), reife Tiefs (<= 990 hPa, Klarheit >= 4)
- Wellenpunkte (y): schwache Tiefs bzw. Druckminima auf Fronten im Niederschlag
- Okklusionspunkte (x): an der Warmfront reifer Tiefs dort, wo die ÄPT ringsum in >= 220° niedriger ist und die
  Intensität (Luftmassengegensatz x Wetteraktivität) mind. 25 % unter dem Höchstwert liegt; dann in den stärksten
  Niederschlag im Umkreis von 200 km in Richtung Tief verschoben
- Okklusion folgt dem Niederschlagsband und dreht zyklonal; Okklusion und Kaltfront im weichen Bogen
- Anziehung der Fronten an x und y, Kaltfront vom Okklusionspunkt zur Welle, Warmfrontteil an Wellen
- Drehströmung gegen den Uhrzeigersinn, Zugrichtung nicht gegen den 850-hPa-Wind
- Strichstärke mit der Wetteraktivität abgeschwächt
Aus dem Sandkasten (kerne2.py, punkte3.py, wellen_fronten.py) zusammengeführt, ohne Zeichenteil.
"""
import math
import numpy as np
from scipy.ndimage import gaussian_filter, minimum_filter, maximum_filter
import fronten_demo as FD
from fronten_demo import laenge
import fronten_runde6 as R6
import fronten_runde8 as R8

F = LIN = KERN = TIEFS = REIF = Rs = GN = T2 = None
GEW = {"A": .30, "T8": .20, "T2": .20, "W": .10, "N": .10, "S": .05, "V": .05}

def _km(a, b):
    la = math.radians((a[1] + b[1]) / 2)
    return 6371 * math.radians(math.hypot((a[0] - b[0]) * math.cos(la), a[1] - b[1]))

def _pkm(p, dx, dy):
    return (p[0] + dx / (111.32 * math.cos(math.radians(p[1]))), p[1] + dy / 110.57)

def kerne_suchen(F, sigma=1.0, fenster=7, min_klar=0.4):
    P = gaussian_filter(F.P, sigma)
    out = []
    for art, ext, vz in (("T", minimum_filter, 1.0), ("H", maximum_filter, -1.0)):
        kand = np.argwhere((P == ext(P, size=fenster)) & F.ok)
        for r, c in kand:
            if not (2 < r < P.shape[0] - 3 and 2 < c < P.shape[1] - 3): continue
            q = (float(F.lo[r, c]), float(F.la[r, c])); pk = float(P[r, c])
            ring = []
            for w in range(0, 360, 15):
                for d in (250, 300, 350):
                    rr, cc = F.rc(*_pkm(q, d * math.cos(math.radians(w)), d * math.sin(math.radians(w))))
                    if 0 <= rr < P.shape[0] - 1 and 0 <= cc < P.shape[1] - 1:
                        ring.append(F.probe(P, rr, cc))
            if len(ring) < 30: continue
            ring = np.array(ring)
            tiefe = vz * (ring.mean() - pk)
            geschl = float(np.mean(vz * (ring - pk) > 0.3))
            klar = tiefe * geschl
            if klar >= min_klar:
                out.append({"t": art, "lon": q[0], "lat": q[1], "hpa": round(pk), "klar": round(float(klar), 2),
                            "tiefe": round(float(tiefe), 1), "geschlossen": round(geschl, 2)})
    # Doppelte zusammenfassen
    out.sort(key=lambda k: -k["klar"]); fertig = []
    for k in out:
        if all(_km((k["lon"], k["lat"]), (o["lon"], o["lat"])) > 300 or o["t"] != k["t"] for o in fertig):
            fertig.append(k)
    return fertig


def _km(a, b):
    la = math.radians((a[1] + b[1]) / 2)
    return 6371 * math.radians(math.hypot((a[0] - b[0]) * math.cos(la), a[1] - b[1]))


def _pkm(p, dx, dy):
    return (p[0] + dx / (111.32 * math.cos(math.radians(p[1]))), p[1] + dy / 110.57)


def buchstabengroesse(klar):
    """12 pt (schwach, 0,4 hPa) bis 34 pt (sehr klar, ab 8 hPa)."""
    return float(12 + 22 * np.clip(math.log(max(klar, 0.4) / 0.4) / math.log(20), 0, 1))


def im_niederschlag(q, km_=60, schwelle=0.1):
    return max(F.probe(Rs, *F.rc(*FD._pkm(q, dx, dy))) for dx in (-km_, 0, km_) for dy in (-km_, 0, km_)) >= schwelle

def front_abstand(q):
    return min(min(F.km(q, x) for x in p) for a, p in LIN)

def wellen():
    k = []
    # (1) geschlossene, auch schwache Tiefkerne auf oder an einer Front, im Niederschlag
    for t in TIEFS:
        q = (t["lon"], t["lat"])
        if t in REIF: continue
        if front_abstand(q) < 200 and im_niederschlag(q):
            k.append((1.0 + t["klar"], q, f'Kern {t["hpa"]} hPa, Klarheit {t["klar"]}'))
    # (2) offene Wellen: Druckminimum entlang einer Front (Tiefe ≥ 0,3 hPa gegenüber ±250 km), im Niederschlag,
    #     und die Front ist dort zum Tief hin gebogen (Isobarenkrümmung positiv)
    for a, p in LIN:
        if a == "okkl" or len(p) < 9: continue
        pr = [F.probe(F.P, *F.rc(*q)) for q in p]
        d = np.concatenate([[0], np.cumsum([F.km(p[i - 1], p[i]) for i in range(1, len(p))])])
        for i in range(len(p)):
            nb = [j for j in range(len(p)) if 150 < abs(d[j] - d[i]) < 300]
            links = [pr[j] for j in nb if d[j] < d[i]]; rechts = [pr[j] for j in nb if d[j] > d[i]]
            if not links or not rechts: continue
            tiefe = min(min(links), min(rechts)) - pr[i]
            if tiefe >= 0.3 and pr[i] == min(pr[max(0, i - 3):i + 4]) and im_niederschlag(p[i]) \
                    and F.probe(F.LAP, *F.rc(*p[i])) > 0:
                k.append((0.5 + tiefe, p[i], f'offene Welle, {tiefe:.1f} hPa tiefer als die Front daneben'))
    return k

def okklusionen():
    """Je reifem Tief genau ein Okklusionspunkt: der stärkste Trogtreffpunkt auf einer Front, im Niederschlag,
    250–1100 km vom Kern."""
    L = gaussian_filter(F.LAP, 1.0); k = []
    kand = []
    for r, c in np.argwhere((L == maximum_filter(L, size=9)) & (L > np.percentile(L, 80)) & F.ok):
        q = (float(F.lo[r, c]), float(F.la[r, c]))
        if front_abstand(q) > 150 or not im_niederschlag(q): continue
        if q[0] < -22.0 or q[0] > 43.5 or q[1] > 69.8 or q[1] < 30.5: continue     # nicht am Kartenrand
        if any(F.km(q, (s["lon"], s["lat"])) < 250 for s in TIEFS): continue
        kand.append((float(L[r, c]), q))
    for t in REIF:
        T = (t["lon"], t["lat"])
        c = [(w, q) for w, q in kand if 250 < F.km(q, T) < 1100 and
             min(REIF, key=lambda s: F.km(q, (s["lon"], s["lat"]))) is t]
        if c:
            w, q = max(c)
            k.append((w, q, f'Trogtreffpunkt, {round(F.km(q, T))} km vom T{t["hpa"]}'))
    return k

def entdoppeln(kand, km_=250):
    out = []
    for w, q, txt in sorted(kand, key=lambda t: -t[0]):
        if all(F.km(q, o[1]) > km_ for o in out): out.append((w, q, txt))
    return out

def nordsued(liste):
    return sorted(liste, key=lambda t: (-round(t[1][1] / 3), t[1][0]))



def punkte():
    ys = nordsued(entdoppeln(wellen()))
    xs = nordsued([x for x in entdoppeln(okklusionen()) if all(F.km(x[1], y[1]) > 250 for y in ys)])
    return xs, ys

def tief_zu(q):
    return min(REIF, key=lambda t: F.km(q, (t["lon"], t["lat"])))

def okklusion_zum_punkt(T, X, dreh=25.0, anzug_ab=0.0):
    """Vom Kern T zum Okklusionspunkt X: aus 12 Startrichtungen dem Niederschlagsband folgen (Spirale nur nach außen,
    wie in L1). Gewählt wird die Spur mit dem meisten Niederschlag, die X bis auf 200 km nahekommt; ab dort wird sie
    an X herangezogen. Findet sich keine, verbindet ein ruhiger Bogen Kern und X."""
    best = None
    for r0 in range(0, 360, 30):
        r = math.radians(r0); e = T; spur = [T]; summe = 0.0; luecke = 0
        for _ in range(120):
            dmax = max(F.km(x, T) for x in spur)
            kand = []
            for dg in np.arange(-dreh, 0.2 * dreh + 0.1, dreh / 5):      # nach außen nur im Uhrzeigersinn drehen
                rr = r + math.radians(dg)
                q = FD._pkm(e, 30 * math.cos(rr), 30 * math.sin(rr))
                if F.km(q, T) < dmax - 30: continue
                if len(spur) > 4 and min(F.km(q, x) for x in spur[:-3]) < 25: continue
                kand.append((F.probe(Rs, *F.rc(*q)), q, rr))
            if not kand: break
            s_, e, r = max(kand, key=lambda t: t[0])
            luecke = 0 if s_ > 0.1 else luecke + 1
            if luecke > 2: break
            spur.append(e); summe += s_
            if F.km(e, X) < 200 and F.km(e, T) > 0.6 * F.km(X, T):
                if best is None or summe / len(spur) > best[0]: best = (summe / len(spur), spur + [X])
                break
    if best:
        return R8.glaetten(F, best[1], sigma_km=60.0)
    return R6._bezier_an(F, [T, FD._pkm(T, 1, 1)], X, am_ende=True, anker_km=100)

BELEGT = []

def anziehen(lin, P_, reichweite):
    """An Punkt P_ je eine Warm- und eine Kaltfront ansetzen. Enden, die schon an einem anderen Punkt hängen,
    bleiben dort (gesperrt)."""
    lin = [list(x) for x in lin]
    def frei(q): return all(F.km(q, b) > 60 for b in BELEGT)
    for typ in ("warm", "kalt"):
        best = None
        for i, (a, p) in enumerate(lin):
            if a != typ: continue
            for am_ende in (True, False):
                e_ = p[-1] if am_ende else p[0]
                d = F.km(e_, P_)
                if d < reichweite and frei(e_) and (best is None or d < best[0]): best = (d, i, am_ende, None)
            k = min(range(len(p)), key=lambda k: F.km(p[k], P_))
            dk = F.km(p[k], P_)
            if not (frei(p[0]) and frei(p[-1])): continue          # hängt schon an einem Punkt: nicht zerschneiden
            if 2 < k < len(p) - 3 and dk < 250 and (best is None or dk + 50 < best[0]):
                best = (dk, i, None, k)
        if not best: continue
        d, i, am_ende, k = best
        p = lin[i][1]
        if k is not None:                                  # Front an der nächsten Stelle trennen
            a_, b_ = p[:k + 1], p[k:]
            lang, kurz = (a_, b_) if laenge(F, a_) >= laenge(F, b_) else (b_, a_)
            am_ende = lang is a_
            p = lang
            if laenge(F, kurz) > 300: lin.append([typ, kurz if lang is b_ else kurz[::-1], ])
        if d > 5:
            p = R6._bezier_an(F, p, P_, am_ende=am_ende, anker_km=200)
        lin[i][1] = p
    BELEGT.append(P_)
    return [tuple(x) for x in lin]

def rueckseite_warm(lin, Y):
    """Wellenpunkt ohne Warmfront: letztes Stück der von polwärts kommenden Kaltfront wird rückläufige Warmfront."""
    an = [(i, F.km(p[-1], Y) < F.km(p[0], Y)) for i, (a, p) in enumerate(lin)
          if min(F.km(p[0], Y), F.km(p[-1], Y)) < 60 and a in ("kalt", "warm")]
    if any(lin[i][0] == "warm" for i, _ in an) or len(an) < 2: return lin
    # die Front, deren anderes Ende am weitesten polwärts liegt
    def anderes(i, am_ende): return lin[i][1][0] if am_ende else lin[i][1][-1]
    i, am_ende = max(an, key=lambda t: anderes(*t)[1])
    p = lin[i][1] if am_ende else lin[i][1][::-1]           # p endet an Y
    d = np.concatenate([[0], np.cumsum([F.km(p[k - 1], p[k]) for k in range(1, len(p))])])
    k = int(np.searchsorted(d, d[-1] - 300))
    if k < 2: return lin
    lin = list(lin)
    lin[i] = ("kalt", p[:k + 1]); lin.append(("warm", p[k:]))
    return lin

def warmteil_suchen(lin, Y, max_km=900.0):
    """Wellenpunkt ohne Warmfront: vom Punkt aus der Luftmassengrenze (ÄPT-Drängung) im Niederschlagsband folgen
    (nicht in Richtung der schon ansetzenden Kaltfront) – das wird der Warmfrontteil der Welle."""
    an = [p for a, p in lin if min(F.km(p[0], Y), F.km(p[-1], Y)) < 60]
    if any(a == "warm" and min(F.km(p[0], Y), F.km(p[-1], Y)) < 60 for a, p in lin): return lin
    sperr = []
    for p in an:
        q = p[1] if F.km(p[0], Y) < 60 else p[-2]
        sperr.append(math.atan2(q[1] - Y[1], (q[0] - Y[0]) * math.cos(math.radians(Y[1]))))
    best = None
    for r0 in range(0, 360, 20):
        r = math.radians(r0)
        if any(abs((r - w + math.pi) % (2 * math.pi) - math.pi) < math.radians(70) for w in sperr): continue
        e, spur, summe, luecke = Y, [Y], 0.0, 0
        while laenge(F, spur) < max_km:
            kand = []
            for dg in (-15, -7.5, 0, 7.5, 15):
                rr = r + math.radians(dg); q = FD._pkm(e, 30 * math.cos(rr), 30 * math.sin(rr))
                kand.append((F.probe(GN, *F.rc(*q)) + 0.4 * min(F.probe(Rs, *F.rc(*q)), 1.0), q, rr))
            s_, e, r = max(kand, key=lambda t: t[0])
            luecke = 0 if F.probe(Rs, *F.rc(*e)) > 0.1 else luecke + 1
            if luecke > 3: break
            spur.append(e); summe += s_
        andere = [p for a, p in lin]
        parallel = np.mean([min(min(F.km(q, x) for x in p_[::2]) for p_ in andere) < 150 for q in spur[3:]]) if andere and len(spur) > 4 else 0
        if len(spur) > 10 and parallel < 0.4 and (best is None or summe / len(spur) > best[0]): best = (summe / len(spur), spur)
    if best and laenge(F, best[1]) >= 300:
        WARMTEIL.append((tuple(round(v, 1) for v in Y), round(laenge(F, best[1]))))
        return list(lin) + [("warm", R8.glaetten(F, best[1], sigma_km=60.0))]
    return lin
WARMTEIL = []

def kalt_zur_welle(lin, X, ys, max_km=1000.0, warm_km=150.0):
    """Hat ein Okklusionspunkt keine Kaltfront, führt eine Kaltfront von dort zum nächsten Wellenpunkt
    (Niederschlag + Anziehung). Das letzte Stück vor dem Wellentief ist rückläufige Warmfront."""
    if any(a == "kalt" and min(F.km(p[0], X), F.km(p[-1], X)) < 60 for a, p in lin): return lin
    kand = [y for w, y, txt in ys if F.km(y, X) < max_km]
    if not kand: return lin
    Y = min(kand, key=lambda y: F.km(y, X))
    # Die Kaltfront verlässt den Okklusionspunkt zur äquatorwärtigen Seite (vom Tief weg) und biegt erst dann
    # zum Wellentief ein (Anziehung wächst mit dem Weg)
    t = tief_zu(X); T = (t["lon"], t["lat"])
    r_weg = math.atan2(X[1] - T[1], (X[0] - T[0]) * math.cos(math.radians(T[1])))
    r = r_weg - math.radians(60)                         # vom Tief weg, nach rechts gedreht (äquatorwärts)
    e, spur = X, [X]; d0 = F.km(X, Y)
    for _ in range(90):
        if F.km(e, Y) < 40: break
        rz = math.atan2(Y[1] - e[1], (Y[0] - e[0]) * math.cos(math.radians(e[1])))
        zug = 0.3 + 1.5 * min(1.0, laenge(F, spur) / max(d0, 1))
        best = None
        for dg in (-20, -10, 0, 10, 20):
            rr = r + math.radians(dg); q = FD._pkm(e, 30 * math.cos(rr), 30 * math.sin(rr))
            sc = 0.6 * min(F.probe(Rs, *F.rc(*q)), 1.0) + 0.6 * F.probe(GN, *F.rc(*q)) + zug * math.cos(rr - rz)
            if best is None or sc > best[0]: best = (sc, q, rr)
        _, e, r = best; spur.append(e)
    spur.append(Y); spur = R8.glaetten(F, spur, sigma_km=50.0)
    d = np.concatenate([[0], np.cumsum([F.km(spur[k - 1], spur[k]) for k in range(1, len(spur))])])
    k = int(np.searchsorted(d, d[-1] - warm_km))
    ZURWELLE.append((tuple(round(v, 1) for v in X), tuple(round(v, 1) for v in Y), round(d[-1])))
    out = list(lin) + [("kalt", spur[:k + 1])]
    GESCHUETZT.append(spur[len(spur[:k + 1]) // 2])
    if len(spur) - k >= 3:
        out.append(("warm", spur[k:])); GESCHUETZT.append(spur[(k + len(spur)) // 2])
    return out
GESCHUETZT = []
ZURWELLE = []

def zirkulation(lin, km_=None):
    """Um jedes Tief läuft die Strömung gegen den Uhrzeigersinn. Nahe einem Tief (bis 600 km) zieht eine Front also in
    Richtung dieser Drehströmung: Danach wird die Symbolseite gesetzt; zeigen die Symbole dann zur wärmeren Seite, ist
    es eine Kaltfront, sonst eine Warmfront."""
    km_ = km_ or ZIRK_KM
    th = gaussian_filter(F.the_roh, 2.0)
    tiefs = [t for t in TIEFS if t["hpa"] <= 1010]
    out = []
    for e in lin:
        a, p = e[0], list(e[1])
        if a == "okkl" or len(p) < 4: out.append(e); continue
        stimme, gew_, warm = 0.0, 0.0, 0.0
        for k in range(0, len(p), 2):
            t = min(tiefs, key=lambda t: F.km(p[k], (t["lon"], t["lat"])))
            T = (t["lon"], t["lat"]); dk = F.km(p[k], T)
            if dk > km_ or dk < 60: continue
            w = 1 - dk / km_
            rx = (p[k][0] - T[0]) * math.cos(math.radians(T[1])); ry = p[k][1] - T[1]
            tx, ty = -ry, rx                                # gegen den Uhrzeigersinn
            nx, ny = FD._normale(p, k)                     # Symbolseite (links)
            n_ = math.hypot(tx, ty) or 1
            stimme += w * (tx * nx + ty * ny) / n_; gew_ += w
            L = F.probe(th, *F.rc(*FD._pkm(p[k], nx * 200, ny * 200)))
            R = F.probe(th, *F.rc(*FD._pkm(p[k], -nx * 200, -ny * 200)))
            warm += w * (L - R)
        st = list(e[2]) if len(e) > 2 else None
        if any(min(F.km(g, x) for x in p) < 40 for g in GESCHUETZT):
            # Kaltfront vom Okklusionspunkt zur Welle: Typ bleibt, Symbole nach der Luftmasse
            if (a == "kalt" and warm < 0) or (a == "warm" and warm > 0):
                p = p[::-1]; st = st[::-1] if st else None
            out.append((a, p) + ((st,) if st else ())); continue
        if gew_ < 0.5: out.append(e); continue
        if stimme < 0:                                       # Symbole zeigen gegen die Drehströmung: umdrehen
            p = p[::-1]; warm = -warm
            if st: st = st[::-1]
            ZIRK.append(("gedreht", a))
        neu = "kalt" if warm > 0 else "warm"                 # Symbole zur wärmeren Seite = Kaltfront
        if neu != a: ZIRK.append((a, "->", neu))
        out.append((neu, p) + ((st,) if st else ()))
    return out
ZIRK = []

def weicher_bogen(lin, sigma_km=120.0):
    """Okklusion und Kaltfront bilden am Okklusionspunkt immer einen weichen Bogen: beide werden zu einer Linie
    zusammengesetzt, geglättet und am (leicht verschobenen) Okklusionspunkt wieder getrennt; die Warmfront wird an den
    neuen Punkt herangeführt."""
    lin = [list(x) for x in lin]
    for oi in [i for i, x in enumerate(lin) if x[0] == "okkl"]:
        o = lin[oi][1]; X = o[-1]
        kk = [i for i, x in enumerate(lin) if x[0] == "kalt" and min(F.km(x[1][0], X), F.km(x[1][-1], X)) < 60]
        if not kk: continue
        ci = kk[0]; c = lin[ci][1]
        st = lin[ci][2] if len(lin[ci]) > 2 else None
        if F.km(c[-1], X) < F.km(c[0], X): c = c[::-1]; st = st[::-1] if st else None; umg = True
        else: umg = False
        ganz = list(o) + list(c[1:])
        glatt = R8.glaetten(F, ganz, sigma_km=sigma_km)
        # wieder trennen: an der Stelle, die dem alten Okklusionspunkt am nächsten liegt
        j = min(range(len(glatt)), key=lambda k: F.km(glatt[k], X))
        X2 = glatt[j]
        lin[oi][1] = glatt[:j + 1]
        cn = glatt[j:]
        if st: st = list(np.interp(np.linspace(0, 1, len(cn)), np.linspace(0, 1, len(st)), st))
        if umg: cn = cn[::-1]; st = st[::-1] if st else None
        lin[ci] = ["kalt", cn] + ([st] if st else [])
        for wi, x in enumerate(lin):
            if x[0] == "warm" and min(F.km(x[1][0], X), F.km(x[1][-1], X)) < 60:
                am_ende = F.km(x[1][-1], X) < F.km(x[1][0], X)
                lin[wi][1] = R6._bezier_an(F, x[1], X2, am_ende=am_ende, anker_km=150)
                if len(x) > 2:
                    lin[wi][2] = list(np.interp(np.linspace(0, 1, len(lin[wi][1])), np.linspace(0, 1, len(x[2])), x[2]))
    return [tuple(x) for x in lin]

def gegen_wind(lin):
    """Symbole (links der Laufrichtung) müssen in Richtung des 850-hPa-Querwinds auf der kalten Seite zeigen."""
    out = []
    for e in lin:
        a, p = e[0], e[1]
        if a == "okkl" or len(p) < 4: out.append(e); continue
        q_ = 0.0
        for k in range(0, len(p), 2):
            nx, ny = FD._normale(p, k)
            for o in (-150, -75, 0, 75, 150):
                rr, cc = F.rc(*FD._pkm(p[k], nx * o, ny * o))
                q_ += F.probe(F.U, rr, cc) * nx + F.probe(F.V, rr, cc) * ny
        q_ /= 5 * max(1, len(range(0, len(p), 2)))
        out.append(R8._umdrehen(e) if q_ < -2.0 else e)
        if q_ < -2.0: GEDREHT.append((a, round(q_, 1)))
    return out
GEDREHT = []
WARM_SUCHEN = False

SCHWACH = None          # None oder (schwelle, mass): mass "gn" = ÄPT-Drängung, "st" = Gesamtstärke
SCHWACH_INFO = []
BOGEN = (220, 150)
ZIRK_KM = 600.0

def aktivitaet(q):
    """0,25 (keine Wolken, kein Niederschlag) … 1 (dichte Wolken und Niederschlag)."""
    C = F.probe(F.C, *F.rc(*q)); R = F.probe(Rs, *F.rc(*q))
    return float(np.clip(0.25 + 0.4 * C + 0.6 * min(R / 0.5, 1.0), 0.25, 1.0))

ABFALL = 0.25
VERSCHOBEN = []

def schwaechepunkte(lin):
    """Läuft eine Warmfront auf ein Tief (bis 1000 hPa) zu und wird dabei schwächer, liegt der Okklusionspunkt dort,
    wo sie (vom Tief aus gesehen) erstmals die Schwelle ihrer vollen Ausprägung erreicht. Das Stück zwischen Tief und
    diesem Punkt wird Okklusion."""
    schwelle, mass = SCHWACH
    st_alle = R8.staerke_neu(F, [(a, p) for a, p in lin], GEW, T2) if mass == "st" else None
    neu_okk, neue_x = [], []
    lin = [list(x) for x in lin]
    for t in REIF:                                      # nur reife Tiefs; Wellentiefs bekommen keine Okklusion
        T = (t["lon"], t["lat"])
        kand = [(min(F.km(p[0], T), F.km(p[-1], T)), i) for i, (a, p) in enumerate(lin) if a == "warm"]
        kand = [k for k in kand if k[0] < 600]
        if not kand: continue
        _, i = min(kand)
        p = lin[i][1]; umg = F.km(p[-1], T) < F.km(p[0], T)
        if umg: p = p[::-1]
        if mass in ("bogen", "mix"):
            A_, r_ = BOGEN
            th = gaussian_filter(F.the_roh, 2.0)
            def bogen(q):
                t0 = F.probe(th, *F.rc(*q)); low = []
                for w in range(0, 360, 10):
                    a_ = math.radians(w)
                    low.append(F.probe(th, *F.rc(*FD._pkm(q, r_ * math.cos(a_), r_ * math.sin(a_)))) < t0 - 0.5)
                if all(low): return 360
                b = c = 0
                for v in low + low:
                    c = c + 1 if v else 0; b = max(b, c)
                return min(b, 36) * 10
            prof_b = [bogen(q) for q in p]
        if mass in ("kontrast", "anstieg", "mix"):
            th = gaussian_filter(F.the_roh, 2.0); prof = []
            for k in range(len(p)):                       # Luftmassengegensatz: ÄPT-Unterschied über ±250 km
                nx, ny = FD._normale(p, k)
                prof.append(abs(F.probe(th, *F.rc(*FD._pkm(p[k], nx * 250, ny * 250))) -
                                F.probe(th, *F.rc(*FD._pkm(p[k], -nx * 250, -ny * 250)))))
        elif mass == "st":
            st = list(st_alle[i][2]); prof = st[::-1] if umg else st
        else:
            prof = [0.0] * len(p)
        if mass != "bogen": prof = np.convolve(prof, np.ones(5) / 5, mode="same")
        else: prof = np.zeros(len(p))
        d = np.concatenate([[0], np.cumsum([F.km(p[k - 1], p[k]) for k in range(1, len(p))])])
        bereich = [k for k in range(len(p)) if d[k] < 1500]
        smax = max([prof[k] for k in bereich] or [1.0])
        # Intensität = Luftmassengegensatz x Wetteraktivität (wetterinaktive Abschnitte deutlich schwächer)
        th2 = gaussian_filter(F.the_roh, 2.0); inten = []
        for k in range(len(p)):
            nx, ny = FD._normale(p, k)
            g = abs(F.probe(th2, *F.rc(*FD._pkm(p[k], nx * 250, ny * 250))) - F.probe(th2, *F.rc(*FD._pkm(p[k], -nx * 250, -ny * 250))))
            inten.append(g * aktivitaet(p[k]))
        inten = np.convolve(inten, np.ones(5) / 5, mode="same")
        imax = max(inten[k] for k in bereich)
        schwach_genug = [inten[k] <= (1 - ABFALL) * imax for k in range(len(p))]
        jb = None
        if mass == "int":
            kk = [k for k in range(len(p)) if 150 <= d[k] < 1500]
            jm = max(kk, key=lambda k: inten[k]) if kk else None      # vom Maximum zum Tief hin: erster schwacher Punkt
            if jm is not None:
                jb = next((k for k in range(jm, -1, -1) if d[k] >= 150 and schwach_genug[k]), None)
        if mass in ("bogen", "mix"):
            # von außen zum Tief hin: erster Punkt, an dem die ÄPT ringsum in mindestens A_ Grad niedriger ist
            # (Spitze der Warmluft unter der Warmfront), zwei Proben in Folge
            kk = [k for k in range(len(p)) if 150 <= d[k] < 1500]
            for k in sorted(kk, reverse=True):
                if prof_b[k] >= A_ and k - 1 >= 0 and prof_b[k - 1] >= A_ and schwach_genug[k]:
                    jb = k; break
            if jb is None:                                    # Bogen nirgends erfüllt: nur die Intensität
                jm = max(kk, key=lambda k: inten[k]) if kk else None
                if jm is not None:
                    jb = next((k for k in range(jm, -1, -1) if d[k] >= 150 and schwach_genug[k]), None)
        if mass in ("bogen", "int"):
            j = jb
        elif mass == "mix":
            jk = next((k for k in bereich if d[k] >= 150 and prof[k] >= schwelle * smax), None)
            j = int(round((jb + jk) / 2)) if jb is not None and jk is not None else (jb if jb is not None else jk)
        elif mass == "anstieg":                            # stärkster Zuwachs des Gegensatzes (K je 100 km)
            zu = [(prof[min(k + 4, len(p) - 1)] - prof[max(k - 4, 0)]) / max(d[min(k + 4, len(p) - 1)] - d[max(k - 4, 0)], 1) * 100
                  for k in range(len(p))]
            kk = [k for k in bereich if d[k] >= 150]
            j = max(kk, key=lambda k: zu[k]) if kk else None
        elif mass not in ("bogen", "mix", "int"):
            j = next((k for k in bereich if d[k] >= 150 and prof[k] >= schwelle * smax), None)
        if j is None or len(p) - j < 4: continue
        X0 = p[j]
        # Okklusionspunkt in den niederschlagsintensivsten Bereich im Umkreis von 200 km in Richtung Tief legen
        X, rbest = X0, F.probe(Rs, *F.rc(*X0))
        for dx in range(-200, 201, 20):
            for dy in range(-200, 201, 20):
                if dx * dx + dy * dy > 200 * 200: continue
                q = FD._pkm(X0, dx, dy)
                if F.km(q, T) >= F.km(X0, T): continue          # nur in Richtung Tief
                rq = F.probe(Rs, *F.rc(*q))
                if rq > rbest + 1e-6: X, rbest = q, rq
        if F.km(p[0], T) > 250:
            weg = okklusion_zum_punkt(T, p[0]) + p[1:j + 1]
        else:
            weg = [T] + p[:j + 1]
        if F.km(X, X0) > 10:
            weg = R6._bezier_an(F, weg, X, am_ende=True, anker_km=150)
        neu_okk.append(("okkl", R8.glaetten(F, weg, sigma_km=60.0)))
        rest = p[j:]
        lin[i][1] = R6._bezier_an(F, rest, X, am_ende=False, anker_km=150) if F.km(X, X0) > 10 else rest
        VERSCHOBEN.append((t["hpa"], round(F.km(X, X0)), round(rbest, 2)))
        neue_x.append((1.0, X, f'Warmfront wird schwächer, T{t["hpa"]}', t))
        SCHWACH_INFO.append((t["hpa"], round(d[j])))
    return [tuple(x) for x in lin], neu_okk, neue_x

def verfahren(reichweite=400, dreh=25.0, anzug_ab=0.0):
    xs, ys = punkte()
    lin = [(a, list(p)) for a, p in LIN if a != "okkl"]
    okk = []
    if SCHWACH:
        lin, okk, nx_ = schwaechepunkte(lin)
        # Okklusionspunkte aus P3.1 für diese Tiefs ersetzen
        ersetzt = [t for *_, t in nx_]
        xs = [x for x in xs if not (tief_zu(x[1]) in ersetzt)] + [(w, X, txt) for w, X, txt, t in nx_]
        ys = [y for y in ys if all(F.km(y[1], X) > 150 for w, X, txt, t in nx_)]
        reif_mit = [(t["lon"], t["lat"]) for t in ersetzt]
    else:
        reif_mit = []
    for w, X, txt in xs:
        if any(F.km(X, o[1][-1]) < 5 for o in okk): continue
        t = tief_zu(X); T = (t["lon"], t["lat"])
        if T in reif_mit: continue
        okk.append(("okkl", okklusion_zum_punkt(T, X, dreh, anzug_ab)))
    for w, X, txt in xs: lin = anziehen(lin, X, reichweite)
    for w, X, txt in xs: lin = kalt_zur_welle(lin, X, ys)
    for w, Y, txt in ys:
        lin = anziehen(lin, Y, reichweite)
        lin = rueckseite_warm(lin, Y)
        if WARM_SUCHEN: lin = warmteil_suchen(lin, Y)
    lin = [x for x in lin if laenge(F, x[1]) >= 250]
    alle = okk + lin
    alle = R8.endbereinigung(F, alle)
    alle = R8.staerke_neu(F, alle, GEW, T2)
    alle = [(a, p, [float(v) * aktivitaet(q) ** 1.5 for v, q in zip(st, p)]) for a, p, st in alle]
    alle = R8.warmsektor_regel(F, R8.seitenwechsel(F, R8.tripel_typen(F, alle)))
    alle = gegen_wind(alle)
    alle = zirkulation(alle)
    alle = weicher_bogen(alle)
    # Markierung x an den endgültigen Okklusionspunkt setzen
    enden = [e[1][-1] for e in alle if e[0] == "okkl"]
    xs = [(w, min(enden, key=lambda q: F.km(q, X)) if enden and min(F.km(q, X) for q in enden) < 250 else X, txt)
          for w, X, txt in xs]
    return alle, xs, ys



def rechnen(F_, lin_, t2m_):
    """F_: FD.Felder, lin_: Linien des Verfahrens K4.7.3 (typ, punkte[, staerke]), t2m_: T2m-Feld (°C)."""
    global F, LIN, KERN, TIEFS, REIF, Rs, GN, T2, BELEGT, GESCHUETZT
    F = F_; T2 = t2m_
    LIN = [(e[0], [tuple(q) for q in e[1]]) for e in lin_]
    KERN = kerne_suchen(F)
    TIEFS = [k for k in KERN if k["t"] == "T"]
    REIF = [t for t in TIEFS if t["hpa"] <= 990 and t["klar"] >= 4]
    Rs = gaussian_filter(F.R, 1.0)
    gx, gy = F.grad(gaussian_filter(F.the_roh, 2.0)); G = np.hypot(gx, gy)
    GN = np.clip(G / max(float(np.percentile(G[F.ok], 95)), 1e-9), 0, 1)
    BELEGT = []; GESCHUETZT = []
    for liste in (SCHWACH_INFO, VERSCHOBEN, WARMTEIL, ZURWELLE, ZIRK, GEDREHT): liste.clear()
    globals().update(WARM_SUCHEN=True, SCHWACH=(0.0, "bogen"), BOGEN=(220.0, 150.0), ZIRK_KM=600.0, ABFALL=0.25)
    if not TIEFS: return [tuple(e) for e in lin_]
    alle, xs, ys = verfahren(700, 25.0, 0.0)
    return alle
