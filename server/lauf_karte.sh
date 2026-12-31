#!/bin/bash
# Ein Kartenlauf wie im GitHub-Ablauf (Job build), danach veröffentlichen. Daten bleiben zwischen den Läufen liegen.
cd /srv/hhwetter/code || exit 1
PY=/srv/hhwetter/venv/bin/python
schritt() { local name=$1 zeit=$2; shift 2; local t0=$SECONDS; timeout "$zeit" "$@"; local rc=$?; echo "[$name] Ende rc=$rc nach $((SECONDS - t0)) s"; return $rc; }
# ICON-EU läuft als eigener Dienst (hhw-eu, server/lauf_eu.sh), damit das Radar nicht wartet
schritt DWD 4800 $PY scripts/build.py || { echo "DWD-Schritt fehlgeschlagen – alter Stand bleibt online"; exit 1; }
schritt OPERA 240 $PY scripts/opera_lauf.py || true          # Europa-Radar (EUMETNET OPERA) in die Europa-Ebene
schritt Stationen 360 $PY scripts/stationen.py || true
schritt Fronten-Demo 300 $PY scripts/fronten_demo.py || true
mkdir -p site && cp -r web/* site/
schritt Mond 120 $PY scripts/mond.py site/mond.json || true
schritt Wasser 360 $PY scripts/wasser.py site/wasser.json || true
bash server/veroeffentlichen.sh
