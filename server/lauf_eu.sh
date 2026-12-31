#!/bin/bash
# ICON-EU (Europa-Hintergrund, Fronten) – eigener Dienst. Rechnet nur bei neuem Modelllauf, sonst Ende nach Sekunden.
# Die Ergebnisse (site/eu) veröffentlicht der nächste Lauf von hhw-karte.
cd /srv/hhwetter/code || exit 1
t0=$SECONDS
timeout 6600 /srv/hhwetter/venv/bin/python scripts/eu.py   # bis 110 min (ein Lauf alle 3 h); rc=$?
echo "[ICON-EU] Ende rc=$rc nach $((SECONDS - t0)) s"
