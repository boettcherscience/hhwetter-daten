#!/usr/bin/env python3
"""
Wassertemperaturen für die Ebene „Wassertemperatur“ der Wetterkarte (ganz Europa).

Punkte: scripts/wasser_punkte.json (aus gaz_bauen.py)
  Küste: Meeresoberflächentemperatur aus dem Open-Meteo-Marine-Modell an einem Meerespunkt
         etwa 10 km vor dem Küstenort.
  Seen:  Schätzung aus der Lufttemperatur der letzten 3 Wochen (exponentiell gewichtet,
         Zeitkonstante 10 Tage, nicht unter 1 °C).
  Flüsse: wie Seen, aber Zeitkonstante 4 Tage (fließendes Wasser folgt der Luft schneller),
         nicht unter 0,5 °C.
Damit die freien Abrufgrenzen eingehalten werden, wird nur alle 8 Stunden neu abgerufen;
dazwischen übernimmt das Skript die Werte der veröffentlichten Seite.
Ergebnis: wasser.json {"stand": ISO-Zeit, "punkte": [{n, la, lo, t, a, g, r}]}
"""
import datetime as dt
import json
import math
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
# frühere Ergebnisse: die eigene, zuletzt veröffentlichte Karte auf dem Server (kein GitHub)
VORHER = ["/srv/hhwetter/www/aktuell/wasser.json"]
ALTER_H = 8


START = time.time()
BUDGET = 240          # Sekunden für alle Abrufe


def hole(url, versuche=2):
    for i in range(versuche):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "hhwetter-daten (boettcher.science)"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa: BLE001
            if i == versuche - 1:
                raise
            print("Abruf wiederholen:", e)
            time.sleep(5 * (i + 1))


def als_liste(j):
    return j if isinstance(j, list) else [j]


def schaetzung(tage, tau, minimum):
    tage = [x for x in tage if x is not None]
    if len(tage) < 7:
        return None
    s = g = 0.0
    for k, t in enumerate(reversed(tage)):           # jüngster Tag zuerst
        w = math.exp(-k / tau)
        s += w * t
        g += w
    return max(minimum, s / g)


def main(ziel):
    jetzt = dt.datetime.now(dt.timezone.utc)
    try:
        alt = None
        for p in [ziel] + VORHER:
            if os.path.exists(p):
                alt = json.load(open(p, encoding="utf-8"))
                break
        if isinstance(alt, dict) and alt.get("punkte"):
            st = dt.datetime.fromisoformat(alt["stand"])
            if (jetzt - st).total_seconds() < ALTER_H * 3600:
                json.dump(alt, open(ziel, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
                print("Wassertemperaturen übernommen (Stand %s):" % alt["stand"], len(alt["punkte"]))
                return
    except Exception as e:  # noqa: BLE001
        print("Alte Wassertemperaturen nicht lesbar:", e)

    punkte = json.load(open(os.path.join(HERE, "wasser_punkte.json"), encoding="utf-8"))
    out = []
    binnen = [p for p in punkte if p["a"] in ("see", "fluss")]
    for i in range(0, len(binnen), 100):
        if time.time() - START > BUDGET:
            print('Zeitbudget erschöpft (Binnen)'); break
        teil = binnen[i:i + 100]
        url = ("https://api.open-meteo.com/v1/forecast?latitude=" + ",".join("%.4f" % p["la"] for p in teil)
               + "&longitude=" + ",".join("%.4f" % p["lo"] for p in teil)
               + "&daily=temperature_2m_mean&past_days=21&forecast_days=1&timezone=UTC")
        try:
            for p, r in zip(teil, als_liste(hole(url))):
                tage = (r.get("daily") or {}).get("temperature_2m_mean", [])
                t = schaetzung(tage, 10.0, 1.0) if p["a"] == "see" else schaetzung(tage, 4.0, 0.5)
                if t is not None:
                    out.append({"n": p["n"], "la": p["la"], "lo": p["lo"], "t": round(t, 0), "a": p["a"], "g": 1, "r": p["r"]})
        except Exception as e:  # noqa: BLE001
            print("Binnengewässer-Abruf fehlgeschlagen:", e)
        time.sleep(1)

    meer = sorted([p for p in punkte if p["a"] == "meer"], key=lambda p: p["r"])
    for i in range(0, len(meer), 100):
        if time.time() - START > BUDGET:
            print('Zeitbudget erschöpft (Küste)'); break
        teil = meer[i:i + 100]
        url = ("https://marine-api.open-meteo.com/v1/marine?latitude=" + ",".join("%.3f" % p["p"][0] for p in teil)
               + "&longitude=" + ",".join("%.3f" % p["p"][1] for p in teil) + "&current=sea_surface_temperature&timezone=UTC")
        try:
            for p, r in zip(teil, als_liste(hole(url))):
                t = (r.get("current") or {}).get("sea_surface_temperature")
                if t is not None:
                    out.append({"n": p["n"], "la": p["la"], "lo": p["lo"], "t": round(float(t), 1), "a": "meer", "g": 0, "r": p["r"]})
        except Exception as e:  # noqa: BLE001
            print("Marine-Abruf fehlgeschlagen:", e)
        time.sleep(1)

    if not out:
        print("Keine Wassertemperaturen erhalten")
        return
    json.dump({"stand": jetzt.isoformat(timespec="seconds"), "punkte": out}, open(ziel, "w", encoding="utf-8"),
              ensure_ascii=False, separators=(",", ":"))
    print("Wassertemperaturen:", len(out), "Punkte", {a: sum(p["a"] == a for p in out) for a in ("meer", "see", "fluss")})


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "wasser.json")
