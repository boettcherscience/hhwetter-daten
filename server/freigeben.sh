#!/bin/bash
# Neue Version der Wetterkarte prüfen und – nur nach Bestätigung – übernehmen. Aufruf als root:
#   bash /srv/hhwetter/code/server/freigeben.sh
set -euo pipefail
cd /srv/hhwetter                 # nicht in /root arbeiten (Rechte des Benutzers hhw)
C=/srv/hhwetter/code
runuser -u hhw -- git -C "$C" fetch -q origin main
alt=$(runuser -u hhw -- git -C "$C" rev-parse HEAD); neu=$(runuser -u hhw -- git -C "$C" rev-parse origin/main)
if [ "$alt" = "$neu" ]; then echo "Keine neue Version (Stand ${alt:0:7})."; exit 0; fi
echo "Neue Änderungen seit ${alt:0:7}:"
runuser -u hhw -- git -C "$C" log --format='  %h  %cd  %s' --date=format:'%d.%m. %H:%M' "$alt..$neu"
echo; echo "Geänderte Dateien:"; runuser -u hhw -- git -C "$C" diff --stat "$alt" "$neu" | tail -15
echo; read -r -p "Diese Version übernehmen? (ja/nein) " a
[ "$a" = "ja" ] || { echo "Nicht übernommen."; exit 0; }
if [ -x /usr/local/sbin/hhw-update-ausfuehren ]; then   # gleicher Weg wie die Update-Seite (mit Verlauf/Zurück)
  exec /usr/local/sbin/hhw-update-ausfuehren "$neu" freigabe
fi
r_alt=$(sha1sum < "$C/requirements.txt")
runuser -u hhw -- git -C "$C" reset -q --hard "$neu"
if [ "$r_alt" != "$(sha1sum < "$C/requirements.txt")" ]; then
  runuser -u hhw -- env HOME=/srv/hhwetter UV_NO_CONFIG=1 UV_CACHE_DIR=/srv/hhwetter/.cache/uv UV_PYTHON_INSTALL_DIR=/srv/hhwetter/python /srv/hhwetter/uvenv/bin/uv pip install -q --python /srv/hhwetter/venv/bin/python -r "$C/requirements.txt"
  echo "Python-Pakete aktualisiert."
fi
bash "$C/server/dienste.sh"
echo "Übernommen: ${neu:0:7}. Der nächste Lauf (innerhalb von 5 min) rechnet damit."
