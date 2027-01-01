"""Abschnitte der Update-Seite für eigenständige Projekte (Kongressplattform, Startseite): Paket hochladen, ansehen,
mit dem Update-Passwort bestätigen. Ob das Passwort stimmt, entscheidet nur der Installierer des Projekts
(root, /usr/local/lib/<projekt>/aktualisieren.py). Nach dem Vorbild des Aufnahme-Agenten."""
import hashlib, hmac, html, io, json, os, re, time, zipfile

MAX = 20_000_000


class Projekt:
    def __init__(self, weg, titel, adresse, datei, stand):
        self.weg, self.titel, self.adresse, self.datei, self.stand = weg, titel, adresse, datei, stand
        self.ein = '/srv/hhwetter/update/' + weg          # hier legt die Seite Paket und Auftrag ab

    def _json(self, name):
        try:
            d = json.load(open(f'{self.stand}/{name}', encoding='utf-8'))
            return d if isinstance(d, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _paket(self, b):
        v = self.weg + '/'
        with zipfile.ZipFile(io.BytesIO(b)) as z:
            i = [x for x in z.infolist() if not x.is_dir()]
            n = [x.filename for x in i]
            if any(not re.fullmatch(v + r'[\w./-]+', x) or '..' in x for x in n) or sum(x.file_size for x in i) > MAX or v + 'web.py' not in n:
                raise ValueError
            neu = z.read(v + 'NEUES.txt').decode() if v + 'NEUES.txt' in n else ''
            return dict(version=z.read(v + 'VERSION').decode().strip()[:40], neues=neu.strip()[:4000], pruef=hashlib.sha256(b).hexdigest())

    def _bereit(self):
        try:
            with open(self.ein + '/paket.zip', 'rb') as f:
                return self._paket(f.read(MAX + 1))
        except Exception:  # noqa: BLE001
            return None

    def _ablegen(self, name, b):
        with open(f'{self.ein}/.{name}', 'wb') as f:
            f.write(b)
        os.replace(f'{self.ein}/.{name}', f'{self.ein}/{name}')

    def _laeuft(self):
        return os.path.exists(self.ein + '/auftrag.json') or bool(self._json('stand.json').get('laeuft'))

    def tun(self, d):
        if not os.path.isdir(self.ein):
            return f'{self.titel}: auf diesem Server noch nicht für Updates eingerichtet.'
        if self._laeuft():
            return f'{self.titel}: Das Update läuft gerade.'
        if d.get('weg'):
            try:
                os.remove(self.ein + '/paket.zip')
            except FileNotFoundError:
                pass
            return 'Das Update ist verworfen.'
        if isinstance(d.get('datei'), bytes):
            try:
                p = self._paket(d['datei'])
            except Exception:  # noqa: BLE001
                return f'Die Datei passt nicht zu „{self.titel}“. Gebraucht wird {self.datei}.'
            self._ablegen('paket.zip', d['datei'])
            return f"{self.titel}: Version {p['version']} ist bereit. Bitte ansehen und bestätigen."
        p, s = self._bereit(), self._json('salz.json')
        if not p or p['pruef'] != d.get('pruef') or not s:
            return 'Das Update hat sich geändert. Bitte noch einmal ansehen.'
        k = hashlib.pbkdf2_hmac('sha256', str(d.get('passwort', '')).encode(), bytes.fromhex(s['salz']), int(s['runden']))
        self._ablegen('auftrag.json', json.dumps(dict(mac=hmac.new(k, bytes.fromhex(p['pruef']), 'sha256').hexdigest())).encode())
        return 'Das Passwort wird geprüft und das Update installiert.'

    def abschnitt(self):
        e, s, w = html.escape, self._json('stand.json'), self.weg
        t = [f'<section id="{w}"><h2>{e(self.titel)} ({e(self.adresse)})</h2>']
        if not s or not os.path.isdir(self.ein):
            return t[0] + '<p class="hinweis">Auf diesem Server noch nicht für Updates eingerichtet.</p></section>'
        t.append(f'<p>Läuft mit <b>Version {e(str(s.get("version")))}</b></p>')
        if self._laeuft():
            t.append('<p class="meldung">Das Update wird gerade geprüft und installiert … <span class="hinweis">Die Seite lädt sich selbst neu.</span></p><meta http-equiv="refresh" content="8;url=/">')
            return '\n'.join(t) + '</section>'
        p = self._bereit()
        if s.get('text') and not (s.get('ok') and p):
            t.append(f'<p class="{"ok" if s.get("ok") else "fehler"}">{e(str(s["text"]))} <span class="hinweis">{time.strftime("%d.%m.%Y, %H:%M Uhr", time.localtime(s.get("zeit", 0)))}</span></p>')
        if p:
            t.append(f'<p><b>Version {e(p["version"])} ist bereit, aber noch nicht installiert:</b></p><p style="white-space:pre-line">{e(p["neues"])}</p>'
                     f'<form method="post" action="/{w}" class="kf"><input type="hidden" name="pruef" value="{e(p["pruef"])}">'
                     '<label>Update-Passwort der Kongressplattform<br><input type="password" name="passwort" autocomplete="off" required></label>'
                     '<button class="knopf">Jetzt installieren</button></form>'
                     f'<form method="post" action="/{w}" style="margin-top:10px"><input type="hidden" name="weg" value="1"><button class="knopf grau">Nicht installieren</button></form>'
                     '<p class="hinweis">Vorher werden Programm und Daten gesichert. Startet die neue Version nicht, kommt die jetzige von selbst zurück.</p>')
        else:
            t.append(f'<form id="{w}-hoch" class="kf"><label>Update-Datei ({e(self.datei)})<br><input type="file" accept=".zip,application/zip" required style="margin-top:6px"></label>'
                     '<button class="knopf">Hochladen und ansehen</button></form>')
        t.append('<script>{const w="' + w + '",h=document.getElementById(w+"-hoch");if(h)h.addEventListener("submit",async v=>{v.preventDefault();const b=h.querySelector("button");b.disabled=true;b.textContent="Wird hochgeladen …";'
                 'try{const r=await fetch("/"+w,{method:"POST",headers:{"Content-Type":"application/zip"},body:h.querySelector("input").files[0]});location.href=r.url}catch{b.disabled=false;b.textContent="Nicht geklappt, noch einmal"}});'
                 'document.querySelectorAll(`form[action="/${w}"]`).forEach(f=>f.addEventListener("submit",()=>setTimeout(()=>document.querySelectorAll(`form[action="/${w}"] button`).forEach(b=>{b.disabled=true}))))}</script>')
        return '\n'.join(t) + '</section>'


ALLE = {'/' + p.weg: p for p in (
    Projekt('start', 'Startseite', 'admin.deutscheklimagesellschaft.de', 'Startseite.zip', '/var/lib/dkgstart-update'),
    Projekt('kongress', 'Kongressplattform', 'kongress.boettcher.science', 'Kongressplattform.zip', '/var/lib/kongress-update'))}
