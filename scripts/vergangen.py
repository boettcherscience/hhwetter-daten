"""Vergangenheit für die Zeitleiste: die Jetzt-Niederschlagsbilder der letzten 10 Stunden im 15-min-Raster aufheben.

Läuft nach jedem Karten- und jedem OPERA-Lauf (vor dem Veröffentlichen). Je 15-min-Marke (:00, :15, :30, :45)
wird das erste passende Jetzt-Bild gespeichert (höchstens 7 min daneben):
  d2  – Niederschlag DWD-Gebiet (precip_0.png), hh – fein um Hamburg (precip_hh_0.png),
  op  – Europa-Radar OPERA (Bild des ersten opera.json-Schritts).
Ergebnis: site/vergangen/*.png und site/vergangen.json {"schritte": [{"zeit", "d2", "hh", "op"}]} (älteste zuerst).
"""
import datetime as dt
import fcntl
import json
import os
import shutil
import sys

OUT = sys.argv[1] if len(sys.argv) > 1 else "site"
V = os.path.join(OUT, "vergangen")
STUNDEN = 10
TOL = dt.timedelta(minutes=7)


def marke(t):
    """nächste 15-min-Marke zu t, wenn höchstens 7 min daneben, sonst None"""
    m = t.replace(second=0, microsecond=0)
    m = m - dt.timedelta(minutes=m.minute % 15)
    for k in (m, m + dt.timedelta(minutes=15)):
        if abs(t - k) <= TOL:
            return k
    return None


def lies(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def main():
    os.makedirs(V, exist_ok=True)
    with open(os.path.join(V, ".lock"), "w") as sperre:
        fcntl.flock(sperre, fcntl.LOCK_EX)
        jetzt = dt.datetime.now(dt.timezone.utc)
        alt = lies(os.path.join(OUT, "vergangen.json")) or {}
        eintr = {e["zeit"]: e for e in alt.get("schritte", []) if "zeit" in e}

        def setze(t, feld, quelle):
            if t is None or not os.path.exists(quelle):
                return
            k = t.isoformat()
            e = eintr.setdefault(k, {"zeit": k})
            if e.get(feld) and os.path.exists(os.path.join(V, e[feld])):
                return                                           # erstes Bild zur Marke bleibt
            name = f"{feld}_{t:%Y%m%d%H%M}.png"
            shutil.copyfile(quelle, os.path.join(V, name + ".tmp"))
            os.replace(os.path.join(V, name + ".tmp"), os.path.join(V, name))
            e[feld] = name

        meta = lies(os.path.join(OUT, "meta.json"))
        if meta and meta.get("schritte"):
            s0 = meta["schritte"][0]
            t = marke(dt.datetime.fromisoformat(s0["zeit"]))
            setze(t, "d2", os.path.join(OUT, "precip_0.png"))
            if s0.get("hh"):
                setze(t, "hh", os.path.join(OUT, "precip_hh_0.png"))
        op = lies(os.path.join(OUT, "opera.json"))
        if op and op.get("schritte"):
            o0 = op["schritte"][0]
            setze(marke(dt.datetime.fromisoformat(o0["zeit"])), "op", os.path.join(OUT, o0["bild"]))

        grenze = jetzt - dt.timedelta(hours=STUNDEN, minutes=10)
        bleiben = sorted((e for k, e in eintr.items() if dt.datetime.fromisoformat(k) >= grenze), key=lambda e: e["zeit"])
        genutzt = {e[f] for e in bleiben for f in ("d2", "hh", "op") if e.get(f)}
        for f in os.listdir(V):                                  # alte Bilder entfernen
            if f.endswith(".png") and f not in genutzt:
                try:
                    os.remove(os.path.join(V, f))
                except OSError:
                    pass
        tmp = os.path.join(OUT, "vergangen.json.tmp")
        json.dump({"stunden": STUNDEN, "schritte": bleiben}, open(tmp, "w", encoding="utf-8"))
        os.replace(tmp, os.path.join(OUT, "vergangen.json"))
        print(f"Vergangenheit: {len(bleiben)} Marken, {sum(1 for e in bleiben if e.get('d2'))} mit DWD-Bild, "
              f"{sum(1 for e in bleiben if e.get('op'))} mit OPERA")


if __name__ == "__main__":
    main()
