# hhwetter-daten
Wetterkarte boettcher.science: DWD-Daten automatisch aufbereitet

Aktuelle Wetterkarte (Niederschlagsart, Nebel, Wolken, Temperaturen) für boettcher.science.

- Daten: Deutscher Wetterdienst, opendata.dwd.de – ICON-D2-RUC und Radarkomposit RV
- Aufbereitung: `scripts/build.py`, auf dem eigenen Server alle 5 Minuten (systemd, `server/dienste.sh`)
- Karte: `web/index.html`, veröffentlicht unter https://karte.boettcher.science
- Updates: `python3 scripts/paket_bauen.py` baut `Wetterkarte-Update-<VERSION>.zip` (Neuerungen in `NEUES.txt`); hochladen und mit dem Update-Passwort installieren auf https://update.boettcher.science
- Kartengrundlage: © OpenStreetMap-Mitwirkende, OpenFreeMap
