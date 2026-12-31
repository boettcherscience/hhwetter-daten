#!/bin/bash
# Führt einen Freigabe- oder Zurück-Auftrag der Update-Seite aus (als root, gestartet von hhw-update-auftrag.path).
# Wird bei der Einrichtung nach /usr/local/sbin/hhw-update-ausfuehren kopiert (root gehört die Datei, nicht hhw).
# Aufruf auch direkt möglich:  hhw-update-ausfuehren <commit> <freigabe|zurueck>
set -uo pipefail
export TZ=Europe/Berlin                     # Zeiten im Verlauf in deutscher Ortszeit
B=/srv/hhwetter; C=$B/code; U=$B/update
A=$U/auftrag.json; LOG=$U/letztes.log; VERL=$U/verlauf.jsonl
mkdir -p "$U"; chown hhw:hhw "$U"
if [ $# -ge 2 ]; then ZIEL=$1; ART=$2; WER=konsole
else
  [ -f "$A" ] || exit 0
  ZIEL=$(python3 -c "import json;print(json.load(open('$A'))['commit'])" 2>/dev/null)
  ART=$(python3 -c "import json;print(json.load(open('$A'))['art'])" 2>/dev/null)
  WER=webseite
  rm -f "$A"
fi
exec > >(tee "$LOG") 2>&1
echo "$(date '+%d.%m.%Y %H:%M:%S')  Auftrag: $ART → ${ZIEL:0:7} ($WER)"
case "$ART" in freigabe|zurueck) ;; *) echo "Unbekannte Art – abgebrochen."; exit 1 ;; esac
[[ "$ZIEL" =~ ^[0-9a-f]{40}$ ]] || { echo "Ungültige Version – abgebrochen."; exit 1; }
g() { runuser -u hhw -- git -C "$C" "$@"; }
g fetch -q origin main
# nur Versionen aus dem Verlauf des Hauptzweigs (keine fremden Stände)
g merge-base --is-ancestor "$ZIEL" origin/main || { echo "Version gehört nicht zum Hauptzweig – abgebrochen."; exit 1; }
ALT=$(g rev-parse HEAD)
if [ "$ALT" = "$ZIEL" ]; then echo "Läuft bereits mit dieser Version."; exit 0; fi
r_alt=$(sha1sum < "$C/requirements.txt")
g reset -q --hard "$ZIEL"
if [ "$r_alt" != "$(sha1sum < "$C/requirements.txt")" ]; then
  echo "Python-Pakete werden aktualisiert …"
  runuser -u hhw -- env HOME=$B UV_NO_CONFIG=1 UV_CACHE_DIR=$B/.cache/uv UV_PYTHON_INSTALL_DIR=$B/python \
    $B/uvenv/bin/uv pip install -q --python $B/venv/bin/python -r "$C/requirements.txt" || {
      echo "Pakete fehlgeschlagen – alte Version wiederhergestellt."; g reset -q --hard "$ALT"; ERG=fehler; }
fi
if [ "${ERG:-}" != fehler ]; then
  if bash "$C/server/dienste.sh"; then ERG=ok; else ERG=fehler; echo "Dienste-Einrichtung meldete einen Fehler."; fi
fi
MSG=$(g log -1 --format=%s "$ZIEL" | head -c 200)
python3 - "$VERL" "$ART" "$ZIEL" "$ALT" "$ERG" "$WER" "$MSG" <<'P'
import json, sys, datetime
f, art, ziel, alt, erg, wer, msg = sys.argv[1:]
open(f, 'a').write(json.dumps(dict(zeit=datetime.datetime.now().strftime('%d.%m.%Y %H:%M'), art=art, commit=ziel,
                                   vorher=alt, ergebnis=erg, wer=wer, text=msg), ensure_ascii=False) + '\n')
P
chown hhw:hhw "$VERL" "$LOG" 2>/dev/null
# sich selbst auf den freigegebenen Stand bringen (Datei gehört root)
[ "$ERG" = ok ] && install -o root -g root -m 755 "$C/server/update/ausfuehren.sh" /usr/local/sbin/hhw-update-ausfuehren
[ "$ERG" = ok ] && systemctl restart hhw-update-web.service 2>/dev/null   # Update-Seite selbst mit neuem Stand
echo "$(date '+%H:%M:%S')  Fertig: $ERG – Wetterkarte läuft jetzt mit ${ZIEL:0:7}. Der nächste Lauf (≤ 5 min) rechnet damit."
