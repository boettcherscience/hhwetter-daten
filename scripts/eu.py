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
    """Hoch-/Tiefkerne im Luftdruckfeld (hPa) auf dem EU-Gitter: lokale Extrema im Umkreis ~900 km,
    die sich deutlich (>= 3 hPa) vom Mittel im Umkreis abheben. Rückgabe [{t, lat, lon, hpa}]."""
    from scipy.ndimage import gaussian_filter, maximum_filter, minimum_filter, uniform_filter
    GLON, GLAT = gitter()
    st = 6                                            # ~17 km Raster
    q = p[::st, ::st]
    la, lo = GLAT[::st, ::st], GLON[::st, ::st]
    gueltig = np.isfinite(q)
    qf = gaussian_filter(np.where(gueltig, q, np.nanmean(q)), 2.0)
    km = (LON1 - LON0) / WIDTH * st * 111.2 * math.cos(math.radians(50))
    n = int(900 / km) | 1
    umfeld = uniform_filter(qf, size=int(1400 / km) | 1, mode="nearest")
    rand = int(150 / km)
    innen = np.zeros_like(gueltig)
    innen[rand:-rand, rand:-rand] = True
    out = []
    for typ, ext, cond in (("H", maximum_filter, lambda v, u: v >= 1013 and v - u >= 3),
                           ("T", minimum_filter, lambda v, u: v <= 1012 and u - v >= 3)):
        m = (qf == ext(qf, size=n, mode="nearest")) & gueltig & innen
        for i, j in zip(*np.nonzero(m)):
            v, u = float(qf[i, j]), float(umfeld[i, j])
            if cond(v, u):
                out.append({"t": typ, "lat": round(float(la[i, j]), 2), "lon": round(float(lo[i, j]), 2), "hpa": int(round(v))})
    return out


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
    if alt.get("lauf") == run and alt.get("version") == 10 and alt.get("bis") and dt.datetime.fromisoformat(alt["bis"]) >= h0 + dt.timedelta(hours=25):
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
            orte[o[0]] = {"k": int(k), "temp": {}, "zustand": {}}

    stunden = []
    SIG = 1.2
    cache = {}

    def f(var, lead):
        if (var, lead) not in cache:
            try:
                cache[(var, lead)] = get(var, lead)
            except Exception as e:  # noqa: BLE001
                B.log("EU fehlt:", var, lead, e)
                cache[(var, lead)] = None
        return cache[(var, lead)]

    for s in range(STUNDEN):
        valid = h0 + dt.timedelta(hours=s)
        lead = int(round((valid - t0).total_seconds() / 3600))
        if lead < 1:
            continue
        t2, cl, ww = f("T_2M", lead), f("CLCT", lead), f("WW", lead)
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
        typ[np.isin(w, [68, 69, 83, 84])] = B.TYPEN.index("sleet")
        typ[np.isin(w, [71, 73, 75, 77, 85, 86])] = B.TYPEN.index("snow")
        typ[np.isin(w, [56, 57, 66, 67])] = B.TYPEN.index("freezing")
        typ[np.isin(w, [96, 99])] = B.TYPEN.index("hail")
        anteil = np.stack([gaussian_filter((typ == ti).astype("float32"), SIG * 2) for ti in range(len(B.TYPEN))])
        anteil[B.TYPEN.index("freezing")] *= 2.0
        anteil[B.TYPEN.index("hail")] *= 2.0
        typ = np.argmax(anteil, axis=0).astype(np.int8)

        st = np.digitize(rate, B.STUFEN) - 1
        rgba = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
        for ti, name in enumerate(B.TYPEN):
            for si, c in enumerate(B.PALETTE[name]):
                m = (typ == ti) & (st == si)
                if m.any():
                    rgba[m, :3] = B.hexrgb(c)
                    rgba[m, 3] = 235
        rgba[..., 3] = (rgba[..., 3] * w_eu).astype(np.uint8)
        B.save_png(rgba, f"eu/{key}_precip.png")

        c = np.clip(gaussian_filter(np.nan_to_num(G(cl), nan=0.0), 0.8) / 100.0, 0, 1)
        g = (205 - c * 35).astype(np.uint8)
        rgba = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
        rgba[..., 0] = g
        rgba[..., 1] = g
        rgba[..., 2] = np.clip(g.astype(int) + 3, 0, 255).astype(np.uint8)
        rgba[..., 3] = (np.where(c < 0.05, 0, np.clip(30 + c ** 0.8 * 205, 0, 235)) * w_eu).astype(np.uint8)
        B.save_png(rgba, f"eu/{key}_clouds.png")
        kv = np.where(np.isin(w, [95, 96, 97, 98, 99]), 1.0, np.where(np.isin(w, [80, 81, 82, 83, 84, 85, 86]), 0.55, 0.0))
        kv = np.clip(gaussian_filter(kv.astype("float32"), 1.0) * 1.5, 0, 1)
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
            zc = np.where(cc < 10, 0, np.where(cc < 40, 1, np.where(cc < 80, 2, 3)))
            zc = np.where(r2 >= B.STUFEN[0], 5 + typ[sl].astype(int), zc)
            zc = np.where(np.isin(w[sl], [45, 48]), 4, zc)
            wx = np.zeros(tt.shape + (4,), dtype=np.uint8)
            wx[..., 0] = np.clip(np.round((tt + 50.0) * 2.0), 0, 254).astype(np.uint8)
            wx[..., 1] = zc.astype(np.uint8)
            wx[..., 3] = np.where(tt > -98, 255, 0).astype(np.uint8)
            B.save_png(wx, f"eu/{key}_wx.png")
        except Exception as e:  # noqa: BLE001
            B.log("EU-Wetterraster fehlgeschlagen:", repr(e))


        fogf = gaussian_filter(np.isin(w, [45, 48]).astype("float32"), SIG * 1.5)
        e = np.clip((fogf - 0.25) / 0.35, 0.0, 1.0)
        e = e * e * (3 - 2 * e)                                  # wie ICON-D2 (weicher Rand)
        rgba = np.zeros(GLAT.shape + (4,), dtype=np.uint8)
        rgba[..., 0], rgba[..., 1], rgba[..., 2] = 255, 214, 10
        rgba[..., 3] = (e * 175 * w_eu).astype(np.uint8)
        B.save_png(rgba, f"eu/{key}_fog.png")

        # Rohfelder für den nahtlosen Übergang im ICON-D2-Bild
        np.savez_compressed(os.path.join(OUT, "roh", key + ".npz"),
                            lat=GLAT[r0:r1, 0].astype("float32"), lon=GLON[0, c0:c1].astype("float32"),
                            rr=gaussian_filter(np.nan_to_num(RR, nan=0.0).astype("float32"), SIG)[r0:r1, c0:c1].astype("float16"),
                            typ=typ[r0:r1, c0:c1].astype(np.int8),
                            cl=c[r0:r1, c0:c1].astype("float16"),
                            fog=fogf[r0:r1, c0:c1].astype("float16"), kv=kv[r0:r1, c0:c1].astype("float16"))

        # Hoch- und Tiefkerne aus dem Luftdruck (PMSL)
        try:
            pm = f("PMSL", lead)
            kerne = druckkerne(G(pm) / 100.0) if pm is not None else []
            if pm is not None:
                try:
                    json.dump(isobaren(G(pm) / 100.0, 1), open(os.path.join(OUT, f"{key}_isobaren.json"), "w"), separators=(",", ":"))
                except Exception as e:  # noqa: BLE001
                    B.log("Isobaren fehlgeschlagen:", repr(e))
        except Exception as e:  # noqa: BLE001
            B.log("Druckkerne fehlgeschlagen:", e)
            kerne = []
        json.dump(kerne, open(os.path.join(OUT, f"{key}_druck.json"), "w"), separators=(",", ":"))

        # Sturmböen-Pfeile außerhalb des D2-Kerns (0,4°-Raster)
        pts = []
        if vmax is not None and u is not None and v is not None:
            pts = B.boeen_punkte(lat, lon, vmax * 3.6, u, v, 0.4,
                                 lambda la, lo: LON0 <= lo <= LON1 and LAT0 <= la <= LAT1 and          # nur im Kartenausschnitt
                                 float(w_eu[min(GLAT.shape[0] - 1, max(0, int(np.searchsorted(-GLAT[:, 0], -la)))),
                                            min(WIDTH - 1, max(0, int((lo - LON0) / (LON1 - LON0) * WIDTH)))]) > 0.5)
        json.dump(pts, open(os.path.join(OUT, f"{key}_wind.json"), "w"), separators=(",", ":"))

        for name, o in orte.items():
            k = o["k"]
            t = float(t2[k])
            wk = int(ww[k]) if np.isfinite(ww[k]) else -1
            r_here = float(rr[k])
            if r_here >= B.STARK and t > 0:
                t = max(t - 1.0, 0.0)
            if wk in (45, 48):
                z = "Nebel"
            elif r_here >= B.STUFEN[0]:
                z = "Schnee" if wk in (71, 73, 75, 77, 85, 86) else "Schneeregen" if wk in (68, 69, 83, 84) else \
                    "gefrierender Regen" if wk in (56, 57, 66, 67) else "Regen"
            else:
                cc = float(cl[k])
                z = "wolkenlos" if cc < 10 else "heiter" if cc < 40 else "wolkig" if cc < 80 else "bedeckt"
            o["temp"][key] = round(t, 1)
            o["zustand"][key] = z
        stunden.append(key)
        B.log("EU Stunde", key, "fertig")

    # alte Stunden aufräumen
    for fn in os.listdir(OUT):
        if fn[:10].isdigit() and fn[:10] not in stunden:
            os.remove(os.path.join(OUT, fn))
    for fn in os.listdir(os.path.join(OUT, "roh")):
        if fn[:10] not in stunden:
            os.remove(os.path.join(OUT, "roh", fn))
    json.dump({n: {"temp": o["temp"], "zustand": o["zustand"]} for n, o in orte.items()},
              open(os.path.join(OUT, "orte.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump({"lauf": run, "version": 10, "stunden": stunden,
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
