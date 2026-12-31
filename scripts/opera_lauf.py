"""Europäisches Radar (EUMETNET OPERA CIRRUS, max. Reflektivität) in die Europa-Ebene der Karte einbauen.

Eigener Dienst (alle 5 min), parallel zum DWD-Lauf. Für die Radarschritte der Karte (jetzt … +120 min) entsteht je ein Bild
site/opera_<n>.png im Gitter der Europa-Bilder, bis +60 min zusätzlich in ca. 1 km als Kacheln site/ok/<n>/z/x/y.png:
  * in der OPERA-Abdeckung das Radar (dBZ -> mm/h nach Marshall-Palmer), außerhalb das ICON-EU-Modell,
    am Abdeckungsrand weich überblendet (25 km)
  * jetzt: auf die Anzeigezeit vorausgerechnet; +15 … +120 min mit der Zugbahn aus den letzten Radarbildern
    weitergeschoben (optischer Fluss), ab +60 min fließend ins Modell
  * Niederschlagsart aus dem Modell (nächstgelegene Modellart für Radarechos ohne Modellniederschlag)
  * das DWD-Gebiet bleibt wie im Modellbild ausgespart (dort liegt das DWD-Radar darüber)
Ergebnis: site/opera.json (Zeit, Quelle, je Schrittzeit Bild und Kacheln) – eigener Dienst hhw-opera, unabhängig vom DWD-Lauf.
Quelle: EUMETNET OPERA / Open Radar Data, CC BY 4.0. Max. Reflektivität = Echos in der Luftsäule, keine Bodenrate.
"""
import datetime as dt
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build as B          # noqa: E402
import opera as OP         # noqa: E402

OUT = B.OUT
ORDNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "radar_verlauf", "opera")
LON0, LON1, LAT0, LAT1 = -23.5, 45.0, 29.5, 70.5            # wie eu.py
RAND_KM = 25.0
FEIN = int(os.environ.get("HHW_OPERA_FEIN", "1"))   # 1 = Modellraster (~2 km, wenig Speicher); 2 = ~1 km (braucht ~3 GB)
ZMAX = 7                     # höchste Kachel-Zoomstufe (Kachelpixel ≈ 0,7 km – reicht für 1-km-Radar)
FEIN_BIS = 30                # 1-km-Kacheln bis +30 min (Speicher/Rechenzeit); danach Bild in Modellgröße
MITTE = np.array([0.15, 0.9, 4.0, 17.0, 70.0, 200.0], np.float32)   # mm/h je Stufe (Rückrechnung aus dem Modellbild)


def gitter(w, h):
    lon = LON0 + (np.arange(w) + 0.5) / w * (LON1 - LON0)
    y0, y1 = B.merc(LAT0), B.merc(LAT1)
    ys = y1 - (np.arange(h) + 0.5) / h * (y1 - y0)
    lo2, la2 = np.meshgrid(lon.astype(np.float32), np.degrees(np.arctan(np.sinh(ys))).astype(np.float32))
    return lo2, la2


def modell_aus_bild(pfad):
    """eu/<Stunde>_precip.png -> (rate mm/h, typ-Index, sichtbar-Maske) über die Palette zurückgerechnet."""
    from PIL import Image
    a = np.array(Image.open(pfad).convert("RGBA"))
    h, w = a.shape[:2]
    key = (a[..., 0].astype(np.int32) << 16) | (a[..., 1].astype(np.int32) << 8) | a[..., 2]
    rate = np.zeros((h, w), np.float32); typ = np.full((h, w), -1, np.int16)
    for t, name in enumerate(B.TYPEN):
        for i, c in enumerate(B.PALETTE[name]):
            v = (int(c[1:3], 16) << 16) | (int(c[3:5], 16) << 8) | int(c[5:7], 16)
            k = (key == v) & (a[..., 3] > 0)
            rate[k] = MITTE[i] * (a[..., 3][k] / 255.0); typ[k] = t
    return rate, typ, a[..., 3] > 0


def zug(o_alt, o_neu, glon, glat, f=4):
    """Verschiebung je 15 min (Pixel des Zielgitters) aus zwei Radarbildern: jetzt(p) ≈ vorher(p + v)."""
    import cv2
    a, _ = OP.auf_gitter(o_alt, glon[::f, ::f], glat[::f, ::f])
    b, _ = OP.auf_gitter(o_neu, glon[::f, ::f], glat[::f, ::f])
    q = lambda d: np.clip((np.maximum(d, 0) / 60.0 * 255), 0, 255).astype(np.uint8)  # noqa: E731
    fl = cv2.calcOpticalFlowFarneback(q(b), q(a), None, 0.5, 4, 25, 3, 7, 1.5, 0)   # neu -> alt
    dt_min = (o_neu["zeit"] - o_alt["zeit"]).total_seconds() / 60.0
    fl = fl * (15.0 / max(dt_min, 1.0)) * f
    from scipy.ndimage import gaussian_filter
    fl[..., 0] = gaussian_filter(fl[..., 0], 6); fl[..., 1] = gaussian_filter(fl[..., 1], 6)
    H, W = glon.shape
    return cv2.resize(fl, (W, H), interpolation=cv2.INTER_LINEAR)


def schieben(feld, fl, minuten):
    """Feld um minuten in Zugrichtung weiterschieben: zukunft(p) = jetzt(p + v·t/15)."""
    import cv2
    H, W = feld.shape
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    s = minuten / 15.0
    return cv2.remap(feld.astype(np.float32), xx + fl[..., 0] * s, yy + fl[..., 1] * s, cv2.INTER_LINEAR,
                     borderMode=cv2.BORDER_CONSTANT, borderValue=0)


def sstep(x):
    return x * x * (3 - 2 * x)


def rand_abstand(maske):
    from scipy.ndimage import distance_transform_edt
    mm = maske.copy(); mm[0, :] = mm[-1, :] = mm[:, 0] = mm[:, -1] = False
    return distance_transform_edt(mm)


def main():
    global RT, NN
    import radar_textur as RT
    import niederschlag_nach as NN
    try:
        eu = json.load(open(os.path.join(OUT, "eu", "meta.json"), encoding="utf-8"))
    except Exception:  # noqa: BLE001
        eu = {}
    if not eu.get("stunden"):
        B.log("OPERA: keine Europa-Stunden – übersprungen"); return
    # Schritte wie die Zeitleiste der Karte: jetzt = nächste volle 5 Minuten, dann +15 … +120 min
    jetzt0 = dt.datetime.now(dt.timezone.utc).replace(second=0, microsecond=0)
    basis5 = jetzt0 + dt.timedelta(minutes=(-jetzt0.minute) % 5)
    schritte = []
    for k, mm in enumerate(range(0, 121, 15)):
        v = basis5 + dt.timedelta(minutes=mm)
        schritte.append({"k": k, "min": mm, "zeit": v.isoformat(),
                         "eu": (v + dt.timedelta(minutes=30)).replace(minute=0).strftime("%Y%m%d%H")})
    # neuestes Komposit + eines von 15 min davor (aus dem Zwischenspeicher oder neu geladen)
    os.makedirs(ORDNER, exist_ok=True)
    t0, daten = OP.neueste(lambda u: B._get(u, 2))
    if daten is None:
        B.log("OPERA: kein aktuelles Komposit erreichbar"); return
    with open(os.path.join(ORDNER, f"{t0:%Y%m%d%H%M}.h5"), "wb") as fh:
        fh.write(daten)
    for n in os.listdir(ORDNER):                                   # Zwischenspeicher: 1 Stunde
        try:
            if (t0 - dt.datetime.strptime(n[:12], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc)).total_seconds() > 3600:
                os.remove(os.path.join(ORDNER, n))
        except Exception:  # noqa: BLE001
            pass
    o = OP.lesen(daten)
    o_alt = None
    for k in (15, 20, 10, 25, 30):
        ta = t0 - dt.timedelta(minutes=k); p = os.path.join(ORDNER, f"{ta:%Y%m%d%H%M}.h5")
        try:
            if not os.path.exists(p):
                with open(p, "wb") as fh:
                    fh.write(B._get(OP.url(ta), 2))
            o_alt = OP.lesen(p); break
        except Exception:  # noqa: BLE001
            continue
    jetzt = dt.datetime.now(dt.timezone.utc)
    alter = max(0.0, min(60.0, ((jetzt - o["zeit"]).total_seconds() / 60.0) + 5))
    # Zielgitter = Gitter der Europa-Modellbilder
    from PIL import Image
    probe = next((os.path.join(OUT, "eu", f"{s['eu']}_precip.png") for s in schritte
                  if os.path.exists(os.path.join(OUT, "eu", f"{s.get('eu')}_precip.png"))), None)
    if probe is None:
        B.log("OPERA: kein Europa-Modellbild gefunden – übersprungen"); return
    w0, h0 = Image.open(probe).size
    w, h = w0 * FEIN, h0 * FEIN
    glon, glat = gitter(w, h)
    px_km = (LON1 - LON0) / w * 111.2 * np.cos(np.radians(50))
    dbz, gue = OP.auf_gitter(o, glon, glat)
    R0 = OP.rate(dbz).astype(np.float32); del dbz
    import gc; gc.collect()
    fl = zug(o_alt, o, glon, glat, f=4 * FEIN) if o_alt is not None else None
    B.log(f"OPERA: Komposit {o['zeit']:%H:%M} UTC, Abdeckung {gue.mean():.0%}, Echos {float((R0 > 0).mean()):.1%}, "
          f"Zugbahn {'aus ' + format(o_alt['zeit'], '%H:%M') if o_alt is not None else 'nicht verfügbar'}")
    from scipy.ndimage import distance_transform_edt, gaussian_filter
    neu_schritte = 0
    lauf = f"{o['zeit']:%H%M}"
    import shutil
    okd = os.path.join(OUT, "ok")
    if os.path.isdir(okd):
        for d in os.listdir(okd):                                       # Kacheln älter als 15 min entfernen
            if dt.datetime.now().timestamp() - os.path.getmtime(os.path.join(okd, d)) > 900:
                shutil.rmtree(os.path.join(okd, d), ignore_errors=True)
    aus_liste = []
    # D2-Gewicht (vom DWD-Lauf): dort, wo das D2-Bild deckt, spart OPERA aus (1 - g)
    g_eu = None
    try:
        z = np.load(os.path.join(os.path.dirname(ORDNER), "d2_gewicht.npz"))
        gd, bx = z["g"].astype(np.float32), z["box"]
        from scipy.ndimage import map_coordinates
        hh_, ww_ = gd.shape
        xi = (glon - bx[0]) / (bx[2] - bx[0]) * ww_ - 0.5
        mer = lambda la: np.log(np.tan(np.pi / 4 + np.radians(la) / 2))  # noqa: E731
        yi = (mer(bx[3]) - mer(glat)) / (mer(bx[3]) - mer(bx[1])) * hh_ - 0.5
        g_eu = map_coordinates(gd, [yi, xi], order=1, mode="constant", cval=0.0).astype(np.float32)
    except Exception as e:  # noqa: BLE001
        B.log("OPERA: D2-Gewicht nicht verfügbar, Rechteck wird ausgespart:", repr(e))
    dwd = None
    try:
        dwd = json.load(open(os.path.join(OUT, "meta.json"), encoding="utf-8"))["bounds"]
    except Exception:  # noqa: BLE001
        dwd = [[-3.9, 58.0], [20.3, 58.0], [20.3, 43.3], [-3.9, 43.3]]
    RECHTECK = (glon >= dwd[0][0]) & (glon <= dwd[1][0]) & (glat >= dwd[2][1]) & (glat <= dwd[0][1])
    glon, glat = glon[::FEIN, ::FEIN].copy(), glat[::FEIN, ::FEIN].copy()          # fein nicht mehr nötig (Speicher)
    import gc; gc.collect()
    for s in schritte:
        m = int(s["min"])
        if s["eu"] not in eu["stunden"]:
            continue
        pfad = os.path.join(OUT, "eu", f"{s['eu']}_precip.png")
        if not os.path.exists(pfad):
            continue
        rm, tm, sichtbar = modell_aus_bild(pfad)
        rm = rm.astype(np.float32)
        # Art: Modellart, für Radarechos ohne Modellniederschlag die nächstgelegene Modellart (in Modellauflösung)
        if (tm >= 0).any():
            ii = distance_transform_edt(tm < 0, return_distances=False, return_indices=True)
            tm = tm[ii[0], ii[1]]
        tm = np.where(tm < 0, 0, tm).astype(np.int8)
        if FEIN > 1:                                                     # Modell (grob) auf das feine Gitter
            rp = lambda a: np.repeat(np.repeat(a, FEIN, 0), FEIN, 1)  # noqa: E731
            rm, tm, sichtbar = rp(rm), rp(tm), rp(sichtbar)
        if rm.shape != R0.shape:
            continue
        vor = max(0.0, (dt.datetime.fromisoformat(s["zeit"]) - o["zeit"]).total_seconds() / 60.0)   # bis zur Schrittzeit
        Rr = schieben(R0, fl, vor) if (fl is not None and vor > 0) else R0
        cov = (schieben(gue.astype(np.float32), fl, vor) > 0.5) & gue if (fl is not None and vor > 0) else gue
        # Übergang wie beim DWD-Radar: Intensität über 50 km weich (Log-Raum), die echte Radarstruktur läuft über
        # 80 km in ein radarartiges Muster auf dem (geglätteten) Modell weiter – keine harte Kante am Abdeckungsrand
        import cv2
        rdc = rand_abstand(cov[::FEIN, ::FEIN]) * px_km * FEIN                    # Abstand in Modellauflösung
        auf = lambda a: cv2.resize(a.astype(np.float32), (Rr.shape[1], Rr.shape[0]), interpolation=cv2.INTER_LINEAR)  # noqa: E731
        wr = auf(sstep(np.clip(gaussian_filter(np.clip(rdc / 50.0, 0, 1), 4), 0, 1)))
        w80 = auf(1.0 - sstep(np.clip(gaussian_filter(np.clip(rdc / 80.0, 0, 1), 4), 0, 1)))
        wr = wr * float(np.clip(1 - (m - 60) / 60.0, 0, 1))               # ab +60 min ins Modell
        Rs = np.exp(gaussian_filter(np.log(Rr + 0.01), 0.6)) - 0.01
        try:                                                              # Muster in Modellauflösung (schneller)
            import cv2
            g_ = slice(None, None, FEIN)
            P = gaussian_filter(rm[g_, g_], max(4.0 / (px_km * FEIN), 1.0))   # Modell ohne seine eigene Bildtextur
            la_s, lo_s = NN.muster_koordinaten(glat, glon, dt.datetime.fromisoformat(s["zeit"]))
            Tc = RT.textur(P, np.where(cov[g_, g_], Rs[g_, g_], np.nan), w80[g_, g_], px_km * FEIN, NN.MUSTER_SEED,
                           lat=la_s, lon=lo_s)
            T = cv2.resize(Tc.astype(np.float32), (Rs.shape[1], Rs.shape[0]), interpolation=cv2.INTER_LINEAR)
        except Exception as e:  # noqa: BLE001
            B.log("OPERA: Radartextur am Rand fehlgeschlagen:", repr(e)); T = rm
        rate = np.exp(wr * np.log(Rs + 0.01) + (1 - wr) * np.log(np.maximum(T, 0) + 0.01)) - 0.01
        rate[rate < 0.005] = 0.0
        del Rs, T, wr, w80, Rr, cov
        typ = tm
        aus = (~sichtbar) & RECHTECK                                                   # DWD-Gebiet ausgespart
        if g_eu is not None:
            aus = g_eu > 0.999                                             # dort deckt das D2-Bild vollständig
        rate = np.where(aus, 0, rate)
        grob = FEIN > 1 and m > FEIN_BIS                                  # später: in Modellgröße rechnen (schneller)
        if grob:
            rate, typ, aus = rate[::FEIN, ::FEIN], typ[::FEIN, ::FEIN], aus[::FEIN, ::FEIN]
        gw = np.ones_like(rate) if g_eu is None else (1.0 - (g_eu[::FEIN, ::FEIN] if grob else g_eu))
        img = B.niederschlag_rgba(rate, typ, gw, up=1.0, formtreu=True)
        img[aus] = 0
        # fein als Kartenkacheln (nur der Ausschnitt wird geladen), dazu ein Bild in Modellgröße (Symbole, Rückfall)
        kd_rel = f"ok/{lauf}_{s['k']}"
        n_k = B.kacheln_pal(img, (LON0, LAT0, LON1, LAT1), os.path.join(OUT, kd_rel), 3, ZMAX) if (FEIN > 1 and not grob) else 0
        name = f"opera_{lauf}_{s['k']}.png"
        B.save_png_pal(img[::FEIN, ::FEIN] if (FEIN > 1 and not grob) else img, name)
        aus_liste.append({"zeit": s["zeit"], "bild": name, "kacheln": kd_rel if n_k else None})
        neu_schritte += 1
    for f_ in os.listdir(OUT):                                             # alte Einzelbilder entfernen
        if f_.startswith("opera_") and f_.endswith(".png") and not f_.startswith(f"opera_{lauf}_"):
            try:
                if (dt.datetime.now().timestamp() - os.path.getmtime(os.path.join(OUT, f_))) > 900:
                    os.remove(os.path.join(OUT, f_))
            except OSError:
                pass
    erg = {"zeit": o["zeit"].isoformat(), "erstellt": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "quelle": "EUMETNET OPERA (CIRRUS, maximale Reflektivität), CC BY 4.0", "schritte": aus_liste}
    tmp = os.path.join(OUT, "opera.json.tmp")
    json.dump(erg, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
    os.replace(tmp, os.path.join(OUT, "opera.json"))
    B.log(f"OPERA: {neu_schritte} Bilder geschrieben")


if __name__ == "__main__":
    main()
