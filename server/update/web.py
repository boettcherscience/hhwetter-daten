#!/usr/bin/env python3
"""Update-Seite (update.boettcher.science): Updates der Wetterkarte als ZIP hochladen, ansehen, mit dem Update-Passwort
installieren oder zu einer früheren Version zurückgehen (ohne GitHub; das Update-Passwort prüft der Installierer als root),
dazu die Updates von KlimaFeed und Mitglieder-App (das Admin-Passwort prüft der KlimaFeed selbst)
des Aufnahme-Agenten, der Kongressplattform und der Startseite (das Update-Passwort prüft deren Installierer als root).
Läuft als Benutzer hhw nur auf 127.0.0.1; Caddy davor sorgt für HTTPS. Anmeldung über ein Formular auf der Seite
(Passwort-Hash PBKDF2 in /srv/hhwetter/update/zugang.json, Sitzungs-Cookie 12 h, Sperre nach Fehlversuchen).
Die Seite führt nichts selbst aus: sie legt nur Paket und Auftrag ab, die der Installierer (root) prüft und erledigt."""
import hashlib, hmac, html, io, json, os, re, secrets, time, urllib.parse, urllib.request, zipfile, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import kopfleiste
import projekte

B = '/srv/hhwetter'; C = B + '/code'; U = B + '/update'
KLIMAFEED = 'https://feed.boettcher.science/admin/update?hier=1'          # Ersatzweg, falls der Feed hier nicht antwortet
KLIMAFEED_INTERN = 'http://127.0.0.1:8090/intern/update'                  # nur auf diesem Server erreichbar
PORT = 8790
ZUGANG = U + '/zugang.json'
SITZUNG_S = 12 * 3600
SITZ_DATEI = U + '/sitzungen.json'
_sitz = {}          # SHA-256(Token) -> Ablaufzeit (auf Platte, damit ein Neustart nicht abmeldet)


def _sitz_laden():
    try:
        d = json.load(open(SITZ_DATEI))
        jetzt = time.time()
        _sitz.update({k: v for k, v in d.items() if v > jetzt})
    except Exception:  # noqa: BLE001
        pass


def _sitz_speichern():
    try:
        tmp = SITZ_DATEI + '.neu'
        with open(tmp, 'w') as f:
            json.dump(_sitz, f)
        os.chmod(tmp, 0o600); os.replace(tmp, SITZ_DATEI)
    except Exception:  # noqa: BLE001
        pass


def _h(tok):
    return hashlib.sha256(tok.encode()).hexdigest()
_fehl = {}          # IP -> [Zeitpunkte von Fehlversuchen]


def pruefe_zugang(pw):
    try:
        z = json.load(open(ZUGANG))
    except Exception:  # noqa: BLE001
        return False
    h = hashlib.pbkdf2_hmac('sha256', pw.encode('utf-8'), bytes.fromhex(z['salz']), int(z['runden'])).hex()
    return hmac.compare_digest(h, z['hash'])


def lies(p, n=4000):
    try:
        return open(p, encoding='utf-8', errors='replace').read()[-n:]
    except FileNotFoundError:
        return ''


def klimafeed(felder=None):
    """Stand der KlimaFeed-Updates; mit felder wird ein Auftrag weitergereicht. Das Admin-Passwort prüft der KlimaFeed selbst, hier wird es nicht gespeichert."""
    daten = urllib.parse.urlencode(felder).encode() if felder else None
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(urllib.request.Request(KLIMAFEED_INTERN, data=daten), timeout=20) as a:
            d = json.loads(a.read(200_000))
            return d if isinstance(d, dict) and 'version' in d else None
    except Exception:  # noqa: BLE001
        return None


def klimafeed_abschnitt():
    e = html.escape; k = klimafeed()
    t = ['<section id="klimafeed"><h2>KlimaFeed und Mitglieder-App</h2>']
    if not k:
        return t[0] + (f'<p>Der KlimaFeed antwortet hier gerade nicht. Beim Installieren ist das für etwa eine Minute normal.</p>'
                       f'<p><a class="knopf grau" href="{KLIMAFEED}" target="_blank" rel="noopener">Update-Seite des KlimaFeed öffnen ↗</a></p></section>')
    d, x = k.get('d'), k.get('e')
    t.append(f'<p>Läuft mit <code>Version {e(str(k["version"]))}</code></p>')
    if k.get('laeuft'):
        t.append('<p><b>Das Update wird gerade installiert.</b> <span class="hinweis">Die Seite lädt sich von selbst neu.</span></p><meta http-equiv="refresh" content="10;url=/">')
    elif d:
        t.append(f'<p><b>Version {e(d["version"])} ist bereit, aber noch nicht installiert:</b></p><p style="white-space:pre-line">{e(d["neues"])}</p>'
                 f'<form method="post" action="/klimafeed" class="kf"><input type="hidden" name="pruef" value="{e(d["pruef"])}">'
                 '<label>Admin-Passwort des KlimaFeed<br><input type="password" name="passwort" autocomplete="off" required></label>'
                 '<button class="knopf">Jetzt installieren</button></form>'
                 '<form method="post" action="/klimafeed" style="margin-top:10px"><input type="hidden" name="weg" value="1"><button class="knopf grau">Nicht installieren</button></form>'
                 '<p class="hinweis">Vorher wird die jetzige Version gesichert. Klappt etwas nicht, kommt sie von selbst zurück.</p>')
    else:
        if x:
            zeit = time.strftime('%d.%m.%Y, %H:%M Uhr', time.localtime(x.get('zeit', 0)))
            t.append(f'<p class="{"ok" if x.get("ok") else "fehler"}">{e(str(x.get("text", "")))}</p><p class="hinweis">{zeit}</p>')
        t.append('<p>Kein Update bereit. Du musst hier nichts tun.</p>')
        if k.get('weg'):
            t.append('<form method="post" action="/klimafeed"><input type="hidden" name="zurueck" value="1"><button class="knopf grau">Beiseitegelegtes Update wieder anzeigen</button></form>')
    return '\n'.join(t) + '</section>'


AUF = U + '/aufnahme'                        # hier legt die Seite Paket und Auftrag für den Aufnahme-Agenten ab
AUF_STAND = '/var/lib/aufnahme-update'       # gehört root, hier nur lesbar
AUF_DATEI = re.compile(r'aufnahme/(VERSION|NEUES\.txt|LIESMICH\.md|logo\.png|(?:kern|post|clubdesk|arbeiter|web)\.py)')
AUF_MAX = 5_000_000


def aufnahme_json(name):
    try:
        d = json.load(open(f'{AUF_STAND}/{name}', encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def aufnahme_paket(b):
    """Version und Neuerungen eines Pakets; der Installierer prüft dieselben Regeln als root noch einmal."""
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        i = [x for x in z.infolist() if not x.is_dir()]
        if not i or any(not AUF_DATEI.fullmatch(x.filename) for x in i) or sum(x.file_size for x in i) > AUF_MAX:
            raise ValueError
        neu = z.read('aufnahme/NEUES.txt').decode() if 'aufnahme/NEUES.txt' in z.namelist() else ''
        return dict(version=z.read('aufnahme/VERSION').decode().strip()[:40], neues=neu.strip()[:4000], pruef=hashlib.sha256(b).hexdigest())


def aufnahme_bereit():
    try:
        with open(AUF + '/paket.zip', 'rb') as f:
            return aufnahme_paket(f.read(AUF_MAX + 1))
    except Exception:  # noqa: BLE001
        return None


def aufnahme_ablegen(name, b):
    with open(f'{AUF}/.{name}', 'wb') as f:
        f.write(b)
    os.replace(f'{AUF}/.{name}', f'{AUF}/{name}')


def aufnahme_tun(d):
    """Paket hochladen, verwerfen oder mit dem Update-Passwort bestätigen. Ob das Passwort stimmt, entscheidet nur der Installierer (root)."""
    if not os.path.isdir(AUF):
        return 'Der Aufnahme-Agent ist auf diesem Server noch nicht für Updates eingerichtet.'
    if os.path.exists(AUF + '/auftrag.json') or aufnahme_json('stand.json').get('laeuft'):
        return 'Der Aufnahme-Agent wird gerade aktualisiert.'
    if d.get('weg'):
        try:
            os.remove(AUF + '/paket.zip')
        except FileNotFoundError:
            pass
        return 'Das Update ist verworfen.'
    if isinstance(d.get('datei'), bytes):
        try:
            p = aufnahme_paket(d['datei'])
        except Exception:  # noqa: BLE001
            return 'Die Datei ist kein Update für den Aufnahme-Agenten. Gebraucht wird Aufnahme-Update.zip.'
        aufnahme_ablegen('paket.zip', d['datei'])
        return f"Version {p['version']} ist bereit. Bitte ansehen und bestätigen."
    p, s = aufnahme_bereit(), aufnahme_json('salz.json')
    if not p or p['pruef'] != d.get('pruef') or not s:
        return 'Das Update hat sich geändert. Bitte noch einmal ansehen.'
    k = hashlib.pbkdf2_hmac('sha256', str(d.get('passwort', '')).encode(), bytes.fromhex(s['salz']), int(s['runden']))
    aufnahme_ablegen('auftrag.json', json.dumps(dict(mac=hmac.new(k, bytes.fromhex(p['pruef']), 'sha256').hexdigest())).encode())
    return 'Das Passwort wird geprüft und das Update installiert.'


def aufnahme_abschnitt():
    e = html.escape; s = aufnahme_json('stand.json')
    t = ['<section id="aufnahme"><h2>Aufnahme-Agent (aufnahme.boettcher.science)</h2>']
    if not s or not os.path.isdir(AUF):
        return t[0] + '<p class="hinweis">Auf diesem Server noch nicht für Updates eingerichtet.</p></section>'
    t.append(f'<p>Läuft mit <b>Version {e(str(s.get("version")))}</b></p>')
    if os.path.exists(AUF + '/auftrag.json') or s.get('laeuft'):
        t.append('<p class="meldung">Das Update wird gerade geprüft und installiert … <span class="hinweis">Die Seite lädt sich selbst neu.</span></p><meta http-equiv="refresh" content="8;url=/">')
        return '\n'.join(t) + '</section>'
    if s.get('text') and not (s.get('ok') and aufnahme_bereit()):
        t.append(f'<p class="{"ok" if s.get("ok") else "fehler"}">{e(str(s["text"]))} <span class="hinweis">{time.strftime("%d.%m.%Y, %H:%M Uhr", time.localtime(s.get("zeit", 0)))}</span></p>')
    p = aufnahme_bereit()
    if p:
        t.append(f'<p><b>Version {e(p["version"])} ist bereit, aber noch nicht installiert:</b></p><p style="white-space:pre-line">{e(p["neues"])}</p>'
                 f'<form method="post" action="/aufnahme" class="kf"><input type="hidden" name="pruef" value="{e(p["pruef"])}">'
                 '<label>Update-Passwort des Aufnahme-Agenten<br><input type="password" name="passwort" autocomplete="off" required></label>'
                 '<button class="knopf">Jetzt installieren</button></form>'
                 '<form method="post" action="/aufnahme" style="margin-top:10px"><input type="hidden" name="weg" value="1"><button class="knopf grau">Nicht installieren</button></form>'
                 '<p class="hinweis">Ein laufender Eintrag in ClubDesk wird abgewartet. Startet die neue Version nicht, kommt die jetzige von selbst zurück.</p>')
    else:
        t.append('<form id="auf-hoch" class="kf"><label>Update-Datei (Aufnahme-Update.zip)<br><input type="file" accept=".zip,application/zip" required style="margin-top:6px"></label>'
                 '<button class="knopf">Hochladen und ansehen</button></form>')
    return '\n'.join(t) + '</section>'


KARTE = U + '/karte'                         # hier legt die Seite Paket und Auftrag für die Wetterkarte ab
KARTE_VAR = '/var/lib/hhwetter-update'       # gehört root, hier nur lesbar (Stand, Verlauf, Salz)
KARTE_VERS = B + '/versionen'                # geprüfte Versionen (gehört root, hier nur lesbar)
KARTE_MAX = 30_000_000
_karte_cache = {}


def karte_json(name):
    try:
        d = json.load(open(f'{KARTE_VAR}/{name}', encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def karte_verlauf():
    try:
        return [json.loads(z) for z in open(KARTE_VAR + '/verlauf.jsonl', encoding='utf-8') if z.strip()]
    except Exception:  # noqa: BLE001
        return []


def karte_paket(b):
    """Version, Neuerungen und geänderte Dateien eines Pakets (Vorprüfung; der Installierer prüft als root noch einmal streng)."""
    pruef = hashlib.sha256(b).hexdigest()
    if pruef in _karte_cache:
        return _karte_cache[pruef]
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        n = z.namelist()
        if 'wetterkarte/VERSION' not in n or 'wetterkarte/scripts/build.py' not in n:
            raise ValueError
        version = z.read('wetterkarte/VERSION').decode('utf-8', 'replace').strip()[:20]
        neues = z.read('wetterkarte/NEUES.txt').decode('utf-8', 'replace').strip()[:6000] if 'wetterkarte/NEUES.txt' in n else ''
        alt = f"{KARTE_VERS}/{karte_json('stand.json').get('aktuell', '')}"
        neu_, geaendert = set(), []
        for i in z.infolist():
            if i.is_dir():
                continue
            r = i.filename[len('wetterkarte/'):]
            neu_.add(r)
            try:
                with open(f'{alt}/{r}', 'rb') as f:
                    if zlib.crc32(f.read()) & 0xffffffff == i.CRC:
                        continue
                geaendert.append('geändert  ' + r)
            except OSError:
                geaendert.append('neu       ' + r)
        if os.path.isdir(alt):
            for w, ds, fs in os.walk(alt):
                for f_ in fs:
                    r = os.path.relpath(os.path.join(w, f_), alt)
                    if r != '.version.json' and r not in neu_:
                        geaendert.append('entfällt  ' + r)
    d = dict(version=version, neues=neues, pruef=pruef, dateien=len(neu_), geaendert=sorted(geaendert))
    _karte_cache.clear(); _karte_cache[pruef] = d
    return d


def karte_bereit():
    try:
        with open(KARTE + '/paket.zip', 'rb') as f:
            return karte_paket(f.read(KARTE_MAX + 1))
    except Exception:  # noqa: BLE001
        return None


def karte_ablegen(name, b):
    with open(f'{KARTE}/.{name}', 'wb') as f:
        f.write(b)
    os.replace(f'{KARTE}/.{name}', f'{KARTE}/{name}')


def karte_laeuft():
    return os.path.exists(KARTE + '/auftrag.json') or karte_json('stand.json').get('laeuft')


def karte_tun(d):
    """Paket hochladen, verwerfen, installieren oder zurückgehen. Ob das Update-Passwort stimmt, entscheidet nur der Installierer (root)."""
    s = karte_json('stand.json'); salz = karte_json('salz.json')
    if not os.path.isdir(KARTE) or not salz:
        return 'Die Wetterkarte ist auf diesem Server noch nicht für ZIP-Updates eingerichtet.'
    if karte_laeuft():
        return 'Die Wetterkarte wird gerade aktualisiert.'
    if d.get('weg'):
        try:
            os.remove(KARTE + '/paket.zip')
        except FileNotFoundError:
            pass
        return 'Das Update ist verworfen.'
    if isinstance(d.get('datei'), bytes):
        try:
            p = karte_paket(d['datei'])
        except Exception:  # noqa: BLE001
            return 'Die Datei ist kein Update der Wetterkarte. Gebraucht wird Wetterkarte-Update-x.y.zip.'
        karte_ablegen('paket.zip', d['datei'])
        return f"Version {p['version']} ist bereit. Bitte ansehen und mit dem Update-Passwort installieren."
    if d.get('art') == 'installieren':
        p = karte_bereit()
        if not p or p['pruef'] != d.get('pruef'):
            return 'Das Update hat sich geändert. Bitte noch einmal ansehen.'
        ziel = p['pruef']
    elif d.get('art') == 'zurueck':
        ziel = str(d.get('id', ''))
        if ziel not in [v.get('id') for v in s.get('versionen', [])] or ziel == s.get('aktuell'):
            return 'Diese Version liegt nicht mehr vor.'
    else:
        return 'Unbekannter Auftrag.'
    k = hashlib.pbkdf2_hmac('sha256', str(d.get('passwort', '')).encode(), bytes.fromhex(salz['salz']), int(salz['runden']))
    mac = hmac.new(k, f"{d['art']}|{ziel}|{s.get('nonce', '')}".encode(), 'sha256').hexdigest()
    karte_ablegen('auftrag.json', json.dumps(dict(art=d['art'], id=ziel if d['art'] == 'zurueck' else '', mac=mac)).encode())
    return 'Das Update-Passwort wird geprüft und der Auftrag ausgeführt.'


def karte_abschnitt():
    e = html.escape; s = karte_json('stand.json')
    t = [f'<section id="karte"><h2>Wetterkarte (karte.boettcher.science)</h2>']
    if not s.get('aktuell') or not os.path.isdir(KARTE):
        return t[0] + '<p class="hinweis">Auf diesem Server noch nicht für ZIP-Updates eingerichtet.</p></section>'
    t.append(f'<p>Läuft mit <b>Version {e(str(s.get("version")))}</b><br><span class="hinweis">{e(karte_stand())}</span></p>')
    if s.get('neues'):
        t.append('<details><summary class="hinweis">Neuerungen dieser Version</summary><pre>' + e(s['neues']) + '</pre></details>')
    if karte_laeuft():
        t.append('<p class="meldung">Das Update wird gerade geprüft und installiert … <span class="hinweis">Die Seite lädt sich selbst neu.</span></p>'
                 '<meta http-equiv="refresh" content="8;url=/">')
        return '\n'.join(t) + '</section>'
    p = karte_bereit()
    if s.get('text') and not (s.get('ok') and p):
        t.append(f'<p class="{"ok" if s.get("ok") else "fehler"}">{e(str(s["text"]))} '
                 f'<span class="hinweis">{time.strftime("%d.%m.%Y, %H:%M Uhr", time.localtime(s.get("zeit", 0)))}</span></p>')
    if p:
        t.append(f'<h2 style="margin-top:16px">Bereit: Version {e(p["version"])}</h2>')
        if p['neues']:
            t.append('<pre>' + e(p['neues']) + '</pre>')
        t.append(f'<details><summary class="hinweis">{len(p["geaendert"])} geänderte Dateien (von {p["dateien"]})</summary><pre>'
                 + e('\n'.join(p['geaendert'][:400])) + '</pre></details>')
        t.append(f'<form method="post" action="/karte" class="kf"><input type="hidden" name="art" value="installieren">'
                 f'<input type="hidden" name="pruef" value="{e(p["pruef"])}">'
                 '<label>Update-Passwort der Wetterkarte<br><input type="password" name="passwort" autocomplete="off" required></label>'
                 f'<button class="knopf">Version {e(p["version"])} installieren</button></form>'
                 '<form method="post" action="/karte" style="margin-top:10px"><input type="hidden" name="weg" value="1">'
                 '<button class="knopf grau">Nicht installieren, verwerfen</button></form>')
    else:
        t.append('<form id="karte-hoch" class="kf"><label>Update-Datei (Wetterkarte-Update-x.y.zip)<br>'
                 '<input type="file" accept=".zip,application/zip" required style="margin-top:4px"></label>'
                 '<button class="knopf">Hochladen und ansehen</button></form>')
    frueher = [v for v in s.get('versionen', []) if v.get('id') != s.get('aktuell')]

    def zurueck_form(liste, knopf):
        return ('<form method="post" action="/karte" class="kf"><input type="hidden" name="art" value="zurueck"><label>Version<br><select name="id">'
                + ''.join(f'<option value="{e(v["id"])}">Version {e(str(v.get("version")))} (installiert {e(str(v.get("zeit", "")))})</option>' for v in liste)
                + '</select></label><label>Update-Passwort der Wetterkarte<br><input type="password" name="passwort" autocomplete="off" required></label>'
                f'<button class="knopf grau">{knopf}</button></form>')
    if frueher:
        t.append('<details class="klapp"><summary>Update rückgängig machen</summary><div>'
                 f'<p>Zurück zur Version davor: <b>Version {e(str(frueher[0].get("version")))}</b>.</p>' + zurueck_form(frueher[:1], 'Update rückgängig machen')
                 + '</div></details>')
        t.append('<details class="klapp"><summary>Zu älteren Versionen</summary><div>' + zurueck_form(frueher, 'Zu dieser Version zurück') + '</div></details>')
    else:
        t.append('<details class="klapp"><summary>Update rückgängig machen</summary><div><p class="hinweis">Noch keine frühere Version vorhanden.</p></div></details>')
    v = karte_verlauf()
    if v:
        art = {'installieren': 'Installieren', 'zurueck': 'Zurück'}
        t.append('<h2 style="margin-top:16px">Verlauf</h2><table><tr><th>Zeit</th><th>Art</th><th>Version</th><th>Ergebnis</th></tr>')
        for x in reversed(v[-12:]):
            k = 'ok' if x.get('ergebnis') == 'ok' else 'fehler'
            t.append(f"<tr><td>{e(str(x.get('zeit')))}</td><td>{e(art.get(x.get('art'), str(x.get('art'))))}</td>"
                     f"<td><b>{e(str(x.get('version') or ''))}</b> <span class='hinweis'>{e(str(x.get('text', '')))}</span></td>"
                     f"<td class='{k}'>{e(str(x.get('ergebnis')))}</td></tr>")
        t.append('</table>')
    lg = lies(KARTE_VAR + '/letztes.log')
    if lg:
        t.append('<details><summary class="hinweis">Protokoll des letzten Auftrags</summary><pre>' + e(lg) + '</pre></details>')
    return '\n'.join(t) + '</section>'


def karte_stand():
    try:
        m = json.load(open(B + '/www/aktuell/meta.json'))
        import datetime as _dt
        from zoneinfo import ZoneInfo
        o = lambda s: _dt.datetime.fromisoformat(s).astimezone(ZoneInfo('Europe/Berlin')).strftime('%d.%m. %H:%M')  # noqa: E731
        return f"Karte berechnet {o(m['erstellt'])} Uhr · Radar {o(m['radarzeit'])[-5:]} Uhr"
    except Exception:  # noqa: BLE001
        return 'Kartenstand nicht lesbar'


KOPF = '<header><img src="/logo.png" alt="DKG Deutsche KlimaGesellschaft" width="908" height="151"><h1>Updateseite</h1>'
CSS = """body{font:15px/1.5 system-ui,sans-serif;margin:0;min-height:100vh;background:#40C9C2;color:#0F304E}
header{display:flex;flex-wrap:wrap;align-items:center;gap:12px 28px;padding:20px 24px}header img{display:block;width:min(340px,100%);height:auto}header h1{margin:0;font-size:30px;line-height:1.2}header a{margin-left:auto;color:#0F304E;font-weight:600}
main>.hinweis{color:#0F304E}@media(max-width:600px){header{padding:16px}header img{width:min(280px,100%)}header h1{font-size:25px}}
main{max-width:980px;margin:0 auto;padding:18px}section{background:#fff;border-radius:10px;box-shadow:0 2px 10px rgba(15,48,78,.08);padding:16px 18px;margin-bottom:16px}
h2{margin:0 0 10px;font-size:17px}table{border-collapse:collapse;width:100%}td,th{padding:6px 8px;border-bottom:1px solid #e3eaf2;text-align:left;vertical-align:top;font-size:14px}
code{background:#eef3f8;padding:1px 5px;border-radius:4px}.knopf{font:600 14px system-ui;border:0;border-radius:7px;padding:8px 14px;cursor:pointer;background:#90C034;color:#0F304E}
.knopf.grau{background:#B7D3EF}.ok{color:#2e7d32;font-weight:600}.fehler{color:#c62828;font-weight:600}pre{background:#0F304E;color:#e8f0f8;padding:10px;border-radius:8px;white-space:pre-wrap;font-size:12.5px;max-height:260px;overflow:auto}
.kf{display:grid;gap:10px;max-width:340px}.kf input[type=password]{font:16px system-ui;padding:9px;border:1px solid #8fa5b9;border-radius:7px;width:100%;box-sizing:border-box;margin-top:4px}
.hinweis{color:#4a6a86;font-size:13px}a{color:#1f5fa8}.meldung{color:#2e7d32;font-weight:600}
.punkt{display:inline-block;width:14px;height:14px;border-radius:50%;margin-right:9px;vertical-align:-1px;box-shadow:0 0 0 2px rgba(15,48,78,.12)}
.punkt.gruen{background:#2ea44f}.punkt.gelb{background:#f2c200}.punkt.grau{background:#aab6c2}
details.klapp{margin-top:12px;border-top:1px solid #e3eaf2;padding-top:8px}details.klapp>summary{cursor:pointer;font-weight:600;font-size:14px}
details.klapp>div{padding:8px 0 2px}.kf select{font:15px system-ui;padding:8px;margin-top:4px;width:100%}
section.ablauf ol{margin:6px 0 4px 18px;padding:0}section.ablauf li{margin:4px 0}"""


ABLAUF = """<section class="ablauf"><details><summary><b>So läuft ein Update</b> <span class="hinweis">(für alle, die etwas ändern wollen)</span></summary>
<ol><li><b>Änderung beauftragen:</b> im Chat mit Claude beschreiben, was sich ändern soll, und dazuschreiben, welches Projekt gemeint ist
(Wetterkarte, KlimaFeed, Aufnahme-Agent, Kongressplattform oder Startseite).</li>
<li><b>Paket bekommen:</b> Claude baut ein Update-Paket, zum Beispiel <code>Wetterkarte-Update-1.8.zip</code>. Herunterladen, nicht entpacken.</li>
<li><b>Hier anmelden</b> und im Abschnitt des Projekts auf „Hochladen und ansehen“ gehen. Der Name der Datei sagt, wohin sie gehört.
Eine Datei im falschen Abschnitt wird abgelehnt.</li>
<li><b>Prüfen:</b> Version und Neuerungen ansehen. Passt etwas nicht: „verwerfen“.</li>
<li><b>Installieren:</b> mit dem Update-Passwort des Projekts bestätigen (nicht das Anmeldepasswort dieser Seite). Der Server prüft das Passwort selbst.</li>
<li><b>Fertig:</b> Der Punkt vor der Überschrift wird grün. Bei einem Fehler holt der Server die vorige Version von selbst zurück.</li>
<li><b>Nicht zufrieden?</b> Unter „Update rückgängig machen“ zur Version davor, unter „Zu älteren Versionen“ weiter zurück.</li></ol>
<p class="hinweis">Punkt vor der Überschrift: <span class="punkt gruen"></span>aktuell, nichts zu tun · <span class="punkt gelb"></span>ein Update wartet
oder wird gerade installiert · <span class="punkt grau"></span>nicht erreichbar oder noch nicht eingerichtet.</p></details></section>"""


def zustand(stand, wartet):
    return 'gelb' if wartet else 'gruen' if stand else 'grau'


def ohne_zurueck(titel):
    e = html.escape
    txt = (f'<p class="hinweis">Für „{e(titel)}“ gibt es das Zurück per Klick noch nicht. Scheitert ein Update, holt der Server die vorige '
           'Version schon jetzt von selbst zurück.</p>')
    return (f'<details class="klapp"><summary>Update rückgängig machen</summary><div>{txt}</div></details>'
            f'<details class="klapp"><summary>Zu älteren Versionen</summary><div>{txt}</div></details>')


def mit_punkt(abschnitt, farbe, anhang=''):
    titel = {'gruen': 'aktuell', 'gelb': 'Update wartet', 'grau': 'nicht erreichbar oder nicht eingerichtet'}[farbe]
    abschnitt = abschnitt.replace('<h2>', f'<h2><span class="punkt {farbe}" title="{titel}"></span>', 1)
    i = abschnitt.rfind('</section>')
    return abschnitt[:i] + anhang + abschnitt[i:] if anhang and i >= 0 else abschnitt


def seite(meldung=''):
    laeuft = karte_laeuft()
    e = html.escape
    leiste, leiste_js = kopfleiste.kopf('https://update.boettcher.science/', 'Updates', '/abmelden')   # Kopfleiste der DKG-Startseite; fehlt sie, bleibt der alte Kopf
    t = [f'<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         f'<title>Updateseite</title><style>{CSS}</style>',
         leiste + ('<header><h1>Updateseite</h1></header><main>' if leiste else KOPF + '<a href="/abmelden">Abmelden</a></header><main>')]
    if meldung:
        t.append(f'<section class="meldung">{e(meldung)}</section>')
    t.append(ABLAUF)
    kf = klimafeed_abschnitt()
    t.append(mit_punkt(kf, 'gelb' if ('ist bereit' in kf or 'gerade installiert' in kf) else 'grau' if 'antwortet hier gerade nicht' in kf else 'gruen',
                       ohne_zurueck('KlimaFeed und Mitglieder-App')))
    t.append(mit_punkt(aufnahme_abschnitt(), zustand(aufnahme_json('stand.json'), aufnahme_bereit() or os.path.exists(AUF + '/auftrag.json')),
                       ohne_zurueck('Aufnahme-Agent')))
    for p_ in projekte.ALLE.values():
        t.append(mit_punkt(p_.abschnitt(), zustand(p_._json('stand.json'), p_._bereit() or p_._laeuft()), ohne_zurueck(p_.titel)))
    t.append(mit_punkt(karte_abschnitt(), zustand(karte_json('stand.json'), karte_bereit() or karte_laeuft())))
    t.append('<p class="hinweis">Updates der Wetterkarte installiert der Server erst nach Prüfung des Update-Passworts; der nächste Lauf '
             '(innerhalb von 5 Minuten) rechnet dann mit der neuen Version.</p></main>'
             '<script>const kh=document.getElementById("karte-hoch");if(kh)kh.addEventListener("submit",async v=>{v.preventDefault();const b=kh.querySelector("button");b.disabled=true;b.textContent="Wird hochgeladen …";'
             'try{const r=await fetch("/karte",{method:"POST",headers:{"Content-Type":"application/zip"},body:kh.querySelector("input").files[0]});location.href=r.url}catch{b.disabled=false;b.textContent="Nicht geklappt, noch einmal"}});'
             'document.querySelectorAll(\'form[action="/karte"]\').forEach(f=>f.addEventListener("submit",()=>setTimeout(()=>document.querySelectorAll(\'form[action="/karte"] button\').forEach(b=>{b.style.display="none"}))));</script>'
             '<script>const ah=document.getElementById("auf-hoch");if(ah)ah.addEventListener("submit",async v=>{v.preventDefault();const b=ah.querySelector("button");b.disabled=true;b.textContent="Wird hochgeladen …";'
             'try{const r=await fetch("/aufnahme",{method:"POST",headers:{"Content-Type":"application/zip"},body:ah.querySelector("input").files[0]});location.href=r.url}catch{b.disabled=false;b.textContent="Nicht geklappt, noch einmal"}});'
             'document.querySelectorAll(\'form[action="/aufnahme"]\').forEach(f=>f.addEventListener("submit",()=>setTimeout(()=>document.querySelectorAll(\'form[action="/aufnahme"] button\').forEach(b=>{b.disabled=true}))));'
             'document.querySelectorAll(\'form[action="/klimafeed"]\').forEach(f=>f.addEventListener("submit",()=>setTimeout(()=>'
             'document.querySelectorAll(\'form[action="/klimafeed"] button\').forEach(b=>{b.disabled=true}))));'
             '</script>' + (f'<script>{leiste_js}</script>' if leiste_js else '') + '</html>')
    return '\n'.join(t)


def anmeldeseite(fehler=''):
    e = html.escape
    return (f'<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Updateseite</title><style>{CSS}form{{display:grid;gap:10px;max-width:320px}}input{{font:15px system-ui;padding:8px;'
            f'border:1px solid #B7D3EF;border-radius:7px}}</style>{KOPF}</header><main><section><h2>Anmelden</h2>'
            + (f'<p class="fehler">{e(fehler)}</p>' if fehler else '') +
            '<form method="post" action="/anmelden">'
            '<label>Passwort<br><input name="passwort" type="password" autocomplete="current-password" required autofocus></label>'
            '<button class="knopf">Anmelden</button></form></section></main></html>')


class H(BaseHTTPRequestHandler):
    def _ip(self):
        return (self.headers.get('X-Forwarded-For') or self.client_address[0]).split(',')[0].strip()

    def _angemeldet(self):
        for teil in (self.headers.get('Cookie') or '').split(';'):
            k, _, v = teil.strip().partition('=')
            if k == 'hhw_sitzung' and _sitz.get(_h(v), 0) > time.time():
                return True
        return False

    def _eigene_herkunft(self):
        herkunft = self.headers.get('Origin') or self.headers.get('Referer') or ''
        return urllib.parse.urlparse(herkunft).netloc == self.headers.get('Host', '')

    def _anmelden(self):
        if not self._eigene_herkunft():
            return self._antwort(403, 'Anfrage nicht von der Update-Seite', 'text/plain; charset=utf-8')
        ip = self._ip(); jetzt = time.time()
        _fehl[ip] = [t for t in _fehl.get(ip, []) if jetzt - t < 900]
        if len(_fehl[ip]) >= 6:
            return self._antwort(429, anmeldeseite('Zu viele Fehlversuche – bitte 15 Minuten warten.'))
        n = min(int(self.headers.get('Content-Length', 0) or 0), 2000)
        f = urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8', 'replace'))
        if not pruefe_zugang(f.get('passwort', [''])[0]):
            _fehl[ip].append(jetzt); time.sleep(1.0)
            return self._antwort(401, anmeldeseite('Passwort falsch.'))
        tok = secrets.token_urlsafe(32); _sitz[_h(tok)] = jetzt + SITZUNG_S
        for k in [k for k, v in _sitz.items() if v < jetzt]:
            _sitz.pop(k, None)
        _sitz_speichern()
        self.send_response(303)
        self.send_header('Set-Cookie', f'hhw_sitzung={tok}; Path=/; Max-Age={SITZUNG_S}; HttpOnly; Secure; SameSite=Strict')
        self.send_header('Location', '/'); self.end_headers()

    def _antwort(self, code, body, typ='text/html; charset=utf-8', extra=None):
        b = body.encode('utf-8')
        self.send_response(code); self.send_header('Content-Type', typ); self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store'); self.send_header('X-Frame-Options', 'DENY')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        pfad = self.path.split('?')[0]
        if pfad == '/abmelden':
            for teil in (self.headers.get('Cookie') or '').split(';'):
                k, _, v = teil.strip().partition('=')
                if k == 'hhw_sitzung':
                    _sitz.pop(_h(v), None); _sitz_speichern()
            self.send_response(303); self.send_header('Set-Cookie', 'hhw_sitzung=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Strict')
            self.send_header('Location', '/'); self.end_headers(); return
        if pfad == '/logo.png':
            try:
                b = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logo.png'), 'rb').read()
            except OSError:
                return self._antwort(404, 'nicht gefunden', 'text/plain; charset=utf-8')
            self.send_response(200); self.send_header('Content-Type', 'image/png'); self.send_header('Content-Length', str(len(b)))
            self.send_header('Cache-Control', 'max-age=86400'); self.end_headers(); self.wfile.write(b); return
        if pfad != '/':
            return self._antwort(404, 'nicht gefunden', 'text/plain; charset=utf-8')
        if not self._angemeldet():
            return self._antwort(200, anmeldeseite())
        m = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('m', [''])[0]
        self._antwort(200, seite(m[:200]))

    def do_POST(self):
        if self.path == '/anmelden':
            return self._anmelden()
        if self.path not in ('/karte', '/klimafeed', '/aufnahme', *projekte.ALLE):
            return self._antwort(404, 'nicht gefunden', 'text/plain; charset=utf-8')
        if not self._angemeldet():
            return self._antwort(401, anmeldeseite('Bitte zuerst anmelden.'))
        host = self.headers.get('Host', '')
        herkunft = self.headers.get('Origin') or self.headers.get('Referer') or ''
        if urllib.parse.urlparse(herkunft).netloc != host:          # nur Klicks von dieser Seite selbst
            return self._antwort(403, 'Anfrage nicht von der Update-Seite', 'text/plain; charset=utf-8')
        n = int(self.headers.get('Content-Length', 0) or 0)
        if self.path == '/karte' and self.headers.get('Content-Type') == 'application/zip':
            if not 0 < n <= KARTE_MAX:
                self.close_connection = True
                return self._redirect('Die Datei ist leer oder größer als 30 MB.')
            return self._redirect(karte_tun(dict(datei=self.rfile.read(n))))
        if self.path == '/aufnahme' and self.headers.get('Content-Type') == 'application/zip':
            if not 0 < n <= AUF_MAX:
                self.close_connection = True
                return self._redirect('Die Datei ist leer oder zu groß.')
            return self._redirect(aufnahme_tun(dict(datei=self.rfile.read(n))))
        if self.path in projekte.ALLE and self.headers.get('Content-Type') == 'application/zip':
            if not 0 < n <= projekte.MAX:
                self.close_connection = True
                return self._redirect('Die Datei ist leer oder zu groß.')
            return self._redirect(projekte.ALLE[self.path].tun(dict(datei=self.rfile.read(n))))
        n = min(n, 2000)
        f = urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8', 'replace'))
        if self.path in projekte.ALLE:
            return self._redirect(projekte.ALLE[self.path].tun({n_: f[n_][0] for n_ in ('pruef', 'passwort', 'weg') if f.get(n_)}))
        if self.path == '/aufnahme':
            return self._redirect(aufnahme_tun({n_: f[n_][0] for n_ in ('pruef', 'passwort', 'weg') if f.get(n_)}))
        if self.path == '/klimafeed':
            k = klimafeed({n_: f[n_][0] for n_ in ('pruef', 'passwort', 'weg', 'zurueck') if f.get(n_)})
            return self._redirect((k.get('meldung') or 'Erledigt.') if k else 'Der KlimaFeed antwortet gerade nicht. Bitte in einer Minute neu laden.')
        if self.path == '/karte':
            return self._redirect(karte_tun({n_: f[n_][0] for n_ in ('art', 'pruef', 'passwort', 'weg', 'id') if f.get(n_)}))

    def _redirect(self, m):
        self.send_response(303); self.send_header('Location', '/?m=' + urllib.parse.quote(m)); self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    _sitz_laden()
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
