#!/bin/bash
# Bestandsaufnahme für den Serverumzug – liest nur, ändert nichts.
# Aufruf als root:  bash bestand.sh
echo "== Timer"
systemctl list-timers --all --no-legend | grep -o '[a-zA-Z0-9_-]*[.]timer' | sort -u
echo "== Eigene Dienste (Start, Benutzer, Ordner)"
for f in /etc/systemd/system/*.service; do
  n=$(basename "$f")
  case "$n" in hhw-*|dbus*|sshd*|syslog*|snap*|cloud*|chrony*|caddy*) continue;; esac
  echo "-- $n"
  grep -E '^(User|WorkingDirectory|ExecStart|EnvironmentFile)=' "$f"
done
echo "== Eigene Timer-Dateien"
ls /etc/systemd/system/*.timer 2>/dev/null | xargs -r -n1 basename | grep -v '^hhw-'
echo "== Cron"
ls /etc/cron.d
for n in $(cut -d: -f1 /etc/passwd); do
  crontab -l -u "$n" 2>/dev/null | grep -v -e '^#' -e '^$' | sed "s/^/$n: /"
done
echo "== Caddy-Seiten (Ziel)"
for f in /etc/caddy/seiten/*.caddy; do
  echo "-- $(basename "$f")"; grep -E 'root|reverse_proxy|basicauth|basic_auth' "$f" | sed 's/\$2[aby]\$[^ ]*/<hash>/'
done
echo "== Benutzer"
awk -F: '$3>=900 && $3<65000 {print $1" ("$6")"}' /etc/passwd
echo "== Lauschende Ports"
ss -ltnp 2>/dev/null | awk 'NR>1 {print $4, $6}' | sed 's/users:((//; s/,pid=.*//'
echo "== Python/Node"
ls -d /opt/*/venv /opt/*/.venv /opt/*/node_modules 2>/dev/null
echo "== Ubuntu"
lsb_release -ds 2>/dev/null
