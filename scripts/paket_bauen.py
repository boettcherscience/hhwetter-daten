#!/usr/bin/env python3
"""Update-Paket der Wetterkarte bauen (auf dem Entwicklungsrechner, nicht auf dem Server).
   python3 scripts/paket_bauen.py [Zielordner]
Nimmt alle versionierten Dateien des aktuellen Stands (git ls-files), dazu VERSION und NEUES.txt,
und legt Wetterkarte-Update-<VERSION>.zip mit dem Ordner wetterkarte/ an. Keine Symlinks, keine Dateien außerhalb."""
import os, subprocess, sys, zipfile

HIER = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ziel = sys.argv[1] if len(sys.argv) > 1 else HIER
version = open(os.path.join(HIER, 'VERSION')).read().strip()
dateien = subprocess.run(['git', '-C', HIER, 'ls-files', '-z'], capture_output=True, check=True).stdout.decode().split('\0')
dateien = [d for d in dateien if d and not d.startswith('.github/') and os.path.isfile(os.path.join(HIER, d))
           and not os.path.islink(os.path.join(HIER, d))]
out = os.path.join(ziel, f'Wetterkarte-Update-{version}.zip')
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for d in sorted(dateien):
        i = zipfile.ZipInfo('wetterkarte/' + d, date_time=(2027, 1, 1, 0, 0, 0))
        i.external_attr = 0o100644 << 16
        i.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(i, open(os.path.join(HIER, d), 'rb').read())
print(out, len(dateien), 'Dateien', os.path.getsize(out) // 1024, 'KB')
