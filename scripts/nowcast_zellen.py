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


# ---------------- Modellzellen in Radaroptik einsetzen (Verfahren Z1.3) ----------------
Z_L0, Z_BETA, Z_ANISO, Z_GLATT_KM = 2.5, 0.7, 1.7, 1.0


def zelle_einsetzen(lr, lm, konv, px_km, mus, mus2, zug=None):
    """Kräftige Schauer/Gewitter aus dem Modell (Maske konv) ins Nowcast-Feld einsetzen, in Radaroptik (Z1.3):
    je Zelle fällt die Intensität vom Kern nach außen exponentiell ab; die Abfalllänge wächst mit ln(Kern), so dass
    jede schwächere Stufe eine Fläche umschließt, die mit der Kernstärke logarithmisch zunimmt. Umriss verwirbelt,
    in Zugrichtung gestreckt (1,7 : 1), Ränder ~1 km geglättet, fließend (nur der Überschuss über dem vorhandenen
    Niederschlag kommt dazu). Rückgabe (lr_neu, zellfeld mm/h) – zellfeld für die Niederschlagsart im Kern.
    zug: (dlo, dla) Verlagerung je 30 min auf dem Gitter (für die Streckung), sonst ohne Richtung."""
    import numpy as np
    from scipy.ndimage import gaussian_filter, label, find_objects
    kf = gaussian_filter(konv.astype(np.float32), 1.5) > 0.3
    if not kf.any():
        return lr, None
    h, w = lr.shape
    rm = np.exp(lm) - 0.01
    lab, n = label(kf)
    zell = np.zeros((h, w), np.float32)
    for k, sl in enumerate(find_objects(lab), 1):
        if sl is None:
            continue
        sub = np.where(lab[sl] == k, rm[sl], -1)
        jj, ii = np.unravel_index(int(np.argmax(sub)), sub.shape)
        cy, cx = jj + sl[0].start, ii + sl[1].start
        P_ = float(max(rm[cy, cx], 0.5))
        L = Z_L0 * (1 + Z_BETA * np.log(P_ / 0.4)) / max(px_km, 0.2)          # Abfalllänge in Pixeln
        R_ = int(min(7 * L, 400))
        j0, j1, i0, i1 = max(0, cy - R_), min(h, cy + R_ + 1), max(0, cx - R_), min(w, cx + R_ + 1)
        yy, xx = np.mgrid[j0:j1, i0:i1].astype(np.float32)
        amp = 0.35 * L
        yy = yy + amp * mus2[j0:j1, i0:i1]; xx = xx + amp * mus[j0:j1, i0:i1]
        dx, dy = xx - cx, yy - cy
        a = 0.0
        if zug is not None:
            dlo, dla = float(zug[0][cy, cx]), float(zug[1][cy, cx])
            if abs(dlo) + abs(dla) > 1e-6:
                a = float(np.arctan2(-dla / max(np.cos(np.radians(54)), 0.3), dlo))
        u = dx * np.cos(a) + dy * np.sin(a); v = -dx * np.sin(a) + dy * np.cos(a)
        d = np.hypot(u / Z_ANISO, v)
        f = P_ * np.exp(-d / L) * np.exp(0.25 * mus[j0:j1, i0:i1] * np.exp(-d / (2 * L)))
        zell[j0:j1, i0:i1] = np.maximum(zell[j0:j1, i0:i1], f)
    zell = gaussian_filter(zell, Z_GLATT_KM / max(px_km, 0.2))
    r0 = np.exp(lr) - 0.01
    neu = r0 + np.clip(zell - r0, 0, None)
    return np.log(np.clip(neu, 0, None) + 0.01).astype(np.float32), zell


def kern_art(typ, zell, t850, mus, stufen, TYPEN, mus2=None):
    """Niederschlagsart in den eingesetzten Zellen nach 850 hPa (Verfahren Z4, Basis Z2.3, fließende Grenzen):
    effektive Temperatur = T850 + örtlich ±1 K (fleckig, Muster zieht mit) − bis 1,5 K in kräftigen Kernen
    (Schmelz-/Verdunstungskühlung). Danach: unter −6 °C Kern Schnee mit Schneeregen-Übergang bis in die leichte
    Stufe; −6 … −4 °C Schneeregen; −4 … +1 °C Graupel, der sich mit steigender Temperatur auf den Kern zurückzieht;
    darüber Regen (kein Hagel)."""
    import numpy as np
    from scipy.ndimage import gaussian_filter
    if zell is None or t850 is None:
        return typ
    n2 = mus2 if mus2 is not None else mus
    n2 = gaussian_filter(n2, 4); n2 = n2 / max(float(n2.std()), 1e-6)
    kern = np.clip(np.log(np.maximum(zell, 1e-3) / stufen[3]), 0, 2)
    te = np.asarray(t850, np.float32) + 1.0 * n2 - 0.75 * kern
    stark = zell >= stufen[3]; maessig = (zell >= stufen[2]) & ~stark; leicht = (zell >= stufen[1]) & (zell < stufen[2])
    m = mus > (0.3 - 1.2 * 0.8)
    S, SL, H, R = TYPEN.index("snow"), TYPEN.index("sleet"), TYPEN.index("hail"), TYPEN.index("rain")
    typ = typ.copy()
    sc = te < -6; sl = (te >= -6) & (te <= -4); gr = te > -4
    typ[stark & sc] = S; typ[maessig & sc] = SL
    typ[stark & sc & (zell < 2 * stufen[3]) & m] = SL; typ[maessig & sc & (zell >= 0.6 * stufen[3])] = S; typ[leicht & sc & m] = SL
    typ[stark & sl] = SL; typ[maessig & sl & m] = SL; typ[leicht & sl & m & (mus > 0.6)] = SL
    # Graupel: von −4 °C bis +1 °C immer enger auf den Kern, darüber Regen
    f = np.clip((te + 4.0) / 5.0, 0, 1)
    pmax = float(zell.max()) * 1.02; s0 = 0.6 * stufen[3]
    schwelle = s0 * np.exp(f * np.log(max(pmax, s0 * 1.01) / s0))
    gz = gr & (te <= 1.0) & (zell >= schwelle)
    zone = (zell >= stufen[2]) & gr
    typ[zone & (typ == H)] = R                       # Modell-Hagel in der Zelle zunächst Regen …
    typ[gz & stark] = H; typ[gz & maessig & m] = H   # … Graupel nur, wo die Regel es erlaubt (gelbe Palette)
    return typ
