#!/bin/bash
# ICON-EU (Europa-Hintergrund, Fronten) – eigener Dienst. Rechnet nur bei neuem Modelllauf, sonst Ende nach Sekunden.
# Die Ergebnisse (site/eu) veröffentlicht der nächste Lauf von hhw-karte.
cd /srv/hhwetter/code || exit 1
t0=$SECONDS
timeout 2400 /srv/hhwetter/venv/bin/python scripts/eu.py; rc=$?
echo "[ICON-EU] Ende rc=$rc nach $((SECONDS - t0)) s"
