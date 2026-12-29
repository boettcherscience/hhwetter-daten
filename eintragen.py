"""Prüft neu.json und übernimmt die Einträge in studien.json. Alle Kandidaten gelten danach als gesehen.

neu.json: [{"doi": …, "titel": …, "text": …, "umgerechnet": "optional: welche Zahl wie umgerechnet oder gerundet wurde"}]
"""
import datetime as dt, json, re
from pathlib import Path

HIER = Path(__file__).resolve().parent
lies = lambda n: json.loads((HIER / n).read_text(encoding="utf-8"))
zahl = lambda t: set(x.replace(",", ".").rstrip(".") for x in re.findall(r"\d[\d.,]*", t.replace("·", ".")))
NAMEN = {"Proceedings of the National Academy of Sciences of the United States of America": "PNAS", "Nature food": "Nature Food", "Nature communications": "Nature Communications", "Nature medicine": "Nature Medicine", "Science advances": "Science Advances",
         "Nature climate change": "Nature Climate Change", "The Lancet. Planetary health": "Lancet Planetary Health", "Earth s Future": "Earth’s Future", "Science (New York, N.Y.)": "Science", "Nature human behaviour": "Nature Human Behaviour"}


def main():
    kandidaten, neu, liste = {k["doi"].lower(): k for k in lies("kandidaten.json")}, lies("neu.json"), lies("studien.json")
    fehler = [] if len(neu) <= 3 else ["höchstens drei Studien am Tag"]
    for n in neu:
        k = kandidaten.get(n["doi"].lower())
        if not k:
            fehler.append(f"{n['doi']}: nicht unter den Kandidaten")
            continue
        for feld, lang in (("titel", 120), ("text", 320)):
            if not 20 <= len(n[feld]) <= lang or re.search(r"[<>{}]|https?:", n[feld]):
                fehler.append(f"{n['doi']}: {feld} hat {len(n[feld])} Zeichen (20 bis {lang}) oder unerlaubte Zeichen")
        fremd = zahl(n["titel"] + " " + n["text"]) - zahl(k["titel"] + " " + k["kurzfassung"])
        if fremd and not n.get("umgerechnet"):
            fehler.append(f"{n['doi']}: Zahlen nicht in der Kurzfassung: {sorted(fremd)}")
    if fehler:
        raise SystemExit("NICHT übernommen:\n" + "\n".join(fehler))
    jetzt = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    da = {s["doi"].lower() for s in liste["studien"]}
    liste["studien"] = ([dict(doi=n["doi"], titel=n["titel"].strip(), text=n["text"].strip(), zeitschrift=NAMEN.get(kandidaten[n["doi"].lower()]["zeitschrift"], kandidaten[n["doi"].lower()]["zeitschrift"]), zeit=jetzt)
                         for n in neu if n["doi"].lower() not in da] + liste["studien"])[:200]
    liste["stand"] = jetzt
    (HIER / "studien.json").write_text(json.dumps(liste, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (HIER / "gesehen.json").write_text(json.dumps((list(kandidaten) + [g for g in lies("gesehen.json") if g not in kandidaten])[:3000], indent=0) + "\n", encoding="utf-8")
    for d in ("kandidaten.json", "neu.json"):
        (HIER / d).unlink()
    print(f"{len(neu)} übernommen, {len(liste['studien'])} in der Liste")


if __name__ == "__main__":
    main()
