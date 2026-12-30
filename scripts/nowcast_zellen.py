"""Radar auf den Jetztzustand vorausrechnen und Schauer-/Gewitterzellen mit ihrem Lebenszyklus weiterführen.

1. Jetzt-Bild: Statt der letzten Messung (5–15 min alt) wird das Glied des DWD-Radar-Nowcasts (RV, 5-min-Schritte,
   Zugbahn aus der Radarbewegung) genommen, das zur Anzeigezeit passt.
2. Zellentrend: Die Messung von vor etwa 15 min wird mit dem optischen Fluss auf die Lage der aktuellen Messung
   geschoben. Wo im konvektiven Bereich die Zellen kräftiger geworden sind, werden sie in der Vorhersage noch etwas
   kräftiger, wo sie schwächer werden, schwächer (Wachstumsrate je Minute, begrenzt auf Faktor 2 je 30 min).
3. Modellsignal: ICON-D2-RUC zeigt, ob der Niederschlag in der kommenden Stunde zu- oder abnimmt; das geht mit
   40 % in die Rate ein (ohne Radarverlauf zu 100 %).
4. Lebenszyklus: Die Wirkung sättigt (t_eff = 40 min · (1 − e^(−t/40 min))); der Übergang ins Modell zwischen
   +60 und +120 min bleibt wie bisher in build.py.
"""
import datetime as dt
import glob
import math
import os

import numpy as np
from scipy.ndimage import gaussian_filter

F = 4                         # Verkleinerung für Fluss und Trend (Zielgitter ≈ 1 km -> ≈ 4 km)
K_MAX = math.log(2.0) / 60.0  # höchstens Verdopplung bzw. Halbierung je 60 min (Wunsch: schwächere Entwicklung)
ORDNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "radar_verlauf")


def _klein(R):
    a = np.nan_to_num(np.asarray(R, np.float32), nan=0.0)
    h, w = a.shape[0] // F * F, a.shape[1] // F * F
    return a[:h, :w].reshape(h // F, F, w // F, F).mean(axis=(1, 3))


def _bild(r):
    lr = np.log(np.clip(r, 0, None) + 0.1)
    return np.clip((lr + 2.31) / (math.log(150.0) + 2.31) * 255.0, 0, 255).astype(np.uint8)


def fluss(jetzt, vorher):
    """Optischer Fluss (verkleinert): jetzt(p) ≈ vorher(p + f). Rückgabe f (Pixel des verkleinerten Gitters)."""
    import cv2
    a, b = _bild(_klein(jetzt)), _bild(_klein(vorher))
    f = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 4, 15, 3, 5, 1.1, 0)
    return f


def schieben(feld_klein, f):
    """Feld (verkleinert, auf der Lage von 'vorher') auf die Lage von 'jetzt' holen."""
    import cv2
    h, w = feld_klein.shape
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    return cv2.remap(np.ascontiguousarray(feld_klein, np.float32), gx + f[..., 0], gy + f[..., 1],
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def gross(feld_klein, shape):
    import cv2
    a = cv2.resize(np.ascontiguousarray(feld_klein, np.float32), (shape[1] // F * F, shape[0] // F * F),
                   interpolation=cv2.INTER_LINEAR)
    out = np.zeros(shape, np.float32)
    out[:a.shape[0], :a.shape[1]] = a
    if a.shape[0] < shape[0]: out[a.shape[0]:, :a.shape[1]] = a[-1:, :]
    if a.shape[1] < shape[1]: out[:, a.shape[1]:] = out[:, a.shape[1] - 1:a.shape[1]]
    return out


def verlauf_speichern(R0, zeit):
    """Aktuelle Messung (verkleinert) ablegen; Dateien älter als 60 min löschen."""
    os.makedirs(ORDNER, exist_ok=True)
    np.save(os.path.join(ORDNER, zeit.strftime("rv_%Y%m%d%H%M.npy")), _klein(R0).astype(np.float16))
    for x in glob.glob(os.path.join(ORDNER, "rv_*.npy")):
        try:
            t = dt.datetime.strptime(os.path.basename(x)[3:15], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
            if (zeit - t).total_seconds() > 3600:
                os.remove(x)
        except ValueError:
            pass


def vorher_laden(zeit, ziel_min=15, von=10, bis=25):
    best = None
    for x in glob.glob(os.path.join(ORDNER, "rv_*.npy")):
        try:
            t = dt.datetime.strptime(os.path.basename(x)[3:15], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
        m = (zeit - t).total_seconds() / 60.0
        if von <= m <= bis and (best is None or abs(m - ziel_min) < abs(best[1] - ziel_min)):
            best = (x, m)
    if best is None:
        return None, None
    return np.load(best[0]).astype(np.float32), best[1]


def trend(R0, vorher_klein, dt_min, konv, k_modell):
    """Wachstumsrate je Minute (Zielgitter): im konvektiven Bereich 60 % Radarverlauf + 40 % Modell,
    ohne Radarverlauf nur Modell; außerhalb 0."""
    shape = R0.shape
    jetzt_k = _klein(R0)
    km = _klein(k_modell)
    kv = np.zeros_like(jetzt_k)
    da = np.zeros_like(jetzt_k, bool)
    if vorher_klein is not None and dt_min:
        import cv2
        a, b = _bild(jetzt_k), _bild(vorher_klein)
        f = cv2.calcOpticalFlowFarneback(a, b, None, 0.5, 4, 15, 3, 5, 1.1, 0)
        vw = schieben(vorher_klein, f)
        lj = gaussian_filter(np.log(jetzt_k + 0.1), 1.0)
        lv = gaussian_filter(np.log(np.clip(vw, 0, None) + 0.1), 1.0)
        da = (np.maximum(jetzt_k, vw) >= 1.0)
        kv = np.where(da, (lj - lv) / float(dt_min), 0.0)
    k = np.where(da, 0.6 * kv + 0.4 * km, km)
    k = np.clip(gaussian_filter(k, 1.0), -K_MAX, K_MAX)
    kk = _klein(konv.astype(np.float32))
    k = np.where(kk > 0.2, k, 0.0)
    return k                                            # verkleinert, auf der Lage der Messung


def faktor(k_klein_auf_lage, t_min, shape):
    t_eff = 40.0 * (1.0 - math.exp(-max(t_min, 0.0) / 40.0))
    return np.clip(gross(np.exp(k_klein_auf_lage * t_eff), shape), 0.35, 2.5)


def mittlere_verschiebung(f, maske_klein):
    """Mittlere Verschiebung (verkleinerte Pixel) aus dem Fluss jetzt->vorher in einem Gebiet: Zug = −f."""
    m = maske_klein & np.isfinite(f[..., 0])
    if m.sum() < 10:
        m = np.isfinite(f[..., 0])
    return float(np.mean(f[..., 0][m])), float(np.mean(f[..., 1][m]))


def verschiebung_phase(vorher, jetzt, box=None):
    """Verschiebung (verkleinerte Pixel) von 'vorher' nach 'jetzt' per Phasenkorrelation im Ausschnitt box
    (j0, j1, i0, i1 im verkleinerten Gitter). Robuster als der Fluss für die Zugrichtung eines ganzen Gebiets."""
    import cv2
    a, b = np.log(_klein(vorher) + 0.1), np.log(_klein(jetzt) + 0.1)
    if box is not None:
        j0, j1, i0, i1 = box
        a, b = a[j0:j1, i0:i1], b[j0:j1, i0:i1]
    win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
    (dx, dy), resp = cv2.phaseCorrelate(np.ascontiguousarray(a, np.float32), np.ascontiguousarray(b, np.float32), win)
    return float(dx), float(dy), float(resp)


# ---------------- Modellzellen in Radaroptik einsetzen ----------------
def zelle_einsetzen(lr, lm, konv, px_km, mus, mus2):
    """Kräftige Schauer/Gewitter aus dem Modell (Maske konv) ins Nowcast-Feld einsetzen, aber in Radaroptik:
    unregelmäßiger, verwirbelter Umriss statt Kreisscheibe, innen Struktur, außen ein abgestufter Hof, der fließend
    in den umgebenden Niederschlag übergeht (lineare Addition des Überschusses, nirgends eine Kante).
    lr, lm: log(Rate+0.01) Nowcast bzw. Modell; mus, mus2: ortsfeste Muster (mit der Zugbahn), Mittel 0, Std 1."""
    import numpy as np
    from scipy.ndimage import gaussian_filter, map_coordinates
    kf = gaussian_filter(konv.astype(np.float32), 1.5)
    if float(kf.max()) < 0.05:
        return lr
    h, w = lr.shape
    # 1) Umriss verwirbeln: Koordinaten um bis zu ~4 km verschieben (glatte Muster -> zerfranste, längliche Form)
    amp = 6.0 / max(px_km, 0.3)
    wx = gaussian_filter(mus, 2.0) * amp; wy = gaussian_filter(mus2, 2.0) * amp
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    ys = np.clip(yy + wy, 0, h - 1); xs = np.clip(xx + wx, 0, w - 1)
    kf_w = map_coordinates(kf, [ys, xs], order=1, mode="nearest")
    lm_w = map_coordinates(lm, [ys, xs], order=1, mode="nearest")
    del yy, xx, ys, xs
    # 2) Kern: Modellintensität mit Radarstruktur (Zellenkerne und Lücken), weicher Umriss
    kern = np.clip((kf_w - 0.12) / 0.45, 0, 1); kern = kern * kern * (3 - 2 * kern)
    c = (np.exp(lm_w + 0.35 * mus) - 0.01).clip(0) * kern
    # 3) Hof: abgestufte Umgebung (wie leichter Regen um Schauerzellen), ebenfalls zerfranst
    s1, s2, s3 = (k / max(px_km, 0.3) for k in (4.0, 10.0, 20.0))
    hof = np.maximum.reduce([0.8 * gaussian_filter(c, s1), 1.6 * gaussian_filter(c, s2), 2.4 * gaussian_filter(c, s3)])
    hof *= np.exp(0.5 * mus2)
    zell = np.maximum(c, hof)
    # 4) fließend einarbeiten: nur der Überschuss über dem vorhandenen Niederschlag kommt dazu
    r0 = np.exp(lr) - 0.01
    neu = r0 + np.clip(zell - r0, 0, None)
    return np.log(np.clip(neu, 0, None) + 0.01).astype(np.float32)
