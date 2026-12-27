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
    ky = np.fft.fftfreq(h)[:, None]
    kx = np.fft.rfftfreq(w)[None, :]
    a = math.radians(winkel)
    ku = kx * math.cos(a) + ky * math.sin(a)
    kv = -kx * math.sin(a) + ky * math.cos(a)
    k = np.hypot(ku, kv * aniso)
    k[0, 0] = 1.0
    k = np.maximum(k, km_px / gross_km)
    f = np.fft.irfft2(np.fft.rfft2(n) * k ** (-beta / 2), s=shape).astype(np.float32)
    f = (f - f.mean()) / (f.std() + 1e-9)
    if len(_CACHE) > 8:
        _CACHE.clear()
    _CACHE[key] = f
    return f


def muster(shape, km_px, seed):
    g = 0.8 * _feld(shape, 2.5, km_px, aniso=2.0, seed=seed) + 0.6 * _feld(shape, 1.8, km_px, seed=seed + 1)
    return (g - g.mean()) / (g.std() + 1e-9)


def textur(P, R, w, km_px, seed, anteil=0.60, menge=0.8):
    """P: Modellrate (mm/h), R: Radarrate (mm/h, NaN = keine Abdeckung) oder None,
    w: Anteil Muster 0..1 (0 = reines Radar, 1 = reines Muster), km_px: Gitterweite, seed: je Stunde.
    Gibt die gemischte Rate zurück."""
    P = np.nan_to_num(np.asarray(P, np.float32), nan=0.0)
    w = np.clip(np.asarray(w, np.float32), 0.0, 1.0)
    G = muster(P.shape, km_px, seed)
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
    S = P * np.exp(1.1 * G - 0.605)
    S = gaussian_filter(S, max(0.5 / km_px, 0.4))
    modell = (w > 0.9) & (P > 0.06)
    if modell.sum() > 100:
        q = np.quantile(S[modell], 1.0 - anteil)
        S = np.where(S > q, S, S * 0.15)
        fak = menge * P[modell].mean() / max(S[modell].mean(), 1e-6)
        if hat_radar:
            ring = (w > 0.15) & (w < 0.6) & (P > 0.06)
            if ring.sum() > 200 and S[ring].mean() > 1e-6:
                fak = float(np.clip(Rr[ring].mean() / S[ring].mean(), 0.4 * fak, 2.0 * fak))
        S = S * fak
    if not hat_radar:
        return np.where(w > 0, np.exp((1 - w) * np.log(P + EPS) + w * np.log(S + EPS)) - EPS, P).clip(0, None)
    out = np.exp((1 - w) * np.log(Rr + EPS) + w * np.log(S + EPS)) - EPS
    return out.clip(0, None).astype(np.float32)
