"""Radarartige Struktur für Modellniederschlag (Verfahren S1, abgenommen 27.12.2026, Grundlage R6.6).

Außerhalb der Radarabdeckung zeigt die Karte sonst geglättete Modellsummen (große, weiche Flächen).
Hier wird die Modellmenge P mit einem kleinteiligen Zufallsmuster wie in Radarbildern moduliert:
  - Muster aus zwei Skalen (Spektrum k^-2,5 leicht gestreckt entlang SW–NO, dazu k^-1,8), größte Strukturen ~80 km
  - lognormal: R = P * exp(1,1 G - 0,605), danach 60 % der Modellfläche mit Echo, der Rest stark abgeschwächt
  - am Radarrand läuft die echte Radarstruktur ins Muster weiter (kein Rand), Übergang in der Rate (logarithmisch)
  - Menge an das Radar kurz vor dem Rand angeglichen, sonst 80 % der Modellmenge
Das Muster ist je Stunde fest (gleicher Zufallsstartwert), damit es zwischen den 5-min-Läufen nicht flackert.
"""
import math

import numpy as np
from scipy.ndimage import gaussian_filter

EPS = 0.02
_CACHE = {}


def _feld(shape, beta, km_px, aniso=1.0, winkel=30.0, seed=1, gross_km=80.0):
    key = (shape, beta, round(km_px, 3), aniso, winkel, seed, gross_km)
    if key in _CACHE:
        return _CACHE[key]
    h, w = shape
    rng = np.random.default_rng(seed)
    n = rng.standard_normal(shape).astype(np.float32)
    ky = np.fft.fftfreq(h).astype(np.float32)[:, None]
    kx = np.fft.rfftfreq(w).astype(np.float32)[None, :]
    a = math.radians(winkel)
    ku = kx * math.cos(a) + ky * math.sin(a)
    kv = -kx * math.sin(a) + ky * math.cos(a)
    k = np.hypot(ku, kv * aniso)
    k[0, 0] = 1.0
    k = np.maximum(k, km_px / gross_km)
    import scipy.fft as sfft
    filt = (k ** (-beta / 2)).astype(np.float32)
    del k, ku, kv
    f = sfft.irfft2(sfft.rfft2(n, workers=-1) * filt, s=shape, workers=-1).astype(np.float32)
    del filt, n
    f = (f - f.mean()) / (f.std() + 1e-9)
    if len(_CACHE) > 8:
        _CACHE.clear()
    _CACHE[key] = f
    return f


def muster(shape, km_px, seed):
    g = 0.8 * _feld(shape, 2.5, km_px, aniso=2.0, seed=seed) + 0.6 * _feld(shape, 1.8, km_px, seed=seed + 1)
    return (g - g.mean()) / (g.std() + 1e-9)


# Gemeinsames Muster in festen geografischen Koordinaten (Mercator, ~1,3 km), damit ICON-D2-Bild, Hamburg-Feinbild
# und ICON-EU-Bild an ihren Rändern dieselbe Struktur haben (keine Kachelkanten)
GEO_LON0, GEO_LON1, GEO_LAT0, GEO_LAT1, GEO_DLON = -25.0, 46.0, 28.0, 72.0, 0.012
_GEO = {}
_GEO_TP = {}


def _merc(la):
    return np.degrees(np.log(np.tan(np.pi / 4 + np.radians(la) / 2)))


def muster_geo(lat, lon, seed, km_px=None):
    if seed not in _GEO:
        w = int(round((GEO_LON1 - GEO_LON0) / GEO_DLON))
        h = int(round((_merc(GEO_LAT1) - _merc(GEO_LAT0)) / GEO_DLON))
        km = GEO_DLON * 111.2 * math.cos(math.radians(52))
        _GEO.clear()
        _GEO[seed] = muster((h, w), km, seed)
        _CACHE.clear()
    from scipy.ndimage import map_coordinates
    g = _GEO[seed]
    if km_px is not None:
        # grobes Zielgitter (z. B. ICON-EU 2,9 km): Muster vorher tiefpassfiltern, sonst Pixelrauschen (Aliasing)
        sig = 0.45 * km_px / (GEO_DLON * 111.2 * math.cos(math.radians(52)))
        if sig > 0.6:
            key = (seed, round(sig, 1))
            if key not in _GEO_TP:
                _GEO_TP.clear()
                gt = gaussian_filter(g, sig)
                _GEO_TP[key] = (gt - gt.mean()) / (gt.std() + 1e-9)
            g = _GEO_TP[key]
    x = (np.asarray(lon, np.float64) - GEO_LON0) / GEO_DLON
    y = (_merc(GEO_LAT1) - _merc(np.asarray(lat, np.float64))) / GEO_DLON
    return map_coordinates(g, [y, x], order=1, mode="nearest").astype(np.float32)


def _konstanten(anteil):
    from scipy.special import ndtri
    gq = float(ndtri(1.0 - anteil))
    g = np.linspace(-6, 6, 4001)
    dichte = np.exp(-g * g / 2) / math.sqrt(2 * math.pi)
    f = np.exp(1.1 * g - 0.605) * np.where(g > gq, 1.0, 0.15)
    return gq, float(np.sum(f * dichte) * (g[1] - g[0]))


def textur(P, R, w, km_px, seed, anteil=0.60, menge=0.8, lat=None, lon=None, konv=None, bias=None):
    """P: Modellrate (mm/h), R: Radarrate (mm/h, NaN = keine Abdeckung) oder None,
    w: Anteil Muster 0..1 (0 = reines Radar, 1 = reines Muster), km_px: Gitterweite, seed: je Stunde.
    Gibt die gemischte Rate zurück."""
    P = np.nan_to_num(np.asarray(P, np.float32), nan=0.0)
    w = np.clip(np.asarray(w, np.float32), 0.0, 1.0)
    G = muster_geo(lat, lon, seed, km_px) if lat is not None else muster(P.shape, km_px, seed)
    if bias is not None:
        # konvektive Zellen dorthin legen, wo das Satbild Schauerwolken zeigt
        b = np.nan_to_num(np.asarray(bias, np.float32))
        G = (G + b) / np.sqrt(1.0 + float(np.mean(b * b)))
    hat_radar = R is not None and np.isfinite(R).any()
    if hat_radar:
        Rr = np.where(np.isfinite(R), np.nan_to_num(R, nan=0.0), 0.0).astype(np.float32)
        w = np.where(np.isfinite(R), w, 1.0)
        # echte Radarstruktur (Abweichung vom geglätteten Radar) läuft ins Muster weiter
        glatt = gaussian_filter(Rr, max(12.0 / km_px, 1.0))
        A = np.log((Rr + EPS) / (glatt + EPS))
        innen = (w < 0.05) & (glatt > 0.06)
        if innen.sum() > 200:
            A = (A - A[innen].mean()) / (A[innen].std() + 1e-6)
        else:
            A = np.zeros_like(A)
        G = ((1 - w) * A + w * G) / np.sqrt((1 - w) ** 2 + w ** 2 + 1e-9)
    if konv is None:
        S = P * np.exp(1.1 * G - 0.605)
        S = gaussian_filter(S, max(0.5 / km_px, 0.4))
        # Bedeckung und Menge unabhängig vom Gebiet (gleiche Regel im ICON-D2- und ICON-EU-Bild, keine Kante):
        # Echo, wo das Muster über seinem (1 - anteil)-Quantil liegt, sonst stark abgeschwächt; Menge = menge * Modell
        gq, m = _konstanten(anteil)
        S = np.where(G > gq, S, S * 0.15) * (menge / m)
    else:
        # stratiform (konv 0): schwaches Muster, 92 % der Fläche mit Echo -> flächig wie Landregen im Radar;
        # konvektiv (konv 1): wie bisher (kräftig, 60 %). Menge in beiden Fällen = menge * Modell (geschlossene Formel)
        from scipy.special import ndtr, ndtri
        k = np.clip(np.asarray(konv, np.float32), 0, 1)
        amp = 0.45 + (1.1 - 0.45) * k
        an = 0.92 + (anteil - 0.92) * k
        gq = ndtri(1.0 - an).astype(np.float32)
        S = P * np.exp(amp * G - 0.5 * amp * amp)
        S = gaussian_filter(S, max(0.5 / km_px, 0.4))
        pz = ndtr(amp - gq).astype(np.float32)
        m = pz + 0.15 * (1 - pz)
        S = np.where(G > gq, S, S * 0.15) * (menge / m)
    if not hat_radar:
        return np.where(w > 0, np.exp((1 - w) * np.log(P + EPS) + w * np.log(S + EPS)) - EPS, P).clip(0, None)
    out = np.exp((1 - w) * np.log(Rr + EPS) + w * np.log(S + EPS)) - EPS
    return out.clip(0, None).astype(np.float32)
