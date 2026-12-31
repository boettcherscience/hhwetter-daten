#!/bin/bash
# Europa-Radar (EUMETNET OPERA) – eigener Dienst alle 5 min, parallel zum DWD-Lauf; danach veröffentlichen.
cd /srv/hhwetter/code || exit 1
t0=$SECONDS
mkdir -p site && [ -f site/index.html ] || cp -r web/* site/
MALLOC_ARENA_MAX=2 timeout 420 /srv/hhwetter/venv/bin/python scripts/opera_lauf.py; rc=$?
echo "[OPERA] Ende rc=$rc nach $((SECONDS - t0)) s"
[ $rc -eq 0 ] && { timeout 60 /srv/hhwetter/venv/bin/python scripts/vergangen.py site; bash server/veroeffentlichen.sh; }
exit 0
