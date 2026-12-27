/* Mitgliederansicht der DKG: eigener Ort und bis zu 8 Favoriten.
 * Der Startort kommt von der einbettenden Seite (postMessage), sonst wählt das Mitglied ihn selbst.
 * Gespeichert wird im Browser: auf der Clubseite, oder ersatzweise hier. */
(() => {
  const { map } = HHW, MAX = 8, ELTERN = ['https://klimaklub.clubdesk.com'];
  const KARTE = { lon0: -23.5, lon1: 45, lat0: 29.5, lat1: 70.5 };        // Gebiet mit Wetterdaten (Europa)
  const el = (tag, attr = {}, ...kinder) => { const e = document.createElement(tag); for (const k in attr) k === 'text' ? e.textContent = attr[k] : k.startsWith('on') ? e[k] = attr[k] : e.setAttribute(k, attr[k]); e.append(...kinder); return e; };
  let heim = null, favs = [], neu = null, eltern = null, pinHeim = null, meldTimer = 0, heimAusDaten = false, zu = innerWidth <= 700;

  // ---- Aufbau ----
  const EXTERN = new URLSearchParams(location.search).get('suche') === 'extern';      // Suchfeld sitzt in der Kopfleiste der Clubseite
  const h1 = el('h1', { text: 'Aktuelles Wetter', class: 'nurvorlesen' });
  const feld = el('input', { type: 'search', placeholder: 'Ort suchen, auch im Ausland', 'aria-label': 'Ort suchen', maxlength: '80' });
  const kopf = el('div', { id: 'mkopf' }, el('form', { role: 'search', autocomplete: 'off', onsubmit: ev => { ev.preventDefault(); suchen(feld.value); } }, feld, el('button', { type: 'submit', text: 'Suchen' })));
  const karten = el('div', { id: 'mkarten' }), meld = el('div', { id: 'mmeld', role: 'status', hidden: '' });
  const warnz = el('div', { id: 'mwarn', hidden: '', role: 'status', 'aria-live': 'polite' });
  document.body.prepend(h1, kopf, warnz, karten, meld);
  // Zoom und Startknopf oben links über den Orten: + ⌂ −
  const nav = el('div', { id: 'mnav', role: 'group', 'aria-label': 'Kartenausschnitt' });
  for (const id of ['zplus', 'home', 'zminus']) { const b = document.getElementById(id); if (b) nav.append(b); }
  document.body.append(nav);
  kopf.hidden = EXTERN;
  document.body.append(el('div', { id: 'mquelle' }));
  document.getElementById('mquelle').innerHTML = 'Wetterdaten: Deutscher Wetterdienst, bearbeitet · enthält veränderte EUMETSAT-Meteosat-Daten · © <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap-Mitwirkende</a> · OpenFreeMap · Ortssuche: Nominatim';
  const leg = document.getElementById('legende'), knopf = el('button', { id: 'mebenen', type: 'button', 'aria-expanded': 'false', text: 'Ebenen und Legende ▾' });
  leg.classList.add('mzu'); leg.prepend(knopf);
  knopf.onclick = () => { const zu = leg.classList.toggle('mzu'); knopf.setAttribute('aria-expanded', !zu); knopf.textContent = 'Ebenen und Legende ' + (zu ? '▾' : '▴'); };
  document.getElementById('home').title = 'Jetzt und eigener Ort'; document.getElementById('home').setAttribute('aria-label', 'Zurück zu jetzt und zum eigenen Ort');
  new ResizeObserver(() => { const m = document.getElementById('map'); document.body.style.setProperty('--kopfhoehe', m.offsetTop + 'px'); document.body.style.setProperty('--fusshoehe', (document.body.clientHeight - m.offsetTop - m.offsetHeight) + 'px'); map.resize(); }).observe(document.getElementById('map'));

  function melden(t) { clearTimeout(meldTimer); meld.textContent = t || ''; meld.hidden = !t; if (t) meldTimer = setTimeout(() => { meld.hidden = true; }, 9000); }

  // ---- Ortssuche (Nominatim, höchstens eine Anfrage je Sekunde, Ergebnisse bleiben im Speicher) ----
  let letzte = 0; const merk = new Map();
  async function finden(q) {
    if (merk.has(q)) return merk.get(q);
    const wart = letzte + 1100 - Date.now(); letzte = Math.max(Date.now(), letzte + 1100);
    if (wart > 0) await new Promise(r => setTimeout(r, wart));
    const r = await fetch('https://nominatim.openstreetmap.org/search?format=json&limit=1&addressdetails=1&accept-language=de&q=' + encodeURIComponent(q));
    if (!r.ok) throw new Error(r.status);
    const d = (await r.json())[0]; let o = null;
    if (d) {
      const a = d.address || {}, name = a.city || a.town || a.village || a.municipality || a.hamlet || d.name || d.display_name.split(',')[0];
      const teil = d.name && !/^\d/.test(d.name) && d.name !== name && ['suburb', 'quarter', 'neighbourhood', 'borough', 'city_district', 'island', 'peak', 'village', 'hamlet'].includes(d.addresstype) ? d.name : '';
      o = { name: teil || name, land: (a.country_code || '').toUpperCase(), lat: +(+d.lat).toFixed(4), lon: +(+d.lon).toFixed(4) };
    }
    merk.set(q, o); return o;
  }
  const drin = o => o.lon >= KARTE.lon0 && o.lon <= KARTE.lon1 && o.lat >= KARTE.lat0 && o.lat <= KARTE.lat1;
  const gleich = (a, b) => a && b && Math.abs(a.lat - b.lat) < 0.01 && Math.abs(a.lon - b.lon) < 0.015;
  const titel = o => o.name + (o.land && o.land !== 'DE' ? ' (' + o.land + ')' : '');
  const gueltig = o => o && typeof o.name === 'string' && isFinite(o.lat) && isFinite(o.lon) && drin(o) ? { name: o.name.slice(0, 60), land: String(o.land || '').slice(0, 2), lat: +o.lat, lon: +o.lon } : null;

  // etwa 25 km Umkreis (höhere Zoomstufe); der gewählte Ort wird markiert und bestimmt die Warnzeile
  let fokus = null, pinWahl = null;
  function hin(o, dauer = 1200) {
    const dy = 25 / 111, dx = dy / Math.cos(o.lat * Math.PI / 180);
    const links = innerWidth > 700 ? karten.offsetWidth + 20 : 0;                      // Ort mittig neben der Ortsspalte
    map.fitBounds([[o.lon - dx, o.lat - dy], [o.lon + dx, o.lat + dy]], { duration: dauer, maxZoom: 11, padding: { left: links, right: 0, top: 0, bottom: 0 } });
    fokus = o; markieren(o); warnzeile();
  }
  function markieren(o) {
    if (pinWahl) { pinWahl.remove(); pinWahl = null; }
    if (heim && gleich(o, heim)) return;                       // der eigene Ort hat schon seine Nadel
    const p = el('div', { class: 'mwahl', role: 'img', 'aria-label': 'Gewählter Ort: ' + titel(o) });
    p.innerHTML = '<svg width="20" height="27" viewBox="0 0 22 30"><path d="M11 29C11 29 21 17 21 11A10 10 0 1 0 1 11C1 17 11 29 11 29Z" fill="#B7D3EF" stroke="#0F304E" stroke-width="1.8"/><circle cx="11" cy="11" r="3.6" fill="#0F304E"/></svg>';
    p.append(el('span', { text: titel(o) }));
    pinWahl = new maplibregl.Marker({ element: p, anchor: 'bottom' }).setLngLat([o.lon, o.lat]).addTo(map);
  }
  HHW.heimweg = () => { if (!heim) return false; hin(heim, 800); return true; };

  async function suchen(text) {
    const q = String(text || '').trim().slice(0, 80); if (!q) return; melden('');
    try {
      const o = await finden(q);
      if (!o) return melden('Der Ort wurde nicht gefunden. Vielleicht hilft die Postleitzahl oder das Land dazu.');
      if (!drin(o)) return melden(titel(o) + ' liegt außerhalb der Karte. Wetterdaten gibt es hier für Europa.');
      feld.value = ''; feld.blur();
      if (!heim) { setzeHeim(o); sichern(); return; }
      neu = gleich(o, heim) || favs.some(f => gleich(f, o)) ? null : o;
      zeichnen(); hin(o); karten.scrollTop = 0;
    } catch (e) { melden('Die Ortssuche ist gerade nicht erreichbar. Bitte später noch einmal versuchen.'); }
  }

  // ---- Anzeige ----
  function setzeHeim(o, ausDaten = false) {
    heim = o; heimAusDaten = ausDaten;
    if (pinHeim) pinHeim.remove();
    const p = el('div', { class: 'mpin', role: 'img', 'aria-label': 'Eigener Ort: ' + titel(o) });
    p.innerHTML = '<svg width="22" height="30" viewBox="0 0 22 30"><path d="M11 29C11 29 21 17 21 11A10 10 0 1 0 1 11C1 17 11 29 11 29Z" fill="#DA9825" stroke="#0F304E" stroke-width="1.6"/><circle cx="11" cy="11" r="3.8" fill="#0F304E"/></svg>';
    p.append(el('span', { text: titel(o) }));
    pinHeim = new maplibregl.Marker({ element: p, anchor: 'bottom' }).setLngLat([o.lon, o.lat]).addTo(map);
    zeichnen(); hin(o, 0);
  }
  const grad = t => (Math.round(t) || 0) + '°';
  // Ortspunkt der Karte zum Ort (einmal je Ort nachgeladen), damit Spalte und Karte denselben Wert zeigen
  const punkte = new Map();
  function wert(o) {
    if (!HHW.bereit()) return null;
    const k = o.lat + '_' + o.lon;
    if (!punkte.has(k)) { punkte.set(k, null); HHW.ortspunkt(o.lat, o.lon, o.name).then(p => { if (p) { punkte.set(k, p); zeichnen(); } }).catch(() => {}); }
    return HHW.wert(o.lat, o.lon, punkte.get(k), o.name);
  }
  function karte(o, art, i) {
    const w = wert(o), t = el('span', { class: 't', text: w ? grad(w.t) : '–' });
    if (w) t.style.background = HHW.farbe(w.t);
    if (w) { const c = HHW.farbe(w.t).match(/[0-9a-f]{2}/gi).map(x => parseInt(x, 16)); if (0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2] < 140) t.style.color = '#fff'; }
    const wa = HHW.wasser ? HHW.wasser(o.lat, o.lon) : null;
    const zus = [];
    if (wa) zus.push('Wasser ' + grad(wa.t) + ' ' + String(wa.n).split(' (')[0]);
    if (w) zus.push('Schnee ' + (w.s > 0 ? Math.round(w.s) + ' cm' : '0 cm'));
    const wl = warnungen(o), extrem = wl.some(x => x.extrem);
    const name = el('span', { class: 'n', text: titel(o) });
    if (extrem) name.prepend(el('b', { class: 'warn', text: '⚠ ', title: 'Warnung vor extremem Wetter', 'aria-label': 'Warnung vor extremem Wetter:' }));
    else if (wl.length) name.prepend(el('b', { class: 'warn klein', text: '● ', style: 'color:' + wl[0].farbe, title: 'Warnung', 'aria-label': 'Warnung:' }));
    const k = el('div', { class: 'o ' + art }, el('button', { class: 'z', type: 'button', title: titel(o) + ' auf der Karte zeigen' + (wl.length ? ' · ' + wl.map(x => x.text).join(' · ') : ''), onclick: () => hin(o) },
      t, el('span', { class: 'nw' }, name, el('span', { class: 'w', text: w ? w.z || '' : 'wird geladen …' }),
        ...zus.map(z => el('span', { class: 'x2', text: z })))));
    pruefen(o);
    if (art === 'fav') k.append(el('button', { class: 'x', type: 'button', title: 'Favorit entfernen', 'aria-label': titel(o) + ' aus den Favoriten entfernen', text: '×', onclick: () => { favs.splice(i, 1); sichern(); zeichnen(); } }));
    if (art === 'neu') k.append(el('button', { class: 'x', type: 'button', title: 'Schließen', 'aria-label': 'Suchergebnis schließen', text: '×', onclick: () => { if (fokus && gleich(fokus, neu)) { fokus = null; if (pinWahl) { pinWahl.remove(); pinWahl = null; } warnzeile(); } neu = null; zeichnen(); } }),
      el('button', { class: 'merk', type: 'button', text: '☆ Merken', title: 'Als Favorit merken', onclick: () => {
        if (favs.length >= MAX) return melden('Es sind schon ' + MAX + ' Favoriten gespeichert. Mit × lässt sich einer entfernen, dann ist wieder Platz.');
        favs.push(neu); neu = null; zu = false; sichern(); zeichnen(); } }));
    if (art === 'heim' && !heimAusDaten) k.append(el('button', { class: 'x', type: 'button', title: 'Eigenen Ort ändern', 'aria-label': 'Eigenen Ort ändern', text: '✎', onclick: () => { heim = null; fokus = null; if (pinHeim) pinHeim.remove(); if (pinWahl) { pinWahl.remove(); pinWahl = null; } warnzeile(); zeichnen(); if (EXTERN && eltern) parent.postMessage({ typ: 'dkg-wetter-suchfeld' }, eltern); else feld.focus(); } }));
    return k;
  }
  function zeichnen() {
    const w = heim ? wert(heim) : null, z = HHW.zeit();
    const wann = z ? new Date(z).toLocaleDateString('de-DE', { weekday: 'long', timeZone: 'Europe/Berlin' }) + ', ' + HHW.uhr(new Date(z)) + ' Uhr' : '';
    h1.textContent = !heim ? 'Aktuelles Wetter' : (z ? 'Wetter in ' + titel(heim) + ' am ' + wann : 'Aktuelles Wetter in ' + titel(heim)) + (w ? ': ' + (w.z ? w.z + ', ' : '') + grad(w.t) : '');
    const l = [];
    if (heim) l.push(karte(heim, 'heim')); else l.push(el('div', { class: 'hinweis', text: 'Bitte oben den eigenen Ort suchen. Er erscheint dann bei jedem Besuch zuerst.' }));
    if (neu) l.push(karte(neu, 'neu'));
    if (!zu) favs.forEach((f, i) => l.push(karte(f, 'fav', i)));
    if (favs.length) l.push(el('button', { class: 'klapp', type: 'button', 'aria-expanded': String(!zu), text: zu ? 'Favoriten zeigen (' + favs.length + ') ▾' : 'Favoriten ausblenden ▴', onclick: () => { zu = !zu; zeichnen(); } }));
    else if (heim && !neu) l.push(el('div', { class: 'hinweis', text: 'Weitere Orte suchen und als Favoriten merken, bis zu ' + MAX + '.' }));
    const y = karten.scrollTop; karten.replaceChildren(...l); karten.scrollTop = y;
  }
  addEventListener('hhw-wetter', zeichnen);

  // ---- Warnungen: DWD (Gemeinde), Sturmflut (Pegel der WSV, gemessen), Lawinen (EAWS) ----
  const WARN = new Map(), LAUF = new Map(), ALT = 10 * 60 * 1000;
  const schl = o => o.lat.toFixed(3) + '_' + o.lon.toFixed(3);
  const warnungen = o => (WARN.get(schl(o)) || { l: [] }).l;
  const zeitTxt = s => { const d = new Date(s); return isNaN(d) ? '' : d.toLocaleDateString('de-DE', { weekday: 'short', timeZone: 'Europe/Berlin' }) + ' ' + HHW.uhr(d) + ' Uhr'; };
  const kmZw = (a, b, c, d) => 111.2 * Math.hypot(a - c, (b - d) * Math.cos(a * Math.PI / 180));
  const DWD_F = { Minor: '#ffe14d', Moderate: '#ff9b1a', Severe: '#e5322d', Extreme: '#9e1a6b' }, DWD_S = { Minor: 1, Moderate: 2, Severe: 3, Extreme: 4 };
  async function dwd(o) {
    if ((o.land && o.land !== 'DE') || o.lon < 5.5 || o.lon > 15.5 || o.lat < 47 || o.lat > 55.3) return [];
    const u = 'https://maps.dwd.de/geoserver/dwd/ows?service=WFS&version=2.0.0&request=GetFeature&outputFormat=application/json&typeName=dwd:Warnungen_Gemeinden' +
      '&propertyName=HEADLINE,SEVERITY,EVENT,ONSET,EXPIRES&CQL_FILTER=' + encodeURIComponent('INTERSECTS(THE_GEOM,POINT(' + o.lat + ' ' + o.lon + '))');
    const d = await (await fetch(u, { cache: 'no-store' })).json(), gesehen = new Set(), l = [];
    for (const f of d.features || []) {
      const p = f.properties || {}, k = p.EVENT + p.ONSET; if (gesehen.has(k)) continue; gesehen.add(k);
      const st = DWD_S[p.SEVERITY] || 1;
      l.push({ st, farbe: DWD_F[p.SEVERITY] || DWD_F.Minor, extrem: st >= 3, text: String(p.HEADLINE || 'Wetterwarnung') + (p.ONSET && new Date(p.ONSET) > Date.now() ? ', ab ' + zeitTxt(p.ONSET) : '') + (p.EXPIRES ? ', bis ' + zeitTxt(p.EXPIRES) : '') + ' (DWD)' });
    }
    return l;
  }
  let PEGEL = null;
  function pegelLaden() {
    if (!PEGEL) PEGEL = fetch('https://www.pegelonline.wsv.de/webservices/rest-api/v2/stations.json?timeseries=W&includeTimeseries=true&includeCurrentMeasurement=true&includeCharacteristicValues=true&latitude=54.2&longitude=10.5&radius=420')
      .then(r => r.json()).then(l => l.map(s => {
        const ts = (s.timeseries || [])[0] || {}, cv = n => ((ts.characteristicValues || []).find(c => c.shortname === n) || {}).value;
        const m = ts.currentMeasurement, ost = /OSTSEE|TRAVE|WARNOW|PEENE|SCHLEI|UECKER|RYCK/.test(s.water && s.water.shortname || '');
        const bezug = cv('MThw') != null ? cv('MThw') : (ost ? cv('MW') : null);
        return m && bezug != null && isFinite(s.latitude) ? { n: s.longname, la: s.latitude, lo: s.longitude, w: m.value, t: m.timestamp, ost: ost && cv('MThw') == null, b: bezug } : null;
      }).filter(Boolean)).catch(() => (PEGEL = null, []));
    return PEGEL;
  }
  async function sturmflut(o) {
    if (o.lat < 53 || o.lon < 6.5 || o.lon > 14.8) return [];
    const st = (await pegelLaden()).filter(p => kmZw(o.lat, o.lon, p.la, p.lo) < 25).sort((a, b) => kmZw(o.lat, o.lon, a.la, a.lo) - kmZw(o.lat, o.lon, b.la, b.lo))[0];
    if (!st) return [];
    const d = st.w - st.b, stufen = st.ost ? [[200, 'sehr schwere Sturmflut', 4], [150, 'schwere Sturmflut', 3], [125, 'mittlere Sturmflut', 2], [100, 'Sturmflut', 1]]
      : [[350, 'sehr schwere Sturmflut', 4], [250, 'schwere Sturmflut', 3], [150, 'Sturmflut', 2]];
    const s = stufen.find(x => d >= x[0]); if (!s) return [];
    const m = (d / 100).toFixed(1).replace('.', ',');
    return [{ st: s[2], farbe: s[2] >= 3 ? '#e5322d' : '#ff9b1a', extrem: s[2] >= 3,
      text: s[1].charAt(0).toUpperCase() + s[1].slice(1) + ': Pegel ' + st.n.charAt(0) + st.n.slice(1).toLowerCase() + ' ' + m + ' m über ' + (st.ost ? 'Mittelwasser' : 'mittlerem Hochwasser') + ' (gemessen ' + HHW.uhr(new Date(st.t)) + ' Uhr, WSV)' }];
  }
  // Lawinen: EAWS-Gefahrenstufen je Mikroregion, Regionen werden nur in Gebirgsräumen geladen
  const BERG = [[5, 43.5, 17.5, 48.6], [-2.5, 42, 3.5, 43.4], [4, 58, 32, 71.5], [16.5, 45, 27, 50.3], [-6.8, 56, -2.5, 58.8], [19, 40.5, 26.5, 44.7], [7, 37.5, 16.5, 46], [-24.5, 63, -13, 66.6], [-6, 36.8, -2.5, 37.4]];
  const LAW_F = ['', '#ccff66', '#ffff00', '#ff9900', '#ff0000', '#a00000'], LAW_N = ['', 'gering', 'mäßig', 'erheblich', 'groß', 'sehr groß'];
  let LAWR = null, LAWS = null;
  function lawLaden() {
    if (!LAWS) {
      const tag = v => new Date(Date.now() + v * 864e5).toLocaleDateString('sv-SE', { timeZone: 'Europe/Berlin' });
      const spaet = +new Date().toLocaleString('en-GB', { hour: '2-digit', hour12: false, timeZone: 'Europe/Berlin' }) >= 17;
      LAWS = (async () => { for (const t of (spaet ? [tag(1), tag(0)] : [tag(0), tag(-1)])) { try { const r = await fetch('https://static.avalanche.report/eaws_bulletins/' + t + '/' + t + '.ratings.json'); if (r.ok) return (await r.json()).maxDangerRatings || {}; } catch (e) { /* nächster Tag */ } } return {}; })();
      LAWR = fetch('https://regions.avalanches.org/micro-regions.geojson').then(r => r.json()).then(g => g.features.map(f => {
        const c = f.geometry ? (f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates) : [];
        let b = [180, 90, -180, -90]; for (const pg of c) for (const [x, y] of pg[0]) { b = [Math.min(b[0], x), Math.min(b[1], y), Math.max(b[2], x), Math.max(b[3], y)]; }
        return { id: f.properties.id, c, b };
      })).catch(() => (LAWS = null, []));
    }
    return Promise.all([LAWS, LAWR]);
  }
  const innen = (x, y, ring) => { let i = false; for (let a = 0, b = ring.length - 1; a < ring.length; b = a++) { const [xa, ya] = ring[a], [xb, yb] = ring[b]; if ((ya > y) !== (yb > y) && x < (xb - xa) * (y - ya) / (yb - ya) + xa) i = !i; } return i; };
  async function lawine(o) {
    if (!BERG.some(b => o.lon >= b[0] && o.lon <= b[2] && o.lat >= b[1] && o.lat <= b[3])) return [];
    const [rat, reg] = await lawLaden();
    const r = (reg || []).find(r => o.lon >= r.b[0] && o.lon <= r.b[2] && o.lat >= r.b[1] && o.lat <= r.b[3] && r.c.some(pg => innen(o.lon, o.lat, pg[0]) && !pg.slice(1).some(h => innen(o.lon, o.lat, h))));
    const st = r ? rat[r.id] : 0;
    if (!st || st < 3) return [];
    return [{ st: Math.min(4, st), farbe: LAW_F[st], extrem: st >= 4, text: 'Lawinengefahr Stufe ' + st + ' von 5 (' + LAW_N[st] + ') (EAWS)' }];
  }
  function pruefen(o) {
    const k = schl(o), alt = WARN.get(k);
    if ((alt && Date.now() - alt.t < ALT) || LAUF.has(k)) return;
    LAUF.set(k, Promise.all([dwd(o).catch(() => []), sturmflut(o).catch(() => []), lawine(o).catch(() => [])]).then(([a, b, c]) => {
      const l = [...b, ...c, ...a].sort((x, y) => y.st - x.st);
      const vorher = JSON.stringify((alt || { l: [] }).l);
      WARN.set(k, { l, t: Date.now() }); LAUF.delete(k);
      if (JSON.stringify(l) !== vorher) { zeichnen(); warnzeile(); }
    }));
  }
  let warnOffen = false;
  function warnzeile() {
    const o = fokus || heim, l = o ? warnungen(o) : [];
    const war = !warnz.hidden;
    if (!l.length) { warnz.hidden = true; warnz.replaceChildren(); }
    else {
      const f = l[0].farbe, hell = /^#(ff|cc)/i.test(f);
      warnz.style.background = f; warnz.style.color = hell ? '#1b1205' : '#fff';
      const txt = warnOffen ? l.map(x => x.text).join(' · ') : l[0].text;
      warnz.replaceChildren(el('b', { text: (l[0].extrem ? '⚠ ' : '') + titel(o) + ': ' }), txt,
        l.length > 1 ? el('button', { type: 'button', class: 'mehr', text: warnOffen ? ' weniger' : ' (+' + (l.length - 1) + ' weitere)', onclick: () => { warnOffen = !warnOffen; warnzeile(); } }) : '');
      warnz.classList.toggle('offen', warnOffen);
      warnz.hidden = false;
    }
    if (war !== !warnz.hidden) map.resize();
  }
  setInterval(() => { [heim, neu, ...favs].filter(Boolean).forEach(pruefen); }, ALT + 5000);

  // ---- Speichern und Startdaten ----
  const KEY = 'dkg-wetter';
  function sichern() {
    const d = { heim: heimAusDaten ? null : heim, favoriten: favs };
    if (eltern) parent.postMessage({ typ: 'dkg-wetter-speichern', daten: d }, eltern);
    else try { localStorage.setItem(KEY, JSON.stringify(d)); } catch (e) { /* ohne Speicher */ }
  }
  function uebernehmen(d) {
    d = d && typeof d === 'object' ? d : {};
    favs = (Array.isArray(d.favoriten) ? d.favoriten : []).map(gueltig).filter(Boolean).slice(0, MAX);
    const h = gueltig(d.heim); if (h) setzeHeim(h); else zeichnen();
  }
  // Ort aus den Mitgliedsdaten: { plz, ort, land }
  async function ausDaten(m) {
    const s = k => String(m && m[k] || '').trim().slice(0, 60), plz = s('plz'), ort = s('ort'), land = s('land');
    if (!plz && !ort) return;
    const l = land || (!ort && /^\d{5}$/.test(plz) ? 'Deutschland' : '');
    for (const q of [[plz, ort], [ort]].map(t => t.filter(Boolean).join(' ') + (l ? ', ' + l : '')).filter((q, i, a) => q && !q.startsWith(',') && a.indexOf(q) === i)) {
      try {
        const o = await finden(q); if (!o) continue;
        if (!drin(o)) { melden(titel(o) + ' liegt außerhalb der Karte. Wetterdaten gibt es hier für Europa.'); return; }
        setzeHeim(ort ? { ...o, name: ort } : o, true); return;
      } catch (e) { return melden('Die Ortssuche ist gerade nicht erreichbar.'); }
    }
  }
  let gestartet = false;
  addEventListener('message', ev => {
    if (ev.source !== parent || !ELTERN.includes(ev.origin) || !ev.data) return;
    if (ev.data.typ === 'dkg-wetter-suche') return void suchen(ev.data.text);
    if (ev.data.typ !== 'dkg-wetter-start') return;
    eltern = ev.origin; gestartet = true; uebernehmen(ev.data.daten); ausDaten(ev.data.mitglied);
  });
  if (parent !== window) for (const e of ELTERN) try { parent.postMessage({ typ: 'dkg-wetter-bereit' }, e); } catch (x) { /* andere Seite */ }
  setTimeout(() => { if (gestartet) return; let d = null; try { d = JSON.parse(localStorage.getItem(KEY)); } catch (e) { /* leer */ } uebernehmen(d); }, parent === window ? 0 : 2500);
  zeichnen();
})();
