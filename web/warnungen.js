/* Warnungen für einen Ort: DWD (Gemeinde), Sturmflut (Pegel der WSV, gemessen), Lawinen (EAWS).
 * Gemeinsam genutzt von der Hauptkarte und der DKG-Ansicht. Ergebnis: [{ st 1–4, farbe, extrem, text }], stärkste zuerst. */
(() => {
  const uhr = d => d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit', timeZone: 'Europe/Berlin' });
  const HHW = { uhr };
  const zeitTxt = s => { const d = new Date(s); return isNaN(d) ? '' : d.toLocaleDateString('de-DE', { weekday: 'short', timeZone: 'Europe/Berlin' }) + ' ' + uhr(d) + ' Uhr'; };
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
      text: s[1].charAt(0).toUpperCase() + s[1].slice(1) + ': Pegel ' + st.n.charAt(0) + st.n.slice(1).toLowerCase() + ' ' + m + ' m über ' + (st.ost ? 'Mittelwasser' : 'mittlerem Hochwasser') + ' (gemessen ' + uhr(new Date(st.t)) + ' Uhr, WSV)' }];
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
  window.HHWWARN = {
    liste: async o => {
      const [a, b, c] = await Promise.all([dwd(o).catch(() => []), sturmflut(o).catch(() => []), lawine(o).catch(() => [])]);
      return [...b, ...c, ...a].sort((x, y) => y.st - x.st);
    }
  };
})();
