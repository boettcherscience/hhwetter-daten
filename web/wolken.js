// Wolkenstruktur-Varianten (WebGL-Kartenebene für MapLibre)
// Grundlage bleibt die Wolkenbedeckung aus den DWD-Modellen (konv_<n>.png bzw. eu/<h>_konv.png:
// R = Bedeckung 0…1, G = Konvektion 0…1). Schichtwolken werden genau wie das bisherige Wolkenbild
// gezeichnet. Nur wo das Modell Schauer/Gewitter rechnet, entsteht eine berechnete Feinstruktur
// (Quellwolken bis etwa 50 m), deren Flächenanteil der Modellbedeckung entspricht.
// Tagsüber und im Sommer (hoher Sonnenstand) werden die Quellwolken größer und höher.
// Keine Wolkenschatten.
(function () {
  'use strict';
  const STUFEN = 18;                 // Wellenlängen 256 km … 2 m (genutzt bis ~50 m)
  const F0 = 1 / 256;
  const KM = 40075.016686;

  const VS = `
attribute vec2 a_m;
uniform mat4 u_matrix;
uniform vec2 u_om;
uniform float u_k;
varying vec2 v_m;
varying vec2 v_p;
void main() {
  v_m = a_m;
  v_p = (a_m - u_om) * u_k;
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
uniform float u_pk;
uniform float u_dec, u_sslon;
uniform int u_var;
const float F0 = ${F0.toFixed(8)};

vec3 perm(vec3 x) { return mod(((x * 34.0) + 1.0) * x, 289.0); }
float hash(vec2 i) { i = mod(i, 289.0); vec3 p = perm(vec3(i.x, 0.0, 0.0)); p = perm(p + vec3(i.y)); return fract(p.x / 41.0); }
float gnoise(vec2 x) {
  vec2 i = floor(x), f = fract(x);
  vec2 u = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = hash(i), b = hash(i + vec2(1.0, 0.0)), c = hash(i + vec2(0.0, 1.0)), d = hash(i + vec2(1.0, 1.0));
  vec2 ga = vec2(cos(a * 6.2832), sin(a * 6.2832)), gb = vec2(cos(b * 6.2832), sin(b * 6.2832));
  vec2 gc = vec2(cos(c * 6.2832), sin(c * 6.2832)), gd = vec2(cos(d * 6.2832), sin(d * 6.2832));
  float va = dot(ga, f), vb = dot(gb, f - vec2(1.0, 0.0)), vc = dot(gc, f - vec2(0.0, 1.0)), vd = dot(gd, f - vec2(1.0, 1.0));
  return mix(mix(va, vb, u.x), mix(vc, vd, u.x), u.y) * 1.6;
}
vec2 worley2(vec2 x) {             // (F1, F2) Abstand zum nächsten und zweitnächsten Zellkern
  vec2 i = floor(x), f = fract(x); float d1 = 9.0, d2 = 9.0;
  for (int yy = -1; yy <= 1; yy++) for (int xx = -1; xx <= 1; xx++) {
    vec2 g = vec2(float(xx), float(yy));
    vec2 o = vec2(hash(i + g), hash(i + g + vec2(17.0, 31.0)));
    float d = length(g + o - f);
    if (d < d1) { d2 = d1; d1 = d; } else if (d < d2) { d2 = d; }
  }
  return vec2(d1, d2);
}
float smin(vec2 x) {               // weiches Zellenrauschen -> runde Kuppeln
  vec2 i = floor(x), f = fract(x); float acc = 0.0;
  for (int yy = -1; yy <= 1; yy++) for (int xx = -1; xx <= 1; xx++) {
    vec2 g = vec2(float(xx), float(yy));
    vec2 o = vec2(hash(i + g), hash(i + g + vec2(17.0, 31.0)));
    acc += exp(-9.0 * length(g + o - f));
  }
  return -log(acc) / 9.0;
}
vec2 versatz(int k) { vec2 o = vec2(0.0); for (int i = 0; i < ${STUFEN}; i++) if (i == k) o = u_off[i]; return o; }
// fraktales Rauschen, Feinstufen unter Pixelgröße und unter 50 m (k > 12) ausgeblendet
float fbm(vec2 p, float k0, float k1, float gain, float billow, float skal) {
  float s = 0.0, amp = 1.0, norm = 0.0;
  for (int k = 0; k < ${STUFEN}; k++) {
    float fk = float(k);
    if (fk < k0 || fk > k1 || k > 12) continue;
    float fr = F0 * exp2(fk) * skal;
    float w = 1.0 - smoothstep(0.07, 0.22, fr * u_pk);
    if (w <= 0.0) break;
    float n = gnoise(p * fr + u_off[k]);
    n = mix(n, 1.0 - 2.0 * abs(n), billow);
    s += amp * w * n; norm += amp; amp *= gain;
  }
  return norm > 0.0 ? s / norm : 0.0;
}
float fade(float fr) { return 1.0 - smoothstep(0.05, 0.16, fr * u_pk); }
vec2 daten(vec2 m) {
  if (u_hasd2 > 0.5 && m.x > u_d2box.x && m.x < u_d2box.z && m.y > u_d2box.y && m.y < u_d2box.w) {
    vec4 d = texture2D(u_d2, (m - u_d2box.xy) / (u_d2box.zw - u_d2box.xy));
    if (d.a > 0.5) return d.rg;
  }
  if (u_haseu > 0.5 && m.x > u_eubox.x && m.x < u_eubox.z && m.y > u_eubox.y && m.y < u_eubox.w)
    return texture2D(u_eu, (m - u_eubox.xy) / (u_eubox.zw - u_eubox.xy)).rg;
  return vec2(0.0);
}
void main() {
  vec2 d = daten(v_m);
  float c = d.r, kv = d.g;
  // bisheriges Wolkenbild (Schichtwolken bleiben so)
  float g0 = (205.0 - c * 35.0) / 255.0;
  float a0 = c < 0.05 ? 0.0 : clamp(30.0 + pow(c, 0.8) * 205.0, 0.0, 235.0) / 255.0;
  vec4 basis = vec4(vec3(g0, g0, g0 + 3.0 / 255.0) * a0, a0);
  float wk = smoothstep(0.03, 0.35, kv) * step(0.05, c);
  if (wk <= 0.0 || u_var == 0) { gl_FragColor = basis; return; }

  // Sonnenstand: Tag und Sommer -> größere, höhere Quellwolken
  float lon = (v_m.x * 360.0 - 180.0) * 0.0174533;
  float yy = 3.14159265 * (1.0 - 2.0 * v_m.y);
  float lat = atan(0.5 * (exp(yy) - exp(-yy)));
  float H = lon - u_sslon;
  float sz = sin(lat) * sin(u_dec) + cos(lat) * cos(u_dec) * cos(H);
  float hoeheSonne = asin(clamp(sz, -1.0, 1.0)) * 57.2958;
  float mittag = asin(clamp(cos(lat - u_dec), -1.0, 1.0)) * 57.2958;       // Sonnenhöhe am Mittag (Jahreszeit)
  float tag = smoothstep(-2.0, 25.0, hoeheSonne);
  float sommer = smoothstep(15.0, 60.0, mittag);
  float kraft = clamp(0.25 + 0.45 * tag + 0.30 * sommer * tag + 0.25 * smoothstep(0.6, 1.0, kv), 0.15, 1.0);
  float skal = mix(1.8, 0.6, kraft);            // < 1: größere Zellen
  float t = 0.62 - 1.32 * c;                    // Schwelle -> Flächenanteil ~ Bedeckung

  float v = 0.0, rel = 0.0;
  if (u_var == 1) {
    // A: Quellwolken-Felder – runde Kuppeln verschiedener Größe, in Gruppen, Blumenkohlrand
    float z5 = smin(v_p * F0 * 32.0 * skal + u_off[5]);
    float z6 = smin(v_p * F0 * 64.0 * skal + u_off[6]);
    float z7 = smin(v_p * F0 * 128.0 * skal + u_off[7]);
    float m = fbm(v_p, 3.0, 5.0, 0.6, 0.0, 1.0);
    float det = fbm(v_p, 8.0, 12.0, 0.6, 0.5, skal);
    float dom = 0.45 * (1.0 - z6 * z6 * 2.2) * fade(F0 * 64.0 * skal) + 0.3 * (1.0 - z7 * z7 * 2.2) * fade(F0 * 128.0 * skal)
              + 0.3 * kraft * (1.0 - z5 * z5 * 1.9) + 0.4 * m;
    v = dom + 0.25 * det - 0.68;
    rel = dom;
  } else if (u_var == 2) {
    // B: turbulente Türme – „Billow“-Rauschen mit scharfen, gezackten Rändern
    float grob = fbm(v_p, 4.0, 7.0, 0.55, 0.85, skal);
    float fein = fbm(v_p, 7.0, 12.0, 0.6, 0.9, skal);
    float m = fbm(v_p, 2.0, 4.0, 0.6, 0.0, 1.0);
    v = 0.6 * grob + 0.35 * fein + 0.25 * m - 0.36;
    rel = grob + 0.4 * fein;
  } else {
    // C: Konvektionszellen – Zellränder (F2 - F1) als Wolkenbänder, dazu Türme in den Zellknoten
    vec2 warp = vec2(fbm(v_p, 4.0, 7.0, 0.55, 0.0, skal), fbm(v_p + 37.0, 4.0, 7.0, 0.55, 0.0, skal));   // Zellen verbiegen
    vec2 w6 = worley2(v_p * F0 * 48.0 * skal + u_off[6] + 0.45 * warp);
    float rand = (1.0 - smoothstep(0.0, 0.45, w6.y - w6.x)) * (0.75 + 0.5 * fbm(v_p, 6.0, 9.0, 0.6, 0.7, skal));
    float knoten = 1.0 - w6.x * 1.6;
    float det = fbm(v_p, 8.0, 12.0, 0.6, 0.6, skal);
    float m = fbm(v_p, 3.0, 5.0, 0.6, 0.0, 1.0);
    v = 0.55 * rand * fade(F0 * 48.0 * skal) + 0.25 * kraft * knoten + 0.35 * m + 0.25 * det - 0.32;
    rel = rand + 0.5 * knoten;
  }
  float aa = fwidth(v) * 0.8;
  float e = mix(0.05, 0.025, kraft);
  float dens = smoothstep(t - e - aa, t + e + aa, v);
  // Helligkeit: höhere Türme heller, Ränder etwas grauer (keine Schatten auf dem Boden)
  // Ränder grauer, Kuppen heller (Volumeneindruck ohne Bodenschatten)
  float hell = 0.76 + 0.16 * smoothstep(t, t + 0.35, v) + 0.08 * clamp((rel - t) * 1.5 * (0.6 + 0.6 * kraft), 0.0, 1.0);
  vec3 farbe = vec3(hell, hell, hell + 0.01);
  float a = dens * mix(0.82, 0.95, kraft);
  vec4 konv = vec4(farbe * a, a);
  gl_FragColor = mix(basis, konv, wk);
}`;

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
  const box = b => [mx(b[0][0]), my(b[0][1]), mx(b[1][0]), my(b[2][1])];

  window.WolkenSchicht = function (map) {
    let gl = null, prog = null, buf = null, loc = {}, tex = {}, has = { d2: 0, eu: 0 }, boxes = { d2: [0, 0, 0, 0], eu: [0, 0, 0, 0] };
    let zeit = new Date(), fehler = null, variante = 1;
    const layer = {
      id: 'wolken-struktur', type: 'custom', renderingMode: '2d',
      onAdd(m, g) {
        gl = g;
        try {
          if (!(window.WebGL2RenderingContext && gl instanceof WebGL2RenderingContext)) gl.getExtension('OES_standard_derivatives');
          prog = gl.createProgram();
          gl.attachShader(prog, shader(gl, gl.VERTEX_SHADER, fuer(gl, VS.trim(), false)));
          gl.attachShader(prog, shader(gl, gl.FRAGMENT_SHADER, fuer(gl, FS.trim(), true)));
          gl.linkProgram(prog);
          if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
          for (const n of ['u_matrix', 'u_om', 'u_k', 'u_d2', 'u_eu', 'u_d2box', 'u_eubox', 'u_hasd2', 'u_haseu', 'u_pk', 'u_dec', 'u_sslon', 'u_var'])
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
        } catch (e) { fehler = e; console.warn('Wolkenstruktur nicht möglich:', e); }
      },
      render(g, matrix) {
        if (fehler || !prog || (!has.d2 && !has.eu)) return;
        const z = map.getZoom(), c = map.getCenter();
        const welt = 512 * Math.pow(2, z);
        const om = [mx(c.lng), my(c.lat)];
        const k = KM * Math.cos(c.lat * Math.PI / 180);
        const pk = k / welt;
        const off = new Float32Array(STUFEN * 2);
        for (let i = 0; i < STUFEN; i++) {
          const fr = F0 * Math.pow(2, i);
          off[2 * i] = ((om[0] * k * fr) % 289 + 289) % 289;
          off[2 * i + 1] = ((om[1] * k * fr) % 289 + 289) % 289;
        }
        const n = zeit.getTime() / 864e5 - 10957.5, rad = Math.PI / 180;
        const Ls = (280.46 + 0.9856474 * n) % 360, gs = (357.528 + 0.9856003 * n) % 360;
        const lam = Ls + 1.915 * Math.sin(gs * rad) + 0.02 * Math.sin(2 * gs * rad), eps = 23.439 - 4e-7 * n;
        const dec = Math.asin(Math.sin(eps * rad) * Math.sin(lam * rad));
        const ra = Math.atan2(Math.cos(eps * rad) * Math.sin(lam * rad), Math.cos(lam * rad)) / rad;
        const gmst = (280.46061837 + 360.98564736629 * n) % 360;
        const sslon = ((ra - gmst) % 360 + 540) % 360 - 180;
        gl.useProgram(prog);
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
        gl.uniform1i(loc.u_var, variante);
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
      variante(v) { variante = v; map.triggerRepaint(); },
      async setze(d2url, d2bounds, euurl, eubounds, t) {
        zeit = t || new Date();
        await Promise.all([lade('d2', d2url, d2bounds), lade('eu', euurl, eubounds)]);
        map.triggerRepaint();
        return !fehler && (has.d2 || has.eu);
      }
    };
  };
})();
