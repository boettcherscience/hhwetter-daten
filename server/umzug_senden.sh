#!/bin/bash
# Serverumzug, Teil 1 – läuft auf dem ALTEN Server (Strato) als root.
# Kopiert alle Dienste (Wetterkarte, Update-Seite, Klimafeed, Aufnahme, Kongress, Extremwetter, Caddy)
# direkt per rsync auf den neuen Server. Zugangsdateien gehen nur von Server zu Server.
#   bash umzug_senden.sh 194.163.160.48 erst     # erster Durchgang, alles läuft weiter
#   bash umzug_senden.sh 194.163.160.48 final    # letzter Abgleich (Dienste hier vorher anhalten)
# Braucht den Schlüssel /root/.ssh/umzug, dessen öffentlicher Teil beim Ziel hinterlegt ist.
set -uo pipefail
ZIEL="${1:?Ziel-IP fehlt}"; ART="${2:-erst}"
SSH="ssh -i /root/.ssh/umzug -o StrictHostKeyChecking=accept-new -o BatchMode=yes"
ok()   { echo "  ok      $*"; }
warn() { echo "  HINWEIS $*"; }

echo "== 1/4 Verbindung zum neuen Server"
$SSH root@"$ZIEL" "lsb_release -ds" || { echo "FEHLER: keine Verbindung zu $ZIEL"; exit 1; }
[ "$(lsb_release -rs)" = "$($SSH root@"$ZIEL" lsb_release -rs)" ] && ok "gleiche Ubuntu-Version" \
  || warn "andere Ubuntu-Version als hier ($(lsb_release -rs))"

echo "== 2/4 Verzeichnis der Pakete, Benutzer und Dienste"
M=/root/umzug; mkdir -p $M
apt-mark showmanual > $M/pakete.txt
NUTZER="hhw karten klimafeed klimastudien aufnahme aufnahme-web kongress"
: > $M/passwd; : > $M/group
for n in $NUTZER; do
  getent passwd "$n" >> $M/passwd || true
  g=$(id -gn "$n" 2>/dev/null) && getent group "$g" >> $M/group
done
for n in $NUTZER; do for g in $(id -Gn "$n" 2>/dev/null); do getent group "$g"; done; done | sort -u >> $M/group
sort -u -o $M/group $M/group
( cd /etc/systemd/system && ls -1 | grep -E '^(hhw-|aufnahme|extremwetter|klimafeed|kongress)[^/]*\.(service|timer|path)$' ) > $M/units.txt
# Liste der eingeschalteten Dienste nur beim ersten Durchgang (beim finalen sind sie hier schon angehalten)
if [ "$ART" = erst ] || [ ! -s $M/aktiv.txt ]; then
  systemctl list-unit-files --state=enabled --no-legend | awk '{print $1}' \
    | grep -E '^(hhw-|aufnahme|extremwetter|klimafeed|kongress|caddy)' > $M/aktiv.txt
fi
ok "$(wc -l < $M/pakete.txt) Pakete, $(wc -l < $M/passwd) Benutzer, $(wc -l < $M/units.txt) Dienst-Dateien"

echo "== 3/4 Kopieren ($ART)"
R="rsync -aHAX --numeric-ids --delete -e"
WEG=(/srv/hhwetter /opt /etc/aufnahme /etc/klimafeed /etc/kongress /etc/caddy /etc/sudoers.d
     /var/lib/klimafeed /var/lib/klimafeed-studien /var/lib/aufnahme /var/lib/kongress /var/lib/caddy
     /usr/local /root/umzug)
for p in "${WEG[@]}"; do
  [ -e "$p" ] || { warn "$p gibt es hier nicht"; continue; }
  $SSH root@"$ZIEL" "mkdir -p '$(dirname "$p")'"
  if $R "$SSH" "$p" root@"$ZIEL":"$(dirname "$p")/"; then ok "$p ($(du -sh "$p" 2>/dev/null | cut -f1))"
  else warn "$p nicht vollständig kopiert"; fi
done
# Dienst-Dateien einzeln (nicht die ganze systemd-Konfiguration des alten Servers)
( cd /etc/systemd/system && tar cf - $(cat $M/units.txt) ) | $SSH root@"$ZIEL" "mkdir -p /root/umzug/units && tar xf - -C /root/umzug/units"
ok "Dienst-Dateien: $(tr '\n' ' ' < $M/units.txt)"

echo "== 4/4 Fertig"
echo "Weiter auf dem NEUEN Server:  bash /srv/hhwetter/code/server/umzug_empfangen.sh"
