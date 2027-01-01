#!/bin/bash
# Dienste der Wetterkarte anlegen bzw. aktualisieren (als root; wird von installieren.sh und freigeben.sh aufgerufen).
#   hhw-karte: Radar, D2-Modell, Stationen … und veröffentlichen (alle 5 min)
#   hhw-eu:    ICON-EU (Europa, Fronten) – eigener Dienst, damit ein neuer EU-Lauf (15–30 min) das Radar nicht aufhält
#   hhw-sat:   Satellitenbilder
#   hhw-opera: Europa-Radar (EUMETNET OPERA) – eigener Dienst, damit der DWD-Lauf nicht wartet
#   hhw-welt:  Weltkarte außerhalb Europas (Satellit NOAA GMGSI, ICON global), alle 15 min
set -euo pipefail
B=/srv/hhwetter
# Servergröße: ab 24 GB Arbeitsspeicher (neuer Server) mehr Kerne/Speicher je Dienst, ICON-EU an, Europa-Radar 1 km
RAM_GB=$(awk '/MemTotal/ {print int($2/1048576)}' /proc/meminfo)
GROSS=0; [ "$RAM_GB" -ge 24 ] && GROSS=1
schutz() { cat <<S
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$B
ProtectHome=yes
PrivateTmp=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
UMask=0022
Nice=$1
IOSchedulingClass=idle
CPUQuota=$2
MemoryHigh=$3
MemoryMax=$4
Environment=HOME=$B PYTHONUNBUFFERED=1 HHW_SERVER=1 HHW_OPERA_FEIN=$((GROSS + 1)) HHW_KARTE_PARALLEL=$((GROSS * 3 + 1))
S
}
for n in karte eu sat opera welt; do
  TAKT='*:0/5'; TEXT='alle 5 Minuten'
  case $n in
    karte) T=100min; D="Wetterkarte: Radar, Modell D2, Stationen rechnen und veröffentlichen"
           [ $GROSS = 1 ] && S=$(schutz 5 1000% 16G 20G) || S=$(schutz 5 300% 4G 5500M) ;;   # groß: 4 Zeitschritte parallel (je ~2,5 GB)
    eu)    T=120min; D="Wetterkarte: ICON-EU (Europa, Fronten)"
           [ $GROSS = 1 ] && S=$(schutz 15 600% 8G 10G) || S=$(schutz 15 250% 4000M 5000M) ;;
    sat)   T=25min;  D="Wetterkarte: Satellitenbilder"
           [ $GROSS = 1 ] && S=$(schutz 10 300% 4G 5G) || S=$(schutz 10 200% 3G 4G) ;;
    opera) T=6min;   D="Wetterkarte: Europa-Radar (EUMETNET OPERA)"
           [ $GROSS = 1 ] && S=$(schutz 8 400% 4G 5G) || S=$(schutz 8 200% 2500M 3000M) ;;
    welt)  T=30min;  D="Wetterkarte: Weltkarte (Satellit NOAA, ICON global)"; TAKT='*:7/15'; TEXT='alle 15 Minuten'
           [ $GROSS = 1 ] && S=$(schutz 15 400% 5G 7G) || S=$(schutz 15 150% 2500M 3000M) ;;
  esac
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
$S
U
  cat > /etc/systemd/system/hhw-$n.timer <<U
[Unit]
Description=Wetterkarte ($n) $TEXT
[Timer]
OnBootSec=3min
OnCalendar=$TAKT
AccuracySec=20s
[Install]
WantedBy=timers.target
U
done
systemctl daemon-reload
# ICON-EU nur auf dem großen Server: 8 GB reichen nicht für alle Dienste gleichzeitig (Kernel-OOM beendete auch den Kartenlauf).
EU_AN=$GROSS
systemctl enable --now hhw-karte.timer hhw-sat.timer hhw-opera.timer >/dev/null 2>&1
if [ "$EU_AN" = 1 ]; then systemctl enable --now hhw-eu.timer hhw-welt.timer >/dev/null 2>&1; echo "  ok      Dienste hhw-karte, hhw-eu, hhw-sat, hhw-opera, hhw-welt aktiv"
else systemctl disable --now hhw-eu.timer hhw-welt.timer >/dev/null 2>&1 || true; systemctl stop hhw-eu.service hhw-welt.service >/dev/null 2>&1 || true
     echo "  ok      Dienste hhw-karte, hhw-sat, hhw-opera aktiv – hhw-eu angehalten (nur ${RAM_GB} GB Speicher)"; fi
