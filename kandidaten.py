"""Sammelt neue Studien (Crossref, PubMed) der letzten 14 Tage und schreibt die aussichtsreichsten nach kandidaten.json."""
import datetime as dt, html, json, re, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import studienwahl

ISSN = "1758-6798,1684-9981,1748-9326,1752-0908,2662-4435,2698-4016,1607-7938,2662-1355,2398-9629,2731-6084,2212-0963,0959-3780,2211-9124,2328-4277,2471-1403,2731-9814,0022-3433"
ZEIT = ["Lancet Planet Health", "Lancet", "Nat Med", "Nat Food", "Nat Commun", "Proc Natl Acad Sci U S A", "Nature", "Science", "Sci Adv", "BMJ", "PLoS Med", "Geohealth", "Environ Health Perspect", "Nat Hum Behav", "Nat Clim Chang"]
SUCHE = ('("climate change"[tiab] OR "global warming"[tiab] OR heatwave*[tiab] OR "heat wave*"[tiab] OR "extreme heat"[tiab] OR "extreme weather"[tiab] OR drought*[tiab] OR flood*[tiab]) AND ('
         + " OR ".join(f'"{z}"[ta]' for z in ZEIT) + ")")
HIER = Path(__file__).resolve().parent


def holen(u):
    for v in range(5):
        try:
            return urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "KlimaFeed/1.0 (Deutsche KlimaGesellschaft)"}), timeout=60).read()
        except Exception as e:
            fehler = e
            time.sleep(6 * (v + 1))
    raise fehler


def glatt(t):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t or ""))).strip()


def crossref():
    f = f"type:journal-article,from-pub-date:{dt.date.today() - dt.timedelta(days=14)}," + ",".join("issn:" + i for i in ISSN.split(","))
    for w in json.loads(holen("https://api.crossref.org/works?" + urllib.parse.urlencode({"filter": f, "rows": 200, "sort": "published", "order": "desc"})))["message"]["items"]:
        yield w["DOI"], glatt(" ".join(w.get("title") or [])), glatt(w.get("abstract")), glatt(" ".join(w.get("container-title") or []))


def pubmed():
    b = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    ids = json.loads(holen(b + "esearch.fcgi?" + urllib.parse.urlencode(dict(db="pubmed", term=SUCHE, datetype="edat", reldate=14, retmax=100, retmode="json", tool="KlimaFeed"))))["esearchresult"]["idlist"]
    if not ids:
        return
    time.sleep(1)
    for p in ET.fromstring(holen(b + "efetch.fcgi?" + urllib.parse.urlencode(dict(db="pubmed", id=",".join(ids), retmode="xml", tool="KlimaFeed")))).iter("PubmedArticle"):
        a = p.find("MedlineCitation/Article")
        doi = next((x.text for x in p.findall("PubmedData/ArticleIdList/ArticleId") if x.get("IdType") == "doi" and x.text), "")
        arten = {x.text for x in a.findall("PublicationTypeList/PublicationType")}
        if doi and not arten & {"News", "Comment", "Editorial", "Letter", "Published Erratum", "Retraction of Publication", "Retracted Publication"}:
            yield doi, glatt("".join(a.find("ArticleTitle").itertext())).rstrip("."), glatt(" ".join("".join(x.itertext()) for x in a.findall("Abstract/AbstractText"))), glatt(a.findtext("Journal/Title"))


def main():
    gesehen = {d.lower() for d in json.loads((HIER / "gesehen.json").read_text(encoding="utf-8"))}
    alle, fehler = {}, []
    for quelle in (crossref, pubmed):
        try:
            for doi, titel, kurz, zeitschrift in quelle():
                d = doi.lower()
                if d in gesehen or not kurz or re.match(r"(?:reply|correction|author correction|publisher correction|erratum|retraction|corrigendum)\b", titel, re.I) or not studienwahl.treffer(studienwahl.KLIMA, titel + " " + kurz):
                    continue
                w = sum(g * (2 if studienwahl.treffer(m, titel) else 1) for m, g in studienwahl.WICHTIG if studienwahl.treffer(m, titel + " " + kurz)) - 8 * studienwahl.treffer(studienwahl.RANDTHEMA, titel)
                alle[d] = dict(doi=doi, titel=titel, zeitschrift=zeitschrift, kurzfassung=kurz, gewicht=w)
        except Exception as e:
            fehler.append(f"{quelle.__name__}: {type(e).__name__} {e}")
    k = sorted(alle.values(), key=lambda x: (-x["gewicht"], x["doi"]))[:25]
    (HIER / "kandidaten.json").write_text(json.dumps(k, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(alle), "neue Studien,", len(k), "davon in kandidaten.json", *fehler, sep="\n")
    if len(fehler) == 2:
        raise SystemExit("Keine Quelle erreichbar")


if __name__ == "__main__":
    main()
