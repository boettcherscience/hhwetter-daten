#!/bin/bash
# Weltkarte außerhalb Europas (Satellit NOAA GMGSI, ICON global) – eigener Dienst alle 15 min.
# Rechnet nur bei neuem Modelllauf oder neuem Satellitenbild. Schreibt nach site/welt; veröffentlicht wird mit dem nächsten Kartenlauf.
cd /srv/hhwetter/code || exit 1
t0=$SECONDS
timeout 1500 /srv/hhwetter/venv/bin/python scripts/welt.py; rc=$?
echo "[Welt] Ende rc=$rc nach $((SECONDS - t0)) s"
