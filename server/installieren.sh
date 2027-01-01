#!/bin/bash
# Wetterkarte als voll funktionsfähige Kopie auf einem neuen Server einrichten (ohne GitHub, aus einer Update-ZIP).
# Aufruf als root:
#   unzip Wetterkarte-Update-x.y.zip -d /root/karte-neu
#   bash /root/karte-neu/wetterkarte/server/installieren.sh karte.boettcher.science /root/Wetterkarte-Update-x.y.zip
# Legt an: Benutzer hhw (ohne Login), /srv/hhwetter (Code, Python, Daten, Webseite), 4 GB Swap (falls keiner da),
# systemd-Dienste hhw-karte und hhw-sat (alle 5 min), Caddy-Eintrag für die Adresse.
# Neue Versionen danach nur über die Update-Seite (ZIP + Update-Passwort), siehe karte_update_einrichten.sh.
set -euo pipefail
DOMAIN="${1:-karte.boettcher.science}"
ZIP="${2:?Pfad zur Wetterkarte-Update-ZIP fehlt}"
HIER=$(cd "$(dirname "$0")/.." && pwd)
B=/srv/hhwetter
ok()   { echo "  ok      $*"; }
warn() { echo "  HINWEIS $*"; }

echo "== 1/6 Pakete (rsync, python3-venv, unzip)"
apt-get update -qq >/dev/null
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq rsync python3-venv unzip >/dev/null
ok "Pakete installiert"

echo "== 2/6 Benutzer hhw und Ordner $B"
id hhw >/dev/null 2>&1 || useradd --system --home-dir "$B" --shell /usr/sbin/nologin hhw
mkdir -p "$B"; chown hhw:hhw "$B"; chmod 755 "$B"
cd "$B"                      # nicht in /root arbeiten: hhw darf dort nichts lesen (uv sucht sonst /root/uv.toml)
install -d -o hhw -g hhw -m 755 "$B/code"
ok "Ordner angelegt (Code kommt in Schritt 5 aus der ZIP)"

echo "== 3/6 Python 3.12 und Pakete (dauert einige Minuten)"
install -o hhw -g hhw -m 644 "$HIER/requirements.txt" "$B/.requirements.txt"
runuser -u hhw -- python3 -m venv "$B/uvenv"
runuser -u hhw -- "$B/uvenv/bin/pip" install -q --upgrade pip uv
runuser -u hhw -- env HOME="$B" UV_NO_CONFIG=1 UV_CACHE_DIR="$B/.cache/uv" UV_PYTHON_INSTALL_DIR="$B/python" "$B/uvenv/bin/uv" venv -q --allow-existing --python 3.12 "$B/venv"
runuser -u hhw -- env HOME="$B" UV_NO_CONFIG=1 UV_CACHE_DIR="$B/.cache/uv" UV_PYTHON_INSTALL_DIR="$B/python" "$B/uvenv/bin/uv" pip install -q --python "$B/venv/bin/python" -r "$B/.requirements.txt"
runuser -u hhw -- "$B/venv/bin/python" -c "import eccodes, numpy, scipy, cv2, PIL, contourpy, ephem; print('  ok      Python-Pakete laden')"

echo "== 4/6 Swap (Sicherheitspuffer für den Arbeitsspeicher)"
if swapon --show | grep -q .; then ok "Swap schon vorhanden"; else
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap -q /swapfile && swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  ok "4 GB Swap angelegt"; fi

echo "== 5/6 Code, ZIP-Updates und Dienste"
bash "$HIER/server/karte_update_einrichten.sh" "$ZIP"
ok "Dienste aktiv (erster Lauf in wenigen Minuten; der allererste dauert 30–60 min)"

echo "== 6/6 Webadresse https://$DOMAIN (Caddy)"
CF=/etc/caddy/Caddyfile
mkdir -p "$B/www"; chown hhw:hhw "$B/www"
if [ ! -f "$CF" ]; then warn "Keine $CF gefunden – bitte melden, dann richte ich die Adresse anders ein"
elif grep -q "# hhwetter-karte" "$CF"; then ok "Caddy-Eintrag schon vorhanden"
else
  cp "$CF" "$CF.vor-hhwetter"
  cat >> "$CF" <<C

# hhwetter-karte (Wetterkarte)
$DOMAIN {
	root * $B/www/aktuell
	encode zstd gzip
	@daten path *.json
	header @daten Cache-Control "no-cache"
	header Access-Control-Allow-Origin "*"
	file_server
}
C
  if caddy validate --config "$CF" --adapter caddyfile >/dev/null 2>&1; then systemctl reload caddy; ok "Caddy neu geladen"
  else cp "$CF.vor-hhwetter" "$CF"; warn "Caddy-Prüfung fehlgeschlagen – alter Stand wiederhergestellt, der Feed läuft unverändert"; fi
fi
echo
echo "FERTIG. Fortschritt ansehen:  journalctl -u hhw-karte -f      (Abbrechen mit Strg+C)"
