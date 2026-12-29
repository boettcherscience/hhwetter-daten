"""Wählt Studien mit neuer, gesellschaftlich wichtiger Erkenntnis aus und sucht den Satz, der sie nennt."""
import re

from uebersetzer import saetze

BEFUND = r"\b(we (?:find|found|show|demonstrate|estimate|project)|(?:results?|findings?|analysis|analyses|simulations?|projections?|models?|review)\b[^.]{0,40}\b(?:show|indicate|suggest|reveal|demonstrate|find)s?|(?:is|are) projected|could|would|will|cannot|has (?:doubled|increased|declined)|have (?:doubled|increased|declined))\b"
AENDERUNG = r"\b(increas\w*|doubl\w*|tripl\w*|reduc\w*|declin\w*|decreas\w*|cannot|offset\w*|delay\w*|amplif\w*|intensif\w*|los[st]\w*|accelerat\w*|worsen\w*|exceed\w*|prevent\w*|avoid\w*|more frequent|higher|lower)\b"
MASS = r"\d[\d.,]*\s*(?:%|percent|percentage points|million|billion|trillion|°\s?C|◦\s?C|km|m\b|days?|years?|people|deaths)"
METHODE = r"\b(here,? we (?:combine|couple|adapt|develop|formulate|use|apply|compare)|we (?:combine|couple|adapt|develop|use|train|apply|compare|conduct|quantify|formulate|identify|refer|examine|introduce|present)|this (?:study|article|paper) (?:presents?|proposes?|assess\w*|develops?|examines?)|dataset provides|framework|remains? (?:unclear|uncertain|poorly)|using these)\b"
KLIMA = r"climat|global warming|warming|greenhouse|heat[- ]?waves?|extreme (?:heat|weather|rain|precipitation|events?)|heat stress|drought|flood|sea[- ]level|storm|cyclone|hurricane|wildfire|\bfires?\b.*weather|temperature|emissions|decarboni|energy transition|renewable|glacier|permafrost|ice sheet"
OFFEN = r"^(?:however|although|despite|these|this|while|moreover|furthermore|in contrast|together|first|second|specifically|additional)\b"
VORLAUF = r"^(?:(?:here|overall|together|notably|specifically|moreover|furthermore),?\s+)?(?:we (?:find|found|show|demonstrate)|(?:our |the |these )?(?:results|findings|analysis|simulations) (?:also )?(?:show|reveal|demonstrate)) that,?\s+"
WICHTIG = [(r"tipping|irreversib", 4), (r"mortality|deaths?\b|health|disease|malaria|dengue|hospital|pregnan|air pollution|labou?r productivity", 4), (r"heatwave|heat stress|extreme heat|humid heat", 3), (r"flood|sea[- ]level|storm surge", 3),
           (r"drought|water (?:scarcity|security|supply|storage)", 3), (r"extreme (?:rain|precipitation|weather)|cyclone|hurricane|wildfire", 3), (r"food (?:security|supply|production|prices?)|\bcrops?\b|harvest|\byields?\b|agricultur|farm|livestock|wheat|maize|\brice\b", 3),
           (r"conflict|violence|\bwars?\b|migration|displace|national security|geopolit|critical infrastructure|blackout|power outage|supply chains?", 4),
           (r"infrastructure|buildings|cities|urban", 2), (r"econom|gdp\b|costs?\b|damage", 2), (r"adaptation|preparedness|protection", 2), (r"energy transition|renewable|mitigation|emissions", 2),
           (r"europe|germany|global", 2), (r"ecosystem|forest|biodiversity|phytoplankton|fisher", 1), (r"ice sheet|glacier|permafrost|overturning", 3)]
RANDTHEMA = r"neural network|machine learning|deep learning|feature selection|algorithm|\bdatasets?\b|intercomparison|holocene|pleistocene|paleo|varve|tephra|sediment|parameteri[sz]ation|retrieval|angle parameter|bias correction|perspective piece|no abstract|instrument|calibration|hybrid model"


def treffer(m, t):
    return bool(re.search(m, t, re.I))


def befund(abstract):
    """(Punkte, Satz) der deutlichsten Erkenntnis; (0, "") ohne eine."""
    abstract = re.sub(r"\s*[(\[][^()\[\]]*(?:\bCI\b|β|\bp ?[<=>]|\bn ?=|±|σ)[^()\[\]]*[)\]]", "", abstract)      # Statistik in Klammern
    s = saetze(re.sub(r"^(?:abstract|summary)\b[.:]?\s*", "", abstract.strip(), flags=re.I))
    best = (0, "", -1)
    for i, x in enumerate(s):
        if treffer(METHODE, x) and not treffer(r"we (?:find|show) that", x):
            continue
        p = 3 * treffer(BEFUND, x) + 2 * treffer(AENDERUNG, x) + 3 * treffer(MASS, x) + (i >= len(s) / 3) - 2 * treffer(OFFEN, x) - 2 * (len(x) > 260) - 2 * (len(x) < 50)
        if p > best[0]:
            best = (p, x, i)
    p, x, i = best
    if p < 5:
        return 0, "", ""
    k = re.sub(VORLAUF, "", x, flags=re.I).strip()
    rest = [y for y in s[i + 1:i + 3] if not treffer(METHODE, y)]
    return p, k[:1].upper() + k[1:], " ".join(rest[:1])


TITELVERB = r"\b(?:increases?|reduces?|slows?|amplif(?:y|ies)|doubles?|threatens?|weakens?|accelerates?|delays?|offsets?|worsens?|intensif(?:y|ies)|exceeds?|declines?|shortens?|raises?|cuts?|prevents?|faces?|diminish(?:es)?|shrinks?|kills?)\b"


def bewerten(titel, abstract):
    """(Punkte, Erkenntnis, Zusatz). Gewicht: gesellschaftliche Bedeutung zuerst, dann Deutlichkeit der Erkenntnis."""
    p, satz, mehr = befund(abstract)
    if satz:                                                     # angehängte Nebensätze kürzen, damit eine Überschrift bleibt
        kurz = re.split(r", (?:with|while|whereas|although|indicating|highlighting|reflecting|depending)\b", satz)[0].rstrip(". ")
        satz = kurz + "." if len(kurz) >= 50 else satz
    mit_zahl = bool(satz) and treffer(MASS, satz) and len(satz) <= 170      # Erkenntnis mit Zahl geht vor
    if not mit_zahl and treffer(TITELVERB, titel) and not titel.strip().endswith("?"):       # der Titel nennt die Erkenntnis schon selbst und ist kürzer
        p, satz, mehr = max(p, 5 + 2 * treffer(MASS + r"|one[- ](?:third|half|quarter)|two[- ]thirds", titel)), titel, satz
    if len(satz) > 180 or treffer(r"\bPg\b|\bβ|\bthe review reveals", satz):      # zu lang oder zu fachlich für eine Überschrift
        return 0, "", ""
    if not satz or not treffer(KLIMA, titel + " " + abstract) or treffer(r"^(?:reply|correction|author correction|publisher correction|erratum|retraction)\b", titel) or treffer(RANDTHEMA, titel) or treffer(r"no abstract|perspective piece", abstract):
        return 0, "", ""
    w = sum(g * (2 if treffer(m, titel) else 1) for m, g in WICHTIG if treffer(m, titel + " " + abstract))
    return w + p - 5 * (len(re.findall(RANDTHEMA, abstract, re.I)) > 1), satz, mehr
