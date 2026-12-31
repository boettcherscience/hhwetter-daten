#!/bin/bash
# Fertigen Stand ohne Zwischenzustände veröffentlichen: Kopie (unveränderte Dateien nur verlinkt), dann Umschalten
W=/srv/hhwetter/www; mkdir -p "$W"
exec 9>"$W/.lock"; flock -w 120 9 || { echo "[Veröffentlichen] Sperre belegt – übersprungen"; exit 0; }   # Karte und OPERA nie gleichzeitig
ts=$(date -u +%Y%m%d%H%M%S)
alt=$(readlink -f "$W/aktuell" 2>/dev/null || true)
rsync -a --delete --exclude 'eu/roh/' ${alt:+--link-dest="$alt"} /srv/hhwetter/code/site/ "$W/s-$ts/"
ln -sfn "s-$ts" "$W/aktuell.neu" && mv -T "$W/aktuell.neu" "$W/aktuell"
ls -1d "$W"/s-* 2>/dev/null | sort | head -n -3 | xargs -r rm -rf
echo "[Veröffentlicht] s-$ts ($(du -sh "$W/s-$ts" | cut -f1))"
