"""Satelliten-Wolkenmaske (EUMETSAT EUMETView, Meteosat 0°, Cloud Mask) für den Mitteleuropa-Ausschnitt.

Bildprodukte von EUMETView sind EUMETSAT-"Core"-Produkte (CC BY 4.0); Quellenangabe:
"Enthält veränderte EUMETSAT-Meteosat-Daten <Jahr>".
Ausgabe: sat_roh/clm.npz mit lat (absteigend), lon, wolke (0/1), gueltig (0/1) und Zeit (ISO).
Schlägt der Abruf fehl, wird nichts geschrieben – build.py nutzt dann nur das Modell."""
import io
import os
import re
import sys
import datetime as dt
import urllib.request

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ZIEL = os.path.join(HERE, "..", "sat_roh")
WMS = "https://view.eumetsat.int/geoserver/msg_fes/clm/wms"
LON0, LON1, LAT0, LAT1 = -4.5, 21.0, 42.8, 58.6     # D2-Ausschnitt mit etwas Rand
SCHRITT = 0.025                                     # ca. 2–3 km, feiner als das Produkt (3–4 km)


def holen(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": "boettcher.science Wetterkarte (GitHub Actions)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def main():
    cap = holen(WMS + "?service=WMS&version=1.3.0&request=GetCapabilities").decode("utf-8", "replace")
    m = re.search(r'<Dimension name="time"[^>]*default="([^"]+)"', cap)
    if not m:
        print("sat: keine Zeitangabe gefunden"); return 1
    zeit = dt.datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
    alter = (dt.datetime.now(dt.timezone.utc) - zeit).total_seconds() / 60
    print(f"sat: Wolkenmaske {zeit.isoformat()} ({alter:.0f} min alt)")
    if alter > 90:
        print("sat: zu alt, nicht verwendet"); return 1
    w = int(round((LON1 - LON0) / SCHRITT)); h = int(round((LAT1 - LAT0) / SCHRITT))
    url = (WMS + "?service=WMS&version=1.3.0&request=GetMap&layers=clm&styles=&crs=EPSG:4326"
           f"&bbox={LAT0},{LON0},{LAT1},{LON1}&width={w}&height={h}&format=image/png"
           f"&time={zeit.strftime('%Y-%m-%dT%H:%M:%SZ')}")
    a = np.asarray(Image.open(io.BytesIO(holen(url, 120))).convert("RGBA")).astype(np.int16)
    r, g, b, al = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    wolke = (r > 190) & (g > 190) & (b > 190)                     # weiß = bewölkt
    klar = (g > r + 40) | (b > r + 40)                             # grün (Land) / blau (Meer) = wolkenfrei
    gueltig = (al > 0) & (wolke | klar)
    print(f"sat: {w}x{h} Pixel, bewölkt {wolke[gueltig].mean():.0%}, gültig {gueltig.mean():.0%}")
    if gueltig.mean() < 0.5:
        print("sat: zu wenig gültige Pixel"); return 1
    os.makedirs(ZIEL, exist_ok=True)
    lat = LAT1 - (np.arange(h) + 0.5) * (LAT1 - LAT0) / h
    lon = LON0 + (np.arange(w) + 0.5) * (LON1 - LON0) / w
    np.savez_compressed(os.path.join(ZIEL, "clm.npz"), lat=lat, lon=lon, wolke=wolke.astype(np.uint8),
                        gueltig=gueltig.astype(np.uint8), zeit=np.array(zeit.isoformat()))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print("sat: Abruf fehlgeschlagen:", repr(e)); sys.exit(0)
