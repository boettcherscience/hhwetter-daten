"""Luftmassen aus der äquivalentpotentiellen Temperatur (ÄPT, theta_e) in 850 hPa (ICON-EU).

Klassen (Winter / Sommer, theta_e in K):
  Kontinentale Arktikluft          < 273      | tritt kaum auf
  Maritime Arktikluft              273–277    | < 295
  Kontinentale Subpolarluft        278–282    | 295–299
  Maritime Subpolarluft            283–288    | 300–304
  Luft der mittleren Breiten       289–294    | 305–314
  Kontinentale (Sub-)Tropikluft    295–299    | 315–323
  Maritime (Sub-)Tropikluft        >= 300     | >= 324
Winterwerte November bis März, Sommerwerte Mai bis September; im April und Oktober gleiten die Grenzen
tageweise von einer Tabelle zur anderen (auf ganze K gerundet).
Die Sommergrenze der kontinentalen Arktikluft ist mit 280 K angesetzt (kommt im Sommer praktisch nicht vor).
"""
import math

import numpy as np

KLASSEN = [
    ("cA", "Kontinentale Arktikluft", "extrem kalt, sehr trocken", (95, 125, 205)),
    ("mA", "Maritime Arktikluft", "sehr kalt, mäßig feucht", (135, 170, 225)),
    ("cP", "Kontinentale Subpolarluft", "kalt im Winter / warm im Sommer, trocken", (180, 210, 235)),
    ("mP", "Maritime Subpolarluft", "kühl, feucht", (200, 230, 215)),
    ("mL", "Luft der mittleren Breiten", "gemäßigt, Alterungsprodukt", (245, 235, 190)),
    ("cT", "Kontinentale (Sub-)Tropikluft", "sehr warm bis heiß, trocken", (245, 200, 140)),
    ("mT", "Maritime (Sub-)Tropikluft", "sehr warm, sehr feucht / schwül", (235, 150, 110)),
]
# Untergrenzen der Klassen 2…7 (K)
WINTER = np.array([273.0, 278.0, 283.0, 289.0, 295.0, 300.0])
SOMMER = np.array([280.0, 295.0, 300.0, 305.0, 315.0, 324.0])


def grenzen(valid):
    """Klassengrenzen (Untergrenzen der Klassen 2…7) für das Datum valid und Winteranteil."""
    m, d = valid.month, valid.day
    if m in (11, 12, 1, 2, 3):
        w = 1.0
    elif m in (5, 6, 7, 8, 9):
        w = 0.0
    elif m == 4:
        w = 1.0 - (d - 1) / 30.0           # April: gleitend Winter -> Sommer
    else:
        w = (d - 1) / 31.0                 # Oktober: gleitend Sommer -> Winter
    return np.round(w * WINTER + (1 - w) * SOMMER), w


def theta_e(t850, rh850):
    T = np.asarray(t850, np.float64)
    ok = np.isfinite(T) & np.isfinite(rh850)
    tc = np.where(ok, T, np.nanmean(T)) - 273.15
    e = np.clip(np.where(ok, rh850, 50.0), 1, 100) / 100 * 6.112 * np.exp(17.67 * tc / (tc + 243.5))
    r = 0.622 * e / (850.0 - e)
    return ((tc + 273.15 + 2.5e6 * r / 1004.0) * (1000.0 / 850.0) ** 0.2854).astype(np.float32), ok


def luftmassen(t850, rh850, glat, glon, valid, schritt=2, alpha=255):
    """Bild (RGBA, jedes schritt-te Pixel des EU-Gitters) und GeoJSON mit Beschriftungen und ÄPT-Linien."""
    from scipy.ndimage import gaussian_filter, label, distance_transform_edt
    import contourpy
    the, ok = theta_e(t850[::schritt, ::schritt], rh850[::schritt, ::schritt])
    ok = ok & np.isfinite(the)
    the = gaussian_filter(np.where(ok, the, np.nanmean(the[ok])), 2.0)
    la, lo = glat[::schritt, ::schritt], glon[::schritt, ::schritt]
    g, w = grenzen(valid)
    kl = np.digitize(the, g)                                   # 0 … 6
    # weiche Übergänge: Farben je Klasse leicht verwischt
    farben = np.array([k[3] for k in KLASSEN], np.float32)
    rgb = np.zeros(the.shape + (3,), np.float32)
    for i in range(len(KLASSEN)):
        m = gaussian_filter((kl == i).astype(np.float32), 1.0)
        rgb += m[..., None] * farben[i]
    rgba = np.zeros(the.shape + (4,), np.uint8)
    rgba[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.where(ok, alpha, 0).astype(np.uint8)

    feats = []
    # Beschriftung: je zusammenhängendes Gebiet einer Klasse (ab ca. 60 000 km²) am Punkt mit dem größten Randabstand
    km_px = abs(lo[0, 1] - lo[0, 0]) * 111.2 * math.cos(math.radians(50))
    for i, (kurz, name, art, _) in enumerate(KLASSEN):
        lab, n = label((kl == i) & ok)
        if n == 0:
            continue
        gr = np.bincount(lab.ravel())
        for j in range(1, n + 1):
            if gr[j] * km_px * km_px < 60000:
                continue
            d = distance_transform_edt(lab == j)
            r, c = np.unravel_index(int(np.argmax(d)), d.shape)
            if d[r, c] * km_px < 90:
                continue
            if i == 0:
                bereich = f"< {g[0]:.0f} K"
            elif i == len(KLASSEN) - 1:
                bereich = f"≥ {g[-1]:.0f} K"
            else:
                bereich = f"{g[i - 1]:.0f}–{g[i] - 1:.0f} K"
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(float(lo[r, c]), 3), round(float(la[r, c]), 3)]},
                          "properties": {"art": "name", "k": kurz, "name": name, "t": art, "b": bereich, "r": round(float(d[r, c] * km_px))}})
    # nur die Grenzen zwischen den Luftmassenklassen (keine Isolinien)
    gen = contourpy.contour_generator(lo, la, np.where(ok, the, np.nan))
    for wert in [float(x) for x in g]:
        for seg in gen.lines(wert):
            if len(seg) < 12:
                continue
            seg = seg[::2]
            feats.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[round(float(x), 2), round(float(y), 2)] for x, y in seg]},
                          "properties": {"art": "grenze", "v": wert}})
    return rgba, {"type": "FeatureCollection", "features": feats, "winteranteil": round(float(w), 2),
                  "grenzen": [round(float(x), 1) for x in g]}
