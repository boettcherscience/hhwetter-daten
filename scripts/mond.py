"""Mondphase sowie Mondauf- und -untergang für Hamburg -> site/mond.json.

Rechnung mit PyEphem (Mondtheorie ELP/MPP02-Auszug von libastro, Genauigkeit
im Bogensekundenbereich). Auf- und Untergang nach der Konvention des US Naval
Observatory: Oberrand des Mondes am Horizont, Refraktion 34', Parallaxe
berücksichtigt (PyEphem rechnet topozentrisch).
"""
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import ephem

TZ = ZoneInfo("Europe/Berlin")
LAT, LON = "53.5511", "9.9937"  # Hamburg, Rathausmarkt


def beobachter(t_utc):
    o = ephem.Observer()
    o.lat, o.lon, o.elevation = LAT, LON, 10
    o.pressure = 0          # Refraktion steckt im Horizont
    o.horizon = "-0:34"
    o.date = ephem.Date(t_utc.replace(tzinfo=None))
    return o


def lokal(d):
    return ephem.Date(d).datetime().replace(tzinfo=timezone.utc).astimezone(TZ)


def ereignisse(tag):
    """Alle Auf-/Untergänge innerhalb des lokalen Kalendertags."""
    start = datetime(tag.year, tag.month, tag.day, tzinfo=TZ)
    ende = start + timedelta(days=1)
    erg = {"auf": None, "unter": None}
    for art, fn in (("auf", "next_rising"), ("unter", "next_setting")):
        o = beobachter(start.astimezone(timezone.utc))
        try:
            t = lokal(getattr(o, fn)(ephem.Moon(), use_center=False))
        except (ephem.AlwaysUpError, ephem.NeverUpError):
            t = None
        if t is not None and t < ende:
            erg[art] = t.strftime("%H:%M")
    return erg


def phasenname(alter_frac, beleuchtet):
    # alter_frac: 0 = Neumond, 0.5 = Vollmond (Anteil der synodischen Periode)
    if beleuchtet < 0.03:
        return "Neumond"
    if beleuchtet > 0.97:
        return "Vollmond"
    zunehmend = alter_frac < 0.5
    if abs(beleuchtet - 0.5) < 0.04:
        return "Erstes Viertel" if zunehmend else "Letztes Viertel"
    if beleuchtet < 0.5:
        return "zunehmende Sichel" if zunehmend else "abnehmende Sichel"
    return "zunehmender Mond" if zunehmend else "abnehmender Mond"


def naechste_phasen(jetzt, anzahl=2):
    """Die nächsten Hauptphasen (Neumond, Erstes Viertel, Vollmond, Letztes Viertel) mit Zeitpunkt (lokal)."""
    d = ephem.Date(jetzt.replace(tzinfo=None))
    alle = [("Neumond", ephem.next_new_moon(d)), ("Erstes Viertel", ephem.next_first_quarter_moon(d)),
            ("Vollmond", ephem.next_full_moon(d)), ("Letztes Viertel", ephem.next_last_quarter_moon(d))]
    alle.sort(key=lambda x: float(x[1]))
    return [{"name": n, "zeit": lokal(t).isoformat(timespec="minutes")} for n, t in alle[:anzahl]]


def main(ziel):
    jetzt = datetime.now(timezone.utc)
    heute = jetzt.astimezone(TZ).date()
    m = ephem.Moon(ephem.Date(jetzt.replace(tzinfo=None)))
    beleuchtet = m.moon_phase                      # 0..1
    neu = ephem.previous_new_moon(ephem.Date(jetzt.replace(tzinfo=None)))
    alter_tage = ephem.Date(jetzt.replace(tzinfo=None)) - neu
    alter_frac = (alter_tage / 29.530588) % 1.0
    # Phasenwinkel aus der Beleuchtung: k = (1 - cos i)/2  ->  i
    winkel = math.degrees(math.acos(max(-1.0, min(1.0, 1 - 2 * beleuchtet))))
    nv = lokal(ephem.next_full_moon(ephem.Date(jetzt.replace(tzinfo=None))))
    nn = lokal(ephem.next_new_moon(ephem.Date(jetzt.replace(tzinfo=None))))
    daten = {
        "erstellt": jetzt.isoformat(timespec="seconds"),
        "tag": heute.isoformat(),
        "beleuchtet": round(beleuchtet, 4),
        "zunehmend": alter_frac < 0.5,
        "phasenwinkel": round(winkel, 2),
        "alter_tage": round(alter_tage, 2),
        "phase": phasenname(alter_frac, beleuchtet),
        "heute": ereignisse(heute),
        "morgen": ereignisse(heute + timedelta(days=1)),
        "vollmond": nv.isoformat(timespec="minutes"),
        "neumond": nn.isoformat(timespec="minutes"),
        "phasen": naechste_phasen(jetzt, 2),
    }
    os.makedirs(os.path.dirname(ziel) or ".", exist_ok=True)
    with open(ziel, "w", encoding="utf-8") as f:
        json.dump(daten, f, ensure_ascii=False)
    print(json.dumps(daten, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "site/mond.json")
