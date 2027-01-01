#!/usr/bin/env python3
"""Installierer der Wetterkarte (läuft als root). Prüft und installiert Update-Pakete (ZIP), ohne GitHub.

Weg eines Updates:
  1. Die Update-Seite (Benutzer hhw) legt das Paket und einen Auftrag in /srv/hhwetter/update/karte/ ab.
     Im Auftrag steht nur eine Signatur: HMAC(Schlüssel aus dem Update-Passwort, "art|ziel|nonce").
  2. Dieses Programm (root, gestartet von hhw-karte-update.path) prüft die Signatur mit dem Schlüssel in
     /etc/hhwetter-update/schluessel (nur root lesbar). Das Anmeldepasswort der Seite reicht dafür nicht.
  3. Erst dann wird das Paket streng geprüft (Pfade, Symlinks, Größe, Pflichtdateien), in einen Ordner entpackt,
     der nur root gehört (/srv/hhwetter/versionen/<id>), und die Code-Dateien werden – als hhw – nach
     /srv/hhwetter/code übertragen. Rechendaten bleiben unberührt.
  4. root führt nur Dateien aus dem geprüften Versionsordner aus (dienste.sh), nie aus dem Ordner von hhw.
  5. Schlägt etwas fehl, kommt die vorige Version von selbst zurück.

Aufrufe:
  installieren.py                      Auftrag der Update-Seite abarbeiten (vom systemd-Pfad-Dienst)
  installieren.py --passwort           Update-Passwort festlegen oder ändern (fragt in der Konsole)
  installieren.py --zip DATEI [--vorher-liste DATEI]   Paket direkt von der Konsole installieren (nur root)
  installieren.py --zurueck ID         direkt von der Konsole zu einer Version zurück (nur root)
  installieren.py --stand              Stand anzeigen
"""
import fcntl, getpass, hashlib, hmac, io, json, os, re, secrets, shutil, stat, subprocess, sys, tempfile, time
import urllib.request, zipfile

B = os.environ.get('HHW_BASE', '/srv/hhwetter')
C = B + '/code'
EIN = B + '/update/karte'                                  # Eingang (gehört hhw)
VERS = os.environ.get('HHW_VERSIONEN', B + '/versionen')    # geprüfte Versionen (gehört root)
VAR = os.environ.get('HHW_VAR', '/var/lib/hhwetter-update')  # Stand, Verlauf, Salz (root, für hhw lesbar)
ETC = os.environ.get('HHW_ETC', '/etc/hhwetter-update')      # Schlüssel (nur root)
LIB = os.environ.get('HHW_LIB', '/usr/local/lib/hhwetter-update')
NUTZER = os.environ.get('HHW_NUTZER', 'hhw')
TEST = os.environ.get('HHW_TEST') == '1'                   # Tests: kein systemctl, keine Prüfung der Update-Seite
WEB_URL = 'http://127.0.0.1:8790/'

MAX_ZIP = 30_000_000
MAX_ENTPACKT = 200_000_000
MAX_DATEI = 50_000_000
MAX_EINTRAEGE = 20_000
BEHALTEN = 5                      # so viele frühere Versionen bleiben für „Zurück“
RUNDEN = 300_000
FEHL_MAX, FEHL_FENSTER = 5, 900   # höchstens 5 falsche Passwörter in 15 Minuten
PFLICHT = ('VERSION', 'requirements.txt', 'server/dienste.sh', 'server/update/web.py',
           'server/update/installieren.py', 'scripts/build.py')
NAME = re.compile(r'[A-Za-z0-9._+@,()\- äöüÄÖÜß]+')
VERSION_RE = re.compile(r'\d+(\.\d+){1,3}')
ID_RE = re.compile(r'\d+(\.\d+){1,3}-[0-9a-f]{8}')


class Abbruch(Exception):
    pass


def jetzt():
    return time.strftime('%d.%m.%Y %H:%M')


_log = []


def log(*a):
    z = time.strftime('%H:%M:%S  ') + ' '.join(str(x) for x in a)
    print(z, flush=True); _log.append(z)


def lies_json(p, leer=None):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return {} if leer is None else leer


def schreibe(p, inhalt, modus=0o644):
    d = os.path.dirname(p)
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.neu-')
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write(inhalt if isinstance(inhalt, str) else json.dumps(inhalt, ensure_ascii=False, indent=1))
    os.chmod(tmp, modus)
    os.replace(tmp, p)


def stand():
    return lies_json(VAR + '/stand.json')


def stand_setzen(**k):
    s = stand(); s.update(k); s['zeit'] = time.time()
    schreibe(VAR + '/stand.json', s)
    return s


def verlauf_neu(**k):
    k = dict(zeit=jetzt(), **k)
    with open(VAR + '/verlauf.jsonl', 'a', encoding='utf-8') as f:
        f.write(json.dumps(k, ensure_ascii=False) + '\n')
    os.chmod(VAR + '/verlauf.jsonl', 0o644)


# ---------- Passwort ----------
def schluessel():
    with open(ETC + '/schluessel') as f:
        return bytes.fromhex(f.read().strip())


def signatur_ok(art, ziel, mac):
    nonce = stand().get('nonce', '')
    soll = hmac.new(schluessel(), f'{art}|{ziel}|{nonce}'.encode(), 'sha256').hexdigest()
    return isinstance(mac, str) and hmac.compare_digest(soll, mac)


def neue_nonce():
    stand_setzen(nonce=secrets.token_hex(16))


def fehlversuche(neu=False):
    f = VAR + '/fehlversuche.json'
    t = [x for x in lies_json(f, []) if isinstance(x, (int, float)) and x > time.time() - FEHL_FENSTER]
    if neu:
        t.append(time.time())
        schreibe(f, json.dumps(t), 0o600)
    return len(t)


def passwort_festlegen():
    os.makedirs(ETC, mode=0o700, exist_ok=True); os.chmod(ETC, 0o700)
    os.makedirs(VAR, mode=0o755, exist_ok=True)
    p1 = getpass.getpass('  Update-Passwort: '); p2 = getpass.getpass('  Update-Passwort wiederholen: ')
    if p1 != p2 or len(p1) < 10:
        sys.exit('  FEHLER Passwörter ungleich oder kürzer als 10 Zeichen – nichts geändert.')
    salz = secrets.token_bytes(16)
    k = hashlib.pbkdf2_hmac('sha256', p1.encode(), salz, RUNDEN)
    schreibe(ETC + '/schluessel', k.hex() + '\n', 0o600)
    schreibe(VAR + '/salz.json', dict(salz=salz.hex(), runden=RUNDEN), 0o644)
    neue_nonce()
    print('  ok      Update-Passwort gespeichert (nur ein daraus abgeleiteter Schlüssel, lesbar nur für root)')


# ---------- Paket prüfen und entpacken ----------
def lies_eingang(name, maxb):
    """Datei aus dem Eingang von hhw lesen: keine Symlinks, nur normale Dateien, Größe begrenzt."""
    p = f'{EIN}/{name}'
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > maxb:
            raise Abbruch(f'{name}: keine normale Datei oder zu groß')
        with os.fdopen(fd, 'rb', closefd=False) as f:
            return f.read(maxb + 1)
    finally:
        os.close(fd)


def pruefe_zip(b):
    """Gibt (version, neues, dateien) zurück oder wirft Abbruch. dateien: Liste (relativer Pfad, ZipInfo)."""
    if len(b) > MAX_ZIP:
        raise Abbruch('Paket größer als 30 MB')
    try:
        z = zipfile.ZipFile(io.BytesIO(b))
    except zipfile.BadZipFile:
        raise Abbruch('Die Datei ist keine gültige ZIP-Datei')
    infos = z.infolist()
    if not infos or len(infos) > MAX_EINTRAEGE:
        raise Abbruch('Paket leer oder mit zu vielen Einträgen')
    gesehen, dateien, summe = set(), [], 0
    for i in infos:
        n = i.filename
        art = (i.external_attr >> 16) & 0o170000
        if art == stat.S_IFLNK:
            raise Abbruch(f'Symlink im Paket: {n}')
        if art not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise Abbruch(f'Sonderdatei im Paket: {n}')
        if '\\' in n or n.startswith('/') or '\x00' in n:
            raise Abbruch(f'Unzulässiger Pfad: {n!r}')
        teile = n.rstrip('/').split('/')
        if teile[0] != 'wetterkarte' or any(t in ('', '.', '..', '.git') or not NAME.fullmatch(t) for t in teile):
            raise Abbruch(f'Unzulässiger Pfad: {n!r}')
        if n.lower() in gesehen:
            raise Abbruch(f'Doppelter Eintrag: {n}')
        gesehen.add(n.lower())
        if i.is_dir():
            continue
        if len(teile) < 2:
            raise Abbruch(f'Unzulässiger Pfad: {n!r}')
        if i.file_size > MAX_DATEI:
            raise Abbruch(f'Datei zu groß: {n}')
        summe += i.file_size
        if summe > MAX_ENTPACKT:
            raise Abbruch('Paket entpackt größer als 200 MB')
        dateien.append(('/'.join(teile[1:]), i))
    namen = {d for d, _ in dateien}
    fehlt = [p for p in PFLICHT if p not in namen]
    if fehlt:
        raise Abbruch('Das ist kein Update der Wetterkarte (es fehlt: ' + ', '.join(fehlt) + ')')
    version = z.read('wetterkarte/VERSION').decode('utf-8', 'replace').strip()
    if not VERSION_RE.fullmatch(version):
        raise Abbruch(f'Ungültige Versionsangabe: {version[:20]!r}')
    neues = z.read('wetterkarte/NEUES.txt').decode('utf-8', 'replace').strip()[:6000] if 'NEUES.txt' in namen else ''
    if z.testzip() is not None:
        raise Abbruch('Paket beschädigt (Prüfsumme falsch)')
    return version, neues, dateien, z


def entpacken(b):
    version, neues, dateien, z = pruefe_zip(b)
    sha = hashlib.sha256(b).hexdigest()
    vid = f'{version}-{sha[:8]}'
    ziel = f'{VERS}/{vid}'
    if os.path.isdir(ziel) and lies_json(ziel + '/.version.json').get('sha') == sha:
        log(f'Version {version} liegt schon geprüft vor ({vid})')
        return vid
    os.makedirs(VERS, mode=0o755, exist_ok=True)
    tmp = tempfile.mkdtemp(dir=VERS, prefix='.neu-')
    try:
        for rel, i in dateien:
            p = os.path.join(tmp, rel)
            if not os.path.realpath(p).startswith(os.path.realpath(tmp) + os.sep):
                raise Abbruch(f'Unzulässiger Pfad: {rel}')
            os.makedirs(os.path.dirname(p), mode=0o755, exist_ok=True)
            n = 0
            with z.open(i) as q, open(p, 'xb') as f:
                while True:
                    blk = q.read(1 << 20)
                    if not blk:
                        break
                    n += len(blk)
                    if n > MAX_DATEI:
                        raise Abbruch(f'Datei zu groß: {rel}')
                    f.write(blk)
            os.chmod(p, 0o644)
        schreibe(tmp + '/.version.json', dict(version=version, sha=sha, neues=neues, zeit=jetzt(),
                                             dateien=len(dateien)))
        for d, ds, fs in os.walk(tmp):
            os.chmod(d, 0o755)
        if os.path.isdir(ziel):
            shutil.rmtree(ziel)
        os.rename(tmp, ziel)
        os.chmod(ziel, 0o755)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    log(f'Paket geprüft und entpackt: Version {version} ({len(dateien)} Dateien)')
    return vid


def liste(vid):
    d = f'{VERS}/{vid}'
    out = []
    for w, ds, fs in os.walk(d):
        for f in fs:
            r = os.path.relpath(os.path.join(w, f), d)
            if r != '.version.json':
                out.append(r)
    return sorted(out)


# ---------- umstellen ----------
UEBERTRAGEN = r'''
import os, shutil, sys
src, dst, alt = sys.argv[1:4]
neu = [l.rstrip("\n") for l in open(sys.argv[4], encoding="utf-8")]
weg = set(l.rstrip("\n") for l in open(alt, encoding="utf-8")) - set(neu) if alt != "-" else set()
for r in neu:
    q, z = os.path.join(src, r), os.path.join(dst, r)
    os.makedirs(os.path.dirname(z), exist_ok=True)
    if os.path.islink(z):
        os.remove(z)
    tmp = z + ".hhw-neu"
    shutil.copyfile(q, tmp); os.replace(tmp, z)
for r in sorted(weg):
    z = os.path.join(dst, r)
    if os.path.isfile(z) and not os.path.islink(z):
        os.remove(z)
print(len(neu), len(weg))
'''


def als_nutzer(cmd, **k):
    if os.geteuid() == 0 and NUTZER != 'root':
        cmd = ['runuser', '-u', NUTZER, '--'] + cmd
    return subprocess.run(cmd, **k)


def uebertragen(vid, vorher_liste):
    """Code-Dateien der Version nach C kopieren – als hhw, damit root nie in den Ordner von hhw schreibt."""
    with tempfile.TemporaryDirectory() as t:
        os.chmod(t, 0o755)
        neu = t + '/neu.txt'; open(neu, 'w', encoding='utf-8').write('\n'.join(liste(vid)) + '\n'); os.chmod(neu, 0o644)
        alt = '-'
        if vorher_liste:
            alt = t + '/alt.txt'; open(alt, 'w', encoding='utf-8').write('\n'.join(vorher_liste) + '\n'); os.chmod(alt, 0o644)
        r = als_nutzer([sys.executable, '-c', UEBERTRAGEN, f'{VERS}/{vid}', C, alt, neu], capture_output=True, text=True, timeout=600)
        if r.returncode:
            raise Abbruch('Dateien nicht übertragen: ' + (r.stderr or r.stdout)[-400:])
        n, w = r.stdout.split()
        log(f'Code übertragen: {n} Dateien, {w} entfernt')


def pakete(vid, vorher):
    def h(v):
        try:
            return hashlib.sha256(open(f'{VERS}/{v}/requirements.txt', 'rb').read()).hexdigest()
        except OSError:
            return ''
    if vorher and h(vid) == h(vorher):
        return
    if TEST:
        log('Python-Pakete: (Test, übersprungen)'); return
    log('Python-Pakete werden aktualisiert …')
    r = als_nutzer(['env', f'HOME={B}', 'UV_NO_CONFIG=1', f'UV_CACHE_DIR={B}/.cache/uv', f'UV_PYTHON_INSTALL_DIR={B}/python',
                    f'{B}/uvenv/bin/uv', 'pip', 'install', '-q', '--python', f'{B}/venv/bin/python', '-r', f'{C}/requirements.txt'],
                   capture_output=True, text=True, timeout=1800)
    if r.returncode:
        raise Abbruch('Python-Pakete fehlgeschlagen: ' + r.stderr[-400:])


def dienste(vid):
    if TEST and not os.environ.get('HHW_TEST_DIENSTE'):
        log('Dienste: (Test, übersprungen)'); return
    r = subprocess.run(['bash', f'{VERS}/{vid}/server/dienste.sh'], capture_output=True, text=True, timeout=300)
    for z in (r.stdout + r.stderr).strip().splitlines()[-6:]:
        log('  ' + z)
    if r.returncode:
        raise Abbruch('Einrichtung der Dienste meldete einen Fehler')


def selbst(vid):
    """Installierer aus der geprüften Version übernehmen (Datei gehört root)."""
    if TEST:
        return
    os.makedirs(LIB, mode=0o755, exist_ok=True)
    shutil.copyfile(f'{VERS}/{vid}/server/update/installieren.py', LIB + '/.installieren.neu')
    os.chmod(LIB + '/.installieren.neu', 0o755)
    os.replace(LIB + '/.installieren.neu', LIB + '/installieren.py')


def pruefen(vid):
    r = als_nutzer([sys.executable, '-m', 'compileall', '-q', f'{C}/scripts', f'{C}/server'], capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise Abbruch('Python-Dateien fehlerhaft: ' + (r.stdout + r.stderr)[-400:])
    if TEST:
        return
    subprocess.run(['systemctl', 'restart', 'hhw-update-web.service'], timeout=60)
    for _ in range(30):
        time.sleep(1)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(WEB_URL, timeout=3) as a:
                if a.status < 500:
                    log('Update-Seite antwortet'); return
        except urllib.error.HTTPError as e:
            if e.code < 500:
                log('Update-Seite antwortet'); return
        except Exception:  # noqa: BLE001
            pass
    raise Abbruch('Update-Seite startet mit der neuen Version nicht')


def umstellen(vid, art, vorher_liste=None):
    s = stand(); alt = s.get('aktuell')
    if alt and not os.path.isdir(f'{VERS}/{alt}'):
        alt = None
    if vorher_liste is None and alt:
        vorher_liste = liste(alt)
    meta = lies_json(f'{VERS}/{vid}/.version.json')
    if alt == vid:
        log('Läuft bereits mit dieser Version.'); return 'ok'
    log(f'Umstellen auf Version {meta.get("version")} ({art})')
    try:
        uebertragen(vid, vorher_liste)
        pakete(vid, alt)
        dienste(vid)
        pruefen(vid)
        selbst(vid)
    except Exception as e:  # noqa: BLE001
        log('FEHLER:', e)
        if alt:
            log(f'Vorige Version {lies_json(f"{VERS}/{alt}/.version.json").get("version")} wird wiederhergestellt …')
            try:
                uebertragen(alt, liste(vid))
                pakete(alt, vid)
                dienste(alt)
                pruefen(alt)
                log('Vorige Version läuft wieder.')
            except Exception as e2:  # noqa: BLE001
                log('FEHLER auch beim Wiederherstellen:', e2)
        verlauf_neu(art=art, version=meta.get('version'), id=vid, vorher=alt, ergebnis='fehler', text=str(e)[:300])
        stand_setzen(ok=False, text=f'Version {meta.get("version")} nicht installiert: {e}'[:400])
        return 'fehler'
    vers = [v for v in s.get('versionen', []) if v.get('id') not in (vid,)]
    vers.insert(0, dict(id=vid, version=meta.get('version'), zeit=meta.get('zeit'), neues=meta.get('neues', '')[:2000]))
    stand_setzen(aktuell=vid, version=meta.get('version'), neues=meta.get('neues', ''), versionen=vers, ok=True,
                 text=f'Version {meta.get("version")} läuft ({"zurückgestellt" if art == "zurueck" else "installiert"}).')
    verlauf_neu(art=art, version=meta.get('version'), id=vid, vorher=alt, ergebnis='ok', text='')
    aufraeumen(vid)
    log(f'Fertig: Version {meta.get("version")} läuft. Der nächste Lauf (≤ 5 min) rechnet damit.')
    return 'ok'


def aufraeumen(aktuell):
    s = stand()
    behalten = [aktuell] + [v['id'] for v in s.get('versionen', []) if v['id'] != aktuell][:BEHALTEN]
    stand_setzen(versionen=[v for v in s.get('versionen', []) if v['id'] in behalten])
    for d in os.listdir(VERS):
        if d not in behalten and (ID_RE.fullmatch(d) or d.startswith('.neu-')):
            shutil.rmtree(f'{VERS}/{d}', ignore_errors=True)


# ---------- Auftrag der Update-Seite ----------
def auftrag():
    try:
        roh = lies_eingang('auftrag.json', 4000)
    except FileNotFoundError:
        return
    finally:
        try:
            os.remove(EIN + '/auftrag.json')
        except FileNotFoundError:
            pass
    stand_setzen(laeuft=True)
    art = ziel = '?'
    try:
        a = json.loads(roh)
        art, mac = a.get('art'), a.get('mac')
        if art not in ('installieren', 'zurueck'):
            raise Abbruch('Unbekannter Auftrag')
        if fehlversuche() >= FEHL_MAX:
            raise Abbruch('Zu viele falsche Passwörter – bitte 15 Minuten warten.')
        if art == 'installieren':
            b = lies_eingang('paket.zip', MAX_ZIP)
            ziel = hashlib.sha256(b).hexdigest()
        else:
            ziel = str(a.get('id', ''))
            if not ID_RE.fullmatch(ziel) or not os.path.isdir(f'{VERS}/{ziel}'):
                raise Abbruch('Diese Version liegt nicht mehr vor')
        if not signatur_ok(art, ziel, mac):
            fehlversuche(neu=True)
            raise Abbruch('Update-Passwort falsch – nichts geändert.')
        neue_nonce()                                   # Signatur gilt nur einmal
        if art == 'installieren':
            vid = entpacken(b)
            try:
                os.remove(EIN + '/paket.zip')
            except FileNotFoundError:
                pass
        else:
            vid = ziel
        umstellen(vid, art)
    except Abbruch as e:
        log('Abgebrochen:', e)
        stand_setzen(ok=False, text=str(e)[:400])
        verlauf_neu(art=art if art in ('installieren', 'zurueck') else 'auftrag', version='', id='', vorher=stand().get('aktuell'),
                    ergebnis='abgelehnt', text=str(e)[:300])
    except Exception as e:  # noqa: BLE001
        log('Fehler:', e)
        stand_setzen(ok=False, text=f'Fehler: {e}'[:400])
    finally:
        neue_nonce()
        stand_setzen(laeuft=False)
        schreibe(VAR + '/letztes.log', '\n'.join(_log[-200:]) + '\n')


def main():
    os.makedirs(VAR, mode=0o755, exist_ok=True)
    a = sys.argv[1:]
    if a[:1] == ['--stand']:
        s = stand(); print(json.dumps({k: s.get(k) for k in ('aktuell', 'version', 'ok', 'text', 'laeuft')}, ensure_ascii=False, indent=1))
        print('Versionen:', ', '.join(v['id'] for v in s.get('versionen', []))); return
    if os.geteuid() != 0 and not TEST:
        sys.exit('Nur als root.')
    if a[:1] == ['--passwort']:
        return passwort_festlegen()
    with open(VAR + '/.sperre', 'w') as sp:
        fcntl.flock(sp, fcntl.LOCK_EX)
        if a[:1] == ['--zip'] and len(a) >= 2:
            vorher = None
            if '--vorher-liste' in a:
                vorher = [l.strip() for l in open(a[a.index('--vorher-liste') + 1], encoding='utf-8') if l.strip()]
            with open(a[1], 'rb') as f:
                b = f.read(MAX_ZIP + 1)
            try:
                vid = entpacken(b)
                erg = umstellen(vid, 'installieren', vorher)
            except Abbruch as e:
                log('Abgebrochen:', e); erg = 'abgelehnt'
            schreibe(VAR + '/letztes.log', '\n'.join(_log[-200:]) + '\n')
            sys.exit(0 if erg == 'ok' else 1)
        if a[:1] == ['--zurueck'] and len(a) >= 2:
            if not ID_RE.fullmatch(a[1]) or not os.path.isdir(f'{VERS}/{a[1]}'):
                sys.exit('Diese Version liegt nicht vor.')
            sys.exit(0 if umstellen(a[1], 'zurueck') == 'ok' else 1)
        auftrag()


if __name__ == '__main__':
    main()
