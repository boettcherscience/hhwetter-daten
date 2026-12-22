#!/usr/bin/env python3
"""
Wassertemperaturen für 10 feste Badeorte (Ebene „Wassertemperatur“ der Wetterkarte).

Küste: Meeresoberflächentemperatur aus dem Open-Meteo-Marine-Modell (je Ort mehrere
Meerespunkte, der erste mit Wert zählt).
Seen: Schätzung aus der Lufttemperatur der letzten 3 Wochen (exponentiell gewichtetes
Mittel, Zeitkonstante 10 Tage, nicht unter 1 °C) – auf der Karte als Schätzung markiert.
Ergebnis: wasser.json  [{name, lat, lon, t, art, geschaetzt}]
"""
import json
import math
import sys
import urllib.request

# Name, Anzeigepunkt (lat, lon), Meerespunkte für das Modell
KUESTE = [
    ("Sylt (Westerland)", 54.907, 8.303, [(54.91, 8.20), (54.91, 8.10)]),
    ("St. Peter-Ording", 54.305, 8.620, [(54.30, 8.45), (54.30, 8.30)]),
    ("Büsum", 54.128, 8.857, [(54.10, 8.65), (54.10, 8.45)]),
    ("Cuxhaven", 53.861, 8.694, [(53.95, 8.50), (54.00, 8.30)]),
    ("Laboe", 54.404, 10.224, [(54.47, 10.25), (54.55, 10.30)]),
    ("Timmendorfer Strand", 53.995, 10.780, [(54.00, 10.85), (54.05, 10.90)]),
    ("Travemünde", 53.962, 10.870, [(54.02, 10.95), (54.08, 11.00)]),
]
SEEN = [
    ("Großensee", 53.6205, 10.3445),
    ("Ratzeburger See", 53.720, 10.770),
    ("Großer Plöner See", 54.150, 10.430),
]


def hole(url):
    req = urllib.request.Request(url, headers={"User-Agent": "hhwetter-daten (boettcher.science)"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read().decode("utf-8"))


def als_liste(j):
    return j if isinstance(j, list) else [j]


def main(ziel):
    out = []
    # Küste: alle Meerespunkte in einer Anfrage
    pkt = [(i, la, lo) for i, (_, _, _, m) in enumerate(KUESTE) for (la, lo) in m]
    url = ("https://marine-api.open-meteo.com/v1/marine?latitude=" + ",".join(f"{la:.3f}" for _, la, _ in pkt)
           + "&longitude=" + ",".join(f"{lo:.3f}" for _, _, lo in pkt) + "&current=sea_surface_temperature&timezone=UTC")
    werte = {}
    try:
        for (i, _, _), r in zip(pkt, als_liste(hole(url))):
            t = (r.get("current") or {}).get("sea_surface_temperature")
            if t is not None and i not in werte:
                werte[i] = float(t)
    except Exception as e:  # noqa: BLE001
        print("Marine-Abruf fehlgeschlagen:", e)
    for i, (name, la, lo, _) in enumerate(KUESTE):
        if i in werte:
            out.append({"name": name, "lat": la, "lon": lo, "t": round(werte[i], 1), "art": "meer", "geschaetzt": False})

    # Seen: Lufttemperatur der letzten 21 Tage
    url = ("https://api.open-meteo.com/v1/forecast?latitude=" + ",".join(f"{la:.4f}" for _, la, _ in SEEN)
           + "&longitude=" + ",".join(f"{lo:.4f}" for _, _, lo in SEEN)
           + "&daily=temperature_2m_mean&past_days=21&forecast_days=1&timezone=Europe%2FBerlin")
    try:
        for (name, la, lo), r in zip(SEEN, als_liste(hole(url))):
            tage = [x for x in (r.get("daily") or {}).get("temperature_2m_mean", []) if x is not None]
            if len(tage) < 7:
                continue
            tau, s, g = 10.0, 0.0, 0.0
            for k, t in enumerate(reversed(tage)):        # jüngster Tag zuerst
                w = math.exp(-k / tau)
                s += w * t
                g += w
            out.append({"name": name, "lat": la, "lon": lo, "t": round(max(1.0, s / g), 0), "art": "see", "geschaetzt": True})
    except Exception as e:  # noqa: BLE001
        print("See-Abruf fehlgeschlagen:", e)

    json.dump(out, open(ziel, "w", encoding="utf-8"), ensure_ascii=False)
    print("Wassertemperaturen:", len(out), "Orte")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "wasser.json")
