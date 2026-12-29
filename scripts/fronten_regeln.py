"""Grundregeln für die Frontenlegung (Vorgaben vom 29.12.2026), nach dem Frontenverfahren anzuwenden.

1. Warm- und Kaltfronten gehen nie in gleicher Richtung ineinander über (weder Kalt in Warm noch gleiche Typen):
   liegt eine Front in Verlängerung einer anderen (Enden nah, Richtung gleich), wird daraus eine einzige Front;
   ihr Typ richtet sich nach Länge x Stärke der beiden Teile.
2. An einem Tief, einer Welle oder einem Okklusionspunkt (und an jedem Knoten, an dem Fronten zusammentreffen)
   setzen höchstens eine Kalt- und eine Warmfront an; die schwächere gleichartige Front wird zur Okklusion.
3. Keine S-Kurven: wechselt die Krümmung einer Front deutlich das Vorzeichen, wird sie am Wendepunkt in zwei
   Fronten mit kleiner Lücke geteilt; kurze Haken an den Enden werden abgeschnitten.
Linien: (typ, punkte[(lon, lat)], staerke[...]) – Stärke je Punkt bleibt erhalten.
"""
import math

import numpy as np

P = dict(KNOTEN_KM=90.0,      # Enden/Punkte innerhalb dieses Abstands bilden einen Knoten
         VERL_WINKEL=40.0,    # Regel 1: gleiche Richtung, wenn die Enden höchstens so viel abweichen (°)
         S_WINKEL=25.0,       # Regel 3: Mindestdrehung jedes Bogens einer S-Kurve (°)
         S_SCHRITT=25.0,      # Abtastung der Krümmung (km)
         S_GLATT=3,           # Glättung der Richtung (Schritte)
         TEIL_MIN=150.0,      # kürzeres Teilstück wird abgeschnitten statt geteilt (km)
         LUECKE=55.0,         # halbe Lücke an Teilungs-/Lösestellen (km)
         LOESEN=110.0,        # so weit wird ein überzähliges Ende vom Knoten zurückgenommen (km)
         MIN_KM=120.0,        # kürzere Reste fallen weg
         GLAETTEN_KM=60.0,
         SPITZ_WINKEL=50.0,   # Regel 4: Fronten, die von einem Punkt aus spitzer als dies auseinanderlaufen, laufen aufeinander zu
         AST_KM=250.0,
         WELLE_KM=160.0,
         BOGEN_ANTEIL=0.10,   # Regel 6: Ende einer Kaltfront biegt um diesen Anteil der Länge zurück
         BOGEN_AUSSEN=0.45,   # Regel 6: der Bogen beginnt im äußeren Anteil jeder Hälfte
         ERG_MIN=0.35,        # Regel 7: Welle gilt als kräftig ab dieser mittleren Frontstärke
         ERG_MAX_KM=900.0)    # Regel 7: höchstens so lang wird ein ergänzter Ast      # Fronten, die bis zu so weit an einem Wellenpunkt enden, werden an ihn angeschlossen (km)        # Länge, über die die Richtung eines Astes am Knoten bestimmt wird (km)    # vorher: kleine Wellen der Linie glätten (Gauß entlang der Linie, km; Enden bleiben fest)


def _xy(p):
    p = np.asarray(p, float)
    la0 = math.radians(float(np.mean(p[:, 1])))
    return np.c_[p[:, 0] * 111.2 * math.cos(la0), p[:, 1] * 111.2]


def km(a, b):
    la = math.radians((a[1] + b[1]) / 2)
    return 6371.0 * math.radians(math.hypot((a[0] - b[0]) * math.cos(la), a[1] - b[1]))


def _dist(p):
    xy = _xy(p)
    return np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]


def laenge(p):
    return float(_dist(p)[-1]) if len(p) > 1 else 0.0


def _ausschnitt(e, d0, d1):
    """Teil einer Linie zwischen den Abständen d0 und d1 (km), mit interpolierten Endpunkten."""
    a, p, st = e[0], list(e[1]), list(e[2])
    d = _dist(p)
    if d1 - d0 < 1:
        return None
    lo = [float(v) for v in np.asarray(p)[:, 0]]; la = [float(v) for v in np.asarray(p)[:, 1]]
    def at(x):
        return (float(np.interp(x, d, lo)), float(np.interp(x, d, la))), float(np.interp(x, d, st))
    q0, s0 = at(d0); q1, s1 = at(d1)
    innen = [i for i in range(len(p)) if d0 < d[i] < d1]
    pts = [q0] + [tuple(p[i]) for i in innen] + [q1]
    sts = [s0] + [st[i] for i in innen] + [s1]
    return (a, pts, sts)


def _richtung_ende(p, am_ende, km_=150.0):
    """Richtung (Einheitsvektor, in Laufrichtung nach außen) am Ende/Anfang über die letzten km_."""
    xy = _xy(p); d = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
    if am_ende:
        j = max(int(np.searchsorted(d, d[-1] - km_)), 0); v = xy[-1] - xy[min(j, len(xy) - 2)]
    else:
        j = min(int(np.searchsorted(d, km_)), len(xy) - 1); v = xy[0] - xy[max(j, 1)]
    n = np.hypot(*v)
    return v / n if n > 0 else np.array([1.0, 0.0])


def _norm(e):
    a, p = e[0], [tuple(map(float, q)) for q in e[1]]
    st = list(e[2]) if len(e) > 2 and len(e[2]) == len(p) else [0.5] * len(p)
    return (a, p, [float(v) for v in st])


def _glaetten(e):
    a, p, st = e
    if len(p) < 4 or P["GLAETTEN_KM"] <= 0:
        return e
    d = _dist(p); L = d[-1]
    if L < 3 * P["GLAETTEN_KM"]:
        return e
    s_ = np.arange(0, L + 1e-6, 10.0)
    lo = np.interp(s_, d, np.asarray(p)[:, 0]); la = np.interp(s_, d, np.asarray(p)[:, 1])
    from scipy.ndimage import gaussian_filter1d
    sg = P["GLAETTEN_KM"] / 10.0
    lo2 = gaussian_filter1d(lo, sg, mode="nearest"); la2 = gaussian_filter1d(la, sg, mode="nearest")
    w = np.clip(np.minimum(s_, L - s_) / (2 * P["GLAETTEN_KM"]), 0, 1)      # an den Enden auf die alte Lage
    lo = w * lo2 + (1 - w) * lo; la = w * la2 + (1 - w) * la
    idx = np.searchsorted(s_, d).clip(0, len(s_) - 1)
    return (a, [(float(lo[i]), float(la[i])) for i in idx], st)


# ---------------- Regel 3: keine S-Kurven ----------------
def _s_teilen(e, info):
    a, p, st = e
    L = laenge(p)
    if L < 2 * P["TEIL_MIN"] * 0.5 or len(p) < 4:
        return [e]
    d = _dist(p); s = np.arange(0, L, P["S_SCHRITT"])
    if len(s) < 6:
        return [e]
    xy = _xy(p)
    X = np.interp(s, d, xy[:, 0]); Y = np.interp(s, d, xy[:, 1])
    h = np.unwrap(np.arctan2(np.diff(Y), np.diff(X)))
    k = P["S_GLATT"]
    if len(h) > 2 * k + 1:
        h = np.convolve(np.r_[[h[0]] * k, h, [h[-1]] * k], np.ones(2 * k + 1) / (2 * k + 1), mode="valid")
    dh = np.degrees(np.diff(h))                      # Drehung je Schritt (+ links, − rechts)
    # Bögen: zusammenhängende Abschnitte gleichen Vorzeichens (kleine Werte zählen zum Nachbarn)
    zeichen = np.sign(np.where(np.abs(dh) < 0.4, 0, dh))
    for i in range(1, len(zeichen)):
        if zeichen[i] == 0: zeichen[i] = zeichen[i - 1]
    for i in range(len(zeichen) - 2, -1, -1):
        if zeichen[i] == 0: zeichen[i] = zeichen[i + 1]
    boegen = []
    i0 = 0
    for i in range(1, len(zeichen) + 1):
        if i == len(zeichen) or zeichen[i] != zeichen[i0]:
            boegen.append((i0, i, float(dh[i0:i].sum())))
            i0 = i
    starke = [b for b in boegen if abs(b[2]) >= P["S_WINKEL"]]
    # zwei aufeinanderfolgende starke Bögen mit entgegengesetzter Drehung = S-Kurve
    for b1, b2 in zip(starke, starke[1:]):
        if np.sign(b1[2]) != np.sign(b2[2]):
            # Wendepunkt: zwischen den beiden Bögen (Ende von b1 .. Anfang von b2), dort wo die Drehung am kleinsten ist
            j0, j1 = b1[1], max(b2[0], b1[1] + 1)
            j = j0 + int(np.argmin(np.abs(dh[j0:j1 + 1]))) if j1 > j0 else j0
            w = float(s[min(j + 1, len(s) - 1)])
            g = P["LUECKE"]
            vorne, hinten = w - g, L - (w + g)
            teile = []
            if vorne >= P["TEIL_MIN"]: teile.append(_ausschnitt(e, 0, w - g))
            if hinten >= P["TEIL_MIN"]: teile.append(_ausschnitt(e, w + g, L))
            if not teile:                              # beide kurz: das längere behalten
                teile = [_ausschnitt(e, 0, w) if w >= L - w else _ausschnitt(e, w, L)]
            info.append(("S", a, round(w), round(L)))
            out = []
            for t in teile:
                if t is not None:
                    out += _s_teilen(t, info)
            return out
    return [e]


# ---------------- Regel 1: gleichartige Fronten in Verlängerung zu einer Front ----------------
def _verbinden(lin, info):
    lin = list(lin)
    geaendert = True
    while geaendert:
        geaendert = False
        for i in range(len(lin)):
            for j in range(len(lin)):
                if i == j or lin[i][0] not in ("kalt", "warm") or lin[j][0] not in ("kalt", "warm"):
                    continue
                a, p, s = lin[i]; b_, q, t = lin[j]
                if a != b_:   # Kalt/Warm in gleicher Richtung: eine Front, Typ nach Länge x Stärke
                    gi = laenge(p) * float(np.mean(s)); gj = laenge(q) * float(np.mean(t))
                    a = a if gi >= gj else b_
                # Ende von i an Anfang von j (Laufrichtung beachten, sonst umdrehen)
                for qq, tt in ((q, t), (q[::-1], t[::-1])):
                    if km(p[-1], qq[0]) <= P["KNOTEN_KM"]:
                        r1 = _richtung_ende(p, True); r2 = -_richtung_ende(qq, False)
                        if math.degrees(math.acos(max(-1, min(1, float(r1 @ r2))))) <= P["VERL_WINKEL"]:
                            lin[i] = (a, list(p) + list(qq), list(s) + list(tt))
                            del lin[j]
                            info.append(("verbunden", a, b_))
                            geaendert = True
                            break
                if geaendert: break
            if geaendert: break
    return lin


# ---------------- Regel 2 (und Rest von Regel 1): je Knoten höchstens eine Kalt- und eine Warmfront ----------------
def _knoten(lin, anker, info):
    lin = list(lin)
    enden = []                                          # (linie, am_ende, punkt)
    for i, (a, p, s) in enumerate(lin):
        if a in ("kalt", "warm"):
            enden += [(i, False, p[0]), (i, True, p[-1])]
    # Knoten bilden: Anker (Tiefs, Wellen-, Okklusionspunkte) und Gruppen von Enden
    gruppen = []
    frei = list(range(len(enden)))
    for q in anker:
        g = [k for k in frei if km(enden[k][2], q) <= P["KNOTEN_KM"]]
        if g:
            gruppen.append(g); frei = [k for k in frei if k not in g]
    while frei:
        k0 = frei.pop(0); g = [k0] + [k for k in frei if km(enden[k][2], enden[k0][2]) <= P["KNOTEN_KM"]]
        frei = [k for k in frei if k not in g]
        if len(g) > 1: gruppen.append(g)
    kuerzen = {}                                        # linie -> (vorne_km, hinten_km)
    zu_okkl = set()
    for g in gruppen:
        for typ in ("kalt", "warm"):
            dabei = [k for k in g if lin[enden[k][0]][0] == typ]
            if len(dabei) <= 1:
                continue
            # die kräftigste (mittlere Stärke, bei Gleichstand die längere) bleibt, die anderen werden gelöst
            dabei.sort(key=lambda k: (-float(np.mean(lin[enden[k][0]][2])), -laenge(lin[enden[k][0]][1])))
            for k in dabei[1:]:
                i, am_ende, _ = enden[k]
                if P.get("ZUR_OKKL", True):
                    zu_okkl.add(i)
                    info.append(("zur Okklusion", typ))
                else:
                    v, h = kuerzen.get(i, (0.0, 0.0))
                    kuerzen[i] = (v, P["LOESEN"]) if am_ende else (P["LOESEN"], h)
                    info.append(("gelöst", typ))
    out = []
    for i, e in enumerate(lin):
        if i in zu_okkl:
            e = ("okkl", e[1], e[2])
        if i in kuerzen:
            v, h = kuerzen[i]; L = laenge(e[1])
            if L - v - h >= P["MIN_KM"]:
                out.append(_ausschnitt(e, v, L - h))
        else:
            out.append(e)
    return [e for e in out if e is not None]


def _aus_richtung(p, am_ende, km_=None):
    """Richtung (Einheitsvektor) vom Knoten weg in die Front hinein."""
    return -_richtung_ende(p, am_ende, km_ or P["AST_KM"])


def _winkel(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b)))))


def _gewicht(e):
    return laenge(e[1]) * float(np.mean(e[2]))


def _wellen(lin, wellen, info):
    """Regel 5 (Typwechsel am Wellenpunkt) und Regel 4 (aufeinander zulaufende Fronten) an den Wellenpunkten."""
    lin = list(lin)
    # Front zwischen zwei Wellenpunkten (Wellenkette): in der Mitte teilen, damit jede Welle ihren eigenen Ast hat –
    # westlich die Warmfront der westlichen Welle, östlich die Kaltfront der östlichen Welle
    W_ = [(float(Y[0]), float(Y[1])) for Y in wellen]
    neu = []
    for e in lin:
        a, p, st = e
        if a in ("kalt", "warm", "okkl") and len(p) > 3 and len(W_) > 1:
            ya = min(W_, key=lambda Y: km(p[0], Y)); yb = min(W_, key=lambda Y: km(p[-1], Y))
            if ya != yb and km(p[0], ya) <= P["WELLE_KM"] and km(p[-1], yb) <= P["WELLE_KM"]:
                L = laenge(p); g = P["LUECKE"]
                if L > 2 * (P["MIN_KM"] + g):
                    neu += [t for t in (_ausschnitt(e, 0, L / 2 - g), _ausschnitt(e, L / 2 + g, L)) if t]
                    info.append(("Front zwischen zwei Wellen geteilt", a))
                    continue
        neu.append(e)
    lin = neu
    for Y in wellen:
        Y = (float(Y[0]), float(Y[1]))
        # durchlaufende Fronten am Wellenpunkt teilen
        neu = []
        for e in lin:
            a, p, st = e
            if a in ("kalt", "warm", "okkl") and len(p) > 2:
                d = [km(q, Y) for q in p]; j = int(np.argmin(d))
                dd = _dist(p)
                if d[j] <= P["WELLE_KM"] and dd[j] > P["WELLE_KM"] and dd[-1] - dd[j] > P["WELLE_KM"]:
                    neu += [(a, list(p[:j + 1]), list(st[:j + 1])), (a, list(p[j:]), list(st[j:]))]
                    info.append(("am Wellenpunkt geteilt", a))
                    continue
            neu.append(e)
        lin = neu
        # Äste: Fronten mit einem Ende am Wellenpunkt (Ende genau auf den Punkt setzen, Ast zeigt vom Punkt weg)
        aeste = []
        for i, (a, p, st) in enumerate(lin):
            if a not in ("kalt", "warm", "okkl"):
                continue
            if km(p[0], Y) <= P["WELLE_KM"]:
                lin[i] = (a, [Y] + list(p[1:]), st); aeste.append(i)
            elif km(p[-1], Y) <= P["WELLE_KM"]:
                lin[i] = (a, list(p[::-1][:-1]) and [Y] + list(p[::-1][1:]), list(st[::-1])); aeste.append(i)
        # Regel 4: spitz zueinander laufende Äste – der schwächere fällt weg
        weg = set()
        geaendert = True
        while geaendert:
            geaendert = False
            rest = [i for i in aeste if i not in weg]
            for x in range(len(rest)):
                for y in range(x + 1, len(rest)):
                    i, j = rest[x], rest[y]
                    if _winkel(_aus_richtung(lin[i][1], False), _aus_richtung(lin[j][1], False)) < P["SPITZ_WINKEL"]:
                        weg.add(i if _gewicht(lin[i]) < _gewicht(lin[j]) else j)
                        info.append(("spitz, schwächere weg", "Welle"))
                        geaendert = True
                        break
                if geaendert: break
        rest = sorted([i for i in aeste if i not in weg], key=lambda i: -_gewicht(lin[i]))
        # Regel 5: die zwei kräftigsten Äste – nach Osten weiterführender Ast Warm-, der andere Kaltfront
        if len(rest) >= 2:
            # Warmfront = der am weitesten nach Osten weiterführende Ast, Kaltfront = der am weitesten nach
            # Südwesten/Westen führende der übrigen; weitere Äste werden Okklusion
            ri = {k: _aus_richtung(lin[k][1], False) for k in rest}
            w = max(rest, key=lambda k: float(ri[k][0]))
            c = max([k for k in rest if k != w], key=lambda k: float(-ri[k][0] - 0.6 * ri[k][1]))
            rest = [w, c] + [k for k in rest if k not in (w, c)]
            for k, typ in ((w, "warm"), (c, "kalt")):
                if lin[k][0] != typ:
                    info.append(("Typwechsel am Wellenpunkt", lin[k][0], "->", typ))
                lin[k] = (typ, lin[k][1], lin[k][2])
            for k in rest[2:]:
                lin[k] = ("okkl", lin[k][1], lin[k][2]); info.append(("weiterer Ast zur Okklusion", "Welle"))
        lin = [e for k, e in enumerate(lin) if k not in weg]
    return lin


def _spitz(lin, info):
    """Regel 4 an allen übrigen Knoten: zwei Fronten, die vom gemeinsamen Ende aus spitz auseinanderlaufen."""
    lin = list(lin)
    weg = set()
    enden = [(i, am, (e[1][-1] if am else e[1][0])) for i, e in enumerate(lin) if e[0] in ("kalt", "warm") for am in (False, True)]
    for x in range(len(enden)):
        for y in range(x + 1, len(enden)):
            i, ai, qi = enden[x]; j, aj, qj = enden[y]
            if i == j or i in weg or j in weg or km(qi, qj) > P["KNOTEN_KM"]:
                continue
            if _winkel(_aus_richtung(lin[i][1], ai), _aus_richtung(lin[j][1], aj)) < P["SPITZ_WINKEL"]:
                weg.add(i if _gewicht(lin[i]) < _gewicht(lin[j]) else j)
                info.append(("spitz, schwächere weg", "Knoten"))
    return [e for k, e in enumerate(lin) if k not in weg]


def _links(p):
    """Linke Normale (Einheitsvektoren) je Punkt im lokalen km-System."""
    xy = _xy(p)
    t = np.gradient(xy, axis=0)
    t /= np.maximum(np.hypot(t[:, 0], t[:, 1]), 1e-9)[:, None]
    return np.c_[-t[:, 1], t[:, 0]]


def _verschieben(p, dxy_km):
    p = np.asarray(p, float); la0 = math.radians(float(np.mean(p[:, 1])))
    return [(float(lo + dx / (111.2 * math.cos(la0))), float(la + dy / 111.2)) for (lo, la), (dx, dy) in zip(p, dxy_km)]


def ausrichten(lin, theta):
    """Laufrichtung so legen, dass die Zugrichtung links liegt (Symbole links):
    Kaltfront zieht zur warmen Seite, Warmfront zur kalten. theta(lon, lat) = ÄPT."""
    out = []
    for a, p, st in lin:
        if a in ("kalt", "warm") and len(p) >= 3:
            n = _links(p); P_ = np.asarray(p, float); la0 = math.radians(float(np.mean(P_[:, 1])))
            d = 0.0
            for k in range(0, len(p), max(1, len(p) // 12)):
                ql = (P_[k, 0] + n[k, 0] * 80 / (111.2 * math.cos(la0)), P_[k, 1] + n[k, 1] * 80 / 111.2)
                qr = (P_[k, 0] - n[k, 0] * 80 / (111.2 * math.cos(la0)), P_[k, 1] - n[k, 1] * 80 / 111.2)
                d += theta(*ql) - theta(*qr)                       # > 0: links wärmer
            links_warm = d > 0
            if (a == "kalt") != links_warm:
                p, st = list(p)[::-1], list(st)[::-1]
        out.append((a, list(p), list(st)))
    return out


def kaltfront_bogen(lin, fest=()):
    """Regel 6: Kaltfronten wölben sich in Zugrichtung vor – in Zugrichtung gesehen biegt das rechte Ende nach
    rechts, das linke nach links (beide Enden bleiben zurück). An Wellen-/Okklusionspunkten hängende Enden bleiben fest."""
    out = []
    for a, p, st in lin:
        if a != "kalt" or len(p) < 4:
            out.append((a, p, st)); continue
        L = laenge(p)
        d = _dist(p); t = 2 * d / max(L, 1e-9) - 1                     # −1 … +1 entlang der Linie
        n = _links(p)                                                 # Zugrichtung (links)
        a0 = 1 - P["BOGEN_AUSSEN"]
        w = np.clip((np.abs(t) - a0) / (1 - a0), 0, 1) ** 2           # nur äußere Teile, zum Ende hin stärker
        fest_a = any(km(p[0], q) <= P["WELLE_KM"] for q in fest)
        fest_e = any(km(p[-1], q) <= P["WELLE_KM"] for q in fest)
        if fest_a: w = np.where(t < 0, 0, w)
        if fest_e: w = np.where(t > 0, 0, w)
        off = -P["BOGEN_ANTEIL"] * L * w                              # zurück, gegen die Zugrichtung
        out.append((a, _verschieben(p, n * off[:, None]), st))
    return out


def welle_ergaenzen(lin, wellen, signal, info):
    """Regel 7: an kräftigen Wellen immer Warm- UND Kaltfront. Fehlt ein Ast, wird er vom Wellenpunkt aus entlang
    des stärksten Frontsignals (signal(lon, lat), 0…1) gelegt: Kaltfront nach Süden/Westen, Warmfront nach Osten."""
    lin = list(lin)
    for Y in wellen:
        Y = (float(Y[0]), float(Y[1]))
        aeste = [(i, e) for i, e in enumerate(lin) if e[0] in ("kalt", "warm") and
                 (km(e[1][0], Y) <= P["WELLE_KM"] or km(e[1][-1], Y) <= P["WELLE_KM"])]
        if len(aeste) != 1:
            continue
        i, (a, p, st) = aeste[0]
        if float(np.mean(st)) < P["ERG_MIN"]:
            continue
        am_ende = km(p[-1], Y) < km(p[0], Y)
        r = _aus_richtung(p, am_ende)                                 # Richtung des vorhandenen Astes (km-System)
        neu_typ = "kalt" if a == "warm" else "warm"
        # Startrichtung: Kaltfront nach Südwesten, Warmfront nach Osten/Südosten; ungefähr gegenüber dem Ast
        ziel = np.array([-0.7, -0.7]) if neu_typ == "kalt" else np.array([0.85, -0.5])
        h = -r + 1.2 * ziel; h /= np.hypot(*h)
        q = np.array(Y, float); pts = [tuple(q)]; sts = []
        s0 = signal(*Y); L = 0.0
        while L < P["ERG_MAX_KM"]:
            best = None
            for dw in np.radians(np.arange(-30, 31, 7.5)):
                c, s_ = math.cos(dw), math.sin(dw)
                hh = np.array([c * h[0] - s_ * h[1], s_ * h[0] + c * h[1]])
                la0 = math.radians(q[1])
                qq = q + np.array([hh[0] * 40 / (111.2 * math.cos(la0)), hh[1] * 40 / 111.2])
                v = signal(*qq) - 0.002 * abs(math.degrees(dw))      # leichte Bevorzugung gerader Fortsetzung
                if best is None or v > best[0]:
                    best = (v, qq, hh)
            v, q, h = best
            if v < max(0.25, 0.45 * s0):
                break
            pts.append(tuple(q)); sts.append(float(np.clip(v, 0.06, 1))); L += 40
        if L >= P["MIN_KM"]:
            sts = [sts[0]] + sts
            lin.append((neu_typ, pts, sts))
            info.append(("Ast ergänzt", neu_typ, round(L)))
    return lin


def anwenden(lin, anker=(), param=None, wellen=()):
    """lin: Linien (typ, punkte, staerke); anker: Punkte (lon, lat) von Tiefs, Wellen- und Okklusionspunkten.
    Gibt (neue Linien, Protokoll) zurück."""
    if param: P.update(param)
    info = []
    lin = [_norm(e) for e in lin if len(e[1]) >= 2]
    lin = _verbinden(lin, info)                                   # Regel 1
    lin = [_glaetten(e) for e in lin]
    neu = []
    for e in lin:                                                 # Regel 3
        neu += _s_teilen(e, info)
    lin = [e for e in neu if e is not None and laenge(e[1]) >= P["MIN_KM"]]
    lin = _wellen(lin, list(wellen), info)                        # Regel 5 und 4 an den Wellenpunkten
    if P.get("REGEL4", True):
        lin = _spitz(lin, info)                                   # Regel 4 an den übrigen Knoten
    lin = [e for e in lin if laenge(e[1]) >= P["MIN_KM"]]
    lin = _knoten(lin, list(anker), info)                         # Regel 2
    lin = _knoten(lin, [], info)                                  # nach dem Lösen nochmals (Rest Regel 1)
    return lin, info


def pruefen(lin, anker=(), wellen=()):
    """Zählt Verstöße: Fronten mit S-Kurve/Endhaken und Knoten mit zwei gleichen Fronttypen."""
    s = 0
    for e in lin:
        tmp = []
        _s_teilen(_norm(e), tmp)
        if tmp:
            s += 1
    k = []
    _knoten([_norm(e) for e in lin], list(anker), k)
    v = []
    _verbinden([_norm(e) for e in lin], v)
    w = []
    _wellen([_norm(e) for e in lin], list(wellen), w)
    sp = []
    _spitz([_norm(e) for e in lin], sp)
    return {"S": s, "Knoten": len(k), "Übergang": len(v), "Welle": len([x for x in w if x[0] != "weiterer Ast zur Okklusion"]), "spitz": len(sp)}
