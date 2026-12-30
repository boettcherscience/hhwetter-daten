#!/usr/bin/env python3
"""Update-Seite (update.boettcher.science): neue Versionen der Wetterkarte ansehen, freigeben oder zurückgehen.
Läuft als Benutzer hhw nur auf 127.0.0.1; Caddy davor sorgt für HTTPS und Anmeldung.
Die Seite führt nichts selbst aus: sie legt nur einen Auftrag ab, den hhw-update-ausfuehren (root) prüft und erledigt."""
import html, json, os, subprocess, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

B = '/srv/hhwetter'; C = B + '/code'; U = B + '/update'
KLIMAFEED = 'https://feed.boettcher.science/admin/update'
PORT = 8790
_fetch = [0.0]


def git(*a):
    r = subprocess.run(['git', '-C', C, *a], capture_output=True, text=True, timeout=60)
    return r.stdout.strip()


def holen():
    if time.time() - _fetch[0] > 60:
        subprocess.run(['git', '-C', C, 'fetch', '-q', 'origin', 'main'], capture_output=True, timeout=90)
        _fetch[0] = time.time()


def verlauf():
    try:
        return [json.loads(z) for z in open(U + '/verlauf.jsonl', encoding='utf-8') if z.strip()]
    except FileNotFoundError:
        return []


def lies(p, n=4000):
    try:
        return open(p, encoding='utf-8', errors='replace').read()[-n:]
    except FileNotFoundError:
        return ''


def karte_stand():
    try:
        m = json.load(open(B + '/www/aktuell/meta.json'))
        return f"Karte berechnet {m.get('erstellt', '?')[:16].replace('T', ' ')} UTC · Radar {m.get('radarzeit', '?')[11:16]} UTC"
    except Exception:  # noqa: BLE001
        return 'Kartenstand nicht lesbar'


CSS = """body{font:15px/1.5 system-ui,sans-serif;margin:0;background:#f3f6fa;color:#0F304E}
header{background:#0F304E;color:#fff;padding:14px 22px}header h1{margin:0;font-size:20px}
main{max-width:980px;margin:0 auto;padding:18px}section{background:#fff;border-radius:10px;box-shadow:0 2px 10px rgba(15,48,78,.08);padding:16px 18px;margin-bottom:16px}
h2{margin:0 0 10px;font-size:17px}table{border-collapse:collapse;width:100%}td,th{padding:6px 8px;border-bottom:1px solid #e3eaf2;text-align:left;vertical-align:top;font-size:14px}
code{background:#eef3f8;padding:1px 5px;border-radius:4px}.knopf{font:600 14px system-ui;border:0;border-radius:7px;padding:8px 14px;cursor:pointer;background:#90C034;color:#0F304E}
.knopf.grau{background:#B7D3EF}.ok{color:#2e7d32;font-weight:600}.fehler{color:#c62828;font-weight:600}pre{background:#0F304E;color:#e8f0f8;padding:10px;border-radius:8px;white-space:pre-wrap;font-size:12.5px;max-height:260px;overflow:auto}
.hinweis{color:#4a6a86;font-size:13px}a{color:#1f5fa8}"""


def seite(meldung=''):
    holen()
    kopf = git('rev-parse', 'HEAD'); neu = git('rev-parse', 'origin/main')
    k_log = git('log', '-1', '--format=%h · %cd · %s', '--date=format:%d.%m. %H:%M', kopf)
    offen = git('log', '--format=%H\t%h\t%cd\t%s', '--date=format:%d.%m. %H:%M', f'{kopf}..{neu}').splitlines()
    stat = git('diff', '--stat', kopf, neu).splitlines()[-12:] if offen else []
    laeuft = os.path.exists(U + '/auftrag.json')
    v = verlauf()
    e = html.escape
    t = [f'<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         f'<title>Updates – boettcher.science</title><style>{CSS}</style>',
         '<header><h1>Updates freigeben</h1></header><main>']
    if meldung:
        t.append(f'<section><b>{e(meldung)}</b></section>')
    if laeuft:
        t.append('<section><b>Ein Auftrag wird gerade ausgeführt …</b> <span class="hinweis">Seite in einer Minute neu laden.</span>'
                 '<meta http-equiv="refresh" content="20"></section>')
    # Wetterkarte
    t.append(f'<section><h2>Wetterkarte (karte.boettcher.science)</h2><p>Läuft mit <code>{e(k_log)}</code><br>'
             f'<span class="hinweis">{e(karte_stand())}</span></p>')
    if offen:
        t.append(f'<p><b>{len(offen)} neue Änderung(en) bereit:</b></p><table><tr><th>Version</th><th>Zeit</th><th>Änderung</th></tr>')
        for z in offen:
            h_, k_, d_, s_ = (z.split('\t') + ['', '', '', ''])[:4]
            t.append(f'<tr><td><code>{e(k_)}</code></td><td>{e(d_)}</td><td>{e(s_)}</td></tr>')
        t.append('</table><details><summary class="hinweis">Geänderte Dateien</summary><pre>' + e('\n'.join(stat)) + '</pre></details>')
        t.append(f'<form method="post" action="/auftrag" style="margin-top:10px"><input type="hidden" name="art" value="freigabe">'
                 f'<input type="hidden" name="commit" value="{e(neu)}"><button class="knopf" {"disabled" if laeuft else ""}>'
                 f'Neueste Version {e(neu[:7])} freigeben</button></form>')
    else:
        t.append('<p class="ok">Auf dem neuesten Stand – nichts freizugeben.</p>')
    # zurück
    frueher = []
    for x in reversed(v):
        if x.get('ergebnis') == 'ok' and x['vorher'] != kopf and x['vorher'] not in [f[0] for f in frueher]:
            frueher.append((x['vorher'], x['zeit']))
    if frueher:
        t.append('<h2 style="margin-top:16px">Zurück zu einer früheren Version</h2><table>')
        for c_, z_ in frueher[:8]:
            s_ = git('log', '-1', '--format=%h · %cd · %s', '--date=format:%d.%m. %H:%M', c_)
            t.append(f'<tr><td><code>{e(s_)}</code><br><span class="hinweis">lief bis {e(z_)}</span></td><td style="width:1%">'
                     f'<form method="post" action="/auftrag"><input type="hidden" name="art" value="zurueck">'
                     f'<input type="hidden" name="commit" value="{e(c_)}"><button class="knopf grau" {"disabled" if laeuft else ""}>'
                     f'Zurück zu {e(c_[:7])}</button></form></td></tr>')
        t.append('</table>')
    if v:
        t.append('<h2 style="margin-top:16px">Verlauf</h2><table><tr><th>Zeit</th><th>Art</th><th>Version</th><th>Ergebnis</th></tr>')
        for x in reversed(v[-12:]):
            k = 'ok' if x['ergebnis'] == 'ok' else 'fehler'
            t.append(f"<tr><td>{e(x['zeit'])}</td><td>{'Freigabe' if x['art'] == 'freigabe' else 'Zurück'}</td>"
                     f"<td><code>{e(x['commit'][:7])}</code> {e(x.get('text', ''))}</td><td class='{k}'>{e(x['ergebnis'])}</td></tr>")
        t.append('</table>')
    lg = lies(U + '/letztes.log')
    if lg:
        t.append('<details><summary class="hinweis">Protokoll des letzten Auftrags</summary><pre>' + e(lg) + '</pre></details>')
    t.append('</section>')
    t.append(f'<section><h2>Klimafeed (feed.boettcher.science)</h2><p>Die Updates des Klimafeeds werden auf seiner eigenen Seite '
             f'freigegeben: <a class="knopf grau" href="{KLIMAFEED}" target="_blank" rel="noopener">Klimafeed-Updates öffnen ↗</a></p></section>')
    t.append('<p class="hinweis">Freigeben und Zurückgehen übernimmt der Server erst nach dem Klick; der nächste Lauf der Wetterkarte '
             '(innerhalb von 5 Minuten) rechnet dann mit dieser Version.</p></main></html>')
    return '\n'.join(t)


class H(BaseHTTPRequestHandler):
    def _antwort(self, code, body, typ='text/html; charset=utf-8', extra=None):
        b = body.encode('utf-8')
        self.send_response(code); self.send_header('Content-Type', typ); self.send_header('Content-Length', str(len(b)))
        self.send_header('Cache-Control', 'no-store'); self.send_header('X-Frame-Options', 'DENY')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if self.path.split('?')[0] != '/':
            return self._antwort(404, 'nicht gefunden', 'text/plain; charset=utf-8')
        m = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get('m', [''])[0]
        self._antwort(200, seite(m[:200]))

    def do_POST(self):
        if self.path != '/auftrag':
            return self._antwort(404, 'nicht gefunden', 'text/plain; charset=utf-8')
        host = self.headers.get('Host', '')
        herkunft = self.headers.get('Origin') or self.headers.get('Referer') or ''
        if urllib.parse.urlparse(herkunft).netloc != host:          # nur Klicks von dieser Seite selbst
            return self._antwort(403, 'Anfrage nicht von der Update-Seite', 'text/plain; charset=utf-8')
        n = min(int(self.headers.get('Content-Length', 0) or 0), 2000)
        f = urllib.parse.parse_qs(self.rfile.read(n).decode('utf-8', 'replace'))
        art = f.get('art', [''])[0]; commit = f.get('commit', [''])[0]
        if art not in ('freigabe', 'zurueck') or len(commit) != 40 or any(ch not in '0123456789abcdef' for ch in commit):
            return self._antwort(400, 'ungültiger Auftrag', 'text/plain; charset=utf-8')
        if os.path.exists(U + '/auftrag.json'):
            return self._redirect('Es läuft bereits ein Auftrag.')
        os.makedirs(U, exist_ok=True)
        tmp = U + '/.auftrag.tmp'
        json.dump(dict(art=art, commit=commit, zeit=time.time()), open(tmp, 'w'))
        os.replace(tmp, U + '/auftrag.json')
        self._redirect(('Freigabe' if art == 'freigabe' else 'Zurück zu') + f' {commit[:7]} beauftragt – wird ausgeführt.')

    def _redirect(self, m):
        self.send_response(303); self.send_header('Location', '/?m=' + urllib.parse.quote(m)); self.end_headers()

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', PORT), H).serve_forever()
