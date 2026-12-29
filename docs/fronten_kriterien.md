# Fronten: festgehaltene Kriterien

## Wellenpunkte (y) – Stand W16.2, vom Nutzer am 29.12.2026 als „am besten getroffen“ bewertet (v. a. y1 und y4)

Datengrundlage: ICON-EU, Fronten auf dem Rechengitter (ca. 23 km), Linien aus K4.7.3 + W9.4 mit den Parametern von W16.2:
ÄPT-Gradient über ca. 160 km (Glättung σ = 7 Gitterpunkte), Gewichte A 0,35 · S (Windsprung) 0,15 · T8 0,154 · T2 0,154 ·
W 0,077 · N 0,077 · V 0,038, Mindest-Frontsignal 0,28, Mindestsignal am Ende 0,24, Mindestlänge 250 km.

Ein Wellenpunkt entsteht, wenn eines der beiden Kriterien erfüllt ist:

1. **Schwacher geschlossener Tiefkern an einer Front**: Kern nicht „reif“ (reif = Kerndruck ≤ 990 hPa und Klarheit ≥ 4 hPa),
   höchstens 200 km von einer Front entfernt, im Niederschlag (≥ 0,1 mm/h im Umkreis von ±60 km).
   Gewicht 1 + Klarheit.
2. **Offene Welle**: Druckminimum entlang einer Kalt- oder Warmfront (Linie mit mindestens 9 Punkten),
   mindestens 0,3 hPa tiefer als die Front 150–300 km beiderseits, lokales Minimum über ±3 Punkte, im Niederschlag
   und zyklonal gekrümmte Isobaren (Laplace des Bodendrucks > 0). Gewicht 0,5 + Tiefe.

Danach: Doppelte innerhalb 250 km entfernen (das stärkere Gewicht bleibt), Nummerierung von Nord nach Süd, innerhalb
eines 3°-Breitenstreifens von West nach Ost.

## Ergänzungen vom 29.12.2026 (Serie W19)

- **Tiefkerne sind keine Wellenpunkte**: Ein geschlossener Kern mit Kerndruck ≤ 990 hPa gilt als Tief (Kriterium 1 entfällt
  für ihn), und im Umkreis von 300 km um so ein Tief wird keine offene Welle gesetzt.
- **Okklusionspunkte (x)** für diese Tiefs: Tief bekommt einen Okklusionspunkt ab ≤ 990 hPa und Klarheit ≥ 2 hPa.
  Lage je nach Variante: Trogmaximum (Laplace des Drucks > 80. Perzentil, an einer Front, im Niederschlag,
  250–1100 km vom Kern), Niederschlagsmaximum auf den Fronten oder Dreifachpunkt (Warm- und Kaltfront am nächsten).
- **Typwechsel am Wellenpunkt**: An jedem Wellenpunkt wechselt die Front: der am weitesten nach Osten führende Ast ist
  Warmfront, der am weitesten nach Westen/Südwesten führende Kaltfront, weitere Äste werden Okklusion. Auch Okklusionen,
  die an einem Wellenpunkt ansetzen, zählen dabei als Ast.
- **Wellenkette**: Eine Front, die zwei Wellenpunkte verbindet, wird in der Mitte geteilt: westlich Warmfront der
  westlichen Welle, östlich Kaltfront der östlichen Welle.

## Grundregeln (Nutzervorgaben 29.12.2026)

1. Warm- und Kaltfronten gehen nie in gleicher Richtung ineinander über.
2. An einem Tief, einer Welle oder einem Okklusionspunkt höchstens eine Kalt- und eine Warmfront; die schwächere
   gleichartige wird Okklusion.
3. Keine S-Kurven: am Wendepunkt in zwei Fronten teilen.
4. Laufen zwei Fronten spitz aufeinander zu, entfällt die schwächere.
5. Am Wellenpunkt wechselt immer der Fronttyp (Kalt ↔ Warm).
6. Kaltfronten wölben sich in Zugrichtung vor (rechtes Ende nach rechts, linkes nach links).
7. An kräftigen Wellen immer beide Fronten.

Umsetzung: `scripts/fronten_regeln.py`, Punktsuche: `scripts/fronten_w5.py` (`wellen`, `okklusionen`).

## Ergänzung 29.12.2026 (Serie W21)

8. **Gegenläufigkeit**: Warm- und Kaltfronten, die aneinanderhängen, zeigen mit ihren Symbolen immer zu entgegengesetzten
   Seiten (Warmfront zur kalten, Kaltfront zur warmen Luft). Bestimmt wird die kalte Seite für die ganze Frontenkette
   gemeinsam (ÄPT, 150 km beiderseits), nicht je Teilstück.
9. **Entwicklungsphase je System** (Stull, Abb. 13.3):
   1 Welle (offener Wellenpunkt, kein geschlossenes Tief innerhalb 300 km) · 2 junges Tief (geschlossener Kern > 990 hPa,
   Warm- und Kaltfront innerhalb 250 km am Kern) · 3 reifes Tief (dasselbe, ≤ 990 hPa, noch keine Okklusion) ·
   4 beginnende Okklusion (Okklusionspunkt < 600 km vom Kern) · 5 fortgeschrittene Okklusion (≥ 600 km) ·
   6 Auflösung (geschlossenes Tief ≤ 1000 hPa ohne Front im Umkreis von 300 km). Fronten ab 400 km ohne System im Umkreis
   von 300 km: Einzelfront.
