#!/usr/bin/env python3
"""
ICON-EU-Hintergrund für die Wetterkarte (Europa, 6,5 km, Lauf alle 3 h).

Rechnet nur, wenn ein neuer ICON-EU-Lauf vorliegt; sonst bleiben die Dateien aus dem
Cache (Ordner site/eu) stehen. Ergebnis je volle Stunde (UTC) JJJJMMTTHH:
  eu/<h>_precip.png, eu/<h>_fog.png, eu/<h>_clouds.png   Kartenebenen
  eu/<h>_wind.json                                        Sturmböen-Pfeile
  eu/orte.json                                            Werte je Ort und Stunde
  eu/meta.json                                            Lauf, Stunden, Ausschnitt
Im ICON-D2-Gebiet wird ICON-EU ausgespart; eu/roh/<h>.npz liefert build.py die Rohfelder,
mit denen ICON-D2 an seinem Rand nahtlos aus ICON-EU hervorgeht.
"""
import datetime as dt
import json
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build as B  # noqa: E402

NWP_EU = B.BASE + "/weather/nwp/v1/m/icon-eu/p/"
OUT = os.path.join(B.OUT, "eu")

LON0, LON1 = -23.5, 45.0
LAT0, LAT1 = 29.5, 70.5
WIDTH = 1700
RAND_KM = 30.0
STUNDEN = 27  # ab der aktuellen vollen Stunde


def gitter():
    y0, y1 = B.merc(LAT0), B.merc(LAT1)
    h = int(round(WIDTH * (y1 - y0) / math.radians(LON1 - LON0)))
    lons = LON0 + (np.arange(WIDTH) + 0.5) / WIDTH * (LON1 - LON0)
    ys = y1 - (np.arange(h) + 0.5) / h * (y1 - y0)
    return np.meshgrid(lons, np.degrees(np.arctan(np.sinh(ys))))


def neuester_lauf():
    import re
    runs = sorted(x.rstrip("/") for x in B.listing(NWP_EU + "T_2M/r/") if re.match(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}/", x))
    for run in reversed(runs[-3:]):
        names = B.listing(NWP_EU + f"VMAX_10M/r/{run}/s/")
        if B.lead_name(30 * 60) in names or len(names) > 30:
            return run
    return runs[-1]


def druckkerne(p):
    """Hoch-/Tiefkerne im Luftdruckfeld (hPa) auf dem EU-Gitter: lokale Extrema im Umkreis ~550 km,
    die sich (>= 2 hPa) vom Mittel im Umkreis abheben, auch Nebenzentren. Rückgabe [{t, lat, lon, hpa}]."""
    from scipy.ndimage import gaussian_filter, maximum_filter, minimum_filter, uniform_filter
    GLON, GLAT = gitter()
    st = 6                                            # ~17 km Raster
    q = p[::st, ::st]
    la, lo = GLAT[::st, ::st], GLON[::st, ::st]
    gueltig = np.isfinite(q)
    qf = gaussian_filter(np.where(gueltig, q, np.nanmean(q)), 2.0)
    km = (LON1 - LON0) / WIDTH * st * 111.2 * math.cos(math.radians(50))
    n = int(550 / km) | 1
    umfeld = uniform_filter(qf, size=int(1000 / km) | 1, mode="nearest")
    rand = int(60 / km)
    innen = np.zeros_like(gueltig)
    innen[rand:-rand, rand:-rand] = True
    out = []
    for typ, ext, cond in (("H", maximum_filter, lambda v, u: v >= 1013 and v - u >= 2),
                           ("T", minimum_filter, lambda v, u: v <= 1014 and u - v >= 2)):
        m = (qf == ext(qf, size=n, mode="nearest")) & gueltig & innen
        for i, j in zip(*np.nonzero(m)):
            v, u = float(qf[i, j]), float(umfeld[i, j])
            if cond(v, u):
                out.append({"t": typ, "lat": round(float(la[i, j]), 2), "lon": round(float(lo[i, j]), 2), "hpa": int(round(v))})
    return out


def druckkerne2(p, min_klar=0.4):
    """Hoch-/Tiefkerne, auch schwache (abgenommen 27.12.2026). Für jedes lokale Druckextrem wird gemessen:
    tiefe = mittlerer Druck auf einem Ring in 250–350 km minus Kerndruck (bei Hochs umgekehrt),
    geschlossen = Anteil der Ringpunkte, die mehr als 0,3 hPa höher (Hoch: tiefer) liegen.
    klar = tiefe x geschlossen; ein Kern zählt ab 0,4 hPa. Kerne näher als 300 km: nur der klarere.
    Rückgabe [{t, lat, lon, hpa, klar}]."""
    from scipy.ndimage import gaussian_filter, maximum_filter, minimum_filter, map_coordinates
    GLON, GLAT = gitter()
    st = 6
    q = p[::st, ::st]
    la, lo = GLAT[::st, ::st], GLON[::st, ::st]
    ok = np.isfinite(q)
    qf = gaussian_filter(np.where(ok, q, np.nanmean(q)), 2.0)
    H, W = qf.shape
    y0, y1 = B.merc(LAT0), B.merc(LAT1)

    def idx(lon_, lat_):
        c = (lon_ - LON0) / (LON1 - LON0) * W - 0.5
        ym = np.log(np.tan(np.pi / 4 + np.radians(np.clip(lat_, -85, 85)) / 2))
        r = (y1 - ym) / (y1 - y0) * H - 0.5
        return r, c

    def kmd(a, b):
        l_ = math.radians((a[1] + b[1]) / 2)
        return 6371 * math.radians(math.hypot((a[0] - b[0]) * math.cos(l_), a[1] - b[1]))

    winkel = np.radians(np.arange(0, 360, 15))
    out = []
    for typ, ext, vz in (("T", minimum_filter, 1.0), ("H", maximum_filter, -1.0)):
        for i, j in zip(*np.nonzero((qf == ext(qf, size=7, mode="nearest")) & ok)):
            if not (2 < i < H - 3 and 2 < j < W - 3): continue
            lon_, lat_ = float(lo[i, j]), float(la[i, j]); pk = float(qf[i, j])
            rs, cs = [], []
            for d in (250.0, 300.0, 350.0):
                lo2 = lon_ + d * np.cos(winkel) / (111.32 * math.cos(math.radians(lat_)))
                la2 = lat_ + d * np.sin(winkel) / 110.57
                r, c = idx(lo2, la2); rs.append(r); cs.append(c)
            r = np.concatenate(rs); c = np.concatenate(cs)
            drin = (r >= 0) & (r <= H - 1) & (c >= 0) & (c <= W - 1)
            if drin.sum() < 30: continue
            ring = map_coordinates(qf, [r[drin], c[drin]], order=1)
            tiefe = vz * (ring.mean() - pk)
            geschl = float(np.mean(vz * (ring - pk) > 0.3))
            klar = tiefe * geschl
            if typ == "H" and pk < 1010: continue            # „Hoch“ zwischen zwei Tiefs ist nur ein Rücken
            if klar >= min_klar:
                out.append({"t": typ, "lat": round(lat_, 2), "lon": round(lon_, 2), "hpa": int(round(pk)),
                            "klar": round(float(klar), 2)})
    out.sort(key=lambda k: -k["klar"]); fertig = []
    for k in out:
        if all(o["t"] != k["t"] or kmd((k["lon"], k["lat"]), (o["lon"], o["lat"])) > 300 for o in fertig):
            fertig.append(k)
    return fertig


def isobaren(p, abstand=5):
    """Isobaren (Linien gleichen Luftdrucks) alle `abstand` hPa als GeoJSON-Linien."""
    import contourpy
    from scipy.ndimage import gaussian_filter
    GLON, GLAT = gitter()
    st = 4                                            # ~11 km Raster
    q = p[::st, ::st]
    la, lo = GLAT[::st, ::st], GLON[::st, ::st]
    ok = np.isfinite(q)
    qf = gaussian_filter(np.where(ok, q, np.nanmean(q)), 1.5)
    qf = np.ma.masked_array(qf, ~ok)
    gen = contourpy.contour_generator(lo, la, qf, line_type="Separate")
    f = []
    for lev in range(int(np.nanmin(q) // abstand * abstand), int(np.nanmax(q)) + abstand, abstand):
        for seg in gen.lines(lev):
            if len(seg) < 4:
                continue
            seg = seg[::2] if len(seg) > 40 else seg
            f.append({"type": "Feature", "properties": {"hpa": lev},
                      "geometry": {"type": "LineString", "coordinates": [[round(float(x), 2), round(float(y), 2)] for x, y in seg]}})
    return {"type": "FeatureCollection", "features": f}


def fronten(t850, rh850, u850, v850, p=None, kerne=None, rr=None):
    """Objektive Frontenanalyse (nach Hewson 1998) aus ICON-EU 850 hPa, als GeoJSON-Linien.

    Thermischer Parameter ist die äquivalentpotentielle Temperatur theta_e. Kalt-/Warmfronten liegen dort,
    wo der Betrag des theta_e-Gradienten quer zur Frontalzone sein Maximum hat (d|grad|/dn = 0) und die
    Zone kräftig genug ist. Zusätzlich zählt das Bodendruckfeld: Fronten liegen in Tiefdruckrinnen, wo die
    Isobaren zyklonal geknickt sind (Laplace des Drucks > 0). Dort reicht eine schwächere Frontalzone, in
    Hochdruckrücken und bei sehr hohem Druck wird nichts gezeichnet.
    Art: weht der Wind von der kalten zur warmen Seite, schiebt sich Kaltluft vor (Kaltfront), umgekehrt
    Warmfront; ist er schwach, quasistationär.
    Okklusion: Achse der Warmluftzunge (theta_e-Rücken) in einer Tiefdruckrinne nahe einem Tiefkern.
    Die Linien sind so orientiert, dass die Zugrichtung links liegt (für die Symbole)."""
    import contourpy
    from scipy.ndimage import gaussian_filter, map_coordinates, distance_transform_edt
    GLON, GLAT = gitter()
    st = 8                                                  # ca. 22 km Raster
    la, lo = GLAT[::st, ::st], GLON[::st, ::st]
    T, RH = t850[::st, ::st], rh850[::st, ::st]
    U, V = u850[::st, ::st], v850[::st, ::st]
    ok = np.isfinite(T) & np.isfinite(RH)
    tc = np.where(ok, T, np.nanmean(T)) - 273.15
    e = np.clip(np.where(ok, RH, 50.0), 1, 100) / 100 * 6.112 * np.exp(17.67 * tc / (tc + 243.5))
    r = 0.622 * e / (850.0 - e)
    the = (tc + 273.15 + 2.5e6 * r / 1004.0) * (1000.0 / 850.0) ** 0.2854
    the = gaussian_filter(the, 2.5)                        # Frontalzonen, keine Kleinstrukturen
    U = gaussian_filter(np.nan_to_num(U), 2.0); V = gaussian_filter(np.nan_to_num(V), 2.0)
    dx = np.radians(lo[0, 1] - lo[0, 0]) * 6371.0 * np.cos(np.radians(la))
    dy = np.abs(np.gradient(la, axis=0)) * np.pi / 180 * 6371.0

    def grad(a):
        gy_, gx_ = np.gradient(a)
        return gx_ / dx, -gy_ / dy                          # je km, y nach Norden

    gx, gy = grad(the)
    G = np.hypot(gx, gy) * 100                              # K je 100 km
    nx, ny = gx / np.maximum(G / 100, 1e-9), gy / np.maximum(G / 100, 1e-9)   # zeigt zur warmen Seite
    Gx, Gy = grad(G)
    D = Gx * nx + Gy * ny
    Dx, Dy = grad(D)
    DD = Dx * nx + Dy * ny                                  # < 0: Maximum, nicht Minimum
    # Bodendruck: Rinnen (zyklonale Krümmung) und Gradient
    if p is not None:
        P = p[::st, ::st]
        P = gaussian_filter(np.where(np.isfinite(P), P, np.nanmean(P)), 2.0)
        px_, py_ = grad(P)
        pxx, _ = grad(px_); _, pyy = grad(py_)
        LAP = (pxx + pyy) * 1e4                             # hPa je (100 km)^2
        PG = np.hypot(px_, py_) * 100                       # hPa je 100 km
    else:
        P = np.full(G.shape, 1010.0); LAP = np.zeros(G.shape); PG = np.ones(G.shape)
    rinne = np.clip(LAP / 0.6, 0, 1)                        # 0 .. 1 je nach Stärke der Rinne
    if rr is not None:                                      # großflächiger Niederschlag gehört meist zu einer Front
        R8 = gaussian_filter(np.nan_to_num(rr[::st, ::st], nan=0.0), 3.0)
        regen = np.clip(R8 / 0.8, 0, 1)
    else:
        regen = np.zeros(G.shape)
    MIN_G = 3.2 - 1.2 * rinne - 1.0 * regen                 # in Rinnen und Regengebieten reicht eine schwächere Zone
    zul = (LAP > -0.3) & (P < 1030) & ((PG > 0.25) | (LAP > 0.2) | (regen > 0.5))
    feats = []

    def linie(xs, ys, art, mx, my):
        dxs, dys = xs[-1] - xs[0], ys[-1] - ys[0]
        if (-dys) * mx + dxs * my < 0:
            xs, ys = xs[::-1], ys[::-1]
        k = max(1, len(xs) // 60)
        feats.append({"type": "Feature", "properties": {"typ": art},
                      "geometry": {"type": "LineString",
                                   "coordinates": [[round(float(x), 2), round(float(y), 2)] for x, y in zip(xs[::k], ys[::k])]}})

    def laenge(xs, ys):
        return float(np.sum(np.hypot(np.diff(xs) * 111.32 * np.cos(np.radians(ys[1:])), np.diff(ys) * 111.32)))

    def stuecke(seg, typ_fn, min_km):
        cc, rr = seg[:, 0], seg[:, 1]
        smp = lambda a: map_coordinates(a, [rr, cc], order=1, mode="nearest")  # noqa: E731
        typ, extra = typ_fn(smp)
        lon_s, lat_s = smp(lo), smp(la)
        i = 0
        while i < len(typ):
            j = i
            while j + 1 < len(typ) and typ[j + 1] == typ[i]:
                j += 1
            if typ[i] and j - i >= 2:
                xs, ys = lon_s[i:j + 1], lat_s[i:j + 1]
                if laenge(xs, ys) >= min_km:
                    yield int(typ[i]), xs, ys, slice(i, j + 1), extra
            i = j + 1

    # --- Okklusionen (zuerst): theta_e-Rücken (Warmluftzunge) in einer Rinne nahe einem Tiefkern
    tiefs = [k for k in (kerne or []) if k.get("t") == "T"]
    okkl_achse = np.zeros(G.shape, bool)
    km_px = float(np.median(dy))
    if tiefs:
        nah = np.full(G.shape, np.inf)
        for k in tiefs:
            d = np.hypot((lo - k["lon"]) * 111.32 * np.cos(np.radians(la)), (la - k["lat"]) * 111.32)
            nah = np.minimum(nah, d)
        th3 = gaussian_filter(the, 1.5)
        tx, ty = grad(th3)
        txx, txy = grad(tx); _, tyy = grad(ty)
        # kleinster Eigenwert der Hesse-Matrix (stärkste Krümmung quer zum Rücken) und seine Richtung
        sp = (txx + tyy) / 2
        wurz = np.sqrt(((txx - tyy) / 2) ** 2 + txy ** 2)
        lam = sp - wurz                                     # K/km^2, < 0 am Rücken
        ang = 0.5 * np.arctan2(2 * txy, txx - tyy) + np.pi / 2
        ex, ey = np.cos(ang), np.sin(ang)
        R_ = tx * ex + ty * ey                              # = 0 auf der Rückenachse
        LAM = lam * 1e4                                     # K je (100 km)^2
        zul_o = (LAM < -0.25) & (nah < 900) & (LAP > 0.15)
        gen2 = contourpy.contour_generator(np.arange(R_.shape[1]), np.arange(R_.shape[0]), np.where(ok, R_, np.nan), line_type="Separate")

        def typ_okkl(smp):
            gut = smp(zul_o.astype(float)) > 0.5
            vn = smp(U) * smp(ex) + smp(V) * smp(ey)
            return gut.astype(int), (smp(ex), smp(ey), vn)

        # je Tief höchstens eine Okklusion: die Achse, die am nächsten am Kern beginnt (< 350 km), bei
        # Gleichstand die längere
        beste = {}
        for seg in gen2.lines(0.0):
            if len(seg) < 4:
                continue
            for _, xs, ys, sl, (sex, sey, svn) in stuecke(seg, typ_okkl, 250.0):
                for ti, k in enumerate(tiefs):
                    dk = np.hypot((xs - k["lon"]) * 111.32 * np.cos(np.radians(ys)), (ys - k["lat"]) * 111.32)
                    if dk.min() > 350:
                        continue
                    wert = dk.min() - 0.3 * laenge(xs, ys)
                    if ti not in beste or wert < beste[ti][0]:
                        beste[ti] = (wert, xs, ys, seg[sl], np.mean(sex[sl]), np.mean(sey[sl]), np.mean(svn[sl]))
        for wert, xs, ys, sg, mex, mey, mvn in beste.values():
            sgn = 1 if mvn >= 0 else -1                       # Zugrichtung mit dem Wind quer zur Achse
            linie(xs, ys, "okkl", sgn * mex, sgn * mey)
            rr_, cc_ = np.clip(sg[:, 1].astype(int), 0, G.shape[0] - 1), np.clip(sg[:, 0].astype(int), 0, G.shape[1] - 1)
            okkl_achse[rr_, cc_] = True
    # --- Kalt-, Warm-, stationäre Fronten
    gen = contourpy.contour_generator(np.arange(D.shape[1]), np.arange(D.shape[0]), np.where(ok, D, np.nan), line_type="Separate")
    # Flanken der Warmluftzunge sind Teil der Okklusion, keine eigenen Kalt-/Warmfronten
    bei_okkl = (distance_transform_edt(~okkl_achse) * km_px < 180) if okkl_achse.any() else np.zeros(G.shape, bool)

    def typ_front(smp):
        g, dd, mg, zz = smp(G), smp(DD), smp(MIN_G), smp(zul.astype(float))
        vn = smp(U) * smp(nx) + smp(V) * smp(ny)            # Wind zur warmen Seite (m/s)
        gut = (g > mg) & (dd < 0) & (zz > 0.5) & (smp(bei_okkl.astype(float)) < 0.5)
        return np.where(vn > 1.5, 1, np.where(vn < -1.5, 2, 3)) * gut, (smp(nx), smp(ny))

    for seg in gen.lines(0.0):
        if len(seg) < 4:
            continue
        for t, xs, ys, sl, (snx, sny) in stuecke(seg, typ_front, 350.0):
            art = {1: "kalt", 2: "warm", 3: "stat"}[t]
            f = -1 if art == "warm" else 1
            linie(xs, ys, art, f * np.mean(snx[sl]), f * np.mean(sny[sl]))

    return {"type": "FeatureCollection", "features": nachbearbeiten(feats, tiefs)}


def nachbearbeiten(feats, tiefs):
    """Fronten wie in einer Analysekarte: gleichartige Stücke mit kleinen Lücken verbinden, kurze Reste
    weglassen, Linien glätten; die Okklusion bis in den Tiefkern verlängern und Kalt- und Warmfront am
    anderen Ende der Okklusion (Okklusionspunkt) zusammenführen."""
    km = lambda a, b: math.hypot((a[0] - b[0]) * 111.32 * math.cos(math.radians((a[1] + b[1]) / 2)), (a[1] - b[1]) * 111.32)  # noqa: E731
    linien = [(f["properties"]["typ"], [list(c) for c in f["geometry"]["coordinates"]]) for f in feats]
    # 1) verbinden (Richtung bleibt erhalten: Ende an Anfang)
    geaendert = True
    while geaendert:
        geaendert = False
        for i in range(len(linien)):
            for j in range(len(linien)):
                if i == j or linien[i][0] != linien[j][0]:
                    continue
                if km(linien[i][1][-1], linien[j][1][0]) < 220:
                    linien[i] = (linien[i][0], linien[i][1] + linien[j][1])
                    del linien[j]
                    geaendert = True
                    break
            if geaendert:
                break

    def laenge(c):
        return sum(km(c[k], c[k + 1]) for k in range(len(c) - 1))

    def glatt(c, n=5):
        if len(c) < 5:
            return c
        a = np.array(c, float)
        for _ in range(2):
            b = a.copy()
            for k in range(1, len(a) - 1):
                lo_, hi_ = max(0, k - n // 2), min(len(a), k + n // 2 + 1)
                b[k] = a[lo_:hi_].mean(0)
            a = b
        return a.tolist()

    linien = [(t, glatt(c)) for t, c in linien if laenge(c) >= (250 if t == "okkl" else 500)]
    # 2) Okklusion ins Tief verlängern, Kalt-/Warmfront am Okklusionspunkt treffen lassen
    for i, (t, c) in enumerate(linien):
        if t != "okkl" or not tiefs:
            continue
        tief = min(tiefs, key=lambda k: min(km(c[0], (k["lon"], k["lat"])), km(c[-1], (k["lon"], k["lat"]))))
        tp = (tief["lon"], tief["lat"])
        if km(c[-1], tp) < km(c[0], tp):
            c.append([tp[0], tp[1]]); punkt = c[0]
        else:
            c.insert(0, [tp[0], tp[1]]); punkt = c[-1]
        for art in ("kalt", "warm"):
            beste = None
            for j, (t2, c2) in enumerate(linien):
                if t2 != art:
                    continue
                for ende in (0, -1):
                    d = km(c2[ende], punkt)
                    if d < 600 and (beste is None or d < beste[0]):
                        beste = (d, j, ende)
            if beste:
                _, j, ende = beste
                c2 = linien[j][1]
                if ende == 0:
                    c2.insert(0, [punkt[0], punkt[1]])
                else:
                    c2.append([punkt[0], punkt[1]])
    out = []
    for t, c in linien:
        out.append({"type": "Feature", "properties": {"typ": t},
                    "geometry": {"type": "LineString", "coordinates": [[round(float(x), 2), round(float(y), 2)] for x, y in c]}})
    return out

def main():
    from scipy.ndimage import distance_transform_edt, gaussian_filter
    from scipy.spatial import cKDTree

    os.makedirs(OUT, exist_ok=True)
    run = neuester_lauf()
    alt = {}
    try:
        alt = json.load(open(os.path.join(OUT, "meta.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        pass
    now = dt.datetime.now(dt.timezone.utc)
    h0 = now.replace(minute=0, second=0, microsecond=0)
    if alt.get("lauf") == run and alt.get("version") == 60 and alt.get("bis") and dt.datetime.fromisoformat(alt["bis"]) >= h0 + dt.timedelta(hours=25):
        B.log("ICON-EU", run, "unverändert – Dateien aus dem Cache")
        return
    B.log("ICON-EU neuer Lauf", run)
    t0 = dt.datetime.strptime(run, "%Y-%m-%dT%H:%M").replace(tzinfo=dt.timezone.utc)

    get = lambda var, lead: B.grib_values(B.get(NWP_EU + f"{var}/r/{run}/s/{B.lead_name(lead * 60)}"))  # noqa: E731
    lat = get("CLAT", 0)
    lon = get("CLON", 0)
    tree = cKDTree(B.xyz(lat, lon))
    GLON, GLAT = gitter()
    d, idx = tree.query(B.xyz(GLAT, GLON).reshape(-1, 3), k=1, distance_upper_bound=9.0 / 6371.0)
    inside = np.isfinite(d).reshape(GLAT.shape)
    idx = np.where(np.isfinite(d), idx, 0).reshape(GLAT.shape)
    G = lambda a: np.where(inside, a[idx], np.nan)  # noqa: E731

    # ICON-D2-Gebiet auf dem EU-Gitter -> Gewicht für ICON-EU (0 im D2-Kern, 1 außerhalb)
    d2run = B.pick_run(now)[0]
    d2tree = cKDTree(B.xyz(B.grib_values(B.get(B.NWP + f"CLAT/r/{d2run}/s/PT000H00M.grib2")),
                           B.grib_values(B.get(B.NWP + f"CLON/r/{d2run}/s/PT000H00M.grib2"))))
    dd, _ = d2tree.query(B.xyz(GLAT, GLON).reshape(-1, 3), k=1, distance_upper_bound=5.0 / 6371.0)
    in_d2 = np.isfinite(dd).reshape(GLAT.shape)
    in_d2 &= (GLON > B.LON0) & (GLON < B.LON1) & (GLAT > B.LAT0) & (GLAT < B.LAT1)  # D2-Kartenbild
    px_km = (LON1 - LON0) / WIDTH * 111.2 * math.cos(math.radians(50))
    # Nahtloser Übergang: ICON-D2 übernimmt am eigenen Gebietsrand die ICON-EU-Werte und blendet
    # erst nach innen auf seine eigenen Werte über (build.py, Rohfelder unten). ICON-EU wird deshalb
    # im D2-Gebiet hart ausgespart – nur ein Pixel Überlappung, damit keine Lücke entsteht.
    d_km = distance_transform_edt(in_d2) * px_km
    w_eu = (d_km <= 1.5 * px_km).astype("float32")
    # Ausschnitt der Rohfelder für build.py (D2-Kartenbild + 1° Rand)
    rsel = np.where((GLAT[:, 0] > B.LAT0 - 1) & (GLAT[:, 0] < B.LAT1 + 1))[0]
    csel = np.where((GLON[0, :] > B.LON0 - 1) & (GLON[0, :] < B.LON1 + 1))[0]
    r0, r1, c0, c1 = rsel[0], rsel[-1] + 1, csel[0], csel[-1] + 1
    os.makedirs(os.path.join(OUT, "roh"), exist_ok=True)

    orte_def = json.load(open(os.path.join(B.HERE, "orte.json"), encoding="utf-8"))
    orte = {}
    for liste in orte_def.values():
        for o in liste:
            _, k = tree.query(B.xyz(float(o[1]), float(o[2])))
            gi = int(np.argmin(np.abs(GLAT[:, 0] - float(o[1])))); gj = int(np.argmin(np.abs(GLON[0, :] - float(o[2]))))
            orte[o[0]] = {"k": int(k), "ij": (gi, gj), "temp": {}, "zustand": {}, "schnee": {}}

    stunden = []
    kach_stunden = []
    fr_daten = {}            # je Stunde: Felder und Linien für die zweite Frontenrunde (verfolgte Punkte)
    sk_felder = {}           # je Stunde: verkleinerte Felder für den Fronten-Sandkasten (eu/felder_alle.npz)
    SIG = 1.2
    cache = {}

    # Felder der nächsten Stunden parallel vom DWD laden, während die aktuelle Stunde gerechnet wird
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=8)
    futs = {}
    VARS = ["T_2M", "CLCT", "WW", "TOT_PREC", "SNOW_GSP", "VMAX_10M", "U_10M", "V_10M", "PMSL", "H_SNOW"] + \
           [f"{v}/lvt1/100/lv1/85000" for v in ("T", "RELHUM", "U", "V")]

    def vorladen(ld, alle=True):
        for var in (VARS if alle else ["TOT_PREC", "SNOW_GSP"]):
            if (var, ld) not in cache and (var, ld) not in futs:
                futs[(var, ld)] = pool.submit(get, var, ld)

    def f(var, lead):
        if (var, lead) not in cache:
            try:
                fu = futs.pop((var, lead), None)
                cache[(var, lead)] = fu.result() if fu is not None else get(var, lead)
            except Exception as e:  # noqa: BLE001
                B.log("EU fehlt:", var, lead, e)
                cache[(var, lead)] = None
        return cache[(var, lead)]

    for s in range(STUNDEN):
        valid = h0 + dt.timedelta(hours=s)
        lead = int(round((valid - t0).total_seconds() / 3600))
        if lead < 1:
            continue
        for ld in (lead - 1, lead, lead + 1, lead + 2):
            if ld >= 0:
                vorladen(ld, alle=ld >= lead)
        t2, cl, ww = f("T_2M", lead), f("CLCT", lead), f("WW", lead)
        hs = f("H_SNOW", lead)                                   # Schneehöhe (m)
        tp1, tp0 = f("TOT_PREC", lead), f("TOT_PREC", lead - 1)
        sn1, sn0 = f("SNOW_GSP", lead), f("SNOW_GSP", lead - 1)
        vmax, u, v = f("VMAX_10M", lead), f("U_10M", lead), f("V_10M", lead)
        if any(x is None for x in (t2, cl, ww, tp1, tp0)):
            continue
        key = valid.strftime("%Y%m%d%H")
        t2 = t2 - 273.15
        rr = np.clip(tp1 - tp0, 0, None)
        snow = np.clip(sn1 - sn0, 0, None) if (sn1 is not None and sn0 is not None) else np.zeros_like(rr)
        RR, T2, WW = G(rr), G(t2), G(ww)
        rate = gaussian_filter(np.nan_to_num(RR, nan=0.0).astype("float32"), SIG)
        # Verfahren S1 für die ersten Stunden (Jetzt-Bild außerhalb ICON-D2): radarartige Struktur statt glatter Summen
        w = np.nan_to_num(WW, nan=-1).astype(int)
        with np.errstate(invalid="ignore", divide="ignore"):
            snow_f = G(snow) / np.where(RR > 0.02, RR, np.nan)
        typ = np.zeros(GLAT.shape, dtype=np.int8)
        typ[T2 <= 2.0] = B.TYPEN.index("sleet")
        typ[T2 <= 0.5] = B.TYPEN.index("snow")
        mp = RR > 0.02
        typ[mp & (snow_f < 0.2)] = B.TYPEN.index("rain")
        typ[mp & (snow_f >= 0.2) & (snow_f < 0.8)] = B.TYPEN.index("sleet")
        typ[mp & (snow_f >= 0.8)] = B.TYPEN.index("snow")
        typ[np.isin(w, [71, 73, 75, 77, 85, 86])] = B.TYPEN.index("snow")
        typ[np.isin(w, [56, 57, 66, 67])] = B.TYPEN.index("freezing")
        regen = typ == B.TYPEN.index("rain")          # Feinregeln nur, wo bis hierher Regen herauskommt
        typ[regen & np.isin(w, [68, 69, 83, 84])] = B.TYPEN.index("sleet")
        typ[regen & np.isin(w, [96, 99])] = B.TYPEN.index("hail")
        anteil = np.stack([gaussian_filter((typ == ti).astype("float32"), SIG * 2) for ti in range(len(B.TYPEN))])
        anteil[B.TYPEN.index("freezing")] *= 2.0
        anteil[B.TYPEN.index("hail")] *= 2.0
        vor = typ
        typ = np.argmax(anteil, axis=0).astype(np.int8)
        typ[(vor == B.TYPEN.index("snow")) & np.isin(typ, [B.TYPEN.index("sleet"), B.TYPEN.index("hail")])] = B.TYPEN.index("snow")
        import niederschlag_nach as NN
        _kw = NN.modell_konv(w, rate, px_km)   # 0 stratiform … 1 Schauer/Gewitter (aus WW)

        if s <= 3:
            try:  # Konvektionsanteil des Modells: (RAIN_CON + SNOW_CON) / TOT_PREC; R = Anteil · 255, G = Schauer-/Gewittercode (WW 80–99), A = Niederschlag > 0,02 mm/h
                rc1, rc0, sc1, sc0 = f("RAIN_CON", lead), f("RAIN_CON", lead - 1), f("SNOW_CON", lead), f("SNOW_CON", lead - 1)
                if rc1 is not None and rc0 is not None:
                    kon = np.clip(rc1 - rc0, 0, None) + (np.clip(sc1 - sc0, 0, None) if (sc1 is not None and sc0 is not None) else 0)
                    with np.errstate(invalid="ignore", divide="ignore"):
                        anteil_k = np.clip(np.nan_to_num(G(kon) / np.where(RR > 0.02, RR, np.nan), nan=0.0), 0, 1)
                    _ka = np.zeros(GLAT.shape + (4,), np.uint8)
                    _ka[..., 0] = (anteil_k * 255).astype(np.uint8)
                    _ka[..., 1] = np.where((w >= 80) & (w <= 99), 255, 0).astype(np.uint8)
                    _ka[..., 3] = np.where(np.nan_to_num(RR, nan=0) > 0.02, 255, 0).astype(np.uint8)
                    B.save_png(_ka, f"eu/{key}_kanteil.png")
            except Exception as e:
                B.log("Konvektionsanteil (EU) nicht gespeichert:", repr(e))
        if s <= 1:
            try:  # Rohdaten des Modells (ohne Radartextur) für Vergleiche: R/G = mm/h * 100 (16 bit), B = Typ, A = gültig
                _roh_v = np.clip(np.nan_to_num(np.asarray(rate, np.float64)) * 100, 0, 65535).astype(np.uint16)
                _roh = np.zeros(rate.shape + (4,), np.uint8)
                _roh[..., 0] = _roh_v >> 8; _roh[..., 1] = _roh_v & 255; _roh[..., 2] = np.asarray(typ, np.uint8); _roh[..., 3] = 255
                B.save_png(_roh, f"eu/{key}_roh.png")
            except Exception as e:
                B.log("Rohniederschlag (EU) nicht gespeichert:", repr(e))
        _s1_bild = None
        if s <= 3:
            # Verfahren S1: dreifache Auflösung, Muster in festen Koordinaten (gleich wie im ICON-D2-Bild)
            try:
                import cv2
                import radar_textur as RT
                _s1_h, _s1_w = rate.shape
                _s1_gr = lambda a, art=cv2.INTER_LINEAR: cv2.resize(np.asarray(a, np.float32), (_s1_w * 3, _s1_h * 3), interpolation=art)  # noqa: E731
                _s1_r = np.clip(_s1_gr(rate, cv2.INTER_CUBIC), 0, None)
                import niederschlag_nach as NN
                _s1_mla, _s1_mlo = NN.muster_koordinaten(_s1_gr(GLAT), _s1_gr(GLON), valid)
                _s1_la, _s1_lo = _s1_gr(GLAT), _s1_gr(GLON)
                _s1_k = np.clip(_s1_gr(_kw), 0, 1)
                _s1_bed, _s1_bz = NN.bedeckung_zu("eu", _s1_la, _s1_lo, valid)
                _s1_bias = None
                if _s1_bed is not None:
                    _s1_z, _s1_KR = NN.zellsignal(_s1_bed, px_km / 3)
                    _s1_k = np.maximum(_s1_k, _s1_KR)
                    _s1_bias = 1.2 * (2 * _s1_z - 1) * _s1_k
                _s1_t = RT.textur(_s1_r, None, np.ones_like(_s1_r), px_km / 3, NN.MUSTER_SEED, lat=_s1_mla, lon=_s1_mlo,
                                  konv=_s1_k, bias=_s1_bias)
                _s1_typ = cv2.resize(typ.astype(np.uint8), (_s1_w * 3, _s1_h * 3), interpolation=cv2.INTER_NEAREST)
                _s1_formtreu = False
                try:  # V28-Nachbearbeitung (Satellit nur, wenn zeitnah: sonst ohne Konvektions-/Wolkenfilter)
                    _s1_t = NN.nachbearbeiten(_s1_t, px_km / 3, np.ones_like(_s1_t), _s1_bed,
                                              seed=NN.MUSTER_SEED, konv=_s1_k)
                    _s1_formtreu = True
                    B.log("Nachbearbeitung V28 (EU)", key, "Satellit:", _s1_bz if _s1_bed is not None else "nicht zeitnah")
                except Exception as e:
                    B.log("Nachbearbeitung V28 (EU) fehlgeschlagen:", repr(e))
                _s1_bild = B.niederschlag_rgba(_s1_t, _s1_typ, _s1_gr(w_eu), up=1.0, formtreu=_s1_formtreu)
            except Exception as e:  # noqa: BLE001
                B.log("Radartextur S1 (EU) fehlgeschlagen:", repr(e))
        if _s1_bild is not None:
            # hoch aufgelöst als Kartenkacheln (nur der sichtbare Ausschnitt wird geladen), dazu ein halb so großes Bild
            # für die Symbole und als Rückfall
            try:
                import shutil
                shutil.rmtree(os.path.join(OUT, "k", key), ignore_errors=True)
                n_k = B.kacheln_pal(_s1_bild, (LON0, LAT0, LON1, LAT1), os.path.join(OUT, "k", key), 3, 7)
                if n_k:
                    kach_stunden.append(key)
                B.log("EU Niederschlag", key, "als", n_k, "Kacheln")
            except Exception as e:
                B.log("Kacheln Niederschlag (EU) fehlgeschlagen:", repr(e))
            _s1_h2, _s1_w2 = _s1_bild.shape[0] // 2, _s1_bild.shape[1] // 2
            B.save_png_pal(cv2.resize(_s1_bild, (_s1_w2, _s1_h2), interpolation=cv2.INTER_NEAREST), f"eu/{key}_precip.png")
        else:
            # spätere Stunden: gleiches Verfahren (S1 + V28 ohne Satellitenfilter) in Modellauflösung
            _pg, _pf = rate, False
            try:
                import radar_textur as RT
                import niederschlag_nach as NN
                _sd = NN.MUSTER_SEED
                _mla, _mlo = NN.muster_koordinaten(GLAT, GLON, valid)
                _pg = RT.textur(np.clip(np.nan_to_num(np.asarray(rate, np.float32)), 0, None), None, np.ones(rate.shape, np.float32), px_km, _sd,
                                lat=_mla, lon=_mlo, konv=_kw)
                _pg = NN.nachbearbeiten(_pg, px_km, np.ones(rate.shape, np.float32), None, seed=_sd, konv=_kw)
                _pf = True
            except Exception as e:
                B.log("EU Prognose", key, "Radartextur/V28 fehlgeschlagen:", repr(e))
            B.save_png_pal(B.niederschlag_rgba(_pg, typ, w_eu.astype("float32"), up=2.0, formtreu=_pf), f"eu/{key}_precip.png")
        fogf = gaussian_filter(np.isin(w, [45, 48]).astype("float32"), SIG * 1.5)   # wie die Nebelebene der Karte

        c = np.clip(gaussian_filter(np.nan_to_num(G(cl), nan=0.0), 0.8) / 100.0, 0, 1)
        kv = np.where(np.isin(w, [95, 96, 97, 98, 99]), 1.0, np.where(np.isin(w, [80, 81, 82, 83, 84, 85, 86]), 0.55, 0.0))
        kv = np.clip(gaussian_filter(kv.astype("float32"), 1.0) * 1.5, 0, 1)
        # Darstellung wie die Satellitenwolken: 1,5-fache Auflösung, geschärfte Ränder, Schauerwolken heller
        B.save_webp(B.wolken_echt(c, w_eu.astype("float32"), up=1.0, kv=kv, km_px=2.87), f"eu/{key}_clouds.webp")
        if s <= 12:                                     # Bedeckung im ganzen Europa-Gebiet (für das Nacht-Satbild, sat.py)
            B.save_png(np.dstack([(np.clip(np.nan_to_num(G(cl), nan=0.0) / 100.0, 0, 1) * 255).astype(np.uint8)] * 3
                                 + [np.full(c.shape, 255, np.uint8)]), f"eu/{key}_bed.png")
        if s <= 10:                                     # Testebene: Modellbedeckung unbearbeitet
            roh = np.zeros(c.shape + (4,), np.uint8); roh[..., :3] = 255
            roh[..., 3] = (np.clip(c, 0, 1) * 230 * w_eu).astype(np.uint8)
            B.save_png(roh, f"eu/{key}_clouds_roh.png")
            # (hohe Wolken für ICON-EU vorerst nicht – Abruf verlängerte den Lauf zu stark)
        kt = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
        kt[..., 0] = (c * 255).astype(np.uint8)
        kt[..., 1] = (kv * 255).astype(np.uint8)
        kt[..., 3] = 255
        B.save_png(kt, f"eu/{key}_konv.png")

        # Wetterraster für weitere Orte (wie wx_<n>.png in build.py), jede 2. Zeile/Spalte
        try:
            sl = (slice(None, None, 2), slice(None, None, 2))
            tt = np.nan_to_num(T2[sl], nan=-99.0)
            r2 = rate[sl]
            tt = np.where((r2 >= B.STARK) & (tt > 0), np.maximum(tt - 1.0, 0.0), tt)
            cc = np.nan_to_num(G(cl)[sl], nan=0.0)
            bo2 = np.nan_to_num(G(vmax)[sl], nan=0.0) * 3.6 if vmax is not None else np.zeros(r2.shape)
            # gleiche Textlogik wie die eigenen Orte (Stärke, Schneesturm, nachts klar, Nebel wie auf der Karte)
            zc = B.zustand_index(typ[sl].astype(int), r2, cc, fogf[sl] >= 0.33, bo2,
                                 B.sonnenhoehe_grad(GLAT[sl], GLON[sl], valid) < -1)
            wx = np.zeros(tt.shape + (4,), dtype=np.uint8)
            wx[..., 0] = np.clip(np.round((tt + 50.0) * 2.0), 0, 254).astype(np.uint8)
            wx[..., 1] = zc.astype(np.uint8)
            wx[..., 2] = B.schnee_code(G(hs)[sl] * 100.0 if hs is not None else np.zeros(tt.shape))
            wx[..., 3] = np.where(tt > -98, 255, 0).astype(np.uint8)
            B.save_png(wx, f"eu/{key}_wx.png")
        except Exception as e:  # noqa: BLE001
            B.log("EU-Wetterraster fehlgeschlagen:", repr(e))


        e = np.clip((fogf - 0.25) / 0.35, 0.0, 1.0)
        e = e * e * (3 - 2 * e)                                  # wie ICON-D2 (weicher Rand)
        rgba = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
        rgba[..., 0], rgba[..., 1], rgba[..., 2] = 255, 214, 10
        rgba[..., 3] = (e * 175 * w_eu * (1 - B.d2_rampe(GLON, GLAT))).astype(np.uint8)
        B.save_png(rgba, f"eu/{key}_fog.png")
        if s <= 12:                                     # Rohfeld für die Kombination mit dem Satellitennebel (sat.py)
            np.savez_compressed(os.path.join(OUT, "roh", key + "_nebel.npz"), f=(np.clip(fogf, 0, 1) * 255).astype(np.uint8))

        # Rohfelder für den nahtlosen Übergang im ICON-D2-Bild
        np.savez_compressed(os.path.join(OUT, "roh", key + ".npz"),
                            lat=GLAT[r0:r1, 0].astype("float32"), lon=GLON[0, c0:c1].astype("float32"),
                            rr=gaussian_filter(np.nan_to_num(RR, nan=0.0).astype("float32"), SIG)[r0:r1, c0:c1].astype("float16"),
                            typ=typ[r0:r1, c0:c1].astype(np.int8),
                            cl=c[r0:r1, c0:c1].astype("float16"),
                            fog=fogf[r0:r1, c0:c1].astype("float16"), kv=kv[r0:r1, c0:c1].astype("float16"),
                            kw=_kw[r0:r1, c0:c1].astype("float16"))

        # Hoch- und Tiefkerne aus dem Luftdruck (PMSL)
        try:
            pm = f("PMSL", lead)
            kerne = druckkerne(G(pm) / 100.0) if pm is not None else []
            if pm is not None:
                try:
                    json.dump(isobaren(G(pm) / 100.0, 1), open(os.path.join(OUT, f"{key}_isobaren.json"), "w"), separators=(",", ":"))
                except Exception as e:  # noqa: BLE001
                    B.log("Isobaren fehlgeschlagen:", repr(e))
                # Luftdruckraster für feine Isobaren auf den höchsten Zoomstufen (0,5 / 0,2 hPa, in der Karte berechnet):
                # jedes 3. Gitterfeld, Wert = (hPa - 900) * 100 als 16 bit in Rot/Grün, Alpha = gültig
                try:
                    from scipy.ndimage import gaussian_filter as _g
                    _p_wert = G(pm) / 100.0
                    _p_ok = np.isfinite(_p_wert)
                    _p_wert = _g(np.where(_p_ok, _p_wert, np.nanmean(_p_wert)), 1.0)[::3, ::3]
                    _p_ok = _p_ok[::3, ::3]
                    _p_v = np.clip(np.round((_p_wert - 900.0) * 100.0), 0, 65535).astype(np.uint16)
                    _p_rgba = np.zeros(_p_v.shape + (4,), np.uint8)
                    _p_rgba[..., 0] = _p_v >> 8
                    _p_rgba[..., 1] = _p_v & 255
                    _p_rgba[..., 3] = np.where(_p_ok, 255, 0)
                    B.save_png(_p_rgba, f"eu/{key}_p.png")
                except Exception as e:  # noqa: BLE001
                    B.log("Druckraster fehlgeschlagen:", repr(e))
        except Exception as e:  # noqa: BLE001
            B.log("Druckkerne fehlgeschlagen:", e)
            kerne = []
        # Anzeige: neue Kernsuche (auch schwache Kerne, mit Klarheit); die Fronten rechnen weiter mit `kerne`
        try:
            anzeige = druckkerne2(G(pm) / 100.0) if pm is not None else kerne
        except Exception as e:  # noqa: BLE001
            B.log("Kernsuche (neu) fehlgeschlagen:", repr(e)); anzeige = kerne
        json.dump(anzeige, open(os.path.join(OUT, f"{key}_druck.json"), "w"), separators=(",", ":"))

        # Wetterfronten aus 850 hPa (objektive Analyse)
        try:
            pl = lambda var: f(f"{var}/lvt1/100/lv1/85000", lead)  # noqa: E731
            t8, r8, u8, v8 = pl("T"), pl("RELHUM"), pl("U"), pl("V")
            if all(x is not None for x in (t8, r8, u8, v8)):
                try:
                    import fronten_demo as FDM
                    import fronten_w28 as FW            # Verfahren W33.6 (abgenommen 29.12.2026), Regeln in docs/fronten_kriterien.md
                    _fd = FW.erste_runde(G(t8), G(r8), G(u8), G(v8), G(pm) / 100.0, RR, c, kerne, T2,
                                         [dict(k) for k in anzeige])
                    fr_daten[key] = _fd
                    try:                                  # für den Sandkasten: jedes 8. Gitterfeld, float16
                        _k8 = lambda a: np.asarray(a, np.float32)[::8, ::8].astype(np.float16)  # noqa: E731
                        sk_felder[key] = {"t8": _k8(G(t8) - 273.15), "r8": _k8(G(r8)), "u8": _k8(G(u8)), "v8": _k8(G(v8)),
                                          "pm": _k8(G(pm) / 100.0 - 1000.0), "rr": _k8(RR), "cl": _k8(c), "t2": _k8(T2),
                                          "kerne": json.dumps(kerne), "druck": json.dumps(anzeige)}
                    except Exception as e:  # noqa: BLE001
                        B.log("Sandkasten-Felder", key, "fehlgeschlagen:", repr(e))
                    fr = FDM.fc_aus_linien(_fd[7])       # vorläufig; das Regelwerk läuft nach der Verfolgung der Punkte
                except Exception as e:  # noqa: BLE001
                    B.log("Fronten W33.6 fehlgeschlagen, Verfahren V5.4:", repr(e))
                    try:
                        fr = FDM.live_fronten(G(t8), G(r8), G(u8), G(v8), G(pm) / 100.0, RR, c, kerne)
                    except Exception as e2:  # noqa: BLE001
                        B.log("Fronten V5.4 fehlgeschlagen, altes Verfahren:", repr(e2))
                        fr = fronten(G(t8), G(r8), G(u8), G(v8), G(pm) / 100.0 if pm is not None else None, kerne, RR)
                json.dump(fr, open(os.path.join(OUT, f"{key}_fronten.json"), "w"), separators=(",", ":"))
                if s == 1:
                    B.log("Fronten:", len(fr["features"]), "Linien")
                # Luftmassen aus der ÄPT in 850 hPa (Ebene „Luftmassen (ÄPT)“)
                try:
                    import luftmassen as LM
                    _lm_bild, _lm_fc = LM.luftmassen(G(t8), G(r8), GLAT, GLON, valid)
                    B.save_webp(_lm_bild, f"eu/{key}_aept.webp", q=80)
                    json.dump(_lm_fc, open(os.path.join(OUT, f"{key}_aept.json"), "w"), separators=(",", ":"))
                except Exception as e:  # noqa: BLE001
                    B.log("Luftmassen (ÄPT)", key, "fehlgeschlagen:", repr(e))
            for var in ("T", "RELHUM", "U", "V"):
                cache.pop((f"{var}/lvt1/100/lv1/85000", lead), None)
        except Exception as e:  # noqa: BLE001
            B.log("Fronten fehlgeschlagen:", repr(e))

        # Sturmböen-Pfeile außerhalb des D2-Kerns (0,4°-Raster)
        pts = []
        if vmax is not None and u is not None and v is not None:
            pts = B.boeen_punkte(lat, lon, vmax * 3.6, u, v, 0.8,
                                 lambda la, lo: LON0 <= lo <= LON1 and LAT0 <= la <= LAT1 and          # nur im Kartenausschnitt
                                 float(w_eu[min(GLAT.shape[0] - 1, max(0, int(np.searchsorted(-GLAT[:, 0], -la)))),
                                            min(WIDTH - 1, max(0, int((lo - LON0) / (LON1 - LON0) * WIDTH)))]) > 0.5)
        json.dump(pts, open(os.path.join(OUT, f"{key}_wind.json"), "w"), separators=(",", ":"))
        if vmax is not None:
            B.save_png(B.boeen_rgba(np.nan_to_num(G(vmax), nan=0.0) * 3.6, w_eu.astype("float32")), f"eu/{key}_boeen.png")

        for name, o in orte.items():
            k = o["k"]
            t = float(t2[k])
            wk = int(ww[k]) if np.isfinite(ww[k]) else -1
            r_here = float(rr[k])
            if r_here >= B.STARK and t > 0:
                t = max(t - 1.0, 0.0)
            gi, gj = o["ij"]
            r_here = max(r_here, float(rate[gi, gj]))     # Niederschlag wie auf der Karte (geglättet)
            ti = int(typ[gi, gj])                     # Niederschlagsart wie auf der Karte (Temperatur, Schneeanteil, Wettercode)
            nebel_hier = wk in (45, 48) or float(fogf[gi, gj]) >= 0.33
            boe = float(vmax[k]) * 3.6 if vmax is not None and np.isfinite(vmax[k]) else 0.0
            z = B.ZUSTAENDE[int(B.zustand_index(ti, r_here, float(np.nan_to_num(cl[k])), nebel_hier, boe,
                                                B.sonnenhoehe_grad(float(lat[k]), float(lon[k]), valid) < -1))]
            o["temp"][key] = round(t, 1)
            o["zustand"][key] = z
            if hs is not None and np.isfinite(hs[k]):
                cm = float(hs[k]) * 100.0
                o["schnee"][key] = int(round(cm)) if cm >= 0.5 else 0
        stunden.append(key)
        B.log("EU Stunde", key, "fertig")

    # Tiefs, Okklusions- und Wellenpunkte über die Stunden verfolgen (feste Nummern), Flackern weg, Lücken füllen,
    # Lage glätten – und die Fronten mit diesen Punkten neu legen, damit sie von Karte zu Karte zusammenpassen
    try:
        import fronten_zeit as FZ
        import fronten_demo as FDM
        ks = [k for k in stunden if k in fr_daten]
        if ks:
            xs_t = FZ.verfolgen(ks, [[(x[1][0], x[1][1], x) for x in fr_daten[k][5]] for k in ks])
            ys_t = FZ.verfolgen(ks, [[(y[1][0], y[1][1], y) for y in fr_daten[k][6]] for k in ks])
            neu_gelegt = 0
            import fronten_w28 as FW
            for h, k in enumerate(ks):
                xs, ys, xs0, ys0 = fr_daten[k][3], fr_daten[k][4], fr_daten[k][5], fr_daten[k][6]
                fx = [(p[3][0], (p[1], p[2]), p[3][2]) for p in xs_t[h]]
                fy = [(p[3][0], (p[1], p[2]), p[3][2]) for p in ys_t[h]]
                try:                                     # Regelwerk W33.6, mit den verfolgten Punkten, wenn sie abweichen
                    fest = (fx, fy) if (FZ.anders(fx, xs0) or FZ.anders(fy, ys0)) else None
                    fc2, xs, ys = FW.legen(fr_daten[k], fest)
                    json.dump(fc2, open(os.path.join(OUT, f"{k}_fronten.json"), "w"), separators=(",", ":"))
                    neu_gelegt += fest is not None
                except Exception as e:  # noqa: BLE001
                    B.log("Fronten Regelwerk W33.6", k, "fehlgeschlagen:", repr(e))
                pk = []
                for art, liste, spur in (("x", xs, xs_t[h]), ("y", ys, ys_t[h])):
                    for p in liste:
                        q = (float(p[1][0]), float(p[1][1]))
                        pk.append({"k": art, "nr": FZ.nummer_zu(q, spur), "lon": round(q[0], 3), "lat": round(q[1], 3)})
                json.dump(pk, open(os.path.join(OUT, f"{k}_punkte.json"), "w"), separators=(",", ":"))
            B.log("Punkte verfolgt:", len({p[0] for h in xs_t for p in h}), "Okklusionspunkte,",
                  len({p[0] for h in ys_t for p in h}), "Wellenpunkte; Fronten neu gelegt in", neu_gelegt, "Stunden")
        # Tiefs (Anzeige) nummerieren
        tk = [k for k in stunden if os.path.exists(os.path.join(OUT, f"{k}_druck.json"))]
        dr = [json.load(open(os.path.join(OUT, f"{k}_druck.json"))) for k in tk]
        tt = FZ.verfolgen(tk, [[(c["lon"], c["lat"], i) for i, c in enumerate(d) if c.get("t") == "T"] for d in dr],
                          grund_km=250.0, je_stunde_km=80.0, glaetten=False, min_stunden=1)
        for h, k in enumerate(tk):
            for nr, _, _, i, eingesetzt in tt[h]:
                if not eingesetzt and i < len(dr[h]):
                    dr[h][i]["nr"] = nr
            json.dump(dr[h], open(os.path.join(OUT, f"{k}_druck.json"), "w"), separators=(",", ":"))
    except Exception as e:  # noqa: BLE001
        B.log("Verfolgung der Punkte/Tiefs fehlgeschlagen:", repr(e))
    fr_daten.clear()

    # Fronten zeitlich glätten (jede Stunde orientiert sich an den Nachbarstunden)
    try:
        import fronten_demo as FDM
        vorher, nachher = FDM.zeit_glaetten_dateien(OUT, stunden)
        B.log("Fronten zeitlich geglättet:", vorher, "->", nachher, "Linien")
    except Exception as e:  # noqa: BLE001
        B.log("Zeitliche Glättung der Fronten fehlgeschlagen:", repr(e))

    # nach der Glättung: Knotenregel und Abstandsverfahren (W33.6), damit sich auch geglättete Fronten nicht kreuzen
    try:
        import fronten_demo as FDM
        import fronten_w28 as FW
        geaendert = 0
        for k in stunden:
            ff, fp, fd = (os.path.join(OUT, f"{k}_{n}.json") for n in ("fronten", "punkte", "druck"))
            if not (os.path.exists(ff) and os.path.exists(fp)):
                continue
            lin = FDM.linien_aus_fc(json.load(open(ff)))
            pk = json.load(open(fp)); dr = json.load(open(fd)) if os.path.exists(fd) else []
            pts = pk.get("features", pk) if isinstance(pk, dict) else pk
            xy = [((q["geometry"]["coordinates"] if "geometry" in q else (q["lon"], q["lat"])),
                   ((q.get("properties") or q).get("k"))) for q in pts]
            ys_ = [tuple(c) for c, art in xy if art == "y"]
            anker = [tuple(c) for c, _ in xy] + [(t["lon"], t["lat"]) for t in dr if t.get("t") == "T"]
            neu = FW.nach_glaettung(lin, anker, ys_)
            if len(neu) != len(lin) or any(len(a[1]) != len(b[1]) for a, b in zip(neu, lin)):
                geaendert += 1
            json.dump(FDM.fc_aus_linien(neu, symbole=True), open(ff, "w"), separators=(",", ":"))
        B.log("Fronten nach der Glättung geprüft (keine Kreuzungen):", geaendert, "Stunden angepasst")
    except Exception as e:  # noqa: BLE001
        B.log("Kreuzungsprüfung nach der Glättung fehlgeschlagen:", repr(e))

    # Sandkasten: Felder aller Zeitschritte in einer Datei (für die Entwicklung der Frontenverfolgung)
    try:
        if sk_felder:
            z = {}
            for k, d in sk_felder.items():
                for n, a in d.items():
                    z[f"{k}_{n}"] = a
                for n in ("fronten", "punkte"):
                    x = os.path.join(OUT, f"{k}_{n}.json")
                    if os.path.exists(x):
                        z[f"{k}_{n}"] = open(x).read()
            z["meta"] = json.dumps({"lauf": run, "stunden": sorted(sk_felder),
                                    "hinweis": "t8 in °C, pm als hPa-1000, jedes 8. Gitterfeld des EU-Gitters"})
            # im eu-Ordner: der bleibt zwischen den Läufen erhalten (Strato: Ordner, GitHub: Cache)
            np.savez_compressed(os.path.join(OUT, "felder_alle.npz"), **z)
            B.log("Sandkasten-Felder gespeichert:", len(sk_felder), "Stunden")
    except Exception as e:  # noqa: BLE001
        B.log("Sandkasten-Felder speichern fehlgeschlagen:", repr(e))

    # alte Stunden aufräumen
    for fn in os.listdir(OUT):
        if fn[:10].isdigit() and fn[:10] not in stunden:
            os.remove(os.path.join(OUT, fn))
    if os.path.isdir(os.path.join(OUT, "k")):
        import shutil
        for fn in os.listdir(os.path.join(OUT, "k")):
            if fn not in kach_stunden:
                shutil.rmtree(os.path.join(OUT, "k", fn), ignore_errors=True)
    for fn in os.listdir(os.path.join(OUT, "roh")):
        if fn[:10] not in stunden:
            os.remove(os.path.join(OUT, "roh", fn))
    json.dump({n: {"temp": o["temp"], "zustand": o["zustand"]} for n, o in orte.items()},
              open(os.path.join(OUT, "orte.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({"lauf": run, "version": 60, "stunden": stunden, "kacheln": kach_stunden,
               "bis": (h0 + dt.timedelta(hours=STUNDEN - 1)).isoformat(),
               "bounds": [[LON0, LAT1], [LON1, LAT1], [LON1, LAT0], [LON0, LAT0]]},
              open(os.path.join(OUT, "meta.json"), "w", encoding="utf-8"))
    tag = run.replace(":", "") + "_" + h0.strftime("%Y%m%d%H")
    print("EU_RUN=" + tag)
    if os.environ.get("GITHUB_OUTPUT"):
        open(os.environ["GITHUB_OUTPUT"], "a").write("eu_run=" + tag + "\n")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        B.log("EU-FEHLER:", repr(e))
        # ICON-EU ist nur Hintergrund: Fehler bricht den Lauf nicht ab
