// Testumgebung: rendert die Satellitenebene ohne MapLibre auf eine Leinwand
window.satTest = async function (opt) {
  const W = opt.w || 800, H = opt.h || 560;
  let cv = document.getElementById('satcv');
  if (cv) cv.remove();
  cv = document.createElement('canvas'); cv.id = 'satcv'; cv.width = W; cv.height = H;
  cv.style = 'position:fixed;left:0;top:0;z-index:99999;background:' + (opt.bg || '#5c7630');
  document.body.appendChild(cv);
  const gl = cv.getContext(opt.gl1 ? 'webgl' : 'webgl2', { premultipliedAlpha: true }) || cv.getContext('webgl');
  const mxf = lo => (lo + 180) / 360, myf = la => (1 - Math.log(Math.tan(Math.PI / 4 + la * Math.PI / 360)) / Math.PI) / 2;
  const z = opt.zoom, c = { lng: opt.lon, lat: opt.lat };
  const welt = 512 * Math.pow(2, z);
  const cx = mxf(c.lng), cy = myf(c.lat);
  // Matrix: Mercator -> Clip
  const sx = 2 * welt / W, sy = -2 * welt / H;
  const m = new Float32Array([sx, 0, 0, 0, 0, sy, 0, 0, 0, 0, 1, 0, -cx * sx, -cy * sy, 0, 1]);
  const fake = { getZoom: () => z, getCenter: () => c, triggerRepaint: () => {} };
  const S = SatSchicht(fake);
  S.layer.onAdd(fake, gl);
  // künstliche Datentextur: Felder nach Funktion
  const tw = 200, th = 200, t = document.createElement('canvas'); t.width = tw; t.height = th * 2;
  const x = t.getContext('2d'); const id = x.createImageData(tw, th * 2);
  for (let j = 0; j < th; j++) for (let i = 0; i < tw; i++) {
    const u = i / tw, v = j / th, f = opt.feld(u, v);
    const o = (j * tw + i) * 4; id.data[o] = f[0] * 255; id.data[o + 1] = f[1] * 255; id.data[o + 2] = f[2] * 255; id.data[o + 3] = 255;
    const o2 = ((j + th) * tw + i) * 4; id.data[o2] = f[3] * 255; id.data[o2 + 3] = 255;
  }
  x.putImageData(id, 0, 0);
  const url = t.toDataURL();
  const b = opt.box; // [[lon0,lat1],[lon1,lat1],[lon1,lat0],[lon0,lat0]]
  await S.setze(url, b, null, null, new Date(opt.zeit));
  gl.viewport(0, 0, W, H); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
  const t0 = performance.now();
  S.layer.render(gl, m);
  gl.finish();
  return { ms: Math.round(performance.now() - t0), ok: S.ok(), err: gl.getError(), webgl2: gl instanceof WebGL2RenderingContext };
};
