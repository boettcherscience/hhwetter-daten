vec2 tief(vec2 p, float c, float kv) {
  if (c < 0.01) return vec2(0.0);
  float konvektiv = clamp(kv * 1.4, 0.0, 1.0);
  float n = fbm(p, 2, 17, 0.55, vec2(1.0));
  // Schichtwolken/Stratocumulus: geschlossene Zellen (~15 km) als Textur
  float sc = n + 0.28 * (1.0 - zellen(p, 4) * 1.3);
  float v = sc;
  if (konvektiv > 0.01) {
    // Quellwolken: verschieden große Zellen, in Gruppen gehäuft, mit Blumenkohlrand
    float m = fbm(p, 3, 5, 0.6, vec2(1.0));
    float c6 = 1.0 - zellen(p, 6) * 1.45, c7 = 1.0 - zellen(p, 7) * 1.45, c5 = 1.0 - zellen(p, 5) * 1.3;
    float det = fbm(p, 8, 17, 0.58, vec2(1.0));
    float cu = 0.5 * c6 + 0.3 * c7 + 0.45 * m + 0.3 * det - 0.1;
    float cb = 0.75 * c5 + 0.3 * c6 + 0.35 * m + 0.25 * det;                 // Gewitter: große Türme
    v = mix(sc, mix(cu, cb, smoothstep(0.6, 1.0, kv)), konvektiv);
  }
  float t = schwelle(c);
  float e = mix(0.09, 0.04, konvektiv);
  float dens = smoothstep(t - e, t + e, v);
  float relief = dens * (0.3 + 0.7 * clamp((v - t) * 1.8, 0.0, 1.0)) * mix(0.45, 2.4, konvektiv);
  return vec2(dens, relief);
}
// Simulierte Satellitenansicht (WebGL-Kartenebene für MapLibre)
// Grundlage: DWD-Modelldaten (ICON-D2 im Mitteleuropa-Ausschnitt, sonst ICON-EU) als Datentextur:
//   obere Hälfte R/G/B = Bedeckung tiefer / mittelhoher / hoher Wolken, untere Hälfte R = Konvektion.
// Die Feinstruktur (Quellwolken, Wolkenfelder, Federwolken, Schatten, Licht) wird hier berechnet
// und ist eine Darstellung, keine Messung.
(function () {
  'use strict';
  const STUFEN = 18;                 // Frequenzleiter: Wellenlänge 256 km … 2 m
  const F0 = 1 / 256;                // 1/km
  const KM = 40075.016686;           // Erdumfang (km) = Mercator-Einheit

  const VS = `
attribute vec2 a_m;
uniform mat4 u_matrix;
uniform vec2 u_om;
uniform float u_k;
varying vec2 v_m;
varying vec2 v_p;
void main() {
  v_m = a_m;
  v_p = (a_m - u_om) * u_k;          // örtliche km-Koordinaten (Ost, Süd), genau genug bis auf Meter
  gl_Position = u_matrix * vec4(a_m, 0.0, 1.0);
}`;

  const FS = `
precision highp float;
varying vec2 v_m;
varying vec2 v_p;
uniform sampler2D u_d2, u_eu;
uniform vec4 u_d2box, u_eubox;
uniform float u_hasd2, u_haseu;
uniform vec2 u_off[${STUFEN}];
uniform float u_pk;                  // km je Bildschirmpixel
uniform float u_dec, u_sslon;        // Sonnendeklination, Länge des Bildpunkts der Sonne (Bogenmaß)
const float F0 = ${F0.toFixed(8)};

vec3 perm(vec3 x) { return mod(((x * 34.0) + 1.0) * x, 289.0); }
float hash(vec2 i) { i = mod(i, 289.0); vec3 p = perm(vec3(i.x, 0.0, 0.0)); p = perm(p + vec3(i.y)); return fract(p.x / 41.0); }
// Gradientenrauschen auf ganzzahligem Gitter (periodisch 289 -> passt zu den Versätzen aus JS)
float gnoise(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = hash(i), b = hash(i + vec2(1.0, 0.0)), c = hash(i + vec2(0.0, 1.0)), d = hash(i + vec2(1.0, 1.0));
  vec2 ga = vec2(cos(a * 6.2832), sin(a * 6.2832)), gb = vec2(cos(b * 6.2832), sin(b * 6.2832));
  vec2 gc = vec2(cos(c * 6.2832), sin(c * 6.2832)), gd = vec2(cos(d * 6.2832), sin(d * 6.2832));
  float va = dot(ga, f), vb = dot(gb, f - vec2(1.0, 0.0)), vc = dot(gc, f - vec2(0.0, 1.0)), vd = dot(gd, f - vec2(1.0, 1.0));
  return mix(mix(va, vb, u.x), mix(vc, vd, u.x), u.y) * 1.6;
}
// Zellenrauschen (Abstand zum nächsten Zellkern) für Quell- und Schäfchenwolken
float worley(vec2 x) {
  vec2 i = floor(x), f = fract(x); float d = 9.0;
  for (int yy = -1; yy <= 1; yy++) for (int xx = -1; xx <= 1; xx++) {
    vec2 g = vec2(float(xx), float(yy));
    vec2 o = vec2(hash(i + g), hash(i + g + vec2(17.0, 31.0)));
    vec2 r = g + o - f; d = min(d, dot(r, r));
  }
  return sqrt(d);
}
// Mehrstufiges Rauschen ab Stufe k0; feinere Stufen werden unterhalb der Pixelgröße ausgeblendet
float fbm(vec2 p, int k0, int k1, float gain, vec2 streck) {
  float s = 0.0, amp = 1.0, norm = 0.0;
  for (int k = 0; k < ${STUFEN}; k++) {
    if (k < k0 || k > k1) continue;
    float fr = F0 * exp2(float(k));
    float w = 1.0 - smoothstep(0.18, 0.45, fr * u_pk);
    if (w <= 0.0) break;
    s += amp * w * gnoise(p * fr * streck + u_off[k] * streck);
    norm += amp;
    amp *= gain;
  }
  return norm > 0.0 ? s / norm : 0.0;
}
vec2 versatz(int k) { vec2 o = vec2(0.0); for (int i = 0; i < ${STUFEN}; i++) if (i == k) o = u_off[i]; return o; }
float zellen(vec2 p, int k) {
  float fr = F0 * exp2(float(k));
  float w = 1.0 - smoothstep(0.12, 0.35, fr * u_pk);
  return mix(0.55, worley(p * fr + versatz(k)), w);
}
vec4 daten(vec2 m, out float konv) {
  vec4 d = vec4(0.0); konv = 0.0;
  bool in2 = u_hasd2 > 0.5 && m.x > u_d2box.x && m.x < u_d2box.z && m.y > u_d2box.y && m.y < u_d2box.w;
  if (in2) {
    vec2 t = (m - u_d2box.xy) / (u_d2box.zw - u_d2box.xy);
    d = texture2D(u_d2, vec2(t.x, t.y * 0.5)); konv = texture2D(u_d2, vec2(t.x, 0.5 + t.y * 0.5)).r;
  } else if (u_haseu > 0.5 && m.x > u_eubox.x && m.x < u_eubox.z && m.y > u_eubox.y && m.y < u_eubox.w) {
    vec2 t = (m - u_eubox.xy) / (u_eubox.zw - u_eubox.xy);
    d = texture2D(u_eu, vec2(t.x, t.y * 0.5)); konv = texture2D(u_eu, vec2(t.x, 0.5 + t.y * 0.5)).r;
  }
  return d;
}
// Bedeckungsgrad -> Schwelle, sodass ungefähr dieser Flächenanteil bewölkt ist
float schwelle(float c) { return 0.62 - 1.32 * c; }
// tiefe Wolken: Dichte und Höhe (Relief) am Ort p
vec2 tief(vec2 p, float c, float kv) {
  if (c < 0.01) return vec2(0.0);
  float n = fbm(p, 2, 17, 0.55, vec2(1.0));
  // Quellwolken: Zellen mit Blumenkohlrand, je mehr Konvektion desto kräftiger
  float cu = 1.0 - zellen(p, 6) * 1.55 + 0.45 * fbm(p, 7, 17, 0.6, vec2(1.0));
  float cb = 1.0 - zellen(p, 4) * 1.35 + 0.35 * fbm(p, 6, 17, 0.6, vec2(1.0));
  float konvektiv = clamp(kv * 1.4, 0.0, 1.0);
  float v = mix(n, mix(cu, cb, smoothstep(0.6, 1.0, kv)) * 0.9 + n * 0.25, konvektiv);
  float t = schwelle(c);
  float e = mix(0.09, 0.045, konvektiv);
  float dens = smoothstep(t - e, t + e, v);
  float relief = dens * (0.35 + 0.65 * clamp((v - t) * 1.6, 0.0, 1.0)) * mix(0.35, 2.2, konvektiv);
  return vec2(dens, relief);
}
void main() {
  float kv;
  vec4 d = daten(v_m, kv);
  float lo = d.r, mi = d.g, hi = d.b;
  // Sonnenstand am Bildpunkt
  float lon = (v_m.x * 360.0 - 180.0) * 0.0174533;
  float yy = 3.14159265 * (1.0 - 2.0 * v_m.y);
  float lat = atan(0.5 * (exp(yy) - exp(-yy)));
  float H = lon - u_sslon;
  vec3 sonne = vec3(-cos(u_dec) * sin(H),                                      // Ost
                    -(cos(lat) * sin(u_dec) - sin(lat) * cos(u_dec) * cos(H)),   // Süd (= -Nord)
                    sin(lat) * sin(u_dec) + cos(lat) * cos(u_dec) * cos(H));     // oben
  float hoehe = asin(clamp(sonne.z, -1.0, 1.0)) * 57.2958;
  float tag = smoothstep(-6.0, 2.0, hoehe);
  float abend = (1.0 - smoothstep(4.0, 16.0, hoehe)) * tag;

  vec2 L = tief(v_p, lo, kv);
  // mittelhohe Wolken: Schäfchenwolken / Schichtwolken
  float am = 0.0;
  if (mi > 0.01) {
    vec2 qm = mat2(0.8, -0.6, 0.6, 0.8) * v_p;
    float v = 0.6 * fbm(qm, 3, 17, 0.55, vec2(0.55, 1.4)) + 0.4 * (1.0 - zellen(v_p, 8) * 1.5);
    am = smoothstep(schwelle(mi) - 0.12, schwelle(mi) + 0.12, v) * 0.85;
  }
  // hohe Wolken: Federwolken, in Windrichtung gestreckt
  float ah = 0.0;
  if (hi > 0.01) {
    vec2 q = mat2(0.92, -0.39, 0.39, 0.92) * v_p;
    float v = fbm(q, 3, 17, 0.52, vec2(0.4, 1.25));
    ah = smoothstep(schwelle(hi) - 0.25, schwelle(hi) + 0.25, v) * (0.38 + 0.22 * hi);
  }
  // Licht: Relief der tiefen Wolken über Bildschirmableitungen
  float rel = L.y + am * 0.3;
  vec2 g = vec2(dFdx(rel), -dFdy(rel)) / max(u_pk, 1e-4);
  vec3 nrm = normalize(vec3(-g * 0.9, 1.0));
  vec3 sd = normalize(sonne);
  float lam = clamp(dot(nrm, sd), 0.0, 1.0);
  float licht = clamp(0.96 + 0.9 * (lam - max(sd.z, 0.0)), 0.62, 1.08) * mix(1.0, 0.93, abend);
  vec3 weiss = mix(vec3(0.97, 0.975, 0.985), vec3(1.0, 0.82, 0.62), abend * 0.65);
  vec3 cLo = min(weiss * licht * (0.93 + 0.07 * clamp(L.y, 0.0, 1.0)), vec3(1.0));
  vec3 cMi = weiss * mix(0.88, 0.99, lam);
  vec3 cHi = weiss * 0.99;
  // Nacht: Infrarotbild (hohe, kalte Wolken hell, tiefe grau)
  vec3 irLo = vec3(0.50), irMi = vec3(0.68), irHi = vec3(0.90);
  cLo = mix(irLo, cLo, tag); cMi = mix(irMi, cMi, tag); cHi = mix(irHi, cHi, tag);
  float aLo = pow(L.x, 0.7) * mix(0.82, 0.97, tag), aMi = am * mix(0.8, 1.0, tag), aHi = ah * mix(1.1, 1.0, tag);
  // Schatten der tiefen und mittleren Wolken auf dem Boden (nur tagsüber)
  float sch = 0.0;
  if (tag > 0.01 && sonne.z > 0.02 && (lo > 0.02 || mi > 0.02)) {
    vec2 rich = normalize(sonne.xy + 1e-5);
    float weite = min(1.4 / max(sonne.z / length(sonne.xy), 0.06), 22.0);   // ~1,4 km Wolkenhöhe
    vec2 ps = v_p + rich * weite;
    float kv2; vec4 d2 = daten(v_m + rich * weite / ${KM.toFixed(3)} / max(cos(lat), 0.2), kv2);
    sch = tief(ps, d2.r, kv2).x * 0.42 * tag;
  }
  // zusammensetzen (vormultipliziert): Schatten, darüber tief, mittel, hoch
  vec4 o = vec4(0.0, 0.0, 0.0, sch);
  o = vec4(cLo * aLo, aLo) + o * (1.0 - aLo);
  o = vec4(cMi * aMi, aMi) + o * (1.0 - aMi);
  o = vec4(cHi * aHi, aHi) + o * (1.0 - aHi);
  gl_FragColor = o;
}`;

  // GLSL ES 1.00 (WebGL1) bzw. 3.00 (WebGL2) aus derselben Quelle
  function fuer(gl, src, frag) {
    const zwei = window.WebGL2RenderingContext && gl instanceof WebGL2RenderingContext;
    if (!zwei) return (frag ? '#extension GL_OES_standard_derivatives : enable\n' : '') + src;
    let t = src.replace(/\battribute\b/g, 'in').replace(/texture2D\(/g, 'texture(');
    t = frag ? t.replace(/\bvarying\b/g, 'in').replace(/gl_FragColor/g, 'fragColor').replace('precision highp float;', 'precision highp float;\nout vec4 fragColor;')
             : t.replace(/\bvarying\b/g, 'out');
    return '#version 300 es\n' + t;
  }
  function shader(gl, typ, src) {
    const s = gl.createShader(typ); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  const mx = lo => (lo + 180) / 360;
  const my = la => (1 - Math.log(Math.tan(Math.PI / 4 + la * Math.PI / 360)) / Math.PI) / 2;
  const box = b => [mx(b[0][0]), my(b[0][1]), mx(b[1][0]), my(b[2][1])];   // [x0, y0(nord), x1, y1(süd)]

  window.SatSchicht = function (map) {
    let gl = null, prog = null, buf = null, loc = {}, tex = {}, has = { d2: 0, eu: 0 }, boxes = { d2: [0, 0, 0, 0], eu: [0, 0, 0, 0] };
    let zeit = new Date(), fehler = null;
    const layer = {
      id: 'sat', type: 'custom', renderingMode: '2d',
      onAdd(m, g) {
        gl = g;
        try {
          if (!(window.WebGL2RenderingContext && gl instanceof WebGL2RenderingContext)) gl.getExtension('OES_standard_derivatives');
          prog = gl.createProgram();
          gl.attachShader(prog, shader(gl, gl.VERTEX_SHADER, fuer(gl, VS.trim(), false)));
          gl.attachShader(prog, shader(gl, gl.FRAGMENT_SHADER, fuer(gl, FS.trim(), true)));
          gl.linkProgram(prog);
          if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
          for (const n of ['u_matrix', 'u_om', 'u_k', 'u_d2', 'u_eu', 'u_d2box', 'u_eubox', 'u_hasd2', 'u_haseu', 'u_pk', 'u_dec', 'u_sslon'])
            loc[n] = gl.getUniformLocation(prog, n);
          loc.u_off = gl.getUniformLocation(prog, 'u_off[0]') || gl.getUniformLocation(prog, 'u_off');
          loc.a_m = gl.getAttribLocation(prog, 'a_m');
          buf = gl.createBuffer();
          for (const k of ['d2', 'eu']) {
            tex[k] = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex[k]);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
            gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
          }
        } catch (e) { fehler = e; console.warn('Satellitenansicht nicht möglich:', e); }
      },
      render(g, matrix) {
        if (fehler || !prog || (!has.d2 && !has.eu)) return;
        const z = map.getZoom(), c = map.getCenter();
        const welt = 512 * Math.pow(2, z);
        const om = [mx(c.lng), my(c.lat)];
        const k = KM * Math.cos(c.lat * Math.PI / 180);       // km je Mercator-Einheit am Kartenmittelpunkt
        const pk = k / welt;                                   // km je Pixel
        // Versätze je Stufe: Rauschen bleibt beim Verschieben am Boden fest (in JS mit doppelter Genauigkeit)
        const off = new Float32Array(STUFEN * 2);
        for (let i = 0; i < STUFEN; i++) {
          const fr = F0 * Math.pow(2, i);
          off[2 * i] = ((om[0] * k * fr) % 289 + 289) % 289;
          off[2 * i + 1] = ((om[1] * k * fr) % 289 + 289) % 289;
        }
        // Sonne
        const n = zeit.getTime() / 864e5 - 10957.5, rad = Math.PI / 180;
        const Ls = (280.46 + 0.9856474 * n) % 360, gs = (357.528 + 0.9856003 * n) % 360;
        const lam = Ls + 1.915 * Math.sin(gs * rad) + 0.02 * Math.sin(2 * gs * rad), eps = 23.439 - 4e-7 * n;
        const dec = Math.asin(Math.sin(eps * rad) * Math.sin(lam * rad));
        const ra = Math.atan2(Math.cos(eps * rad) * Math.sin(lam * rad), Math.cos(lam * rad)) / rad;
        const gmst = (280.46061837 + 360.98564736629 * n) % 360;
        const sslon = ((ra - gmst) % 360 + 540) % 360 - 180;

        gl.useProgram(prog);
        // Viereck über Europa-Ausschnitt (bzw. D2-Ausschnitt, falls EU fehlt)
        const b = has.eu ? boxes.eu : boxes.d2;
        gl.bindBuffer(gl.ARRAY_BUFFER, buf);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([b[0], b[1], b[2], b[1], b[0], b[3], b[2], b[3]]), gl.DYNAMIC_DRAW);
        gl.enableVertexAttribArray(loc.a_m);
        gl.vertexAttribPointer(loc.a_m, 2, gl.FLOAT, false, 0, 0);
        gl.uniformMatrix4fv(loc.u_matrix, false, matrix);
        gl.uniform2f(loc.u_om, om[0], om[1]);
        gl.uniform1f(loc.u_k, k);
        gl.uniform2fv(loc.u_off, off);
        gl.uniform1f(loc.u_pk, pk);
        gl.uniform1f(loc.u_dec, dec);
        gl.uniform1f(loc.u_sslon, sslon * rad);
        gl.uniform4fv(loc.u_d2box, boxes.d2); gl.uniform4fv(loc.u_eubox, boxes.eu);
        gl.uniform1f(loc.u_hasd2, has.d2); gl.uniform1f(loc.u_haseu, has.eu);
        gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, tex.d2); gl.uniform1i(loc.u_d2, 0);
        gl.activeTexture(gl.TEXTURE1); gl.bindTexture(gl.TEXTURE_2D, tex.eu); gl.uniform1i(loc.u_eu, 1);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        gl.activeTexture(gl.TEXTURE0);
      }
    };
    const cacheImg = {};
    function bild(url) {
      if (!cacheImg[url]) cacheImg[url] = new Promise((ok, nein) => { const im = new Image(); im.crossOrigin = 'anonymous'; im.onload = () => ok(im); im.onerror = nein; im.src = url; });
      return cacheImg[url];
    }
    async function lade(k, url, bnds) {
      if (!url || !bnds) { has[k] = 0; return; }
      try {
        const im = await bild(url);
        if (!gl) return;
        gl.bindTexture(gl.TEXTURE_2D, tex[k]);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, im);
        boxes[k] = box(bnds); has[k] = 1;
      } catch (e) { has[k] = 0; }
    }
    return {
      layer,
      ok: () => !fehler && !!prog,
      bereit: () => !fehler && (has.d2 || has.eu),
      async setze(d2url, d2bounds, euurl, eubounds, t) {
        zeit = t || new Date();
        await Promise.all([lade('d2', d2url, d2bounds), lade('eu', euurl, eubounds)]);
        map.triggerRepaint();
        return !fehler && (has.d2 || has.eu);
      },
      vorladen(url) { if (url) bild(url).catch(() => {}); }
    };
  };
})();
