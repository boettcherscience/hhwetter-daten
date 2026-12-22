window.wTest = async function (opt) {
  const W = opt.w || 840, H = opt.h || 560;
  let cv = document.getElementById(opt.id || 'satcv'); if (cv) cv.remove();
  cv = document.createElement('canvas'); cv.id = opt.id || 'satcv'; cv.width = W; cv.height = H;
  cv.style = 'position:fixed;left:' + (opt.left || 0) + 'px;top:' + (opt.top || 0) + 'px;z-index:99999;background:#5c7630';
  document.body.appendChild(cv);
  const gl = cv.getContext('webgl2', { premultipliedAlpha: true });
  const mxf = lo => (lo + 180) / 360, myf = la => (1 - Math.log(Math.tan(Math.PI / 4 + la * Math.PI / 360)) / Math.PI) / 2;
  const z = opt.zoom, c = { lng: opt.lon, lat: opt.lat }, welt = 512 * Math.pow(2, z), cx = mxf(c.lng), cy = myf(c.lat);
  const sx = 2 * welt / W, sy = -2 * welt / H;
  const m = new Float32Array([sx, 0, 0, 0, 0, sy, 0, 0, 0, 0, 1, 0, -cx * sx, -cy * sy, 0, 1]);
  const fake = { getZoom: () => z, getCenter: () => c, triggerRepaint: () => {} };
  const S = WolkenSchicht(fake); S.layer.onAdd(fake, gl); S.variante(opt.v);
  let url = opt.url;
  if (!url) {
    const tw = 100, th = 100, t = document.createElement('canvas'); t.width = tw; t.height = th; const x = t.getContext('2d'); const id = x.createImageData(tw, th);
    for (let j = 0; j < th; j++) for (let i = 0; i < tw; i++) { const f = opt.feld(i / tw, j / th), o = (j * tw + i) * 4; id.data[o] = f[0] * 255; id.data[o + 1] = f[1] * 255; id.data[o + 3] = 255; }
    x.putImageData(id, 0, 0); url = t.toDataURL();
  }
  await S.setze(url, opt.box, null, null, new Date(opt.zeit));
  gl.viewport(0, 0, W, H); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); S.layer.render(gl, m);
  return { ok: S.ok(), err: gl.getError() };
};
