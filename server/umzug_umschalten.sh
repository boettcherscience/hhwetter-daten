#!/bin/bash
# Serverumzug, Teil 3 – Umschalten. Läuft auf dem ALTEN Server (Strato) als root:
#   bash umzug_umschalten.sh 194.163.160.48
# 1) hält hier alle Dienste an (Caddy läuft weiter), 2) letzter Abgleich aller Daten,
# 3) schaltet auf dem neuen Server alle Dienste ein, 4) Caddy hier leitet alle Adressen an den neuen Server weiter.
# So gibt es bis zur DNS-Umstellung nur EINEN Server, der Daten schreibt, und keine Adresse fällt aus.
# Zurück:  bash umzug_umschalten.sh zurueck   (Caddy-Stand von vorher, Dienste hier wieder an)
set -uo pipefail
ZIEL="${1:?Ziel-IP oder 'zurueck' fehlt}"
ok()   { echo "  ok      $*"; }
warn() { echo "  HINWEIS $*"; }
M=/root/umzug; SICH=/etc/caddy.vor-umzug
DIENSTE='^(hhw-|aufnahme|extremwetter|klimafeed|kongress)'

if [ "$ZIEL" = zurueck ]; then
  [ -d $SICH ] || { echo "Keine Sicherung $SICH"; exit 1; }
  rm -rf /etc/caddy && cp -a $SICH /etc/caddy && systemctl reload caddy && ok "Caddy wie vor dem Umzug"
  for u in $(cat $M/aktiv.txt); do systemctl enable --now "$u" >/dev/null 2>&1 && ok "$u"; done
  echo "ZURÜCK. Auf dem neuen Server die Dienste anhalten!"; exit 0
fi

SSH="ssh -n -i /root/.ssh/umzug -o BatchMode=yes"
$SSH root@"$ZIEL" true || { echo "FEHLER: keine Verbindung zu $ZIEL"; exit 1; }

echo "== 1/4 Dienste hier anhalten"
for u in $(systemctl list-unit-files --no-legend | awk '{print $1}' | grep -E "$DIENSTE" | grep -E '\.(timer|path)$'); do
  systemctl disable --now "$u" >/dev/null 2>&1
done
for u in $(systemctl list-units --all --no-legend | awk '{print $1}' | grep -E "$DIENSTE" | grep '\.service$'); do
  systemctl stop "$u" >/dev/null 2>&1; systemctl disable "$u" >/dev/null 2>&1
done
sleep 3
ok "alle Dienste hier angehalten (laufende Läufe beendet)"

echo "== 2/4 Letzter Abgleich"
bash /root/umzug_senden.sh "$ZIEL" final | grep -E 'ok|HINWEIS|FEHLER'

echo "== 3/4 Dienste auf dem neuen Server einschalten"
$SSH root@"$ZIEL" "cp -a /root/umzug/units/. /etc/systemd/system/ && systemctl daemon-reload && bash /root/umzug_empfangen.sh alle" | grep -E 'ok|HINWEIS|FEHLER'

echo "== 4/4 Caddy hier: alle Adressen an den neuen Server weiterleiten"
[ -d $SICH ] || cp -a /etc/caddy $SICH
DOMAINS=$(grep -h -o '^[a-z0-9.-]*\.[a-z]* {' $SICH/Caddyfile $SICH/seiten/*.caddy 2>/dev/null | cut -d' ' -f1 | sort -u)
{
  echo "# Umzug: alle Adressen an den neuen Server $ZIEL (alter Stand in $SICH)"
  for d in $DOMAINS; do cat <<C
$d {
	reverse_proxy https://$ZIEL {
		header_up Host {host}
		transport http {
			tls_server_name $d
		}
	}
}
C
  done
} > /etc/caddy/Caddyfile.umzug
if caddy validate --config /etc/caddy/Caddyfile.umzug --adapter caddyfile >/dev/null 2>&1; then
  mv /etc/caddy/Caddyfile /etc/caddy/Caddyfile.vor-umzug && mv /etc/caddy/Caddyfile.umzug /etc/caddy/Caddyfile
  systemctl reload caddy && ok "Weiterleitung aktiv für: $(echo $DOMAINS | tr ' ' ',')"
else warn "Caddy-Prüfung fehlgeschlagen – Weiterleitung NICHT aktiv"; caddy validate --config /etc/caddy/Caddyfile.umzug --adapter caddyfile 2>&1 | tail -3; fi
echo "FERTIG. Jetzt die DNS-Einträge auf $ZIEL umstellen."
