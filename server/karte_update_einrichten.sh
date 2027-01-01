#!/bin/bash
# ZIP-Updates der Wetterkarte einrichten (einmalig, als root). Danach braucht die Wetterkarte kein GitHub mehr.
#   unzip Wetterkarte-Update-x.y.zip -d /root/karte-neu
#   bash /root/karte-neu/wetterkarte/server/karte_update_einrichten.sh /root/Wetterkarte-Update-x.y.zip
# Legt an: Installierer /usr/local/lib/hhwetter-update/installieren.py (root), Update-Passwort (fragt hier in der
# Konsole; gespeichert wird nur ein abgeleiteter Schlüssel, lesbar nur für root), Dienst hhw-karte-update
# (führt Aufträge der Update-Seite aus), und installiert das Paket. Der alte git-Weg (hhw-update-auftrag) wird entfernt.
set -euo pipefail
ZIP="${1:?Pfad zur Wetterkarte-Update-ZIP fehlt}"
HIER=$(cd "$(dirname "$0")/.." && pwd)            # entpacktes Paket (wetterkarte/)
B=/srv/hhwetter; C=$B/code
LIB=/usr/local/lib/hhwetter-update; VAR=/var/lib/hhwetter-update; ETC=/etc/hhwetter-update
ok() { echo "  ok      $*"; }
[ "$(id -u)" = 0 ] || { echo "Nur als root."; exit 1; }
[ -f "$ZIP" ] || { echo "ZIP nicht gefunden: $ZIP"; exit 1; }
id hhw >/dev/null 2>&1 || { echo "Benutzer hhw fehlt."; exit 1; }

echo "== 1/5 Installierer und Ordner"
install -d -o root -g root -m 755 "$LIB" "$VAR" "$B/versionen"
install -d -o root -g root -m 700 "$ETC"
install -o root -g root -m 755 "$HIER/server/update/installieren.py" "$LIB/installieren.py"
install -d -o hhw -g hhw -m 770 "$B/update/karte"
install -d -o hhw -g hhw -m 755 "$C"
ok "$LIB/installieren.py, $B/versionen, $B/update/karte"

echo "== 2/5 Update-Passwort"
if [ -s "$ETC/schluessel" ] && [ "${2:-}" != "--neues-passwort" ]; then ok "schon festgelegt (ändern: mit --neues-passwort aufrufen)"
else
  echo "  Jetzt zweimal das neue Update-Passwort eingeben (mind. 10 Zeichen, es wird nicht angezeigt)."
  echo "  Es muss ein ANDERES sein als das Anmeldepasswort der Update-Seite."
  python3 "$LIB/installieren.py" --passwort
fi

echo "== 3/5 Dienst für Aufträge der Update-Seite"
cat > /etc/systemd/system/hhw-karte-update.service <<S
[Unit]
Description=Update der Wetterkarte prüfen und installieren (Auftrag der Update-Seite)
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 $LIB/installieren.py
TimeoutStartSec=45min
S
cat > /etc/systemd/system/hhw-karte-update.path <<S
[Unit]
Description=Auf Update-Aufträge der Wetterkarte warten
[Path]
PathExists=$B/update/karte/auftrag.json
[Install]
WantedBy=multi-user.target
S
# alter Weg über git entfällt
systemctl disable -q --now hhw-update-auftrag.path 2>/dev/null || true
rm -f /etc/systemd/system/hhw-update-auftrag.path /etc/systemd/system/hhw-update-auftrag.service /usr/local/sbin/hhw-update-ausfuehren
systemctl daemon-reload
systemctl enable -q --now hhw-karte-update.path
ok "hhw-karte-update aktiv, alter git-Dienst entfernt"

echo "== 4/5 Paket installieren"
VORHER=()
if [ -d "$C/.git" ]; then             # welche Dateien bisher zum Code gehörten (damit entfallene Dateien verschwinden)
  runuser -u hhw -- git -C "$C" ls-files > /root/.karte-vorher.txt 2>/dev/null && VORHER=(--vorher-liste /root/.karte-vorher.txt)
fi
python3 "$LIB/installieren.py" --zip "$ZIP" "${VORHER[@]}"

echo "== 5/5 Update-Seite"
systemctl restart hhw-update-web.service
ok "neu gestartet"
python3 "$LIB/installieren.py" --stand
echo
echo "FERTIG. Künftige Updates: ZIP auf https://update.boettcher.science hochladen und mit dem Update-Passwort installieren."
