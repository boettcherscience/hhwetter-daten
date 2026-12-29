"""Grundregeln für die Frontenlegung (Vorgaben vom 29.12.2026), nach dem Frontenverfahren anzuwenden.

1. Warm- oder Kaltfronten gehen nie in eine Front desselben Typs über: liegt eine gleichartige Front in
   Verlängerung (Enden nah, Richtung gleich), wird daraus eine einzige Front; sonst werden die Enden getrennt.
2. An einem Tief, einer Welle oder einem Okklusionspunkt (und an jedem Knoten, an dem Fronten zusammentreffen)
   setzen höchstens eine Kalt- und eine Warmfront an; weitere gleichartige Fronten werden dort gelöst (gekürzt).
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
         LUECKE=45.0,         # halbe Lücke an Teilungs-/Lösestellen (km)
         LOESEN=110.0,        # so weit wird ein überzähliges Ende vom Knoten zurückgenommen (km)
         MIN_KM=120.0,        # kürzere Reste fallen weg
         GLAETTEN_KM=60.0)    # vorher: kleine Wellen der Linie glätten (Gauß entlang der Linie, km; Enden bleiben fest)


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
        j = int(np.searchsorted(d, d[-1] - km_)); v = xy[-1] - xy[min(j, len(xy) - 2)]
    else:
        j = int(np.searchsorted(d, km_)); v = xy[0] - xy[max(j, 1)]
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
                if i == j or lin[i][0] != lin[j][0] or lin[i][0] not in ("kalt", "warm"):
                    continue
                a, p, s = lin[i]; _, q, t = lin[j]
                # Ende von i an Anfang von j (Laufrichtung beachten, sonst umdrehen)
                for qq, tt in ((q, t), (q[::-1], t[::-1])):
                    if km(p[-1], qq[0]) <= P["KNOTEN_KM"]:
                        r1 = _richtung_ende(p, True); r2 = -_richtung_ende(qq, False)
                        if math.degrees(math.acos(max(-1, min(1, float(r1 @ r2))))) <= P["VERL_WINKEL"]:
                            lin[i] = (a, list(p) + list(qq), list(s) + list(tt))
                            del lin[j]
                            info.append(("verbunden", a))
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
    for g in gruppen:
        for typ in ("kalt", "warm"):
            dabei = [k for k in g if lin[enden[k][0]][0] == typ]
            if len(dabei) <= 1:
                continue
            # die kräftigste (mittlere Stärke, bei Gleichstand die längere) bleibt, die anderen werden gelöst
            dabei.sort(key=lambda k: (-float(np.mean(lin[enden[k][0]][2])), -laenge(lin[enden[k][0]][1])))
            for k in dabei[1:]:
                i, am_ende, _ = enden[k]
                v, h = kuerzen.get(i, (0.0, 0.0))
                kuerzen[i] = (v, P["LOESEN"]) if am_ende else (P["LOESEN"], h)
                info.append(("gelöst", typ))
    out = []
    for i, e in enumerate(lin):
        if i in kuerzen:
            v, h = kuerzen[i]; L = laenge(e[1])
            if L - v - h >= P["MIN_KM"]:
                out.append(_ausschnitt(e, v, L - h))
        else:
            out.append(e)
    return [e for e in out if e is not None]


def anwenden(lin, anker=(), param=None):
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
    lin = _knoten(lin, list(anker), info)                         # Regel 2
    lin = _knoten(lin, [], info)                                  # nach dem Lösen nochmals (Rest Regel 1)
    return lin, info


def pruefen(lin, anker=()):
    """Zählt Verstöße: Fronten mit S-Kurve/Endhaken und Knoten mit zwei gleichen Fronttypen."""
    s = 0
    for e in lin:
        tmp = []
        _s_teilen(_norm(e), tmp)
        if tmp:
            s += 1
    k = []
    _knoten([_norm(e) for e in lin], list(anker), k)
    return {"S": s, "Knoten": len(k)}
