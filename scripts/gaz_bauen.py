#!/usr/bin/env python3
"""
Einmalig (lokal) ausführen: baut aus GeoNames (Paket geonamescache, Orte ab 500 Einwohnern)
1. das Ortsverzeichnis für die Wetterkarte (web/orte/…), damit in jedem Ausschnitt genug Orte stehen,
2. die Messpunkte für die Wassertemperaturen (scripts/wasser_punkte.json): Küstenorte (Meerespunkt
   vor der Küste aus der Land-Meer-Maske), Seen und Flüsse.

Ortsverzeichnis:
  web/orte/l0.json              Orte ab 15 000 Einwohnern (für alle Zoomstufen)
  web/orte/l1/<la>_<lo>.json    3 000 – 15 000 Einwohner, Kacheln 2° × 2° (ab Zoom 7)
  web/orte/l2/<la>_<lo>.json    500 – 3 000 Einwohner, Kacheln 0,5° × 0,5° (ab Zoom 9)
  Eintrag: [Name, Breite, Länge, Einwohner]
"""
import json
import math
import os
import shutil

import geonamescache
from global_land_mask import globe

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(HERE, "..", "web", "orte")
LON0, LON1, LAT0, LAT1 = -23.5, 45.0, 29.5, 70.5     # ICON-EU-Kartenausschnitt

DEUTSCH = {
    "Munich": "München", "Vienna": "Wien", "Rome": "Rom", "Warsaw": "Warschau", "Prague": "Prag",
    "Moscow": "Moskau", "Milan": "Mailand", "Naples": "Neapel", "Brussels": "Brüssel", "Copenhagen": "Kopenhagen",
    "Belgrade": "Belgrad", "Bucharest": "Bukarest", "Kyiv": "Kiew", "Lisbon": "Lissabon", "Venice": "Venedig",
    "Florence": "Florenz", "Genoa": "Genua", "Nuremberg": "Nürnberg", "Zurich": "Zürich", "Geneva": "Genf",
    "Antwerp": "Antwerpen", "The Hague": "Den Haag", "Athens": "Athen", "Saint Petersburg": "Sankt Petersburg",
    "Gothenburg": "Göteborg", "Kraków": "Krakau", "Cracow": "Krakau", "Luxembourg": "Luxemburg", "Seville": "Sevilla",
    "Bruges": "Brügge", "Ghent": "Gent", "Liège": "Lüttich", "Lyon": "Lyon", "Marseille": "Marseille",
    "Strasbourg": "Straßburg", "Nice": "Nizza", "Turin": "Turin", "Sofia": "Sofia", "Cologne": "Köln",
    "Hanover": "Hannover", "Brunswick": "Braunschweig", "Mantua": "Mantua", "Padua": "Padua", "Syracuse": "Syrakus",
    "Bratislava": "Bratislava", "Ljubljana": "Ljubljana", "Riga": "Riga", "Tallinn": "Tallinn", "Vilnius": "Wilna",
    "Minsk": "Minsk", "Odesa": "Odessa", "Kharkiv": "Charkiw", "Lviv": "Lemberg", "Thessaloniki": "Thessaloniki",
    "Istanbul": "Istanbul", "Cairo": "Kairo", "Algiers": "Algier", "Tunis": "Tunis", "Damascus": "Damaskus",
    "Beirut": "Beirut", "Jerusalem": "Jerusalem", "Belgrade ": "Belgrad",
}

# Seen: Name, Breite, Länge, Rang (1 = groß/bekannt)
SEEN = [
    ("Bodensee", 47.60, 9.40, 1), ("Chiemsee", 47.87, 12.43, 1), ("Starnberger See", 47.90, 11.31, 2), ("Ammersee", 48.00, 11.12, 2),
    ("Müritz", 53.43, 12.70, 1), ("Steinhuder Meer", 52.47, 9.33, 2), ("Großer Plöner See", 54.15, 10.43, 2),
    ("Schweriner See", 53.70, 11.47, 2), ("Edersee", 51.18, 9.05, 2), ("Dümmer", 52.51, 8.33, 3), ("Großensee", 53.6205, 10.3445, 3),
    ("Ratzeburger See", 53.72, 10.77, 3), ("Selenter See", 54.31, 10.45, 3), ("Schaalsee", 53.60, 10.95, 3),
    ("Großer Wannsee", 52.43, 13.17, 3), ("Müggelsee", 52.44, 13.65, 3), ("Scharmützelsee", 52.24, 14.05, 3),
    ("Tegernsee", 47.71, 11.76, 2), ("Königssee", 47.55, 12.98, 3), ("Walchensee", 47.59, 11.33, 3), ("Titisee", 47.89, 8.15, 3),
    ("Schluchsee", 47.82, 8.17, 3), ("Möhnesee", 51.49, 8.13, 3), ("Bostalsee", 49.56, 7.07, 3), ("Senftenberger See", 51.49, 14.02, 3),
    ("Cospudener See", 51.27, 12.33, 3), ("Kummerower See", 53.81, 12.85, 3), ("Plauer See", 53.47, 12.30, 3),
    ("Werbellinsee", 52.92, 13.72, 3), ("Außenalster", 53.565, 10.005, 2), ("Wörthersee", 46.62, 14.15, 1), ("Attersee", 47.87, 13.54, 2),
    ("Traunsee", 47.87, 13.80, 2), ("Mondsee", 47.82, 13.38, 3), ("Wolfgangsee", 47.74, 13.43, 3), ("Neusiedler See", 47.83, 16.75, 1),
    ("Zeller See", 47.31, 12.80, 3), ("Achensee", 47.46, 11.71, 3), ("Genfersee", 46.45, 6.55, 1), ("Zürichsee", 47.26, 8.67, 1),
    ("Vierwaldstättersee", 47.00, 8.45, 1), ("Neuenburgersee", 46.90, 6.85, 2), ("Thunersee", 46.69, 7.73, 2), ("Brienzersee", 46.73, 7.97, 3),
    ("Lago Maggiore", 45.95, 8.65, 1), ("Luganersee", 45.98, 9.00, 2), ("Walensee", 47.12, 9.20, 3), ("Bielersee", 47.08, 7.17, 3),
    ("Gardasee", 45.65, 10.65, 1), ("Comer See", 45.98, 9.25, 1), ("Iseosee", 45.72, 10.07, 2), ("Trasimenischer See", 43.13, 12.10, 2),
    ("Bolsenasee", 42.60, 11.93, 3), ("Lac du Bourget", 45.73, 5.87, 2), ("Lac d'Annecy", 45.86, 6.17, 2), ("Lac de Serre-Ponçon", 44.52, 6.33, 3),
    ("Lac du Der", 48.57, 4.75, 3), ("Markermeer", 52.53, 5.20, 2), ("Veluwemeer", 52.37, 5.73, 3), ("Arresø", 56.00, 12.10, 3),
    ("Śniardwy", 53.75, 21.73, 2), ("Mamry", 54.12, 21.70, 3), ("Gopło", 52.60, 18.35, 3), ("Solina-Stausee", 49.40, 22.45, 3),
    ("Lipno-Stausee", 48.70, 14.10, 2), ("Balaton", 46.85, 17.75, 1), ("Vänern", 58.90, 13.30, 1), ("Vättern", 58.30, 14.55, 1),
    ("Mälaren", 59.42, 17.00, 1), ("Siljan", 60.90, 14.80, 2), ("Hjälmaren", 59.25, 15.80, 2), ("Mjøsa", 60.75, 10.80, 1),
    ("Femunden", 62.20, 11.85, 2), ("Saimaa", 61.25, 28.30, 1), ("Päijänne", 61.60, 25.50, 1), ("Näsijärvi", 61.60, 23.75, 2),
    ("Peipussee", 58.70, 27.50, 1), ("Ladogasee", 61.00, 31.50, 1), ("Onegasee", 61.70, 35.50, 1), ("Ilmensee", 58.27, 31.30, 2),
    ("Loch Ness", 57.30, -4.45, 1), ("Loch Lomond", 56.08, -4.60, 2), ("Windermere", 54.35, -2.94, 2), ("Lough Neagh", 54.62, -6.40, 1),
    ("Lough Derg", 52.95, -8.30, 2), ("Lough Corrib", 53.43, -9.25, 2), ("Alqueva-Stausee", 38.30, -7.45, 2), ("Embalse de Buendía", 40.40, -2.75, 3),
    ("Sanabria-See", 42.12, -6.72, 3), ("Ohridsee", 41.00, 20.75, 1), ("Prespasee", 40.90, 21.05, 2), ("Skutarisee", 42.17, 19.30, 1),
    ("Bleder See", 46.36, 14.10, 2), ("Bohinjer See", 46.28, 13.86, 3), ("Vansee", 38.60, 42.90, 1), ("Tuz Gölü", 38.75, 33.40, 2),
    ("Beyşehir-See", 37.75, 31.50, 2), ("Narotsch-See", 54.85, 26.75, 2),
]

# Flüsse: Fluss, Stadt (GeoNames-Name), Land
FLUESSE = [
    ("Elbe", "Hamburg", "DE"), ("Elbe", "Dresden", "DE"), ("Elbe", "Magdeburg", "DE"), ("Elbe", "Wittenberge", "DE"), ("Elbe", "Lauenburg", "DE"),
    ("Rhein", "Köln", "DE"), ("Rhein", "Düsseldorf", "DE"), ("Rhein", "Mainz", "DE"), ("Rhein", "Koblenz", "DE"), ("Rhein", "Karlsruhe", "DE"),
    ("Rhein", "Basel", "CH"), ("Rhein", "Strasbourg", "FR"), ("Rhein", "Duisburg", "DE"), ("Rhein", "Bonn", "DE"), ("Rhein", "Konstanz", "DE"),
    ("Main", "Frankfurt am Main", "DE"), ("Main", "Würzburg", "DE"), ("Mosel", "Trier", "DE"), ("Neckar", "Heidelberg", "DE"),
    ("Neckar", "Stuttgart", "DE"), ("Donau", "Regensburg", "DE"), ("Donau", "Passau", "DE"), ("Donau", "Ulm", "DE"), ("Donau", "Ingolstadt", "DE"),
    ("Donau", "Vienna", "AT"), ("Donau", "Linz", "AT"), ("Donau", "Bratislava", "SK"), ("Donau", "Budapest", "HU"), ("Donau", "Belgrade", "RS"),
    ("Donau", "Novi Sad", "RS"), ("Donau", "Ruse", "BG"), ("Donau", "Galati", "RO"), ("Weser", "Bremen", "DE"), ("Weser", "Hameln", "DE"),
    ("Weser", "Minden", "DE"), ("Ems", "Lingen", "DE"), ("Oder", "Frankfurt (Oder)", "DE"), ("Oder", "Wrocław", "PL"), ("Oder", "Szczecin", "PL"),
    ("Havel", "Potsdam", "DE"), ("Spree", "Berlin", "DE"), ("Saale", "Halle (Saale)", "DE"), ("Isar", "Munich", "DE"), ("Inn", "Rosenheim", "DE"),
    ("Lech", "Augsburg", "DE"), ("Fulda", "Kassel", "DE"), ("Ruhr", "Essen", "DE"), ("Lahn", "Marburg an der Lahn", "DE"), ("Trave", "Lübeck", "DE"),
    ("Warnow", "Rostock", "DE"), ("Saar", "Saarbrücken", "DE"), ("Mulde", "Dessau", "DE"), ("Aller", "Celle", "DE"), ("Leine", "Hannover", "DE"),
    ("Ilmenau", "Lüneburg", "DE"), ("Eider", "Rendsburg", "DE"), ("Stör", "Itzehoe", "DE"), ("Alster", "Hamburg-Nord", "DE"),
    ("Maas", "Rotterdam", "NL"), ("Maas", "Maastricht", "NL"), ("Maas", "Liège", "BE"), ("Schelde", "Antwerp", "BE"), ("Waal", "Nijmegen", "NL"),
    ("IJssel", "Deventer", "NL"), ("Seine", "Paris", "FR"), ("Seine", "Rouen", "FR"), ("Loire", "Nantes", "FR"), ("Loire", "Orléans", "FR"),
    ("Loire", "Tours", "FR"), ("Rhône", "Lyon", "FR"), ("Rhône", "Avignon", "FR"), ("Rhône", "Geneva", "CH"), ("Garonne", "Bordeaux", "FR"),
    ("Garonne", "Toulouse", "FR"), ("Saône", "Chalon-sur-Saône", "FR"), ("Mosel", "Metz", "FR"), ("Themse", "London", "GB"), ("Themse", "Oxford", "GB"),
    ("Severn", "Gloucester", "GB"), ("Tyne", "Newcastle upon Tyne", "GB"), ("Clyde", "Glasgow", "GB"), ("Liffey", "Dublin", "IE"),
    ("Shannon", "Limerick", "IE"), ("Mersey", "Liverpool", "GB"), ("Trent", "Nottingham", "GB"), ("Aare", "Bern", "CH"), ("Limmat", "Zürich", "CH"),
    ("Salzach", "Salzburg", "AT"), ("Mur", "Graz", "AT"), ("Inn", "Innsbruck", "AT"), ("Po", "Turin", "IT"), ("Po", "Piacenza", "IT"),
    ("Arno", "Florence", "IT"), ("Tiber", "Rome", "IT"), ("Etsch", "Verona", "IT"), ("Ebro", "Zaragoza", "ES"), ("Tajo", "Toledo", "ES"),
    ("Tejo", "Lisbon", "PT"), ("Douro", "Porto", "PT"), ("Guadalquivir", "Sevilla", "ES"), ("Duero", "Valladolid", "ES"), ("Weichsel", "Warsaw", "PL"),
    ("Weichsel", "Kraków", "PL"), ("Weichsel", "Toruń", "PL"), ("Moldau", "Prague", "CZ"), ("Elbe", "Ústí nad Labem", "CZ"), ("Warthe", "Poznań", "PL"),
    ("Göta älv", "Gothenburg", "SE"), ("Glomma", "Fredrikstad", "NO"), ("Kemijoki", "Rovaniemi", "FI"), ("Klarälven", "Karlstad", "SE"),
    ("Dnepr", "Kyiv", "UA"), ("Dnepr", "Dnipro", "UA"), ("Düna", "Riga", "LV"), ("Memel", "Kaunas", "LT"), ("Neris", "Vilnius", "LT"),
    ("Wolga", "Tver", "RU"), ("Newa", "Saint Petersburg", "RU"), ("Moskwa", "Moscow", "RU"), ("Don", "Rostov-on-Don", "RU"),
    ("Theiß", "Szeged", "HU"), ("Save", "Zagreb", "HR"), ("Save", "Ljubljana", "SI"), ("Drau", "Maribor", "SI"), ("Vardar", "Skopje", "MK"),
    ("Maritsa", "Plovdiv", "BG"), ("Mureș", "Arad", "RO"), ("Prut", "Chernivtsi", "UA"),
]


def name_de(x):
    return DEUTSCH.get(x["name"], x["name"])


def main():
    c = geonamescache.GeonamesCache(min_city_population=500).get_cities()
    orte = [x for x in c.values() if LON0 <= x["longitude"] <= LON1 and LAT0 <= x["latitude"] <= LAT1]
    orte.sort(key=lambda x: -x["population"])
    print("Orte im Ausschnitt:", len(orte))

    # 1. Ortsverzeichnis
    if os.path.isdir(WEB):
        shutil.rmtree(WEB)
    os.makedirs(os.path.join(WEB, "l1")); os.makedirs(os.path.join(WEB, "l2"))
    e = lambda x: [name_de(x), round(x["latitude"], 4), round(x["longitude"], 4), int(x["population"])]  # noqa: E731
    l0 = [e(x) for x in orte if x["population"] >= 15000]
    json.dump(l0, open(os.path.join(WEB, "l0.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    for lvl, lo_p, hi_p, gr in (("l1", 3000, 15000, 2.0), ("l2", 500, 3000, 0.5)):
        kach = {}
        for x in orte:
            if lo_p <= x["population"] < hi_p:
                k = "%g_%g" % (math.floor(x["latitude"] / gr) * gr, math.floor(x["longitude"] / gr) * gr)
                kach.setdefault(k, []).append(e(x))
        for k, v in kach.items():
            json.dump(v, open(os.path.join(WEB, lvl, k + ".json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
        print(lvl, len(kach), "Kacheln,", sum(len(v) for v in kach.values()), "Orte")
    print("l0", len(l0), "Orte")

    # 2. Wasserpunkte
    punkte = []
    # Küste: Orte ab 2 000 Einwohnern mit Meer in 2–6 km; Meerespunkt 10 km vor der Küste in Richtung Meer
    km_lat = 1 / 111.2
    gewaehlt = []
    for x in orte:
        if x["population"] < 2000:
            break
        la, lo = x["latitude"], x["longitude"]
        km_lon = 1 / (111.2 * math.cos(math.radians(la)))
        best = None
        for wi in range(16):
            a = wi * math.pi / 8
            dla, dlo = math.cos(a) * km_lat, math.sin(a) * km_lon
            if all(not globe.is_land(la + dla * d, lo + dlo * d) for d in (4, 7, 10, 14)) and not globe.is_land(la + dla * 2.5, lo + dlo * 2.5):
                best = (la + dla * 10, lo + dlo * 10)
                break
        if best is None:
            continue
        if any((la - g[0]) ** 2 + ((lo - g[1]) * math.cos(math.radians(la))) ** 2 < (12 * km_lat) ** 2 for g in gewaehlt):
            continue
        gewaehlt.append((la, lo))
        rang = 1 if x["population"] >= 100000 else 2 if x["population"] >= 20000 else 3
        punkte.append({"n": name_de(x), "la": round(la, 4), "lo": round(lo, 4), "a": "meer", "r": rang,
                       "p": [round(best[0], 3), round(best[1], 3)], "ew": int(x["population"])})
    print("Küstenorte:", len(punkte))
    for n, la, lo, r in SEEN:
        punkte.append({"n": n, "la": la, "lo": lo, "a": "see", "r": r})
    nach_name = {}
    for x in orte:
        nach_name.setdefault((x["name"], x["countrycode"]), x)
    fehlt = []
    for fl, st, cc in FLUESSE:
        x = nach_name.get((st, cc))
        if x is None:
            fehlt.append((st, cc))
            continue
        rang = 1 if x["population"] >= 300000 else 2 if x["population"] >= 80000 else 3
        punkte.append({"n": "%s (%s)" % (fl, name_de(x)), "la": round(x["latitude"], 4), "lo": round(x["longitude"], 4), "a": "fluss", "r": rang})
    if fehlt:
        print("Fluss-Städte nicht gefunden:", fehlt)
    print("Wasserpunkte:", len(punkte), {a: sum(p["a"] == a for p in punkte) for a in ("meer", "see", "fluss")})
    json.dump(punkte, open(os.path.join(HERE, "wasser_punkte.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    main()
