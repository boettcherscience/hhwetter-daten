#!/bin/bash
# Serverumzug, Teil 2 – läuft auf dem NEUEN Server als root, nach umzug_senden.sh.
#   bash umzug_empfangen.sh            # Pakete, Benutzer, Dienst-Dateien; startet nur Wetterkarte + Caddy (zum Testen)
#   bash umzug_empfangen.sh alle       # nach dem finalen Abgleich: alle Dienste einschalten (Umschalten)
set -uo pipefail
ART="${1:-test}"; M=/root/umzug
ok()   { echo "  ok      $*"; }
warn() { echo "  HINWEIS $*"; }
[ -f $M/pakete.txt ] || { echo "FEHLER: $M fehlt – zuerst umzug_senden.sh auf dem alten Server"; exit 1; }

if [ "$ART" != alle ]; then
echo "== 1/4 Benutzer und Gruppen (gleiche Nummern wie auf dem alten Server)"
while IFS=: read -r g _ gid _; do
  if getent group "$g" >/dev/null; then [ "$(getent group "$g" | cut -d: -f3)" = "$gid" ] || warn "Gruppe $g hat hier eine andere Nummer"
  elif getent group "$gid" >/dev/null; then warn "Gruppennummer $gid ist hier schon belegt ($(getent group "$gid" | cut -d: -f1)) – $g nicht angelegt"
  else groupadd -g "$gid" "$g" && ok "Gruppe $g ($gid)"; fi
done < $M/group
while IFS=: read -r n _ uid gid _ home shell; do
  if id "$n" >/dev/null 2>&1; then [ "$(id -u "$n")" = "$uid" ] || warn "Benutzer $n hat hier eine andere Nummer"
  elif getent passwd "$uid" >/dev/null; then warn "Benutzernummer $uid ist hier schon belegt – $n nicht angelegt"
  else useradd -u "$uid" -g "$gid" -d "$home" -s "$shell" -M "$n" && ok "Benutzer $n ($uid)"; fi
done < $M/passwd
while IFS=: read -r g _ _ mitglieder; do
  for n in ${mitglieder//,/ }; do id "$n" >/dev/null 2>&1 && usermod -aG "$g" "$n"; done
done < $M/group

echo "== 2/4 Pakete wie auf dem alten Server (dauert einige Minuten)"
export DEBIAN_FRONTEND=noninteractive
A="apt-get -y -qq -o DPkg::Lock::Timeout=900 -o Dpkg::Options::=--force-confold"
dpkg --configure -a >/dev/null 2>&1 || true            # falls eine frühere Installation unterbrochen wurde
$A update >/dev/null 2>&1 || warn "apt-get update meldet Fehler"
FEHLT=()
if ! xargs -a $M/pakete.txt -r $A install > $M/apt.log 2>&1; then
  warn "Sammelinstallation fehlgeschlagen: $(grep -m1 -E '^E:' $M/apt.log)"
  while read -r p; do
    $A install "$p" >> $M/apt.log 2>&1 || FEHLT+=("$p")
  done < $M/pakete.txt
fi
[ ${#FEHLT[@]} -eq 0 ] && ok "alle Pakete installiert" || warn "nicht installierbar: ${FEHLT[*]}"
command -v caddy >/dev/null && ok "Caddy $(caddy version | cut -d' ' -f1)" || warn "Caddy fehlt"

echo "== 3/4 Dienst-Dateien"
cp -a $M/units/. /etc/systemd/system/
systemctl daemon-reload
ok "$(ls $M/units | wc -l) Dateien übernommen"
# Swap als Puffer
if ! swapon --show | grep -q .; then
  fallocate -l 8G /swapfile && chmod 600 /swapfile && mkswap -q /swapfile && swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab; ok "8 GB Swap angelegt"; fi
fi

echo "== 4/4 Dienste einschalten ($ART)"
if [ "$ART" = alle ]; then LISTE=$(cat $M/aktiv.txt)
else LISTE=$(grep -E '^(hhw-|caddy)' $M/aktiv.txt); fi
for u in $LISTE; do
  if systemctl enable --now "$u" >/dev/null 2>&1; then ok "$u"; else warn "$u ließ sich nicht starten"; fi
done
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile >/dev/null 2>&1 && ok "Caddy-Konfiguration gültig" || warn "Caddy-Konfiguration ungültig"
[ "$ART" = alle ] || echo "Die anderen Dienste (Klimafeed, Aufnahme, Kongress, Extremwetter) bleiben bis zum Umschalten aus."
echo "FERTIG."
