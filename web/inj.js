function orteMinimum(erzwingen) {
  if (!orte.length || !meta) return;
  const z = map.getZoom(), b = map.getBounds(), W = map.getCanvas().clientWidth || 800;
  const abst = Math.max(55, Math.min(100, W / 12));
  const stufeVon = o => o.gruppe === 'hamburg' ? 4 : o.prio;
  const sicht = orte.filter(o => b.contains([o.lon, o.lat]));
  const aktiv = sicht.filter(o => z >= STUFE_MINZOOM[stufeVon(o)]);
  const neu = new Set();
  const gew = aktiv.map(o => map.project([o.lon, o.lat]));
  if (aktiv.length < MIN_ORTE) {
    const kand = sicht.filter(o => z < STUFE_MINZOOM[stufeVon(o)]).sort((a, c) => (a.prio || 9) - (c.prio || 9));
    for (const o of kand) {
      if (aktiv.length + neu.size >= MIN_ORTE) break;
      const p = map.project([o.lon, o.lat]);
      if (gew.every(q => Math.hypot(q.x - p.x, q.y - p.y) >= abst)) { neu.add(o.name); gew.push(p); }
    }
  }
  // Ortsverzeichnis
  const gaz = [];
  if (aktiv.length + neu.size < MIN_ORTE && GAZ0) {
    const kand = [...GAZ0];
    for (const lvl of ['l1', 'l2']) for (const v of GAZK[lvl].values()) for (const o of v) kand.push(o);
    const imBild = kand.filter(o => b.contains([o[2], o[1]])).sort((x, y) => y[3] - x[3]);
    const eigene = orte.map(o => [o.lat, o.lon]);
    for (const o of imBild) {
      if (aktiv.length + neu.size + gaz.length >= MIN_ORTE) break;
      if (eigene.some(e => Math.abs(e[0] - o[1]) < 0.03 && Math.abs(e[1] - o[2]) < 0.045)) continue;   // schon als eigener Ort da
      const p = map.project([o[2], o[1]]);
      if (verdeckt(p)) continue;
      if (!gew.every(q => Math.hypot(q.x - p.x, q.y - p.y) >= abst)) continue;
      const w = wxWert(o[1], o[2]);
      if (!w) continue;
      gew.push(p); gaz.push({ name: o[0], lat: o[1], lon: o[2], t: w.t, z: w.z });
    }
  }
  // Kleinste Orte (Dörfer, Weiler, Ortsteile) direkt aus den OpenStreetMap-Kartenkacheln
  if (aktiv.length + neu.size + gaz.length < MIN_ORTE && z >= 8) {
    const rang = { city: 0, town: 1, village: 2, suburb: 3, hamlet: 4, quarter: 4, neighbourhood: 5, isolated_dwelling: 6, locality: 6 };
    let osm = [];
    try { osm = map.querySourceFeatures('osm', { sourceLayer: 'place' }); } catch (e) { osm = []; }
    const eigene = orte.map(o => [o.lat, o.lon]), namen = new Set(gaz.map(g => g.name));
    const liste = osm.filter(f => f.geometry && f.geometry.type === 'Point' && rang[f.properties.class] !== undefined)
      .map(f => ({ name: f.properties['name:de'] || f.properties.name, lon: f.geometry.coordinates[0], lat: f.geometry.coordinates[1],
        r: rang[f.properties.class], rk: f.properties.rank || 99 }))
      .filter(o => o.name && b.contains([o.lon, o.lat])).sort((x, y) => (x.r - y.r) || (x.rk - y.rk));
    for (const fak of [1, 0.7]) {                 // notfalls mit etwas engerem Abstand ein zweiter Durchgang
      for (const o of liste) {
        if (aktiv.length + neu.size + gaz.length >= MIN_ORTE) break;
        if (namen.has(o.name)) continue;
        if (eigene.some(e => Math.abs(e[0] - o.lat) < 0.01 && Math.abs(e[1] - o.lon) < 0.015)) continue;
        const p = map.project([o.lon, o.lat]);
        if (verdeckt(p) || !gew.every(q => Math.hypot(q.x - p.x, q.y - p.y) >= abst * fak)) continue;
        const w = wxWert(o.lat, o.lon);
        if (!w) continue;
        namen.add(o.name); gew.push(p); gaz.push({ name: o.name, lat: o.lat, lon: o.lon, t: w.t, z: w.z });
      }
    }
  }
  const gleich = neu.size === EXTRA.size && [...neu].every(n => EXTRA.has(n)) &&
    gaz.length === GAZWAHL.length && gaz.every((g, i) => g.name === GAZWAHL[i].name && g.t === GAZWAHL[i].t && g.z === GAZWAHL[i].z);
  if (!gleich || erzwingen) {
    EXTRA.clear(); neu.forEach(n => EXTRA.add(n)); GAZWAHL = gaz;
    if (map.getSource('orte')) map.getSource('orte').setData(orteDaten());
  }
}

// Rechtecke der gerade gezeichneten Ortsbeschriftungen (Name + Wetterzeile, zentriert)
function ortKaesten() {
  const ids = ['orte-1', 'orte-2', 'orte-3', 'orte-hh', 'orte-x'].filter(l => map.getLayer(l));
  let f = [];
  try { f = map.queryRenderedFeatures({ layers: ids }); } catch (e) { f = []; }
  return f.map(x => { const q = map.project(x.geometry.coordinates), w = Math.max(70, String(x.properties.name).length * 7.5) / 2 + 6;
    return [q.x - w, q.y - 22, q.x + w, q.y + 22]; });
}
var WASSER_ART = { ocean: 'meer', sea: 'meer', bay: 'meer', lake: 'see', pond: 'see', reservoir: 'see', lagoon: 'meer', river: 'fluss', canal: 'fluss', dock: 'meer' };
// Temperatur an einem Wasserpunkt aus den nächsten Messpunkten (gleiche Art, sonst Meer in Küstennähe)
function wasserSchaetzung(lon, lat, art) {
  const km = w => kmAbst({ lat, lon }, { lat: w.la, lon: w.lo });
  const versuch = (arten, max) => {
    const n = WASSER.filter(w => arten.includes(w.a)).map(w => [km(w), w]).filter(x => x[0] <= max).sort((x, y) => x[0] - y[0]).slice(0, 3);
    if (!n.length) return null;
    let s = 0, g = 0; for (const [d, w] of n) { const k = 1 / Math.max(1, d) ** 2; s += k * w.t; g += k; }
    return s / g;
  };
  return art === 'meer' ? versuch(['meer'], 90) : (versuch([art], art === 'see' ? 25 : 60) ?? versuch(['meer'], 30));
}
function wasserAuswahl() {
  if (!map.getSource('wasser') || !WASSER.length) return;
  const b = map.getBounds(), W = map.getCanvas().clientWidth || 800, H = map.getCanvas().clientHeight || 600, z = map.getZoom();
  const abst = Math.max(60, Math.min(110, W / 10)), orteK = ortKaesten();
  // Kasten der Wasser-Beschriftung (Kreis + Name rechts daneben)
  const kasten = (p, name) => [p.x - 15, p.y - 13, p.x + 22 + name.length * 6.6, p.y + 13];
  const frei = k => orteK.every(o => k[2] < o[0] || k[0] > o[2] || k[3] < o[1] || k[1] > o[3]);
  const VERSATZ = [[0, 0], [0, 34], [0, -34], [0, 60], [0, -60], [-50, 0], [-40, 40], [-40, -40], [40, 40], [40, -40]];
  const gew = [], wahl = [];
  // Platz für einen Punkt suchen: notfalls etwas versetzt, damit keine Ortsbeschriftung überdeckt wird
  const platz = (w, name, zwingend, weit) => {
    const p0 = map.project([w.lo, w.la]);
    for (const [dx, dy] of zwingend ? [[0, 0]] : VERSATZ) {
      const p = { x: p0.x + dx, y: p0.y + dy };
      if (p.x < 10 || p.y < 10 || p.x > W - 60 || p.y > H - 10 || verdeckt(p)) continue;
      if (!gew.every(q => Math.hypot(q.x - p.x, q.y - p.y) >= abst * (weit || 1))) continue;
      if (!frei(kasten(p, name))) continue;
      return p;
    }
    return null;
  };
  const nimm = (w, name, zwingend, weit) => {
    const p = platz(w, name, zwingend, weit);
    if (!p) return false;
    const ll = map.unproject([p.x, p.y]);
    gew.push(p); wahl.push({ lo: ll.lng, la: ll.lat, t: w.t, name }); return true;
  };
  const sicht = WASSER.filter(w => b.contains([w.lo, w.la]));
  const nachArt = { meer: [], see: [], fluss: [] };
  for (const w of sicht) (nachArt[w.a] || nachArt.see).push(w);
  for (const k in nachArt) nachArt[k].sort((x, y) => (x.r - y.r) || (y.ew || 0) - (x.ew || 0));
  let runde = true;
  while (wahl.length < 10 && runde) {             // reihum je Art den nächsten passenden Punkt nehmen
    runde = false;
    for (const k of ['meer', 'see', 'fluss']) {
      const l = nachArt[k];
      while (l.length) {
        const w = l.shift();
        if (nimm(w, w.n + (w.g ? ' (geschätzt)' : ''))) { runde = true; break; }
      }
      if (wahl.length >= 10) break;
    }
  }
  // Ab Zoom 10: mit Wasserflächen der Karte auffüllen, Wert aus den nächsten Messpunkten interpoliert
  if (z >= 10 && wahl.length < 5 && map.getLayer('water')) {
    const schritt = Math.max(45, Math.min(W, H) / 9), kand = [];
    for (let y = schritt / 2; y < H; y += schritt) for (let x = schritt / 2; x < W - 60; x += schritt) {
      let f = [];
      try { f = map.queryRenderedFeatures([x, y], { layers: ['water'] }); } catch (e) { f = []; }
      if (!f.length) continue;
      const art = WASSER_ART[f[0].properties.class] || 'see';
      if (f[0].properties.class === 'swimming_pool') continue;
      kand.push({ x, y, art, m: Math.abs(x - W / 2) + Math.abs(y - H / 2) });
    }
    kand.sort((a, c) => a.m - c.m);
    const wort = { meer: 'Meer', see: 'See', fluss: 'Fluss' };
    for (const weit of [1.7, 1]) for (const k of kand) {   // erst weit verteilt, dann enger auffüllen
      if (wahl.length >= 6) break;
      const ll = map.unproject([k.x, k.y]);
      if (k.t === undefined) k.t = wasserSchaetzung(ll.lng, ll.lat, k.art);
      if (k.t == null || k.genommen) continue;
      if (nimm({ lo: ll.lng, la: ll.lat, t: k.t }, wort[k.art] + ' (interpoliert)', true, weit)) k.genommen = true;
    }
  }
  map.getSource('wasser').setData({ type: 'FeatureCollection', features: wahl.map(w => ({ type: 'Feature',
    geometry: { type: 'Point', coordinates: [w.lo, w.la] },
    properties: { t: Math.round(w.t) + '°', name: w.name } })) });
}

window.orteMinimum=orteMinimum;window.wasserAuswahl=wasserAuswahl;window.wasserSchaetzung=wasserSchaetzung;