"""Satelliten-Bewölkung aus dem GeoColour-Bild (EUMETSAT EUMETView, Meteosat-12/MTG, 0°) für Mitteleuropa.

Nachts zeigt GeoColour tiefe Wolken hellblau-grau über dunklem Boden (mit Stadtlichtern),
tagsüber ist es ein Echtfarbbild. Aus der Helligkeit wird ein Bedeckungsgrad 0..1 abgeleitet.

Bildprodukte von EUMETView sind EUMETSAT-"Core"-Produkte (CC BY 4.0); Quellenangabe:
"Enthält veränderte EUMETSAT-Meteosat-Daten <Jahr>".
Ausgabe: sat_roh/clm.npz mit lat (absteigend), lon, wolke (Bedeckung 0..1), gueltig (0/1) und Zeit (ISO).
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
WMS = "https://view.eumetsat.int/geoserver/mtg_fd/rgb_geocolour/wms"
EBENE = "rgb_geocolour"
LON0, LON1, LAT0, LAT1 = -4.5, 21.0, 42.8, 58.6     # D2-Ausschnitt mit etwas Rand
SCHRITT = 0.015                                     # ca. 1–1,7 km (Produkt nachts ca. 2 km, tags feiner)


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
    print(f"sat: GeoColour {zeit.isoformat()} ({alter:.0f} min alt)")
    if alter > 90:
        print("sat: zu alt, nicht verwendet"); return 1
    w = int(round((LON1 - LON0) / SCHRITT)); h = int(round((LAT1 - LAT0) / SCHRITT))
    url = (WMS + f"?service=WMS&version=1.3.0&request=GetMap&layers={EBENE}&styles=&crs=EPSG:4326"
           f"&bbox={LAT0},{LON0},{LAT1},{LON1}&width={w}&height={h}&format=image/jpeg"
           f"&time={zeit.strftime('%Y-%m-%dT%H:%M:%SZ')}")
    a = np.asarray(Image.open(io.BytesIO(holen(url, 180))).convert("RGBA")).astype(np.float32)
    r, g, b, al = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    L = (r + g + b) / 3
    gueltig = (L > 5)                                    # schwarz = außerhalb der Erdscheibe / keine Daten
    lat = LAT1 - (np.arange(h) + 0.5) * (LAT1 - LAT0) / h
    lon = LON0 + (np.arange(w) + 0.5) * (LON1 - LON0) / w
    # Sonnenhöhe je Pixel -> Tag/Nacht-Gewicht (Dämmerung -6°..+6°)
    LA, LO = np.meshgrid(np.radians(lat), np.radians(lon), indexing="ij")
    tag_j = zeit.timetuple().tm_yday
    dekl = np.radians(-23.44) * np.cos(2 * np.pi * (tag_j + 10) / 365)
    std = zeit.hour + zeit.minute / 60
    stw = np.radians(15 * (std - 12)) + LO
    hoehe = np.degrees(np.arcsin(np.sin(LA) * np.sin(dekl) + np.cos(LA) * np.cos(dekl) * np.cos(stw)))
    tag = np.clip((hoehe + 6) / 12, 0, 1)
    # Nacht: tiefe Wolken hellblau, mittelhohe/hohe Wolken grau (beide L ~ 90-150), Boden dunkel (L ~ 35-50);
    # Stadtlichter sind warm (rot > blau) -> keine Wolke
    warm = np.clip((r - b) / 25.0, 0, 1)
    nacht = np.clip((L - 52) / 65.0, 0, 1) * (1 - warm)
    # Tag: Wolken hell und farbarm, Boden dunkler und farbiger
    satt = (np.max(a[..., :3], -1) - np.min(a[..., :3], -1)) / np.maximum(np.max(a[..., :3], -1), 1)
    tags = np.clip((L - 115) / 75.0, 0, 1) * np.clip(1 - (satt - 0.12) / 0.25, 0, 1)
    wolke = (tag * tags + (1 - tag) * nacht) * gueltig
    print(f"sat: {w}x{h} Pixel, mittlere Bedeckung {wolke[gueltig].mean():.0%}, gültig {gueltig.mean():.0%}, Tag-Anteil {tag.mean():.0%}")
    if gueltig.mean() < 0.5:
        print("sat: zu wenig gültige Pixel"); return 1
    os.makedirs(ZIEL, exist_ok=True)
    np.savez_compressed(os.path.join(ZIEL, "clm.npz"), lat=lat, lon=lon, wolke=wolke.astype(np.float32),
                        gueltig=gueltig.astype(np.uint8), zeit=np.array(zeit.isoformat()))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        print("sat: Abruf fehlgeschlagen:", repr(e)); sys.exit(0)
