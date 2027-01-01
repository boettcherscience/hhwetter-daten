#!/bin/bash
# Serverumzug: alle Adressen über den alten und den neuen Server abfragen (nur lesen).
#   bash umzug_pruefen.sh 194.163.160.48
NEU="${1:-194.163.160.48}"; ALT=85.215.71.178
printf '%-28s %-8s %-8s\n' Adresse "ueber alt" "neu direkt"
for d in karte.boettcher.science update.boettcher.science feed.boettcher.science aufnahme.boettcher.science kongress.boettcher.science app.dkg.science; do
  a=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 --resolve "$d:443:$ALT" "https://$d/")
  n=$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 --resolve "$d:443:$NEU" "https://$d/")
  printf '%-28s %-8s %-8s\n' "$d" "$a" "$n"
done
echo "DNS heute: $(getent hosts karte.boettcher.science | cut -d' ' -f1)"
