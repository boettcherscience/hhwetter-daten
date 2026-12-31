#!/bin/bash
# Update-Seite einrichten (einmalig, als root):  bash /srv/hhwetter/code/server/update_einrichten.sh
# Voraussetzung: die Subdomain update.boettcher.science zeigt auf diesen Server.
# Legt an: Dienst hhw-update-web (Seite, als hhw, nur lokal), hhw-update-auftrag (führt Freigaben aus, als root),
# Caddy-Eintrag mit HTTPS; Anmeldung über ein Formular der Seite. Das Passwort tippst du hier selbst ein; gespeichert wird nur sein Hash.
set -euo pipefail
DOMAIN="${1:-update.boettcher.science}"
B=/srv/hhwetter; C=$B/code
ok() { echo "  ok      $*"; }

echo "== 1/4 Ausführer und Ordner"
install -o root -g root -m 755 "$C/server/update/ausfuehren.sh" /usr/local/sbin/hhw-update-ausfuehren
mkdir -p "$B/update"; chown hhw:hhw "$B/update"
ok "/usr/local/sbin/hhw-update-ausfuehren"

echo "== 2/4 Dienste"
cat > /etc/systemd/system/hhw-update-web.service <<S
[Unit]
Description=Update-Seite (boettcher.science)
After=network.target
[Service]
User=hhw
Group=hhw
ExecStart=/usr/bin/python3 $C/server/update/web.py
Restart=always
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$B/update $C
ProtectHome=yes
PrivateTmp=yes
Environment=HOME=$B
[Install]
WantedBy=multi-user.target
S
cat > /etc/systemd/system/hhw-update-auftrag.service <<S
[Unit]
Description=Update-Auftrag der Wetterkarte ausführen
[Service]
Type=oneshot
ExecStart=/usr/local/sbin/hhw-update-ausfuehren
S
cat > /etc/systemd/system/hhw-update-auftrag.path <<S
[Unit]
Description=Auf Update-Aufträge der Update-Seite warten
[Path]
PathExists=$B/update/auftrag.json
[Install]
WantedBy=multi-user.target
S
systemctl daemon-reload
systemctl enable -q --now hhw-update-web.service hhw-update-auftrag.path
systemctl restart hhw-update-web.service
ok "hhw-update-web und hhw-update-auftrag aktiv"

echo "== 3/4 Anmeldung für die Seite"
read -r -p "  Benutzername für die Update-Seite [frank]: " NUTZER; NUTZER=${NUTZER:-frank}
echo "  Jetzt zweimal das Passwort eingeben (es wird nicht angezeigt):"
NUTZER="$NUTZER" python3 - <<'P'
import getpass, hashlib, json, os, secrets, sys
p1 = getpass.getpass("  Passwort: "); p2 = getpass.getpass("  Passwort wiederholen: ")
if p1 != p2 or len(p1) < 8:
    sys.exit("  FEHLER Passwörter ungleich oder kürzer als 8 Zeichen – nichts geändert.")
salz = secrets.token_bytes(16); runden = 300000
z = dict(nutzer=os.environ["NUTZER"], salz=salz.hex(), runden=runden, hash=hashlib.pbkdf2_hmac("sha256", p1.encode(), salz, runden).hex())
f = "/srv/hhwetter/update/zugang.json"; tmp = f + ".neu"
with open(tmp, "w") as h: json.dump(z, h)
os.chmod(tmp, 0o640); os.replace(tmp, f)
P
chown root:hhw "$B/update/zugang.json"
systemctl restart hhw-update-web.service
ok "Zugang gespeichert (nur der Hash), Seite neu gestartet"

echo "== 4/4 Caddy: https://$DOMAIN"
CF=/etc/caddy/Caddyfile
if grep -q '^import /etc/caddy/seiten/\*' "$CF" 2>/dev/null; then ZIEL=/etc/caddy/seiten/update.caddy; mkdir -p /etc/caddy/seiten
else ZIEL=/etc/caddy/hhw-update.caddy; grep -q 'import /etc/caddy/hhw-update.caddy' "$CF" || echo 'import /etc/caddy/hhw-update.caddy' >> "$CF"; fi
cp "$CF" "$CF.vor-update"; [ -f "$ZIEL" ] && cp "$ZIEL" "$ZIEL.alt"
cat > "$ZIEL" <<K
# Update-Seite (Wetterkarte, Klimafeed)
$DOMAIN {
	header X-Robots-Tag "noindex, nofollow"
	reverse_proxy 127.0.0.1:8790
}
K
PRUEF=$(caddy validate --config "$CF" --adapter caddyfile 2>&1)
if [ $? -eq 0 ]; then systemctl reload caddy; ok "Caddy neu geladen"
else cp "$CF.vor-update" "$CF"; rm -f "$ZIEL"; [ -f "$ZIEL.alt" ] && mv "$ZIEL.alt" "$ZIEL"
  echo "  HINWEIS Caddy-Prüfung fehlgeschlagen – alter Stand wiederhergestellt (Karte und Feed laufen unverändert)"
  echo "  Caddy $(caddy version 2>/dev/null | cut -d' ' -f1) meldet:"; echo "$PRUEF" | grep -iv '^{"level":"info"' | tail -6 | sed 's/^/    /'; exit 1; fi
echo
echo "FERTIG. Öffne https://$DOMAIN und melde dich als $NUTZER an."
