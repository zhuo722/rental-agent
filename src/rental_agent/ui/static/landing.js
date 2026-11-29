/* Lumen landing — Singapore as a dot map.
   Three kinds of particles share one WebGL buffer:
     listings  every listing in the snapshot (orange; deeper = dearer), each with two halo copies,
     land      the island itself as a hexagonal dot matrix (URA planning areas, ~240 m apart),
     pool      free particles for flows: sky dust, funnel walls, commuters, evidence, attacks.
   Scrolling moves the same particles between scenes. All map scenes share the hero projection
   (the commute chapter is the same map, zoomed), so going from one to the next is a pan and zoom,
   never a reshuffle. "Start" flies every listing to its real spot on the app's map. */
"use strict";
(() => {
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const tr = (k, v) => I18N.t(k, v);
const body = document.body;
const REDUCE = matchMedia("(prefers-reduced-motion: reduce)").matches;
const TAU = Math.PI * 2;
const clamp = (v, a, b) => v < a ? a : v > b ? b : v;
const lerp = (a, b, x) => a + (b - a) * x;
const smooth = (a, b, x) => { const u = clamp((x - a) / (b - a), 0, 1); return u * u * (3 - 2 * u); };
const frac = x => x - Math.floor(x);
const fmt = n => Number(n || 0).toLocaleString("en-US");
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const mixc = (a, b, u) => [lerp(a[0], b[0], u), lerp(a[1], b[1], u), lerp(a[2], b[2], u)];

const SG = [[1.236, 103.605], [1.47, 104.035]];
const RAFFLES = [1.2840, 103.8514];
const LINE = {EW: "#009645", NS: "#d42e12", NE: "#9900aa", CC: "#fa9e0d", DT: "#005ec4", TE: "#9d5b25"};
/* palette on paper: listings orange, land warm grey, transit blue, guard green, attacks red */
const OR_LO = [1, .70, .42], OR_HI = [.83, .27, .04], DUST = [.94, .45, .16], INK = [.09, .1, .12], WHITE = [1, 1, 1];
const BLUE = [.18, .36, 1], GREEN = [.07, .63, .31], RED = [.9, .27, .29], GRAY = [.56, .58, .62], VIOLET = [.43, .34, .81];
const LANDC = [.4, .38, .34];
const KIND = {listing_text: ["amber", [.93, .38, .1]], listing_field: ["", [.3, .32, .37]], api: ["cyan", BLUE],
  dataset: ["mint", GREEN], computed: ["violet", VIOLET], rule: ["violet", VIOLET]};
/* chapter 01 colours a listing by its rent: sand → orange → red → brown */
const RENT_STOPS = [[1200, [1, .87, .66]], [2500, [1, .64, .3]], [4000, [.94, .4, .11]], [6500, [.72, .19, .07]], [10000, [.4, .1, .06]]];
/* chapter 03 colours a listing by its door-to-door minutes to the office: deep blue → pale */
const COMMUTE_STOPS = [[12, [.1, .27, .9]], [25, [.2, .47, 1]], [40, [.42, .7, .96]], [55, [.7, .82, .9]], [75, [.8, .79, .77]]];
function scaleColor(stops, v) {
  if (v <= stops[0][0]) return stops[0][1];
  for (let k = 1; k < stops.length; k++) {
    const [b, cb] = stops[k];
    if (v <= b) { const [a, ca] = stops[k - 1]; return mixc(ca, cb, (v - a) / (b - a)); }
  }
  return stops[stops.length - 1][1];
}
const rentColor = r => r ? scaleColor(RENT_STOPS, r) : GRAY;
const commuteColor = m => m == null || m < 0 ? GRAY : scaleColor(COMMUTE_STOPS, m);

/* ================================================================ projection */
const merc = (lat, lng) => [(lng + 180) / 360, (1 - Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360)) / Math.PI) / 2];
function fitProj(b, box) {
  const a = merc(b[0][0], b[0][1]), c = merc(b[1][0], b[1][1]);
  const x0 = a[0], x1 = c[0], yT = c[1], yB = a[1];
  const s = Math.min(box.w / (x1 - x0), box.h / (yB - yT));
  const ox = box.x + (box.w - (x1 - x0) * s) / 2, oy = box.y + (box.h - (yB - yT) * s) / 2;
  return (lat, lng) => { const m = merc(lat, lng); return [ox + (m[0] - x0) * s, oy + (m[1] - yT) * s]; };
}

/* ================================================================ state */
let D = null, W = innerWidth, H = innerHeight, wide = W >= 900;
const DPR = Math.min(2, window.devicePixelRatio || 1);
const POOL = 3600;
let N = 0, K = 1, NK = 0, LN = 0, L0 = 0, P = 0;           // listings × copies, land cells, first land index
let cur, vel, tA, tB, tgt, prevT, R, stiff;
let RN, DROP, TOP, SHOW = -1, GATES = 0, gateSteps = [];
let HX, HY, CX, CY, GX, GY, TX, TY, AX, AY;                  // listings in each scene
let LLA, LLN, LD, LHX, LHY, LCX, LCY, LGX, LGY, LTX, LTY, LAX, LAY;   // land cells in each scene
let ORC = [], RCOL = [], CCOL = [];
let F = {}, ROUTES = [], EVC = [0, 0], NODES = [], GC = [0, 0], GR = [0, 0];
let ISL = {x0: 0, x1: 1, y0: 0, y1: 1}, dot = 1, dustR = 6, comZ = 1, KM = 10;
let lines = {hero: {}, com: {}}, stations = {hero: [], com: []}, mode = "landing", raf = 0, introT0 = 0;
const t0 = performance.now();
let mouse = [-1e4, -1e4], sections = [], lastScene = "", stableSince = 0;
const LENS = 120, LENS2 = LENS * LENS, RINGS = [5, 10, 15];
const labels = [];

/* ================================================================ WebGL (normal alpha blending: dots on paper) */
const glc = $("#gl"), fxc = $("#fx"), fx = fxc.getContext("2d");
let G = null;
function initGL() {
  const gl = glc.getContext("webgl", {alpha: true, premultipliedAlpha: true, antialias: false, powerPreference: "high-performance"});
  if (!gl) return null;
  const sh = (type, src) => { const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s)); return s; };
  const prog = gl.createProgram();
  gl.attachShader(prog, sh(gl.VERTEX_SHADER, `attribute vec2 p; attribute float s; attribute vec4 c; uniform vec2 res; uniform float dpr; varying vec4 vc;
    void main(){ vec2 q = p / res * 2.0 - 1.0; gl_Position = vec4(q.x, -q.y, 0.0, 1.0); gl_PointSize = max(1.0, s * dpr); vc = c; }`));
  gl.attachShader(prog, sh(gl.FRAGMENT_SHADER, `precision mediump float; varying vec4 vc;
    void main(){ vec2 d = gl_PointCoord - 0.5; float r = dot(d, d) * 4.0; if (r > 1.0) discard;
      float a = (1.0 - smoothstep(0.55, 1.0, r)) * vc.a; gl_FragColor = vec4(vc.rgb * a, a); }`));
  gl.linkProgram(prog);
  if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
  gl.useProgram(prog);
  const buf = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, buf);
  const lp = gl.getAttribLocation(prog, "p"), ls = gl.getAttribLocation(prog, "s"), lc = gl.getAttribLocation(prog, "c");
  gl.enableVertexAttribArray(lp); gl.enableVertexAttribArray(ls); gl.enableVertexAttribArray(lc);
  gl.vertexAttribPointer(lp, 2, gl.FLOAT, false, 28, 0); gl.vertexAttribPointer(ls, 1, gl.FLOAT, false, 28, 8); gl.vertexAttribPointer(lc, 4, gl.FLOAT, false, 28, 12);
  gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
  return {gl, uRes: gl.getUniformLocation(prog, "res"), uDpr: gl.getUniformLocation(prog, "dpr")};
}
function draw() {
  if (G) {
    const gl = G.gl; gl.viewport(0, 0, glc.width, glc.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
    gl.bufferData(gl.ARRAY_BUFFER, cur, gl.DYNAMIC_DRAW); gl.uniform2f(G.uRes, W, H); gl.uniform1f(G.uDpr, DPR);
    gl.drawArrays(gl.POINTS, 0, P);
  } else {
    const g = glc.getContext("2d"); g.setTransform(DPR, 0, 0, DPR, 0, 0); g.clearRect(0, 0, W, H);
    for (let i = 0; i < P; i++) { const o = i * 7, a = cur[o + 6]; if (a < .02) continue;
      g.fillStyle = `rgba(${cur[o + 3] * 255 | 0},${cur[o + 4] * 255 | 0},${cur[o + 5] * 255 | 0},${a})`; const s = cur[o + 2];
      g.beginPath(); g.arc(cur[o], cur[o + 1], s / 2, 0, TAU); g.fill(); }
  }
}
const put = (o, i, x, y, s, c, a) => { const k = i * 7; o[k] = x; o[k + 1] = y; o[k + 2] = s; o[k + 3] = c[0]; o[k + 4] = c[1]; o[k + 5] = c[2]; o[k + 6] = a; };

/* ================================================================ layout (recomputed on resize) */
function heroBox() { return wide ? {x: W * .335, y: H * .07, w: W * .675, h: H * .86} : {x: W * .02, y: H * .12, w: W * .96, h: H * .42}; }
function layout() {
  W = innerWidth; H = innerHeight; wide = W >= 900;
  for (const c of [glc, fxc]) { c.width = W * DPR; c.height = H * DPR; }
  fx.setTransform(DPR, 0, 0, DPR, 0, 0);
  if (!D) return;
  const hp = fitProj(SG, heroBox());
  const gb = wide ? {x: W * .5, y: H * .3, w: W * .4, h: H * .44} : {x: W * .12, y: H * .14, w: W * .76, h: H * .32}, gp = fitProj(SG, gb);
  const tp = fitProj(SG, wide ? {x: W * .08, y: H * .33, w: W * .84, h: H * .6} : {x: W * .03, y: H * .4, w: W * .94, h: H * .4});
  const [ax, ay] = hp(SG[0][0], SG[0][1]), [bx, by] = hp(SG[1][0], SG[1][1]);
  ISL = {x0: ax, x1: bx, y0: by, y1: ay};
  dot = clamp((bx - ax) / 860, .62, 1.25);                     // dot sizes follow the island's size
  dustR = Math.max(3, (bx - ax) / 150);
  for (let j = 0; j < N; j++) { const [la, ln] = D.points[j]; [HX[j], HY[j]] = hp(la, ln); [GX[j], GY[j]] = gp(la, ln); [TX[j], TY[j]] = tp(la, ln); }
  for (let q = 0; q < LN; q++) { [LHX[q], LHY[q]] = hp(LLA[q], LLN[q]); [LGX[q], LGY[q]] = gp(LLA[q], LLN[q]); [LTX[q], LTY[q]] = tp(LLA[q], LLN[q]); }

  // commute: the same map at the same scale, recoloured by door-to-door minutes, so nothing jumps
  comZ = 1;
  const cam = (x, y) => [x, y];
  CX.set(HX); CY.set(HY); LCX.set(LHX); LCY.set(LHY);
  ROUTES = D.top.map(t => { const p = t.path.map(q => hp(q[0], q[1])), cum = [0];
    for (let k = 1; k < p.length; k++) cum.push(cum[k - 1] + Math.hypot(p[k][0] - p[k - 1][0], p[k][1] - p[k - 1][1]));
    const len = cum[cum.length - 1] || 1; return {pts: p, cum, len, speed: 70 / len, home: p[0]}; }).filter(r => r.pts.length > 1);
  F.anchor = hp(D.anchor.lat, D.anchor.lng);
  KM = hp(D.anchor.lat, D.anchor.lng + 1 / (111.32 * Math.cos(D.anchor.lat * Math.PI / 180)))[0] - F.anchor[0];   // px per km

  // MRT lines and stations in both views (interchanges drawn larger)
  lines = {hero: {}, com: {}};
  const seen = new Map();
  for (const [k, ps] of Object.entries(D.lines || {})) {
    if (!LINE[k]) continue;
    lines.hero[k] = ps.map(p => hp(p[0], p[1])); lines.com[k] = lines.hero[k].map(([x, y]) => cam(x, y));
    ps.forEach((p, n) => { const key = p[0].toFixed(3) + "," + p[1].toFixed(3), s = seen.get(key);
      if (s) s.n++; else seen.set(key, {n: 1, c: LINE[k], h: lines.hero[k][n], m: lines.com[k][n]}); });
  }
  stations = {hero: [...seen.values()].map(s => ({x: s.h[0], y: s.h[1], c: s.c, x2: s.m[0], y2: s.m[1], big: s.n > 1}))};

  // funnel
  const fxm = wide ? W * .64 : W * .5, fy0 = wide ? H * .21 : H * .1, fy1 = wide ? H * .75 : H * .47;
  F = {...F, x: fxm, y0: fy0, y1: fy1, top: Math.min(W * (wide ? .31 : .82), 500), bot: 24, gates: [], pod: Math.min(44, (wide ? W * .28 : W * .9) / 10)};
  for (let k = 0; k < GATES; k++) F.gates.push(lerp(fy0, fy1, (k + 1) / (GATES + .6)));

  // evidence and guard
  EVC = wide ? [W * .72, H * .5] : [W * .5, H * .3];
  const R0 = Math.min(W * (wide ? .12 : .28), H * .22);
  NODES = (D.evidence || []).map((e, k, a) => { const ang = -Math.PI / 2 + k / a.length * TAU, kd = KIND[e.kind] || KIND.computed;
    return {x: EVC[0] + Math.cos(ang) * R0 * 1.3, y: EVC[1] + Math.sin(ang) * R0, col: kd[1], cls: kd[0], e, ang, R0}; });
  GC = [gb.x + gb.w / 2, gb.y + gb.h / 2]; GR = [gb.w * .62, gb.h * .78];
  layoutLabels(hp);
  measure();
}

/* ================================================================ scenes: each writes a target for every particle */
function sky(o, t, alpha) {
  for (let q = 0; q < POOL; q++) { const i = NK + q, r1 = R[i * 3], r2 = R[i * 3 + 1], r3 = R[i * 3 + 2];
    put(o, i, r1 * W + Math.sin(t * .05 + r3 * TAU) * 10, r2 * H + Math.cos(t * .04 + r1 * TAU) * 6, 1.1 + r3 * 1.2, INK, (.025 + .045 * r3) * alpha); }
}
/* the island: optional slow light wave, cursor lens, scanning band, and the radial reveal of the intro */
function land(o, X, Y, t, alpha, size, opt = {}) {
  const lens = opt.lens && mode === "landing", band = opt.band;
  for (let q = 0; q < LN; q++) {
    let x = X[q], y = Y[q], a = alpha, s = size;
    if (opt.wave && !REDUCE) a *= .7 + .3 * Math.sin(t * .75 - (x * .0062 + y * .0041));
    if (opt.reveal != null) a *= clamp(opt.reveal - LD[q] * 1.6, 0, 1);
    if (lens) { const dx = x - mouse[0], dy = y - mouse[1], d2 = dx * dx + dy * dy;
      if (d2 < LENS2) { const d = Math.sqrt(d2) || 1, k = 1 - d / LENS, kk = k * k; x += dx / d * 9 * kk; y += dy / d * 9 * kk; a = Math.min(1, a + .5 * kk); s *= 1 + .7 * kk; } }
    if (band) { const h = Math.max(0, 1 - Math.abs(x - band.x) / (band.w * 1.4)); if (h > 0) { a = Math.min(1, a + .45 * h * h); s *= 1 + .5 * h * h; } }
    put(o, L0 + q, x, y, s, LANDC, a);
  }
}
function listingDots(o, t, X, Y, alpha, color, sizeK, lens, par) {
  const inside = mouse[0] > -1e3, mx = inside ? (mouse[0] - W / 2) * par : 0, my = inside ? (mouse[1] - H / 2) * par : 0;
  const useLens = lens && mode === "landing" && inside;
  for (let i = 0; i < NK; i++) {
    const j = i % N, s = (i / N) | 0, r1 = R[i * 3], r2 = R[i * 3 + 1], r3 = R[i * 3 + 2], rn = RN[j];
    let x = X[j] + mx, y = Y[j] + my;
    if (s === 0) {
      let sz = (3 + rn * 3.2) * dot * sizeK, a = alpha * (REDUCE ? 1 : .84 + .16 * Math.sin(t * (.7 + r1 * 1.7) + r2 * TAU));
      if (useLens) { const dx = x - mouse[0], dy = y - mouse[1], d2 = dx * dx + dy * dy; if (d2 < LENS2) { const k = 1 - Math.sqrt(d2) / LENS; sz *= 1 + 1.1 * k * k; a = Math.min(1, a + .2 * k); } }
      put(o, i, x + Math.sin(t * .3 + r1 * TAU) * .4, y + Math.cos(t * .27 + r2 * TAU) * .4, sz, color[j], a);
    } else {
      const ang = r1 * TAU + t * .05 * (r2 - .5), rad = 1 + r2 * r2 * dustR * .7;
      put(o, i, x + Math.cos(ang) * rad + mx * .6, y + Math.sin(ang) * rad * .8 + my * .6, (2.2 + r3 * 3.4) * dot, DUST, (.03 + .04 * r3) * alpha);
    }
  }
}
function fillHero(o, t) {
  const reveal = introT0 ? (performance.now() - introT0) / 1000 * 1.05 : 9;
  listingDots(o, t, HX, HY, .93, ORC, 1, true, .01);
  sky(o, t, 1);
  land(o, LHX, LHY, t, .42, 2.1 * dot, {wave: true, lens: true, reveal});
}
/* chapter 01: a scanning band crosses the island — the agent reading every listing; colour = rent */
const SCAN = {x: 0, w: 40};
function scanBand(t) { const span = ISL.x1 - ISL.x0; SCAN.w = Math.max(28, span * .05); SCAN.x = ISL.x0 - span * .1 + frac(t / 8) * span * 1.2; return SCAN; }
function fillScan(o, t) {
  const b = scanBand(t);
  for (let i = 0; i < NK; i++) {
    const j = i % N, s = (i / N) | 0, r1 = R[i * 3], r2 = R[i * 3 + 1], r3 = R[i * 3 + 2], rn = RN[j], x = HX[j], y = HY[j];
    const h = Math.max(0, 1 - Math.abs(x - b.x) / b.w), hh = h * h;
    if (s === 0) put(o, i, x, y, (2.6 + rn * 3.4) * dot * (1 + .9 * hh), hh > .01 ? mixc(RCOL[j], WHITE, .55 * hh) : RCOL[j], .96);
    else { const ang = r1 * TAU, rad = 1 + r2 * r2 * dustR * .8;
      put(o, i, x + Math.cos(ang) * rad, y + Math.sin(ang) * rad * .8, (1.6 + r3 * 2.6) * dot, RCOL[j], .05 + .25 * hh); }
  }
  sky(o, t, .5);
  land(o, LHX, LHY, t, .26, 1.9 * dot, {band: b});
}
const fw = y => lerp(F.top, F.bot, Math.pow(clamp((y - F.y0) / (F.y1 - F.y0), 0, 1), .75));
function fillFunnel(o, t) {
  for (let i = 0; i < NK; i++) {
    const j = i % N, s = (i / N) | 0, r1 = R[i * 3], r2 = R[i * 3 + 1], r3 = R[i * 3 + 2];
    if (TOP[j] && s === 0) { const k = TOP[j] - 1; put(o, i, F.x + (k - 4.5) * F.pod, F.y1 + 66, 8 + 1.4 * Math.sin(t * 2.2 + k), OR_HI, 1); continue; }
    const d = DROP[j], v = frac(t * .05 * (.7 + .6 * r2) + r1 + s * .37);
    if (d >= GATES) {
      const y = lerp(F.y0 - 34, F.y1 + 26, v), w = fw(y);
      put(o, i, F.x + (r3 - .5) * w * .92, y, s ? 2 : 3, ORC[j], (s ? .4 : .95) * smooth(0, .08, v) * (1 - smooth(.9, 1, v)));
    } else {
      const gy = F.gates[d], fall = .6;
      if (v < fall) { const y = lerp(F.y0 - 34, gy, v / fall), w = fw(y);
        put(o, i, F.x + (r3 - .5) * w * .92, y, s ? 1.9 : 2.8, ORC[j], (s ? .32 : .85) * smooth(0, .1, v)); }
      else { const u = (v - fall) / (1 - fall), side = r2 < .5 ? -1 : 1, w = fw(gy);
        put(o, i, F.x + side * (w / 2 + 6 + u * (50 + r1 * 110)), gy + u * u * (80 + r3 * 90), s ? 1.8 : 2.6, mixc(ORC[j], GRAY, Math.min(1, u * 1.6)), (s ? .28 : .7) * (1 - u)); }
    }
  }
  for (let q = 0; q < POOL; q++) {
    const i = NK + q;
    if (q < 1600) { const side = q & 1 ? 1 : -1, u = (q >> 1) / 800, y = lerp(F.y0 - 34, F.y1, u);
      put(o, i, F.x + side * (fw(y) / 2 + 4), y, 1.8, BLUE, .16 + .12 * Math.sin(u * 30 - t * 3)); }
    else put(o, i, R[i * 3] * W, R[i * 3 + 1] * H, 1.2, INK, .025);
  }
  land(o, LHX, LHY, t, 0, 1.4 * dot);                           // the island fades where it is
}
function along(r, v) {
  const d = v * r.len; let lo = 0, hi = r.cum.length - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (r.cum[m] < d) lo = m; else hi = m; }
  const seg = r.cum[hi] - r.cum[lo] || 1, u = (d - r.cum[lo]) / seg, a = r.pts[lo], b = r.pts[hi];
  return [lerp(a[0], b[0], u), lerp(a[1], b[1], u)];
}
function traveller(o, i, t) {
  if (!ROUTES.length) { put(o, i, W / 2, H / 2, 1, BLUE, 0); return; }
  const r1 = R[i * 3], r2 = R[i * 3 + 1], r3 = R[i * 3 + 2], rt = ROUTES[(i * 7 + (i >> 3)) % ROUTES.length];
  const v = frac(t * rt.speed * (.75 + .5 * r1) + r2), [x, y] = along(rt, v);
  put(o, i, x + (r3 - .5) * 2.4, y + (r1 - .5) * 2.4, 1.5 + r3 * 1.2, mixc(OR_HI, BLUE, v), .2 + .5 * Math.sin(v * Math.PI));
}
function fillCommute(o, t) {
  for (let i = 0; i < NK; i++) {
    const j = i % N, s = (i / N) | 0;
    if (s === 0) { if (TOP[j]) put(o, i, CX[j], CY[j], (7 + 1.3 * Math.sin(t * 2.4 + TOP[j])) * Math.max(.8, dot), OR_HI, 1);
      else put(o, i, CX[j], CY[j], (2.8 + RN[j] * 1.4) * dot, CCOL[j], .92); continue; }
    put(o, i, CX[j], CY[j], 2 * dot, CCOL[j], 0);
  }
  for (let q = 0; q < POOL; q++) { const i = NK + q; if (q < POOL * .55) traveller(o, i, t); else put(o, i, R[i * 3] * W, R[i * 3 + 1] * H, 1.2, INK, .025); }
  land(o, LCX, LCY, t, .2, 1.9 * dot, {wave: true});
}
function fillEvidence(o, t) {
  for (let i = 0; i < NK; i++) {
    const j = i % N, s = (i / N) | 0;
    if (j === SHOW && s === 0) put(o, i, EVC[0], EVC[1], 14 + 2.4 * Math.sin(t * 2), OR_HI, 1);
    else if (s === 0) put(o, i, HX[j], HY[j], 2 * dot, ORC[j], .08);
    else put(o, i, HX[j], HY[j], 1.5, DUST, 0);
  }
  const E = NODES.length || 1;
  for (let q = 0; q < POOL; q++) {
    const i = NK + q, r1 = R[i * 3], r2 = R[i * 3 + 1], r3 = R[i * 3 + 2], nd = NODES[q % E];
    if (!nd) { put(o, i, EVC[0], EVC[1], 1, INK, 0); continue; }
    if (q < E * 46) { const a = (q / E) / 46 * TAU + t * .6; put(o, i, nd.x + Math.cos(a) * 15, nd.y + Math.sin(a) * 15, 2.2, nd.col, .7); continue; }
    const v = frac(t * .17 * (.8 + .4 * r1) + r2), e = v * v, nx = -(EVC[1] - nd.y), ny = EVC[0] - nd.x, nl = Math.hypot(nx, ny) || 1;
    const wob = Math.sin(v * Math.PI) * (r3 - .5) * 30;
    put(o, i, lerp(nd.x, EVC[0], e) + nx / nl * wob, lerp(nd.y, EVC[1], e) + ny / nl * wob, 1.6 + r3 * 1.6, nd.col, .15 + .7 * Math.sin(v * Math.PI));
  }
  land(o, LHX, LHY, t, .08, 1.7 * dot);
}
function fillGuard(o, t) {
  for (let i = 0; i < NK; i++) {
    const j = i % N, s = (i / N) | 0, r1 = R[i * 3], r2 = R[i * 3 + 1], r3 = R[i * 3 + 2];
    if (s === 0) put(o, i, GX[j], GY[j], (1.8 + RN[j] * 1.6) * dot, ORC[j], .85);
    else { const a = r1 * TAU, rad = 1 + r2 * r2 * dustR * .5; put(o, i, GX[j] + Math.cos(a) * rad, GY[j] + Math.sin(a) * rad, 2 + r3 * 2, DUST, .04 + .05 * r3); }
  }
  const RING = 1500, A = 20;
  for (let q = 0; q < POOL; q++) {
    const i = NK + q, r1 = R[i * 3];
    if (q < RING) { const a = q / RING * TAU + t * .07, wave = .5 + .5 * Math.sin(a * 4 - t * 1.9);
      put(o, i, GC[0] + Math.cos(a) * GR[0], GC[1] + Math.sin(a) * GR[1], 1.8 + wave * 1.6, GREEN, .18 + .55 * wave); continue; }
    const g = q % A, idx = ((q - RING) / A) | 0, v = frac(t * .19 + g * .137) - idx * .0035;
    if (v < 0) { put(o, i, GC[0], GC[1], 1, RED, 0); continue; }
    const ang = g / A * TAU + .4 * Math.sin(g * 3.1), hx = GC[0] + Math.cos(ang) * GR[0], hy = GC[1] + Math.sin(ang) * GR[1];
    const sx = GC[0] + Math.cos(ang) * GR[0] * 2.4, sy = GC[1] + Math.sin(ang) * GR[1] * 2.4, tail = 1 - idx / 105;
    if (v < .5) { const u = v / .5; put(o, i, lerp(sx, hx, u), lerp(sy, hy, u), 1.8 + 2.2 * tail, RED, .9 * tail); }
    else { const u = (v - .5) / .5, da = ang + (r1 - .5) * 1.8;
      put(o, i, hx + Math.cos(da) * u * 130, hy + Math.sin(da) * u * 130, 1.6 * tail + 1, RED, (1 - u) * .75 * tail); }
  }
  land(o, LGX, LGY, t, .22, 1.5 * dot);
}
function fillCta(o, t) { listingDots(o, t, TX, TY, .55, ORC, 1, false, .006); sky(o, t, .7); land(o, LTX, LTY, t, .26, 1.9 * dot, {wave: true}); }
function fillApp(o) {
  for (let i = 0; i < NK; i++) { const j = i % N, s = (i / N) | 0; put(o, i, AX[j], AY[j], s ? 2 : 3.6, ORC[j], s ? 0 : .85); }
  for (let q = 0; q < POOL; q++) { const i = NK + q, k = i * 7; for (let c = 0; c < 6; c++) o[k + c] = cur[k + c]; o[k + 6] = 0; }
  for (let q = 0; q < LN; q++) put(o, L0 + q, LAX[q], LAY[q], 1.4, LANDC, 0);
}
const SCENES = {hero: fillHero, scan: fillScan, funnel: fillFunnel, commute: fillCommute, evidence: fillEvidence, guard: fillGuard, cta: fillCta, app: fillApp};

/* ================================================================ 2D layer: lines, stations, routes, gates, rings */
function curve(pts, color, width, alpha) {
  if (pts.length < 2 || alpha < .005) return;
  fx.globalAlpha = alpha; fx.strokeStyle = color; fx.lineWidth = width; fx.setLineDash([]);
  fx.beginPath(); fx.moveTo(pts[0][0], pts[0][1]);
  for (let k = 1; k < pts.length - 1; k++) fx.quadraticCurveTo(pts[k][0], pts[k][1], (pts[k][0] + pts[k + 1][0]) / 2, (pts[k][1] + pts[k + 1][1]) / 2);
  fx.lineTo(pts[pts.length - 1][0], pts[pts.length - 1][1]); fx.stroke();
}
function polyline(pts, color, width, alpha, dash) {
  if (pts.length < 2 || alpha < .005) return; fx.globalAlpha = alpha; fx.strokeStyle = color; fx.lineWidth = width; fx.setLineDash(dash || []);
  fx.beginPath(); fx.moveTo(pts[0][0], pts[0][1]); for (let k = 1; k < pts.length; k++) fx.lineTo(pts[k][0], pts[k][1]); fx.stroke();
}
function stationDots(zoomed, alpha) {
  if (alpha < .01) return;
  fx.setLineDash([]);
  for (const s of stations.hero) {
    const x = zoomed ? s.x2 : s.x, y = zoomed ? s.y2 : s.y, r = (s.big ? 2.6 : 1.6) * (zoomed ? 1.35 : 1) * dot;
    fx.globalAlpha = alpha; fx.fillStyle = "#fff"; fx.strokeStyle = s.big ? "#16181d" : s.c; fx.lineWidth = s.big ? 1.1 : .9;
    fx.beginPath(); fx.arc(x, y, r, 0, TAU); fx.fill(); fx.stroke();
  }
}
function drawFx(t, wt) {
  fx.clearRect(0, 0, W, H); fx.lineCap = "round"; fx.lineJoin = "round";
  const wh = (wt.hero || 0) + (wt.scan || 0) * .45 + (wt.cta || 0) * 0 + (wt.evidence || 0) * .12;
  if (wh > .01) { for (const [k, p] of Object.entries(lines.hero)) curve(p, LINE[k], 1.5 * dot, .5 * wh); stationDots(false, .9 * wh); }
  const ws = wt.scan || 0;
  if (ws > .01) {
    const b = scanBand(t), g = fx.createLinearGradient(b.x - b.w * 1.6, 0, b.x + b.w * 1.6, 0);
    g.addColorStop(0, "rgba(239,97,25,0)"); g.addColorStop(.5, "rgba(239,97,25,.09)"); g.addColorStop(1, "rgba(239,97,25,0)");
    fx.globalAlpha = ws; fx.fillStyle = g; fx.fillRect(b.x - b.w * 1.6, ISL.y0 - 30, b.w * 3.2, ISL.y1 - ISL.y0 + 60);
    polyline([[b.x, ISL.y0 - 30], [b.x, ISL.y1 + 30]], "#ef6119", 1, .5 * ws);
  }
  const wc = wt.commute || 0;
  if (wc > .01) {
    for (const [k, p] of Object.entries(lines.com)) curve(p, LINE[k], 1.6 * dot, .5 * wc);
    stationDots(true, .8 * wc);
    const [cx0, cy0] = F.anchor;                                  // as the crow flies: 5 / 10 / 15 km
    fx.setLineDash([2, 5]); fx.strokeStyle = "#16181d"; fx.lineWidth = 1;
    RINGS.forEach(km => { fx.globalAlpha = .38 * wc; fx.beginPath(); fx.arc(cx0, cy0, km * KM, 0, TAU); fx.stroke(); });
    fx.setLineDash([]);
    ROUTES.forEach(r => { const a = r.pts[0], b = r.pts[r.pts.length - 1], g = fx.createLinearGradient(a[0], a[1], b[0], b[1]);
      g.addColorStop(0, "#ef6119"); g.addColorStop(1, "#2f5bff"); curve(r.pts, "#ffffff", 4.5, .8 * wc); curve(r.pts, g, 2, .75 * wc); });
    const [ax, ay] = F.anchor;
    for (let k = 0; k < 3; k++) { const ph = frac(t * .35 + k / 3); fx.globalAlpha = (1 - ph) * .55 * wc; fx.strokeStyle = "#2f5bff"; fx.lineWidth = 1.4; fx.setLineDash([]);
      fx.beginPath(); fx.arc(ax, ay, 8 + ph * 90, 0, TAU); fx.stroke(); }
    fx.globalAlpha = wc; fx.fillStyle = "#2f5bff"; fx.beginPath(); fx.arc(ax, ay, 5.5, 0, TAU); fx.fill();
    fx.strokeStyle = "#fff"; fx.lineWidth = 2; fx.stroke();
  }
  const wf = wt.funnel || 0;
  if (wf > .01 && F.gates.length) {
    F.gates.forEach(y => { const w = fw(y); polyline([[F.x - w / 2 - 4, y], [F.x + w / 2 + 4, y]], "#e5484d", 1.2, .45 * wf, [3, 6]); });
    polyline([[F.x - 5.5 * F.pod, F.y1 + 66], [F.x + 4.5 * F.pod, F.y1 + 66]], "#ef6119", 1.2, .25 * wf);
  }
  const we = wt.evidence || 0;
  if (we > .01) NODES.forEach(n => { fx.globalAlpha = .22 * we; fx.strokeStyle = `rgb(${n.col.map(v => v * 255 | 0).join(",")})`; fx.lineWidth = 1.2; fx.setLineDash([]);
    fx.beginPath(); fx.moveTo(n.x, n.y); fx.lineTo(EVC[0], EVC[1]); fx.stroke(); });
  const wg = wt.guard || 0;
  if (wg > .01) { fx.globalAlpha = .3 * wg; fx.strokeStyle = "#12a150"; fx.lineWidth = 8; fx.shadowColor = "rgba(18,161,80,.5)"; fx.shadowBlur = 26; fx.setLineDash([]);
    fx.beginPath(); fx.ellipse(GC[0], GC[1], GR[0], GR[1], 0, 0, TAU); fx.stroke(); fx.shadowBlur = 0; }
  fx.globalAlpha = 1; fx.setLineDash([]);
}

/* ================================================================ labels */
function label(scene, html, cls, pos, anchor) {
  const el = document.createElement("div"); el.className = "plabel " + (cls || ""); el.innerHTML = html; $("#labels").append(el);
  labels.push({el, scene, pos, anchor: anchor || "translate(-50%,-50%)", shown: -1});
}
const keepIn = (x, y, hw, hh) => [clamp(x, (wide ? W * .5 : 8) + hw, W - hw - 12), clamp(y, 80 + hh, H - hh - 16)];
const gateText = f => (f.key && I18N.has("gate." + f.key)) ? tr("gate." + f.key, {x: f.arg}) : f.label.replace(/（.*?）|\(.*?\)/g, "").slice(0, 30);
function spaced(list, xy, minD, max, left) {
  const out = [];
  for (const a of list) { const [x, y] = xy(a); if (x < left || x > W - 40 || y < 70 || y > H - 30) continue;
    if (out.every(b => Math.hypot(b.x - x, b.y - y) >= minD)) out.push({a, x, y}); if (out.length >= max) break; }
  return out;
}
function layoutLabels(hp) {
  labels.forEach(l => l.el.remove()); labels.length = 0;
  const A = (D.areas || []).filter(a => a.listings >= 8), left = wide ? W * .52 : 10;
  spaced(A, a => hp(a.lat, a.lng), wide ? 150 : 110, wide ? 7 : 4, left)
    .forEach(({a, x, y}) => label("hero", esc(a.name.toUpperCase()), "", () => [x, y]));
  spaced(A.filter(a => a.median), a => hp(a.lat, a.lng), wide ? 125 : 92, wide ? 10 : 6, wide ? W * .46 : 10)
    .forEach(({a, x, y}) => label("scan", `<b>${esc(a.name)}</b><span>${esc(tr("lab.median", {x: "$" + fmt(a.median)}))}</span>`, "area", () => [x, y]));
  gateSteps.forEach((f, k) => { const y = F.gates[k]; if (y == null) return;
    label("funnel", `${esc(gateText(f))}<b>−${fmt(f.before - f.after)}</b>`, "gate", () => [F.x + fw(y) / 2 + 16, y], "translate(0,-50%)"); });
  if (D.funnel.length) label("funnel", esc(tr("lab.mouth", {n: fmt(D.funnel[0].before)})), "gate mouth", () => [F.x, F.y0 - 50]);
  D.top.slice(0, 10).forEach((tp, k) => label("funnel", `#${k + 1}`, "star", () => [F.x + (k - 4.5) * F.pod, F.y1 + 66], "translate(-50%,-190%)"));
  const last = D.funnel.length ? D.funnel[D.funnel.length - 1].after : 0;
  label("funnel", esc(tr("lab.passed", {n: fmt(last)})), "amber", () => [F.x, F.y1 + 30]);
  label("commute", `<small>${tr("lab.work")}</small>${esc(D.anchor.name.replace(/\s*\(.*\)/, ""))}`, "pcard cyan", () => [F.anchor[0], F.anchor[1] + 46]);
  RINGS.forEach(km => label("commute", esc(tr("lab.km", {n: km})), "ring", () => [F.anchor[0], F.anchor[1] - km * KM - 3], "translate(-50%,-100%)"));
  const rows = D.top.slice(0, 3).map((tp, k) => `<li><i>${k + 1}</i><span>${esc(tp.name)}</span><b>$${fmt(tp.rent)}</b><em>${esc(tr("unit.minN", {n: tp.commute ?? "?"}))}</em></li>`).join("");
  label("commute", `<small>${esc(tr("lab.top3"))}</small><ol>${rows}</ol>`, "pcard toplist", () => wide ? [W - 28, H - 28] : [W / 2, H * .62], wide ? "translate(-100%,-100%)" : "translate(-50%,0)");
  NODES.forEach(n => { const dx = Math.cos(n.ang), dy = Math.sin(n.ang);
    label("evidence", `<small>${tr("kind." + n.e.kind)}</small>${esc(n.e.display)}${n.e.quote ? `<q>${esc(n.e.quote.slice(0, 64))}</q>` : ""}`, "pcard " + n.cls,
      () => keepIn(n.x + dx * (n.R0 * .45 + 64), n.y + dy * (n.R0 * .12 + 18), 120, 40)); });
  if (SHOW >= 0 && D.showcase) label("evidence", `<small>${D.showcase.rank ? tr("lab.pick", {n: D.showcase.rank}) : tr("lab.passAll")}</small>${esc(D.showcase.name)} · $${fmt(D.showcase.rent)}`, "pcard amber", () => [EVC[0], EVC[1] + 50]);
  tr("guards").forEach(([n, d], k) => { const a = -Math.PI / 2 + (k + .5) / 5 * TAU;
    label("guard", `<small>${esc(d)}</small>${esc(n)}`, "pcard " + (k % 2 ? "red" : "mint"), () => keepIn(GC[0] + Math.cos(a) * GR[0] * 1.32, GC[1] + Math.sin(a) * GR[1] * 1.3, 95, 30)); });
}
function placeLabels(t, wt) {
  for (const l of labels) {
    const w = mode === "landing" ? (wt[l.scene] || 0) : 0;
    if (w < .02) { if (l.shown !== 0) { l.el.style.opacity = 0; l.shown = 0; } continue; }
    const [x, y] = l.pos(t); l.el.style.transform = `translate3d(${x.toFixed(1)}px,${y.toFixed(1)}px,0) ${l.anchor}`;
    l.el.style.opacity = smooth(.62, .97, w).toFixed(3); l.shown = 1;      // out early, in late: no overlap mid-way
  }
}

/* ================================================================ scroll → scenes */
function measure() { sections = $$("#landing [data-scene]").map(el => ({el, scene: el.dataset.scene, top: el.offsetTop, h: el.offsetHeight})); }
function mix() {
  if (mode !== "landing") return {a: "app", b: "app", w: 0, k: -1};
  if (!sections.length) return {a: "hero", b: "hero", w: 0, k: 0};
  const y = scrollY + H * .5; let k = sections.findIndex(s => y >= s.top && y < s.top + s.h);
  if (k < 0) k = y < sections[0].top ? 0 : sections.length - 1;
  const s = sections[k], nx = sections[k + 1], p = (y - s.top) / s.h;
  return {a: s.scene, b: nx ? nx.scene : s.scene, w: nx ? smooth(.56, 1, p) : 0, k, p};   // long, soft hand-overs
}
let activeK = -2;
function onScroll() {
  body.classList.toggle("scrolled", scrollY > H * .45);
  const m = mix(); if (m.k === activeK) return; activeK = m.k;
  sections.forEach((s, i) => s.el.classList.toggle("active", i === m.k));
  body.classList.toggle("at-cta", sections[m.k]?.scene === "cta");                // centred copy: no side veil
  $$("#chapters button").forEach(b => b.classList.toggle("on", b.dataset.to === sections[m.k]?.scene));
  const el = sections[m.k]?.el; if (el) countUp(el);
}
function countUp(root) {
  $$("[data-count]", root).forEach(el => { if (el.dataset.done) return; el.dataset.done = 1;
    const end = STATS[el.dataset.count] || 0, t1 = performance.now();
    if (REDUCE) { el.textContent = fmt(end); return; }
    const step = now => { const u = Math.min(1, (now - t1) / 1400), e = 1 - Math.pow(1 - u, 4); el.textContent = fmt(Math.round(end * e)); if (u < 1) requestAnimationFrame(step); };
    requestAnimationFrame(step); setTimeout(() => { el.textContent = fmt(end); }, 1600); });
}

/* ================================================================ frame loop */
function frame(now) { raf = requestAnimationFrame(frame); tick(now); }
function tick(now) {
  const t = (now - t0) / 1000, m = mix();
  const wt = {}; wt[m.a] = 1 - m.w; wt[m.b] = (wt[m.b] || 0) + m.w;
  SCENES[m.a](tA, t);
  if (m.w > .001 && m.b !== m.a) { SCENES[m.b](tB, t); const w = m.w; for (let k = 0; k < tgt.length; k++) tgt[k] = tA[k] + (tB[k] - tA[k]) * w; }
  else tgt.set(tA);
  const key = m.a + "|" + (m.w > .001 ? m.b : ""); if (key !== lastScene) { lastScene = key; stableSince = now; }
  const settled = mode === "landing" && m.w < .001 && now - stableSince > 900;
  const boost = mode === "toApp" ? 2.6 : (1 + 1.6 * smooth(300, 1400, now - stableSince) * (m.w < .001 ? 1 : 0));
  const intro = introT0 ? smooth(0, 2600, now - introT0) : 1;
  const ca = mode === "toApp" ? .14 : .09 * (.4 + .6 * intro);
  for (let i = 0; i < P; i++) {
    const k = i * 7, s = stiff[i] * boost * (.35 + .65 * intro), tx = tgt[k], ty = tgt[k + 1];
    if (settled && Math.abs(tx - prevT[i * 2]) + Math.abs(ty - prevT[i * 2 + 1]) > 140) { cur[k] = tx; cur[k + 1] = ty; vel[i * 2] = vel[i * 2 + 1] = 0; cur[k + 6] = 0; }
    prevT[i * 2] = tx; prevT[i * 2 + 1] = ty;
    const vx = vel[i * 2] * .78 + (tx - cur[k]) * s, vy = vel[i * 2 + 1] * .78 + (ty - cur[k + 1]) * s;
    vel[i * 2] = vx; vel[i * 2 + 1] = vy; cur[k] += vx; cur[k + 1] += vy;
    for (let c = 2; c < 7; c++) cur[k + c] += (tgt[k + c] - cur[k + c]) * ca;
  }
  drawFx(t, mode === "landing" ? wt : {});
  placeLabels(t, wt);
  draw();
}
function startLoop() { if (!raf) raf = requestAnimationFrame(frame); }
function stopLoop() { if (raf) cancelAnimationFrame(raf); raf = 0; }

/* ================================================================ setup */
const STATS = {};
function decodeLand(L) {
  const cells = [];
  if (L && L.rows) for (const row of L.rows) { const r = row[0], lat = L.lat0 + r * L.dlat, off = r % 2 ? .5 : 0;
    for (let k = 1; k < row.length; k += 2) for (let c = row[k]; c <= row[k + 1]; c++) cells.push([lat, L.lng0 + (c + off) * L.dlng]); }
  return cells;
}
function setup(d, keepParticles) {
  D = d || {points: [], funnel: [], drop: [], top: [], lines: {}, evidence: [], anchor: {name: "", lat: RAFFLES[0], lng: RAFFLES[1]}, evals: {}, sources: {}, areas: []};
  const n = D.points.length, cells = decodeLand(D.land);
  if (!keepParticles || n !== N || cells.length !== LN) {
    N = n; K = N ? clamp(Math.ceil(7000 / N), 1, 3) : 1; NK = N * K; LN = cells.length; L0 = NK + POOL; P = L0 + LN;
    cur = new Float32Array(P * 7); tA = new Float32Array(P * 7); tB = new Float32Array(P * 7); tgt = new Float32Array(P * 7);
    vel = new Float32Array(P * 2); prevT = new Float32Array(P * 2); R = new Float32Array(P * 3); stiff = new Float32Array(P);
    for (let k = 0; k < R.length; k++) R[k] = Math.random();
    for (let i = 0; i < P; i++) stiff[i] = i >= L0 ? .05 : .012 + R[i * 3 + 2] * .02;   // land moves as one sheet
    const A = () => new Float32Array(N), B = () => new Float32Array(LN);
    HX = A(); HY = A(); CX = A(); CY = A(); GX = A(); GY = A(); TX = A(); TY = A(); AX = A(); AY = A();
    LLA = B(); LLN = B(); LD = B(); LHX = B(); LHY = B(); LCX = B(); LCY = B(); LGX = B(); LGY = B(); LTX = B(); LTY = B(); LAX = B(); LAY = B();
    RN = A(); DROP = new Uint8Array(N); TOP = new Uint8Array(N); keepParticles = false;
  }
  cells.forEach(([la, ln], q) => { LLA[q] = la; LLN[q] = ln; LD[q] = Math.hypot(la - RAFFLES[0], (ln - RAFFLES[1])) / .43; });
  // funnel: only the steps that removed something get a gate; each listing drops at its real step
  const steps = D.funnel, gateOf = []; gateSteps = [];
  steps.forEach((f, k) => { if (f.before - f.after > 0) { gateOf[k] = gateSteps.length; gateSteps.push(f); } else gateOf[k] = -1; });
  GATES = gateSteps.length;
  ORC = new Array(N); RCOL = new Array(N); CCOL = new Array(N);
  for (let j = 0; j < N; j++) { const rent = D.points[j][2] || 0; RN[j] = clamp((rent || 2500) - 900, 0, 5600) / 5600; ORC[j] = mixc(OR_LO, OR_HI, RN[j]); RCOL[j] = rentColor(rent); CCOL[j] = commuteColor(D.commute ? D.commute[j] : -1);
    const dk = D.drop[j]; DROP[j] = dk == null || dk >= steps.length || gateOf[dk] < 0 ? GATES : gateOf[dk]; }
  TOP.fill(0); D.top.forEach((tp, k) => { if (tp.i != null) TOP[tp.i] = k + 1; });
  SHOW = D.showcase ? D.showcase.i : (D.top[0]?.i ?? -1);
  layout();
  if (!keepParticles) {
    const [ox, oy] = fitProj(SG, heroBox())(RAFFLES[0], RAFFLES[1]);
    for (let i = 0; i < L0; i++) { const k = i * 7; cur[k] = ox + (R[i * 3] - .5) * 6; cur[k + 1] = oy + (R[i * 3 + 1] - .5) * 6; cur[k + 2] = 1; cur[k + 6] = 0; }
    for (let q = 0; q < LN; q++) { const k = (L0 + q) * 7; cur[k] = LHX[q]; cur[k + 1] = LHY[q]; cur[k + 2] = 1; cur[k + 6] = 0; }
    introT0 = REDUCE ? 0 : performance.now();
  }
  fillStats(); fillLegend();
  onScroll();
}
function fillStats() {
  if (!D) return;
  const steps = D.funnel, last = steps.length ? steps[steps.length - 1].after : 0, ev = D.evals || {};
  Object.assign(STATS, {total: D.total || N, with_coords: D.with_coords || N, survivors: last, top: D.top.length});
  const comm = D.top.map(x => x.commute).filter(v => v != null);
  const text = {total: fmt(D.total || N), sources: Object.keys(D.sources || {}).length || 5, asr: ev.asr != null ? Math.round(ev.asr * 100) + "%" : "—",
    fpr: ev.fpr != null ? Math.round(ev.fpr * 100) + "%" : "—", mae: ev.commute_mae ?? "—", avg_commute: comm.length ? Math.round(comm.reduce((a, b) => a + b, 0) / comm.length) : "—",
    rag: ev.rag != null ? Math.round(ev.rag * 100) + "%" : "—", tasks: ev.tasks ? `${ev.tasks[0]}/${ev.tasks[1]}` : "—",
    learn: ev.learn_wins ? `${ev.learn_wins[0]}/${ev.learn_wins[1]}` : "—", snapshot: D.snapshot_date ? D.snapshot_date.replace(/-/g, ".") : "—"};
  $$("[data-stat]").forEach(el => { const v = text[el.dataset.stat]; if (v != null) el.textContent = v; });
  $$("[data-count]").forEach(el => { if (el.dataset.done) el.textContent = fmt(STATS[el.dataset.count] || 0); });
}
const SRC_ORDER = ["srx", "propertyguru", "edgeprop", "xiaohongshu", "carousell"];
const srcName = k => I18N.has("srcname." + k) ? tr("srcname." + k) : ({srx: "SRX", propertyguru: "PropertyGuru", edgeprop: "EdgeProp", carousell: "Carousell"}[k] || k);
function fillLegend() {
  const lg = $("[data-legend]");
  if (lg) {
    const css = c => `rgb(${c.map(v => Math.round(v * 255)).join(",")})`;
    lg.querySelector(".lg-bar").style.background = `linear-gradient(90deg,${RENT_STOPS.map(([, c]) => css(c)).join(",")})`;
    lg.querySelector(".lg-ticks").innerHTML = RENT_STOPS.map(([r], k) => `<span>$${r >= 1000 ? (r / 1000).toFixed(r % 1000 ? 1 : 0) + "k" : r}${k === RENT_STOPS.length - 1 ? "+" : ""}</span>`).join("");
  }
  const lc = $("[data-legend-commute]");
  if (lc) {
    const css = c => `rgb(${c.map(v => Math.round(v * 255)).join(",")})`;
    lc.querySelector(".lg-bar").style.background = `linear-gradient(90deg,${COMMUTE_STOPS.map(([, c]) => css(c)).join(",")})`;
    lc.querySelector(".lg-ticks").innerHTML = COMMUTE_STOPS.map(([m], k) => `<span>${k === 0 ? "≤" : ""}${m}${k === COMMUTE_STOPS.length - 1 ? "+" : ""}</span>`).join("");
    const note = lc.querySelector("[data-anchor]"); if (note) note.textContent = (D.anchor.name || "").replace(/\s*MRT$/, "");
  }
  const sb = $("[data-srcbar]"), src = D?.sources || {};
  if (sb) {
    const keys = SRC_ORDER.filter(k => src[k]);
    sb.innerHTML = `<div class="sb-head">${esc(tr("s1.src"))}</div><div class="sb-bar">${keys.map((k, i) => `<i class="s${i}" style="flex:${src[k]}"></i>`).join("")}</div>
      <div class="sb-keys">${keys.map((k, i) => `<span><i class="s${i}"></i>${esc(srcName(k))}<b>${fmt(src[k])}</b></span>`).join("")}</div>`;
  }
}

/* ================================================================ hero details */
function reveal() {
  const els = [$(".kicker"), ...$$(".hero h1 .line"), $(".lede"), $(".hero .ask"), $("[data-examples]"), $(".hero-meta")];
  els.forEach((el, k) => { if (!el) return; el.classList.add("reveal"); el.classList.remove("in"); setTimeout(() => el.classList.add("in"), 250 + k * 110); });
}
let typeW = 0, typeC = 0, typeDir = 1, typeHold = 0;
function typewriter() {
  const inp = $(".hero .ask input");
  setInterval(() => {
    if (document.activeElement === inp || inp.value) { inp.placeholder = tr("ask.focus"); return; }
    if (typeHold > 0) { typeHold--; return; }
    const list = tr("typed"), s = list[typeW % list.length]; typeC += typeDir; inp.placeholder = s.slice(0, typeC);
    if (typeC >= s.length) { typeDir = -1; typeHold = 34; } else if (typeC <= 0) { typeDir = 1; typeW = (typeW + 1) % list.length; typeHold = 6; }
  }, 55);
}
function examples() {
  const box = $("[data-examples]"), ex = tr("ex");
  box.innerHTML = ex.map(([l], k) => `<button type="button" data-k="${k}">${esc(l)}</button>`).join("");
  box.querySelectorAll("button").forEach(b => b.onclick = () => { const q = tr("ex")[+b.dataset.k][1], form = $(".hero .ask");
    form.querySelector("input").value = q; enterApp(q, form); });
}

/* ================================================================ landing → app → landing */
function computeApp() {
  for (let j = 0; j < N; j++) { const [x, y] = App.project(D.points[j][0], D.points[j][1]); AX[j] = x; AY[j] = y; }
  for (let q = 0; q < LN; q++) { const [x, y] = App.project(LLA[q], LLN[q]); LAX[q] = x; LAY[q] = y; }
}
function flip(form, text) {
  const g = $("#flipGhost"), a = form.getBoundingClientRect(), b = App.composerRect();
  g.textContent = text; g.style.display = "flex";
  g.animate([
    {left: a.left + "px", top: a.top + "px", width: a.width + "px", height: a.height + "px", borderRadius: "999px", opacity: 1},
    {left: (b.left + 36) + "px", top: b.top + "px", width: b.width + "px", height: b.height + "px", borderRadius: "16px", opacity: 1, offset: .82},
    {left: (b.left + 36) + "px", top: b.top + "px", width: b.width + "px", height: b.height + "px", borderRadius: "16px", opacity: 0}],
    {duration: 1500, easing: "cubic-bezier(.16,1,.3,1)", fill: "forwards"}).onfinish = () => { g.style.display = "none"; };
}
function enterApp(text, form) {
  if (mode !== "landing") return;
  mode = "toApp";
  App.prepare(); if (D) computeApp();
  body.classList.add("to-app");
  if (text && form) flip(form, text);
  setTimeout(() => App.showMap(), 650);
  setTimeout(() => { $("#stage").style.opacity = 0; }, 1150);
  setTimeout(() => App.showPanels(), 900);
  setTimeout(() => App.enter(text), 1300);
  setTimeout(() => { body.classList.add("mode-app"); body.classList.remove("mode-landing", "to-app"); mode = "app"; stopLoop();
    history.replaceState(null, "", "#chat"); }, 2100);
}
function exitApp() {
  if (mode !== "app") return;
  mode = "toLanding";
  if (D) { computeApp(); for (let i = 0; i < NK; i++) { const j = i % N, k = i * 7; cur[k] = AX[j]; cur[k + 1] = AY[j]; cur[k + 6] = 0; vel[i * 2] = vel[i * 2 + 1] = 0; }
    for (let q = 0; q < LN; q++) { const k = (L0 + q) * 7; cur[k] = LAX[q]; cur[k + 1] = LAY[q]; cur[k + 6] = 0; } }
  App.hide();
  setTimeout(() => {
    body.classList.remove("mode-app"); body.classList.add("mode-landing"); window.scrollTo(0, 0); measure(); activeK = -2; onScroll();
    $("#stage").style.opacity = 1; mode = "landing"; lastScene = ""; reveal(); startLoop(); history.replaceState(null, "", location.pathname + location.search);
  }, 450);
}

/* ================================================================ boot */
try { G = initGL(); } catch (e) { console.warn("WebGL unavailable, using 2D", e); G = null; }
$("#stage").style.transition = "opacity .9s cubic-bezier(.16,1,.3,1)";
$$("[data-ask]").forEach(f => f.addEventListener("submit", e => { e.preventDefault(); const q = f.querySelector("input").value.trim(); enterApp(q, q ? f : null); }));
$$("[data-enter]").forEach(b => b.onclick = () => enterApp("", null));
$$("[data-home]").forEach(a => a.onclick = e => { e.preventDefault(); if (mode === "app") exitApp(); else window.scrollTo({top: 0, behavior: "smooth"}); });
$$("#chapters button").forEach(b => b.onclick = () => { const s = sections.find(x => x.scene === b.dataset.to); if (s) window.scrollTo({top: s.top + H * .3, behavior: "smooth"}); });
addEventListener("scroll", onScroll, {passive: true});
addEventListener("pointermove", e => { mouse = [e.clientX, e.clientY]; }, {passive: true});
document.addEventListener("pointerleave", () => { mouse = [-1e4, -1e4]; });
let rt = 0; addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { layout(); onScroll(); }, 120); });
addEventListener("lumen:lang", () => { examples(); window.lumenData.then(d => { if (d) setup(d, true); }); });
examples(); typewriter();
if (location.hash === "#chat") {
  mode = "app"; body.classList.add("mode-app"); body.classList.remove("mode-landing");
  App.prepare(); App.showMap(); App.showPanels(); App.enter("");
  window.lumenData.then(d => setup(d));
} else {
  layout(); reveal();
  window.lumenData.then(d => { setup(d); startLoop(); });
}
let simNow = 0;
window.Lumen = {enterApp, exitApp, get mode() { return mode; },
  // For testing in a hidden browser tab (where requestAnimationFrame does not run): advance n frames.
  advance(frames = 60) { simNow = Math.max(simNow, performance.now()); for (let k = 0; k < frames; k++) { simNow += 16.7; tick(simNow); } return mode; }};
})();
