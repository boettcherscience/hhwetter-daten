#!/bin/bash
# Satellitenbilder (wie Job sat): schreibt in site/sat und sat_roh; die Karte nimmt beim nächsten Lauf den letzten Stand
cd /srv/hhwetter/code || exit 1
timeout 1200 /srv/hhwetter/venv/bin/python scripts/sat.py
echo "[Satellit] Ende rc=$?"
