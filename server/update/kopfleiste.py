"""Kopfleiste der DKG-Startseite übernehmen. Sie kommt fertig von deren Programm auf demselben Server;
antwortet es nicht, bleibt die Leiste weg und die Seite funktioniert normal weiter."""
import json, time, urllib.parse, urllib.request

_merk = {}


def kopf(hier, name="", ab="", art="get", schrift=1):
    """(HTML für den Anfang von <body>, zugehöriges Skript)"""
    k = (hier, name, ab, art)
    if k in _merk and time.time() - _merk[k][0] < 30:
        return _merk[k][1]
    q, e = urllib.parse.urlencode(dict(hier=hier, name=name, ab=ab, art=art, schrift=schrift)), ("", "")
    for port in (8103, 8104, 8105, 8106, 8107):
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/intern/kopf?{q}", timeout=1.5) as r:
                d = json.loads(r.read(500_000))
            if d.get("dkgkopf") == 1:
                e = d["html"], d["js"]
                break
        except Exception:
            continue
    _merk[k] = time.time(), e
    return e
