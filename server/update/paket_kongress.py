"""Abschnitt „Kongressplattform“ der Update-Seite: Paket hochladen, ansehen, mit dem Update-Passwort bestätigen.
Ob das Passwort stimmt, entscheidet nur der Installierer der Kongressplattform (root, /usr/local/lib/kongress/aktualisieren.py).
Nach dem Vorbild des Aufnahme-Agenten; eigene Datei, damit web.py schlank bleibt."""
import hashlib, hmac, html, io, json, os, re, time, zipfile

EIN = '/srv/hhwetter/update/kongress'        # hier legt die Seite Paket und Auftrag ab
STAND = '/var/lib/kongress-update'           # gehört root, hier nur lesbar
DATEI = re.compile(r'kongress/[\w./-]+')
MAX = 20_000_000


def _json(name):
    try:
        d = json.load(open(f'{STAND}/{name}', encoding='utf-8'))
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _paket(b):
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        i = [x for x in z.infolist() if not x.is_dir()]
        n = [x.filename for x in i]
        if any(not DATEI.fullmatch(x) or '..' in x for x in n) or sum(x.file_size for x in i) > MAX or 'kongress/web.py' not in n:
            raise ValueError
        neu = z.read('kongress/NEUES.txt').decode() if 'kongress/NEUES.txt' in n else ''
        return dict(version=z.read('kongress/VERSION').decode().strip()[:40], neues=neu.strip()[:4000], pruef=hashlib.sha256(b).hexdigest())


def _bereit():
    try:
        with open(EIN + '/paket.zip', 'rb') as f:
            return _paket(f.read(MAX + 1))
    except Exception:  # noqa: BLE001
        return None


def _ablegen(name, b):
    with open(f'{EIN}/.{name}', 'wb') as f:
        f.write(b)
    os.replace(f'{EIN}/.{name}', f'{EIN}/{name}')


def _laeuft():
    return os.path.exists(EIN + '/auftrag.json') or bool(_json('stand.json').get('laeuft'))


def tun(d):
    if not os.path.isdir(EIN):
        return 'Die Kongressplattform ist auf diesem Server noch nicht für Updates eingerichtet.'
    if _laeuft():
        return 'Die Kongressplattform wird gerade aktualisiert.'
    if d.get('weg'):
        try:
            os.remove(EIN + '/paket.zip')
        except FileNotFoundError:
            pass
        return 'Das Update ist verworfen.'
    if isinstance(d.get('datei'), bytes):
        try:
            p = _paket(d['datei'])
        except Exception:  # noqa: BLE001
            return 'Die Datei ist kein Update für die Kongressplattform. Gebraucht wird Kongressplattform.zip.'
        _ablegen('paket.zip', d['datei'])
        return f"Version {p['version']} ist bereit. Bitte ansehen und bestätigen."
    p, s = _bereit(), _json('salz.json')
    if not p or p['pruef'] != d.get('pruef') or not s:
        return 'Das Update hat sich geändert. Bitte noch einmal ansehen.'
    k = hashlib.pbkdf2_hmac('sha256', str(d.get('passwort', '')).encode(), bytes.fromhex(s['salz']), int(s['runden']))
    _ablegen('auftrag.json', json.dumps(dict(mac=hmac.new(k, bytes.fromhex(p['pruef']), 'sha256').hexdigest())).encode())
    return 'Das Passwort wird geprüft und das Update installiert.'


def abschnitt():
    e = html.escape
    s = _json('stand.json')
    t = ['<section id="kongress"><h2>Kongressplattform (kongress.boettcher.science)</h2>']
    if not s or not os.path.isdir(EIN):
        return t[0] + '<p class="hinweis">Auf diesem Server noch nicht für Updates eingerichtet.</p></section>'
    t.append(f'<p>Läuft mit <b>Version {e(str(s.get("version")))}</b></p>')
    if _laeuft():
        t.append('<p class="meldung">Das Update wird gerade geprüft und installiert … <span class="hinweis">Die Seite lädt sich selbst neu.</span></p><meta http-equiv="refresh" content="8;url=/">')
        return '\n'.join(t) + '</section>'
    p = _bereit()
    if s.get('text') and not (s.get('ok') and p):
        t.append(f'<p class="{"ok" if s.get("ok") else "fehler"}">{e(str(s["text"]))} <span class="hinweis">{time.strftime("%d.%m.%Y, %H:%M Uhr", time.localtime(s.get("zeit", 0)))}</span></p>')
    if p:
        t.append(f'<p><b>Version {e(p["version"])} ist bereit, aber noch nicht installiert:</b></p><p style="white-space:pre-line">{e(p["neues"])}</p>'
                 f'<form method="post" action="/kongress" class="kf"><input type="hidden" name="pruef" value="{e(p["pruef"])}">'
                 '<label>Update-Passwort der Kongressplattform<br><input type="password" name="passwort" autocomplete="off" required></label>'
                 '<button class="knopf">Jetzt installieren</button></form>'
                 '<form method="post" action="/kongress" style="margin-top:10px"><input type="hidden" name="weg" value="1"><button class="knopf grau">Nicht installieren</button></form>'
                 '<p class="hinweis">Vorher werden Programm und Daten gesichert. Startet die neue Version nicht, kommt die jetzige von selbst zurück.</p>')
    else:
        t.append('<form id="kon-hoch" class="kf"><label>Update-Datei (Kongressplattform.zip)<br><input type="file" accept=".zip,application/zip" required style="margin-top:6px"></label>'
                 '<button class="knopf">Hochladen und ansehen</button></form>')
    t.append('<script>{const h=document.getElementById("kon-hoch");if(h)h.addEventListener("submit",async v=>{v.preventDefault();const b=h.querySelector("button");b.disabled=true;b.textContent="Wird hochgeladen …";'
             'try{const r=await fetch("/kongress",{method:"POST",headers:{"Content-Type":"application/zip"},body:h.querySelector("input").files[0]});location.href=r.url}catch{b.disabled=false;b.textContent="Nicht geklappt, noch einmal"}});'
             'document.querySelectorAll(\'form[action="/kongress"]\').forEach(f=>f.addEventListener("submit",()=>setTimeout(()=>document.querySelectorAll(\'form[action="/kongress"] button\').forEach(b=>{b.disabled=true}))))}</script>')
    return '\n'.join(t) + '</section>'
