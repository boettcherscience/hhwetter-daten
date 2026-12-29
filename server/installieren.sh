#!/bin/bash
# Wetterkarte als voll funktionsfähige Kopie auf dem eigenen Server einrichten.
# Aufruf als root:  bash installieren.sh karte.boettcher.science
# Legt an: Benutzer hhw (ohne Login), /srv/hhwetter (Code, Python, Daten, Webseite), 4 GB Swap (falls keiner da),
# systemd-Dienste hhw-karte und hhw-sat (alle 5 min), Caddy-Eintrag für die Adresse.
# Neue Versionen übernimmt der Server NICHT selbst – nur mit:  bash /srv/hhwetter/code/server/freigeben.sh
set -euo pipefail
DOMAIN="${1:-karte.boettcher.science}"
B=/srv/hhwetter
REPO=https://github.com/boettcherscience/hhwetter-daten
ok()   { echo "  ok      $*"; }
warn() { echo "  HINWEIS $*"; }

echo "== 1/6 Pakete (git, rsync, python3-venv)"
apt-get update -qq >/dev/null
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git rsync python3-venv >/dev/null
ok "Pakete installiert"

echo "== 2/6 Benutzer hhw und Ordner $B"
id hhw >/dev/null 2>&1 || useradd --system --home-dir "$B" --shell /usr/sbin/nologin hhw
mkdir -p "$B"; chown hhw:hhw "$B"; chmod 755 "$B"
cd "$B"                      # nicht in /root arbeiten: hhw darf dort nichts lesen (uv sucht sonst /root/uv.toml)
[ -d "$B/code/.git" ] || runuser -u hhw -- git clone -q "$REPO" "$B/code"
chown -R hhw:hhw "$B/code"
ok "Code-Stand $(runuser -u hhw -- git -C "$B/code" log -1 --format='%h vom %cd' --date=format:'%d.%m. %H:%M')"

echo "== 3/6 Python 3.12 und Pakete (dauert einige Minuten)"
runuser -u hhw -- python3 -m venv "$B/uvenv"
runuser -u hhw -- "$B/uvenv/bin/pip" install -q --upgrade pip uv
runuser -u hhw -- env HOME="$B" UV_NO_CONFIG=1 UV_CACHE_DIR="$B/.cache/uv" UV_PYTHON_INSTALL_DIR="$B/python" "$B/uvenv/bin/uv" venv -q --allow-existing --python 3.12 "$B/venv"
runuser -u hhw -- env HOME="$B" UV_NO_CONFIG=1 UV_CACHE_DIR="$B/.cache/uv" UV_PYTHON_INSTALL_DIR="$B/python" "$B/uvenv/bin/uv" pip install -q --python "$B/venv/bin/python" -r "$B/code/requirements.txt"
runuser -u hhw -- "$B/venv/bin/python" -c "import eccodes, numpy, scipy, cv2, PIL, contourpy, ephem; print('  ok      Python-Pakete laden')"

echo "== 4/6 Swap (Sicherheitspuffer für den Arbeitsspeicher)"
if swapon --show | grep -q .; then ok "Swap schon vorhanden"; else
  fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap -q /swapfile && swapon /swapfile
  grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  ok "4 GB Swap angelegt"; fi

echo "== 5/6 Dienste hhw-karte und hhw-sat"
SCHUTZ="NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$B
ProtectHome=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
UMask=0022
Nice=10
IOSchedulingClass=idle
CPUQuota=300%
MemoryHigh=5G
MemoryMax=6500M
Environment=HOME=$B PYTHONUNBUFFERED=1 HHW_SERVER=1"
for n in karte sat; do
  if [ $n = karte ]; then T=100min; D="Wetterkarte: Modelle, Radar, Stationen rechnen und veröffentlichen"; else T=25min; D="Wetterkarte: Satellitenbilder"; fi
  cat > /etc/systemd/system/hhw-$n.service <<U
[Unit]
Description=$D
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
User=hhw
Group=hhw
WorkingDirectory=$B/code
ExecStart=/bin/bash $B/code/server/lauf_$n.sh
TimeoutStartSec=$T
$SCHUTZ
U
  cat > /etc/systemd/system/hhw-$n.timer <<U
[Unit]
Description=Wetterkarte ($n) alle 5 Minuten
[Timer]
OnBootSec=3min
OnCalendar=*:0/5
AccuracySec=20s
[Install]
WantedBy=timers.target
U
done
systemctl daemon-reload
systemctl enable --now hhw-karte.timer hhw-sat.timer >/dev/null 2>&1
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
