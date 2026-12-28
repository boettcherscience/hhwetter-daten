"""Nachbearbeitung des Niederschlags "Jetzt" (Verfahren V28, im Sandkasten abgestimmt).

Eingang ist das Feld nach Verfahren S1 (Radar + Modell + Muster). Danach:
1. Konvektive Region und Wolkenfreiheit aus der Satelliten-Bedeckung (sat_roh/<bereich>_bed.npz).
2. Konvektiv UND wolkenfrei: Niederschlag entfernt (-100 %), nur außerhalb des Radars.
3. Leicht glätten, ohne ein Echo zu verlieren.
4. Stratiform flächiger: Lücken mit dem Niveau der Umgebung füllen (bis ca. 6 km).
5. Keine Stufe überspringen: Gefälle von ln(Rate) begrenzen, mit räumlich unregelmäßiger Steigung
   (keine gleich breiten Ringe, kein "Ausstanzen").
6. Übergang zum Radar wie live: im Radargebiet vom Rand nach innen über 80 km gleitend (Gewicht w80).
7. Im Radargebiet: kleine Löcher in Echos füllen, ganz leicht glätten; kein Echo wird entfernt.
"""
import os
import numpy as np
from scipy.ndimage import gaussian_filter, grey_dilation, label

STUFEN = [0.06, 0.4, 1.9, 8.1, 35.8, 150]
HIER = os.path.dirname(os.path.abspath(__file__))


def bedeckung(name, lat, lon):
    """Satelliten-Bedeckung (0..1) aus sat.py auf das Gitter lat/lon (2D); None, wenn nicht vorhanden."""
    try:
        from scipy.interpolate import RegularGridInterpolator as RGI
        z = np.load(os.path.join(HIER, "..", "sat_roh", f"{name}_bed.npz"))
        la, lo = z["lat"].astype("float64"), z["lon"].astype("float64")
        c = z["c"].astype("float32") / 255
        if la[0] > la[-1]:
            la, c = la[::-1], c[::-1]
        f = RGI((la, lo), c, bounds_error=False, fill_value=np.nan)
        out = f(np.stack([lat.ravel(), lon.ravel()], -1)).reshape(lat.shape)
        return out.astype("float32"), str(z["zeit"])
    except (OSError, KeyError, ValueError):
        return None, None


MUSTER_SEED = 4711          # ein festes Muster (nur eine Berechnung je Lauf); Bewegung über die Zugbahn
_ZUG = {}


def muster_koordinaten(lat, lon, valid):
    """Koordinaten, an denen das ortsfeste Muster für die Zeit valid gelesen wird: innerhalb eines 6-h-Blocks
    zieht das Muster mit der Zugbahn (Satellit, sat_roh/satfluss.npz) mit. Gleich in D2- und ICON-EU-Bild."""
    import datetime as _dt
    lat = np.asarray(lat, np.float64); lon = np.asarray(lon, np.float64)
    blk = valid.replace(minute=0, second=0, microsecond=0)
    blk = blk - _dt.timedelta(hours=blk.hour % 6)
    mins = (valid - blk).total_seconds() / 60.0
    dlo, dla = zug(lat, lon)
    k = mins / 30.0
    return lat - dla * k, lon - dlo * k


def zug(lat, lon):
    """Verlagerung (Grad Länge, Grad Breite) je 30 min aus der Satelliten-Zugbahn auf dem Gitter lat/lon."""
    lat = np.asarray(lat, np.float64); lon = np.asarray(lon, np.float64)
    key = (lat.shape, float(lat.flat[0]), float(lon.flat[0]))
    if key not in _ZUG:
        _ZUG.clear()
        dlo = np.zeros(lat.shape, np.float32); dla = np.zeros(lat.shape, np.float32)
        try:
            import cv2
            f = os.path.join(HIER, "..", "sat_roh", "satfluss.npz")
            if not os.path.exists(f):
                f = os.path.join(HIER, "..", "satfluss.npz")
            Z = np.load(f)
            flr, (EL0, EL1, EB0, EB1), (ew, eh) = Z["fl"], Z["box"], Z["wh"]
            fh, fw = flr.shape[:2]
            mer = lambda la: np.log(np.tan(np.pi / 4 + np.radians(la) / 2))  # noqa: E731
            ex = ((lon - EL0) / (EL1 - EL0) * fw).astype(np.float32)
            ey = ((mer(EB1) - mer(lat)) / (mer(EB1) - mer(EB0)) * fh).astype(np.float32)
            fx = cv2.remap(np.ascontiguousarray(flr[..., 0]), ex, ey, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            fy = cv2.remap(np.ascontiguousarray(flr[..., 1]), ex, ey, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            dlo = (fx * (EL1 - EL0) / ew).astype(np.float32)
            dla = (-np.degrees(fy * (mer(EB1) - mer(EB0)) / eh) * np.cos(np.radians(lat))).astype(np.float32)
        except Exception:  # noqa: BLE001
            pass
        _ZUG[key] = (dlo, dla)
    return _ZUG[key]


def bedeckung_zu(name, lat, lon, valid, max_min=75):
    """Satelliten-Bedeckung mit der Zugbahn auf die Zeit valid verschoben (Wolken und Schauer passen dann zur
    Radar-/Modellzeit). None, wenn kein Bild da ist oder es mehr als max_min Minuten entfernt ist."""
    import datetime as _dt
    try:
        z = np.load(os.path.join(HIER, "..", "sat_roh", f"{name}_bed.npz"))
        t0 = _dt.datetime.fromisoformat(str(z["zeit"]))
    except (OSError, KeyError, ValueError):
        return None, None
    mins = (valid - t0).total_seconds() / 60.0
    if abs(mins) > max_min:
        return None, str(z["zeit"])
    lat = np.asarray(lat, np.float64); lon = np.asarray(lon, np.float64)
    dlo, dla = zug(lat, lon)
    k = mins / 30.0
    return bedeckung(name, lat - dla * k, lon - dlo * k)[0], str(z["zeit"])


def _rauschen(shape, km_px, seed, gross_km=25.0, beta=2.8):
    rng = np.random.default_rng(seed)
    n = rng.standard_normal(shape).astype(np.float32)
    ky = np.fft.fftfreq(shape[0])[:, None]
    kx = np.fft.fftfreq(shape[1])[None, :]
    k = np.maximum(np.hypot(kx, ky), km_px / gross_km)
    f = np.real(np.fft.ifft2(np.fft.fft2(n) * k ** (-beta / 2))).astype(np.float32)
    return (f - f.mean()) / max(f.std(), 1e-6)


def zellsignal(bed, km_px):
    """Schauerwolken im Satbild: kleinräumig gegliederte helle Zellen (0..1) und konvektive Region KR (0..1)."""
    C = np.nan_to_num(bed, nan=0.6)
    hp = gaussian_filter(C, 2.5 / km_px) - gaussian_filter(C, 25 / km_px)
    zelle = np.clip(hp / max(np.percentile(hp, 95), 1e-3), 0, 1)
    z = gaussian_filter(zelle, 30 / km_px)
    KR = np.clip((z / max(np.percentile(z, 80), 1e-3) - 0.3) / 0.7, 0, 1)
    return zelle, KR


def modell_konv(ww, rate, km_px):
    """Konvektionsgewicht aus dem Modell (0 = stratiform, 1 = Schauer/Gewitter): WW 80–99 Schauer/Gewitter,
    50–79 Niesel/Regen/Schnee als Dauerniederschlag; weich über ~15 km."""
    w = np.nan_to_num(np.asarray(ww, np.float32), nan=-1)
    k = np.where((w >= 80) & (w <= 99), 1.0, 0.0).astype(np.float32)
    nass = ((w >= 50) & (w <= 99)).astype(np.float32)
    ks = gaussian_filter(k, 7.0 / km_px)
    ns = gaussian_filter(nass, 7.0 / km_px)
    return np.clip(np.where(ns > 0.02, ks / np.maximum(ns, 1e-3), 0.0) * 1.3, 0, 1).astype(np.float32)


def _rund_dehnen(lr, s, n):
    """Gefällebegrenzung mit fast runder Ausbreitung: abwechselnd Kreuz und Quadrat (Achteck) statt reinem
    3x3-Quadrat; diagonal entsprechend weiter, damit keine eckigen, achsparallelen Blöcke entstehen."""
    kreuz = np.array([[0, 1, 0], [1, 1, 1], [0, 1, 0]], bool)
    for i in range(n):
        if i % 2 == 0:
            lr = np.maximum(lr, grey_dilation(lr, footprint=kreuz) - s)
        else:
            lr = np.maximum(lr, grey_dilation(lr, size=(3, 3)) - 1.414 * s)
    return lr


def nachbearbeiten(S, km_px, w80, bed, seed=7, r_km=6.0, glatt_km=0.8, steig_km=0.35, streu=1.0, konv=None):
    """S: Niederschlag nach S1 (mm/h). w80: 1 außerhalb des Radars/am Radarrand, 0 tief im Radar.
    bed: Satelliten-Bedeckung 0..1 (NaN = unbekannt) oder None (dann ohne Konvektions-/Wolkenfilter)."""
    S = np.clip(np.nan_to_num(np.asarray(S, np.float32), nan=0.0), 0, None)
    w80 = np.clip(np.asarray(w80, np.float32), 0, 1)
    eps = 0.02
    K = np.zeros_like(S) if konv is None else np.clip(np.asarray(konv, np.float32), 0, 1)
    if bed is not None:
        C = np.nan_to_num(bed, nan=0.6)
        _, KR = zellsignal(bed, km_px)
        KR = np.maximum(KR, K)
        # wolkenfrei (Satbild) in konvektiven Gebieten: Schauer zu 100 % entfernen
        frei = 1 - np.clip((C - 0.2) / 0.3, 0, 1)
        frei[~np.isfinite(bed)] = 0
        R = S * (1 - KR * frei)
    else:
        KR = K
        R = S
    lr = np.log(R + eps)
    ls = gaussian_filter(lr, glatt_km / km_px)
    lr = np.where(R >= STUFEN[0], np.maximum(ls, np.log(STUFEN[0] * 1.02 + eps)), ls)
    strat = (KR < 0.35) & (gaussian_filter(np.exp(lr), 4 / km_px) > 0.03)
    lu = gaussian_filter(lr, r_km / km_px)
    lr = np.where(strat, np.maximum(lr, lu - 0.25), lr)
    s = steig_km * km_px * np.exp(streu * _rauschen(S.shape, km_px, seed))
    lr = _rund_dehnen(lr, s, int(6 / km_px) + 4)
    out = np.exp(lr) - eps
    out = np.where(R >= STUFEN[0], np.maximum(out, R), out)
    # Pixelecken runden (im Log-Raum, ca. 0,6 Bildpunkte), kein Echo verschwindet
    lg = np.exp(gaussian_filter(np.log(np.clip(out, 0, None) + eps), 0.7)) - eps
    out = np.where(out >= STUFEN[0], np.maximum(lg, STUFEN[0] * 1.02), lg)
    if bed is not None:
        # klar wolkenfrei (Satbild) in konvektiven Gebieten: auch die Säume aus der Gefällebegrenzung entfernen
        klar = 1 - np.clip((np.nan_to_num(bed, nan=1.0) - 0.1) / 0.15, 0, 1)
        out = out * (1 - KR * klar)
    # Übergang wie live: im Radargebiet über 80 km gleitend zum Radar (Log-Raum)
    out = np.exp(w80 * np.log(np.clip(out, 0, None) + eps) + (1 - w80) * np.log(S + eps)) - eps
    # Radargebiet: Löcher (<= 2 Bildpunkte) in Echos füllen, ganz leicht glätten, kein Echo entfernen
    radar = w80 < 0.999
    if radar.any():
        c = np.digitize(out, STUFEN) - 1
        for k in range(len(STUFEN)):
            m = c >= k
            lab, _ = label(~m)
            gr = np.bincount(lab.ravel())
            klein = gr <= 4
            klein[0] = False
            h = klein[lab] & ~m & radar
            out[h] = np.maximum(out[h], STUFEN[k] * 1.05)
        lg = np.exp(gaussian_filter(np.log(np.clip(out, 0, None) + eps), 0.6)) - eps
        lg = np.where(out >= STUFEN[0], np.maximum(lg, STUFEN[0] * 1.02), lg)
        out = np.where(radar, lg, out)
    return np.clip(out, 0, None).astype(np.float32)
