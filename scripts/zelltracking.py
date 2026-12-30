"""Zelltracking: Gewitter-/Schauerzellen im Radar finden, über die Läufe verfolgen und ihre Zugbahn für die
nächsten 2 Stunden vorhersagen. Ergebnis zellen.json (GeoJSON) für die Kartenebene „Zelltracking“.

Zellen:     zusammenhängende Gebiete ab Stufe „stark“ (8,1 mm/h ≈ 40 dBZ), mindestens 8 km²
Kategorie:  mäßig ab 8,1 mm/h, stark ab 35,8 mm/h (≈ 50 dBZ), extrem ab 100 mm/h (≈ 57 dBZ)
Zug:        Phasenkorrelation zwischen Radar und DWD-Nowcast +15 min im Umfeld der Zelle; mit Verlauf (≥ 10 min)
            gemittelt mit der beobachteten Bahn
Prognose:   Bahn bis +120 min, Marken alle 15 min, Unsicherheitskegel (±12° um die Zugrichtung)
Art:        nach 850 hPa: unter −5 °C Schneeschauer, −5 … 0 °C Graupel, darüber Hagel möglich (nur „stark“/„extrem“)
"""
import json, math, os, datetime as dt
import numpy as np
from scipy import ndimage as nd

STUFE_M, STUFE_S, STUFE_X = 8.1, 35.8, 100.0
MIN_KM2 = 8.0
PROG_MIN = 120
ZUSTAND = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "radar_verlauf", "zellen_zustand.json")
RICHT = ["N", "NNO", "NO", "ONO", "O", "OSO", "SO", "SSO", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]


def _km(a, b):
    la = math.radians((a[1] + b[1]) / 2)
    return 6371 * math.radians(math.hypot((a[0] - b[0]) * math.cos(la), a[1] - b[1]))


def _versatz(p, dx_km, dy_km):
    return (p[0] + dx_km / (111.2 * math.cos(math.radians(p[1]))), p[1] + dy_km / 111.2)


def finden(R, glat, glon, px_km):
    R = np.nan_to_num(R, nan=0.0)
    Rs = nd.gaussian_filter(R, 1.0)
    lab, n = nd.label(Rs >= STUFE_M)
    if n == 0:
        return [], lab
    flaeche = nd.sum(np.ones_like(Rs), lab, range(1, n + 1)) * px_km * px_km
    spitze = nd.maximum(Rs, lab, range(1, n + 1))
    out = []
    for k in range(n):
        if flaeche[k] < MIN_KM2:
            continue
        m = lab == k + 1
        w = Rs[m]; jj, ii = np.nonzero(m)
        j = float((jj * w).sum() / w.sum()); i = float((ii * w).sum() / w.sum())
        out.append(dict(nr=k + 1, j=j, i=i, lon=float(glon[int(round(j)), int(round(i))]), lat=float(glat[int(round(j)), int(round(i))]),
                        km2=float(flaeche[k]), max=float(spitze[k]),
                        box=(int(jj.min()), int(jj.max()), int(ii.min()), int(ii.max()))))
    return out, lab


def zug_nowcast(R0, R15, z, px_km):
    """Verschiebung der Zelle in 15 min aus Radar → Nowcast (Phasenkorrelation im Umfeld ±40 km), km/h (ost, nord)."""
    import cv2
    r = int(40 / px_km)
    j0, j1 = max(0, int(z["j"]) - r), min(R0.shape[0], int(z["j"]) + r)
    i0, i1 = max(0, int(z["i"]) - r), min(R0.shape[1], int(z["i"]) + r)
    if j1 - j0 < 16 or i1 - i0 < 16:
        return None
    # nur die kräftigeren Echos zählen (sonst zieht der gleichmäßige Landregen die Verschiebung gegen null)
    f = lambda x: np.log1p(np.clip(np.nan_to_num(x, nan=0.0) - 1.9, 0, None)).astype(np.float32)  # noqa: E731
    a, b = f(R0[j0:j1, i0:i1]), f(R15[j0:j1, i0:i1])
    if float(a.max()) <= 0 or float(b.max()) <= 0:
        return None
    win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(a, b, win)
    if resp < 0.05:
        return None
    return dx * px_km * 4.0, -dy * px_km * 4.0            # Pixel je 15 min -> km/h; Zeilen laufen nach Süden


_GAZ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "web", "orte")
_GAZ_C = {}


def orte_im_gebiet(lo0, lo1, la0, la1, min_ew=3000):
    """Orte (GeoNames ≥ 3000 Einwohner, aus web/orte) im Rechteck: [{name, lat, lon, ew}]."""
    def lies(p):
        if p not in _GAZ_C:
            try:
                _GAZ_C[p] = json.load(open(p, encoding="utf-8"))
            except Exception:  # noqa: BLE001
                _GAZ_C[p] = []
        return _GAZ_C[p]
    rows = list(lies(os.path.join(_GAZ, "l0.json")))
    for la in range(int(math.floor(la0 / 2) * 2), int(math.floor(la1 / 2) * 2) + 1, 2):
        for lo in range(int(math.floor(lo0 / 2) * 2), int(math.floor(lo1 / 2) * 2) + 1, 2):
            rows += lies(os.path.join(_GAZ, "l1", f"{la}_{lo}.json"))
    return [dict(name=r[0], lat=r[1], lon=r[2], ew=r[3]) for r in rows
            if lo0 <= r[2] <= lo1 and la0 <= r[1] <= la1 and r[3] >= min_ew]


def _art(t850):
    if t850 is None:
        return None
    return "Schneeschauer" if t850 < -5 else ("Graupel" if t850 <= 0 else "Hagel möglich")


def verfolgen(R0, R15, zeit, glat, glon, px_km, orte, t850=None, log=print):
    """R0: Radar (mm/h) zur Zeit zeit, R15: DWD-Nowcast +15 min; orte: [{name, lat, lon, prio}]; t850(lon, lat) -> °C."""
    zellen, _ = finden(R0, glat, glon, px_km)
    try:
        alt = json.load(open(ZUSTAND, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        alt = {"naechste": 1, "zellen": []}
    t_alt = None
    if alt["zellen"]:
        t_alt = dt.datetime.fromisoformat(alt["zeit"])
    dt_min = (zeit - t_alt).total_seconds() / 60 if t_alt else None
    if dt_min is not None and not (0 < dt_min <= 20):
        alt["zellen"] = []; dt_min = None
    # Zuordnung zu den Zellen des letzten Laufs (vorhergesagte Lage, nächste zuerst)
    paare = []
    for a in alt["zellen"]:
        vx, vy = a.get("v", (0.0, 0.0))
        pv = _versatz((a["lon"], a["lat"]), vx * dt_min / 60, vy * dt_min / 60)
        for k, z in enumerate(zellen):
            d = _km(pv, (z["lon"], z["lat"]))
            if d <= 12 + 0.3 * math.hypot(vx, vy) * dt_min / 60:
                paare.append((d, a, k))
    belegt_a, belegt_z = set(), set()
    for d, a, k in sorted(paare, key=lambda x: x[0]):
        if a["id"] in belegt_a or k in belegt_z:
            continue
        belegt_a.add(a["id"]); belegt_z.add(k)
        zellen[k]["id"] = a["id"]; zellen[k]["verlauf"] = (a["verlauf"] + [[zeit.isoformat(), zellen[k]["lon"], zellen[k]["lat"]]])[-13:]
        zellen[k]["seit"] = a["seit"]
    for z in zellen:
        if "id" not in z:
            z["id"] = alt["naechste"]; alt["naechste"] += 1
            z["verlauf"] = [[zeit.isoformat(), z["lon"], z["lat"]]]; z["seit"] = zeit.isoformat()
    # Zug je Zelle
    feats = []
    for z in zellen:
        vn = zug_nowcast(R0, R15, z, px_km) if R15 is not None else None
        vb = None
        if len(z["verlauf"]) >= 3:
            t0 = dt.datetime.fromisoformat(z["verlauf"][0][0]); t1 = dt.datetime.fromisoformat(z["verlauf"][-1][0])
            h = (t1 - t0).total_seconds() / 3600
            if h >= 10 / 60:
                p0 = z["verlauf"][0][1:]; p1 = z["verlauf"][-1][1:]
                vb = ((p1[0] - p0[0]) * 111.2 * math.cos(math.radians(p1[1])) / h, (p1[1] - p0[1]) * 111.2 / h)
        if vn and vb:
            v = (0.5 * (vn[0] + vb[0]), 0.5 * (vn[1] + vb[1]))
        else:
            v = vn or vb or (0.0, 0.0)
        z["v"] = v
        tempo = math.hypot(*v)
        richtung = (math.degrees(math.atan2(v[0], v[1])) + 360) % 360
        kat = "extrem" if z["max"] >= STUFE_X else ("stark" if z["max"] >= STUFE_S else "mäßig")
        tt = t850(z["lon"], z["lat"]) if t850 else None
        art = _art(tt) if kat != "mäßig" else (("Schneeschauer" if tt is not None and tt < -5 else None))
        # Prognose: Mittellinie, Marken, Kegel
        mitte, links, rechts, marken = [], [], [], []
        if tempo >= 3:
            ex, ey = v[0] / tempo, v[1] / tempo; nx, ny = -ey, ex
            for t in range(0, PROG_MIN + 1, 5):
                d = tempo * t / 60
                c = _versatz((z["lon"], z["lat"]), ex * d, ey * d)
                bw = 2.5 + math.tan(math.radians(12)) * d          # Richtungsunsicherheit
                mitte.append(c)
                links.append(_versatz(c, nx * bw, ny * bw))
                rechts.append(_versatz(c, -nx * bw, -ny * bw))
                if t and t % 15 == 0:
                    uhr = (zeit + dt.timedelta(minutes=t)).astimezone(dt.timezone(dt.timedelta(hours=1)))
                    marken.append((c, t, uhr.strftime("%H:%M")))
        # Orte auf der Bahn (im Kegel)
        auf_bahn = []
        if mitte:
            xs_ = [c[0] for c in mitte]; ys_ = [c[1] for c in mitte]
            kandidaten = orte_im_gebiet(min(xs_) - 0.5, max(xs_) + 0.5, min(ys_) - 0.3, max(ys_) + 0.3) or orte
            for o in kandidaten:
                q = (o["lon"], o["lat"])
                ds = [_km(q, c) for c in mitte]
                k = int(np.argmin(ds)); bw = 2.5 + math.tan(math.radians(12)) * tempo * k * 5 / 60 + 2
                if ds[k] <= bw and 0 < k < len(mitte) - 1:
                    auf_bahn.append((k * 5, -o.get("ew", 10000 / o.get("prio", 3)), o["name"]))
            auf_bahn = sorted(sorted(auf_bahn, key=lambda x: x[1])[:8])      # die 8 größten Orte, nach Ankunftszeit
            gesehen, liste = set(), []
            for m_, _, n_ in auf_bahn:
                if n_ not in gesehen:
                    gesehen.add(n_); uhr = (zeit + dt.timedelta(minutes=m_)).astimezone(dt.timezone(dt.timedelta(hours=1)))
                    liste.append([n_, uhr.strftime("%H:%M")])
            auf_bahn = liste[:8]
        pr = dict(id=z["id"], kat=kat, mmh=round(z["max"], 1), km2=round(z["km2"]), tempo=round(tempo),
                  richtung=RICHT[int((richtung + 11.25) // 22.5) % 16] if tempo >= 3 else "–", art=art,
                  t850=None if tt is None else round(tt, 1), orte=auf_bahn,
                  seit=z["seit"], zeit=zeit.isoformat())
        feats.append({"type": "Feature", "properties": dict(pr, f="zelle"), "geometry": {"type": "Point", "coordinates": [z["lon"], z["lat"]]}})
        if len(z["verlauf"]) >= 2:
            feats.append({"type": "Feature", "properties": {"f": "bahn", "kat": kat},
                          "geometry": {"type": "LineString", "coordinates": [p[1:] for p in z["verlauf"]]}})
        if mitte:
            feats.append({"type": "Feature", "properties": {"f": "kegel", "kat": kat},
                          "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in links + rechts[::-1] + [links[0]]]]}})
            feats.append({"type": "Feature", "properties": {"f": "prognose", "kat": kat},
                          "geometry": {"type": "LineString", "coordinates": [list(p) for p in mitte]}})
            for c, t, uhr in marken:
                feats.append({"type": "Feature", "properties": {"f": "marke", "kat": kat, "t": t, "uhr": uhr},
                              "geometry": {"type": "Point", "coordinates": list(c)}})
    neu = {"zeit": zeit.isoformat(), "naechste": alt["naechste"],
           "zellen": [dict(id=z["id"], lon=z["lon"], lat=z["lat"], v=z["v"], verlauf=z["verlauf"], seit=z["seit"]) for z in zellen]}
    try:
        os.makedirs(os.path.dirname(ZUSTAND), exist_ok=True)
        json.dump(neu, open(ZUSTAND, "w", encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log("Zelltracking: Zustand nicht gespeichert:", repr(e))
    log("Zelltracking:", len(zellen), "Zellen", "(", sum(1 for z in zellen if len(z["verlauf"]) > 1), "verfolgt )")
    return {"type": "FeatureCollection", "zeit": zeit.isoformat(), "features": feats}
