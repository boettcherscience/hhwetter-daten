"""Übersetzt Englisch nach Deutsch auf dem eigenen Server (Argos-Modell, CTranslate2). Läuft in eigener Umgebung, liest und schreibt JSON.

Aufruf: python uebersetzer.py MODELLORDNER < ["Text", …]   oder   python uebersetzer.py MODELLORDNER --probe
"""
import json, re, sys
from pathlib import Path

PROBE = ["Climate change doubles the likelihood of extreme rainfall in Central Europe.",
         "Heatwaves over land and in the ocean are becoming more frequent, but adaptation measures reduced heat-related deaths by 80% since 1990.",
         "Sea-level rise and storm surges threaten coastal cities under 1.5 °C of global warming."]
KURZ = r"(?<!\be\.g\.)(?<!\bi\.e\.)(?<!\bet al\.)(?<!\bapprox\.)(?<!\bvs\.)(?<!\bca\.)(?<!\bFig\.)(?<!\bU\.S\.)(?<![\s.(][A-Z]\.)"


def saetze(t):
    return [s for s in re.split(KURZ + r"(?<=[.!?])\s+(?=[A-Z0-9„“\"(])", t.strip()) if s] or [""]


def lader(ordner):
    import ctranslate2
    from argostranslate.tokenizer import BPETokenizer, SentencePieceTokenizer
    p = next(x.parent for x in Path(ordner).rglob("metadata.json"))
    m = json.loads((p / "metadata.json").read_text(encoding="utf-8"))
    if (m.get("from_code"), m.get("to_code")) != ("en", "de"):
        raise SystemExit("Falsches Sprachmodell")
    tok = SentencePieceTokenizer(p / "sentencepiece.model") if (p / "sentencepiece.model").exists() else BPETokenizer(p / "bpe.model", "en", "de")
    return ctranslate2.Translator(str(p / "model"), device="cpu", inter_threads=1, intra_threads=2), tok, m.get("target_prefix") or ""


def uebersetzen(texte, ordner):
    maschine, tok, vor = lader(ordner)
    teile = [(i, s) for i, t in enumerate(texte) for s in saetze(t) if s]
    aus = [[] for _ in texte]
    if teile:
        r = maschine.translate_batch([tok.encode(s)[:400] for _, s in teile], target_prefix=[[vor]] * len(teile) if vor else None,
                                     replace_unknowns=True, beam_size=4, max_batch_size=16, no_repeat_ngram_size=6)
        for (i, _), e in zip(teile, r):
            h = e.hypotheses[0]
            aus[i].append(tok.decode(h[1:] if vor and h and h[0] == vor else h).strip())
    return [" ".join(x) for x in aus]


if __name__ == "__main__":
    if sys.argv[2:] == ["--probe"]:
        for a, b in zip(PROBE, uebersetzen(PROBE, sys.argv[1])):
            print("EN:", a, "\nDE:", b)
    else:
        json.dump(uebersetzen(json.load(sys.stdin), sys.argv[1]), sys.stdout)
