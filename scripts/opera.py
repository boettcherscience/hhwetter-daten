"""Europäisches Radar: EUMETNET OPERA CIRRUS-Komposit der maximalen Reflektivität (DBZH), 1 km, alle 5 min.
Quelle: EUMETNET OPERA über Open Radar Data (ORD), Lizenz CC BY 4.0.
Hinweis: maximale Reflektivität in der Luftsäule, keine direkte Niederschlagsrate am Boden.

Datei:  https://s3.r1.cloud.eumetsat.int/openradar-24h/JJJJ/MM/TT/OPERA/COMP/OPERA@JJJJMMTTTHHMM@0@DBZH.h5
Gitter: ODIM H5 2.4, LAEA (+lat_0=55 +lon_0=10, x_0=1 950 000, y_0=−2 100 000), 3800 × 4400, 1 km, Zeile 0 = Norden
"""
import datetime as dt
import io
import numpy as np

BASIS = "https://s3.r1.cloud.eumetsat.int/openradar-24h"
DBZ_MIN = 7.0                 # darunter kein Niederschlag (Clutter/Rauschen)
ZR_A, ZR_B = 200.0, 1.6       # Marshall-Palmer Z = a R^b


def url(t):
    return f"{BASIS}/{t:%Y/%m/%d}/OPERA/COMP/OPERA@{t:%Y%m%dT%H%M}@0@DBZH.h5"


def lesen(daten):
    """bytes oder Pfad -> dict(dbz, gueltig, zeit, projdef, xscale, yscale, x0, y0)."""
    import h5py
    f = h5py.File(io.BytesIO(daten) if isinstance(daten, (bytes, bytearray)) else daten, "r")
    w = f["where"].attrs; wh = f["dataset1/data1/what"].attrs
    a = f["dataset1/data1/data"][...].astype(np.float32)
    nod, und = float(wh["nodata"]), float(wh["undetect"])
    gain, off = float(wh["gain"]), float(wh["offset"])
    gueltig = a != nod                                   # Radar sieht hierhin (auch „kein Echo“)
    dbz = np.where((a == nod) | (a == und), np.nan, a * gain + off).astype(np.float32)
    d = f["what"].attrs
    zeit = dt.datetime.strptime(d["date"].decode() + d["time"].decode(), "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
    pj = w["projdef"]; pj = pj.decode() if isinstance(pj, bytes) else pj
    return dict(dbz=dbz, gueltig=gueltig, zeit=zeit, projdef=pj, xscale=float(w["xscale"]), yscale=float(w["yscale"]))


def auf_gitter(o, glon, glat, block=400):
    """OPERA-Felder auf ein Zielgitter (lon/lat-Arrays): dBZ bilinear, Abdeckung nächster Nachbar.
    In Zeilenblöcken gerechnet, damit große Gitter (1 km Europa) wenig Speicher brauchen."""
    from pyproj import Transformer
    from scipy.ndimage import map_coordinates
    tr = Transformer.from_crs("EPSG:4326", o["projdef"], always_xy=True)
    H, W = o["dbz"].shape
    gq = o["gueltig"].astype(np.float32)
    z = np.nan_to_num(o["dbz"], nan=-30.0).astype(np.float32)
    dbz = np.empty(glon.shape, np.float32)
    g = np.empty(glon.shape, bool)
    for r0 in range(0, glon.shape[0], block):
        sl = slice(r0, r0 + block)
        x, y = tr.transform(np.asarray(glon[sl], np.float64), np.asarray(glat[sl], np.float64))
        i = x / o["xscale"] - 0.5                        # Spalte (Pixelmitte)
        j = -y / o["yscale"] - 0.5                       # Zeile von oben (y nach Süden negativ)
        innen = (i >= 0) & (i <= W - 1) & (j >= 0) & (j <= H - 1)
        g[sl] = (map_coordinates(gq, [j, i], order=0, mode="constant", cval=0) > 0.5) & innen
        dbz[sl] = map_coordinates(z, [j, i], order=1, mode="constant", cval=-30.0)
    return dbz, g


def rate(dbz):
    """dBZ -> mm/h (Marshall-Palmer); unter DBZ_MIN 0."""
    r = (10 ** (np.asarray(dbz, np.float32) / 10.0) / ZR_A) ** (1.0 / ZR_B)
    return np.where(dbz >= DBZ_MIN, r, 0.0).astype(np.float32)


def neueste(get, jetzt=None, rueck_min=40):
    """Neueste verfügbare Datei suchen (5-min-Takt, ~5 min Verzug). get(url) -> bytes oder Ausnahme."""
    jetzt = jetzt or dt.datetime.now(dt.timezone.utc)
    t = jetzt.replace(second=0, microsecond=0) - dt.timedelta(minutes=jetzt.minute % 5)
    for k in range(0, rueck_min + 1, 5):
        tt = t - dt.timedelta(minutes=k)
        try:
            return tt, get(url(tt))
        except Exception:  # noqa: BLE001
            continue
    return None, None
