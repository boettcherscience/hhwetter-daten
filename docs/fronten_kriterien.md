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

## Okklusionspunkt x4 am Ende eines Regenband-Astes (W21.5, vom Nutzer als wichtig bestätigt)

So wurde x4 gefunden (`band_anwenden` / `regenband` in /home/claude/w20–w22/entwuerfe.py):
1. Am Wellenpunkt (hier y2 über Dänemark) Startrichtung suchen: unter −60° … +40° um Ost die Richtung mit dem höchsten
   mittleren Niederschlag auf den nächsten 250 km (Niederschlag ICON-EU, geglättet σ 1,2 Gitterpunkte).
2. In 40-km-Schritten weiter, Drehung je Schritt höchstens ±24°, Bewertung = mittlerer Niederschlag 40/80/120 km voraus
   (überbrückt kurze Lücken), keine Umkehr nach Westen (Ostkomponente ≥ 0,35).
3. Ende, wenn der vorausliegende Niederschlag unter 0,06 mm/h fällt oder die Linie nach mindestens 250 km bis auf 160 km
   an eine andere Front herankommt. Dann wird der nächste Punkt dieser Front angeschlossen.
4. Die Anschlussstelle wird Okklusionspunkt (x4).

## Ergänzungen W22

10. **Weicher Bogen**: Berühren sich Warm- und Kaltfront ohne Wellen- oder Okklusionspunkt (Abstand ≥ 150 km zu jedem
    Punkt), wird die gemeinsame Linie geglättet (Gauß 150–300 km, Enden fest) und erst danach am Wechsel geteilt.
11. **Wechsel nach Druckrückgang**: Auf einem Ast vom Wellenpunkt zum Okklusionspunkt wird die Front ab der Stelle, an der der
    Bodendruck nach seinem Maximum entlang der Linie um ΔP fällt, zur Kaltfront (ΔP 0 / 0,5 / 1 hPa). Symbole gegenläufig.
12. **Rest der Okklusion**: Setzt eine Kaltfront an einem Okklusionspunkt an, bleibt der Teil der Okklusion Richtung Tief
    Okklusion, der Rest jenseits des Punktes wird Warmfront.
13. **Nummern**: k1…, w1…, o1… je Typ, von Nord nach Süd (3°-Streifen), innerhalb von West nach Ost.

## Ergänzungen W23

14. **Bogen am Okklusionspunkt**: Setzt am Okklusionspunkt eine Kaltfront an, werden Kaltfront und Okklusion gemeinsam
    geglättet (Gauß 150–250 km, Enden fest) und so verschoben, dass der Bogen durch den x-Punkt läuft. Die Okklusion setzt
    die Symbolseite der Kaltfront fort.
15. **Okklusion biegt nach links**: In Richtung Tief (Ende näher an einem Tief ≤ 1000 hPa innerhalb 700 km, sonst vom
    x-Punkt weg, sonst zum tieferen Druck) wird die Okklusion nach links versetzt: Versatz = A · Länge · (s/Länge)²,
    A = 10–20 %, am Anfang tangential.

## Ergänzungen W24

16. **Fronten ziehen mit der 850-hPa-Strömung**: Mittlere Windkomponente quer zur Front (850 hPa) zur warmen Seite
    (> Schwelle, 1–3 m/s) = Kaltfront, zur kalten Seite = Warmfront. Umgedrehte Fronten wölben sich als Kaltfront in
    Zugrichtung (Regel 6). Konflikt: Mit der Regel für alle Fronten wird k3 (y2→x4) wieder Warmfront und w4 südlich x4
    Kaltfront (Querwind ca. 14 m/s zur kalten Seite) – Variante „nur freie Fronten“ lässt die Punktäste unverändert.
17. **Knickgrenze**: Richtungsänderung über 150 km höchstens 30–60°. Liegt der Knick im äußeren Drittel einer Front ohne
    festen Punkt am Ende, wird der Endhaken abgeschnitten, sonst wird örtlich geglättet.
18. **Symbolgröße** folgt der Liniendicke: Größe (Grad) = 0,10 + 0,11 · Liniendicke (pt).

## Ergänzungen W25

19. **Nie gegen die Strömung**: Eine Front, deren Symbole gegen den 850-hPa-Querwind zeigten (Regel 16 hat sie umgedreht),
    wölbt sich danach in Windrichtung (Pfeilhöhe zur Leeseite, mindestens 8–15 % der Länge; eine Wölbung gegen den Wind
    wird gespiegelt). Andere Fronten bleiben unverändert.
20. **Gesamtdrehung**: Vom festen Ende (Tief, Wellen- oder Okklusionspunkt) aus wird die aufsummierte Richtungsänderung
    verfolgt; überschreitet sie 45–90° im äußeren Teil (ab 60 % der Länge), wird der Rest (Haken) abgeschnitten.
21. **Verstärkung an Systemen**: Fronten mit einem Ende ≤ 200 km an Wellen-/Okklusionspunkt oder Tiefkern: Stärke + B
    (0,25/0,4), über 550 km abklingend, nahe am Punkt mindestens 0,15 + B.
22. **Okklusionssymbole** paarweise, Abstand = Symbolgröße (berühren sich).

## Ergänzung W26 (Basis W25.3, vom Nutzer gewählt)

23. **Eindrehen am tiefen Ende** (Fassung W27, ersetzt den Querversatz aus W26): Auf den letzten 30 % zum Ende mit dem
    tieferen Bodendruck (Unterschied der Enden ≥ 0,5 hPa) dreht die Richtung der Front gegen den Uhrzeigersinn, um so
    stärker, je näher das Ende: Drehwinkel = W · u^p (u = 0 … 1 über die 30 %, W 25–60°, p 2 oder 3). Die Linie wird aus den
    gedrehten Teilstücken neu zusammengesetzt (Längen bleiben). Enden an Wellen-/Okklusionspunkten bleiben unverändert.

## Ergänzung W28 (Basis W27.6, vom Nutzer gewählt)

24. **Endprüfung Windrichtung**: Ganz am Schluss (nach allen Formänderungen) wird jede freie Kalt-/Warmfront geprüft:
    Weht der 850-hPa-Querwind (≥ 2 m/s) gegen die Symbolseite, wird die Front umgedreht. Ihr Typ folgt der Luftmasse
    auf der Leeseite, gemessen 300 km quer zur Front (wärmer = Kaltfront, kälter = Warmfront; 150 km ist zu nah, dort ist
    der Unterschied oft ≈ 0). Frontenketten werden gemeinsam gedreht, die Gegenläufigkeit bleibt.
    Ursache des Fehlers in W27.6: Nach dem Vorwölben lag k6 so, dass der ÄPT-Unterschied auf 150 km fast null war; die
    Gegenläufigkeits-Ausrichtung (nur ÄPT) hat die Symbole dann gegen den Wind gesetzt.

## Ergänzungen W29–W31 (Sandkasten, noch nicht live)

25. **Keine Kreuzungen – Abstandsverfahren (W31)**: Zwei Fronten kommen sich nirgends näher als 30–60 km, echte Schnittpunkte
    sind nie erlaubt (außer zwei Enden treffen sich auf ≤ 30 km). Erlaubte Anschlüsse: beide Fronten enden am selben
    Wellen-/Okklusionspunkt bzw. Tiefkern (Umkreis 60 km) oder eine Warm- und eine Kaltfront berühren sich Ende an Ende.
    Sonst wird von der schwächeren Front jedes zu nahe Stück samt 30 km Rand gestrichen; Reste unter 150 km entfallen.
    Wiederholt, bis keine Verletzung bleibt. Läuft als letzter Formschritt (im Livebetrieb auch nach der zeitlichen Glättung).
26. **Knoten an Wellenpunkten**: höchstens eine Warm- (Ast am weitesten nach Osten) und eine Kaltfront (am weitesten nach
    Südwesten); weitere Äste und Okklusionen werden um 150 km vom Punkt gelöst.
27. **Einbiegen nur bei Druckfall**: nur wenn der Druck auf den letzten 30 % zum Ende um ≥ 0,3 hPa fällt, und nur so weit,
    dass das neue Ende nicht in höheren Druck kommt (100/66/33 % des Winkels).
28. **Fluchtende Fronten verbinden**: vor einem freien Ende in gleicher Richtung (±25°) liegende Front, deren Ende zurück
    zeigt, 150–400 (600) km entfernt: Verbindung über einen weichen Bogen.

## Live seit 29.12.2026 abends: Verfahren W33.6

Gewichte ÄPT 0,30 · Windsprung 0,15 · Temperaturgradient 850 hPa 0,25 · Boden 0,10 (Rest anteilig), ÄPT-Glättung ~160 km,
Regeln 1–28 mit Einbiegen ≤ 30° nur bei Druckfall, Wölbung 8 %, Okklusion links 5 %, Verbinden ≤ 400 km,
Knotenregel und Abstandsverfahren 45 km – im Livebetrieb zusätzlich noch einmal nach der zeitlichen Glättung.
Code: scripts/fronten_w28.py (Name historisch), Aufruf in scripts/eu.py.
