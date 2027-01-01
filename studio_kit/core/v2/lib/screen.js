// 屏幕和滤镜（规则 8.8，用户 2026-12-31 定）：滤镜只长在“屏幕”里，真人、实拍、照片和外面的底是干净的。还没在成片里用过。放在 library.js 之后加载，看效果双击 屏幕_试看.html
//   await scrLoad()                       用前先加载一次（机器的图在 screens/，约 2.7 MB）
//   fxScr(名字, ctx, 已过秒, { 画: [画法, …], 字: [...], at: [...], 滤镜: 1 })
//   画法 = (c, 秒) => 按 1920×1080 画满，截图、视频、网页、图表都行；滤镜默认 1，轻一点 0.55，关掉 0
//   几台屏依次亮  画 3 个，字 3 个名字，at 每台亮起的秒数 [.35, 2.3, 4.3]，全景 = 退回看全的秒数
//   窗口叠满      画 1–9 个，字是窗口标题；全 = 主窗口放大的秒数
//   推进屏幕      画 [屏里原来的, 换上来的]，机器: "监视器" | "笔记本"；换 = 花屏换画面的秒数。推到最后，画面铺满、滤镜退掉，直接接下一镜
//   屏上压数字    画 [网页或表格]，字 [数字]，at [压上来的秒数]；留 = [[x,y,w,h], …] 压暗后还亮着的格子
//   花屏换镜      scrCut(ctx, k 0–1, 画A, 画B)，约 0.26 秒，一条片子最多两三次
// 底层：SCR.room 一间房里的机器，SCR.lens 把整块画面鼓起来；机身、屏幕照亮周围的光、遮罩、弧面网格是 Blender 渲好的，来源看 screens/素材来源.md
const SCR = (() => {
  const cv = Object.assign(document.createElement("canvas"), { width: 1920, height: 1080 }), g = cv.getContext("webgl2", { alpha: true, premultipliedAlpha: true, preserveDrawingBuffer: true, antialias: true });
  const LIB = `#version 300 es
precision highp float;out vec4 o;uniform sampler2D C,D;uniform float T,fx,tear,sw,noise,on,lines,seed;
float h(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
vec4 pick(vec2 u,float s){return s>.5?texture(D,u):texture(C,u);}
vec4 crt(vec2 v){float f=floor(T*24.),b=floor(v.y*34.),b2=floor(v.y*13.);vec2 u=v;float r=h(vec2(b,f+seed)),q=h(vec2(b2,f*.5+seed+7.));
 u.x+=tear*((r-.5)*.085*step(.55,h(vec2(b,f+3.)))+(q-.5)*.05);float s=step(h(vec2(b2,seed+floor(v.x*3.+q*2.)*.37)),sw*1.02-.01);
 vec2 e=v-.5;float dx=(.0011+.006*dot(e,e))*fx+.0042*tear*fx*(.3+r);
 vec4 a=pick(u,s),R=pick(u+vec2(dx,0.),s),B=pick(u-vec2(dx,0.),s);vec4 k=vec4(R.r,a.g,B.b,max(a.a,max(R.a,B.a)));
 if(noise>0.){float n=h(floor(v*vec2(300.,170.))+f*1.7);k=mix(k,vec4(vec3(n*n*.8+.04),1.),noise);}
 float px=1./max(fwidth(v.y)*lines,1e-5),am=smoothstep(1.7,3.2,px)*fx*.26;k.rgb*=1.-am*(.5+.5*cos(v.y*lines*6.2832));k.rgb*=1.+am*.42;
 float w=fract(v.y*.7-T*.16);k.rgb*=1.+fx*.07*smoothstep(.0,.12,w)*smoothstep(.3,.12,w);
 k.rgb+=tear*fx*.07*step(.95,h(vec2(floor(v.y*90.),f)))*k.a;return k;}`;
  const FS = {
    room: LIB + `in vec2 v;uniform sampler2D A,G,M;uniform vec4 Z;uniform vec3 t0,t1,t2;uniform float dim;void main(){vec2 u=(v-Z.zw)/Z.x;vec2 c=u;vec3 b=texture(A,c).rgb,q=texture(G,c).rgb,w=texture(M,c).rgb;float mk=max(w.r,max(w.g,w.b));q*=1.-mk;o=vec4((b+(q.r*t0+q.g*t1+q.b*t2))*dim,1.);}`,
    mesh: LIB + `in vec2 v;in vec2 p;uniform sampler2D M;uniform vec3 ch;uniform float one,flatK;void main(){vec4 k=crt(v);vec2 e=v*(1.-v);float vg=pow(clamp(16.*e.x*e.y*1.2,0.,1.),.16*fx*(1.-flatK));k.rgb*=vg;
 float a=abs(v.y-.5)*2.,y=smoothstep(on*1.02,on*1.02-.05,a);k.rgb=k.rgb*y*(1.+2.2*(1.-on))*step(.001,on);vec3 mm=texture(M,p).rgb;float m=mix(mix(dot(mm,ch),mm.g,one),1.,flatK);o=vec4(k.rgb*m,flatK*m);}`,
    lens: LIB + `in vec2 v;uniform float bulge,defocus,asp;uniform vec2 ct;void main(){vec2 p=(v-ct)*vec2(asp,1.);float r2=dot(p,p);vec2 s=p*(1.+bulge*(r2-.16));vec2 u=s/vec2(asp,1.)+ct;if(u.x<0.||u.y<0.||u.x>1.||u.y>1.){o=vec4(0.);return;}
 vec4 k=crt(u);float z=defocus*smoothstep(.10,.75,r2);if(z>.002){vec4 a=k;float n=1.;for(int i=0;i<18;i++){float t=float(i)*2.39996,d=sqrt((float(i)+.5)/18.)*z*.012;a+=texture(C,u+vec2(cos(t)/asp,sin(t))*d);n+=1.;}k=mix(k,a/n,clamp(z*2.5,0.,1.));}o=k;}` };
  const VQ = "#version 300 es\nin vec2 q;out vec2 v;void main(){v=vec2(q.x*.5+.5,.5-q.y*.5);gl_Position=vec4(q,0.,1.);}";
  const VM = "#version 300 es\nin vec2 q;in vec2 w;uniform vec4 Z;uniform vec4 F;uniform float flatK;out vec2 v,p;void main(){v=w;p=q;vec2 s=q*Z.x+Z.zw;s=mix(s,F.xy+w*F.zw,flatK);gl_Position=vec4(s.x*2.-1.,1.-s.y*2.,0.,1.);}";
  const P = {}; for (const n in FS) { const pr = g.createProgram(); [[g.VERTEX_SHADER, n === "mesh" ? VM : VQ], [g.FRAGMENT_SHADER, FS[n]]].forEach(([t, s]) => { const q = g.createShader(t); g.shaderSource(q, s); g.compileShader(q); if (!g.getShaderParameter(q, g.COMPILE_STATUS)) throw new Error(n + g.getShaderInfoLog(q)); g.attachShader(pr, q); }); g.bindAttribLocation(pr, 0, "q"); g.bindAttribLocation(pr, 1, "w"); g.linkProgram(pr); P[n] = { pr, u: {} }; }
  const U = (p, n, ...a) => { const l = n in p.u ? p.u[n] : (p.u[n] = g.getUniformLocation(p.pr, n)); if (l) g["uniform" + a.length + "f"](l, ...a); }, UI = (p, n, i) => { const l = g.getUniformLocation(p.pr, n); if (l) g.uniform1i(l, i); };
  const quad = g.createBuffer(); g.bindBuffer(g.ARRAY_BUFFER, quad); g.bufferData(g.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), g.STATIC_DRAW);
  const vb = g.createBuffer(), ib = g.createBuffer(), NX = 24, NY = 18, ix = []; for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) { const a = j * (NX + 1) + i; ix.push(a, a + 1, a + NX + 1, a + 1, a + NX + 2, a + NX + 1); } g.bindBuffer(g.ELEMENT_ARRAY_BUFFER, ib); g.bufferData(g.ELEMENT_ARRAY_BUFFER, new Uint16Array(ix), g.STATIC_DRAW);
  const cache = new Map(), slot = {}, blank = Object.assign(document.createElement("canvas"), { width: 2, height: 2 });
  const tex = (unit, name, im) => { im = im || blank; g.activeTexture(g.TEXTURE0 + unit); const still = !im.getContext || im.still; if (still && cache.has(im)) { g.bindTexture(g.TEXTURE_2D, cache.get(im)); return; } let x = still ? null : slot[name]; if (!x) { x = g.createTexture(); g.bindTexture(g.TEXTURE_2D, x); [[g.TEXTURE_WRAP_S, g.CLAMP_TO_EDGE], [g.TEXTURE_WRAP_T, g.CLAMP_TO_EDGE], [g.TEXTURE_MIN_FILTER, g.LINEAR]].forEach((a) => g.texParameteri(g.TEXTURE_2D, ...a)); if (still) { cache.set(im, x); if (cache.size > 90) { const k = cache.keys().next().value; g.deleteTexture(cache.get(k)); cache.delete(k); g.bindTexture(g.TEXTURE_2D, x); } } else slot[name] = x; } g.bindTexture(g.TEXTURE_2D, x); g.pixelStorei(g.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true); g.texImage2D(g.TEXTURE_2D, 0, g.RGBA, g.RGBA, g.UNSIGNED_BYTE, im); };
  const use = (n, s, o) => { const p = P[n]; g.useProgram(p.pr); ["C", "D", "A", "G", "M"].forEach((k, i) => UI(p, k, i)); U(p, "T", o.t || 0); U(p, "fx", o.fx ?? 1); U(p, "tear", s.tear || 0); U(p, "sw", s.sw || 0); U(p, "noise", s.noise || 0); U(p, "on", s.on ?? 1); U(p, "lines", s.lines || o.lines || 170); U(p, "seed", s.seed || 1); return p; };
  const full = () => { g.bindBuffer(g.ARRAY_BUFFER, quad); g.enableVertexAttribArray(0); g.vertexAttribPointer(0, 2, g.FLOAT, false, 0, 0); g.disableVertexAttribArray(1); g.drawArrays(g.TRIANGLES, 0, 3); };
  const tiny = Object.assign(document.createElement("canvas"), { width: 4, height: 3 }), tg = tiny.getContext("2d", { willReadFrequently: true });
  const avg = (s) => { const f = (im) => { if (!im) return [0, 0, 0]; tg.fillStyle = "#000"; tg.fillRect(0, 0, 4, 3); tg.drawImage(im, 0, 0, 4, 3); const d = tg.getImageData(0, 0, 4, 3).data, r = [0, 0, 0]; for (let i = 0; i < 48; i++) if (i % 4 < 3) r[i % 4] += d[i] / 3060; return r; }, a = f(s.c), b = s.d && s.sw > 0 ? f(s.d) : a, w = s.sw || 0, n = s.noise || 0, on = s.on ?? 1; return a.map((v, i) => ((v * (1 - w) + b[i] * w) * (1 - n) + 0.22 * n) * on * (1 + 0.8 * (1 - on)) * (s.lum ?? 1)); };
  const room = (R, S, o = {}) => { const [cx, cy, z = 1, tx = cx, ty = cy] = o.cam || [0.5, 0.5, 1], Z = [z, z, tx - cx * z, ty - cy * z], fk = o.flat || 0;
    g.viewport(0, 0, 1920, 1080); g.disable(g.BLEND); let p = use("room", {}, o); tex(2, "A", R.b); tex(3, "G", R.g); tex(4, "M", R.m); U(p, "Z", ...Z); U(p, "dim", o.dim ?? 1); const T = [0, 1, 2].map((i) => (S[i] ? avg(S[i]) : [0, 0, 0])); if (R.grid.length === 1) { T[1] = T[2] = [0, 0, 0]; } T.forEach((q, i) => U(p, "t" + i, ...q.map((v) => v * (o.spill ?? 0.62)))); full();
    g.enable(g.BLEND); g.blendFunc(g.ONE, g.ONE_MINUS_SRC_ALPHA);
    S.forEach((s, i) => { const p = use("mesh", s, o); tex(0, "C" + i, s.c); tex(1, "D" + i, s.d || s.c); tex(4, "M", R.m); U(p, "Z", ...Z); U(p, "F", ...(o.to || [0, 0, 1, 1])); U(p, "flatK", fk); U(p, "ch", ...[0, 1, 2].map((j) => +(j === i))); U(p, "one", R.grid.length === 1 ? 1 : 0);
      const G = R.grid[i], a = new Float32Array(G.length * 4); G.forEach((q, n) => { a[n * 4] = q[0]; a[n * 4 + 1] = q[1]; a[n * 4 + 2] = (n % (NX + 1)) / NX; a[n * 4 + 3] = Math.floor(n / (NX + 1)) / NY; });
      g.bindBuffer(g.ARRAY_BUFFER, vb); g.bufferData(g.ARRAY_BUFFER, a, g.DYNAMIC_DRAW); g.enableVertexAttribArray(0); g.enableVertexAttribArray(1); g.vertexAttribPointer(0, 2, g.FLOAT, false, 16, 0); g.vertexAttribPointer(1, 2, g.FLOAT, false, 16, 8); g.bindBuffer(g.ELEMENT_ARRAY_BUFFER, ib); g.drawElements(g.TRIANGLES, ix.length, g.UNSIGNED_SHORT, 0); }); return cv; };
  const lens = (im, o = {}) => { g.viewport(0, 0, 1920, 1080); g.disable(g.BLEND); g.clearColor(0, 0, 0, 0); g.clear(g.COLOR_BUFFER_BIT); const p = use("lens", o, o); tex(0, "L", im); tex(1, "L2", o.d || im); U(p, "bulge", o.bulge || 0); U(p, "defocus", o.defocus || 0); U(p, "asp", 16 / 9); U(p, "ct", ...(o.ct || [0.5, 0.5])); full(); return cv; };
  const bl = Object.assign(document.createElement("canvas"), { width: 240, height: 135 }), bg = bl.getContext("2d");
  const bloom = (c, a) => { if (a <= 0) return; bg.globalCompositeOperation = "copy"; bg.filter = "blur(5px)"; bg.drawImage(cv, 0, 0, 240, 135); c.save(); c.globalCompositeOperation = "lighter"; c.globalAlpha = a; c.imageSmoothingQuality = "high"; c.drawImage(bl, 0, 0, 1920, 1080); c.restore(); };
  return { room, lens, bloom, cv };
})();

const SCR_ROOM = {};
const scrLoad = (dir = "screens/") => SCR_ROOM.p || (SCR_ROOM.p = (async () => {
  await Promise.all(["机器", "监视器转正"].map((n) => new Promise((ok, no) => { const s = document.createElement("script"); s.src = dir + encodeURIComponent(n) + ".js"; s.onload = ok; s.onerror = () => no(new Error("读不到 " + dir + n + ".js")); document.head.append(s); })));
  const ld = async (s) => { const i = new Image(); i.src = s; await i.decode(); return i; }, rm = async (r) => { const [b, g, m] = await Promise.all([ld(r.b), ld(r.g), ld(r.m)]); return { b, g, m, grid: r.grid }; };
  SCR_ROOM.墙 = await rm(ROOM_SRC.wall); SCR_ROOM.笔记本 = await rm(ROOM_SRC.lap); SCR_ROOM.监视器 = await Promise.all(TV_SRC.map(rm));
})());
const scrK = {}, scrCv = (n, w, h) => scrK[n] || (scrK[n] = Object.assign(document.createElement("canvas"), { width: w, height: h }));
const scrS = (k) => { k = clamp(k); return k * k * (3 - 2 * k); }, scrIo = (k) => { k = clamp(k); return k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2; }, scrO = (k) => 1 - Math.pow(1 - clamp(k), 4);
// 把 1920×1080 的画法铺进 w×h 的画布：盖满，或完整放在中间、上下补它自己的虚影
const scrPut = (n, w, h, d, t, whole) => { const F = scrCv("full" + n, W, H), f = F.getContext("2d"); f.setTransform(1, 0, 0, 1, 0, 0); f.globalAlpha = 1; f.filter = "none"; f.clearRect(0, 0, W, H); f.save(); d(f, t); f.restore(); const v = scrCv(n, w, h), g = v.getContext("2d"), s = Math.max(w / W, h / H); g.filter = whole ? "blur(24px) brightness(.55)" : "none"; g.drawImage(F, (w - W * s) / 2, (h - H * s) / 2, W * s, H * s); g.filter = "none"; if (whole) g.drawImage(F, 0, (h - (w * 9) / 16) / 2, w, (w * 9) / 16); return v; };
const FXSCR = {
  几台屏依次亮: { T: 6.6, 画: (c, t, o) => {
    const on = o.at || [0.35, 2.3, 4.3], end = o.全景 ?? on[2] + 1.45, fx = o.滤镜 ?? 1, nm = o.字 || [], CX = [0.206, 0.5, 0.808];
    const S = [0, 1, 2].map((i) => { const k = t - on[i], live = k >= 0; return { c: scrPut("w" + i, 960, 720, o.画[i % o.画.length], Math.max(0, k)), on: live ? 0.02 + 0.98 * scrO(k / 0.22) : 0, noise: live ? 1 - scrS((k - 0.12) / 0.3) : 0, tear: live ? 0.9 * (1 - clamp((k - 0.1) / 0.45)) : 0, seed: i * 5 + 1, lum: 1.15 }; });
    const a = scrIo((t - on[1] + 0.35) / 0.75), b = scrIo((t - on[2] + 0.35) / 0.75), z0 = scrIo((t - end) / 0.8), cx = lerp(lerp(lerp(CX[0], CX[1], a), CX[2], b), 0.5, z0), z = lerp(1.62 + 0.05 * scrS(t / 6), 1, z0), x = clamp(cx, 0.5 / z, 1 - 0.5 / z), y = clamp(lerp(0.42, 0.5, z0), 0.5 / z, 1 - 0.5 / z);
    SCR.room(SCR_ROOM.墙, S, { t, fx, cam: [x, y, z, 0.5, 0.5], lines: 150 }); c.drawImage(SCR.cv, 0, 0); SCR.bloom(c, 0.16 * Math.max(0.35, fx));
    nm.forEach((s, i) => { const k = t - on[i] - 0.5, px = ((CX[i] - x) * z + 0.5) * W; if (k < 0) return; c.save(); c.globalAlpha = clamp(k / 0.18) * clamp((Math.min(px, W - px) - 170) / 150); c.shadowColor = "rgba(255,236,200,.75)"; c.shadowBlur = 26; fxT(c, s, px, ((0.195 - y) * z + 0.5) * H, 62 * z, "#FFF4DF", "center", huaOf(s)); c.restore(); }); } },
  窗口叠满: { T: 4.4, 画: (c, t, o) => {
    const fx = o.滤镜 ?? 1, D = o.画, big0 = o.全 ?? 1.75, big = scrS((t - big0) / 0.34); FX.bg.细网格(c);
    const im = D.slice(0, 9).map((d, i) => scrPut("win" + i, 960, 540, d, t)), L = scrCv("winL", W, H), g = L.getContext("2d"); g.setTransform(1, 0, 0, 1, 0, 0); g.clearRect(0, 0, W, H);
    const box = (x, y, w, i, name) => { const h = (w * 9) / 16, b = Math.round(w * 0.034) + 8; g.save(); g.shadowColor = "rgba(0,0,0,.55)"; g.shadowBlur = 34; g.shadowOffsetY = 14; g.fillStyle = "#59605F"; g.beginPath(); g.roundRect(x, y, w, h + b, 8); g.fill(); g.restore(); g.drawImage(im[i], x + 3, y + b, w - 6, h - 3); g.font = `${b * 0.56}px ${XIAO}`; g.textAlign = "left"; g.textBaseline = "middle"; g.fillStyle = "#F2F4F2"; g.fillText(name || "", x + 16, y + b / 2 + 1); ["#C9CECB", "#C9CECB", "#E0695A"].forEach((q, j) => { g.fillStyle = q; g.beginPath(); g.arc(x + w - 70 + j * 24, y + b / 2, 6, 0, 7); g.fill(); }); };
    const nm = o.字 || [], push = 1 + 0.035 * scrS((t - big0 - 0.15) / 2.4); g.translate(W / 2, H / 2); g.scale(push, push); g.translate(-W / 2, -H / 2);
    for (let i = 0; i < 9; i++) { const k = t + 0.28 - i * ((big0 - 0.3) / 8.5); if (k < 0) continue; const r = i > 4, s = r ? 1 : -1, x = (r ? 1010 - (i - 5) * 62 : 40 + i * 62) + s * 1300 * (1 - scrO(k / 0.34)), y = r ? 60 + (i - 5) * 74 : 40 + i * 78; for (let j = k < 0.12 ? 7 : 1; j--; ) { g.globalAlpha = 1 / (j + 1); box(x + s * j * 34, y, 860, i % im.length, nm[i % im.length]); } g.globalAlpha = 1; }
    if (big > 0) { g.fillStyle = `rgba(6,12,9,${0.45 * big})`; g.globalCompositeOperation = "source-atop"; g.fillRect(-99, -99, W + 198, H + 198); g.globalCompositeOperation = "source-over"; const w = lerp(980, 1330, big), m = o.主 ?? im.length - 1; g.globalAlpha = clamp(big * 3); box(W / 2 - w / 2, lerp(700, 90, big), w, m, nm[m]); g.globalAlpha = 1; }
    const hit = t - big0 - 0.11, b = hit < 0 ? 0 : 0.36 * (1 - Math.exp(-hit * 11) * Math.cos(hit * 15)), j = hit > -0.05 && hit < 0.25 ? 1 - clamp(hit / 0.25) : 0;
    SCR.lens(L, { t, fx: fx * clamp(0.35 + b * 2.4), bulge: b * Math.min(1.2, fx), defocus: 1.1 * clamp(b * 2.6) * Math.min(1, fx), tear: 0.5 * j * Math.min(1, fx), lines: 300 }); c.drawImage(SCR.cv, 0, 0); } },
  推进屏幕: { T: 4.6, 画: (c, t, o) => {
    const fx = o.滤镜 ?? 1, [A, B] = o.画, lap = o.机器 === "笔记本", at = o.换 ?? (lap ? 1.5 : 1.15), sw = scrS((t - at) / 0.36), q = t > at - 0.15 && t < at + 0.5 ? Math.sin(clamp((t - at + 0.15) / 0.65) * Math.PI) : 0, D = B || A;
    if (lap) { const R = SCR_ROOM.笔记本, G = R.grid[0], cx = (G[0][0] + G[474][0]) / 2, cy = (G[0][1] + G[474][1]) / 2, k = scrIo((t - at - 0.25) / 1.05), z = (1 + 0.05 * scrS(t / 2.7)) * Math.pow(3.75, k), fl = scrIo((t - at - 0.8) / 0.55), ph = 1.4567; if (fl >= 1) return D(c, t);
      SCR.room(R, [{ c: scrPut("la", 1280, 1049, A, t, 1), d: scrPut("lb", 1600, 1311, D, t, 1), sw, tear: q * 0.8, noise: 0.25 * q }], { t, fx: fx * (1 - fl), cam: [cx, cy, z, lerp(cx, 0.5, k), lerp(cy, 0.5, k)], flat: fl, to: [0, (1 - ph) / 2, 1, ph], lines: 200, spill: 0.7 }); c.drawImage(SCR.cv, 0, 0); return SCR.bloom(c, 0.15 * Math.max(0.35, fx) * (1 - fl)); }
    const T0 = at + 0.9, f = scrIo(t / (at + 0.95)) * (SCR_ROOM.监视器.length - 1), j = Math.min(SCR_ROOM.监视器.length - 2, Math.floor(f)), R = SCR_ROOM.监视器[Math.round(f)], bx = (G) => { const a = G[0], b = G[24], d = G[450], e = G[474]; return [(a[0] + b[0] + d[0] + e[0]) / 4, (a[1] + b[1] + d[1] + e[1]) / 4, Math.hypot(b[1] - a[1], b[0] - a[0]) + Math.hypot(d[0] - a[0], d[1] - a[1])]; };
    const a = bx(SCR_ROOM.监视器[j].grid[0]), b = bx(SCR_ROOM.监视器[j + 1].grid[0]), p = a.map((v, i) => lerp(v, b[i], f - j)), r = bx(R.grid[0]), z = Math.pow(2.35, scrIo((t - T0) / 0.95)), fl = scrIo((t - T0 - 0.65) / 0.5), aim = scrIo((t - T0 - 0.05) / 1); if (fl >= 1) return D(c, t);
    SCR.room(R, [{ c: scrPut("ta", 960, 720, A, t), d: scrPut("tb", 1920, 1440, D, t, 1), sw, tear: q * 0.9, noise: 0.35 * q, lum: 1 + 0.25 * (1 - sw) }], { t, fx: fx * (1 - fl), cam: [r[0], r[1], (z * p[2]) / r[2], lerp(p[0], 0.5, aim), lerp(p[1], 0.5, aim)], flat: fl, to: [0, -1 / 6, 1, 4 / 3], lines: 190, spill: lerp(0.62, 0.34, sw) }); c.drawImage(SCR.cv, 0, 0); SCR.bloom(c, 0.15 * Math.max(0.35, fx) * (1 - fl)); } },
  屏上压数字: { T: 4, 画: (c, t, o) => {
    const fx = o.滤镜 ?? 1, at = (o.at || [0.9])[0], dim = scrS((t - at) / 0.3), P = scrPut("pg0", W, H, o.画[0], t), L = scrCv("pg", W, H), g = L.getContext("2d"), b = 0.1 * scrS((t - at + 0.7) / 0.5) * Math.min(1, fx), s = (o.字 || [""])[0], z = o.size || 470; g.filter = dim > 0 ? `grayscale(${dim}) brightness(${1 - 0.6 * dim})` : "none"; g.drawImage(P, 0, 0); g.filter = "none"; if (dim > 0) (o.留 || []).forEach(([x, y, w, h]) => g.drawImage(P, x, y, w, h, x, y, w, h));
    SCR.lens(L, { t, fx: fx * 0.6, bulge: b, defocus: 0.4 * scrS((t - at + 0.65) / 0.5) * Math.min(1, fx), lines: 270 }); c.fillStyle = PAL.dark; c.fillRect(0, 0, W, H); c.drawImage(SCR.cv, 0, 0); const e = clamp((t - at - 0.08) / 0.12); if (e <= 0) return;
    const v = scrCv("num", W, H), q = v.getContext("2d"), k = 1 + 0.03 * scrS((t - at) / 3); q.setTransform(1, 0, 0, 1, 0, 0); q.globalCompositeOperation = "source-over"; q.clearRect(0, 0, W, H); q.save(); q.translate(o.x ?? W / 2, o.y ?? 450); q.scale(k, k); fxT(q, s, 0, 0, fxFit(q, s, z, 1640), "#FFFDF6"); q.restore(); if (fx > 0) { q.globalCompositeOperation = "destination-out"; q.fillStyle = `rgba(0,0,0,${Math.min(0.75, 0.42 * fx)})`; for (let y = Math.floor((t * 14) % 9) - 9; y < H; y += 9) q.fillRect(0, y, W, 3); }
    c.save(); c.globalAlpha = e; if (fx > 0) { c.shadowColor = "rgba(255,240,206,.95)"; c.shadowBlur = 46; } c.drawImage(v, 0, 0); c.restore(); } },
};
const fxScr = (n, c, t, o = {}) => { const d = FXSCR[n]; if (!d) throw new Error("屏幕效果里没有“" + n + "”"); if (!SCR_ROOM.监视器 && /亮|推进/.test(n)) throw new Error("先 await scrLoad()"); if (!o.画 || !o.画.length) throw new Error("要给“画”"); if (t < 0) return; c.save(); try { d.画(c, t, o); } finally { c.restore(); } };
const scrCut = (c, k, A, B, o = {}) => { if (k <= 0) return A(c); if (k >= 1) return B(c); const a = scrPut("cA", W, H, A), b = scrPut("cB", W, H, B); SCR.lens(a, { t: o.t ?? k * 0.26, d: b, sw: scrS(k), tear: 1.25 * Math.sin(Math.PI * (0.15 + 0.85 * k)), fx: o.滤镜 ?? 1, lines: 270, seed: o.seed || 3 }); c.fillStyle = "#000"; c.fillRect(0, 0, W, H); c.drawImage(SCR.cv, 0, 0); };
