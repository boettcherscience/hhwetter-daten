#!/bin/bash
# Updates der Wetterkarte laufen über https://update.boettcher.science (ZIP hochladen, Update-Passwort).
# Nur für den Notfall direkt als root auf dem Server:
#   bash freigeben.sh /root/Wetterkarte-Update-x.y.zip      Paket installieren (gleiche Prüfung wie über die Seite)
#   bash freigeben.sh --zurueck <Version-ID>                zu einer früheren Version zurück
#   bash freigeben.sh --stand                               Stand und vorhandene Versionen anzeigen
set -euo pipefail
I=/usr/local/lib/hhwetter-update/installieren.py
[ -f "$I" ] || { echo "ZIP-Updates sind noch nicht eingerichtet (server/karte_update_einrichten.sh)."; exit 1; }
case "${1:-}" in
  --zurueck|--stand) exec python3 "$I" "$@" ;;
  ""|-h|--hilfe) sed -n 2,6p "$0"; exit 0 ;;
  *) read -r -p "Paket $1 installieren? (ja/nein) " a; [ "$a" = ja ] || exit 0; exec python3 "$I" --zip "$1" ;;
esac
