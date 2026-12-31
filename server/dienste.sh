#!/bin/bash
# Dienste der Wetterkarte anlegen bzw. aktualisieren (als root; wird von installieren.sh und freigeben.sh aufgerufen).
#   hhw-karte: Radar, D2-Modell, Stationen … und veröffentlichen (alle 5 min)
#   hhw-eu:    ICON-EU (Europa, Fronten) – eigener Dienst, damit ein neuer EU-Lauf (15–30 min) das Radar nicht aufhält
#   hhw-sat:   Satellitenbilder
#   hhw-opera: Europa-Radar (EUMETNET OPERA) – eigener Dienst, damit der DWD-Lauf nicht wartet
set -euo pipefail
B=/srv/hhwetter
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
Environment=HOME=$B PYTHONUNBUFFERED=1 HHW_SERVER=1
S
}
for n in karte eu sat opera; do
  case $n in
    karte) T=100min; D="Wetterkarte: Radar, Modell D2, Stationen rechnen und veröffentlichen"; S=$(schutz 5 300% 4G 5500M) ;;
    eu)    T=120min; D="Wetterkarte: ICON-EU (Europa, Fronten)"; S=$(schutz 15 250% 4000M 5000M) ;;
    sat)   T=25min;  D="Wetterkarte: Satellitenbilder"; S=$(schutz 10 200% 3G 4G) ;;
    opera) T=6min;   D="Wetterkarte: Europa-Radar (EUMETNET OPERA)"; S=$(schutz 8 200% 2500M 3000M) ;;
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
# ICON-EU vorerst angehalten: 8 GB Arbeitsspeicher reichen nicht für alle Dienste gleichzeitig (Kernel-OOM beendete
# auch den Kartenlauf). Nach dem Server-Ausbau EU_AN=1 setzen.
EU_AN=0
systemctl enable --now hhw-karte.timer hhw-sat.timer hhw-opera.timer >/dev/null 2>&1
if [ "$EU_AN" = 1 ]; then systemctl enable --now hhw-eu.timer >/dev/null 2>&1; echo "  ok      Dienste hhw-karte, hhw-eu, hhw-sat, hhw-opera aktiv"
else systemctl disable --now hhw-eu.timer >/dev/null 2>&1 || true; systemctl stop hhw-eu.service >/dev/null 2>&1 || true
     echo "  ok      Dienste hhw-karte, hhw-sat, hhw-opera aktiv – hhw-eu angehalten (Speicher)"; fi
