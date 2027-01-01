#!/bin/bash
# Serverumzug: Zusatzquelle für claude-code (Klimafeed-Studien) vom alten auf den neuen Server übernehmen
# und dort das Paket installieren. Läuft auf dem ALTEN Server als root:  bash umzug_apt.sh 194.163.160.48
set -euo pipefail
ZIEL="${1:?Ziel-IP fehlt}"
SSH="ssh -n -i /root/.ssh/umzug -o BatchMode=yes"
L=/etc/apt/sources.list.d/claude-code.list
K=$(grep -o 'signed-by=[^] ]*' "$L" | cut -d= -f2 || true)
rsync -a -e "ssh -i /root/.ssh/umzug -o BatchMode=yes" "$L" root@"$ZIEL":/etc/apt/sources.list.d/
[ -n "$K" ] && rsync -aR -e "ssh -i /root/.ssh/umzug -o BatchMode=yes" "$K" root@"$ZIEL":/
echo "  ok      Quelle übernommen${K:+ (Schlüssel $K)}"
$SSH root@"$ZIEL" "apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq claude-code >/dev/null && echo '  ok      claude-code' \$(claude --version 2>/dev/null)"
