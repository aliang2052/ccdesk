// 动效变体库（规则见 00 文档第五章）。放在 motion.js 之后加载；看效果双击 动效库.html。
// 全部只依赖传入的时间，可任意跳帧。分镜表的 fx 字段就写这里的中文名，make_storyboard.py 会自动查重。
//   fxIn (名字, c, {x,y,w,h}, t, 开始秒, draw, {dur, ease, ...})  进场：draw(c) 按最终位置画内容。ease、dur 用 easeTone 按语气挑，开始秒用 easeHit 对准关键词（见 easing.js）
//     叠在后面的纸、卡（纸张叠落、扇形展开、文件夹抽出）用 o.imgs 传这一期别的图或文件截图，不传就画成有内容的文件页
//   fxOut(名字, c, {x,y,w,h}, t, 开始秒, draw, {dur, ...})     出场
//   fxCut(名字, c, k, 画上一镜, 画下一镜, {x, y, text, ...})   转场：k 0→1，建议 0.6–1.2 秒；x / y 是视线所在的点
//   FX.text[名字](c, 文字, {x, y, size, sub}, 已过秒)          花字：x / y 是中心。sub 是下面的小字，默认不写，用户备注了才加（规则 4.2）
//   FX.cloud[名字](c, 词数组, {main, x, y}, 已过秒)            词云、弹幕
//   FX.data[名字](c, 数据, {x, y, w, h, hi}, 已过秒)           数据：hi 是正在讲的那一项
//   FX.bg[名字](c, 秒, {word, img, imgs, text, icon})            底图
//   fxAct(名字, c, t, 开始秒, {rows, hi, img, imgs, …})         讲解画面：一句话整块演出来，自己占一屏（底图另外画）
//   fxLink(名字, c, t, 开始秒, {x, y, x2, y2, words, T})       串场：一个点从上一镜走到下一镜，中间带几个词
const FX = { in: {}, out: {}, cut: {}, text: {}, cloud: {}, data: {}, bg: {} };   // 讲解画面 FX.act 在后面
// 惊喜款：样子特别，一条片子里同一个只用一次
const FX_ONCE = ["故障闪现", "像素成形", "聚光照出", "撕纸贴上", "像素消散", "吸入一点", "字形穿越", "拉成卡片墙", "翻页", "波形扭曲", "框长成下一镜", "词云收拢", "词填字形", "放大镜扫过", "数字此消彼长", "立体翻格", "故障换字", "粒子聚字", "液滴相融", "句中开窗", "网点推进", "鼓面弹平", "文件夹抽出", "盖章", "窗口叠满", "先留空再填", "老画面回来", "后退才看见全貌"];

// ---------- 小工具 ----------
const fxR = (n) => { const s = Math.sin(n * 127.1 + 311.7) * 43758.5453; return s - Math.floor(s); };   // 固定随机数，跳帧不变
const fxS = (t, i, step, dur, fn = ease.outExpo) => fn(clamp((t - i * step) / dur));                     // 第 i 个错开出现
const fxAt = (c, x, y, fn, sx = 1, sy = sx, r = 0) => { c.save(); c.translate(x, y); if (r) c.rotate((r * Math.PI) / 180); c.scale(sx || 1e-4, sy || 1e-4); c.translate(-x, -y); fn(c); c.restore(); };
const fxClip = (c, x, y, w, h, fn, r = 0) => { if (w <= 0 || h <= 0) return; c.save(); c.beginPath(); r ? c.roundRect(x, y, w, h, Math.min(r, w / 2, h / 2)) : c.rect(x, y, w, h); c.clip(); fn(c); c.restore(); };
const fxA = (c, a, fn) => { if (a <= 0) return; c.save(); c.globalAlpha *= Math.min(1, a); fn(c); c.restore(); };
const fxBlur = (c, px) => (px > 0.3 ? `blur(${(px * Math.abs(c.getTransform().a)).toFixed(2)}px)` : "none");
const fxLs = []; let fxDeep = 0;   // 离屏画布，1920×1080，按编号复用；同一层里同一编号只能给一处用。动效里再套动效时 fxDeep 加一层，不会互相盖掉
const fxIn1 = (d) => (c) => { fxDeep += 10; try { d(c); } finally { fxDeep -= 10; } };
const fxL = (i, draw) => { i += fxDeep; const v = (fxLs[i] = fxLs[i] || Object.assign(document.createElement("canvas"), { width: W, height: H })), g = v.getContext("2d"); g.setTransform(1, 0, 0, 1, 0, 0); g.globalAlpha = 1; g.globalCompositeOperation = "source-over"; g.filter = "none"; g.imageSmoothingEnabled = true; g.clearRect(0, 0, W, H); g.save(); fxIn1(draw)(g); g.restore(); return v; };
// 换镜时盖画面的颜色：不用强调色，从画面自己身上取。把画面 D 缩到很小再放大，糊成一片它自己的颜色，暗的更暗、亮的还亮，彩度收一点。占 fxL 的 2 号
const FX_TONE = [[16, 9], [4, 3], [48, 27]].map(([w, h]) => Object.assign(document.createElement("canvas"), { width: w, height: h }));
const fxTone = (c, D) => { const [a, s, b] = FX_TONE, g = a.getContext("2d"), m = s.getContext("2d"), q = b.getContext("2d"), S = fxL(2, D); g.globalCompositeOperation = "copy"; g.filter = "saturate(.6)"; g.imageSmoothingQuality = "high"; g.drawImage(S, 0, 0, 16, 9); g.filter = "none"; m.globalCompositeOperation = "copy"; m.imageSmoothingQuality = "high"; m.drawImage(a, 0, 0, 4, 3); m.globalCompositeOperation = "multiply"; m.globalAlpha = 0.6; m.drawImage(s, 0, 0); m.globalAlpha = 1; q.globalCompositeOperation = "copy"; q.imageSmoothingQuality = "high"; q.drawImage(s, 0, 0, 48, 27); c.save(); c.imageSmoothingEnabled = true; c.imageSmoothingQuality = "high"; c.drawImage(b, 0, 0, W, H); c.restore(); };
const fxCell = (c, L, x, y, w, h, dx = x, dy = y, dw = w, dh = h) => c.drawImage(L, x, y, w, h, dx, dy, dw, dh);
const huaOf = (s, z = 99) => { const f = typeof HUA_OF === "function" ? HUA_OF(s) : HUA; return z < 90 && typeof XIAO !== "undefined" && f === DA ? XIAO : f; };   // 播放器里可以给某一处花字单独换字体：工程里有 HUA_OF 就问它，没有就用默认。默认的猴尊宋体横笔细，90px 以下自动换普惠体粗
// 渐变（用户 2026-12-31 定，规则 3.2）：同一个色系往亮处走一点，只给柱子、圆环这类大块；字默认纯色（用户 2027-01-01），标签、带字的色块也保持纯色。另一头从当前颜色算出来，换配色、单独改色都跟着变
//   fxGr(c, 颜色, x0, y0, x1, y1, k)：从亮的一头到本色的一头；k 0–1 渐变多重。颜色不是 #RRGGBB 就原样返回
const fxLite = (hex) => {
  if (fxLite[hex]) return fxLite[hex]; const [r, g, b] = [1, 3, 5].map((i) => { const v = parseInt(hex.slice(i, i + 2), 16) / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b), m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b), s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  const L = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s, A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s, B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s, h = ((Math.atan2(B, A) * 180) / Math.PI + 360) % 360, C = Math.hypot(A, B);
  const H = ((h + (C < 0.03 ? 0 : h < 110 ? 14 : h < 200 ? -14 : h < 280 ? -13 : 16)) * Math.PI) / 180, L2 = Math.min(0.93, L + (L > 0.65 ? 0.075 : 0.1));
  let out, q = C * 0.95; do { const a = q * Math.cos(H), d = q * Math.sin(H), x = (L2 + 0.3963377774 * a + 0.2158037573 * d) ** 3, y = (L2 - 0.1055613458 * a - 0.0638541728 * d) ** 3, z = (L2 - 0.0894841775 * a - 1.291485548 * d) ** 3; out = [4.0767416621 * x - 3.3077115913 * y + 0.2309699292 * z, -1.2684380046 * x + 2.6097574011 * y - 0.3413193965 * z, -0.0041960863 * x - 0.7034186147 * y + 1.707614701 * z]; q -= 0.004; } while (q > 0 && (Math.min(...out) < -1e-4 || Math.max(...out) > 1.0001));
  return (fxLite[hex] = "#" + out.map((v) => { v = clamp(v); return Math.round(255 * (v <= 0.0031308 ? v * 12.92 : 1.055 * v ** (1 / 2.4) - 0.055)).toString(16).padStart(2, "0"); }).join(""));
};
const fxGr = (c, col, x0, y0, x1, y1, k = 1) => { if (k <= 0 || !/^#[0-9a-f]{6}$/i.test(col)) return col; const q = c.createLinearGradient(x0, y0, x1, y1), a = fxLite(col); q.addColorStop(0, k >= 1 ? a : mxHex(col, a, k)); q.addColorStop(1, col); return q; };
// ---------- 底图质感：哑光、金属、玻璃。剪辑台的底图调整和总览页共用这一份 ----------
//   fxBgMat(c, 底图名, t, {mat: 哑光 / 金属 / 玻璃, k 质感强弱 0–2, deep 图案深浅 0–3, word})      mat 不写就是原来的样子
const BGM = (() => {
  const layers = {}, layer = (k, fn) => { const v = layers[k] = layers[k] || Object.assign(document.createElement('canvas'), {width: W, height: H}), g = v.getContext('2d'); g.reset(); fn(g); return v; };
  const matC = {}, matMk = (k, w, h, fn) => { if (matC[k]) return matC[k]; const v = matC[k] = Object.assign(document.createElement('canvas'), {width: w, height: h}), g = v.getContext('2d'), d = g.createImageData(w, h); let s = 7; const R = () => (s = (s * 16807) % 2147483647) / 2147483647 * 2 - 1; fn((i, x) => { d.data[i * 4] = d.data[i * 4 + 1] = d.data[i * 4 + 2] = x > 0 ? 255 : 0; d.data[i * 4 + 3] = Math.min(255, Math.abs(x) * 255); }, R); g.putImageData(d, 0, 0); return v; };
  const matGrain = () => matMk('颗粒', 960, 540, (put, R) => { for (let i = 0; i < 960 * 540; i++) put(i, (R() + R()) * .5); });
  const matBrush = () => matMk('拉丝', 480, 1080, (put, R) => { for (let y = 0; y < 1080; y++) { const row = R() * .3; let v = 0; for (let x = 0; x < 480; x++) { v = v * .965 + R() * .15; put(y * 480 + x, Math.max(-1, Math.min(1, row + v))); } } });
  function matDraw(L, A, p, T, plate) {
    const s = Math.max(0, p.matk), all = q => q.fillRect(0, 0, W, H), wh = a => `rgba(255,255,255,${Math.min(1, a * s)})`, bk = a => `rgba(0,0,0,${Math.min(1, a * s)})`, line = (q, x0, y0, x1, y1, S) => { const g = q.createLinearGradient(x0, y0, x1, y1); S.forEach(([k, c]) => g.addColorStop(k, c)); return g; }, light = PG().light;
    const put = (q, v, a) => { const m = q.globalAlpha; for (let k = a; k > .004; k--) { q.globalAlpha = m * Math.min(1, k); q.drawImage(v, 0, 0, W, H); } q.globalAlpha = m; };
    if (p.mat !== '哑光') layer('bgS', q => { q.drawImage(L, 0, 0); for (let i = 0; i < 6; i++) q.drawImage(q.canvas, 0, 0); });      // 图案多半是半透明的，先叠实，描边时中间才扣得干净
    const edge = (k, dx, dy, col) => { layer(k, q => { q.drawImage(L, 0, 0); q.globalCompositeOperation = 'destination-out'; q.drawImage(layers.bgS, dx, dy); q.globalCompositeOperation = 'source-in'; q.fillStyle = col; all(q); }); return layers[k]; };      // 图案迎光、背光的那条细边
    const own = fn => { layer('bgP', q => { q.drawImage(L, 0, 0); q.globalCompositeOperation = 'source-atop'; fn(q); }); return layers.bgP; };      // 只画在图案身上
    layer('bgM', q => {
      plate(q);
      if (p.mat === '哑光') {      // 光散得很开，没有反光点，摸上去是粉的
        const g = q.createRadialGradient(W * .3, H * .2, 0, W * .3, H * .2, W * .95); g.addColorStop(0, wh(light ? .3 : .11)); g.addColorStop(.5, wh(.02)); g.addColorStop(1, bk(light ? .1 : .3)); q.fillStyle = g; all(q);
        layer('bgP', x => { x.drawImage(L, 0, 0); x.globalCompositeOperation = 'destination-out'; x.imageSmoothingEnabled = false; put(x, matGrain(), .75 * s); }); q.save(); q.filter = `blur(${(.7 * s).toFixed(2)}px)`; put(q, layers.bgP, A); q.restore(); q.imageSmoothingEnabled = false; put(q, matGrain(), (light ? .12 : .13) * s); return;
      }
      if (p.mat === '金属') {      // 横着拉丝，光一条条地反，图案是刻进去的
        const m = .05 * Math.sin(T * .22), S = [[0, bk(.22)], [.2 + m, wh(light ? .5 : .11)], [.34 + m, bk(light ? .12 : .1)], [.56 + m, wh(light ? .6 : .16)], [.66 + m, wh(.03)], [.84 + m, bk(light ? .14 : .22)], [1, wh(.06)]]; q.fillStyle = line(q, 0, 0, W, H * .62, S); all(q); put(q, matBrush(), (light ? .16 : .15) * s);
        put(q, own(x => { x.fillStyle = line(x, 0, H * .5, W, 0, [[0, bk(.25)], [.3 - m, wh(.16)], [.5 - m, bk(.22)], [.72 - m, wh(.22)], [1, bk(.25)]]); all(x); put(x, matBrush(), .25 * s); }), A);
        const k = Math.min(1, A) * Math.min(1, s); put(q, edge('bgE', 2.5, 2.5, '#000'), 3.2 * k); put(q, edge('bgE', -2, -2, '#FFF'), 2.6 * k); return;
      }
      // 玻璃：图案是一片片立起来的玻璃，边上有亮线，底下有影子，整面还有一层斜着的反光
      const k = Math.min(1.4, A), sh = layer('bgE', x => { x.drawImage(L, 0, 0); x.globalCompositeOperation = 'source-in'; x.fillStyle = '#000'; all(x); }) && layers.bgE;
      q.save(); q.filter = `blur(${(13 * Math.min(1.5, s) + .1).toFixed(1)}px)`; q.translate(12 * s, 20 * s); put(q, sh, (light ? 1.1 : 2.6) * k * s); q.restore();
      q.save(); q.filter = 'blur(26px)'; put(q, L, .7 * k * s); q.restore();
      put(q, own(x => { x.fillStyle = line(x, 0, 0, W * .5, H, [[0, wh(.3)], [.45, wh(0)], [1, wh(.14)]]); all(x); }), A);
      put(q, edge('bgE', 2.2, 2.6, '#FFF'), 3 * k * s); put(q, edge('bgE', -1.4, -1.6, light ? PG().fg : '#FFF'), (light ? 1 : 1.2) * k * s);
      const d = 90 * Math.sin(T * .16); q.save(); q.transform(1, 0, -.5, 1, 0, 0); [[.2, .2, light ? .34 : .06], [.46, .045, light ? .26 : .045], [.98, .3, light ? .3 : .05]].forEach(([a, w, o1]) => { const X = W * a + d, Z = W * w; q.fillStyle = line(q, X, 0, X + Z, 0, [[0, wh(o1)], [1, wh(o1 * .25)]]); q.fillRect(X, 0, Z, H); }); q.restore();
    });
    return layers.bgM;
  }
  return { layer, layers, draw: matDraw, grain: matGrain, brush: matBrush, USE: { 哑光: "光散得很开，摸上去是粉的，安静、耐看", 金属: "拉丝面，光一条条地反，图案像刻进去的", 玻璃: "图案像一片片立起来的玻璃，边上有亮线" } };
})();
const fxBgMat = (c, n, t, o = {}) => { if (!o.mat && (o.deep ?? 1) === 1) return FX.bg[n](c, t, o); const A = o.deep ?? 1, plate = (q) => { q.fillStyle = palPlate(q); q.fillRect(0, 0, W, H); }; BGM.layer("bgA", (q) => { q.fillRect = () => { delete q.fillRect; }; FX.bg[n](q, t, { word: "工作流", ...o }); }); const L = BGM.layers.bgA; if (o.mat) { c.drawImage(BGM.draw(L, A, { mat: o.mat, matk: o.k ?? 1 }, t, plate), 0, 0); return; } c.save(); plate(c); const m = c.globalAlpha; for (let k = A; k > 0.004; k--) { c.globalAlpha = m * Math.min(1, k); c.drawImage(L, 0, 0); } c.restore(); };
// ---------- 花字发光（用户 2026-12-31 要，规则 4.3.1）：一次只亮最重要的那一处；真人实拍上也能用，但不加霓虹描边 ----------
//   fxGlow(c, draw, o, t)：draw(c) 照常画字；o = {way, k 强弱（标准 0.4，到 0.8 封顶）, r 范围（标准 0.3，到 0.6 封顶）, col 光的颜色（不写就跟字色）, move 怎么亮}；t 是这句字出来几秒
const FX_GLOW = { 柔光: "字边一圈柔和的光", 灯箱: "字自己亮，像通了电的灯箱字", 背光: "灯藏在字后面，光打在底上，字压暗" };
const FX_GLOW_MOVE = { 一直亮: "跟着字一起出来", 慢慢亮: "字先出来，光再慢慢上来", 开灯: "闪两下再亮稳", 呼吸: "一明一暗，很轻" };
const FX_GLOW0 = { way: "", k: 0.4, r: 0.3, col: "", move: "一直亮", mat: "", matk: 1, ink: "", z: 1, dx: 0, dy: 0, pap: "", cut: "撕边", rot: -2 };   // 面板上的 100% 就是这两个数（用户 2026-12-31：不要太亮，光不用照多远）
const fxGlowPc = (key, v) => Math.round((v / FX_GLOW0[key]) * 100), fxGlowV = (key, pc) => Math.round(pc * FX_GLOW0[key] * 10) / 1000;
const fxGlowK = (move, t) => move === "慢慢亮" ? ease.io(clamp((t - 0.35) / 0.9)) : move === "开灯" ? (t < 0.3 ? 0 : t < 0.38 ? 0.75 : t < 0.5 ? 0.15 : t < 0.6 ? 0.85 : t < 0.68 ? 0.4 : 0.4 + 0.6 * clamp((t - 0.68) / 0.2)) : move === "呼吸" ? 0.78 + 0.22 * Math.cos((t * 6.2832) / 2.8) : 1;
const fxGlowC = {}, fxGlowCv = (k, w, h) => { const v = (fxGlowC[k] = fxGlowC[k] || document.createElement("canvas")); if (v.width !== w || v.height !== h) { v.width = w; v.height = h; } const g = v.getContext("2d"); g.setTransform(1, 0, 0, 1, 0, 0); g.globalAlpha = 1; g.globalCompositeOperation = "source-over"; g.filter = "none"; g.clearRect(0, 0, w, h); return g; };
let fxGlowOn = 0;
// ---------- 花字质感（用户 2027-01-01 要，规则 4.3.1）：默认就是纯色，要了才加；只涂在笔画上，字后面的底板不动 ----------
//   和发光存在同一条记录里：{mat: 渐变 / 哑光 / 金属 / 玻璃, matk 强弱 0–2}，走 fxGlow 就会带上。直接画一个词用 fxFaceText
const FX_FACE = { 渐变: "上面亮一点，往下回到本色", 哑光: "细颗粒，不反光", 金属: "横着拉丝，中间一道反光，不做立体", 玻璃: "透亮，能看到后面的底，边上有亮线" };
const FX_FACE_NO = ["撕纸标签", "盖章", "扫光点亮"], fxFaceOk = (k, n) => !FX_FACE_NO.includes(k === "set" && typeof MAT_SET !== "undefined" && MAT_SET[n] ? MAT_SET[n].fx : n);      // 前两个是真纸、真印章，扫光自己带光：这三种不出“质感”
let fxFaceOff = 0;      // 正在画要存起来反复用的图：不涂质感，不然关掉了还留着
const fxFaceBox = {}, fxFaceText = (c, ft, s, x, y, r, o) => {
  const go = () => ft.call(c, s, x, y, ...r), q = o && FX_FACE[o.mat] && typeof c.fillStyle === "string" ? fxRgb(c.fillStyle) : null, k = o ? clamp(o.matk ?? 1, 0, 2) : 0, z = parseFloat((c.font.match(/([\d.]+)px/) || [])[1]) || 0;
  if (!q || !k || fxFaceOff || z < 40 || !String(s).trim()) return go();      // 小字加质感看不清，照常画
  // 上下边按“国”字量，逐字出来时每个字的明暗才对得齐
  const id = c.font + c.textBaseline, b = (fxFaceBox[id] = fxFaceBox[id] || ((m) => [m.actualBoundingBoxAscent, m.actualBoundingBoxDescent])(c.measureText("国"))), m = c.measureText(s), y0 = y - b[0], y1 = y + b[1], x0 = x - m.actualBoundingBoxLeft, h = y1 - y0, hex = q[0], li = fxLum(hex) < 0.15 ? mxHex(hex, "#FFFFFF", 0.2) : fxLite(hex), up = (v) => mxHex(hex, li, Math.min(1, v * k)), dn = (v) => mxHex(hex, "#000000", v * k);
  const gr = (...st) => { const g = c.createLinearGradient(x0, y0, x0 + h * 0.18, y1); st.forEach(([p, v]) => g.addColorStop(p, v)); return g; }, tile = (v, a, sx, sy) => { const p = c.createPattern(v, "repeat"); p.setTransform(new DOMMatrix([sx, 0, 0, sy, x0, y0])); c.fillStyle = p; for (; a > 0.004; a--) { c.globalAlpha = al * Math.min(1, a); go(); } c.globalAlpha = al; };
  c.save(); const al = (c.globalAlpha *= q[1]), flat = () => { c.shadowColor = "transparent"; };
  if (o.mat === "渐变") { c.fillStyle = gr([0, up(1)], [1, k > 1 ? dn(0.16 * (1 - 1 / k)) : hex]); go(); }
  else if (o.mat === "哑光") { c.fillStyle = gr([0, hex], [1, dn(0.07)]); go(); flat(); tile(BGM.grain(), 0.26 * k, 1, 1); }
  else if (o.mat === "金属") { c.fillStyle = gr([0, up(0.9)], [0.3, hex], [0.47, dn(0.13)], [0.55, up(1)], [0.7, hex], [1, dn(0.17)]); go(); flat(); tile(BGM.brush(), 0.24 * k, 1.6, 0.6); }
  else { c.globalAlpha = al * (1 - 0.16 * k); c.fillStyle = gr([0, up(0.8)], [0.5, hex], [1, up(0.5)]); go(); flat(); c.globalAlpha = al * Math.min(1, 0.5 * k); c.fillStyle = gr([0, "rgba(255,255,255,.75)"], [0.44, "rgba(255,255,255,.12)"], [0.45, "rgba(255,255,255,0)"], [1, "rgba(255,255,255,.16)"]); go();
    // 亮线只留在字的外沿：先描再把字里面挖掉，不然有的字体笔画交叠处会露线
    const g = fxGlowCv("边", c.canvas.width, c.canvas.height); g.save(); g.setTransform(c.getTransform()); for (const a of ["font", "textAlign", "textBaseline", "letterSpacing"]) g[a] = c[a]; g.strokeStyle = gr([0, "#FFFFFF"], [0.5, li], [1, mxHex(li, "#FFFFFF", 0.5)]); g.lineWidth = Math.max(3, z * 0.02); g.lineJoin = "round"; g.strokeText(s, x, y, ...r); g.globalCompositeOperation = "destination-out"; g.fillStyle = "#000"; ft.call(g, s, x, y, ...r); g.restore();
    c.setTransform(1, 0, 0, 1, 0, 0); c.globalAlpha = al * Math.min(1, 0.85 * k); c.drawImage(g.canvas, 0, 0); }
  c.restore();
};
// 整段动效都带上质感：画的时候临时接管 fillText，画完还回去
const fxFaceOn = (c, draw, o) => { const P = CanvasRenderingContext2D.prototype, ft = P.fillText, was = fxGlowOn; fxGlowOn = 1; P.fillText = function (s, x, y, ...r) { fxFaceText(this, ft, s, x, y, r, o); }; try { draw(c); } finally { P.fillText = ft; fxGlowOn = was; } };
const fxGlow = (c, draw, o, t = 9) => {
  const p = { ...FX_GLOW0, ...o }; if (FX_FACE[p.mat] && !fxGlowOn) { const d = draw; draw = (c) => fxFaceOn(c, d, p); }
  if (!FX_GLOW[p.way] || !(p.k > 0) || fxGlowOn) return draw(c);
  const w = c.canvas.width, h = c.canvas.height, w4 = Math.ceil(w / 4), h4 = Math.ceil(h / 4), m = c.getTransform(), z = Math.hypot(m.a, m.b) || 1, light = !!(PG().light || PAL.day), col = p.col || (light ? PG().pop : ""), on = fxGlowK(p.move, t), k = p.k * on, full = (g, v) => g.drawImage(v, 0, 0, w, h);
  const T = fxGlowCv("字", w, h); for (const a of ["font", "textAlign", "textBaseline", "fillStyle", "strokeStyle", "lineWidth", "lineJoin", "lineCap", "letterSpacing"]) T[a] = c[a]; T.save(); T.setTransform(m); fxGlowOn = 1; try { draw(T); } finally { fxGlowOn = 0; T.restore(); }
  // 光的颜色：不写就用字自己的颜色，几种颜色各发各的光；浅底上黑字发不出光，用重点色
  const S = fxGlowCv("光源", w4, h4); S.drawImage(T.canvas, 0, 0, w4, h4); if (col) { S.globalCompositeOperation = "source-in"; S.fillStyle = col; S.fillRect(0, 0, w4, h4); }
  // 远处的光先在字边聚一团再铺开，一遍就够亮，不用叠很多遍，免得出一圈圈色阶
  const halo = (r, a) => {
    const R = (r * p.r * z) / 4; let src = S.canvas; if (r > 60) { const e = fxGlowCv("聚", w4, h4); e.filter = `blur(${(R * 0.3).toFixed(2)}px)`; for (let i = 0; i < 5; i++) e.drawImage(S.canvas, 0, 0); e.filter = "none"; src = e.canvas; a /= 2.6; }
    const g = fxGlowCv("晕", w4, h4); g.filter = `blur(${Math.max(0.3, R).toFixed(2)}px)`; g.drawImage(src, 0, 0); g.filter = "none"; for (; a > 0.004; a--) { c.globalAlpha = al * Math.min(1, a); full(c, g.canvas); } c.globalAlpha = al;
  };
  const al = c.globalAlpha, sh = c.shadowColor; c.save(); c.setTransform(1, 0, 0, 1, 0, 0); c.imageSmoothingQuality = "high";
  const lit = () => { c.shadowColor = "transparent"; c.globalCompositeOperation = light ? "source-over" : "screen"; }, word = (v) => { c.globalCompositeOperation = "source-over"; c.shadowColor = p.way === "柔光" && k < 0.2 ? sh : "transparent"; full(c, v); };
  lit();
  if (p.way === "柔光") { halo(95, 1.15 * k); halo(30, 0.4 * k); word(T.canvas); }
  if (p.way === "灯箱") {
    halo(260, 2.2 * k); halo(90, 1.1 * k); halo(18, 0.4 * k);
    const g = fxGlowCv("面", w, h); full(g, T.canvas); g.globalCompositeOperation = "source-atop"; g.fillStyle = `rgba(20,20,24,${0.5 * (1 - Math.min(1, on))})`; g.fillRect(0, 0, w, h);      // 没通电时灰一点
    const q = fxGlowCv("芯", w4, h4); q.filter = `blur(${Math.max(0.3, z * 1.5).toFixed(2)}px)`; q.drawImage(T.canvas, 0, 0, w4, h4); q.filter = "none"; q.globalCompositeOperation = "source-in"; q.fillStyle = "#FFF8EA"; q.fillRect(0, 0, w4, h4); g.globalAlpha = light ? 0 : Math.min(0.75, 0.5 * k); full(g, q.canvas); g.globalAlpha = 1; word(g.canvas);      // 笔画中间比边上亮，像里面有灯管；浅底上不提亮，不然字就淡了
  }
  if (p.way === "背光") {
    halo(210, 2 * k); halo(64, 1.7 * k); halo(16, 0.9 * k);
    const g = fxGlowCv("面", w, h), d = 0.86 * Math.min(1, k / FX_GLOW0.k); full(g, T.canvas); g.globalCompositeOperation = "source-atop"; g.fillStyle = light ? `rgba(28,28,32,${d})` : `rgba(14,16,20,${d})`; g.fillRect(0, 0, w, h); word(g.canvas);
  }
  c.restore();
};
// 直接写的画面文字还能改颜色 ink、大小 z（倍）、位置 dx dy（像素）；动效花字用自己的 col、size、x、y，下面几种带底板或多色的不开放颜色
const FX_COL_NO = ["反白逐块", "贴片标题", "撕纸标签", "错落弹字", "中英叠排", "译文盖行", "字演自己的意思"];
// 面板里改发光、质感用：把改动并进原来的，和默认一样的不存；两样都没选就返回 null
const fxGlowSet = (old, x) => { const n = { ...FX_GLOW0, ...old, ...x }; if (!n.way) for (const k of ["way", "k", "r", "col", "move"]) n[k] = FX_GLOW0[k]; if (!n.mat) n.matk = 1; if (!n.pap) { n.cut = FX_GLOW0.cut; n.rot = FX_GLOW0.rot; } for (const k in n) if (n[k] === FX_GLOW0[k]) delete n[k]; return Object.keys(n).length ? n : null; };
// ---------- 花字加材质（用户 2027-01-01 要，规则 4.3.1）：把字放到真纸上，和质感、发光是两条路，加了纸就不涂质感、不发光 ----------
//   也存在那条记录里：{pap: 7 种纸之一, cut: 撕边 / 裁齐, rot: 歪几度}。动效花字走 fxArt，直接写的一句字走 fxPapText
const FX_PAP_CUT = { 撕边: "手撕的毛边，露一圈纸芯", 裁齐: "剪刀裁的直边" };
const FX_PAP_NO = ["主体压字", "句中开窗", "数字翻牌", "大字退成标注", "左右立字", "扫光点亮", "盖章", "粒子聚字"], fxPapOk = (k, n) => k === "text" && !!FX.text[n] && !FX_PAP_NO.includes(n);      // 这几种要露画面、自己有牌子，或者字会散开、跑远，垫不住一张纸
const FX_PAP_OWN = ["反白逐块", "贴片标题", "撕纸标签", "错落弹字", "译文盖行"];      // 自己换底板：每个字一块，或者原来的底板换成纸
let fxPapNow = null;
// 垫一张纸。同样比例的只画一次，放大缩小直接拉伸；Z 是存图时按多大的字画
const fxPapSheet = (c, b, z, q, seed = 5, Z = Math.min(400, 50 * 2 ** Math.max(0, Math.ceil(Math.log2(z / 50))))) => {
  const f = z / Z, B = { x: 0, y: 0, w: b.w / f, h: b.h / f }, was = PAPER; if (!(b.w > 1 && b.h > 1)) return;
  c.save(); c.globalCompositeOperation = "source-over"; c.shadowColor = "rgba(0,0,0,.42)"; c.shadowBlur = 18; c.shadowOffsetX = 0; c.shadowOffsetY = 8; c.translate(b.x, b.y); c.scale(f, f); if (PAPERS[q.pap]) PAPER = q.pap;
  try { fxKeep(c, "垫纸" + q.cut + seed, B, (g) => { const p = fxLab(); if (q.cut === "裁齐") fxCut2(g, B, (g) => g.rect(0, 0, B.w, B.h), p.col, { 料: p.料, 细: p.细, 皱: p.皱, 厚: p.厚, seed }, (g) => fxGrid(g, B, p.格)); else fxTornPaper(g, B, null, { amp: Math.min(11, Z * 0.05), seed, core: Math.min(15, Z * 0.07), 纹: seed }); }); } finally { PAPER = was; c.restore(); }
};
// 有纸就画纸的那份：撕边会毛出去一点，裁切放宽 m；没有照原样
const fxPapOr = (c, [x, y, w, h], m, flat, pap) => pap ? w > 0 && h > 0 && fxClip(c, x - m, y - m, w + 2 * m, h + 2 * m, (c) => fxPapWear(c, pap, fxPapNow)) : fxClip(c, x, y, w, h, flat);
// 纸上的字：没什么颜色的一律墨黑，有颜色的压深到看得清
const fxPapInkC = {}, fxPapInk = (col, q) => { const p = (PAPERS[q.pap] || PAPERS[PAPER]).色, id = col + p; if (typeof col !== "string") return "#1D1A18"; if (fxPapInkC[id]) return fxPapInkC[id]; const a = fxRgb(col); if (!a) return "#1D1A18"; const v = [1, 3, 5].map((i) => parseInt(a[0].slice(i, i + 2), 16)), hi = Math.max(...v); let h = a[0]; if (!hi || (hi - Math.min(...v)) / hi < 0.3) h = "#1D1A18"; else for (let i = 0; i < 12 && fxLum(p) / fxLum(h) < 3.6; i++) h = mxHex(h, "#000000", 0.12); return (fxPapInkC[id] = h + Math.round(a[1] * 255).toString(16).padStart(2, "0")); };
const fxPapWear = (c, draw, q) => {
  const P = CanvasRenderingContext2D.prototype, ft = P.fillText, st = P.strokeText, was = [fxGlowOn, fxPapNow]; fxGlowOn = 1; fxPapNow = q;
  P.fillText = function (...a) { this.save(); this.fillStyle = fxPapInk(this.fillStyle, q); this.shadowColor = "transparent"; this.globalCompositeOperation = "multiply"; ft.apply(this, a); this.restore(); };      // 正片叠底：纸纹透过墨
  P.strokeText = function (...a) { this.save(); this.shadowColor = "transparent"; this.strokeStyle = this.lineWidth >= 10 ? (PAPERS[q.pap] || PAPERS[PAPER]).色 : fxPapInk(this.strokeStyle, q); st.apply(this, a); this.restore(); };      // 粗描边是给字隔开底的，换成纸的颜色
  try { draw(c); } finally { P.fillText = ft; P.strokeText = st; [fxGlowOn, fxPapNow] = was; }
};
// 这句字演完占多大：空跑一遍，量每次写字的位置
let fxPapCv = null; const fxPapBoxes = new Map(), fxPapBox = (draw) => {
  fxPapCv = fxPapCv || Object.assign(document.createElement("canvas"), { width: W, height: H }).getContext("2d"); const g = fxPapCv, P = CanvasRenderingContext2D.prototype, ft = P.fillText, st = P.strokeText, was = fxGlowOn; g.reset(); let b = null, z = 0;
  P.fillText = P.strokeText = function (s, x, y) { if (this !== g || !String(s).trim() || this.globalAlpha < 0.02) return; const m = this.measureText(s), T = this.getTransform(); z = Math.max(z, (parseFloat((this.font.match(/([\d.]+)px/) || [])[1]) || 0) * Math.hypot(T.b, T.d)); for (const X of [x - m.actualBoundingBoxLeft, x + m.actualBoundingBoxRight]) for (const Y of [y - m.actualBoundingBoxAscent, y + m.actualBoundingBoxDescent]) { const u = T.a * X + T.c * Y + T.e, v = T.b * X + T.d * Y + T.f; b = b ? [Math.min(b[0], u), Math.min(b[1], v), Math.max(b[2], u), Math.max(b[3], v)] : [u, v, u, v]; } };
  fxGlowOn = 1; try { draw(g); } finally { P.fillText = ft; P.strokeText = st; fxGlowOn = was; }
  return b && z ? { x: b[0] - z * 0.34, y: b[1] - z * 0.24, w: b[2] - b[0] + z * 0.68, h: b[3] - b[1] + z * 0.48, z } : null;
};
const fxPapFx = (c, n, s, x, t, o) => {
  if (t < 0) return; const q = { ...FX_GLOW0, ...o }, run = (c, u) => FX.text[n](c, s, x, u); c.save(); c.shadowColor = "transparent";
  try {
    if (/撕纸标签|错落弹字/.test(n)) return fxPapWear(c, (c) => run(c, t), q); if (FX_PAP_OWN.includes(n)) { fxPapNow = q; try { return run(c, t); } finally { fxPapNow = null; } }
    const live = n === "字演自己的意思" && !/去除|拉开/.test(s);      // 字自己变大变小，纸跟着一起变
    const id = [n, s, x.x, x.y, x.size, x.sub, x.gap, Math.round(fxW(c, s, 100))].join("|"); let b = live ? fxPapBox((g) => run(g, t)) : fxPapBoxes.get(id);
    if (!b && !live) { const wd = Math.max(...String(s).split("|").map((p) => fxW(c, p, x.size))); b = (n !== "旧词翻新词" && fxPapBox((g) => { if (n === "拆词细讲") run(g, 0.6); run(g, 9); })) || { x: x.x - wd / 2 - x.size * 0.34, y: x.y - x.size * 0.72, w: wd + x.size * 0.68, h: x.size * 1.44, z: x.size }; if (fxPapBoxes.size > 200) fxPapBoxes.clear(); fxPapBoxes.set(id, b); } if (!b) return;
    const k = clamp(t / 0.45), e = live ? 1 : ease.outBack(k); if (e <= 0) return;
    fxAt(c, b.x + b.w / 2, b.y + b.h / 2, (c) => { fxPapSheet(c, b, b.z, q, 5, live ? 200 : undefined); fxClip(c, b.x, b.y, b.w, b.h, (c) => fxPapWear(c, (c) => run(c, t), q)); }, e, e, live ? q.rot : lerp(q.rot - 9, q.rot, k));
  } finally { c.restore(); }
};
// 一句花字的总入口：加了材质走纸，没加走质感和发光
const fxArt = (c, n, s, x, t, o) => o && o.pap && fxPapOk("text", n) ? fxPapFx(c, n, s, x, t, o) : fxGlow(c, (c) => FX.text[n](c, s, x, t), o, t);
// 直接写的一句字：纸垫在这句后面，跟着它一起动。ft 是原来的 fillText
const fxPapText = (c, ft, s, x, y, r, o) => {
  const q = { ...FX_GLOW0, ...o }, z = parseFloat((c.font.match(/([\d.]+)px/) || [])[1]) || 40, m = c.measureText(s), k = c.measureText("国"), X = x + (m.actualBoundingBoxRight - m.actualBoundingBoxLeft) / 2, Y = y + (k.actualBoundingBoxDescent - k.actualBoundingBoxAscent) / 2, w = m.actualBoundingBoxRight + m.actualBoundingBoxLeft + z * 0.5, h = z * 1.16;
  c.save(); c.translate(X, Y); c.rotate((q.rot * Math.PI) / 180); c.translate(-X, -Y); fxPapSheet(c, { x: X - w / 2, y: Y - h / 2, w, h }, z, q); c.fillStyle = fxPapInk(c.fillStyle, q); c.shadowColor = "transparent"; c.globalCompositeOperation = "multiply"; ft.call(c, s, x, y, ...r); c.restore();
};
// ---------- 色块质感：柱子、圆环、饼图、卡片、气泡的表面（字的质感单独调，见 FX_FACE） ----------
// 和配色、用纸一样，一期只选一种，在 palettes.js 的 THEME_SKIN 那一行选。真纸做的标签、真人实拍、译文条、四种保留花字不受影响
//   fxSk(c, 颜色, [x, y, w, h, 圆角], {gr})：画一块带本期质感的色块。不是方的就把第三个参数写成画路径的函数，再给 b: [x, y, w, h]
//   gr: [x0, y0, x1, y1, k] 同 fxGr，只给不带字的大块；上面有字的不写 gr，字色用 fxInk(颜色) 取，不要用 onCol
//   垫: true 后面有线、有字穿过时写上，透明的质感先垫一层底色；连: true 一格挨一格拼成一条时写上，软浮雕不投影子，免得糊到隔壁
//   透：底色还剩几成；料：表面叠哪种纹理；用：适合什么内容
const SKINS = {
  柔和渐变: { 用: "默认，什么内容都合适" },
  磨砂颗粒: { 料: "粒", 用: "科普、人物、生活方式" },
  半透玻璃: { 透: 0.86, 用: "手机、系统、软件功能" },
  软浮雕: { 用: "工具、按钮、操作步骤" },
  半透描边: { 透: 0.3, 用: "拆解、工程图、参数" },
  发光边: { 透: 0.2, 用: "服务器、网络、算力，深底最好看" },
  旧印刷: { 料: "印", 用: "历史、新闻、社会话题" },
  箔面: { 料: "箔", 用: "榜单、身价、奖项" },
};
let SKIN = typeof THEME_SKIN !== "undefined" && SKINS[THEME_SKIN] ? THEME_SKIN : "柔和渐变"; const SKIN0 = SKIN;
const setSkin = (k) => { if (!SKINS[k]) throw new Error("没有这种质感：" + k); SKIN = k; };   // 给预览切换用
const fxRgb = (s) => { if (/^#[0-9a-f]{6}$/i.test(s)) return [s, 1]; const m = /^rgba?\(([^)]+)\)$/.exec(s); if (!m) return null; const v = m[1].split(",").map(Number); return ["#" + v.slice(0, 3).map((n) => Math.round(n).toString(16).padStart(2, "0")).join(""), v[3] ?? 1]; };
const fxLum = (h) => [1, 3, 5].reduce((s, i, n) => { const v = parseInt(h.slice(i, i + 2), 16) / 255; return s + [0.2126, 0.7152, 0.0722][n] * (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); }, 0.05);
const fxInk = (col) => { const a = SKINS[SKIN].透, q = fxRgb(col), on = onCol(q ? q[0] : col); if (!a || !q) return on; const g = PG(), L = fxLum(mxHex(g.bg, q[0], a)), r = (h) => { const l = fxLum(h); return l > L ? l / L : L / l; }; return r(on) >= r(g.fg) ? on : g.fg; };   // 色块上的字色：透明的质感底下会透出底色，按透完以后的颜色挑
// 纹理只有黑白和透明度，叠在任何颜色上都行；四边和错开半张的自己融在一起，平铺没有接缝。纸纹还没读进来时先不叠
const fxTiles = {}, fxTile = (k) => {
  if (fxTiles[k]) return fxTiles[k]; const n = 512, src = k === "粒" ? null : fxTex(k === "箔" ? "皱" : "灰底"); if (k !== "粒" && !src) return null;
  const v = Object.assign(document.createElement("canvas"), { width: n, height: n }), g = v.getContext("2d", { willReadFrequently: true }), D = new Float32Array(n * n); let s = 7; const rnd = () => (s = (s * 16807) % 2147483647) / 2147483647;
  if (src) { const S = Math.min(src.width, src.height); g.drawImage(src, 0, 0, S, S, 0, 0, n, n); const a = g.getImageData(0, 0, n, n).data; g.filter = "blur(60px)"; g.drawImage(src, 0, 0, S, S, -60, -60, n + 120, n + 120); g.filter = "none"; const b = g.getImageData(0, 0, n, n).data; let q = 0; for (let i = 0; i < n * n; i++) { D[i] = a[i * 4] - b[i * 4]; q += D[i] * D[i]; } q = Math.sqrt(q / (n * n)) || 1; const O = D.slice(), ed = (p) => clamp(Math.min(p, n - 1 - p) / 90); for (let i = 0; i < n * n; i++) { const x = i % n, y = (i / n) | 0, w = ease.io(Math.min(ed(x), ed(y))), z = 1 - w; D[i] = (O[i] * w + O[((y + n / 2) % n) * n + ((x + n / 2) % n)] * z) / Math.hypot(w, z) / q; } }
  const m = g.createImageData(n, n), M = m.data, bl = Array.from({ length: 33 * 33 }, rnd), low = (x, y) => { const X = x / 16, Y = y / 16, i = X | 0, j = Y | 0, u = X - i, w = Y - j, B = (a, b) => bl[(b % 32) * 33 + (a % 32)]; return lerp(lerp(B(i, j), B(i + 1, j), u), lerp(B(i, j + 1), B(i + 1, j + 1), u), w); };
  for (let i = 0; i < n * n; i++) { const x = i % n, y = (i / n) | 0; let d, a; if (k === "粒") { d = rnd() + rnd() - 1; a = Math.abs(d) * 0.34; } else if (k === "箔") { d = D[i]; a = Math.min(0.42, Math.abs(d) * (d > 0 ? 0.17 : 0.1)); } else { d = D[i]; a = Math.min(0.24, Math.abs(d) * 0.09); const z = low(x, y) + 0.5 * low((x * 3) % n, (y * 3) % n) + rnd() * 0.22; if (z > 1.24) { d = 1; a = Math.min(0.62, (z - 1.24) * 5); } } M[i * 4] = M[i * 4 + 1] = M[i * 4 + 2] = d > 0 ? 255 : 0; M[i * 4 + 3] = a * 255; }
  g.putImageData(m, 0, 0);
  return (fxTiles[k] = g.createPattern(v, "repeat"));
};
const fxPat = (x, y) => { const k = SKINS[SKIN].料, p = k && fxTile(k); if (p) p.setTransform(new DOMMatrix(k === "箔" ? [0.6, 0, 0, 0.6, x, y] : [1, 0, 0, 1, x, y])); return p; };   // 纹理跟着色块走，不会在块里滑
const fxSk = (c, col, P, o = {}) => {
  const [x, y, w, h, r = 0] = Array.isArray(P) ? P : o.b, path = () => { c.beginPath(); Array.isArray(P) ? (r ? c.roundRect(x, y, w, h, r) : c.rect(x, y, w, h)) : P(c); }, q = fxRgb(col), fill = (s) => { path(); c.fillStyle = s; c.fill(); }; if (!w || !h) return;
  if (SKIN === "柔和渐变" || !q) return fill(o.gr ? fxGr(c, col, ...o.gr) : col);
  const relief = SKIN === "软浮雕", hex = relief ? mxHex(PG().bg, q[0], q[1]) : q[0], al = relief ? 1 : q[1], v = [1, 3, 5].map((i) => parseInt(q[0].slice(i, i + 2), 16)), hot = Math.max(...v) - Math.min(...v) > 50, small = Math.min(w, h) < 26, dark = !PG().light, diag = (...st) => { const l = c.createLinearGradient(x, y, x + Math.min(w, h * 2), y + h); st.forEach(([p, s]) => l.addColorStop(p, s)); return l; }, G = (x, y) => (o.gr ? fxGr(c, hex, ...o.gr) : hex);
  const rim = (s, lw, more) => { c.save(); path(); c.clip(); path(); c.strokeStyle = s; c.lineWidth = lw * 2; c.stroke(); c.restore(); };   // 描在里面，块的大小不变
  if (al <= 0) return; c.save(); c.globalAlpha *= al; if (o.垫 && SKINS[SKIN].透) fill(PG().bg);
  if (small) fill(G());
  else if (SKIN === "半透玻璃") { fxA(c, SKINS.半透玻璃.透, () => fill(o.gr ? G() : mxHex(hex, "#FFFFFF", 0.06))); fill(diag([0, "rgba(255,255,255,.3)"], [0.42, "rgba(255,255,255,.07)"], [0.43, "rgba(255,255,255,0)"], [1, "rgba(255,255,255,.1)"])); rim(diag([0, "rgba(255,255,255,.95)"], [0.5, "rgba(255,255,255,.18)"], [1, "rgba(255,255,255,.6)"]), 2.5); }
  else if (SKIN === "软浮雕") { const k = Math.abs(c.getTransform().a) || 1, sh = (d, s) => { c.shadowColor = s; c.shadowBlur = 26 * k; c.shadowOffsetX = c.shadowOffsetY = d * k; fill(hex); }; if (!o.连) { sh(-8, dark ? "rgba(255,255,255,.13)" : "rgba(255,255,255,.95)"); sh(11, dark ? "rgba(0,0,0,.6)" : "rgba(40,45,55,.36)"); c.shadowColor = "transparent"; } else fill(hex); fill(diag([0, fxLite(hex)], [0.55, hex], [1, mxHex(hex, "#000000", 0.1)])); rim(diag([0, "rgba(255,255,255,.6)"], [0.45, "rgba(255,255,255,.05)"], [1, "rgba(0,0,0,.2)"]), 3); }
  else if (SKIN === "半透描边") { fxA(c, SKINS.半透描边.透, () => fill(hex)); c.save(); path(); c.clip(); c.beginPath(); const y1 = y + h; for (let i = Math.floor(-h / 22) * 22; i < w; i += 22) { c.moveTo(x + i, y1); c.lineTo(x + i + h, y); } c.strokeStyle = palA(hex, 0.2); c.lineWidth = 2; c.stroke(); c.restore(); rim(hex, 3.5); }
  else if (SKIN === "发光边") { const k = Math.abs(c.getTransform().a) || 1, body = mxHex(PG().bg, hex, SKINS.发光边.透); c.save(); if (hot && al > 0.7) { c.shadowColor = palA(hex, dark ? 0.75 : 0.5); c.shadowBlur = 34 * k; } fill(body); c.restore(); if (hot) fill(diag([0, palA(hex, 0.26)], [0.6, palA(hex, 0)])); rim(hot && dark ? fxLite(hex) : hex, hot ? 4 : 2); }
  else { fill(SKIN === "箔面" && hot ? diag([0, fxLite(hex)], [0.28, hex], [0.5, mxHex(hex, "#000000", 0.2)], [0.66, mxHex(fxLite(hex), "#FFFFFF", 0.25)], [1, mxHex(hex, "#000000", 0.08)]) : G()); const p = fxPat(x, y + h); if (p) fxA(c, o.gr ? 1 : hot ? 0.6 : 0.35, () => fill(p)); if (SKIN === "箔面") rim("rgba(255,255,255,.35)", 2); }
  c.restore();
};
const fxT = (c, s, x, y, size, col, al = "center", font = huaOf(s, size)) => { if (s == null || s === "") return 0; c.font = `${size}px ${font}`; c.textAlign = al; c.textBaseline = "middle"; if (PAL.popLine && col === PAL.popLight && PG().light) { const m = c.measureText(s), w = m.width, x0 = x - (al === "center" ? w / 2 : al === "right" || al === "end" ? w : 0), p = size * (String(s).length > 1 ? 0.12 : 0.03), r = c.measureText("0"), a = Math.max(m.actualBoundingBoxAscent, r.actualBoundingBoxAscent), d = Math.max(r.actualBoundingBoxDescent, String(s).length > 1 ? m.actualBoundingBoxDescent : 0); c.fillStyle = col; c.fillRect(x0 - p, y - a - size * 0.12, w + 2 * p, a + d + size * 0.24); c.fillStyle = PAL.onPop; } else c.fillStyle = col; c.fillText(s, x, y); return c.measureText(s).width; };
const fxW = (c, s, size, font = huaOf(s, size)) => { c.save(); c.font = `${size}px ${font}`; const w = c.measureText(s).width; c.restore(); return w; };
const fxFit = (c, s, size, max) => { if (s == null || s === "") return size; const w = fxW(c, s, size); return w > max ? (size * max) / w : size; };   // 字太长就缩到 max 宽以内
const fxCd = () => { const g = PG(), h = (s, i) => parseInt(s.slice(i, i + 2), 16); return g.light ? "#FFFFFF" : `rgb(${[1, 3, 5].map((i) => Math.round(lerp(h(g.card, i), h(g.mu, i), 0.24))).join(",")})`; };   // 要从底色里跳出来的卡片色
// 回弹类曲线会冲过头，裁切和铺满全屏的动效会露底，所以只有整块移动、缩放的能用
const FX_SPRING = { in: ["贴镜缩位", "侧滑减速", "翻牌展开", "撕纸贴上", "扇形展开", "斜面滑入"], out: ["掉落出画", "整页上推", "甩出画外", "吸入一点"], cut: [] };
const fxNoSpring = (kind, n, e) => { if (e && EASE_SPRING.test(e) && !FX_SPRING[kind].includes(n)) throw new Error(`“${n}”不能用 ${e}，会露底，换一条不回弹的`); return e; };
const fxIn = (n, c, b, t, t0, draw, o = {}) => { if (t < t0) return; c.save(); easeWith(fxNoSpring("in", n, o.ease), (d) => FX.in[n](c, b, clamp((t - t0) / (o.dur || 0.9)), d, o), fxIn1(draw)); c.restore(); };
const fxOut = (n, c, b, t, t0, draw, o = {}) => { c.save(); t < t0 ? draw(c) : easeWith(fxNoSpring("out", n, o.ease), (d) => FX.out[n](c, b, clamp((t - t0) / (o.dur || 0.7)), d, o), fxIn1(draw)); c.restore(); };
const fxCut = (n, c, k, A, B, o = {}) => { c.save(); k <= 0 ? A(c) : k >= 1 ? B(c) : easeWith(fxNoSpring("cut", n, o.ease), (a, b) => FX.cut[n](c, k, a, b, { x: W / 2, y: H / 2, ...o }), fxIn1(A), fxIn1(B)); c.restore(); };

// ---------- 进场 ----------
Object.assign(FX.in, {
  贴镜缩位: (c, b, k, d) => fxA(c, k * 6, (c) => fxAt(c, b.x + b.w / 2, b.y + b.h / 2, d, lerp(3.2, 1, ease.outExpo(k)))),
  弹性升起: (c, b, k, d) => { c.translate(0, (H - b.y + 40) * (1 - ease.outExpo(clamp(k * 1.5))) - 22 * Math.sin(Math.PI * clamp((k - 0.35) / 0.65))); d(c); },
  侧滑减速: (c, b, k, d) => { const l = b.x + b.w / 2 < W / 2; c.translate((l ? -(b.x + b.w + 60) : W - b.x + 60) * (1 - ease.outExpo(k)), 0); d(c); },
  圆点长开: (c, b, k, d) => { const a = ease.outBack(clamp(k / 0.3)), e = ease.flow(clamp((k - 0.25) / 0.75)), w = lerp(90 * a, b.w, e), h = lerp(90 * a, b.h, e); fxClip(c, b.x + (b.w - w) / 2, b.y + (b.h - h) / 2, w, h, (c) => { if (e < 1) { c.fillStyle = fxCd(); c.fillRect(b.x, b.y, b.w, b.h); fxA(c, (0.1 - (w * h) / (W * H)) / 0.07, (c) => { c.fillStyle = PG().ac; c.fillRect(b.x, b.y, b.w, b.h); }); } fxA(c, (e - 0.2) * 2.4, d); }, lerp(45, 0, clamp(e * 1.02))); },
  遮罩上推: (c, b, k, d) => fxClip(c, b.x, b.y, b.w, b.h, (c) => { c.translate(0, b.h * 1.05 * (1 - ease.outExpo(k))); d(c); }),
  光标条扫开: (c, b, k, d) => { const e = ease.flow(clamp(k / 0.85)), x = b.x + b.w * e; fxClip(c, b.x, b.y, b.w * e, b.h, d); fxA(c, Math.min(1, k * 8, (1 - k) / 0.12), (c) => { c.fillStyle = PG().ac; const h = b.h * ease.out(clamp(k * 6)); c.fillRect(x - 7, b.y + (b.h - h) / 2 - 14, 14, h + 28); }); },
  翻牌展开: (c, b, k, d) => fxAt(c, b.x + b.w / 2, b.y + b.h / 2, (c) => { d(c); if (k < 0.6) { c.fillStyle = `rgba(0,0,0,${0.6 * (1 - k / 0.6)})`; c.fillRect(b.x, b.y, b.w, b.h); } }, Math.max(0.01, ease.outBack(k)), 1),
  错向拼合: (c, b, k, d) => { const n = 4, w = b.w / n; for (let i = 0; i < n; i++) fxClip(c, b.x + i * w, b.y, w + 0.7, b.h, (c) => { c.translate(0, (i % 2 ? -1 : 1) * b.h * 1.02 * (1 - fxS(k, i, 0.08, 0.76))); d(c); }); },
  纸张叠落: (c, b, k, d, o = {}) => { for (let i = 0; i < 4; i++) { const e = fxS(k, i, 0.17, 0.49), r = i < 3 ? [-6, 5, -3][i] : 0, [ox, oy] = [[-0.075, 0.07], [0.085, -0.05], [-0.05, -0.085], [0, 0]][i]; if (e > 0) fxA(c, e * 3, (c) => fxAt(c, b.x + b.w / 2, b.y + b.h / 2, (c) => { c.translate(ox * b.w, oy * b.h - (b.y + b.h) * (1 - e)); c.shadowColor = "rgba(0,0,0,.35)"; c.shadowBlur = 28; if (i < 3) fxSheet(c, b, i, o, i !== 1); else { fxPaper(c, b.x, b.y, b.w, b.h, "#F4F2EC", { seed: 5 }); c.shadowColor = "transparent"; d(c); } }, 1, 1, r + 8 * (1 - e))); } },
  画线成框: (c, b, k, d) => { const L = 2 * (b.w + b.h), e = ease.io(clamp(k / 0.65)); fxA(c, (k - 0.5) * 2, d); fxA(c, 1 - clamp((k - 0.8) / 0.2), (c) => { c.strokeStyle = PG().ac; c.lineWidth = 7; c.setLineDash([L * e, L]); c.strokeRect(b.x, b.y, b.w, b.h); }); },
  像素成形: (c, b, k, d) => { if (k >= 1) return d(c); const L = fxL(0, d), q = [96, 72, 54, 40, 30, 22, 16, 11, 7, 4][Math.min(9, Math.floor(k * 10))], w = Math.ceil(b.w / q), h = Math.ceil(b.h / q), S = (FX.px = FX.px || document.createElement("canvas")); S.width = w; S.height = h; S.getContext("2d").drawImage(L, b.x, b.y, b.w, b.h, 0, 0, w, h); c.imageSmoothingEnabled = false; fxA(c, k * 8, (c) => c.drawImage(S, b.x, b.y, b.w, b.h)); },
  条带扫开: (c, b, k, d) => { const n = 7, h = b.h / n; for (let i = 0; i < n; i++) { const w = b.w * fxS(k, i, 0.06, 0.6, ease.flow); fxClip(c, i % 2 ? b.x + b.w - w : b.x, b.y + i * h, w, h + 0.7, d); } },
  故障闪现: (c, b, k, d) => { if (k > 0.7) return d(c); const s = Math.floor(k * 16), L = fxL(0, d), n = 9, h = b.h / n; fxA(c, fxR(s) > 0.25 ? 1 : 0.35, (c) => { for (let i = 0; i < n; i++) { const o = (fxR(s * 9 + i) - 0.5) * 220 * (1 - k); fxCell(c, L, b.x, b.y + i * h, b.w, h, b.x + o, b.y + i * h); if (fxR(s + i * 3) > 0.6) { c.fillStyle = palA(i % 2 ? PG().ac : PG().pop, 0.45); c.fillRect(b.x + o - 30, b.y + i * h, b.w, h * 0.5); } } }); },
  撕纸贴上: (c, b, k, d) => { const e = ease.outBack(clamp(k / 0.7)), m = 24; fxA(c, k * 5, (c) => fxAt(c, b.x + b.w / 2, b.y + b.h / 2, (c) => { c.save(); c.shadowColor = "rgba(0,0,0,.4)"; c.shadowBlur = 30; c.shadowOffsetY = 12; { const B = { x: b.x - m, y: b.y - m, w: b.w + 2 * m, h: b.h + 2 * m }; fxKeep(c, "撕边", B, (g) => fxTornPaper(g, B, null, { amp: 8, seed: 12, core: 9 })); } c.restore(); d(c); const q = clamp((k - 0.65) / 0.25); if (q > 0) fxAt(c, b.x + b.w / 2, b.y - 16, (c) => fxTape(c, b.x + b.w / 2 - 120, b.y - 52, 240, 66, q), 1, 1, -3); }, lerp(1.3, 1, e), lerp(1.3, 1, e), lerp(-11, 0, e))); },
  扇形展开: (c, b, k, d, o = {}) => { const cx = b.x + b.w / 2, cy = b.y + b.h * 1.6; for (let i = 0; i < 5; i++) { const j = [0, 4, 1, 3, 2][i] - 2, e = ease.outBack(clamp(k * 1.1)); fxA(c, k * 5, (c) => fxAt(c, cx, cy, (c) => { c.shadowColor = "rgba(0,0,0,.3)"; c.shadowBlur = 24; if (j) fxSheet(c, b, j + 2 - (j > 0 ? 1 : 0), o); else d(c); }, 1, 1, j * 9 * e)); } },
  聚光照出: (c, b, k, d) => { if (k >= 1) return d(c); const e = ease.io(k), r = lerp(140, Math.hypot(b.w, b.h) * 0.75, ease.in(k)), x = lerp(b.x, b.x + b.w / 2, ease.out(clamp(k / 0.6))), y = b.y + b.h / 2 - 60 * Math.sin(k * 3); const L = fxL(0, (g) => { d(g); g.globalCompositeOperation = "destination-in"; const q = g.createRadialGradient(x, y, r * 0.55, x, y, r); q.addColorStop(0, "#000"); q.addColorStop(1, "transparent"); g.fillStyle = q; g.fillRect(0, 0, W, H); }); fxA(c, k * 6, (c) => c.drawImage(L, 0, 0)); fxA(c, 0.28 * (1 - e), (c) => { const q = c.createRadialGradient(x, y, 0, x, y, r); q.addColorStop(0, "#fff"); q.addColorStop(1, "transparent"); c.fillStyle = q; c.fillRect(x - r, y - r, 2 * r, 2 * r); }); },
  网格翻开: (c, b, k, d) => { if (k >= 1) return d(c); const L = fxL(0, d), n = 6, m = 4, w = b.w / n, h = b.h / m; for (let i = 0; i < n; i++) for (let j = 0; j < m; j++) { const e = fxS(k, i + j, 0.065, 0.45, ease.out); if (e > 0) fxCell(c, L, b.x + i * w, b.y + j * h, w, h, b.x + i * w + (w * (1 - e)) / 2, b.y + j * h, w * e + 0.6, h + 0.6); } },
  斜面滑入: (c, b, k, d) => { const e = ease.outExpo(k), x = b.x + b.w / 2, y = b.y + b.h / 2; fxA(c, k * 5, (c) => { c.translate(x + 900 * (1 - e), y + 380 * (1 - e)); c.transform(lerp(0.75, 1, e), 0.34 * (1 - e), -0.6 * (1 - e), lerp(0.7, 1, e), 0, 0); c.translate(-x, -y); c.shadowColor = `rgba(0,0,0,${0.4 * (1 - e)})`; c.shadowOffsetY = 40; d(c); }); },
});

// ---------- 出场 ----------
Object.assign(FX.out, {
  掉落出画: (c, b, k, d) => { c.translate(0, (H - b.y + 200) * ease.in(k)); fxAt(c, b.x + b.w * 0.2, b.y, d, 1, 1, 16 * k * k); },
  整页上推: (c, b, k, d) => { c.translate(0, -(b.y + b.h + 60) * ease.flow(k)); d(c); },
  左右拆开: (c, b, k, d) => { const e = ease.in(k) * (W / 2 + 80); for (const s of [-1, 1]) { c.save(); c.translate(s * e, 0); fxClip(c, s < 0 ? b.x : b.x + b.w / 2, b.y, b.w / 2 + 0.5, b.h, d); c.restore(); } },
  收成色块: (c, b, k, d) => { const e = ease.flow(clamp(k / 0.75)), q = 1 - ease.in(clamp((k - 0.75) / 0.25)), w = lerp(b.w, 100, e) * q, h = lerp(b.h, 100, e) * q; fxClip(c, b.x + (b.w - w) / 2, b.y + (b.h - h) / 2, w, h, (c) => { d(c); const s = (w * h) / (W * H); fxA(c, k * 3, (c) => { c.fillStyle = fxCd(); c.fillRect(b.x, b.y, b.w, b.h); }); fxA(c, k * 3 * clamp((0.1 - s) / 0.07), (c) => { c.fillStyle = PG().ac; c.fillRect(b.x, b.y, b.w, b.h); }); }, 50 * e); },
  合拢成线: (c, b, k, d) => { const e = ease.flow(clamp(k / 0.65)), h = lerp(b.h, 8, e), w = b.w * (1 - ease.in(clamp((k - 0.65) / 0.35))); fxClip(c, b.x + (b.w - w) / 2, b.y + (b.h - h) / 2, w, h, (c) => { d(c); fxA(c, (e - 0.6) * 3, (c) => { c.fillStyle = PG().ac; c.fillRect(b.x, b.y, b.w, b.h); }); }); },
  缩到角落: (c, b, k, d, o) => { const e = ease.flow(k), s = lerp(1, o.s || 0.24, e), x = lerp(b.x, o.x ?? W - b.w * (o.s || 0.24) - 70, e), y = lerp(b.y, o.y ?? 70, e); c.translate(x, y); c.scale(s, s); c.translate(-b.x, -b.y); d(c); },
  虚化当底: (c, b, k, d) => { const e = ease.io(k), L = fxL(0, d); c.filter = fxBlur(c, 22 * e); fxA(c, 1 - 0.6 * e, (c) => fxAt(c, W / 2, H / 2, (c) => c.drawImage(L, 0, 0), 1 + 0.08 * e)); },
  压暗当底: (c, b, k, d) => fxA(c, 1 - 0.72 * ease.io(k), (c) => fxAt(c, b.x + b.w / 2, b.y + b.h / 2, d, 1 + 0.04 * ease.io(k))),
  像素消散: (c, b, k, d) => { const L = fxL(0, d), n = 28, m = Math.max(6, Math.round((n * b.h) / b.w)), w = b.w / n, h = b.h / m; for (let i = 0; i < n; i++) for (let j = 0; j < m; j++) { const e = clamp((k - (i / n) * 0.45 - fxR(i * 31 + j) * 0.2) / 0.35); if (e < 1) fxA(c, 1 - e, (c) => fxCell(c, L, b.x + i * w, b.y + j * h, w, h, b.x + i * w + 160 * e * e, b.y + j * h - 200 * e * e * fxR(j * 7 + i), w * (1 - e * 0.6) + 0.5, h * (1 - e * 0.6) + 0.5)); } },
  甩出画外: (c, b, k, d) => { const e = ease.in(k); c.translate(-(b.x + b.w + 200) * e, 0); fxAt(c, b.x + b.w / 2, b.y + b.h, (c) => { c.transform(1, 0, 0.35 * Math.sin(Math.PI * clamp(k * 1.3)), 1, -0.35 * Math.sin(Math.PI * clamp(k * 1.3)) * (b.y + b.h), 0); d(c); }); },
  吸入一点: (c, b, k, d, o) => { const x = o.x ?? W / 2, y = o.y ?? H / 2, e = ease.in(k); fxAt(c, x, y, d, 1 - e, 1 - e, 40 * e); if (o.dot !== false) fxA(c, Math.sin(Math.PI * clamp((k - 0.5) / 0.5)), (c) => { c.fillStyle = PG().ac; c.beginPath(); c.arc(x, y, 34 * clamp((k - 0.4) * 3), 0, 7); c.fill(); }); },
  渐变黑场: (c, b, k, d) => { d(c); c.globalAlpha = ease.io(k); c.fillStyle = '#000'; c.fillRect(b.x, b.y, b.w, b.h); },
  光标条扫走: (c, b, k, d) => { const x = b.x + b.w * ease.flow(k); fxClip(c, x, b.y, b.x + b.w - x, b.h, d); fxA(c, Math.min(k, 1 - k) * 8, (c) => { c.fillStyle = PG().ac; c.fillRect(x - 7, b.y - 14, 14, b.h + 28); }); },
});

// ---------- 转场 ----------
const fxPan = (c, L, x, y, sx, sy, n = 9) => { for (let i = 0; i < n; i++) { c.save(); c.globalAlpha *= 1 / (i + 1); c.drawImage(L, x + sx * (i / (n - 1) - 0.5), y + sy * (i / (n - 1) - 0.5)); c.restore(); } };
Object.assign(FX.cut, {
  圆形扩散: (c, k, A, B, o) => { A(c); const r = 2300 * ease.flow(k); c.beginPath(); c.arc(o.x, o.y, r + 60 * Math.sin(Math.PI * k), 0, 7); c.save(); c.clip(); fxTone(c, B); c.restore(); c.beginPath(); c.arc(o.x, o.y, r, 0, 7); c.clip(); B(c); },
  字形穿越: (c, k, A, B, o) => { A(c); c.fillStyle = `rgba(0,0,0,${0.55 * clamp(k * 4)})`; c.fillRect(0, 0, W, H); const L = fxL(1, (g) => { B(g); g.globalCompositeOperation = "destination-in"; const s = Math.exp(lerp(0, 3.6, ease.in(clamp((k - 0.25) / 0.75)))); g.translate(o.x, o.y); g.scale(s, s); fxT(g, o.text || "下一章", 0, 0, 440, "#000"); }); fxA(c, k * 6, (c) => c.drawImage(L, 0, 0)); fxA(c, (k - 0.72) / 0.22, B); },
  斜条扫屏: (c, k, A, B) => { A(c); const e = ease.io(k), v = Math.sin(Math.PI * k), x = lerp(-260, W + 900, e), cut = (a, b, fn) => { c.save(); c.beginPath(); c.moveTo(a + 190, 0); c.lineTo(b + 190, 0); c.lineTo(b - 190, H); c.lineTo(a - 190, H); c.closePath(); c.clip(); fn(c); c.restore(); }; cut(-900, x - 210 * v, B); const T = fxL(1, (g) => fxTone(g, B)); cut(x - 210 * v, x, (c) => c.drawImage(T, 0, 0)); cut(x + 60 * v, x + 120 * v, (c) => c.drawImage(T, 0, 0)); },   // 斜边推着下一镜进来，两条带子用下一镜自己的暗色，不整屏糊一块颜色
  格子翻页: (c, k, A, B) => { const a = fxL(1, A), b = fxL(2, B), n = 8, m = 5, w = W / n, h = H / m; fxFill(c); for (let i = 0; i < n; i++) for (let j = 0; j < m; j++) { const e = clamp((k - (i + j) * 0.045) / 0.45), s = Math.abs(Math.cos(Math.PI * e)); fxCell(c, e < 0.5 ? a : b, i * w, j * h, w, h, i * w + (w * (1 - s)) / 2, j * h, w * s + 0.6, h + 0.6); } },
  横向甩镜: (c, k, A, B) => { const e = ease.ioExpo(k), v = Math.min(700, (ease.ioExpo(clamp(k + 0.02)) - ease.ioExpo(clamp(k - 0.02))) * W); const L = fxL(1, A), R = fxL(2, B); if (e < 1) fxPan(c, L, -W * e, 0, v, 0); if (e > 0) { c.save(); c.translate(W * (1 - e), 0); c.beginPath(); c.rect(-v / 2, 0, W + v, H); c.clip(); fxPan(c, R, 0, 0, v, 0); c.restore(); } },
  推进一点: (c, k, A, B, o) => { const e = ease.in(clamp(k / 0.6)), q = ease.out(clamp((k - 0.45) / 0.55)); fxAt(c, o.x, o.y, A, 1 + 7 * e); fxA(c, (k - 0.42) / 0.2, (c) => fxAt(c, W / 2, H / 2, B, lerp(0.72, 1, q))); },
  拉成卡片墙: (c, k, A, B) => { const g = PG(), out = ease.io(clamp(k / 0.42)), mv = ease.io(clamp((k - 0.3) / 0.4)), inn = ease.io(clamp((k - 0.58) / 0.42)), z = Math.exp(lerp(0, Math.log(0.36), out - inn)), X = W + 90, Y = H + 90; fxFill(c); c.translate(W / 2, H / 2); c.scale(z, z); c.translate(-W / 2 - X * mv, -H / 2); for (let i = -2; i <= 3; i++) for (let j = -2; j <= 2; j++) { c.save(); c.translate(i * X, j * Y); if (!j && (i === 0 || i === 1)) fxClip(c, 0, 0, W, H, i ? B : A, 50 * (out - inn)); else { c.fillStyle = g.card; c.beginPath(); c.roundRect(0, 0, W, H, 50); c.fill(); c.fillStyle = palA(g.mu, 0.25); c.fillRect(160, 220, W * (0.4 + 0.3 * fxR(i * 5 + j)), 110); c.fillRect(160, 420, W * 0.75, 420); } c.restore(); } },
  前景遮挡: (c, k, A, B, o) => { k < 0.5 ? A(c) : B(c); const x = lerp(W + 1500, -1500, ease.io(k)); if (o.draw) return c.translate(x - W / 2, 0), o.draw(c); const F = fxL(1, (g) => { fxTone(g, B); g.fillStyle = "rgba(8,8,10,.22)"; g.fillRect(0, 0, W, H); g.globalCompositeOperation = "destination-in"; const m = g.createRadialGradient(x, H / 2, 1130, x, H / 2, 1480); m.addColorStop(0, "#000"); m.addColorStop(1, "rgba(0,0,0,0)"); g.fillStyle = m; g.fillRect(0, 0, W, H); }); c.drawImage(F, 0, 0); },   // 没给 o.draw 就当是一个贴着镜头、虚掉的暗东西走过去
  叠纸上推: (c, k, A, B) => { const e = ease.flow(k); fxAt(c, W / 2, H / 2, A, 1 - 0.08 * e); c.fillStyle = `rgba(0,0,0,${0.5 * e})`; c.fillRect(0, 0, W, H); c.translate(0, H * 1.15 * (1 - e)); fxAt(c, W / 2, H, (c) => { c.shadowColor = "rgba(0,0,0,.5)"; c.shadowBlur = 60; fxFill(c); c.shadowColor = "transparent"; B(c); }, 1, 1, 4 * (1 - e)); },
  主体留下换背景: (c, k, A, B, o) => { FX.cut.横向甩镜(c, k, A, B, o); if (o.subject) fxAt(c, o.x, o.y, o.subject, 1 + 0.06 * Math.sin(Math.PI * k), 1 - 0.03 * Math.sin(Math.PI * k), -3 * Math.sin(Math.PI * k)); },
  分屏滑开: (c, k, A, B) => { const e = ease.flow(clamp(k / 0.45)), q = ease.flow(clamp((k - 0.55) / 0.45)), x = lerp(lerp(W, W / 2, e), 0, q); c.save(); c.translate((x - W) / 2, 0); A(c); c.restore(); c.save(); c.beginPath(); c.rect(x, 0, W - x, H); c.clip(); c.translate(x / 2, 0); B(c); c.restore(); fxA(c, Math.min(e, 1 - q), (c) => { c.fillStyle = PG().bg; c.fillRect(x - 6, 0, 12, H); }); },
  百叶条: (c, k, A, B) => { A(c); const n = 10, w = W / n; for (let i = 0; i < n; i++) { const h = H * fxS(k, i, 0.05, 0.55, ease.flow); fxClip(c, i * w, i % 2 ? H - h : 0, w + 0.6, h, B); } },
  框长成下一镜: (c, k, A, B, o) => { A(c); const f = o.from || { x: o.x - 200, y: o.y - 70, w: 400, h: 140 }, a = o.from ? 1 : ease.outBack(clamp(k / 0.22)), e = ease.flow(o.from ? k : clamp((k - 0.2) / 0.8)), x = lerp(f.x, 0, e), y = lerp(f.y, 0, e), w = lerp(f.w, W, e), h = lerp(f.h, H, e); fxAt(c, f.x + f.w / 2, f.y + f.h / 2, (c) => fxClip(c, x, y, w, h, (c) => { o.col ? ((c.fillStyle = o.col), c.fillRect(0, 0, W, H)) : fxTone(c, B); fxA(c, o.col ? (e - 0.08) * 4 : 0.25 + e * 3, B); }, o.from ? 24 * Math.sin(Math.PI * e) : lerp(24, 0, e)), a); },   // 给了 from：画面里本来就有这一块，直接长大，不再弹一次
  翻页: (c, k, A, B) => { B(c); const x = lerp(W, -520, ease.io(k)), f = Math.min(520, (W - x) * 0.5); fxClip(c, 0, 0, Math.max(0, x), H, A); c.save(); const s = c.createLinearGradient(x + f, 0, x + f + 160, 0); s.addColorStop(0, "rgba(0,0,0,.4)"); s.addColorStop(1, "transparent"); c.fillStyle = s; c.fillRect(x + f, 0, 160, H); const q = c.createLinearGradient(x, 0, x + f, 0); q.addColorStop(0, "#B9B4AA"); q.addColorStop(0.35, "#FBF9F4"); q.addColorStop(1, "#D8D3C8"); c.fillStyle = q; c.fillRect(x, 0, f, H); c.restore(); },
  波形扭曲: (c, k, A, B) => { const a = fxL(1, A), b = fxL(2, B), m = Math.sin(Math.PI * k) ** 2, q = clamp((k - 0.35) / 0.3), h = 12; fxFill(c); for (const [L, al] of [[a, 1], [b, q]]) fxA(c, al, (c) => { for (let y = 0; y < H; y += h) { const o = 260 * m * Math.sin(y * 0.011 + k * 9); fxCell(c, L, 0, y, W, h, o - 280 * m, y, W + 560 * m, h + 0.6); } }); },
});

// ---------- 花字 ----------
const fxNum = (v, d = 0) => v.toFixed(d).replace(/\B(?=(\d{3})+(?!\d))/g, ",");
Object.assign(FX.text, {
  逐字升起: (c, s, o, t) => charsUp(c, s, o.x - fxW(c, s, o.size) / 2, o.y, o.size, o.col || PG().fg, t, 0, 0.07),
  放大落定: (c, s, o, t) => { const e = ease.outExpo(clamp(t / 0.6)); fxA(c, t * 6, (c) => fxAt(c, o.x, o.y, (c) => fxT(c, s, o.x, o.y, o.size, o.col || PG().fg), lerp(5, 1, e))); },
  反白逐块: (c, s, o, t) => { const g = PG(), w = o.size * 1.12, x0 = o.x - ((s.length - 1) * w) / 2; [...s].forEach((h, i) => { const e = fxS(t, i, 0.09, 0.4); if (e > 0) fxPapOr(c, [x0 + i * w - w / 2, o.y + o.size * 0.62 - o.size * 1.24 * e, w - 6, o.size * 1.24 * e], o.size * 0.16, (c) => { const r = i < s.length / 2; c.fillStyle = r ? g.fg : g.ac; c.fillRect(0, 0, W, H); fxT(c, h, x0 + i * w - 3, o.y, o.size, r ? g.bg : onCol(g.ac)); }, fxPapNow && ((c) => { const z = o.size; fxPapSheet(c, { x: x0 + i * w - w / 2 + 2, y: o.y - z * 0.58, w: w - 10, h: z * 1.16 }, z, fxPapNow, 5 + i); fxT(c, h, x0 + i * w - 3, o.y, z, i < s.length / 2 ? "#1D1A18" : g.ac); })); }); },
  空心填实: (c, s, o, t) => { const g = PG(), w = fxW(c, s, o.size); fxA(c, t * 4, (c) => { c.font = `${o.size}px ${HUA}`; c.textAlign = "center"; c.textBaseline = "middle"; c.strokeStyle = g.mu; c.lineWidth = 3; c.strokeText(s, o.x, o.y); }); fxClip(c, o.x - w / 2 - 10, o.y - o.size, (w + 20) * ease.io(clamp((t - 0.4) / 0.9)), o.size * 2, (c) => fxT(c, s, o.x, o.y, o.size, o.col || g.fg)); },
  大数字小单位: (c, s, o, t) => { const m = String(s).match(/^([^\d]*)([\d.,]+)(.*)$/) || [0, "", "0", s], v = +m[2].replace(/,/g, ""), d = (m[2].split(".")[1] || "").length, e = ease.out(clamp(t / 1.1)), z = o.size * 1.5, n = m[1] + fxNum(v * e, d), w = fxW(c, m[1] + m[2], z), u = fxW(c, m[3], o.size * 0.55), x = o.x - (w + u + 14) / 2; fxT(c, n, x + w, o.y, z, o.col || PG().pop, "right"); fxA(c, (t - 0.5) * 3, (c) => fxT(c, m[3], x + w + 14, o.y + z * 0.24, o.size * 0.55, PG().fg, "left")); },
  左右立字: (c, s, o, t) => { const n = Math.ceil(s.length / 2); [[s.slice(0, n), -1], [s.slice(n), 1]].forEach(([p, d]) => { const e = ease.outExpo(clamp((t - (d > 0 ? 0.15 : 0)) / 0.8)); fxA(c, e, (c) => fxT(c, p, o.x + d * (o.gap || 560) + d * 300 * (1 - e), o.y, o.size * 1.3, o.col || PG().fg)); }); },
  竖排标题: (c, s, o, t) => { const h = o.size * 1.12, y0 = o.y - ((s.length - 1) * h) / 2; c.fillStyle = PG().ac; const L = s.length * h * ease.flow(clamp(t / 0.8)); c.fillRect(o.x - o.size * 0.8, y0 - h / 2, 8, L); [...s].forEach((q, i) => { const e = fxS(t - 0.15, i, 0.09, 0.6); fxA(c, e, (c) => fxT(c, q, o.x + 60 * (1 - e), y0 + i * h, o.size, o.col || PG().fg)); }); },
  贴片标题: (c, s, o, t) => { const w = fxW(c, s, o.size) + o.size, h = o.size * 1.45, e = ease.flow(clamp((t - 0.15) / 0.6)), g = PG(), x = o.x - w / 2; c.fillStyle = g.ac; const a = ease.outExpo(clamp(t / 0.35)); if (!fxPapNow) c.fillRect(x - 22, o.y - (h / 2) * a, 22, h * a); fxPapOr(c, [x, o.y - h / 2, w * e, h], o.size * 0.16, (c) => { c.fillStyle = g.light ? "#FFFFFF" : g.fg; c.fillRect(x, o.y - h / 2, w, h); fxT(c, s, o.x - 60 * (1 - e), o.y, o.size, PAL.ink); }, fxPapNow && ((c) => { fxPapSheet(c, { x, y: o.y - h / 2, w, h }, o.size, fxPapNow); fxT(c, s, o.x - 60 * (1 - e), o.y, o.size, PAL.ink); })); },
  撕纸标签: (c, s, o, t) => { const w = fxW(c, s, o.size) + o.size * 0.9, h = o.size * 1.42, e = ease.outBack(clamp(t / 0.45)); if (t < 0) return; fxAt(c, o.x, o.y, (c) => { c.shadowColor = "rgba(0,0,0,.42)"; c.shadowBlur = 20; c.shadowOffsetY = 9; { const B = { x: o.x - w / 2, y: o.y - h / 2, w, h }; if (fxPapNow) { fxPapSheet(c, B, o.size, fxPapNow); fxT(c, s, o.x, o.y, o.size, "#1D1A18"); } else fxKeep(c, "撕签" + s, B, (g) => fxTornPaper(g, B, null, { amp: o.size * 0.055, seed: 5, core: o.size * 0.08 }, (g) => fxT(g, s, o.x, o.y, o.size, "#1D1A18"))); } }, e, e, lerp(-14, fxPapNow ? fxPapNow.rot : -3, clamp(t / 0.45))); },
  扫光点亮: (c, s, o, t) => { const g = PG(), w = fxW(c, s, o.size), x = o.x - w / 2 + (w + 500) * ease.io(clamp((t - 0.2) / 1.2)) - 250; fxA(c, t * 3, (c) => { const q = c.createLinearGradient(x - 250, 0, x + 60, 0); q.addColorStop(0, o.col || g.fg); q.addColorStop(0.7, g.ac); q.addColorStop(1, palA(g.mu, 0.4)); fxT(c, s, o.x, o.y, o.size, q); }); },
  上下合拢: (c, s, o, t) => { const e = 1 - ease.outExpo(clamp(t / 0.7)); [-1, 1].forEach((d) => { c.save(); c.translate(d * 700 * e, 0); fxA(c, t * 5, (c) => fxClip(c, -W, d < 0 ? o.y - o.size : o.y, 3 * W, o.size, (c) => fxT(c, s, o.x, o.y, o.size, o.col || PG().fg))); c.restore(); }); },
  打字光标: (c, s, o, t) => { const n = Math.min(s.length, Math.floor(t / 0.1)), w = fxW(c, s, o.size), p = s.slice(0, n), x = o.x - w / 2, q = fxT(c, p, x, o.y, o.size, o.col || PG().fg, "left"); if (n < s.length || (t * 1.8) % 1 < 0.55) { c.fillStyle = PG().ac; c.fillRect(x + q + 10, o.y - o.size * 0.48, 10, o.size * 0.96); } },
  错落弹字: (c, s, o, t) => { let x = o.x - fxW(c, s, o.size) / 2; [...s].forEach((h, i) => { const w = fxW(c, h, o.size), e = ease.outBack(clamp((t - i * 0.08) / 0.4)); if (t > i * 0.08) fxAt(c, x + w / 2, o.y, (c) => { const z = o.size, Y = o.y + [-0.1, 0.07, -0.03, 0.1][i % 4] * z; if (fxPapNow && h.trim()) fxPapSheet(c, { x: x + z * 0.02, y: Y - z * 0.6, w: w - z * 0.04, h: z * 1.2 }, z, fxPapNow, 5 + i); fxT(c, h, x + w / 2, o.y + [-0.1, 0.07, -0.03, 0.1][i % 4] * o.size, o.size, i % 3 === 1 ? PG().ac : PG().fg); }, e, e, [-5, 4, -2, 6][i % 4]); x += w; }); },
  // 真翻牌：上半张绕中间的轴倒下来，背面就是新数字的下半截；越翻越慢，从左到右停住，最后一张落下时弹一下。中间经过的数字是打乱的，不是往上数
  数字翻牌: (c, s, o, t) => {
    if (t < 0) return;
    const g = PG(), z = o.size, w = z * 0.72, h = z * 0.68, a = [...String(s)], x0 = o.x - ((a.length - 1) * (w + 10)) / 2, S = Math.min(1, H / (h * 4 + 8), W / (a.length * (w + 10))), OFF = [7, 4, 9, 3, 6, 8, 1, 5];
    const st = a.map((d, i) => {
      const num = /\d/.test(d), m = num ? 3 + i : 1, dur = (u) => (u === m - 1 ? 0.46 : u === m - 2 ? 0.24 : 0.15), at = (u) => (u >= m ? d : num ? String((+d + OFF[(m - u + i * 2) % 8]) % 10) : " ");
      let q = t - 0.15 - i * (num ? 0.055 : 0.16), u = 0; while (u < m && q >= dur(u)) q -= dur(u++);
      if (q < 0 || u >= m) return { a: at(u), b: at(u), r: 0 };
      const k = q / dur(u), b = clamp((k - 0.7) / 0.3); return { a: at(u), b: at(u + 1), r: u === m - 1 ? (k < 0.7 ? Math.PI * Math.pow(k / 0.7, 1.7) : Math.PI - 0.3 * Math.sin(Math.PI * b) * (1 - b * 0.5)) : Math.PI * Math.pow(k, 1.25) };
    });
    // 一层里画两排整牌：上排是翻之前的，下排是翻之后的；四个半张各上各的明暗
    const Y = [h, h * 3 + 8], X = (i) => (w + 10) * (i + 0.5), N = fxL(3, (v) => { v.scale(S, S); st.forEach((p, i) => [p.a, p.b].forEach((ch, j) => {
      const x = X(i), y = Y[j], up = p.r < Math.PI / 2, sn = Math.sin(p.r), dk = (y0, al) => { if (al > 0) { v.fillStyle = `rgba(0,0,0,${al})`; fxClip(v, x - w / 2, y0, w, h, (v) => v.fillRect(x - w / 2, y0, w, h), 0); } };
      v.globalCompositeOperation = "source-over"; v.fillStyle = fxCd(); v.beginPath(); v.roundRect(x - w / 2, y - h, w, h * 2, 14); v.fill(); fxClip(v, x - w / 2, y - h, w, h * 2, (v) => fxT(v, ch, x, y, z, o.col || g.fg)); v.globalCompositeOperation = "source-atop";
      if (p.r) j ? (dk(y - h, 0.4 * (1 - clamp(p.r / 1.57))), dk(y, up ? 0 : 0.22 * sn)) : (dk(y - h, up ? 0.34 * sn : 0), dk(y, 0.42 * clamp(p.r / Math.PI) * (p.r > 0.4 ? 1 : p.r / 0.4)));
    })); });
    const cut = (i, j, y, hh, x, dy, dw, dh) => c.drawImage(N, (X(i) - w / 2) * S, (Y[j] + y) * S, w * S, hh * S, x - dw / 2, dy, dw, dh);
    st.forEach((p, i) => {
      const x = x0 + i * (w + 10); cut(i, 1, -h, h, x, o.y - h, w, h); cut(i, 0, 0, h, x, o.y, w, h);
      if (p.r) { const up = p.r < Math.PI / 2, cs = Math.abs(Math.cos(p.r)), sn = Math.sin(p.r), n = Math.max(12, Math.ceil(h / 7)), P = (v) => 1 / (1 - 0.13 * sn * v); for (let e = 0; e < n; e++) { const v0 = e / n, v1 = (e + 1) / n, y0 = h * cs * v0 * P(v0), y1 = h * cs * v1 * P(v1), dw = w * P((v0 + v1) / 2), sh = h / n; up ? cut(i, 0, -h * v1, sh, x, o.y - y1, dw, y1 - y0 + 0.6) : cut(i, 1, h * v0, sh, x, o.y + y0 - 0.6, dw, y1 - y0 + 0.6); } }   // 切成细条，离镜头近的一头更宽
      c.fillStyle = palA(g.bg, 0.6); c.fillRect(x - w / 2, o.y - 2, w, 4);
    });
  },
  旧词翻新词: (c, s, o, t) => { const [a, b] = s.split("|"), e = ease.flow(clamp((t - 0.8) / 0.7)), z = o.size; fxClip(c, 0, o.y - z * 0.7, W, z * 1.4, (c) => { fxT(c, a, o.x, o.y - z * 1.4 * e, z, PG().mu); fxT(c, b || "", o.x, o.y + z * 1.4 * (1 - e), z, o.col || PG().pop); }); },
  主体压字: (c, s, o, t) => { const e = ease.outExpo(clamp(t / 0.9)); fxA(c, e, (c) => fxT(c, s, o.x, o.y + 160 * (1 - e), o.size * 2.4, o.col || PG().ac)); if (o.subject) o.subject(c); },
});
// 中英叠排：英文斜体压在中文下沿
Object.defineProperty(FX.text, "划线强调", { value: (...a) => FX.text.放大落定(...a) });   // 已停用：花字、字幕一律不画下划线（用户 2026-12-31，规则 4.2）。旧工程还写着它的，自动改成放大落定；选用面板里不再出现
FX.text.中英叠排 = (c, s, o, t) => { const g = PG(), a = ease.outExpo(clamp(t / 0.8)), b = ease.outExpo(clamp((t - 0.35) / 0.8)); fxA(c, a, (c) => fxT(c, s, o.x - 90 * (1 - a), o.y, o.size, g.fg)); if (o.sub) fxA(c, b, (c) => { c.font = `italic 700 ${o.size * 0.56}px Georgia, serif`; c.textAlign = "center"; c.textBaseline = "middle"; c.lineWidth = 14; c.lineJoin = "round"; c.strokeStyle = g.bg; const x = o.x + 60 + 120 * (1 - b), y = o.y + o.size * 0.72; c.strokeText(o.sub, x, y); c.fillStyle = g.ac; c.fillText(o.sub, x, y); }); };

// ---------- 词云、弹幕 ----------
// 词按大小从中间往外排，互不重叠；结果按词表缓存
const fxPack = (c, ws, o) => { const key = ws.join() + o.main + o.x + "," + o.y; if ((fxPack.m = fxPack.m || {})[key]) return fxPack.m[key]; const mw = o.main ? fxW(c, o.main, 190) / 2 + 40 : 0, B = o.main ? [[o.x - mw, o.y - 125, mw * 2, 250]] : [], R = []; ws.forEach((s, i) => { const lv = i < 5 ? 0 : i < 14 ? 1 : 2, z = [118, 80, 52][lv], w = fxW(c, s, z) + 26, h = z * 1.25; for (let q = 0; q < 900; q++) { const a = q * 2.39996 + i, r = 30 * Math.sqrt(q), x = o.x + Math.cos(a) * r * 1.65 - w / 2, y = o.y + Math.sin(a) * r * 0.86 - h / 2; if (x < 50 || y < 50 || x + w > W - 50 || y + h > H - 130) continue; if (B.every((b) => x > b[0] + b[2] || x + w < b[0] || y > b[1] + b[3] || y + h < b[1])) { B.push([x, y, w, h]); R.push({ s, z, lv, x: x + w / 2, y: y + h / 2, d: Math.hypot(x + w / 2 - o.x, y + h / 2 - o.y) }); break; } } }); return (fxPack.m[key] = R); };
const fxWall = (c, ws, z, fn) => { let n = 0; for (let j = 0; j * z * 1.45 < H + z; j++) { let x = -fxR(j) * 400; while (x < W) { const s = ws[(n * 7 + j * 3) % ws.length]; x += fn(s, x, j * z * 1.45 + z * 0.7, n++) + z * 0.6; } } };
Object.assign(FX.cloud, {
  中心分层: (c, ws, o, t) => { const g = PG(); fxAt(c, o.x, o.y, (c) => fxPack(c, ws, o).forEach((p) => { const e = ease.outExpo(clamp((t - 0.3 - p.d / 1400) / 0.7)); c.save(); if (p.lv === 2) c.filter = fxBlur(c, 2.5); fxA(c, e * [0.95, 0.6, 0.32][p.lv], (c) => fxT(c, p.s, p.x + (p.x - o.x) * 0.5 * (1 - e), p.y + (p.y - o.y) * 0.5 * (1 - e), p.z, g.fg)); c.restore(); }), 1 + 0.012 * t); fxA(c, t * 4, (c) => fxT(c, o.main, o.x, o.y, 190, o.col || g.ac)); },
  词云收拢: (c, ws, o, t) => { const g = PG(), T = o.T ?? 1.9; fxPack(c, ws, { ...o, main: "" }).forEach((p, i) => { const e = ease.outExpo(clamp((t - i * 0.03) / 0.6)), q = ease.in(clamp((t - T - fxR(i) * 0.2) / 0.55)); fxA(c, e * (1 - q * q) * [0.95, 0.65, 0.4][p.lv], (c) => fxT(c, p.s, lerp(p.x, o.x, q), lerp(p.y, o.y, q), p.z * (1 - 0.7 * q), g.fg)); }); const k = clamp((t - T - 0.5) / 0.5); if (k > 0) fxAt(c, o.x, o.y, (c) => fxT(c, o.main, o.x, o.y, 240, o.col || g.pop), ease.outBack(k)); },
  环形旋转: (c, ws, o, t) => { const g = PG(); let n = 0; [340, 520, 700].forEach((r, j) => { const e = fxS(t, j, 0.15, 0.9); c.save(); c.translate(o.x, o.y); c.rotate((j % 2 ? -1 : 1) * (t * 0.05 + 0.5 * (1 - e))); let a = j; const z = 54 - j * 6; for (; a < j + 6.0;) { const s = ws[n++ % ws.length], w = fxW(c, s, z); if (a + (w + 50) / r > j + 6.28) break; [...s].forEach((h) => { const q = fxW(c, h, z); c.save(); c.rotate(a + q / 2 / r); fxA(c, e * [0.95, 0.55, 0.28][j], (c) => fxT(c, h, 0, -r, z, g.fg)); c.restore(); a += q / r; }); a += 50 / r; } c.restore(); }); fxA(c, t * 4, (c) => fxT(c, o.main, o.x, o.y, 170, o.col || g.ac)); },
  弹幕横流: (c, ws, o, t) => { const g = PG(); for (let j = 0; j < 9; j++) { const z = [44, 60, 38][j % 3], v = [150, 210, 115][j % 3]; let x = -fxR(j) * 500 - v * t; for (let i = 0; i < 26; i++) { const s = ws[(i * 5 + j * 3) % ws.length]; fxA(c, clamp(t * 3 - j * 0.12) * [0.5, 0.75, 0.3][j % 3] * (o.main ? 0.7 : 1), (c) => fxT(c, s, x, 90 + j * 98, z, g.fg, "left")); x += fxW(c, s, z) + 90; } } if (o.main) { const w = fxW(c, o.main, 100) + 110, e = ease.outExpo(clamp((t - 0.5) / 0.7)); c.save(); c.translate((W / 2 + w) * (1 - e), 0); c.fillStyle = g.ac; c.beginPath(); c.roundRect(o.x - w / 2, o.y - 88, w, 176, 88); c.fill(); fxT(c, o.main, o.x, o.y, 100, onCol(g.ac)); c.restore(); } },
  评论堆叠: (c, ws, o, t) => { const g = PG(), st = 0.42; ws.slice(0, 9).forEach((s, i) => { const q = (t - i * st) / st; if (q < 0) return; const e = ease.outBack(clamp(q)), back = Math.max(0, Math.min(t / st, 8.99) - i - 0.4), y = H * 0.74 - back * 128, z = 62, w = fxW(c, s, z) + 160, l = i % 2, x = l ? W * 0.62 - w / 2 : W * 0.38 - w / 2; if (y < -90) return; fxA(c, 1 - clamp(back / 6) * 0.8, (c) => fxAt(c, l ? x + w : x, y, (c) => { fxSk(c, l ? g.ac : fxCd(), [x, y - 54, w, 108, 30]); c.fillStyle = l ? fxInk(g.ac) : g.mu; c.beginPath(); c.arc(x + 58, y, 26, 0, 7); c.fill(); fxT(c, s, x + 104, y, z, l ? fxInk(g.ac) : g.fg, "left"); }, e)); }); },
  放大镜扫过: (c, ws, o, t) => { const g = PG(), k = ease.io(clamp(t / 2.2)), x = lerp(260, o.x, k), y = o.y + 230 * Math.sin((1 - k) * 3.2), r = 250, wall = (c, col) => fxWall(c, ws, 46, (s, a, b) => fxT(c, s, a, b, 46, col, "left")); fxA(c, 0.28, (c) => wall(c, g.fg)); c.save(); c.beginPath(); c.arc(x, y, r, 0, 7); c.clip(); c.fillStyle = fxCd(); c.fillRect(0, 0, W, H); fxA(c, 1 - clamp((t - 2) / 0.3), (c) => fxAt(c, x, y, (c) => wall(c, g.fg), 1.9)); fxA(c, (t - 2.1) / 0.3, (c) => fxT(c, o.main, x, y, Math.min(150, (430 / fxW(c, o.main, 100)) * 100), g.pop)); c.restore(); c.strokeStyle = g.fg; c.lineWidth = 14; c.beginPath(); c.arc(x, y, r, 0, 7); c.stroke(); c.lineWidth = 36; c.lineCap = "round"; c.beginPath(); c.moveTo(x + r * 0.75, y + r * 0.75); c.lineTo(x + r * 1.35, y + r * 1.35); c.stroke(); },
  词填字形: (c, ws, o, t) => { const g = PG(), L = fxL(1, (h) => { fxAt(h, W / 2, H / 2, (h) => fxWall(h, ws, 40, (s, a, b, n) => { h.globalAlpha = 0.55 + 0.45 * fxR(n); return fxT(h, s, a - 40 * t, b, 40, n % 4 ? g.fg : g.ac, "left"); }), 1); h.globalAlpha = 1; h.globalCompositeOperation = "destination-in"; o.mask ? o.mask(h) : fxT(h, o.main, o.x, o.y, Math.min(760, (1700 / fxW(h, o.main, 100)) * 100), "#000"); }); fxA(c, t * 2, (c) => fxAt(c, o.x, o.y, (c) => { if (!o.mask) fxA(c, 0.3, (c) => fxT(c, o.main, o.x, o.y, Math.min(760, (1700 / fxW(c, o.main, 100)) * 100), g.ac)); c.drawImage(L, 0, 0); }, lerp(1.25, 1, ease.outExpo(clamp(t / 1.4))))); },
  节点连线: (c, ws, o, t) => { const g = PG(), n = Math.min(8, ws.length); for (let i = 0; i < n; i++) { const a = (i / n) * 6.283 - 1.57, x = o.x + Math.cos(a) * 640, y = o.y + Math.sin(a) * 340, e = ease.io(clamp((t - 0.35 - i * 0.12) / 0.5)), q = ease.outBack(clamp((t - 0.75 - i * 0.12) / 0.4)); c.strokeStyle = palA(g.mu, 0.8); c.lineWidth = 5; if (e > 0) { c.beginPath(); c.moveTo(o.x, o.y); c.lineTo(lerp(o.x, x, e), lerp(o.y, y, e)); c.stroke(); } if (t > 1.9) { const p = (t * 0.55 + fxR(i)) % 1; c.fillStyle = g.ac; c.beginPath(); c.arc(lerp(o.x, x, p), lerp(o.y, y, p), 11, 0, 7); c.fill(); } if (q > 0) { const w = fxW(c, ws[i], 56) + 70; fxAt(c, x, y, (c) => { fxSk(c, fxCd(), [x - w / 2, y - 52, w, 104, 52], { 垫: true }); fxT(c, ws[i], x, y, 56, g.fg); }, q); } } const w = fxW(c, o.main, 96) + 120; fxAt(c, o.x, o.y, (c) => { fxSk(c, g.ac, [o.x - w / 2, o.y - 95, w, 190, 95], { 垫: true }); fxT(c, o.main, o.x, o.y, 96, fxInk(g.ac)); }, ease.outBack(clamp(t / 0.45))); },
  气泡围绕: (c, ws, o, t) => { const g = PG(), P = [[-620, -190, 170], [600, -230, 190], [-400, 260, 140], [420, 230, 165], [-780, 170, 115], [790, 130, 120], [-250, -330, 115], [230, -340, 125]]; P.forEach(([x, y, r], i) => { if (!ws[i]) return; const e = ease.outBack(clamp((t - 0.3 - i * 0.09) / 0.5)), [dx, dy] = wiggle(t, i, { ax: 8, ay: 14, per: 4, t0: 1 }); if (t > 0.3 + i * 0.09) fxAt(c, o.x + x + dx, o.y + y + dy, (c) => { const X = o.x + x + dx, Y = o.y + y + dy; fxSk(c, i % 3 ? fxCd() : palA(g.ac, 0.9), (c) => c.arc(X, Y, r, 0, 7), { b: [X - r, Y - r, 2 * r, 2 * r] }); fxT(c, ws[i], o.x + x + dx, o.y + y + dy, Math.min(64, ((r * 1.6) / fxW(c, ws[i], 100)) * 100), i % 3 ? g.fg : fxInk(g.ac)); }, e); }); fxA(c, t * 4, (c) => fxT(c, o.main, o.x, o.y, 180, g.fg)); },
  词墙点亮: (c, ws, o, t) => { const g = PG(), m = 5, n = 4; for (let i = 0; i < m * n; i++) { const s = i === 12 ? o.main : ws[i % ws.length], x = W * (0.12 + 0.19 * (i % m)), y = 170 + Math.floor(i / m) * 220, d = ((i * 7) % 20) * 0.07, on = clamp(1 - Math.abs(t - 0.3 - d) * 4), k = i === 12 ? ease.io(clamp((t - 1.8) / 0.4)) : 0; fxA(c, 0.25 + 0.75 * Math.max(on, k), (c) => fxAt(c, x, y, (c) => fxT(c, s, x, y, 76, k ? g.pop : g.fg), 1 + 0.5 * k)); } },
});

// ---------- 数据：d = [[名字, 数值], ...] ----------
Object.assign(FX.data, {
  灰柱一亮: (c, d, o, t) => { const g = PG(), n = d.length, m = Math.max(...d.map((v) => v[1])), w = (o.w / n) * 0.58; d.forEach(([s, v], i) => { const e = fxS(t, i, 0.1, 0.9), h = (o.h - 130) * (v / m) * e, x = o.x + (o.w / n) * (i + 0.5), k = i === o.hi ? ease.io(clamp((t - 1.3) / 0.4)) : 0; fxSk(c, palA(g.mu, 0.55), [x - w / 2, o.y + o.h - 70 - h, w, h]); if (k) fxA(c, k, (c) => { fxSk(c, g.pop, [x - w / 2, o.y + o.h - 70 - h, w, h], { gr: [0, o.y + o.h - 70 - h, 0, o.y + o.h - 70] }); }); fxA(c, e, (c) => { fxT(c, s, x, o.y + o.h - 28, 46, g.fg); fxT(c, fxNum(v * e), x, o.y + o.h - 108 - h, lerp(48, 78, k), k > 0.5 ? g.pop : g.mu); }); }); },
  横条竞长: (c, d, o, t) => { const g = PG(), n = d.length, m = Math.max(...d.map((v) => v[1])), h = o.h / n; d.forEach(([s, v], i) => { const e = fxS(t, i, 0.12, 1.1, ease.flow), y = o.y + h * (i + 0.5), L = (o.w - 420) * (v / m) * e; fxA(c, t * 3 - i * 0.3, (c) => fxT(c, s, o.x + 230, y, 54, g.fg, "right")); fxSk(c, i === o.hi ? g.ac : palA(g.mu, 0.5), [o.x + 260, y - h * 0.26, Math.max(4, L), h * 0.52, [0, 16, 16, 0]], { gr: i === o.hi && [o.x + 260 + Math.max(4, L), 0, o.x + 260, 0] }); fxA(c, e * 2 - 0.6, (c) => fxT(c, fxNum(v * e), o.x + 280 + L, y, 56, i === o.hi ? g.fg : g.mu, "left")); }); },
  饼图张开: (c, d, o, t) => { const g = PG(), x = o.x + o.w * 0.34, y = o.y + o.h / 2, r = o.h * 0.46, S = d.reduce((a, v) => a + v[1], 0), e = ease.flow(clamp(t / 1.2)), k = ease.outBack(clamp((t - 1.3) / 0.4)) * (t > 1.3); let a = -Math.PI / 2; d.forEach(([, v], i) => { const b = a + (v / S) * 6.2832 * e, m = (a + b) / 2, q = i === o.hi ? 34 * k : 0; const X = x + Math.cos(m) * q, Y = y + Math.sin(m) * q, a0 = a; if (b > a0) fxSk(c, i === o.hi ? g.pop : palA(g.mu, 0.3 + 0.18 * (i % 3)), (c) => { c.moveTo(X, Y); c.arc(X, Y, r, a0, b); c.closePath(); }, { b: [X - r, Y - r, 2 * r, 2 * r], gr: i === o.hi && [0, y - r, 0, y + r] }); a = b; }); fxT(c, Math.round((d[o.hi][1] / S) * 100 * ease.out(clamp(t / 1.3))) + "%", o.x + o.w * 0.8, y - 30, 210, g.pop); fxA(c, (t - 0.9) * 3, (c) => fxT(c, d[o.hi][0], o.x + o.w * 0.8, y + 120, 66, g.fg)); },
  人形计数: (c, d, o, t) => { const g = PG(), n = 50, m = 25, w = o.w / m, h = (o.h - 260) / 2, p = d[0][1] / 100, x1 = ease.flow(clamp((t - 0.9) / 1.1)); for (let i = 0; i < n; i++) { const e = fxS(t, i % m, 0.02, 0.4, ease.outBack), x = o.x + w * ((i % m) + 0.5), y = o.y + 260 + h * (Math.floor(i / m) + 0.5); if (!e) continue; const on = ((i % m) + 0.5) / m > 1 - p * x1; c.fillStyle = on ? g.pop : palA(g.mu, 0.55); fxAt(c, x, y, (c) => { c.beginPath(); c.arc(x, y - h * 0.3, w * 0.22, 0, 7); c.fill(); c.beginPath(); c.roundRect(x - w * 0.3, y - h * 0.15, w * 0.6, h * 0.5, [w * 0.3, w * 0.3, 6, 6]); c.fill(); }, e); } fxT(c, Math.round(d[0][1] * x1) + "%", o.x, o.y + 105, 190, g.pop, "left"); fxA(c, t * 3, (c) => fxT(c, d[0][0], o.x + fxW(c, d[0][1] + "%", 190) + 40, o.y + 130, 66, g.fg, "left")); },
  算式逐项: (c, d, o, t) => { const g = PG(), n = d.length, w = o.w / n, y = o.y + o.h * 0.44; d.forEach(([s, v], i) => { const e = fxS(t, i, 0.45, 0.6), x = o.x + w * (i + 0.5), l = i === n - 1; fxA(c, e, (c) => { fxT(c, String(v), x, y + 90 * (1 - e), l ? 190 : 140, l ? g.pop : g.fg); if (i) fxT(c, l ? "=" : "×", x - w / 2, y, 90, g.mu); fxT(c, s, x, y + 180, 50, g.mu); }); }); },
  折线推末段: (c, d, o, t) => { const g = PG(), m = Math.max(...d.map((v) => v[1])), P = d.map(([, v], i) => [o.x + (o.w * i) / (d.length - 1), o.y + o.h - 90 - (o.h - 170) * (v / m)]), e = ease.io(clamp(t / 1.5)) * (P.length - 1), z = ease.flow(clamp((t - 1.7) / 0.9)), L = P[P.length - 1]; c.translate(lerp(0, W * 0.6 - L[0], z), lerp(0, H * 0.45 - L[1], z)); fxAt(c, L[0], L[1], (c) => { c.strokeStyle = palA(g.mu, 0.35); c.lineWidth = 3; for (let i = 0; i < 5; i++) { const y = o.y + 80 + ((o.h - 170) * i) / 4; c.beginPath(); c.moveTo(o.x, y); c.lineTo(o.x + o.w, y); c.stroke(); } c.strokeStyle = g.ac; c.lineWidth = 11; c.lineJoin = c.lineCap = "round"; c.beginPath(); let q = P[0]; P.forEach((p, i) => { if (i === 0) c.moveTo(...p); else if (i <= e) c.lineTo(...(q = p)); else if (i - 1 < e) { const f = e - i + 1; q = [lerp(P[i - 1][0], p[0], f), lerp(P[i - 1][1], p[1], f)]; c.lineTo(...q); } }); c.stroke(); c.fillStyle = z ? g.pop : g.ac; c.beginPath(); c.arc(q[0], q[1], 18, 0, 7); c.fill(); d.forEach(([s], i) => fxT(c, s, P[i][0], o.y + o.h - 30, 40, g.mu)); fxA(c, z, (c) => fxT(c, String(d[d.length - 1][1]), L[0] - 90, L[1] - 60, 84, g.pop)); }, 1 + 0.9 * z); },
  圆面积对比: (c, d, o, t) => { const g = PG(), m = Math.max(...d.map((v) => v[1])), q = d.slice(0, 3).map((v) => Math.sqrt(v[1] / m)), S = q.reduce((a, b) => a + b, 0), R = Math.min(o.h * 0.46, (o.w - 60 * (q.length - 1)) / (2 * S)); let x = o.x + (o.w - 2 * R * S - 60 * (q.length - 1)) / 2; d.slice(0, 3).forEach(([s, v], i) => { const r = R * Math.sqrt(v / m), e = ease.outBack(clamp((t - i * 0.35) / 0.6)), y = o.y + o.h * 0.5; x += r; if (t > i * 0.35) fxAt(c, x, y, (c) => { const X = x; fxSk(c, i === o.hi ? g.pop : palA(g.mu, 0.55), (c) => c.arc(X, y, r, 0, 7), { b: [X - r, y - r, 2 * r, 2 * r] }); const f = i === o.hi ? fxInk(g.pop) : g.fg; fxT(c, String(v), x, y - r * 0.08, Math.max(50, r * 0.6), f); fxT(c, s, x, y + r * 0.42, Math.max(32, r * 0.19), f); }, e); x += r + 60; }); },
  表格十字定位: (c, d, o, t) => { const g = PG(), R = d.length, C = d[0].length, w = o.w / C, h = o.h / R, [hr, hc] = o.hi || [2, 2], e = ease.flow(clamp((t - 0.9) / 0.7)); d.forEach((r, i) => fxA(c, fxS(t, i, 0.08, 0.5), (c) => { c.fillStyle = i % 2 ? palA(g.mu, 0.12) : palA(g.mu, 0.22); c.fillRect(o.x, o.y + i * h, o.w, h - 4); r.forEach((s, j) => fxT(c, String(s), o.x + w * (j + 0.5), o.y + h * (i + 0.5), 52, i && j ? g.fg : g.mu)); })); if (e > 0) { c.fillStyle = palA(g.ac, 0.32); c.fillRect(o.x, o.y + hr * h, o.w * e, h - 4); c.fillRect(o.x + hc * w, o.y, w, (o.h - 4) * e); } const q = clamp((t - 1.5) / 0.35); if (q > 0) fxAt(c, o.x + w * (hc + 0.5), o.y + h * (hr + 0.5), (c) => { fxSk(c, g.pop, [o.x + hc * w, o.y + hr * h, w, h - 4], { 垫: true }); fxT(c, String(d[hr][hc]), o.x + w * (hc + 0.5), o.y + h * (hr + 0.5), 64, fxInk(g.pop)); }, 1 + 0.12 * ease.outBack(q)); },
  时间轴游标: (c, d, o, t) => { const g = PG(), y = o.y + o.h * 0.72, n = d.length, e = ease.flow(clamp(t / 0.7)), u = clamp((t - 0.6) / 2.2) * (n - 1), i0 = Math.floor(u), p = Math.min(n - 1, i0 + ease.io(clamp((u - i0) * 1.6))), X = (i) => o.x + 80 + ((o.w - 160) * i) / (n - 1), k = Math.round(p); c.fillStyle = palA(g.mu, 0.5); c.fillRect(o.x, y - 4, o.w * e, 8); c.fillStyle = g.ac; c.fillRect(o.x, y - 4, (X(p) - o.x) * e, 8); d.forEach(([s], i) => fxA(c, e, (c) => { c.fillStyle = i <= p + 0.05 ? g.ac : g.mu; c.beginPath(); c.arc(X(i), y, 14, 0, 7); c.fill(); fxT(c, s, X(i), y + 70, i === k ? 62 : 46, i === k ? g.fg : g.mu); })); fxAt(c, X(p), y, (c) => { c.fillStyle = g.ac; c.beginPath(); c.moveTo(X(p), y - 24); c.lineTo(X(p) - 22, y - 60); c.lineTo(X(p) + 22, y - 60); c.fill(); }, e); fxT(c, String(d[k][1]), clamp(X(p), o.x + 200, o.x + o.w - 200), y - 200, 170, g.fg); },
  堆叠分段: (c, d, o, t) => { const g = PG(), S = d.reduce((a, v) => a + v[1], 0), y = o.y + o.h / 2; let x = o.x; d.forEach(([s, v], i) => { const e = fxS(t, i, 0.22, 0.6, ease.flow), w = (o.w * v) / S, k = i === o.hi ? ease.outBack(clamp((t - 1.4) / 0.4)) * (t > 1.4) : 0; fxSk(c, k ? g.pop : palA(g.ac, 0.9 - i * 0.17), [x, y - 85 - 26 * k, Math.max(0, w * e - 6), 170 + 52 * k], { 连: true }); fxA(c, (e - 0.6) * 2.5, (c) => { fxT(c, Math.round((v / S) * 100) + "%", x + w / 2, y, 64 + 26 * k, k ? fxInk(g.pop) : fxInk(mxHex(g.bg, g.ac, 0.9 - i * 0.17))); fxT(c, s, x + w / 2, y + 165, 48, k ? g.fg : g.mu); }); x += w; }); },
  圆环进度: (c, d, o, t) => { const g = PG(), n = Math.min(3, d.length), w = o.w / n, r = Math.min(w * 0.36, o.h * 0.36); d.slice(0, n).forEach(([s, v], i) => { const e = fxS(t, i, 0.25, 1.2, ease.flow), x = o.x + w * (i + 0.5), y = o.y + o.h * 0.42, col = i === o.hi ? g.pop : g.ac; c.lineWidth = 34; c.lineCap = "round"; c.strokeStyle = palA(g.mu, 0.25); c.beginPath(); c.arc(x, y, r, 0, 7); c.stroke(); if (e > 0) { const b = -1.571 + (6.283 * v * e) / 100; fxSk(c, col, (c) => { c.arc(x, y, r + 17, -1.571, b); c.arc(x + Math.cos(b) * r, y + Math.sin(b) * r, 17, b, b + Math.PI); c.arc(x, y, r - 17, b, -1.571, true); c.arc(x, y - r, 17, Math.PI / 2, Math.PI * 1.5); }, { b: [x - r - 17, y - r - 17, 2 * r + 34, 2 * r + 34], gr: [0, y - r, 0, y + r] }); } fxT(c, Math.round(v * e), x, y, r * 0.75, i === o.hi ? g.pop : g.fg); fxT(c, s, x, y + r + 100, 56, g.fg); }); },
  数字此消彼长: (c, d, o, t) => { const g = PG(), k = ease.io(clamp((t - 0.9) / 1)), y = o.y + o.h / 2; [[0, 1 - k], [1, k]].forEach(([i, q]) => { const x = o.x + o.w * (i ? 0.72 : 0.28); fxA(c, t * 3, (c) => { fxT(c, String(d[i][1]), x, y, lerp(130, 330, q), i && k > 0.5 ? g.pop : q > 0.5 ? g.fg : g.mu); fxT(c, d[i][0], x, y + lerp(120, 230, q), 60, g.mu); }); }); },
});

// ---------- 底图：都很淡，只当质感 ----------
const fxFill = (c) => { c.fillStyle = palPlate(c); c.fillRect(0, 0, W, H); };
Object.assign(FX.bg, {
  细网格: (c) => { fxFill(c); c.strokeStyle = palA(PG().fg, 0.11); c.lineWidth = 1.5; c.beginPath(); for (let x = 60; x < W; x += 90) { c.moveTo(x, 0); c.lineTo(x, H); } for (let y = 45; y < H; y += 90) { c.moveTo(0, y); c.lineTo(W, y); } c.stroke(); },
  光带灰雾: (c, t) => { fxFill(c); [[0.2, 0.3, 900], [0.8, 0.75, 1000]].forEach(([x, y, r], i) => { const X = W * x + 90 * Math.sin(t * 0.25 + i * 2), g = c.createRadialGradient(X, H * y, 0, X, H * y, r); g.addColorStop(0, palA(PG().ac, 0.2)); g.addColorStop(1, palA(PG().ac, 0)); c.fillStyle = g; c.fillRect(0, 0, W, H); }); c.save(); c.transform(1, 0, -0.5, 1, 0, 0); [0.55, 0.95].forEach((x, i) => { const X = W * x + 60 * Math.sin(t * 0.2 + i), g = c.createLinearGradient(X, 0, X + 300, 0); g.addColorStop(0, palA(PG().fg, 0)); g.addColorStop(0.5, palA(PG().fg, 0.05)); g.addColorStop(1, palA(PG().fg, 0)); c.fillStyle = g; c.fillRect(X, 0, 300, H); }); c.restore(); },
  纸纹: (c) => { fxFill(c); if (!FX.pp) { FX.pp = Object.assign(document.createElement("canvas"), { width: 480, height: 270 }); const g = FX.pp.getContext("2d"), d = g.createImageData(480, 270); for (let i = 0; i < d.data.length; i += 4) { const v = fxR(i) > 0.5 ? 255 : 0; d.data[i] = d.data[i + 1] = d.data[i + 2] = v; d.data[i + 3] = fxR(i + 1) * 26; } g.putImageData(d, 0, 0); } c.drawImage(FX.pp, 0, 0, W, H); c.strokeStyle = palA(PG().fg, 0.06); c.lineWidth = 2; [[0, 300, 1920, 180], [500, 0, 780, 1080], [1300, 0, 1180, 1080], [0, 820, 1920, 900]].forEach((l) => { c.beginPath(); c.moveTo(l[0], l[1]); c.lineTo(l[2], l[3]); c.stroke(); }); },
  流动渐变: (c, t) => { fxFill(c); [[0.15, 0.2, PG().ac, 0.38], [0.85, 0.25, PAL.muted, 0.25], [0.6, 0.95, PG().ac, 0.26]].forEach(([x, y, col, a], i) => { const X = W * x + 160 * Math.sin(t * 0.3 + i * 2.1), Y = H * y + 90 * Math.cos(t * 0.24 + i), g = c.createRadialGradient(X, Y, 0, X, Y, 950); g.addColorStop(0, palA(col, a)); g.addColorStop(1, palA(col, 0)); c.fillStyle = g; c.fillRect(0, 0, W, H); }); },
  淡大字: (c, t, o = {}) => { fxFill(c); const s = o.word || "工作流", z = Math.min(760, (1900 / fxW(c, s, 100)) * 100); c.save(); c.filter = fxBlur(c, 7); fxT(c, s, W / 2 - 20 * Math.sin(t * 0.3), H * 0.5, z, palA(PG().fg, 0.12)); c.restore(); },
  角标点阵: (c, t) => { fxFill(c); const g = PG(); c.fillStyle = palA(g.fg, 0.16); [[150, 150], [W - 390, H - 270]].forEach(([x, y]) => { for (let i = 0; i < 9; i++) for (let j = 0; j < 5; j++) { c.beginPath(); c.arc(x + i * 30, y + j * 30, 4, 0, 7); c.fill(); } }); c.strokeStyle = palA(g.fg, 0.35); c.lineWidth = 4; const m = 60, L = 70; [[m, m, 1, 1], [W - m, m, -1, 1], [m, H - m, 1, -1], [W - m, H - m, -1, -1]].forEach(([x, y, a, b]) => { c.beginPath(); c.moveTo(x + a * L, y); c.lineTo(x, y); c.lineTo(x, y + b * L); c.stroke(); }); },
  斜色带: (c, t) => { fxFill(c); c.save(); c.transform(1, 0, -0.45, 1, 240, 0); [[0.02, 0.16, 0.16], [0.24, 0.05, 0.1], [0.72, 0.26, 0.1], [1.04, 0.08, 0.18]].forEach(([x, w, a], i) => { c.fillStyle = palA(PG().ac, a); c.fillRect(W * x + 30 * Math.sin(t * 0.3 + i), 0, W * w, H); }); c.restore(); },
  星空地平线: (c, t) => { fxFill(c); const g = PG(), y0 = H * 0.66; for (let i = 0; i < 90; i++) { c.fillStyle = palA(g.fg, 0.15 + 0.35 * Math.abs(Math.sin(t * 0.6 + i))); c.fillRect(fxR(i) * W, fxR(i + 99) * y0, 4, 4); } const q = c.createLinearGradient(0, y0 - 220, 0, y0); q.addColorStop(0, palA(g.ac, 0)); q.addColorStop(1, palA(g.ac, 0.35)); c.fillStyle = q; c.fillRect(0, y0 - 220, W, 220); c.strokeStyle = palA(g.ac, 0.45); c.lineWidth = 2.5; c.beginPath(); for (let i = -14; i <= 14; i++) { c.moveTo(W / 2 + i * 60, y0); c.lineTo(W / 2 + i * 420, H); } for (let i = 0; i < 8; i++) { const y = y0 + (H - y0) * ((i + ((t * 0.4) % 1)) / 8) ** 2; c.moveTo(0, y); c.lineTo(W, y); } c.stroke(); },
  等高线: (c, t) => { fxFill(c); c.strokeStyle = palA(PG().fg, 0.1); c.lineWidth = 3; for (let j = 0; j < 16; j++) { c.beginPath(); for (let x = -20; x <= W + 20; x += 40) c.lineTo(x, j * 80 - 60 + 70 * Math.sin(x * 0.0028 + j * 0.32 + t * 0.15) + 34 * Math.sin(x * 0.007 - j * 0.5)); c.stroke(); } },
  几何拼贴: (c, t) => { fxFill(c); const g = PG(), s = 12 * Math.sin(t * 0.4); c.fillStyle = palA(g.ac, 0.3); c.fillRect(110 + s, 90, 420, 420); c.fillStyle = palA(g.fg, 0.14); c.beginPath(); c.arc(W - 330 - s, H - 280, 270, 0, 7); c.fill(); c.strokeStyle = palA(g.fg, 0.25); c.lineWidth = 3; c.beginPath(); c.arc(W - 330, H - 280, 330, 0, 7); c.moveTo(0, 560); c.lineTo(W, 560); c.moveTo(620, 0); c.lineTo(620, H); c.stroke(); },
  同类物散落: (c, t, o = {}) => { fxFill(c); for (let i = 0; i < 26; i++) { const x = ((i % 7) + 0.5 + (Math.floor(i / 7) % 2) * 0.5) * 290 - 60, y = Math.floor(i / 7) * 290 + 130, r = fxR(i) * 60 - 30; fxA(c, 0.07, (c) => { c.translate(x, y + 8 * Math.sin(t * 0.5 + i)); c.rotate((r * Math.PI) / 180); if (o.icon) return o.icon(c, i); c.strokeStyle = PG().fg; c.fillStyle = PG().fg; c.lineWidth = 9; c.beginPath(); c.roundRect(-80, -52, 160, 104, 20); c.stroke(); c.beginPath(); c.moveTo(-18, -26); c.lineTo(30, 0); c.lineTo(-18, 26); c.fill(); }); } },
  聚光台面: (c, t) => { fxFill(c); const g = c.createRadialGradient(W / 2, H * 0.4, 60, W / 2, H * 0.4, 1000); const li = PG().light, lc = li ? "#FFFFFF" : PG().fg; g.addColorStop(0, palA(lc, li ? 0.85 : 0.16)); g.addColorStop(1, palA(lc, 0)); c.fillStyle = g; c.fillRect(0, 0, W, H); const q = c.createLinearGradient(0, H * 0.74, 0, H); q.addColorStop(0, li ? "rgba(0,0,0,.09)" : "rgba(0,0,0,.28)"); q.addColorStop(1, "rgba(0,0,0,.02)"); c.fillStyle = q; c.fillRect(0, H * 0.74, W, H * 0.26); },
});

// ---------- 2026-12-26 从《这12种动效，你一定见过！》融合来的 13 个 ----------
// 融合点：一组圆（[x, y, 半径]）靠近时像液体一样粘在一起。用 marching squares 描出一条矢量路径，放大不糊
const fxGoo = (c, balls, col, step = 10) => {
  const R = balls.filter((b) => b[2] > 1); if (!R.length) return;
  const x0 = Math.min(...R.map((b) => b[0] - b[2] * 1.9)), y0 = Math.min(...R.map((b) => b[1] - b[2] * 1.9)), nx = Math.ceil((Math.max(...R.map((b) => b[0] + b[2] * 1.9)) - x0) / step) + 1, ny = Math.ceil((Math.max(...R.map((b) => b[1] + b[2] * 1.9)) - y0) / step) + 1;
  const F = new Float32Array((nx + 1) * (ny + 1));
  for (const [bx, by, r] of R) { const q = (1.8 * r) ** 2, i0 = Math.max(0, Math.floor((bx - 1.8 * r - x0) / step)), i1 = Math.min(nx, Math.ceil((bx + 1.8 * r - x0) / step)), j0 = Math.max(0, Math.floor((by - 1.8 * r - y0) / step)), j1 = Math.min(ny, Math.ceil((by + 1.8 * r - y0) / step)); for (let j = j0; j <= j1; j++) for (let i = i0; i <= i1; i++) { const d = (x0 + i * step - bx) ** 2 + (y0 + j * step - by) ** 2; if (d < q) F[j * (nx + 1) + i] += (1 - d / q) ** 2 / 0.478; } }
  c.beginPath();
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
    const v = [F[j * (nx + 1) + i], F[j * (nx + 1) + i + 1], F[(j + 1) * (nx + 1) + i + 1], F[(j + 1) * (nx + 1) + i]]; if (v.every((q) => q < 1)) continue;
    const X = x0 + i * step, Y = y0 + j * step, P = [[X, Y], [X + step, Y], [X + step, Y + step], [X, Y + step]], out = [];
    for (let a = 0; a < 4; a++) { const b = (a + 1) % 4; if (v[a] >= 1) out.push(P[a]); if (v[a] >= 1 !== v[b] >= 1) { const k = (1 - v[a]) / (v[b] - v[a]); out.push([lerp(P[a][0], P[b][0], k), lerp(P[a][1], P[b][1], k)]); } }
    out.forEach((p, n) => (n ? c.lineTo(p[0], p[1]) : c.moveTo(p[0], p[1]))); c.closePath();
  }
  c.fillStyle = col; c.fill();
};
const fxDot = (c, x, y, r, col, sx = 1, sy = 1) => { if (r <= 0) return; c.fillStyle = col; c.beginPath(); c.ellipse(x, y, r * sx, r * sy, 0, 0, 7); c.fill(); };

Object.assign(FX.in, {
  // 挤压与拉伸：下落时拉长、落地时压扁，宽高相乘不变才像有重量。o.amp 形变幅度，不填就按大小定（越大越小）
  弹跳落地: (c, b, k, d, o) => {
    const amp = o.amp ?? lerp(0.32, 0.07, clamp((b.w - 200) / 1000)), gx = b.x + b.w / 2, gy = b.y + b.h, hop = Math.min(140, b.h * 0.22); let y = 0, sy = 1;
    if (k < 0.3) { const e = k / 0.3; y = -(gy + 60) * (1 - e * e); sy = 1 + amp * e; }
    else if (k < 0.42) sy = 1 + amp * clamp(1 - (k - 0.3) / 0.03) - amp * 1.25 * Math.sin((Math.PI * (k - 0.3)) / 0.12);
    else if (k < 0.74) { const e = (k - 0.42) / 0.32; y = -hop * 4 * e * (1 - e); sy = 1 + amp * 0.5 * Math.abs(1 - 2 * e) * Math.min(1, e * 6, (1 - e) * 6); }
    else sy = 1 - amp * 0.6 * Math.sin((Math.PI * 2 * (k - 0.74)) / 0.26) * (1 - (k - 0.74) / 0.26);
    for (const [t0, m] of [[0.32, 1], [0.38, 0.7]]) { const e = clamp((k - t0) / 0.4); if (e > 0 && e < 1) fxA(c, (1 - e) * 0.8, (c) => { c.strokeStyle = PG().ac; c.lineWidth = 4 * (1 - e) + 1; c.beginPath(); c.ellipse(gx, gy, b.w * m * lerp(0.4, 0.75, ease.out(e)), 46 * m * ease.out(e) + 6, 0, 0, 7); c.stroke(); }); }
    c.translate(0, y); fxAt(c, gx, gy, d, 1 / sy, sy);
  },
});

Object.assign(FX.cut, {
  // 三维翻转：上一镜切成格子，从左上到右下一块块立着翻走，露出下一镜（带透视和明暗，和“格子翻页”的平面压扁不同）
  立体翻格: (c, k, A, B) => {
    const a = fxL(1, A), n = 8, m = 4, w = W / n, h = H / m, S = 6; B(c);
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) {
      const e = ease.io(clamp((k - (i / n + (j / m) * 0.35) * 0.48) / 0.36)); if (e >= 1) continue;
      if (e <= 0) { fxCell(c, a, i * w, j * h, w, h, i * w, j * h, w + 0.6, h + 0.6); continue; }
      const g = (e * Math.PI) / 2, px = (u) => { const q = 900 / (900 + u * w * Math.sin(g)); return [i * w + w / 2 + u * w * Math.cos(g) * q, q]; };
      for (let s = 0; s < S; s++) { const [x1, q1] = px(s / S - 0.5), [x2, q2] = px((s + 1) / S - 0.5), q = (q1 + q2) / 2, y = j * h + h / 2 - (h * q) / 2 + 70 * e * e; fxCell(c, a, i * w + (s * w) / S, j * h, w / S, h, x1, y, x2 - x1 + 0.6, h * q); c.fillStyle = `rgba(0,0,0,${0.55 * Math.sin(g)})`; c.fillRect(x1, y, x2 - x1 + 0.6, h * q); }
    }
  },
});

const fxPts = {};   // 粒子聚字的取样点，按“字 + 字号 + 字体”存一次
const fxSample = (s, size) => {
  const key = s + size + HUA; if (fxPts[key]) return fxPts[key];
  const cv = document.createElement("canvas"), g = cv.getContext("2d", { willReadFrequently: true }); g.font = `${size}px ${HUA}`; const w = Math.ceil(g.measureText(s).width) + 20, h = Math.ceil(size * 1.4); cv.width = w; cv.height = h; fxT(g, s, w / 2, h / 2, size, "#000");
  const D = g.getImageData(0, 0, w, h).data, step = Math.max(5, Math.round(Math.sqrt((w * h * 0.35) / 2600))), out = [];
  for (let y = 0; y < h; y += step) for (let x = 0; x < w; x += step) if (D[(y * w + x) * 4 + 3] > 128) out.push([x - w / 2, y - h / 2]);
  return (fxPts[key] = Object.assign(out, { step }));
};
Object.assign(FX.text, {
  // 动态模糊：越快越糊，停下来就清楚。副标题从反方向进
  高速冲入: (c, s, o, t) => {
    const g = PG(), pos = (t, d) => W * 1.05 * (1 - ease.outExpo(clamp(t / d)));
    const run = (txt, y, size, col, dir, t, d) => { if (t <= 0) return; const x = o.x + dir * pos(t, d), v = Math.min(520, Math.abs(pos(t, d) - pos(t - 1 / 45, d))); if (v < 2) return void fxT(c, txt, x, y, size, col); const L = fxL(3, (q) => { q.globalCompositeOperation = "lighter"; const n = 24; q.globalAlpha = 1 / n; for (let i = 0; i < n; i++) fxT(q, txt, x + dir * v * (i / (n - 1)), y, size, col); }); fxA(c, Math.min(1, v / 60) * 0.5, (c) => fxT(c, txt, x + dir * v * 0.5, y, size, palA(g.ac, 0.5))); c.drawImage(L, 0, 0); };
    fxA(c, Math.min(1, t * 12, (0.5 - t) * 5), (c) => { c.fillStyle = g.mu; for (let i = 0; i < 14; i++) c.fillRect(((fxR(i) * 2400 - t * 5200 * (0.6 + fxR(i + 9))) % 2600) + 400, o.y - 330 + fxR(i + 40) * 660, 160 + 260 * fxR(i + 70), 2); });
    run(s, o.y - (o.sub ? o.size * 0.3 : 0), o.size, o.col || g.fg, 1, t, 0.6); if (o.sub) run(o.sub, o.y + o.size * 0.62, o.size * 0.42, g.ac, -1, t - 0.12, 0.6);
  },
  // 故障：旧字碎成横条错开，跳几下变成新字。写法：旧词|新词。只闪 0.45 秒，按 15 帧/秒跳
  故障换字: (c, s, o, t) => {
    const [a, b] = s.includes("|") ? s.split("|") : ["", s], T = o.at ?? 0.7, k = (t - T) / 0.45, g = PG(), put = (c, q, col, dx = 0) => fxT(c, q, o.x + dx, o.y, o.size, col);
    if (k < 0) return void fxA(c, t * 6, (c) => put(c, a, g.mu)); if (k >= 1) return void put(c, b, o.col || g.fg);
    const f = Math.floor(k * 7), amp = 1 - k * 0.6, n = 7, h = (o.size * 1.3) / n;
    fxA(c, 0.75, (c) => { put(c, b, g.ac, -34 * amp * (fxR(f) + 0.4)); put(c, b, g.pop, 34 * amp * (fxR(f + 5) + 0.4)); });
    for (let i = 0; i < n; i++) fxClip(c, 0, o.y - o.size * 0.65 + i * h, W, h + 0.6, (c) => put(c, fxR(f * 13 + i) < k * 1.25 ? b : a, o.col || g.fg, (fxR(f * 7 + i * 3) - 0.5) * 170 * amp));
  },
  // 遮罩揭示：单数字从上、双数字从下各自滑进自己的格子；副标题由一条色块扫过后露出来
  遮罩错推: (c, s, o, t) => {
    const g = PG(), y = o.y - (o.sub ? o.size * 0.3 : 0); let x = o.x - fxW(c, s, o.size) / 2;
    [...s].forEach((q, i) => { const w = fxW(c, q, o.size), e = fxS(t, i, 0.07, 0.55); if (e > 0) fxClip(c, x - 4, y - o.size * 0.62, w + 8, o.size * 1.24, (c) => fxT(c, q, x + w / 2, y + (i % 2 ? 1 : -1) * o.size * 1.25 * (1 - e), o.size, o.col || g.fg)); x += w; });
    if (o.sub) { const z = o.size * 0.42, w = fxW(c, o.sub, z) + 40, x0 = o.x - w / 2, y0 = o.y + o.size * 0.62, a = ease.flow(clamp((t - 0.3) / 0.45)), b = ease.flow(clamp((t - 0.62) / 0.45)); fxClip(c, x0, y0 - z, w * b, z * 2, (c) => fxT(c, o.sub, o.x, y0, z, g.ac)); c.fillStyle = g.ac; c.fillRect(x0 + w * b, y0 - z * 0.72, w * (a - b), z * 1.44); }
  },
  // 三维翻转（字）：每个字像翻牌一样绕横轴立起来，带一点过冲；副标题绕竖轴翻
  立体翻字: (c, s, o, t) => {
    const g = PG(), row = (txt, y, size, col, t, flat) => { let x = o.x - fxW(c, txt, size) / 2; [...txt].forEach((q, i) => { const w = fxW(c, q, size), k = clamp((t - i * 0.07) / 0.6), e = Math.max(0.001, ease.outBack(k)); if (k > 0) fxA(c, 0.25 + k * 1.5, (c) => fxAt(c, x + w / 2, y, (c) => { c.transform(1, 0, flat ? 0 : -0.5 * (1 - k), 1, flat ? 0 : 0.5 * (1 - k) * y, 0); fxT(c, q, x + w / 2, y, size, col); }, flat ? e : 1 + 0.25 * (1 - k), flat ? 1 : e)); x += w; }); };
    row(s, o.y - (o.sub ? o.size * 0.3 : 0), o.size, o.col || g.fg, t, false); if (o.sub) row(o.sub, o.y + o.size * 0.62, o.size * 0.42, g.ac, t - 0.35, true);
  },
  // 粒子：一个点炸开成一圈，再聚成字，最后换成实心字保证能读。默认 1.7 秒聚齐
  粒子聚字: (c, s, o, t) => {
    const g = PG(), P = fxSample(s, o.size), T = o.T || 1.7, solid = clamp((t - T) / 0.3);
    if (t < 0.18) return fxDot(c, o.x, o.y, 40 * (1 + 0.5 * Math.sin((t / 0.18) * Math.PI)), g.ac);
    if (solid < 1) { const out = ease.outExpo(clamp((t - 0.18) / 0.5)), z = P.step * 0.85; P.forEach((p, i) => { const e = ease.io(clamp((t - 0.75 - 0.25 * fxR(i)) / (T - 1.0))), a = fxR(i + 3) * 6.283 + t * 0.35, r = (230 + 620 * Math.sqrt(fxR(i + 11))) * out; c.fillStyle = i % 3 ? o.col || g.fg : g.ac; const q = z * lerp(0.95, 1, e); c.fillRect(o.x + lerp(Math.cos(a) * r * 1.15, p[0], e) - q / 2, o.y + lerp(Math.sin(a) * r * 0.62, p[1], e) - q / 2, q, q); }); }
    fxA(c, solid, (c) => fxT(c, s, o.x, o.y, o.size, o.col || g.fg));
  },
});

Object.assign(FX.cloud, {
  // 液态融合：几个带字的圆围着转，一个个被吸进中间那滴，最后成一个大圆。最多 6 个词，o.T 开始吸的时刻
  液滴相融: (c, w, o, t) => {
    const g = PG(), L = w.slice(0, 6), T = o.T || 1.6, n = L.length, sp = ease.outExpo(clamp(t / 0.9)), pull = (i) => ease.io(clamp((t - T - i * 0.13) / 0.6)), got = L.reduce((s, _, i) => s + clamp((pull(i) - 0.7) / 0.3), 0) / n, core = lerp(120, 250, got) * ease.outBack(clamp(t / 0.4)) * (1 + 0.04 * Math.sin(t * 9) * got * clamp(T + 2 - t));
    const S = L.map((s, i) => { const a = (i / n) * 6.283 - 1.2 + t * 0.32, e = sp * (1 - pull(i)); return [o.x + Math.cos(a) * 520 * e, o.y + Math.sin(a) * 335 * e, 104 * sp * lerp(1, 0.55, pull(i))]; });
    fxGoo(c, [[o.x, o.y, core], ...S], g.ac);
    S.forEach(([x, y], i) => fxA(c, Math.min((t - 0.35) * 4, 1 - pull(i) * 2.2), (c) => fxT(c, L[i], x, y, Math.min(46, 170 / L[i].length), onCol(g.ac))));
    fxA(c, (got - 0.6) * 3, (c) => fxT(c, o.main, o.x, o.y, Math.min(120, 400 / o.main.length), onCol(g.ac)));
  },
});

Object.assign(FX.data, {
  // 缓动那页三个球赛跑 → 比真实速度：d = [[名字, 秒数]]，匀速，最慢的跑 o.T 秒（默认 2.6），留下的圈间隔越大越快
  快慢赛跑: (c, d, o, t) => {
    const g = PG(), mx = Math.max(...d.map((r) => r[1])), T = o.T || 2.6, rh = o.h / d.length, x0 = o.x + 330, x1 = o.x + o.w - 250;
    d.forEach(([name, sec], i) => {
      const y = o.y + rh * (i + 0.5), hot = i === o.hi, col = hot ? g.pop : g.ac, D = (T * sec) / mx, k = clamp((t - 0.5) / D), x = lerp(x0, x1, k), a = ease.outExpo(clamp((t - i * 0.08) / 0.5)), r = 34;
      fxA(c, a, (c) => { fxT(c, name, o.x, y, 50, hot ? g.fg : g.mu, "left"); c.fillStyle = palA(g.mu, 0.35); c.fillRect(x0, y - 1.5, x1 - x0, 3); c.fillRect(x1 + r, y - 40, 4, 80); });
      for (let q = 0; q * 0.16 < k * D; q++) { const gx = lerp(x0, x1, (q * 0.16) / D); c.strokeStyle = palA(col, 0.55); c.lineWidth = 3; c.beginPath(); c.arc(gx, y, r * 0.62, 0, 7); c.stroke(); }
      const p = clamp((t - 0.5 - D) / 0.4); if (p > 0 && p < 1) fxA(c, 1 - p, (c) => { c.strokeStyle = col; c.lineWidth = 5; c.beginPath(); c.arc(x, y, r + 26 * ease.out(p), 0, 7); c.stroke(); });
      fxDot(c, x, y, r * a, col); fxA(c, a, (c) => fxT(c, (sec * k).toFixed(sec % 1 ? 1 : 0) + "秒", x1 + 70, y, 54, k >= 1 && hot ? g.pop : g.fg, "left"));
    });
  },
});

Object.assign(FX.bg, {
  // 视差：远处慢、近处快又虚，速度约 1 : 2.5 : 6。o.dir 换方向。近处的大圆只从上下边缘过，不压中间的主角
  视差纵深: (c, t, o = {}) => {
    fxFill(c); const g = PG(), s = o.dir || -1, go = (x, v, span) => ((((x + s * v * t) % span) + span) % span) - (span - W) / 2;
    c.fillStyle = palA(g.mu, 0.35); for (let i = 0; i < 46; i++) c.fillRect(go(fxR(i) * 2100, 14, 2100), fxR(i + 60) * H, 3, 3);
    c.lineWidth = 2; for (let i = 0; i < 7; i++) { c.strokeStyle = palA(g.mu, 0.22); c.beginPath(); c.arc(go(i * 400 + fxR(i + 5) * 160, 36, 2800), 90 + fxR(i + 20) * 900, 90 + 170 * fxR(i + 31), 0, 7); c.stroke(); }
    for (let i = 0; i < 3; i++) { const r = 210 + 70 * fxR(i + 2), x = go(i * 1050 + 200, 90, 3150), y = i % 2 ? H + 40 : -30, q = c.createRadialGradient(x, y, r * 0.55, x, y, r * 1.25), col = i === 1 ? g.mu : g.ac; q.addColorStop(0, palA(col, 0.42)); q.addColorStop(1, palA(col, 0)); c.fillStyle = q; c.fillRect(x - r * 1.3, y - r * 1.3, r * 2.6, r * 2.6); }
  },
});

// ---------- 2026-12-30 从参考片整理的 14 种底图：都从这一段的内容里来，不是抽象花纹 ----------
//   o.word 大字或年份，o.img 这一镜自己的图或视频，o.imgs 一组图，o.text 原文，o.icon(c, i) 题材剪影；都不传也能画
const fxSize = (i) => [i.videoWidth || i.naturalWidth || i.width || 0, i.videoHeight || i.naturalHeight || i.height || 0];
const fxCover = (c, i, x = 0, y = 0, w = W, h = H, z = 1) => { if (!i) return false; const [iw, ih] = fxSize(i); if (!iw) return false; const s = Math.max(w / iw, h / ih) * z; c.save(); c.beginPath(); c.rect(x, y, w, h); c.clip(); c.drawImage(i, x + (w - iw * s) / 2, y + (h - ih * s) / 2, iw * s, ih * s); c.restore(); return true; };
// 叠在后面的一张：一定是真东西，不放空白纸和纯色板。o.imgs 传这一期别的图、截图、文件页（doc 说明这一张优先画文件）；没传就画一页有标题、正文、图表的文件
const fxSheet = (c, b, i, o = {}, doc = false) => {
  const { x, y, w, h } = b, I = (o.imgs || []).filter((q) => q && fxSize(q)[0]), u = Math.min(w, h) / 100, bar = (X, Y, L, z, a = 0.24) => { c.fillStyle = `rgba(38,40,46,${a})`; c.fillRect(X, Y, L, z); };
  fxPaper(c, x, y, w, h, ["#F1EEE6", "#F7F5EF", "#ECE8DE"][i % 3], { seed: i }); c.shadowColor = "transparent";
  if (I.length && !doc) return fxCover(c, I[i % I.length], x + 1.6 * u, y + 1.6 * u, w - 3.2 * u, h - 3.2 * u);
  fxClip(c, x, y, w, h, (c) => { const p = 7 * u, X = x + p, L = w - 2 * p, wide = w > h; bar(X, y + p, L * 0.46, 6 * u, 0.82); bar(X, y + p + 9.5 * u, L * 0.26, 2.2 * u, 0.4); bar(X, y + p + 15 * u, L, 0.6 * u, 0.5);
    const top = y + p + 21 * u, half = wide ? L * 0.47 : L, X2 = wide ? X + L * 0.53 : X, T2 = wide ? top : top + 42 * u, L2 = wide ? L * 0.47 : L;
    for (let k = 0; top + k * 5.6 * u < y + h - p * 0.6 && (wide || k < 7); k++) bar(X, top + k * 5.6 * u, half * (k % 4 === 3 ? 0.55 : 0.92 + 0.08 * fxR(k + i * 9)), 2 * u);
    if (i % 2) for (let r = 0; r < 7; r++) { bar(X2, T2 + r * 9 * u, L2, 0.4 * u, 0.4); bar(X2, T2 + r * 9 * u + 3.4 * u, L2 * 0.3, 2.2 * u, r ? 0.3 : 0.7); for (let k = 0; k < 3; k++) bar(X2 + L2 * (0.46 + k * 0.19), T2 + r * 9 * u + 3.4 * u, L2 * 0.12, 2.2 * u, r ? 0.26 : 0.7); }
    else { const H1 = Math.min(56 * u, y + h - p - T2); for (let k = 0; k < 7; k++) { const q = H1 * (0.3 + 0.62 * ((k + 1) / 7) * (0.7 + 0.3 * fxR(k + i))); c.fillStyle = k === 5 ? "#B4553A" : "#7C8CA0"; c.fillRect(X2 + (k * L2) / 7, T2 + H1 - q, (L2 / 7) * 0.62, q); } bar(X2, T2 + H1, L2, 0.6 * u, 0.6); } });
};
// ---------- 真纸 ----------
// 纸、牌子、票、文件夹都从这里画，不再用纯色块。纹理在 texture.js（真纸照片，CC0）；没加载它时退回平的颜色，画面不会缺东西
// k：细 细纤维多重，皱 折痕多深（合同、报告、表格用默认 0.1，平整；吊牌、票 0.3；撕下来的 0.5），料 "细" 或 "牛皮"（厚卡纸、吊牌、文件夹），seed 换一块纹理，边 false 不画受光的边
const fxTex = (n) => (typeof TEX !== "undefined" && TEX.ok ? TEX[n] : null);
const fxStock = (col, k) => fxOnce(["纸", col, k.料, k.细, k.皱].join("|"), 1200, 1200, (g) => { g.fillStyle = col; g.fillRect(0, 0, 1200, 1200); g.globalCompositeOperation = "hard-light"; const lay = (n, w, h, a) => { g.globalAlpha = a; for (let x = 0; x < 1200; x += w) for (let y = 0; y < 1200; y += h) g.drawImage(fxTex(n), x, y, w, h); }; lay(k.料, 600, k.料 === "细" ? 400 : 600, k.细); if (k.皱) lay("皱", 1200, 1200, k.皱); });
// 纸张效果：没单独指定时，撕纸、便签、纸标签用它；一期可以用多种，同一处不混搭（用户 2027-01-01）。在 palettes.js 的 THEME_PAPER 那一行选
//   色 纸面，料 用 texture.js 里哪张照片，细 / 皱 纹理和折痕多重，芯 撕口露出来的颜色，厚 纸板厚度，格 印不印格子；页 合同、账单这类文件页跟着偏一点的纸色（文件页始终是平整的薄纸）
const PAPERS = {
  纯色: { 色: "#F4ECDA", 料: "纯", 细: 0, 皱: 0, 芯: "#FFFDF7", 用: "不带纸纹，平整干净" },
  白细纹: { 色: "#F1ECE1", 料: "细", 细: 0.6, 皱: 0.3, 芯: "#FBF9F3", 用: "通用，默认这种" },
  揉皱白纸: { 色: "#EFEDE8", 料: "细", 细: 0.45, 皱: 0.72, 芯: "#FCFBF8", 用: "手稿、草稿、翻车、吐槽" },
  方格稿纸: { 色: "#F7F6F0", 料: "细", 细: 0.45, 皱: 0.25, 芯: "#FCFBF8", 格: "rgba(60,95,140,.42)", 用: "测算、教程、笔记" },
  旧书页: { 色: "#EBCFA0", 料: "牛皮", 细: 0.6, 皱: 0.35, 芯: "#F3E8CB", 页: "#F7ECD2", 用: "历史、人物、回顾" },
  灰底再生纸: { 色: "#CDC8C1", 料: "灰底", 细: 0.85, 皱: 0.12, 芯: "#E6E3DD", 页: "#F0EEEA", 用: "新闻、社会话题、冷静一点的内容" },
  牛皮包装纸: { 色: "#CC9E69", 料: "横纹", 细: 0.75, 皱: 0.2, 芯: "#E8CCA2", 页: "#F6EDDF", 用: "电商、快递、手工、开箱" },
  瓦楞纸板: { 色: "#C79B70", 料: "瓦楞", 细: 0.95, 皱: 0, 芯: "#DDBB92", 厚: 7, 页: "#F6EDDF", 用: "搬家、硬件、仓库、开箱" },
};
const FX_PAPS = Object.keys(PAPERS).filter((k) => PAPERS[k].料 !== "纯");   // 花字“加材质”能选的真纸；不勾就是纯色，所以不列纯色
let PAPER = typeof THEME_PAPER !== "undefined" && PAPERS[THEME_PAPER] ? THEME_PAPER : "白细纹"; const PAPER0 = PAPER;
const setPaper = (k) => { if (!PAPERS[k]) throw new Error("没有这种纸：" + k); PAPER = k; };   // 给预览切换用
// 这一处单独用一种纸：fxOnPap("牛皮包装纸", () => { 画价签 })，画完换回本期的
const fxOnPap = (k, draw) => { const was = PAPER; setPaper(k); try { return draw(); } finally { PAPER = was; } };
// fxLab() 给撕纸、便签、标签用；文件页不写 料，只跟着偏一点纸色
const fxLab = () => { const p = PAPERS[PAPER]; return { col: p.色, 芯: p.芯, 厚: p.厚 || 0, 格: p.格, 料: p.料, 细: p.细, 皱: p.皱 }; };
const fxPage = (col) => { const p = PAPERS[PAPER].页, h = (s, i) => parseInt(s.slice(i, i + 2), 16); return p && /^#[0-9a-f]{6}$/i.test(col) && Math.min(h(col, 1), h(col, 3), h(col, 5)) > 200 ? "#" + [1, 3, 5].map((i) => Math.round((h(col, i) * h(p, i)) / 255).toString(16).padStart(2, "0")).join("") : col; };
const fxGrid = (c, b, col, s = 30) => { if (!col) return; c.strokeStyle = col; c.lineWidth = 1.4; c.beginPath(); for (let x = b.x + s * 0.4; x < b.x + b.w; x += s) { c.moveTo(x, b.y); c.lineTo(x, b.y + b.h); } for (let y = b.y + s * 0.3; y < b.y + b.h; y += s) { c.moveTo(b.x, y); c.lineTo(b.x + b.w, y); } c.stroke(); };
const fxPaper = (c, x, y, w, h, col = "#F5F1E7", o = {}) => {
  if (o.料 === "纯") { c.fillStyle = col; c.fillRect(x, y, w, h); return; }
  if (!o.料) col = fxPage(col);
  const k = { 料: "细", 细: 0.42, 皱: 0.1, seed: 0, ...o }; if (w <= 0 || h <= 0) return; if (!fxTex("细")) { c.fillStyle = col; c.fillRect(x, y, w, h); return; }
  const s = Math.max(1, w / 1200, h / 1200), a = w / s, b = h / s; c.fillStyle = col; c.fillRect(x, y, w, h);
  c.save(); c.shadowColor = "transparent"; c.drawImage(fxStock(col, k), (1200 - a) * fxR(k.seed + 3), (1200 - b) * fxR(k.seed + 8), a, b, x, y, w, h); if (k.边 === false) return c.restore(); const q = c.createLinearGradient(x, y, x + w, y + h); q.addColorStop(0, "rgba(255,255,255,.10)"); q.addColorStop(0.5, "rgba(255,255,255,0)"); q.addColorStop(1, "rgba(0,0,0,.13)"); c.fillStyle = q; c.fillRect(x, y, w, h);
  const e = Math.min(2, Math.min(w, h) / 40); c.fillStyle = "rgba(255,255,255,.38)"; c.fillRect(x, y, w, e); c.fillRect(x, y, e, h); c.fillStyle = "rgba(0,0,0,.2)"; c.fillRect(x, y + h - e, w, e); c.fillRect(x + w - e, y, e, h); c.restore();
};
// 不变的东西画一次存起来，之后每帧只贴（影子照当前设置打）。key 写清楚内容：字、大小、颜色，变了就会重画
const fxKeep = (c, key, b, draw) => { const S = 1.5, m = 50, w = b.w + 2 * m, h = b.h + 2 * m; c.drawImage(fxOnce(["存", key, Math.round(b.w), Math.round(b.h), HUA, PAPER, fxTex("细") ? 1 : 0].join("|"), Math.ceil(w * S), Math.ceil(h * S), (g) => { g.scale(S, S); g.translate(m - b.x, m - b.y); draw(g); }), b.x - m, b.y - m, Math.ceil(w * S) / S, Math.ceil(h * S) / S); };
// 有形状的纸：p(c) 画外形路径，厚 是纸板厚度。影子由外面设好；字画在 ink 里，画完再压一层纤维，像印上去的
const fxCut2 = (c, b, p, col, o = {}, ink) => {
  const d = o.厚 || 0; c.fillStyle = d ? fxHue(col, 0.55) : col; if (d) { c.save(); c.translate(d * 0.6, d); c.beginPath(); p(c); c.fill("evenodd"); c.restore(); c.fillStyle = col; } c.beginPath(); p(c); c.fill("evenodd");
  if (o.料 === "纯") { if (ink) { c.save(); c.shadowColor = "transparent"; c.beginPath(); p(c); c.clip("evenodd"); ink(c); c.restore(); } return; }   // 纯色：不压纹理、不打光
  c.save(); c.shadowColor = "transparent"; c.beginPath(); p(c); c.clip("evenodd"); fxPaper(c, b.x, b.y, b.w, b.h, col, { ...o, 边: false }); if (ink) ink(c); fxGrit(c, b, o.印 ?? 0.3);
  const q = c.createLinearGradient(b.x, b.y, b.x + b.w, b.y + b.h); q.addColorStop(0, "rgba(255,255,255,.09)"); q.addColorStop(0.45, "rgba(255,255,255,0)"); q.addColorStop(1, "rgba(0,0,0,.2)"); c.fillStyle = q; c.fillRect(b.x, b.y, b.w, b.h);
  c.lineWidth = 5; c.strokeStyle = "rgba(255,255,255,.2)"; c.beginPath(); p(c); c.stroke(); c.restore();
};
if (typeof texReady !== "undefined") texReady.then(() => { for (const k in fxMade) delete fxMade[k]; }, (e) => console.error(e));   // 纹理到位前存下的平纸作废，重画
const fxGrit = (c, b, a = 0.3, n = "细") => { const i = fxTex(n); if (!i || a <= 0) return; c.save(); c.globalCompositeOperation = "hard-light"; c.globalAlpha *= a; c.beginPath(); c.rect(b.x, b.y, b.w, b.h); c.clip(); c.translate(b.x, b.y); c.fillStyle = c.createPattern(i, "repeat"); c.fillRect(0, 0, b.w, b.h); c.restore(); };
// 撕出来的边：大弯、小弯、毛刺叠在一起，外面露一圈白芯。amp 起伏多大
const fxTornN = (x, s) => { const i = Math.floor(x), f = x - i, u = f * f * (3 - 2 * f); return lerp(fxR(i + s), fxR(i + 1 + s), u) * 2 - 1; };
const fxTorn = (c, b, amp = 8, seed = 1, grow = 0) => { const { x, y, w, h } = b, f = (v, k) => amp * (fxTornN(v / 150, seed + k) + 0.5 * fxTornN(v / 46, seed + k + 91) + 0.32 * fxTornN(v / 15, seed + k + 173) + 0.2 * fxTornN(v / 5, seed + k + 311)) + (grow ? grow * (0.35 + 0.65 * Math.abs(fxTornN(v / 40, seed + k + 700))) + 1.4 * fxTornN(v / 4, seed + k + 800) : 0); let v; c.moveTo(x, y - f(0, 0)); for (v = 0; v <= w; v += 4) c.lineTo(x + v, y - f(v, 0)); for (v = 0; v <= h; v += 4) c.lineTo(x + w + f(v, 1000), y + v); for (v = w; v >= 0; v -= 4) c.lineTo(x + v, y + h + f(v, 2000)); for (v = h; v >= 0; v -= 4) c.lineTo(x - f(v, 3000), y + v); c.closePath(); };
// col 传 null 就用本期的纸
const fxTornPaper = (c, b, col, { amp = 8, seed = 1, core = 9, ...o } = {}, ink) => { const q = fxLab(), 芯 = col ? "#FBF9F3" : q.芯, 厚 = col ? 0 : q.厚; if (!col) { col = q.col; o = { 料: q.料, 细: q.细, 皱: q.皱, ...o }; const k = ink; ink = (g) => { fxGrid(g, b, q.格); if (k) k(g); }; } const B = { x: b.x - 40, y: b.y - 40, w: b.w + 80, h: b.h + 80 }; fxCut2(c, B, (c) => fxTorn(c, b, amp, seed, core), 芯, { 料: o.料 === "纯" ? "纯" : "细", 细: 0.7, 皱: 0.2, 印: 0, 厚 }); c.save(); c.shadowColor = "transparent"; fxCut2(c, B, (c) => fxTorn(c, b, amp, seed), col, { 皱: 0.5, seed: o.纹 || 0, ...o }, ink); c.restore(); };
// 一段美纹胶带，k 0–1 从左抹到右
const fxTape = (c, x, y, w, h, k = 1) => { if (k <= 0) return; const i = fxTex("胶带"); if (!i) { c.fillStyle = "rgba(222,203,152,.88)"; c.fillRect(x, y, w * k, h); return; } fxClip(c, x - 12, y - 12, (w + 24) * k, h + 30, (c) => { c.shadowColor = "rgba(0,0,0,.3)"; c.shadowBlur = 7; c.shadowOffsetY = 3; c.globalAlpha *= 0.95; c.drawImage(i, x, y, w, h); }); };
// 麻绳：两股拧在一起
const fxTwine = (c, P, w = 8) => { const go = (col, lw, dx, dash) => { c.strokeStyle = col; c.lineWidth = lw; c.setLineDash(dash || []); c.lineCap = dash ? "butt" : "round"; c.beginPath(); P.forEach(([x, y], i) => (i ? c.lineTo(x + dx, y) : c.moveTo(x + dx, y))); c.stroke(); }; c.save(); c.lineJoin = "round"; go("#6B4E2E", w, 0); go("#BF9A66", w * 0.72, -w * 0.06); go("rgba(84,58,30,.75)", w * 0.72, 0, [w * 0.3, w * 0.75]); go("rgba(255,236,200,.5)", w * 0.22, -w * 0.2, [w * 0.55, w * 0.5]); c.restore(); };
// 印泥吃纸不匀：在印好的字上抠掉纸面凹下去的地方
const fxInkGap = (g, x, y, w, h, a = 1) => { const i = fxTex("皱"), j = fxTex("细"); if (!i) return; const v = fxOnce("印泥缺口", 600, 600, (q) => { q.drawImage(i, 0, 0, 600, 600); q.globalAlpha = 0.6; q.drawImage(j, 0, 0, 600, 400); q.drawImage(j, 0, 400, 600, 400); const d = q.getImageData(0, 0, 600, 600); for (let k = 0; k < d.data.length; k += 4) { d.data[k + 3] = Math.min(235, Math.max(0, (122 - d.data[k]) * 13)); } q.putImageData(d, 0, 0); }); g.save(); g.globalCompositeOperation = "destination-out"; g.globalAlpha = a; g.translate(x, y); g.fillStyle = g.createPattern(v, "repeat"); g.fillRect(0, 0, w, h); g.restore(); };

// 同一个颜色变暗（k < 1）或变亮（k > 1）
const fxHue = (h, k) => "#" + [1, 3, 5].map((i) => { const v = parseInt(h.slice(i, i + 2), 16); return Math.round(k <= 1 ? v * k : v + (255 - v) * Math.min(1, k - 1)).toString(16).padStart(2, "0"); }).join("");
const fxMade = {}, fxOnce = (k, w, h, draw) => { if (!fxMade[k]) { const v = (fxMade[k] = Object.assign(document.createElement("canvas"), { width: w, height: h })); fxFaceOff++; try { draw(v.getContext("2d")); } finally { fxFaceOff--; } } return fxMade[k]; };
// 颗粒：很细的胶片噪点，盖在最上面，几层东西就像同一台机器拍的
// 滤镜：颗粒、四角压暗、整屏暖光。默认 0，画面干净（用户 2026-12-31：“为何这四个案例都有滤镜”）；要做旧才写 FX_FILM.量 = 1
const FX_FILM = { 量: 0 };
const fxGrain = (c, a = 0.5) => { a *= FX_FILM.量; if (a <= 0) return; const v = fxOnce("grain", 480, 270, (g) => { const d = g.createImageData(480, 270); for (let i = 0; i < d.data.length; i += 4) { d.data[i] = d.data[i + 1] = d.data[i + 2] = fxR(i) > 0.5 ? 255 : 0; d.data[i + 3] = fxR(i + 1) * 15; } g.putImageData(d, 0, 0); }); c.save(); c.globalAlpha *= a; c.drawImage(v, 0, 0, W, H); c.restore(); };
// 一束从左上来的光：全片所有底图、卡片、影子都认这个方向
const fxKey = (c, a = 1) => { const g = PG(), q = c.createRadialGradient(W * 0.28, -H * 0.12, 60, W * 0.28, -H * 0.12, W * 0.95); q.addColorStop(0, g.light ? `rgba(255,255,255,${0.25 * a})` : palA(g.fg, 0.05 * a)); q.addColorStop(1, palA(g.light ? "#FFFFFF" : g.fg, 0)); c.fillStyle = q; c.fillRect(0, 0, W, H); if (!FX_FILM.量) return; const v = c.createRadialGradient(W * 0.45, H * 0.45, H * 0.5, W * 0.5, H * 0.5, W * 0.68); v.addColorStop(0, "rgba(0,0,0,0)"); v.addColorStop(1, `rgba(0,0,0,${(g.light ? 0.1 : 0.42) * a * FX_FILM.量})`); c.fillStyle = v; c.fillRect(0, 0, W, H); };
const fxSoft = (i, n = 160) => { const v = fxSoft.v || (fxSoft.v = document.createElement("canvas")); v.width = n; v.height = Math.round((n * 9) / 16); const g = v.getContext("2d"); g.filter = `blur(${n / 40}px)`; const [iw, ih] = fxSize(i), s = Math.max((v.width * 1.12) / iw, (v.height * 1.12) / ih); g.drawImage(i, (v.width - iw * s) / 2, (v.height - ih * s) / 2, iw * s, ih * s); return v; };
const FX_SERIF = 'NotoSerif, "Songti SC", "SimSun", serif';
Object.assign(FX.bg, {
  虚焦年份: (c, t, o = {}) => { fxFill(c); fxKey(c); const g = PG(), s = /^\d/.test(o.word || "") ? o.word : "2027", v = fxOnce("yr" + s + g.fg, 1920, 900, (q) => { q.filter = "blur(15px)"; q.fillStyle = g.fg; q.textAlign = "center"; q.textBaseline = "middle"; q.font = `italic 700 ${Math.min(780, 2300 / Math.max(1, s.length) * 1.25)}px ${FX_SERIF}`; q.fillText(s, 960, 440); }); c.save(); c.globalAlpha = g.light ? 0.13 : 0.2; c.drawImage(v, 0, 150 - 26 * Math.sin(t * 0.22)); c.restore(); fxGrain(c); },
  原文压底: (c, t, o = {}) => { fxFill(c); fxKey(c, 0.7); const g = PG(), s = o.text || "这里放你引用的原文，字不用看清，只要让人知道后面确实有一整篇材料。讲到哪一句，再把那一句单独提到前面来，变亮、放大，其他的继续留在后面。", n = 40, L = []; for (let i = 0; i < 16; i++) { const k = (i * 27) % s.length, r = (s + s + s).slice(k, k + (i % 5 === 4 ? 14 : n)); L.push(r); } const lh = 78, off = (t * 15) % (lh * 5); c.save(); c.font = `38px ${huaOf(s, 38)}`; c.textBaseline = "middle"; c.fillStyle = palA(g.fg, 0.2); for (let i = -1; i < 20; i++) { const y = i * lh - off + 60, j = ((i + 1) % 5 + 5) % 5; c.fillText(L[j], 250, y); } c.fillStyle = palA(g.ac, 0.55); c.fillRect(200, 0, 4, H); const q = c.createLinearGradient(0, 0, 0, H); [[0, 0.95], [0.28, 0], [0.72, 0], [1, 0.95]].forEach(([p, a]) => q.addColorStop(p, palA(g.bg, a))); c.fillStyle = q; c.fillRect(0, 0, W, H); c.restore(); fxGrain(c); },
  实拍染色: (c, t, o = {}) => { fxFill(c); const g = PG(), z = 1.06 + 0.02 * Math.sin(t * 0.2); c.save(); c.filter = "grayscale(1) contrast(1.1)"; fxCover(c, o.img, 0, 0, W, H, z); c.restore(); c.save(); c.globalCompositeOperation = g.light ? "screen" : "multiply"; c.fillStyle = g.light ? palA(g.bg, 0.72) : fxHue(g.ac, 0.9); c.fillRect(0, 0, W, H); c.restore(); const q = c.createLinearGradient(o.side === "right" ? W : 0, 0, o.side === "right" ? 0 : W, 0); q.addColorStop(0, palA(g.bg, 0.94)); q.addColorStop(0.5, palA(g.bg, 0.6)); q.addColorStop(1, palA(g.bg, 0.12)); c.fillStyle = q; c.fillRect(0, 0, W, H); fxGrain(c); },
  展厅巨字: (c, t, o = {}) => { fxFill(c); fxKey(c, 1.2); const g = PG(), s = o.word || "工作流", y0 = H * 0.76, z = Math.min(700, (1980 / fxW(c, s, 100)) * 100), x = W / 2 - 26 * Math.sin(t * 0.25), y = y0 - z * 0.4; fxT(c, s, x, y, z, palA(g.fg, g.light ? 0.08 : 0.13)); const f = c.createLinearGradient(0, y0, 0, H); f.addColorStop(0, fxHue(g.bg, g.light ? 0.9 : 0.62)); f.addColorStop(1, fxHue(g.bg, g.light ? 0.97 : 0.95)); c.fillStyle = f; c.fillRect(0, y0, W, H - y0); c.save(); c.beginPath(); c.rect(0, y0, W, H); c.clip(); c.translate(0, 2 * y0); c.scale(1, -1); fxT(c, s, x, y, z, palA(g.fg, 0.045)); c.restore(); c.fillStyle = palA(g.fg, 0.16); c.fillRect(0, y0, W, 2); fxGrain(c); },
  灯管反光地: (c, t) => { fxFill(c); const g = PG(), y0 = H * 0.76, v = fxOnce("tube" + g.bg + g.ac, 960, 410, (q) => { const L = []; [[150, 1], [205, 0.7], [260, 0.45]].forEach(([d, a]) => [-1, 1].forEach((m) => L.push([480 + m * d * 0.35, -30, 480 + m * (d + 170), 392, a]))); q.lineCap = "round"; L.forEach(([a, b, x, y, k]) => { for (const [w, al, bl] of [[26, 0.35, 16], [9, 0.9, 3], [4, 1, 0]]) { q.filter = bl ? `blur(${bl}px)` : "none"; q.globalAlpha = al * k; q.strokeStyle = bl ? g.ac : fxHue(g.ac, g.light ? 1 : 1.7); q.lineWidth = w; q.beginPath(); q.moveTo(a, b); q.lineTo(x, y); q.stroke(); } }); }), a = 0.86 + 0.08 * Math.sin(t * 0.9); c.save(); c.globalAlpha = a * (g.light ? 0.6 : 0.9); c.drawImage(v, 0, 0, W, y0); const f = c.createLinearGradient(0, y0, 0, H); f.addColorStop(0, fxHue(g.bg, g.light ? 0.94 : 0.7)); f.addColorStop(1, g.bg); c.globalAlpha = 1; c.fillStyle = f; c.fillRect(0, y0, W, H - y0); c.beginPath(); c.rect(0, y0, W, H); c.clip(); for (let i = 0; i < 26; i++) { const h = 10, y = y0 + i * h; c.globalAlpha = a * 0.42 * (1 - i / 26); c.drawImage(v, 0, Math.max(0, 405 - i * 7 - 7), 960, 7, 5 * Math.sin(i * 1.7 + t * 1.3) * (1 + i * 0.12), y, W, h + 1); } c.restore(); fxGrain(c); },
  弧线航迹: (c, t, o = {}) => { fxFill(c); fxKey(c); const g = PG(); c.save(); c.lineWidth = 2.5; for (let i = 0; i < 24; i++) { c.strokeStyle = palA(g.ac, 0.5 - i * 0.016); c.beginPath(); c.ellipse(W * 0.42, H * 1.02, 560 + i * 46, 210 + i * 23 + 7 * Math.sin(t * 0.5 + i * 0.35), -0.05, 0, 7); c.stroke(); } const P = (u) => [120 + u * 1700, 330 - 170 * Math.sin(u * 3.1) + 120 * Math.sin(u * 7.2)], k = 0.35 + 0.55 * (0.5 - 0.5 * Math.cos(t * 0.26)); c.strokeStyle = palA(g.fg, 0.4); c.setLineDash([12, 14]); c.lineWidth = 3; c.beginPath(); for (let u = 0; u <= k; u += 0.01) c.lineTo(...P(u)); c.stroke(); const [x, y] = P(k), [x1, y1] = P(k - 0.01); c.translate(x, y); c.rotate(Math.atan2(y - y1, x - x1)); c.setLineDash([]); c.fillStyle = g.ac; c.beginPath(); c.moveTo(44, 0); c.lineTo(-30, -26); c.lineTo(-14, 0); c.fill(); c.fillStyle = fxHue(g.ac, 0.6); c.beginPath(); c.moveTo(44, 0); c.lineTo(-30, 26); c.lineTo(-14, 0); c.fill(); c.restore(); fxGrain(c, 0.35); },
  方格色圆: (c, t, o = {}) => { fxFill(c); fxKey(c, 0.8); const g = PG(), x0 = 300, y0 = 90, n = 22, m = 13, s = 60; c.strokeStyle = palA(g.fg, 0.2); c.lineWidth = 2; c.beginPath(); for (let i = 0; i <= n; i++) { c.moveTo(x0 + i * s, y0); c.lineTo(x0 + i * s, y0 + m * s); } for (let j = 0; j <= m; j++) { c.moveTo(x0, y0 + j * s); c.lineTo(x0 + n * s, y0 + j * s); } c.stroke(); const r = 270 + 6 * Math.sin(t * 0.7), x = o.x ?? 760, y = o.y ?? 480; c.fillStyle = "rgba(0,0,0,.14)"; c.beginPath(); c.arc(x + 12, y + 14, r, 0, 7); c.fill(); c.fillStyle = o.col || g.ac; c.beginPath(); c.arc(x, y, r, 0, 7); c.fill(); fxGrain(c); },
  灰带取景: (c, t, o = {}) => { fxFill(c); fxKey(c, 0.5); const g = PG(), s = o.word || "工作流", z = Math.min(420, (1500 / fxW(c, s, 100)) * 100); c.fillStyle = palA(g.fg, 0.07); c.fillRect(70, 230, W - 140, 560); c.save(); c.font = `${z}px ${HUA}`; c.textAlign = "center"; c.textBaseline = "middle"; c.lineWidth = 3; c.strokeStyle = palA(g.fg, 0.22); c.strokeText(s, W / 2 + 22 * Math.sin(t * 0.25), 510); c.restore(); c.strokeStyle = palA(g.fg, 0.5); c.lineWidth = 3; const m = 44, L = 46; [[m, m, 1, 1], [W - m, m, -1, 1], [m, H - m, 1, -1], [W - m, H - m, -1, -1]].forEach(([x, y, a, b]) => { c.beginPath(); c.moveTo(x + a * L, y); c.lineTo(x, y); c.lineTo(x, y + b * L); c.stroke(); }); c.fillStyle = palA(g.fg, 0.4); for (let i = 0; i < 61; i++) c.fillRect(460 + i * 16.6, 832, 2, i % 10 ? 12 : 26); c.fillStyle = g.ac; c.fillRect(460 + 996 * (0.5 + 0.42 * Math.sin(t * 0.3)), 824, 5, 42); },
  旧纸拼贴: (c, t, o = {}) => { fxFill(c); fxKey(c, 0.8); const g = PG(), s = 7 * Math.sin(t * 0.35); c.strokeStyle = palA(g.fg, 0.1); c.lineWidth = 2; for (let j = 0; j < 9; j++) { c.beginPath(); for (let x = -20; x <= W + 20; x += 40) c.lineTo(x, j * 135 + 60 + 55 * Math.sin(x * 0.0034 + j * 1.1) + 26 * Math.sin(x * 0.009 + j)); c.stroke(); } [[0.34, 0], [0.67, 0], [0, 0.5]].forEach(([x, y]) => { const q = x ? c.createLinearGradient(W * x - 40, 0, W * x + 40, 0) : c.createLinearGradient(0, H * y - 40, 0, H * y + 40); q.addColorStop(0, "rgba(0,0,0,0)"); q.addColorStop(0.49, "rgba(0,0,0,.13)"); q.addColorStop(0.51, `rgba(255,255,255,${g.light ? 0.7 : 0.09})`); q.addColorStop(1, "rgba(255,255,255,0)"); c.fillStyle = q; c.fillRect(0, 0, W, H); }); const bk = (x, y, w, h, f) => { c.fillStyle = "rgba(0,0,0,.18)"; c.fillRect(x + 9, y + 11, w, h); c.fillStyle = f; c.fillRect(x, y, w, h); }; bk(170 + s, 110, 430, 430, g.ac); bk(W - 560 - s, 560, 330, 270, g.ac); c.fillStyle = g.light ? "#1B1A19" : fxHue(g.bg, 0.45); c.beginPath(); c.arc(760, 830 + s, 190, 0, 7); c.fill(); c.strokeStyle = palA(g.fg, 0.75); c.lineWidth = 3; c.beginPath(); c.moveTo(1230, 70); c.lineTo(1230, 960); c.moveTo(240, 800); c.lineTo(1720, 800); c.stroke(); fxGrain(c, 0.9); },
  锋面对切: (c, t, o = {}) => { fxFill(c); fxKey(c, 0.8); const g = PG(), x = W * 0.5, y = H * 0.5, a = -0.42 + 0.05 * Math.sin(t * 0.28), R = 1500, w = (b, f) => { c.fillStyle = f; c.beginPath(); c.moveTo(x, y); c.lineTo(x + R * Math.cos(b - 0.46), y + R * Math.sin(b - 0.46)); c.lineTo(x + R * Math.cos(b + 0.46), y + R * Math.sin(b + 0.46)); c.fill(); }; w(a - 0.35, palA(g.fg, 0.92)); w(a - 0.35 + Math.PI, palA(g.fg, 0.92)); c.strokeStyle = palA(g.ac, 0.9); c.lineWidth = 3; [a + 0.42, a + 1.62].forEach((b) => { c.beginPath(); c.moveTo(x - R * Math.cos(b), y - R * Math.sin(b)); c.lineTo(x + R * Math.cos(b), y + R * Math.sin(b)); c.stroke(); }); fxGrain(c, 0.8); },
  同图虚化: (c, t, o = {}) => { fxFill(c); const g = PG(); if (o.img && fxSize(o.img)[0]) { const v = fxSoft(o.img), z = 1.12 + 0.03 * Math.sin(t * 0.2); c.imageSmoothingQuality = "high"; c.drawImage(v, (W - W * z) / 2 + 24 * Math.sin(t * 0.17), (H - H * z) / 2, W * z, H * z); } c.fillStyle = palA(g.bg, g.light ? 0.6 : 0.5); c.fillRect(0, 0, W, H); fxKey(c, 0.8); fxGrain(c, 0.7); },
  图墙慢移: (c, t, o = {}) => { fxFill(c); const g = PG(), I = (o.imgs || [o.img]).filter((i) => i && fxSize(i)[0]), w = 430, h = 242, gp = 22; c.save(); c.translate(W / 2, H / 2); c.rotate(-0.13); c.translate(-W / 2, -H / 2); for (let j = -1; j < 5; j++) { const d = ((t * 22 * (j % 2 ? 1 : -1)) % (w + gp)) + (j % 2 ? -200 : 0); for (let i = -2; i < 7; i++) { const x = i * (w + gp) + d - 60, y = j * (h + gp) - 20; c.fillStyle = g.card; c.fillRect(x, y, w, h); if (I.length) fxCover(c, I[(((i + 2 - Math.floor((t * 22 * (j % 2 ? 1 : -1)) / (w + gp))) * 2 + (j + 1) * 3) % I.length + I.length) % I.length], x, y, w, h); } } c.restore(); c.fillStyle = palA(g.bg, (g.light ? 0.7 : 0.66) * (1 - 0.8 * (o.clear || 0))); c.fillRect(0, 0, W, H); fxKey(c); fxGrain(c); },
  放射速度线: (c, t, o = {}) => { fxFill(c); const g = PG(), n = 120, f = Math.floor(t * 9), x = o.x ?? W / 2, y = o.y ?? H * 0.46; c.save(); for (let i = 0; i < n; i++) { const a = (i / n) * 6.283 + fxR(i) * 0.06, r0 = 400 + 380 * fxR(i * 3 + f * 17), w = 0.008 + 0.022 * fxR(i + 40); c.fillStyle = palA(i % 6 ? g.fg : g.ac, 0.1 + 0.25 * fxR(i + 7)); c.beginPath(); c.moveTo(x + r0 * Math.cos(a) * 1.35, y + r0 * Math.sin(a)); c.lineTo(x + 1700 * Math.cos(a - w), y + 1700 * Math.sin(a - w)); c.lineTo(x + 1700 * Math.cos(a + w), y + 1700 * Math.sin(a + w)); c.fill(); } c.restore(); fxGrain(c, 0.6); },
  题材地平: (c, t, o = {}) => { fxFill(c); fxKey(c); const g = PG(); [[0.2, 90, 0.72, 34], [0.34, 62, 0.86, 46], [0.6, 44, 1.05, 60]].forEach(([a, step, s, n], k) => { const col = palA(k === 2 ? g.ac : g.mu, a); for (let i = 0; i < n; i++) { const x = (i + 0.5 * (k % 2)) * step + fxR(i + k * 50) * 26 - 40; if (x > W + 60) break; c.save(); c.translate(x, H + 14); c.rotate(0.05 * Math.sin(t * 0.8 + i * 0.5 + k) + 0.05); c.scale(s, s * (0.8 + 0.4 * fxR(i + k * 90))); c.fillStyle = c.strokeStyle = col; if (o.icon) o.icon(c, i, k); else { c.lineWidth = 4; c.beginPath(); c.moveTo(0, 0); c.quadraticCurveTo(4, -130, 14, -230); c.stroke(); for (let j = 0; j < 7; j++) [-1, 1].forEach((m) => { c.beginPath(); c.ellipse(13 + m * 9, -170 - j * 15, 5, 11, m * 0.5, 0, 7); c.fill(); }); } c.restore(); } }); fxGrain(c, 0.7); },
});

// 串场：一个点从 (x, y) 出发，中间演一段，最后在 (x2, y2) 收回成一个点，给下一镜接着用（规则 6.1 第 3 条）。
//   fxLink(名字, c, t, 开始秒, {x, y, x2, y2, r, T, col, words, draw})   words 是跟着点出现的词；draw(c, x, y, r) 可把点换成 logo
const FX_LINK_T = { 一点散开: 3.2, 图形变身: 3.6, 沿线带字: 2.8 };
const fxLink = (n, c, t, t0, o = {}) => {
  if (t < t0) return;
  const q = { x: W / 2, y: H / 2, x2: o.x ?? W / 2, y2: o.y ?? H / 2, r: 34, T: FX_LINK_T[n], words: [], ...o }; q.col = q.col || PG().ac; q.dot = (c, x, y, r) => (o.draw ? o.draw(c, x, y, r) : fxDot(c, x, y, r, q.col));
  c.save(); t - t0 >= q.T ? q.dot(c, q.x2, q.y2, q.r) : FX.link[n](c, q, clamp((t - t0) / q.T)); c.restore();
};
FX.link = {
  // 交错：一个点排开成一行，波浪从左走到右，走到哪哪个词亮；再收回一个点
  一点散开: (c, o, k) => {
    const n = Math.max(o.words.length, 2), has = o.words.length, gap = Math.min(300, 1500 / n), cx = lerp(o.x, W / 2, ease.io(clamp(k / 0.2))), cy = o.y, open = ease.flow(clamp((k - 0.04) / 0.24)), shut = ease.flow(clamp((k - 0.76) / 0.24)), g = PG(), m = 5;
    for (let i = (n - 1) * m; i >= 0; i--) { const u = i / m - (n - 1) / 2, big = i % m === 0, wave = Math.exp(-(((i / m - lerp(-1.2, n + 0.2, clamp((k - 0.26) / 0.44))) / 0.55) ** 2)), x = lerp(cx + u * gap * open, o.x2, shut), y = lerp(cy - 70 * wave, o.y2, shut), r = lerp(o.r, (big ? 15 : 5) + (big ? 16 : 6) * wave, open - shut); big && open - shut < 0.02 ? o.dot(c, x, y, o.r) : fxDot(c, x, y, r, big ? o.col : g.mu); if (big && has) fxA(c, clamp((k - 0.26) / 0.44 * (n + 1.4) - i / m - 0.7) * (1 - shut * 3), (c) => fxT(c, o.words[i / m], x, cy + 92, Math.min(54, (gap * 0.86) / o.words[i / m].length), g.fg)); }
  },
  // 形变：点长大，依次变成几个图形，每变一次旁边换一个词，最后缩回点
  图形变身: (c, o, k) => {
    const S = [() => 1, (a) => 1.02 / (Math.abs(Math.cos(a + 0.785)) ** 3.4 + Math.abs(Math.sin(a + 0.785)) ** 3.4) ** (1 / 3.4), (a) => 0.8 + 0.34 * Math.cos(5 * a), (a) => 1 + 0.13 * Math.cos(10 * a), (a) => 0.9 + 0.17 * Math.cos(3 * a)], n = Math.max(1, Math.min(4, o.words.length || 3)), g = PG();
    const grow = ease.outBack(clamp(k / 0.14)), shut = ease.flow(clamp((k - 0.86) / 0.14)), p = clamp((k - 0.04) / 0.8) * n, i = Math.min(n - 1, Math.floor(p)), f = p - i, e = ease.outBack(clamp(f / 0.34)), R = lerp(lerp(o.r, 190, grow), o.r, shut), x = lerp(lerp(o.x, W / 2 - (o.words.length ? 280 : 0), ease.flow(clamp(k / 0.16))), o.x2, shut), y = lerp(lerp(o.y, H / 2, ease.flow(clamp(k / 0.16))), o.y2, shut);
    const from = S[i], to = S[i + 1], rot = (i + e) * 0.63 * (1 - shut), path = (f, r) => { c.beginPath(); for (let j = 0; j <= 180; j++) { const a = (j / 180) * 6.2832, q = r * f(a); c.lineTo(x + Math.cos(a + rot) * q, y + Math.sin(a + rot) * q); } c.closePath(); };
    fxA(c, (1 - clamp(f / 0.4)) * 0.7 * (i ? 1 : 0), (c) => { path(from, R * (1 + 0.35 * clamp(f / 0.4))); c.strokeStyle = o.col; c.lineWidth = 3; c.stroke(); });
    path((a) => lerp(lerp(from(a), to(a), e), 1, shut), R); c.fillStyle = o.col; c.fill();
    if (o.words[i]) fxClip(c, x + 260, H / 2 - 110, W, 220, (c) => { const q = ease.outExpo(clamp((f - 0.06) / 0.35)); fxA(c, 1 - shut * 4, (c) => { if (i) fxT(c, o.words[i - 1], x + 270, H / 2 - 220 * q, 150, g.fg, "left"); fxT(c, o.words[i], x + 270, H / 2 + 220 * (1 - q), 150, g.fg, "left"); }); });
  },
  // 路径动画：线先画出来，点沿线跑，一句话跟在点后面顺着弯走；到头后线收进点里。o.bend 弯的幅度
  沿线带字: (c, o, k) => {
    const dx = o.x2 - o.x, dy = o.y2 - o.y, len = Math.hypot(dx, dy) || 1, nx = -dy / len, ny = dx / len, bend = o.bend ?? 190, N = 160, P = [];
    for (let i = 0; i <= N; i++) { const u = i / N, q = -bend * Math.sin(u * 6.2832) * Math.sin(u * Math.PI) ** 0.5; P.push([o.x + dx * u + nx * q, o.y + dy * u + ny * q]); }
    const D = [0]; for (let i = 1; i <= N; i++) D.push(D[i - 1] + Math.hypot(P[i][0] - P[i - 1][0], P[i][1] - P[i - 1][1]));
    const at = (s) => { s = clamp(s, 0, D[N]); let i = 1; while (i < N && D[i] < s) i++; const f = (s - D[i - 1]) / (D[i] - D[i - 1] || 1), a = P[i - 1], b = P[i]; return [lerp(a[0], b[0], f), lerp(a[1], b[1], f), Math.atan2(b[1] - a[1], b[0] - a[0])]; };
    const draw = ease.io(clamp(k / 0.3)) * D[N], run = ease.io(clamp((k - 0.08) / 0.77)) * D[N], tail = ease.io(clamp((k - 0.72) / 0.28)) * D[N], g = PG();
    c.strokeStyle = palA(o.col, 0.8); c.lineWidth = 5; c.lineCap = "round"; if (Math.max(draw, run) > tail + 1) { c.beginPath(); for (let s = tail; s < Math.max(draw, run); s += 12) { const p = at(s); c.lineTo(p[0], p[1]); } const p = at(Math.max(draw, run)); c.lineTo(p[0], p[1]); c.stroke(); }
    const s = o.words.join("  "), z = o.size || 58; let q = run - o.r - 24; if (s) for (const h of [...s].reverse()) { const w = fxW(c, h, z), p = at(q - w / 2); if (q - w > 0) fxA(c, Math.min(1, (q - w) / 60, (1 - k) / 0.12), (c) => { c.translate(p[0], p[1]); c.rotate(p[2]); fxT(c, h, 0, -z * 0.78, z, g.fg); }); q -= w + z * 0.2; }
    const p = at(run); o.dot(c, p[0], p[1], o.r);
  },
};

// 按几个点描一块多边形
const lkPoly = (c, P, col) => { c.beginPath(); P.forEach((p) => c.lineTo(p[0], p[1])); c.closePath(); if (col) { c.fillStyle = col; c.fill(); } };

// ---------- 用户 2026-12-30 点名加的两个（想法来自 github.com/Leonxlnx/cinetic，MIT；画法是自己重写的）----------
Object.assign(FX.cut, {
  // 印刷网点一路铺过去换成下一镜。画面中间一条（放字的地方）边缘是整齐的，字不会被点打碎；keep 传 [上, 下] 改这一条的位置，传 null 就全是网点；dir -1 从右往左
  网点推进: (c, k, A, B, o) => {
    A(c); const q = 44, S = 430, lead = 120, [y0, y1] = o.keep === null ? [-9e3, -9e3] : o.keep || [H * 0.36, H * 0.64], F = lerp(-lead - 60, W + S + 60, ease.io(k)), X = (x) => (o.dir === -1 ? W - x : x);
    const m = (y) => 1 - ease.io(clamp((y < y0 ? y0 - y : y > y1 ? y - y1 : 0) / 330)), wave = (y) => 34 * Math.sin(y * 0.0062 + 0.6);
    const shape = (ahead) => { const P = new Path2D(), far = S + ahead, top = (y) => F + ahead * (1 - m(y)) + wave(y), edge = (y) => top(y) - far * (1 - m(y)); P.moveTo(X(-200), -20); for (let y = -20; y <= H + 20; y += 20) P.lineTo(X(edge(y)), y); P.lineTo(X(-200), H + 20); P.closePath();
      for (let j = 0; j * q * 0.5 < H + q; j++) { const y = j * q * 0.5, v = 1 - m(y); if (v < 0.02) continue; for (let x = j % 2 ? q / 2 : 0; x < W + q; x += q) { const u = (top(y) - x) / (far * v); if (u <= 0 || u >= 1.12) continue; const r = q * 0.52 * Math.sqrt(Math.min(1, u)) * Math.min(1, v * 3); P.moveTo(X(x) + r, y); P.arc(X(x), y, r, 0, 2 * Math.PI, o.dir === -1); } } return P; };
    fxA(c, Math.min(1, (1 - k) * 8), (c) => { c.fillStyle = PG().ac; c.fill(shape(lead)); }); const L = fxL(1, (g) => { B(g); g.globalCompositeOperation = "destination-in"; g.fillStyle = "#000"; g.fill(shape(0)); }); c.drawImage(L, 0, 0);
  },
});
Object.assign(FX.text, {
  // 一句话先读完，从中间让开露出画面，画面再放大成全屏、把字推出去。写法：前半句|后半句，竖线处开窗；不写竖线就在标点或正中间分
  // draw(c) 画整屏的画面；不传就在底上开个洞，直接露出下面那一层。at 开窗的时刻，hold 开窗后停多久；cover: false 不铺底色
  句中开窗: (c, s, o, t) => {
    const g = PG(), at = o.at ?? 1.1, open = 0.5, hold = o.hold ?? 0.8, grow = 0.9, e = ease.outExpo(clamp((t - at) / open)), u = ease.io(clamp((t - at - open - hold) / grow)); if (u >= 1) return void (o.draw && o.draw(c));
    let [a, b] = s.split("|"); if (b === undefined) { const n = s.length / 2, cut = [...s].map((q, i) => (/[，。、：！？,:!? ]/.test(q) ? i + 1 : 0)).filter((i) => i && i < s.length).sort((x, y) => Math.abs(x - n) - Math.abs(y - n))[0] || Math.ceil(n); a = s.slice(0, cut); b = s.slice(cut); } a = a.trim(); b = b.trim();
    const w0 = fxW(c, a, 100) / 100, w1 = fxW(c, b, 100) / 100, R = 1.4 * 16 / 9, size = Math.min(o.size, (W - 160) / (w0 + w1 + R + 0.5)), hh = size * 1.4, ww = hh * 16 / 9, gap = size * 0.25 * e, wa = w0 * size, wb = w1 * size, x0 = clamp(o.x - (wa + wb + ww + size * 0.5) / 2, 80, Math.max(80, W - 80 - (wa + wb + ww + size * 0.5))), xs = lerp(clamp(o.x - (wa + wb) / 2, 80, Math.max(80, W - 80 - wa - wb)), x0, e), z = (Math.pow(W / ww, u) - 1) / (W / ww - 1);      // 按倍数放大，推近的速度才均匀
    const v = ww * e, r = [lerp(xs + wa + gap, 0, z), lerp(o.y - hh / 2, 0, z), lerp(v, W, z), lerp(hh, H, z)], rad = Math.min(18 * (1 - z), r[2] / 2);
    fxA(c, t * 5, (c) => { if (o.cover !== false) { c.fillStyle = palPlate(c, g); c.beginPath(); c.rect(0, 0, W, H); if (r[2] > 0.5) c.roundRect(...r, rad); c.fill("evenodd"); } });
    if (o.draw && r[2] > 0.5) fxClip(c, ...r, (c) => { const k = Math.max(r[2] / W, r[3] / H); c.translate(r[0] + r[2] / 2, r[1] + r[3] / 2); c.scale(k, k); c.translate(-W / 2, -H / 2); o.draw(c); }, rad);
    const y = o.y + 26 * (1 - ease.outExpo(clamp(t / 0.5))); fxA(c, t * 6, (c) => { fxT(c, a, r[0] - gap - size * 0.6 * z, y, size, o.col || g.fg, "right"); fxT(c, b, r[0] + r[2] + gap + size * 0.6 * z, y, size, o.col || g.fg, "left"); });
  },
});

// ---------- 2026-12-30 学自差评君、小Lin说（445 段逐段看过，只学动作逻辑，画法重写；对照见 06 文件夹的 00_逐条拆解.md）----------
Object.assign(FX.in, {
  // 先贴脸鼓着，缩回原位时慢慢放平，像老电视屏幕。o.bulge 鼓多少，o.keep 最后留多少弧度（要读字的填 0）
  鼓面弹平: (c, b, k, d, o) => {
    const e = ease.outExpo(k), q = lerp(o.bulge ?? 0.16, o.keep ?? 0, ease.outCubic(k)), z = lerp(1.9, 1, e); if (q < 0.002) return fxAt(c, b.x + b.w / 2, b.y + b.h / 2, d, z);
    const n = 96, L = fxL(0, d), M = fxL(1, (g) => { for (let i = 0; i < n; i++) { const u = (i + 0.5) / n * 2 - 1, h = b.h * (1 - q * u * u), w = b.w / n; g.drawImage(L, b.x + i * w, b.y, w, b.h, b.x + i * w, b.y + (b.h - h) / 2, w + 0.8, h); } });
    const N = fxL(2, (c) => { for (let i = 0; i < n; i++) { const u = (i + 0.5) / n * 2 - 1, w = b.w * (1 - q * 0.6 * u * u), h = b.h / n; c.drawImage(M, b.x, b.y + i * h, b.w, h, b.x + (b.w - w) / 2, b.y + i * h, w, h + 0.8); } });
    fxA(c, k * 10, (c) => fxAt(c, b.x + b.w / 2, b.y + b.h / 2, (c) => c.drawImage(N, 0, 0), z));
  },
  // 牛皮纸夹子、一页文件、一张图、正文一张接一张从左边甩进来，正文最后转正。后面露出来的都是真内容；纸和夹子的颜色不跟配色走
  文件夹抽出: (c, b, k, d, o = {}) => {
    for (let i = 0; i < 4; i++) { const e = fxS(k, i, 0.12, 0.64); if (e <= 0) continue; const p = 1 - e, m = [0.19, 0.16, 0.085, 0][i]; fxAt(c, b.x + b.w / 2, b.y + b.h / 2, (c) => { c.translate(m * b.w - (b.x + b.w + 160) * p, -m * 0.75 * b.h); c.shadowColor = "rgba(0,0,0,.35)"; c.shadowBlur = 30 * Math.min(1, e * 2); if (!i) fxKeep(c, "文件夹", { x: b.x - 16, y: b.y - 18, w: b.w + 76, h: b.h + 36 }, (g) => fxCut2(g, { x: b.x - 16, y: b.y - 18, w: b.w + 76, h: b.h + 36 }, (c) => { const x = b.x - 16, y = b.y - 18, r = x + b.w + 32, d = y + b.h + 36, a = b.y + b.h * 0.1, e = a + b.h * 0.2; c.moveTo(x + 12, y); c.arcTo(r, y, r, a, 12); c.lineTo(r, a); c.arcTo(r + 44, a, r + 44, e, 10); c.arcTo(r + 44, e, r, e, 10); c.lineTo(r, e); c.arcTo(r, d, x, d, 12); c.arcTo(x, d, x, y, 12); c.arcTo(x, y, r, y, 12); c.closePath(); }, "#C09A66", { 料: "牛皮", 细: 0.6, 皱: 0.22, 厚: 3 })); else if (i < 3) fxSheet(c, b, i, o, i === 1); else { fxPaper(c, b.x, b.y, b.w, b.h, "#F4F2EC", { seed: 5 }); c.shadowColor = "transparent"; d(c); } }, 1, 1, [6, 5, 2.8, 0][i] - 7 * p); }
  },
});
Object.assign(FX.text, {
  // 外文原句先读到，荧光条从左往右刷过去，刷到哪译文就换到哪。写法：原文|译文。o.at 开始刷的秒数，默认 0.7
  译文盖行: (c, s, o, t) => {
    const g = PG(), [a, b = ""] = s.split("|"), z = Math.min(o.size, (W - 240) / Math.max(fxW(c, a, 1000), fxW(c, b, 1000)) * 1000), wb = fxW(c, b, z), w = Math.max(fxW(c, a, z), wb) + 36, at = o.at ?? 0.7, du = clamp([...b].length * 0.09, 0.6, 1.6), e = ease.io(clamp((t - at) / du)), r = ease.io(clamp((t - at - du) / 0.35));   // 译文比原文短：刷满后荧光条收短，回到正中
    const l = lerp(o.x - w / 2, o.x - wb / 2 - 18, r), ww = lerp(w, wb + 36, r) * e, y = o.y - z * 0.66, h = z * 1.32;
    if (e < 1) fxA(c, t * 4, (c) => fxClip(c, l + ww, o.y - z, W, z * 2, (c) => fxT(c, a, o.x, o.y, z, o.col || g.fg)));
    if (e > 0) fxPapOr(c, [l, y, ww, h], z * 0.14, (c) => { c.fillStyle = g.pop; c.fillRect(l, y, ww, h); fxT(c, b, l + 18, o.y + z * 0.03, z, onCol(g.pop), "left"); }, fxPapNow && ((c) => { fxPapSheet(c, { x: l, y, w: wb + 36, h }, z, fxPapNow); fxT(c, b, l + 18, o.y + z * 0.03, z, "#1D1A18", "left"); }));
  },
  // 0.13 秒砸到位，印完抖两下就停。印泥永远是红的，不跟配色走。o.at 落下的秒数；底下的画面变灰由镜头自己做
  盖章: (c, s, o, t) => {
    const at = o.at ?? 0.25, q = t - at; if (q < 0) return; const k = clamp(q / 0.13), z = lerp(2.3, 1, k * k), sh = q > 0.13 ? Math.exp(-(q - 0.13) * 16) * 9 : 0, w = fxW(c, s, o.size), h = o.size * 1.5, pw = w + o.size * 0.7, col = o.col || "#D5202B";
    const mark = (g) => { const X = W / 2, Y = H / 2; g.strokeStyle = g.fillStyle = col; g.lineWidth = o.size * 0.075; g.beginPath(); g.roundRect(X - pw / 2, Y - h / 2, pw, h, 14); g.stroke(); g.lineWidth = o.size * 0.022; g.beginPath(); g.roundRect(X - pw / 2 + o.size * 0.1, Y - h / 2 + o.size * 0.1, pw - o.size * 0.2, h - o.size * 0.2, 8); g.stroke(); fxT(g, s, X, Y + o.size * 0.03, o.size, col); g.globalCompositeOperation = "destination-out"; for (let i = 0; i < 260; i++) { g.globalAlpha = 0.25 + 0.6 * fxR(i + 7); g.beginPath(); g.ellipse(X + (fxR(i) - 0.5) * pw * 1.1, Y + (fxR(i + 400) - 0.5) * h * 1.1, 2 + 9 * fxR(i + 90) ** 3, 1.5 + 5 * fxR(i + 170) ** 2, fxR(i) * 3, 0, 7); g.fill(); } g.globalAlpha = 1; fxInkGap(g, X - pw / 2 - 20, Y - h / 2 - 20, pw + 40, h + 40, 0.85); };
    fxA(c, 0.25 + k, (c) => fxAt(c, o.x, o.y, (c) => { c.translate(o.x - W / 2, o.y - H / 2); fxKeep(c, "章" + s + col, { x: W / 2 - pw / 2, y: H / 2 - h / 2, w: pw, h }, mark); }, z, z, (o.rot ?? -9) + sh * 0.12 * Math.sin(q * 90)));
  },
  // 一个难词先完整读到，再拆成两半一高一低，前半让开变淡，后半刷上底色留下。写法：先放一边的|接着要讲的
  拆词细讲: (c, s, o, t) => {
    const g = PG(), [a, b = ""] = s.split("|"), z = o.size, wa = fxW(c, a, z), wb = fxW(c, b, z), at = o.at ?? 1.1, e = ease.ioExpo(clamp((t - at) / 0.7)), m = ease.flow(clamp((t - at - 0.45) / 0.45)), u = ease.io(clamp((t - at - 0.9) / 0.6)), x = o.x - (wa + wb) / 2, xb = lerp(x + wa, o.x - wb / 2, u), y0 = o.y + 30 * (1 - ease.outExpo(clamp(t / 0.6)));
    fxA(c, Math.min(1, t * 4) * (1 - 0.65 * u), (c) => fxT(c, a, x - 40 * u, y0 + z * (0.42 * e + 0.85 * u), z, u > 0.5 ? g.mu : o.col || g.fg, "left"));
    fxA(c, t * 4, (c) => { const y = y0 - z * 0.42 * e * (1 - 0.6 * u); if (m > 0) { c.fillStyle = g.pop; c.fillRect(xb - 12, y - z * 0.6, (wb + 24) * m, z * 1.2); } fxT(c, b, xb, y, z, o.col || g.fg, "left"); if (m > 0) fxClip(c, xb - 12, y - z, (wb + 24) * m, z * 2, (c) => fxT(c, b, xb, y, z, onCol(g.pop), "left")); });
  },
  // 缩写的几个字母从横排落成竖排，再逐行长出完整的词。写法：Pan|Tilt|Zoom，每段的第一个字母拼成缩写
  缩写展开: (c, s, o, t) => {
    const g = PG(), ws = s.split("|"), n = ws.length, z = Math.min(o.size, 640 / n), lh = z * 1.18, big = Math.min(o.size * 1.25, 1300 / n), hs = ws.map((w) => [...w][0]), ww = hs.map((h) => fxW(c, h, big)), tot = ww.reduce((a, b) => a + b, 0), mx = Math.max(...ws.map((w) => fxW(c, w, z))), at = o.at ?? 0.9, st = o.step ?? 0.45; let x = o.x - tot / 2;
    ws.forEach((w, i) => { const e = ease.ioExpo(clamp((t - at - i * 0.05) / 0.65)), X = lerp(x, o.x - mx / 2, e), Y = lerp(o.y, o.y + (i - (n - 1) / 2) * lh, e), q = clamp((t - at - 0.6 - i * st) / 0.4), rest = [...w].slice(1), k = Math.floor(rest.length * ease.outCubic(q) + 0.001), sz = lerp(big, z, e); x += ww[i];
      fxA(c, t * 5 - i * 0.4, (c) => { const u = fxT(c, hs[i], X, Y, sz, g.ac, "left"); if (k) fxT(c, rest.slice(0, k).join(""), X + u, Y, sz, o.col || g.fg, "left"); if (q > 0 && q < 1) { const v = fxW(c, rest.slice(0, k).join(""), sz); c.fillStyle = g.ac; c.fillRect(X + u + v + 6, Y - sz * 0.42, 7, sz * 0.84); } }); });
  },
});
Object.assign(FX.cloud, {
  // 同一个窗口一个接一个弹出来盖住画面，越来越密。ws 是窗口里的字，不够就循环；o.count 几个，o.step 间隔秒
  窗口叠满: (c, ws, o, t) => {
    const g = PG(), n = o.count ?? 16, st = o.step ?? 0.07, w = o.ww ?? 620, h = w * 0.5, P = [[0, 0], [-0.2, -0.22], [0.22, 0.2], [0.26, -0.26], [-0.27, 0.24], [0.02, -0.3], [-0.05, 0.3], [0.36, -0.02], [-0.37, 0]];
    for (let i = 0; i < n; i++) { const q = (t - (i ? 0.35 + (i - 1) * st : 0)) / 0.12; if (q <= 0) break; const p = P[i % 9], j = Math.floor(i / 9), x = W / 2 + (p[0] + (fxR(i) - 0.5) * 0.06 + j * 0.05) * W - w / 2, y = H / 2 + (p[1] + (fxR(i + 50) - 0.5) * 0.06 - j * 0.07) * H - h / 2, last = i === n - 1 && o.main;
      fxAt(c, x + w / 2, y + h / 2, (c) => { c.shadowColor = "rgba(0,0,0,.4)"; c.shadowBlur = 26; c.shadowOffsetY = 8; c.fillStyle = "#F6F7F9"; c.beginPath(); c.roundRect(x, y, w, h, 14); c.fill(); c.shadowColor = "transparent"; c.fillStyle = "#DDE0E6"; c.beginPath(); c.roundRect(x, y, w, h * 0.17, [14, 14, 0, 0]); c.fill(); ["#F0605A", "#F4BD4F", "#61C554"].forEach((f, a) => { c.fillStyle = f; c.beginPath(); c.arc(x + 28 + a * 26, y + h * 0.085, 8, 0, 7); c.fill(); }); const s = last ? o.main : ws[i % ws.length], z = Math.min(68, (w - 80) / Math.max(1, fxW(c, s, 100)) * 100); fxT(c, s, x + w / 2, y + h * 0.6, z, "#22252B"); }, lerp(0.82, 1, ease.outCubic(clamp(q)))); }
  },
});
// 折线类共用：把 [[名, 值]…] 换成画面坐标；fxLn 画到第 e 段为止并返回笔尖
const fxPt = (d, o, i0 = 1) => { const v = d.map((r) => r[i0]), m = Math.max(...v), a = Math.min(0, ...v); return v.map((q, i) => [o.x + (o.w * i) / (d.length - 1), o.y + o.h - 80 - (o.h - 190) * ((q - a) / (m - a || 1))]); };
const fxOn = (P, e) => { const i = Math.min(P.length - 2, Math.floor(e)), f = clamp(e - i); return [lerp(P[i][0], P[i + 1][0], f), lerp(P[i][1], P[i + 1][1], f)]; };
const fxLn = (c, P, e, col, lw = 9) => { if (e <= 0) return P[0]; const q = fxOn(P, e); c.strokeStyle = col; c.lineWidth = lw; c.lineJoin = c.lineCap = "round"; c.beginPath(); P.forEach((p, i) => { if (!i) c.moveTo(...p); else if (i <= e) c.lineTo(...p); }); c.lineTo(...q); c.stroke(); return q; };
const fxAx = (c, d, o, P) => { const g = PG(); c.fillStyle = palA(g.mu, 0.5); c.fillRect(o.x, o.y + o.h - 80, o.w, 4); d.forEach(([s], i) => fxT(c, s, P[i][0], o.y + o.h - 32, 46, g.mu)); };
Object.assign(FX.data, {
  // 曲线先画好，主角的头像停在起点；念到变化时 0.5 秒冲到终点，身后涂满。o.face(c, x, y, r) 画头像，不传就是圆点；o.at 起跑秒
  头像跑线: (c, d, o, t) => {
    const g = PG(), P = fxPt(d, o), n = P.length - 1, at = o.at ?? 1.5, dur = 0.55, U = (q) => ease.io(clamp((q - at) / dur)), u = U(t) * n, p = fxOn(P, u), r = 62; fxAx(c, d, o, P);
    if (u > 0) { c.fillStyle = palA(g.pop, 0.24); c.beginPath(); c.moveTo(P[0][0], o.y + o.h - 80); P.forEach((q, i) => i <= u && c.lineTo(...q)); c.lineTo(...p); c.lineTo(p[0], o.y + o.h - 80); c.fill(); }
    fxLn(c, P, ease.io(clamp(t / 1)) * n, g.ac);
    const face = o.face || ((c, x, y, r) => { c.fillStyle = g.pop; c.beginPath(); c.arc(x, y, r, 0, 7); c.fill(); }), a = clamp((t - 0.9) * 5); if (a <= 0) return; const sp = Math.hypot(fxOn(P, U(t + 0.02) * n)[0] - p[0], fxOn(P, U(t + 0.02) * n)[1] - p[1]);
    const m = sp > 12 ? 6 : 1; for (let i = m - 1; i >= 0; i--) { const q = fxOn(P, U(t - i * 0.008) * n); fxA(c, a * (i ? 0.16 : m > 1 ? 0.8 : 1), (c) => { face(c, q[0], q[1], r * ease.outBack(a)); c.strokeStyle = "#FFFFFF"; c.lineWidth = 7; c.beginPath(); c.arc(q[0], q[1], r * a, 0, 7); c.stroke(); }); }
    const e = ease.outBack(clamp((t - at - dur) / 0.35)); if (e > 0) { const x = clamp(p[0], o.x + 150, o.x + o.w - 150); fxAt(c, x, p[1] - 130, (c) => fxT(c, String(d[n][1]), x, Math.max(o.y - 10, p[1] - 130), 110, g.fg), e); }
  },
  // 同一张图不动，念到哪段哪段亮：涨、跌各一种颜色，色带沿这段从左长到右。o.seg = [[起, 止, "字"]…] 是第几个点，不传自动按涨跌分；o.step 每段隔几秒
  涨跌染色: (c, d, o, t) => {
    const g = PG(), P = fxPt(d, o), n = P.length - 1, S = o.seg || (() => { const r = []; let a = 0; for (let i = 1; i <= n; i++) if (i === n || Math.sign(d[i + 1][1] - d[i][1]) !== Math.sign(d[i][1] - d[a][1])) { r.push([a, i]); a = i; } return r; })(), st = o.step ?? 0.7; fxAx(c, d, o, P);
    S.forEach(([a, b, s], i) => { const e = ease.flow(clamp((t - 1.1 - i * st) / 0.45)); if (e <= 0) return; const up = d[b][1] >= d[a][1], col = up ? g.pop : g.ac, w = 34, x0 = P[a][0], x1 = P[b][0]; fxClip(c, x0, 0, (x1 - x0) * e, H, (c) => { c.fillStyle = palA(col, 0.36); c.beginPath(); for (let j = a; j <= b; j++) c.lineTo(P[j][0], P[j][1] - w); for (let j = b; j >= a; j--) c.lineTo(P[j][0], P[j][1] + w); c.fill(); }); const v = Math.round((d[b][1] - d[a][1]) * 10) / 10; fxA(c, (e - 0.6) * 3, (c) => { const m = fxOn(P, (a + b) / 2), mx = (x0 + x1) / 2; fxT(c, s || (v > 0 ? "+" : "") + v, mx, Math.max(o.y + 40, Math.min(m[1], ...P.slice(a, b + 1).map((p) => (p[1] + m[1]) / 2)) - 84), 60, g.fg); }); });
    fxLn(c, P, ease.io(clamp(t / 1)) * n, g.fg, 7);
  },
  // 两条线都画完，再给其中一段立一块色带写上原因，没在讲的那条退淡；换到下一条时色带原地换字换色。
  // d = [[横轴字, 甲值, 乙值]…]，o.band = [[起, 止, "原因", 0 甲 / 1 乙]…]，o.names = ["甲", "乙"]
  区间点名: (c, d, o, t) => {
    const g = PG(), v = d.flatMap((r) => [r[1], r[2]]), m = Math.max(...v), Q = [1, 2].map((k) => d.map((r, i) => [o.x + (o.w * i) / (d.length - 1), o.y + o.h - 80 - (o.h - 190) * (r[k] / m)])), B = o.band || [[1, 2, "先降价", 0], [3, 4, "再涨量", 1]], st = o.step ?? 1.5, at = 1.2, col = [g.ac, g.pop], on = [1, 1]; fxAx(c, d, o, Q[0]);
    B.forEach(([a, b, s, w], i) => { const e = ease.outExpo(clamp((t - at - i * st) / 0.4)), x = i < B.length - 1 ? ease.io(clamp((t - at - (i + 1) * st) / 0.3)) : 0, k = e * (1 - x); on[1 - w] -= 0.78 * k; if (k <= 0) return; const x0 = Q[0][a][0], x1 = Q[0][b][0], y = o.y + 20, h = o.h - 100; fxA(c, 1 - x, (c) => { fxClip(c, x0, y + h * (1 - e), x1 - x0, h * e, (c) => { c.fillStyle = palA(col[w], 0.26); c.fillRect(x0, y, x1 - x0, h); }); const z = Math.min(76, (x1 - x0 - 24) / Math.max(1, fxW(c, s, 100)) * 100); fxA(c, (e - 0.5) * 2, (c) => fxT(c, s, (x0 + x1) / 2, y + 62, z, g.fg)); }); });
    [0, 1].forEach((k) => fxA(c, on[k], (c) => { const q = fxLn(c, Q[k], ease.io(clamp(t / 1)) * (d.length - 1), col[k]); if (o.names) fxT(c, o.names[k], q[0] - 20, q[1] - 46, 46, g.fg, "right"); }));
  },
  // 一步亮着讲，前后都是灰的；讲完箭头先亮，镜头推到下一步。d = [[步骤字]…]，o.hold 每步停几秒，最后拉远看全。第一步也可以是后来补在前面的
  流程接龙: (c, d, o, t) => {
    const g = PG(), n = d.length, bw = 560, bh = 250, gap = 200, hold = o.hold ?? 0.9, mv = 0.6, st = hold + mv, X = (i) => i * (bw + gap), i0 = Math.min(n - 1, Math.floor(t / st)), f = i0 < n - 1 ? ease.ioExpo(clamp((t - i0 * st - hold) / mv)) : 0, end = ease.ioExpo(clamp((t - (n - 1) * st - hold) / 0.9)), all = Math.min(1.25, (W - 200) / (n * bw + (n - 1) * gap)), z = lerp(1.25, all, end), cx = lerp(X(i0 + f) + bw / 2, (X(n - 1) + bw) / 2, end);
    c.translate(W / 2, H / 2 - 20); c.scale(z, z); c.translate(-cx, 0);
    d.forEach(([s], i) => { const on = Math.max(end, i === i0 ? 1 - f : i === i0 + 1 ? f : 0), done = i <= i0 + f ? 1 : 0; fxA(c, Math.min(1, t * 4), (c) => { fxSk(c, fxCd(), [X(i), -bh / 2, bw, bh, 26]); fxA(c, on, (c) => { fxSk(c, i === n - 1 ? g.pop : g.ac, [X(i), -bh / 2, bw, bh, 26]); }); const sz = Math.min(92, (bw - 80) / fxW(c, s, 100) * 100), k = i === n - 1 ? g.pop : g.ac; fxT(c, s, X(i) + bw / 2, 0, sz, on > 0.5 ? fxInk(k) : g.mu); });
      if (i < n - 1) { const lit = i < i0 || (i === i0 && t - i0 * st > hold * 0.55) || end > 0; for (let j = 0; j < 2; j++) { const x = X(i) + bw + gap / 2 - 26 + j * 44; c.strokeStyle = lit ? g.ac : palA(g.mu, 0.5); c.lineWidth = 13; c.lineCap = c.lineJoin = "round"; c.beginPath(); c.moveTo(x - 12, -26); c.lineTo(x + 14, 0); c.lineTo(x - 12, 26); c.stroke(); } } });
  },
  // 整张表先看全，念到哪行哪行从表里浮起来，数字甩到右边留成卡片；其他行退淡。d 第一行是表头，o.pick = [第几行…]，默认只抽 hi 那行
  抽行浮起: (c, d, o, t) => {
    const g = PG(), n = d.length, m = d[0].length, tw = o.w * 0.7, rh = Math.min(120, o.h / n), y0 = o.y + (o.h - rh * n) / 2, R = o.pick || [Array.isArray(o.hi) ? o.hi[0] : o.hi || 1], st = o.step ?? 1.3, at = 0.9, L = R.map((_, i) => { const a = ease.outExpo(clamp((t - at - i * st) / 0.5)), b = i < R.length - 1 ? ease.io(clamp((t - at - (i + 1) * st) / 0.35)) : 0; return [a, a * (1 - b)]; }), any = Math.max(0, ...L.map((q) => q[1])), cw = (j) => (j ? (tw * 0.66) / (m - 1) : tw * 0.34), cx = (j) => (j ? tw * 0.34 + cw(1) * (j - 0.5) : tw * 0.17);
    const row = (c, r, x, y, up) => { c.fillStyle = r ? fxCd() : g.ac; c.fillRect(x, y, tw, rh - 5); c.shadowColor = "transparent"; d[r].forEach((s, j) => fxT(c, String(s), x + cx(j), y + rh / 2 - 2, Math.min(50, rh * 0.42), r ? g.fg : onCol(g.ac))); };
    d.forEach((_, r) => { const e = ease.outExpo(clamp((t - r * 0.05) / 0.5)), k = R.indexOf(r); if (k >= 0 && L[k][1] > 0.01) return; fxA(c, e * (r ? 1 - 0.55 * any : 1), (c) => row(c, r, o.x, y0 + r * rh + 40 * (1 - e))); });
    R.forEach((r, i) => { const [a, l] = L[i], y = y0 + r * rh; if (l > 0.01) fxAt(c, o.x + tw / 2, y + rh / 2, (c) => { c.shadowColor = "rgba(0,0,0,.45)"; c.shadowBlur = 40 * l; c.shadowOffsetY = 22 * l; row(c, r, o.x, y - 10 * l); }, 1 + 0.07 * l);
      const q = ease.outBack(clamp((t - at - i * st - 0.25) / 0.4)); if (q > 0) { const h = 190, x = o.x + tw + 90, yy = o.y + o.h / 2 + (i - (R.length - 1) / 2) * (h + 26), w = o.w - tw - 90; c.strokeStyle = palA(g.popLine, 0.8 * Math.min(1, q)); c.lineWidth = 6; c.beginPath(); c.moveTo(o.x + tw * 1.035, y + rh / 2 - 8); c.bezierCurveTo(o.x + tw + 60, y + rh / 2, x - 60, yy, x, yy); c.stroke(); const s = String(d[r][m - 1]); fxAt(c, x + w / 2, yy, (c) => { fxSk(c, l > 0.4 ? g.pop : fxCd(), [x, yy - h / 2, w, h, 20]); fxT(c, s, x + w / 2, yy, Math.min(110, (w - 40) / fxW(c, s, 100) * 100), l > 0.4 ? fxInk(g.pop) : g.fg); }, q); } });
  },
  // 上面一根是一次花的钱，下面每个月往后接一截，接到超过上面那根时插“回本”旗，再往后就是赚的。d = [["一次投入", 300], ["每月省下", 80]]，o.unit 单位，o.flag 旗上的字
  逐月回本: (c, d, o, t) => {
    const g = PG(), A = d[0][1], B = d[1][1], n = Math.ceil(A / B), N = n + 1, u = o.w / (N * B), y1 = o.y + o.h * 0.3, y2 = o.y + o.h * 0.6, h = 96, e = ease.outExpo(clamp(t / 0.7)), st = Math.min(o.step ?? 0.32, 2.6 / N), k = (t - 1.1) / st, un = o.unit ?? "元";
    fxT(c, d[0][0] + " " + A + un, o.x, y1 - 92, 60, g.fg, "left"); c.fillStyle = g.mu; c.beginPath(); c.roundRect(o.x, y1 - h / 2, Math.max(1, A * u * e), h, 10); c.fill(); fxA(c, (t - 0.8) * 4, (c) => { fxT(c, d[1][0] + " " + B + un, o.x, y2 - 92, 60, g.fg, "left"); c.strokeStyle = palA(g.mu, 0.7); c.lineWidth = 4; c.setLineDash([14, 12]); c.beginPath(); c.moveTo(o.x + A * u, y1 + h / 2); c.lineTo(o.x + A * u, y2 + 90); c.stroke(); c.setLineDash([]); });
    for (let i = 0; i < N; i++) { const q = ease.outCubic(clamp(k - i)); if (q <= 0) break; const x = o.x + i * B * u, cut = clamp((A - i * B) / B), w = B * u - 8; fxSk(c, g.ac, [x, y2 - h / 2, w * Math.min(q, cut), h], { gr: [0, y2 - h / 2, 0, y2 + h / 2], 连: true }); if (q > cut) { fxSk(c, g.pop, [x + w * cut, y2 - h / 2, w * (q - cut), h], { gr: [0, y2 - h / 2, 0, y2 + h / 2], 连: true }); } if (N <= 14) fxA(c, q, (c) => fxT(c, i + 1 + "月", x + w / 2, y2 + 84, 46, g.mu)); }
    const f = ease.outBack(clamp((k - A / B) * st / 0.35)); if (f > 0) { const x = o.x + A * u, y = y2 + 172, s = o.flag || `第 ${n} 个月回本`, w = fxW(c, s, 62) + 70, cx = clamp(x, o.x + w / 2, o.x + o.w - w / 2); fxAt(c, x, y - 40, (c) => { fxSk(c, g.pop, (c) => { const l = Math.max(cx - w / 2 + 18, x - 20), r = Math.min(cx + w / 2 - 18, x + 20); c.moveTo(l, y - 22); c.lineTo(x, y - 48); c.lineTo(r, y - 22); c.lineTo(cx + w / 2 - 18, y - 22); c.arcTo(cx + w / 2, y - 22, cx + w / 2, y, 18); c.arcTo(cx + w / 2, y + 90, cx, y + 90, 18); c.arcTo(cx - w / 2, y + 90, cx - w / 2, y, 18); c.arcTo(cx - w / 2, y - 22, cx, y - 22, 18); c.closePath(); }, { b: [cx - w / 2, y - 48, w, 138], 垫: true }); fxT(c, s, cx, y + 35, 62, fxInk(g.pop)); }, f); }
  },
});

// ---------- 2026-12-30 学差评君“先找动词，再找演员”补的 5 个；用户要求和运镜、图层、场景合起来用，成镜写法见 combo.js ----------
Object.assign(FX.data, {
  // 一片人一个个换颜色，前排先换、带一下闪白。d = [["老东家", 100], ["新东家", 70]]，第二个数是换过去的百分比
  人群换色: (c, d, o, t) => {
    const g = PG(), R = 5, p = (d[1][1] || 0) / 100, k = clamp((t - 1) / 2.2), all = []; for (let r = 0; r < R; r++) { const n = 23 - r * 3, s = 0.62 + r * 0.2; for (let i = 0; i < n; i++) all.push([W / 2 + (i - (n - 1) / 2) * 92 * s + (fxR(r * 40 + i) - 0.5) * 14, o.y + 295 + r * 84 + r * r * 11, s, fxR(r * 31 + i * 7 + 3)]); }
    const rank = all.map((a, i) => [i, a[3] + (R - a[2] * 4) * 0.12]).sort((a, b) => a[1] - b[1]); const at = {}; rank.forEach(([i], j) => (at[i] = j / all.length)); let done = 0;
    all.forEach(([x, y, s], i) => { const e = ease.outBack(clamp((t - (x / W) * 0.35 - s * 0.1) / 0.4)); if (e <= 0) return; const q = at[i] < p ? clamp((k * (p + 0.08) - at[i]) / 0.08) : 0; if (q >= 1) done++; const col = q > 0.5 ? g.pop : g.ac, f = q > 0 && q < 1 ? 1 - Math.abs(q * 2 - 1) : 0;
      fxAt(c, x, y, (c) => { const pt = () => { c.beginPath(); c.arc(x, y - 74, 27, 0, 7); c.fill(); c.beginPath(); c.roundRect(x - 34, y - 42, 68, 92, [32, 32, 8, 8]); c.fill(); }; c.strokeStyle = g.bg; c.lineWidth = 8; c.beginPath(); c.roundRect(x - 34, y - 42, 68, 92, [32, 32, 8, 8]); c.stroke(); c.fillStyle = col; pt(); fxA(c, f, (c) => { c.fillStyle = "#FFFFFF"; pt(); }); }, s * e * (1 + 0.14 * f)); });
    const v = k >= 1 ? p : Math.min(p, done / all.length), w = o.w, x = o.x, y = o.y + 20; fxA(c, t * 3, (c) => { fxSk(c, g.ac, [x, y, w, 84], { 连: true }); fxSk(c, g.pop, [x + w * (1 - v), y, w * v, 84], { 连: true }); fxT(c, d[0][0] + " " + Math.round(100 - v * 100) + "%", x + 30, y + 44, 50, fxInk(g.ac), "left"); if (v > 0.32) fxT(c, d[1][0] + " " + Math.round(v * 100) + "%", x + w - 30, y + 44, 50, fxInk(g.pop), "right"); });
  },
  // 同样一笔钱塞进两张卡，各吐出一张：赚得多的票子大。d = [["做法甲", 200], ["做法乙", 105]]，o.put 投进去多少，o.unit 单位
  投钱出钱: (c, d, o, t) => {
    const g = PG(), put = o.put ?? 100, un = o.unit ?? "元", hi = Array.isArray(o.hi) ? o.hi[0] : o.hi ?? 0, n = d.length, cw = Math.min(620, o.w / n - 80), ch = 210, cy = o.y + o.h * 0.44;
    const bill = (c, x, y, v, r, on) => { const z = Math.sqrt(v / put), s = v + un, col = mxHex(on ? g.pop : g.mu, "#3A2C1E", 0.1), ink = onCol(on ? g.pop : g.mu), L = x - 160, R = x + 160, T = y - 76, B = y + 76, P = (c) => { c.moveTo(L, T); c.lineTo(R, T); for (let i = 0; i < 8; i++) c.arc(R, T + 9.5 + i * 19, 6, -Math.PI / 2, Math.PI / 2, true); c.lineTo(R, B); c.lineTo(L, B); for (let i = 7; i >= 0; i--) c.arc(L, T + 9.5 + i * 19, 6, Math.PI / 2, -Math.PI / 2, true); c.closePath(); };   // 两头是撕开的齿孔
      fxAt(c, x, y, (c) => { c.save(); c.shadowColor = "rgba(0,0,0,.34)"; c.shadowBlur = 16; c.shadowOffsetY = 7; fxKeep(c, "票" + s + col, { x: L, y: T, w: 320, h: 152 }, (c) => fxCut2(c, { x: L, y: T, w: 320, h: 152 }, P, col, { 料: "牛皮", 细: 0.5, 皱: 0.34, seed: v % 7 }, (c) => { c.strokeStyle = palA(ink, 0.5); c.lineWidth = 3; c.strokeRect(L + 24, T + 13, 272, 126); c.lineWidth = 1.4; c.strokeRect(L + 31, T + 20, 258, 112); fxT(c, s, x, y + 3, Math.min(78, 232 / fxW(c, s, 100) * 100), ink); })); c.restore(); }, z * 1.3, z * 1.3, r); };
    d.forEach(([s, v], i) => { const T = t - i * 1.5, x = o.x + (o.w * (i + 0.5)) / n, e = ease.outExpo(clamp(t / 0.6 - i * 0.15)); if (e <= 0) return; const a = ease.in(clamp((T - 0.7) / 0.4)), h = clamp((T - 1.1) / 0.3), sq = h > 0 && h < 1 ? Math.sin(h * Math.PI) * 0.07 : 0, b = ease.outBack(clamp((T - 1.35) / 0.5));
      if (b > 0) bill(c, x + 60 * b, lerp(cy, cy + ch / 2 + 150 * Math.sqrt(v / put), b), v, 7 * b, i === hi);
      if (T > 0.35 && a < 1) fxA(c, (T - 0.35) * 5, (c) => bill(c, x, lerp(cy - 300, cy - 10, a), put, -5 * (1 - a), false));
      fxAt(c, x, cy, (c) => { c.shadowColor = "rgba(0,0,0,.28)"; c.shadowBlur = 30; c.shadowOffsetY = 10; c.fillStyle = fxCd(); c.beginPath(); c.roundRect(x - cw / 2, cy - ch / 2, cw, ch, 40); c.fill(); c.shadowColor = "transparent"; fxT(c, s, x, cy, Math.min(100, (cw - 100) / fxW(c, s, 100) * 100), g.fg); }, e * (1 + sq), e * (1 - sq)); });
  },
  // 一道道门立起来、灯亮着；人走到门口，灯从近到远全变红，人被挡住。d = [["登记"], ["检查"], ["签字"]]，o.turn 变红的秒数；o.pass 填 true 就一路走过去
  关卡变红: (c, d, o, t) => {
    const g = PG(), n = d.length, tn = o.turn ?? 2.4, gy = o.y + o.h - 110, gap = (o.w - 260) / n, X = (i) => o.x + 330 + gap * (i + 0.42), gh = 430, gw = 200, bad = PAL.alert; c.fillStyle = palA(g.mu, 0.5); c.fillRect(o.x - 60, gy, (o.w + 120) * ease.outExpo(clamp(t / 0.6)), 5);
    const stop = o.x + 150, end = o.x + o.w + 40, px = o.pass ? lerp(o.x - 40, end, clamp((t - 1) / 3)) : lerp(o.x - 40, stop, ease.out(clamp((t - 0.9) / 1.2))), walk = o.pass ? t > 1 && t < 4 : t > 0.9 && t < 1.9, by = walk ? Math.abs(Math.sin(t * 11)) * 12 : 0;
    const man = (c) => { c.fillStyle = g.fg; c.beginPath(); c.arc(px, gy - 176 - by, 34, 0, 7); c.fill(); c.beginPath(); c.roundRect(px - 40, gy - 132 - by, 80, 132 + by, [38, 38, 6, 6]); c.fill(); };
    d.forEach(([s], i) => { const e = ease.outBack(clamp((t - 0.15 - i * 0.18) / 0.5)); if (e <= 0) return; const r = o.pass ? 0 : clamp((t - tn - i * 0.13) / 0.12), on = r > 0.5, col = on ? bad : g.pop, x = X(i), h = gh * e, fl = r > 0 && r < 1 ? 0.5 : 1;
      const lg = c.createLinearGradient(0, gy - h, 0, gy); lg.addColorStop(0, palA(col, 0.5 * fl)); lg.addColorStop(1, palA(col, 0.06)); c.fillStyle = lg; c.beginPath(); c.moveTo(x - gw / 2 + 20, gy - h + 20); c.lineTo(x + gw / 2 - 20, gy - h + 20); c.lineTo(x + gw / 2 + 46, gy); c.lineTo(x - gw / 2 - 46, gy); c.fill();
      c.fillStyle = fxCd(); c.fillRect(x - gw / 2, gy - h, 24, h); c.fillRect(x + gw / 2 - 24, gy - h, 24, h); c.fillRect(x - gw / 2, gy - h, gw, 30); c.fillStyle = col; c.fillRect(x - gw / 2 + 24, gy - h + 30, gw - 48, 10); if (on) for (let j = 0; j < 3; j++) c.fillRect(x - gw / 2 + 24, gy - 120 - j * 90, (gw - 48) * ease.outExpo(clamp((t - tn - i * 0.13) / 0.35)), 12);
      fxA(c, (e - 0.5) * 2, (c) => fxT(c, s, x, gy - h - 60, Math.min(70, (gap - 30) / fxW(c, s, 100) * 100), on ? bad : g.fg)); });
    fxA(c, (t - 0.8) * 4, man);
  },
  // 一整块东西拆成几层，每层拉线标名字，再让热、数据从最下面一层层传上去。d 从上到下 = [["屏幕"], ["均热板"], ["主板"]]
  拆层传导: (c, d, o, t) => {
    const g = PG(), n = d.length, u = ease.ioExpo(clamp((t - 0.7) / 0.9)), cx = o.x + o.w * 0.36, cy = o.y + o.h / 2, a = 430, b = 120, sp = lerp(34, Math.min(270, (o.h - 260) / Math.max(1, n - 1)), u), Y = (i) => cy + (i - (n - 1) / 2) * sp, fl = t - 2.3, T = (n - 1) * 0.35;
    const slab = (i) => { const y = Y(i), h = 26, lit = clamp((fl - (n - 1 - i) * 0.35) * 3), top = i === 0; const P = [[cx - a, y], [cx + a * 0.25, y - b], [cx + a, y], [cx - a * 0.25, y + b]]; const path = (dy) => { c.beginPath(); P.forEach((p, k) => (k ? c.lineTo(p[0], p[1] + dy) : c.moveTo(p[0], p[1] + dy))); c.closePath(); }; c.fillStyle = g.mu; c.beginPath(); c.moveTo(P[0][0], y); c.lineTo(P[0][0], y + h); c.lineTo(P[3][0], P[3][1] + h); c.lineTo(P[2][0], y + h); c.lineTo(P[2][0], y); c.fill(); c.fillStyle = fxCd(); path(0); c.fill(); c.strokeStyle = palA(g.fg, 0.25); c.lineWidth = 3; c.stroke(); fxA(c, lit * (top ? 0.9 : 0.4), (c) => { c.fillStyle = top ? g.pop : g.ac; path(0); c.fill(); });
      if (top && fl > T) { c.save(); path(0); c.clip(); for (let k = 0; k < 3; k++) { const q = ((fl - T) * 0.7 + k / 3) % 1; c.strokeStyle = palA(onCol(g.popLine), 0.5 * (1 - q)); c.lineWidth = 7; c.beginPath(); c.ellipse(cx, y, a * q, b * q, 0, 0, 7); c.stroke(); } c.restore(); } };
    const e0 = ease.outExpo(clamp(t / 0.6)); fxA(c, e0, (c) => { for (let i = n - 1; i >= 0; i--) { slab(i); if (i > 0 && fl > (n - 1 - i) * 0.35) for (let k = 0; k < 4; k++) for (let j = 0; j < 7; j++) { const q = (fl * 0.9 + j / 7) % 1; if (fl * 0.9 < q && fl < 1.1) continue; const y = lerp(Y(i), Y(i - 1) + 30, q); fxA(c, Math.min(1, q * 6, (1 - q) * 6), (c) => { c.fillStyle = g.pop; c.beginPath(); c.arc(cx + (k - 1.5) * 84, y, 10, 0, 7); c.fill(); }); } } });
    d.forEach(([s], i) => { const e = ease.outExpo(clamp((t - 1.3 - i * 0.15) / 0.5)); if (e <= 0) return; const x0 = cx + a * 0.8, x1 = o.x + o.w * 0.72; c.strokeStyle = g.mu; c.lineWidth = 4; c.beginPath(); c.moveTo(x0, Y(i)); c.lineTo(lerp(x0, x1 - 24, e), Y(i)); c.stroke(); c.fillStyle = g.fg; c.beginPath(); c.arc(x0, Y(i), 9, 0, 7); c.fill(); fxA(c, (e - 0.5) * 2, (c) => fxT(c, s, x1, Y(i), Math.min(84, (o.x + o.w - x1) / fxW(c, s, 100) * 100), g.fg, "left")); });
  },
  // 几个零件挤在一个框里，轮到谁谁长眼睛、鼓起来喊一句，把旁边的挤瘦。d = [["电池", "我要容量"], ["主板", "我要位置"], …]，o.step 每个隔几秒
  零件喊话: (c, d, o, t) => {
    const g = PG(), n = d.length, st = o.step ?? 1, at = 0.9, on = d.map((_, i) => ease.outBack(clamp((t - at - i * st) / 0.4)) * (i < n - 1 ? 1 - ease.io(clamp((t - at - (i + 1) * st) / 0.3)) : 1)), eye = d.map((_, i) => ease.outBack(clamp((t - at - i * st) / 0.35))), wt = on.map((v) => 1 + 0.75 * v), sum = wt.reduce((a, b) => a + b, 0), bx = o.x + 160, bw = o.w - 320, by = o.y + 270, bh = o.h - 290, pad = 26, e0 = ease.outExpo(clamp(t / 0.6)); let x = bx + pad;
    fxA(c, e0, (c) => { c.strokeStyle = g.mu; c.lineWidth = 12; c.beginPath(); c.roundRect(bx - 6, by - 6, bw + 12, bh + 12, 44); c.stroke(); });
    d.forEach(([s, say], i) => { const w = ((bw - pad * (n + 1)) * wt[i]) / sum, e = ease.outExpo(clamp((t - 0.1 - i * 0.08) / 0.5)), h = bh - pad * 2, y = by + pad, v = on[i], cx = x + w / 2, sh = v > 0.6 ? Math.sin(t * 34) * 3 * clamp(1 - (t - at - i * st - 0.4) * 1.6) : 0; if (e > 0) fxA(c, e, (c) => { c.translate(sh, 60 * (1 - e)); fxSk(c, fxCd(), [x, y, w, h, 24]); fxA(c, v, (c) => { fxSk(c, g.pop, [x, y, w, h, 24]); }); fxT(c, s, cx, y + h * 0.74, Math.min(84, (w - 36) / fxW(c, s, 100) * 100), v > 0.5 ? fxInk(g.pop) : g.fg);
      const q = eye[i]; if (q > 0) [-1, 1].forEach((k) => { const ex = cx + k * Math.min(62, w * 0.2), ey = y + h * 0.34, r = Math.min(46, w * 0.16); fxAt(c, ex, ey, (c) => { c.beginPath(); c.moveTo(ex - r * 1.3, ey - r * (k < 0 ? 0.85 : 0.15)); c.lineTo(ex + r * 1.3, ey - r * (k < 0 ? 0.15 : 0.85)); c.lineTo(ex + r * 1.3, ey + r * 1.3); c.lineTo(ex - r * 1.3, ey + r * 1.3); c.closePath(); c.clip(); c.fillStyle = "#FFFFFF"; c.beginPath(); c.arc(ex, ey, r, 0, 7); c.fill(); c.strokeStyle = "#15171B"; c.lineWidth = 5; c.stroke(); c.beginPath(); c.moveTo(ex - r * 1.3, ey - r * (k < 0 ? 0.85 : 0.15)); c.lineTo(ex + r * 1.3, ey - r * (k < 0 ? 0.15 : 0.85)); c.lineWidth = 14; c.stroke(); c.fillStyle = "#15171B"; c.beginPath(); c.arc(ex + Math.sign((n - 1) / 2 - i) * r * 0.3, ey + r * 0.2, r * 0.45, 0, 7); c.fill(); }, q); });
    }); x += w + pad;
      if (v > 0.02) { const z = 66, sw = fxW(c, say || "", z) + 80, yy = by - 110; fxAt(c, cx, by - 20, (c) => { c.fillStyle = "#FFFFFF"; c.beginPath(); const sx = clamp(cx - sw / 2, o.x, o.x + o.w - sw); c.roundRect(sx, yy - 62, sw, 124, 36); c.fill(); c.beginPath(); c.moveTo(cx - 24, yy + 58); c.lineTo(cx + 24, yy + 58); c.lineTo(cx, yy + 96); c.fill(); fxT(c, say || "", sx + sw / 2, yy + 3, z, "#1C1E24"); }, v); } });
  },
});

// ---------- 2026-12-31 从 21 条参考片逐段拆出来的 29 个（只学做法，画法自己写；用户点名加入，还没在成片里用过）----------
// 讲解画面：一句话整块演出来。FX.act[名字](c, o, 已过秒)，或 fxAct(名字, c, t, 开始秒, o)
//   o.rows 内容，o.hi 讲到第几项，o.img / o.imgs 这一期自己的图；不传图也能画，但成片里要换成真素材
FX.act = {};
const aK = (t, a, d = 0.7, f = ease.flow) => f(clamp((t - a) / d));
const aPic = (c, i, b, o = {}, n = 0) => { if (i && fxSize(i)[0]) return fxCover(c, i, b.x, b.y, b.w, b.h, o.z || 1); c.save(); fxSheet(c, b, n, {}); c.restore(); return true; };
const aImg = (o, i = 0) => { const I = (o.imgs || []).filter(Boolean); return i === 0 && o.img ? o.img : I.length ? I[i % I.length] : o.img; };
const aSh = (c, a, blur, y, fn) => { c.save(); c.shadowColor = `rgba(0,0,0,${a})`; c.shadowBlur = blur; c.shadowOffsetY = y; fn(c); c.restore(); };
const aPaper = (c, x, y, w, h, col = "#F4F0E6", o) => aSh(c, 0.38, 46, 18, (c) => fxPaper(c, x, y, w, h, col, o));
const aLit = (c, s, x, y, z, col, al) => aSh(c, 0.6, 26, 4, (c) => fxT(c, s, x, y, z, col, al));
// 把一张画布按四个角贴到斜面上（左上、右上、右下、左下），近大远小是对的；画布要不透明，接缝才看不见
const fxWarp = (c, v, q, n = 12, m = 9) => {
  const [a, b, e, f] = q, dx1 = b[0] - e[0], dx2 = f[0] - e[0], sx = a[0] - b[0] + e[0] - f[0], dy1 = b[1] - e[1], dy2 = f[1] - e[1], sy = a[1] - b[1] + e[1] - f[1], D = dx1 * dy2 - dx2 * dy1, g = (sx * dy2 - dx2 * sy) / D, h = (dx1 * sy - sx * dy1) / D;
  const P = (u, w) => { const z = g * u + h * w + 1; return [((b[0] - a[0] + g * b[0]) * u + (f[0] - a[0] + h * f[0]) * w + a[0]) / z, ((b[1] - a[1] + g * b[1]) * u + (f[1] - a[1] + h * f[1]) * w + a[1]) / z]; }, vw = v.width, vh = v.height;
  const tri = (p, s) => { const [x0, y0] = s[0], [x1, y1] = s[1], [x2, y2] = s[2], d = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0), A = ((p[1][0] - p[0][0]) * (y2 - y0) - (p[2][0] - p[0][0]) * (y1 - y0)) / d, B = ((p[1][1] - p[0][1]) * (y2 - y0) - (p[2][1] - p[0][1]) * (y1 - y0)) / d, C = ((p[2][0] - p[0][0]) * (x1 - x0) - (p[1][0] - p[0][0]) * (x2 - x0)) / d, E = ((p[2][1] - p[0][1]) * (x1 - x0) - (p[1][1] - p[0][1]) * (x2 - x0)) / d, mx = (p[0][0] + p[1][0] + p[2][0]) / 3, my = (p[0][1] + p[1][1] + p[2][1]) / 3;
    c.save(); c.beginPath(); p.forEach(([x, y]) => { const l = Math.hypot(x - mx, y - my) || 1; c.lineTo(x + ((x - mx) / l) * 1.6, y + ((y - my) / l) * 1.6); }); c.clip(); c.transform(A, B, C, E, p[0][0] - A * x0 - C * y0, p[0][1] - B * x0 - E * y0); c.drawImage(v, 0, 0); c.restore(); };
  for (let i = 0; i < n; i++) for (let j = 0; j < m; j++) { const U = [i / n, (i + 1) / n], V = [j / m, (j + 1) / m], s = [[U[0], V[0]], [U[1], V[0]], [U[1], V[1]], [U[0], V[1]]], p = s.map(([u, w]) => P(u, w)), S = s.map(([u, w]) => [u * vw, w * vh]); tri([p[0], p[1], p[2]], [S[0], S[1], S[2]]); tri([p[0], p[2], p[3]], [S[0], S[2], S[3]]); }
};
// 桌面上的点投到屏幕：x 左右、z 前后（米），cam = { x, y 高, z, 俯角 }
const aGround = (x, z, m) => { const dx = x - m.x, dy = -m.y, dz = z - m.z, C = Math.cos(m.a), S = Math.sin(m.a), r = m.r || 0, X = dx * Math.cos(r) - dz * Math.sin(r), Z0 = dx * Math.sin(r) + dz * Math.cos(r), Y = dy * C + Z0 * S, Z = -dy * S + Z0 * C; return [W / 2 + (m.f * X) / Z, H / 2 - (m.f * Y) / Z]; };
Object.assign(FX.act, {
  // 正文快速滚过，停在要讲的那几行，上下一起变暗。rows = [[标题], [一行], …]，hi 从第几行亮起，o.行 亮几行
  长文急停: (c, o, t) => {
    const R = o.rows, hi = o.hi ?? 6, n = o.行 || 2, lh = 82, w = 1240, x = (W - w) / 2, top = 150, yOf = (i) => (i ? top + 190 + (i - 1) * lh : top + 40), end = H / 2 - (yOf(hi) + ((n - 1) * lh) / 2), k = aK(t, 0.7, 1.5, ease.ioExpo), y = lerp(0, end, k), z = 1 + 0.07 * aK(t, 2.2, 3, ease.out), d = aK(t, 2.0, 0.4, ease.out);
    fxAt(c, W / 2, H / 2, (c) => {
      aPaper(c, x, y + 50, w, yOf(R.length) + 90); R.forEach(([s], i) => { const Y = yOf(i) + y; if (Y > -90 && Y < H + 90) fxT(c, s, x + 110, Y + (i ? 0 : 40), i ? fxFit(c, s, 46, w - 220) : fxFit(c, s, 76, w - 220), i ? "#34363B" : "#15171A", "left"); });
      const a = yOf(hi) + y - lh * 0.62, b = yOf(hi + n - 1) + y + lh * 0.62; c.fillStyle = `rgba(8,9,12,${0.74 * d})`; c.fillRect(-200, -400, W + 400, a + 400); c.fillRect(-200, b, W + 400, H + 400 - b);
    }, z);
  },
  // 封面立着，后面的页错开露出厚度，抽一页放大，用完插回去。o.title 封面字，o.page 抽出来的那页（图），rows 是没有图时那一页写的字，hi 划哪一行
  从一叠里抽一页: (c, o, t) => {
    const pw = 560, ph = 790, x0 = 250, y0 = 180, N = 22, f = aK(t, 0.6, 0.9, ease.out), u = clamp((t - 1.6) / 1.1) * (1 - clamp((t - 4.8) / 0.9)), R = o.rows || [], hi = o.hi ?? 1, at = 9, edge = (i) => [x0 + i * 13 * f, y0 - i * 5 * f];
    const page = (c) => { const [ex, ey] = edge(at), p1 = ease.io(clamp(u / 0.55)), p2 = ease.io(clamp((u - 0.55) / 0.45)), s = lerp(1, 1.2, p2), x = lerp(ex, ex + pw + 60, p1) + (1130 - ex - pw - 60) * p2, y = lerp(ey, 70, p2); fxAt(c, x, y, (c) => {
      aSh(c, 0.2 + 0.25 * u, 20 + 40 * u, 10, (c) => fxPaper(c, x, y, pw, ph, "#F6F2E8", { seed: 2 })); const P = o.page; if (P && fxSize(P)[0]) return fxCover(c, P, x, y, pw, ph);
      R.forEach(([s], i) => { const Y = y + 96 + i * 66 + (i ? 30 : 0), z = i ? fxFit(c, s, 34, pw - 110) : fxFit(c, s, 50, pw - 110); if (i === hi) { c.fillStyle = "rgba(255,206,84,.72)"; c.fillRect(x + 46, Y - 28, (fxW(c, s, z) + 18) * aK(t, 2.9, 0.5, ease.io), 56); } fxT(c, s, x + 55, Y, z, i ? "#3A3C41" : "#17191C", "left"); });
      c.fillStyle = "rgba(40,42,48,.16)"; for (let i = R.length; i < 10; i++) c.fillRect(x + 55, y + 122 + i * 66, (pw - 110) * (i === 9 ? 0.5 : 1 - 0.08 * fxR(i)), 12);
    }, s); };
    for (let i = N; i > 0; i--) { if (i === at) { if (u < 0.55) page(c); continue; } const [x, y] = edge(i); fxPaper(c, x, y, pw, ph, i % 2 ? "#E6E2D7" : "#F3F0E7", { 边: false, 皱: 0, seed: i }); c.fillStyle = "rgba(0,0,0,.16)"; c.fillRect(x + pw - 1.5, y, 1.5, ph); c.fillRect(x, y, pw, 1); }
    aSh(c, 0.4, 34, 14, (c) => fxPaper(c, x0, y0, pw, ph, "#2B3947", { 料: "牛皮", 细: 0.6, 皱: 0.06 })); { const q = c.createLinearGradient(x0, 0, x0 + 34, 0); q.addColorStop(0, "rgba(255,255,255,.1)"); q.addColorStop(0.62, "rgba(0,0,0,.34)"); q.addColorStop(0.75, "rgba(255,255,255,.14)"); q.addColorStop(1, "rgba(255,255,255,0)"); c.fillStyle = q; c.fillRect(x0, y0, 34, ph); } fxClip(c, x0, y0, pw, ph, (c) => { if (aImg(o)) fxCover(c, aImg(o), x0, y0 + 330, pw, ph - 330); }); const T = o.title || "年度报告"; fxT(c, T, x0 + 48, y0 + 150, fxFit(c, T, 92, pw - 96), "#F4F1E8", "left"); fxT(c, o.sub || "共 212 页", x0 + 50, y0 + 246, 40, "rgba(244,241,232,.66)", "left");
    if (u >= 0.55) page(c);
  },
  // 整张压暗，一圈亮光长开到要看的地方，再移到下一处。rows = [[名字, 横向 %, 纵向 %, 半径 %], …]
  圆光圈出来: (c, o, t) => {
    const R = o.rows, st = o.step || 1.9, i = Math.min(R.length - 1, Math.max(0, Math.floor((t - 0.5) / st))), u = i ? aK(t, 0.5 + i * st, 0.7) : 1, P = (r) => [(r[1] / 100) * W, (r[2] / 100) * H, (r[3] / 100) * W], a = P(R[Math.max(0, i - 1)]), b = P(R[i]), q = a.map((v, j) => lerp(v, b[j], u)), g0 = aK(t, 0.5, 0.6, ease.outBack), z = 1 + 0.03 * clamp(t / 6);
    fxAt(c, W / 2, H / 2, (c) => { aPic(c, aImg(o), { x: 0, y: 0, w: W, h: H }); const L = fxL(3, (h) => { h.fillStyle = `rgba(5,7,11,${0.74 * aK(t, 0.35, 0.5, ease.out)})`; h.fillRect(0, 0, W, H); h.globalCompositeOperation = "destination-out"; const r = Math.max(1, q[2] * g0), G = h.createRadialGradient(q[0], q[1], r * 0.93, q[0], q[1], r); G.addColorStop(0, "#000"); G.addColorStop(1, "transparent"); h.fillStyle = G; h.beginPath(); h.arc(q[0], q[1], r, 0, 7); h.fill(); }); c.drawImage(L, 0, 0); }, z);
    const s = R[i][0], e = aK(t, 0.75 + i * st + (i ? 0.25 : 0), 0.5, ease.outExpo) * (i < R.length - 1 ? 1 - aK(t, 0.4 + (i + 1) * st, 0.2, ease.out) : 1), rt = b[0] < W * 0.62; fxA(c, e, (c) => aLit(c, s, b[0] + (rt ? 1 : -1) * (b[2] + 46 - 40 * (1 - e)), b[1], 84, "#FFFFFF", rt ? "left" : "right"));
  },
  // 同一张流程图不动，只换其中一格，线自己重新接上。rows = [[名字], …]，hi 换哪一格，o.to 换成什么（写空字就是拿掉），o.角标 = [前, 后]
  同图只改一处: (c, o, t) => {
    const g = PG(), R = o.rows, n = R.length, hi = o.hi ?? 1, to = o.to ?? "", T0 = o.at ?? 2.2, off = aK(t, T0, 0.45, ease.in), on = to ? aK(t, T0 + 0.6, 0.6, ease.outBack) : 0, cl = to ? 0 : aK(t, T0 + 0.45, 0.8), w = 350, h = 264, gap = (W - 260 - n * w) / (n - 1), x0 = 130, y = 420;
    const X = (i) => { const a = x0 + i * (w + gap), m = n - 1, w2 = (W - 260 - m * w) / Math.max(1, m - 1), g2 = Math.min(w2, 260), s2 = (W - (m * w + (m - 1) * g2)) / 2; return i === hi ? a : lerp(a, s2 + (i > hi ? i - 1 : i) * (w + g2), cl); };
    const cut = to ? 1 - aK(t, T0, 0.3, ease.out) + aK(t, T0 + 0.95, 0.4) : 1 - aK(t, T0, 0.3, ease.out), ln = (a, b, k) => { if (k <= 0 || b - a < 4) return; c.strokeStyle = g.mu; c.lineWidth = 6; c.beginPath(); c.moveTo(a, y + h / 2); c.lineTo(lerp(a, b, k), y + h / 2); c.stroke(); if (k > 0.96) { c.beginPath(); c.moveTo(b - 20, y + h / 2 - 15); c.lineTo(b, y + h / 2); c.lineTo(b - 20, y + h / 2 + 15); c.stroke(); } };
    for (let i = 0; i < n - 1; i++) ln(X(i) + w + 14, X(i + 1) - 14, (i === hi || i + 1 === hi ? cut : 1) * aK(t, 0.35 + i * 0.12, 0.4)); if (!to && cl > 0.9 && hi > 0 && hi < n - 1) ln(X(hi - 1) + w + 14, X(hi + 1) - 14, aK(t, T0 + 1.2, 0.4));
    const box = (c, s, x, im, hot) => { aSh(c, 0.3, 30, 12, (c) => { c.fillStyle = "#fff"; c.fillRect(x, y, w, h); }); aPic(c, im, { x, y, w, h }); fxT(c, s, x + w / 2, y + h + 66, fxFit(c, s, 58, w + 40), hot ? g.pop : g.fg); };
    R.forEach(([s], i) => { const e = aK(t, 0.1 + i * 0.12, 0.6, ease.outExpo); if (e <= 0) return; fxA(c, e * 2, (c) => { c.translate(0, 60 * (1 - e)); if (i !== hi) return box(c, s, X(i), aImg(o, i)); if (off < 1) fxA(c, 1 - off, (c) => { c.translate(0, 300 * off); box(c, s, X(i), aImg(o, i)); }); if (on > 0) fxA(c, on * 3, (c) => { c.translate(0, -260 * (1 - on)); box(c, to, X(i), o.换图 || aImg(o, i), true); }); }); });
    const [A, B] = o.角标 || ["做法一", "做法二"], u = aK(t, T0 + 0.15, 0.5), z = 76; let x = x0; [...B].forEach((ch, i) => { const old = [...A][i], wd = fxW(c, ch, z); if (old === ch) fxT(c, ch, x, 220, z, g.fg, "left"); else fxClip(c, x - 6, 220 - z * 0.62, wd + 12, z * 1.24, (c) => { fxT(c, old, x, 220 - z * 1.25 * u, z, g.fg, "left"); fxT(c, ch, x, 220 + z * 1.25 * (1 - u), z, g.pop, "left"); }); x += wd; });
  },
  // 全部资料先摆好，都是灰的；念到哪行哪行变亮变大，整屏不换页。rows = [[名字, 参数, …], …]，o.step 每行停几秒，o.ats 每行的秒数
  讲到谁谁亮: (c, o, t) => {
    const g = PG(), R = o.rows, n = R.length, m = R[0].length, st = o.step || 1.5, at = (i) => (o.ats ? o.ats[i] ?? 1e9 : 0.9 + i * st), lh = Math.min(190, 860 / n), y0 = H / 2 - ((n - 1) * lh) / 2, X = (j) => (j ? 760 + ((W - 940) * (j - 1)) / Math.max(1, m - 2) : 190), col = (k, a, b) => { const p = (s, i) => parseInt(s.slice(i, i + 2), 16); return `rgb(${[1, 3, 5].map((i) => Math.round(lerp(p(a, i), p(b, i), k))).join(",")})`; };
    R.forEach((r, i) => { const e = aK(t, 0.05 + i * 0.06, 0.5, ease.outExpo), k = aK(t, at(i), 0.35) * (i < n - 1 ? 1 - aK(t, at(i + 1), 0.35) : 1), y = y0 + i * lh; fxA(c, e, (c) => { if (i) { c.fillStyle = palA(g.mu, 0.22); c.fillRect(190, y - lh / 2, W - 380, 2); } r.forEach((s, j) => fxAt(c, X(j), y, (c) => fxT(c, String(s), X(j), y, j ? 62 : 82, col(k, fxDim(g), j === m - 1 && m > 1 ? g.pop : g.fg), j && j === m - 1 ? "right" : "left"), 1 + 0.12 * k)); }); });
  },
  // 左边转一个东西，右边真实画面同步跟着变，最后右边放成全屏。默认是光圈和虚实：背景 o.img，主体 o.cut（抠像）。rows = [[起始值], [结束值]]；别的参数传 o.左(c, k)、o.右(c, k, 框)
  左边原因右边结果: (c, o, t) => {
    const g = PG(), k = aK(t, 1.1, 1.5, ease.io) - aK(t, 3.1, 1.1, ease.io) * 0.999, full = aK(t, 4.4, 0.9), b = { x: lerp(860, 0, full), y: lerp(190, 0, full), w: lerp(920, W, full), h: lerp(700, H, full) }, cx = 440, cy = 470, R0 = 250;
    fxA(c, 1 - full * 2, (c) => { c.translate(-160 * full, 0); if (o.左) return o.左(c, k); const open = lerp(0.8, 0.17, k); c.fillStyle = "#1A1C20"; c.beginPath(); c.arc(cx, cy, R0 + 34, 0, 7); c.fill(); c.strokeStyle = "#4A4E56"; c.lineWidth = 8; c.stroke();
      c.save(); c.beginPath(); c.arc(cx, cy, R0, 0, 7); c.clip(); const n = 8, r = R0 * open, V = Array.from({ length: n + 1 }, (_, i) => { const a = (i / n) * Math.PI * 2 + k * 0.7; return [cx + r * Math.cos(a), cy + r * Math.sin(a)]; }), far = (p, q) => { const d = Math.hypot(q[0] - p[0], q[1] - p[1]); return [q[0] + ((q[0] - p[0]) / d) * 600, q[1] + ((q[1] - p[1]) / d) * 600]; };
      c.fillStyle = "#2C3037"; c.fillRect(cx - R0, cy - R0, 2 * R0, 2 * R0); for (let i = 0; i < n; i++) { const p = V[i], q = V[i + 1], f = far(p, q), f2 = far(q, V[i + 2] || V[1]); c.beginPath(); [p, q, f2, f].forEach((v) => c.lineTo(...v)); c.closePath(); const G = c.createLinearGradient(...p, ...f); G.addColorStop(0, "#50555F"); G.addColorStop(0.5, "#2A2D34"); c.fillStyle = G; c.beginPath(); c.moveTo(...q); c.lineTo(...f); c.lineTo(...f2); c.closePath(); c.fill(); c.strokeStyle = "#7A808B"; c.lineWidth = 3; c.beginPath(); c.moveTo(...p); c.lineTo(...f); c.stroke(); } c.fillStyle = "#F3EDDC"; c.beginPath(); V.slice(0, n).forEach((v) => c.lineTo(...v)); c.closePath(); c.fill(); c.restore();
      const [A, B] = o.rows || [["f/1.8"], ["f/16"]], nums = [A[0], B[0]].map((s) => parseFloat(String(s).replace(/^[^\d]*/, ""))), v = nums.every((x) => !isNaN(x)) ? nums[0] * (nums[1] / nums[0]) ** k : 0, pre = String(A[0]).match(/^[^\d]*/)[0], suf = String(A[0]).match(/[^\d.]*$/)[0]; fxT(c, v ? pre + (v < 9.95 ? v.toFixed(1) : Math.round(v)) + suf : k < 0.5 ? A[0] : B[0], cx, cy + R0 + 130, 96, g.fg); });
    if (o.右) return fxClip(c, b.x, b.y, b.w, b.h, (c) => o.右(c, k, b)); fxClip(c, b.x, b.y, b.w, b.h, (c) => { const bl = 26 * (1 - k) * (b.w / W + 0.25), m = 60; if (bl > 0.4) c.filter = fxBlur(c, bl); aPic(c, aImg(o), { x: b.x - m, y: b.y - m, w: b.w + 2 * m, h: b.h + 2 * m }); c.filter = "none"; if (o.cut) aPic(c, o.cut, { x: b.x - m, y: b.y - m, w: b.w + 2 * m, h: b.h + 2 * m }); });
  },
  // 后盖滑开，里面的零件依次浮出来，拉一条线标出重点。rows = [[零件名], …] 最多 3 个（电池、主板、镜头的位置固定），hi 标哪个；真产品用 o.壳(c)、o.里(c) 自己画，或传 o.img 当外壳贴图
  打开外壳: (c, o, t) => {
    const g = PG(), x = 690, y = 90, w = 460, h = 900, op = aK(t, 0.9, 1), R = (o.rows || []).slice(0, 3), hi = o.hi ?? 0, sl = lerp(0, -520, op), shell = (c) => { if (o.壳) return o.壳(c); aSh(c, 0.4, 50, 22, (c) => { const G = c.createLinearGradient(x, y, x + w, y + h); G.addColorStop(0, "#8D959F"); G.addColorStop(0.45, "#6B737D"); G.addColorStop(1, "#525962"); c.fillStyle = G; c.beginPath(); c.roundRect(x, y, w, h, 64); c.fill(); }); c.fillStyle = "#4A515A"; c.beginPath(); c.roundRect(x + 34, y + 34, 214, 226, 52); c.fill(); [[92, 92], [190, 92], [92, 200]].forEach(([a, b]) => { c.fillStyle = "#15181C"; c.beginPath(); c.arc(x + a, y + b, 42, 0, 7); c.fill(); c.fillStyle = "#2B3A52"; c.beginPath(); c.arc(x + a, y + b, 20, 0, 7); c.fill(); c.fillStyle = "rgba(255,255,255,.5)"; c.beginPath(); c.arc(x + a - 9, y + b - 9, 5, 0, 7); c.fill(); }); };
    const parts = [[x + 46, y + 380, 260, 420], [x + 268, y + 40, 150, 320], [x + 46, y + 48, 200, 210]];
    aSh(c, 0.4, 40, 16, (c) => { c.fillStyle = "#1C1F24"; c.beginPath(); c.roundRect(x, y, w, h, 64); c.fill(); }); c.strokeStyle = "#787F89"; c.lineWidth = 8; c.beginPath(); c.roundRect(x + 4, y + 4, w - 8, h - 8, 60); c.stroke();
    c.fillStyle = "#2A2E35"; c.beginPath(); c.roundRect(x + 322, y + 380, 96, 420, 14); c.fill(); for (let i = 0; i < 12; i++) { c.fillStyle = i % 3 ? "#3C424B" : "#6B5A36"; c.fillRect(x + 338, y + 398 + i * 33, 64, 18); } c.fillStyle = "#2A2E35"; c.beginPath(); c.roundRect(x + 46, y + 822, 372, 46, 12); c.fill(); for (let i = 0; i < 9; i++) { c.fillStyle = "#101215"; c.beginPath(); c.arc(x + 80 + i * 38, y + 845, 8, 0, 7); c.fill(); }
    if (o.里) o.里(c); else parts.forEach(([a, b, pw, ph], i) => { const e = aK(t, 1.6 + i * 0.28, 0.6, ease.out), hot = i === hi ? aK(t, 2.9, 0.5) : 0, dim = i !== hi ? aK(t, 2.9, 0.5) : 0; fxAt(c, a + pw / 2, b + ph / 2, (c) => { aSh(c, 0.5 * e, 10 + 30 * e + 24 * hot, 4 + 16 * e, (c) => { c.fillStyle = ["#3A3F47", "#1F4D3C", "#2B2F36"][i]; c.beginPath(); c.roundRect(a, b, pw, ph, 18); c.fill(); });
      if (i === 0) { c.fillStyle = "#4B515B"; c.fillRect(a + 14, b + 14, pw - 28, ph - 28); c.fillStyle = "#E9E6DC"; c.fillRect(a + 30, b + 40, pw - 60, 128); fxT(c, "5000 mAh", a + pw / 2, b + 84, 38, "#22252A"); fxT(c, "3.85 V", a + pw / 2, b + 134, 30, "#5C6068"); } else if (i === 1) { [[14, 20, 122, 96], [14, 134, 54, 54], [82, 134, 54, 80], [14, 206, 54, 90], [82, 230, 54, 66]].forEach(([p, q, r, s], j) => { c.fillStyle = j ? "#16181B" : "#B9BEC5"; c.fillRect(a + p, b + q, r, s); }); } else [[56, 60], [146, 60], [56, 152]].forEach(([p, q]) => { c.fillStyle = "#0E1013"; c.beginPath(); c.arc(a + p, b + q, 40, 0, 7); c.fill(); c.strokeStyle = "#7B828C"; c.lineWidth = 5; c.stroke(); c.fillStyle = "#33507A"; c.beginPath(); c.arc(a + p, b + q, 18, 0, 7); c.fill(); });
      if (dim) { c.fillStyle = `rgba(20,22,26,${0.5 * dim})`; c.beginPath(); c.roundRect(a, b, pw, ph, 18); c.fill(); } }, 1 + 0.05 * e + 0.05 * hot); });
    c.save(); c.translate(sl, 24 * op); fxAt(c, x + w / 2, y + h / 2, shell, 1, 1, -7 * op); c.restore();
    const r = R[hi], P = parts[hi]; if (r) { const e = aK(t, 3.1, 0.5), px = P[0] + P[2] * 0.82, py = P[1] + P[3] * 0.42; c.strokeStyle = g.popLine; c.lineWidth = 5; c.beginPath(); c.moveTo(px, py); c.lineTo(lerp(px, 1300, e), lerp(py, py, e)); if (e > 0) c.stroke(); if (e > 0) { c.fillStyle = g.pop; c.beginPath(); c.arc(px, py, 11 * Math.min(1, e * 3), 0, 7); c.fill(); } fxA(c, e * 2 - 1, (c) => fxT(c, r[0], 1330, py, fxFit(c, r[0], 100, 500), g.fg, "left")); }
  },
  // 按台词真的走一遍规则：对的过去，错的被栏杆弹回来。rows = [[头顶的字, 1 过 / 0 不过], …]，o.img 小人图
  规则演一遍: (c, o, t) => {
    const g = PG(), R = o.rows, st = o.step || 1.9, gx = 1010, gy = 770, h = 250; c.fillStyle = palA(g.mu, 0.55); c.fillRect(120, gy, W - 240, 5);
    let lift = 0, hit = 0; const P = R.map(([s, ok], i) => { const a = 0.3 + i * st, u = clamp((t - a) / 0.8), v = clamp((t - a - 1) / 0.7), stop = gx - 150; let x, lean = 0; if (ok) { x = v > 0 ? lerp(stop, 1710 - (R.filter((r, j) => r[1] && j < i).length) * 260, ease.io(v)) : lerp(-140, stop, ease.out(u)); lift = Math.max(lift, clamp((t - a - 0.7) / 0.25) * (1 - clamp((t - a - 1.45) / 0.22))); } else { const w = clamp((t - a - 0.85) / 0.55); const w2 = clamp((t - a - 1.55) / 0.9); x = u < 1 ? lerp(-140, gx - 72, ease.in(u) * 0.4 + ease.out(u) * 0.6) : lerp(lerp(gx - 72, gx - 330, ease.out(w)), -260, w2 * w2); lean = u >= 1 ? -16 * Math.sin(Math.PI * w) : 0; hit = Math.max(hit, u >= 1 ? Math.exp(-5 * (t - a - 0.8)) * Math.sin(38 * (t - a - 0.8)) : 0); }
      return { s, ok, x, lean, on: t > a, no: ok ? 0 : aK(t, a + 0.85, 0.3, ease.outBack), mv: (ok && v > 0 ? v < 1 : u < 1) || (!ok && t > a + 1.55), a }; });
    c.save(); c.translate(gx, gy - 150); c.rotate(1.35 * ease.io(lift) + 0.05 * hit); c.fillStyle = "#E9E6DC"; c.fillRect(-20, -13, 330 * -1 + 20, 26); for (let i = 0; i < 4; i++) { c.fillStyle = "#C8402F"; c.fillRect(-90 - i * 72, -13, 36, 26); } c.restore(); c.fillStyle = "#5A6069"; c.beginPath(); c.roundRect(gx - 32, gy - 205, 64, 208, 10); c.fill(); c.fillStyle = lift > 0.05 ? "#58C47A" : "#E0523F"; c.beginPath(); c.arc(gx, gy - 176, 12, 0, 7); c.fill();
    P.forEach((p, i) => { if (!p.on) return; const bob = p.mv ? 7 * Math.abs(Math.sin((t - p.a) * 14)) : 0; fxAt(c, p.x, gy, (c) => fxProp(c, o.img, p.x, gy - bob, h, p.ok ? g.fg : g.mu), 1, 1, p.lean); if (p.s) fxT(c, p.s, p.x, gy + 66, 48, p.ok ? g.fg : g.mu); if (p.no > 0) fxAt(c, p.x, gy - h - 70, (c) => { c.strokeStyle = PAL.alert; c.lineWidth = 18; c.lineCap = "round"; c.beginPath(); c.moveTo(p.x - 36, gy - h - 106); c.lineTo(p.x + 36, gy - h - 34); c.moveTo(p.x + 36, gy - h - 106); c.lineTo(p.x - 36, gy - h - 34); c.stroke(); }, p.no); });
  },
  // 不清场：前面讲的褪到很淡留着当底，新结论占住中间。rows 前面那一屏，或传 o.draw(c)；o.to 新结论
  旧信息褪淡让位: (c, o, t) => {
    const g = PG(), R = o.rows, n = R.length, T0 = o.at ?? 2.4, u = aK(t, T0, 0.7), lh = Math.min(170, 760 / n), y0 = H / 2 - ((n - 1) * lh) / 2;
    fxA(c, 1 - 0.87 * u, (c) => fxAt(c, W / 2, H / 2, (c) => { if (o.draw) return o.draw(c); R.forEach((r, i) => { const e = aK(t, 0.1 + i * 0.32, 0.5, ease.outExpo); fxA(c, e, (c) => { fxT(c, String(r[0]), 330 - 50 * (1 - e), y0 + i * lh, 80, g.fg, "left"); if (r[1] != null) fxT(c, String(r[1]), W - 330 + 50 * (1 - e), y0 + i * lh, 80, g.fg, "right"); }); }); }, 1 - 0.05 * u));
    const e = aK(t, T0 + 0.35, 0.7, ease.outExpo), s = o.to || ""; if (s) fxA(c, e * 2, (c) => fxAt(c, W / 2, H / 2, (c) => fxT(c, s, W / 2, H / 2, fxFit(c, s, 300, 1600), g.pop), lerp(1.25, 1, e)));
  },
  // 字和照片都躺在同一张桌面上，镜头绕着走，字跟着一起变形。rows = [[大字], [小字]]，o.imgs 桌上的照片
  字贴着东西的角度: (c, o, t) => {
    const g = PG(), R = o.rows, tw = 1800, th = 1400, v = fxOnce("desk" + R.join("|") + g.bg + (aImg(o) ? fxSize(aImg(o)) + (aImg(o).src || "").slice(-40) : 0) + HUA, tw, th, (q) => {
      q.fillStyle = g.light ? "#D9D3C7" : "#30343B"; q.fillRect(0, 0, tw, th); for (let i = 0; i < 220; i++) { q.fillStyle = `rgba(${g.light ? "90,76,54" : "255,255,255"},${0.012 + 0.018 * fxR(i)})`; q.fillRect(0, fxR(i + 300) * th, tw, 1 + 5 * fxR(i + 600)); }
      const ph = (i, x, y, w, h, r) => fxAt(q, x + w / 2, y + h / 2, (q) => { aSh(q, 0.45, 34, 14, (q) => { q.fillStyle = "#FBFAF6"; q.fillRect(x - 18, y - 18, w + 36, h + 36); }); aPic(q, aImg(o, i), { x, y, w, h }, {}, i); }, 1, 1, r); ph(0, 300, 330, 620, 400, -5); ph(1, 1090, 250, 430, 300, 7); ph(2, 1140, 860, 400, 280, -9);
      const s = R[0][0]; fxT(q, s, 270, 910, fxFit(q, s, 250, 800), g.light ? "#22252A" : "#F2EFE7", "left"); if (R[1]) fxT(q, R[1][0], 280, 1080, fxFit(q, R[1][0], 82, 800), g.light ? "#5C5A54" : "#A9ADB4", "left"); });
    const k = ease.ioSine ? ease.ioSine(clamp(t / 5.2)) : ease.io(clamp(t / 5.2)), r = lerp(-0.42, 0.34, k), D = lerp(1.75, 2.35, k), hy = lerp(1.0, 1.45, k), m = { x: lerp(-0.62, -0.12, k) - Math.sin(r) * D, y: hy, z: -0.12 - Math.cos(r) * D, a: Math.atan(hy / D) + 0.02, r, f: 1560 }, q = [[-1.8, 1.4], [1.8, 1.4], [1.8, -1.4], [-1.8, -1.4]].map(([x, z]) => aGround(x, z, m)); c.fillStyle = g.light ? "#CFC9BC" : "#1B1E23"; c.fillRect(0, 0, W, H); fxWarp(c, v, q, 16, 12);
  },
  // 名字夹在背景和人之间，从人身后滑出来，镜头推近时跟着人一起走。o.img 整张照片，o.cut 同尺寸的抠像，rows = [[姓名], [一行身份]]，o.x / o.y 名字落在哪，o.左 名字朝左出
  人名贴着人走: (c, o, t) => {
    const R = o.rows, L = o.左 !== false, x = o.x ?? 690, y = o.y ?? 250, z = 1.02 + 0.16 * aK(t, 0, 5, ease.io), e = aK(t, 0.9, 0.9, ease.outExpo), e2 = aK(t, 1.2, 0.9, ease.outExpo), d = (L ? 1 : -1) * 520; fxAt(c, o.fx ?? 1000, o.fy ?? 420, (c) => { aPic(c, aImg(o), { x: 0, y: 0, w: W, h: H }); if (e > 0) aLit(c, R[0][0], x + d * (1 - e), y, fxFit(c, R[0][0], 170, 640), "#FFFFFF", L ? "right" : "left"); if (R[1] && e2 > 0) aLit(c, R[1][0], x + d * (1 - e2), y + 130, fxFit(c, R[1][0], 58, 640), "rgba(255,255,255,.86)", L ? "right" : "left"); if (o.cut) aPic(c, o.cut, { x: 0, y: 0, w: W, h: H }); }, z);
  },
  // 实拍先全屏走两秒，再收成斜边让出一半，图长在空出来的地方。rows / hi 数据（画成一根亮、其他灰的柱子），或传 o.draw(c, 框, 秒)
  实拍让出半边: (c, o, t) => {
    const g = PG(), T0 = o.at ?? 1.8, u = aK(t, T0, 0.95), e = lerp(W + 260, 900, u); fxFill(c); const b = { x: 1010, y: 150, w: 780, h: 780 }; if (t > T0 + 0.55) o.draw ? o.draw(c, b, t - T0 - 0.55) : FX.data.灰柱一亮(c, o.rows, { ...b, hi: o.hi ?? 0 }, t - T0 - 0.55);
    c.save(); c.beginPath(); c.moveTo(0, 0); c.lineTo(e, 0); c.lineTo(e - 230, H); c.lineTo(0, H); c.closePath(); c.clip(); c.translate(-330 * u, 0); aPic(c, aImg(o), { x: -30, y: 0, w: W + 60, h: H }, { z: 1.03 + 0.05 * clamp(t / 6) }); c.restore();
  },
  // 线先往前长，镜头跟过去，到节点停下长出内容，再继续。rows = [[节点名, 小字], …]，o.imgs 每个节点的图，o.step 每站几秒，o.ats 每站的秒数
  顺着一条线走: (c, o, t) => {
    const g = PG(), R = o.rows, n = R.length, st = o.step || 1.9, at = (i) => (o.ats ? o.ats[i] : 0.5 + i * st), N = R.map((_, i) => [i * 1250, i % 2 ? 210 : -110]), mv = 0.95; let p = 0; for (let i = 1; i < n; i++) p += aK(t, at(i) - mv, mv, ease.io); const pos = (p) => { const i = Math.min(n - 2, Math.max(0, Math.floor(p))), f = clamp(p - i), a = N[i], b = N[i + 1]; return [lerp(a[0], b[0], f), lerp(a[1], b[1], (1 - Math.cos(Math.PI * f)) / 2)]; };
    const cam = pos(p), head = Math.min(n - 1, p + 0.22 * Math.sin(Math.PI * (p % 1))); c.save(); c.translate(W / 2 - cam[0] - 0, H / 2 - cam[1] * 0.75 - 40);
    for (const [q, col, lw] of [[n - 1, palA(g.mu, 0.28), 8], [head, g.ac, 12]]) { c.strokeStyle = col; c.lineWidth = lw; c.lineCap = "round"; c.lineJoin = "round"; c.beginPath(); c.moveTo(-1500, N[0][1]); for (let s = 0; s <= q + 1e-6; s += 0.02) c.lineTo(...pos(s)); c.lineTo(...pos(q)); c.stroke(); }
    R.forEach(([s, d], i) => { const [x, y] = N[i], e = aK(t, at(i) - 0.12, 0.6, ease.outExpo), now = aK(t, at(i), 0.3) * (i < n - 1 ? 1 - aK(t, at(i + 1) - mv, 0.4) : 1), w = 520, h = 330; c.fillStyle = e > 0 ? g.ac : g.mu; c.beginPath(); c.arc(x, y, 20 + 8 * now, 0, 7); c.fill(); c.fillStyle = g.bg; c.beginPath(); c.arc(x, y, 9, 0, 7); c.fill(); if (e <= 0) return; const up = !(i % 2), py = up ? y - 70 - h : y + 70; fxA(c, Math.min(1, e * 2) * (i < n - 1 ? 1 - aK(t, at(i + 1) - mv + 0.15, 0.5, ease.out) : 1), (c) => { fxAt(c, x, up ? y - 40 : y + 40, (c) => { aSh(c, 0.35, 40, 16, (c) => { c.fillStyle = "#fff"; c.fillRect(x - w / 2, py, w, h); }); aPic(c, aImg(o, i), { x: x - w / 2, y: py, w, h }, {}, i); }, lerp(0.3, 1, e)); fxT(c, s, x + w / 2 + 46, py + 90, 92, g.fg, "left"); if (d) fxT(c, d, x + w / 2 + 48, py + 186, 52, g.mu, "left"); }); }); c.restore();
  },
  // 开头那张画面从桌上拿起来放回全屏，构图一模一样，只把问题换成答案。o.img 开头那张，rows = [[开头的问题], [答案]]
  老画面回来: (c, o, t) => {
    const g = PG(), u = aK(t, 0.35, 1.0), v = aK(t, 2.3, 0.6), s = lerp(0.3, 1, u), rot = lerp(-8, 0, u), bw = 34 * (1 - u) / s; fxFill(c); [[470, 300, 9, 1], [1500, 790, -6, 2], [1430, 260, 4, 1], [440, 810, -11, 2]].forEach(([x, y, r, i]) => fxA(c, 1 - u * 1.5, (c) => fxAt(c, x, y, (c) => { aSh(c, 0.35, 26, 12, (c) => { c.fillStyle = "#FBFAF6"; c.fillRect(x - 235, y - 142, 470, 284); }); aPic(c, aImg(o, i), { x: x - 220, y: y - 127, w: 440, h: 254 }, {}, i); }, 1 + 0.6 * u, 1 + 0.6 * u, r)));
    fxAt(c, W / 2, H / 2, (c) => { if (u < 1) aSh(c, 0.45, 40, 16, (c) => { c.fillStyle = "#FBFAF6"; c.fillRect(-bw, -bw, W + 2 * bw, H + 2 * bw); }); aPic(c, aImg(o), { x: 0, y: 0, w: W, h: H }); const G = c.createLinearGradient(0, 620, 0, H); G.addColorStop(0, "rgba(6,8,12,0)"); G.addColorStop(1, "rgba(6,8,12,.78)"); c.fillStyle = G; c.fillRect(0, 620, W, H - 620); const [A, B] = o.rows.map((r) => String(r[0])), z = 150, y = 880; fxClip(c, 0, y - z * 0.68, W, z * 1.36, (c) => { fxT(c, A, 130, y - z * 1.4 * v, fxFit(c, A, z, 1600), "#FFFFFF", "left"); if (v > 0) fxT(c, B, 130, y + z * 1.4 * (1 - v), fxFit(c, B, z, 1600), PAL.pop, "left"); }); }, s, s, rot);
  },
  // 纸牌子挂在东西旁边，第一面停够两秒，念到真相时转过来。rows = [[正面], [背面]]，o.img 那样东西，o.at 翻过来的秒数
  翻牌揭穿: (c, o, t) => {
    const g = PG(), T0 = o.at ?? 2.5, k = aK(t, T0, 0.65, ease.io), a = Math.cos(Math.PI * k), back = k > 0.5, sw = (3.2 * Math.exp(-1.1 * t) * Math.sin(5 * t + 1)) + (t > T0 ? 2.6 * Math.exp(-2.2 * (t - T0)) * Math.sin(7 * (t - T0)) : 0), e = aK(t, 0, 0.7, ease.outExpo), im = aImg(o), px = 1390, w = 620, h = 400, y = 400, s = String((o.rows[back ? 1 : 0] || [""])[0]);
    fxA(c, e, (c) => { aPaper(c, 132, 182, 896, 676, "#F3EFE6", { seed: 6 }); aPic(c, im, { x: 150, y: 200, w: 860, h: 640 }, { z: 1.02 + 0.03 * clamp(t / 5) }); });
    // 厚卡纸吊牌：金属扣眼，麻绳穿过去；正面牛皮纸，背面染成重点色
    const X0 = px - w / 2, X1 = px + w / 2, hy = y + 56, col = back ? mxHex(g.pop, "#3A0F06", 0.2) : "#D3B283", P = (c) => { c.moveTo(px - 84, y); c.arcTo(px + 90, y, X1, y + 124, 18); c.arcTo(X1, y + 120, X1, y + h, 20); c.arcTo(X1, y + h, X0, y + h, 16); c.arcTo(X0, y + h, X0, y + 120, 16); c.arcTo(X0, y + 120, px - 90, y, 20); c.arcTo(px - 90, y, px, y, 18); c.closePath(); c.moveTo(px + 20, hy); c.arc(px, hy, 20, 0, 7, true); };
    fxAt(c, px, -60, (c) => { aSh(c, 0.35, 10, 5, (c) => fxTwine(c, [[px + 5, -90], [px + 4, hy]], 9)); fxAt(c, px, y, (c) => {
      aSh(c, 0.46, 36, 18, (c) => fxKeep(c, "吊牌" + s + col, { x: X0, y, w, h }, (c) => fxCut2(c, { x: X0, y, w, h }, P, col, { 料: "牛皮", 细: 0.5, 皱: 0.26, 厚: 7, 印: 0.3, seed: back ? 4 : 1 }, (c) => fxT(c, s, px, y + 262, fxFit(c, s, 150, w - 90), back ? onCol(g.pop) : "#26231C"))));
      const m = c.createLinearGradient(px - 30, hy - 30, px + 30, hy + 30); m.addColorStop(0, "#F4E3B4"); m.addColorStop(0.45, "#A98645"); m.addColorStop(0.6, "#E2C987"); m.addColorStop(1, "#6E5426"); aSh(c, 0.45, 6, 3, (c) => { c.strokeStyle = m; c.lineWidth = 11; c.beginPath(); c.arc(px, hy, 24, 0, 7); c.stroke(); });
      const q = 1 - Math.abs(a); if (q > 0.02) { c.save(); c.beginPath(); P(c); c.clip("evenodd"); c.fillStyle = `rgba(0,0,0,${0.32 * q})`; c.fillRect(X0, y, w, h); c.restore(); }
    }, Math.max(0.02, Math.abs(a)), 1); aSh(c, 0.35, 8, 4, (c) => fxTwine(c, [[px - 5, -90], [px - 4, hy - 2]], 9)); }, 1, 1, sw);
  },
  // 讲什么就用它自己的界面说话，按它的方式出现。rows = [[样子, 字], …]，样子：对话框（老游戏）、安装窗口、通知；o.step 每个几秒
  借它自己的样子: (c, o, t) => {
    const R = o.rows, st = o.step || 2.2, i = Math.min(R.length - 1, Math.floor(Math.max(0, t) / st)), u = t - i * st, [k, s] = R[i];
    if (k === "安装窗口") { const x = 470, y = 300, w = 980, h = 480, e = u > 0.06 ? 1 : 0; if (!e) return; const p = Math.min(1, Math.floor(clamp((u - 0.35) / 1.3) * 18) / 18); c.fillStyle = "rgba(0,0,0,.35)"; c.fillRect(x + 14, y + 14, w, h); c.fillStyle = "#C3C7CB"; c.fillRect(x, y, w, h); c.fillStyle = "#fff"; c.fillRect(x, y, w, 5); c.fillRect(x, y, 5, h); c.fillStyle = "#5E6266"; c.fillRect(x, y + h - 5, w, 5); c.fillRect(x + w - 5, y, 5, h); c.fillStyle = "#0B2A7A"; c.fillRect(x + 12, y + 12, w - 24, 70); fxT(c, o.title || "安装程序", x + 34, y + 48, 42, "#fff", "left"); c.fillStyle = "#C3C7CB"; c.fillRect(x + w - 72, y + 22, 50, 50); c.strokeStyle = "#1A1C1F"; c.lineWidth = 6; c.beginPath(); c.moveTo(x + w - 60, y + 34); c.lineTo(x + w - 34, y + 60); c.moveTo(x + w - 34, y + 34); c.lineTo(x + w - 60, y + 60); c.stroke(); fxT(c, s, x + 60, y + 190, fxFit(c, s, 64, w - 120), "#15171A", "left"); c.fillStyle = "#7B7F84"; c.fillRect(x + 60, y + 290, w - 120, 84); c.fillStyle = "#fff"; c.fillRect(x + 66, y + 296, w - 126, 78); c.fillStyle = "#0B2A7A"; for (let j = 0; j < Math.round(p * 18); j++) c.fillRect(x + 76 + j * ((w - 144) / 18), y + 306, (w - 144) / 18 - 8, 58); return; }
    if (k === "通知") { const e = aK(u, 0.05, 0.6, ease.outBack), w = 1120, h = 230, x = (W - w) / 2, y = lerp(-h - 40, 190, e); aSh(c, 0.35, 50, 20, (c) => { c.fillStyle = "#F4F5F7"; c.beginPath(); c.roundRect(x, y, w, h, 56); c.fill(); }); const im = aImg(o); c.save(); c.beginPath(); c.roundRect(x + 40, y + 45, 140, 140, 34); c.clip(); aPic(c, im, { x: x + 40, y: y + 45, w: 140, h: 140 }); c.restore(); fxT(c, o.app || "会员中心", x + 215, y + 78, 44, "#5F646C", "left"); fxT(c, "现在", x + w - 50, y + 78, 40, "#8B9098", "right"); fxT(c, s, x + 215, y + 152, fxFit(c, s, 60, w - 270), "#17191C", "left"); return; }
    const v = (FX.dlg = FX.dlg || Object.assign(document.createElement("canvas"), { width: 480, height: 270 })), q = v.getContext("2d"); q.clearRect(0, 0, 480, 270); if (u > 0.05) { const n = Math.floor(clamp((u - 0.25) / 1.15) * [...s].length), h = Math.round(96 * Math.min(1, Math.ceil((u - 0.05) * 20) / 4)); q.fillStyle = "#F4F4F0"; q.fillRect(34, 150, 412, h); q.fillStyle = "#0B0C14"; q.fillRect(37, 153, 406, Math.max(0, h - 6)); q.fillStyle = "#F4F4F0"; q.fillRect(41, 157, 398, Math.max(0, h - 14)); q.fillStyle = "#0B0C14"; q.fillRect(42, 158, 396, Math.max(0, h - 16)); if (h > 90) { const L = 14; [...s].slice(0, n).forEach((ch, j) => fxT(q, ch, 68 + (j % L) * 26, 184 + Math.floor(j / L) * 32, 24, "#F4F4F0")); if (n >= [...s].length && Math.floor(u * 3) % 2) { q.fillStyle = "#F4F4F0"; for (let j = 0; j < 6; j++) q.fillRect(416 + j, 228 + j, 12 - 2 * j, 1); } } }
    const d = q.getImageData(0, 0, 480, 270), D = d.data; for (let j = 3; j < D.length; j += 4) if (D[j]) { const b = D[j - 3] > 120; D[j - 3] = b ? 244 : 11; D[j - 2] = b ? 244 : 12; D[j - 1] = b ? 240 : 20; } q.putImageData(d, 0, 0); c.imageSmoothingEnabled = false; c.drawImage(v, 0, 0, W, H);
  },
});
const mxHex = (a, b, k) => "#" + [1, 3, 5].map((i) => Math.round(lerp(parseInt(a.slice(i, i + 2), 16), parseInt(b.slice(i, i + 2), 16), clamp(k))).toString(16).padStart(2, "0")).join("");
// ---------- 学自差评君、小Lin说的 8 个（用户 2026-12-31 点名做，还没在成片里用过）----------
const aPlate = "#15181D";
const aLeave = (t, at, d = 0.25) => 1 - aK(t, at, d, ease.out);
Object.assign(FX.act, {
  // 人还在说话，生词的小牌从脸边长出来，不切走。rows = [[词], …] 一个接一个换，o.img 真人画面，o.x / o.y 小牌靠脸那一边的位置，o.左 小牌放在脸的左边，o.ats 每个词的秒数
  词贴脸旁: (c, o, t) => {
    const R = o.rows, st = o.step || 2.2, at = (i) => (o.ats ? o.ats[i] : 0.5 + i * st), L = !!o.左, x = o.x ?? 1240, y = o.y ?? 330, z = 1.02 + 0.03 * clamp(t / 8), h = 176;
    fxAt(c, W / 2, H * 0.4, (c) => { aPic(c, aImg(o), { x: 0, y: 0, w: W, h: H });
      R.forEach(([s], i) => { const e = aK(t, at(i), 0.42, ease.outExpo), q = i < R.length - 1 ? aLeave(t, at(i + 1) - 0.12, 0.14) : 1; if (e <= 0 || q <= 0) return; const f = fxFit(c, s, 104, 560), w = fxW(c, s, f) + 84, X = L ? x - w : x;
        fxA(c, q, (c) => { aSh(c, 0.4, 30, 12, (c) => { c.fillStyle = aPlate; c.fillRect(L ? x - w * e : x, y, w * e, h); }); fxClip(c, L ? x - w * e : x, y, w * e, h, (c) => fxT(c, s, X + w / 2 + (L ? 30 : -30) * (1 - aK(t, at(i) + 0.05, 0.5, ease.outExpo)), y + h / 2 + 4, f, "#FFFFFF")); }); }); }, z);
  },
  // 真人往一边让，空出来的那侧长出半透明栏，说一条出一条，说过的留着。rows = [[一条], …]，o.img 真人画面，o.ats 每条的秒数，o.左 栏放左边
  侧栏逐条: (c, o, t) => {
    const g = PG(), R = o.rows, n = R.length, st = o.step || 1.3, at = (i) => (o.ats ? o.ats[i] : 0.7 + i * st), L = !!o.左, w = 690, X = L ? 90 : W - 90 - w, lh = 148, u = aK(t, 0.1, 0.8), now = R.reduce((a, _, i) => (t >= at(i) - 0.05 ? i : a), -1), y0 = Math.max(110, 470 - (n * lh) / 2);
    let k = 0; for (let i = 0; i < n; i++) k += aK(t, at(i) - 0.15, 0.45, ease.outExpo); const h = 56 + k * lh;
    c.save(); c.translate((L ? 1 : -1) * 190 * u, 0); aPic(c, aImg(o), { x: -200, y: -112, w: W + 400, h: H + 225 }); c.restore();
    fxA(c, Math.min(1, k * 3), (c) => { c.fillStyle = "rgba(14,17,21,.74)"; c.fillRect(X, y0, w, h); fxClip(c, X, y0, w, h, (c) => R.forEach(([s], i) => { const e = aK(t, at(i), 0.5, ease.outExpo); if (e <= 0) return; const q = i === now ? 1 : 0, y = y0 + 28 + (i + 0.5) * lh; fxA(c, e * 2, (c) => fxT(c, s, X + 56 + 40 * (1 - e), y, fxFit(c, s, 72, w - 110), q ? "#FFFFFF" : "#BEC4CB", "left")); if (q) { c.fillStyle = g.pop; c.fillRect(X, y - lh * 0.33, 10, lh * 0.66 * e); } })); });
  },
  // 几块牌贴在东西的面上，跟着它一起斜、一起转，讲到哪块哪块亮。rows = [[名字, 横 %, 竖 %], …]，o.img 这个面的样子（界面截图、产品俯拍），o.ats 每块的秒数
  标签贴着面走: (c, o, t) => {
    const g = PG(), R = o.rows, st = o.step || 1.25, at = (i) => (o.ats ? o.ats[i] : 0.8 + i * st), now = R.reduce((a, _, i) => (t >= at(i) ? i : a), -1), tw = 1680, th = 1050, v = (FX.face = FX.face || Object.assign(document.createElement("canvas"), { width: tw, height: th })), q = v.getContext("2d");
    q.setTransform(1, 0, 0, 1, 0, 0); q.globalAlpha = 1; q.clearRect(0, 0, tw, th); q.fillStyle = "#23262B"; q.beginPath(); q.roundRect(0, 0, tw, th, 54); q.fill(); fxClip(q, 30, 30, tw - 60, th - 60, (q) => { aPic(q, aImg(o), { x: 30, y: 30, w: tw - 60, h: th - 60 }); q.fillStyle = `rgba(8,10,13,${0.42 * aK(t, at(0) - 0.2, 0.4)})`; q.fillRect(0, 0, tw, th); }, 34);
    R.forEach(([s, px, py], i) => { const e = aK(t, at(i), 0.45, ease.outExpo); if (e <= 0) return; const f = 138, w = fxW(q, s, f) + 104, h = 214, x = (px / 100) * tw, y = (py / 100) * th, hot = aK(t, at(i), 0.25) * (i < R.length - 1 ? aLeave(t, at(i + 1), 0.3) : 1); fxA(q, e * 3, (q) => fxAt(q, x, y, (q) => { aSh(q, 0.5, 22, 10, (q) => { q.fillStyle = mxHex(aPlate, g.pop, hot); q.fillRect(x - w / 2, y - h / 2, w, h); }); fxT(q, s, x, y + 4, f, mxHex("#FFFFFF", onCol(g.pop), hot)); }, lerp(1.3, 1, e))); });
    const k = ease.io(clamp(t / 6.4)), r = lerp(-0.5, 0.3, k), D = lerp(2.5, 2.15, k), hy = lerp(1.55, 1.8, k), m = { x: -Math.sin(r) * D, y: hy, z: -Math.cos(r) * D, a: Math.atan(hy / D) + 0.035, r, f: 1700 }, P = [[-1.2, 0.75], [1.2, 0.75], [1.2, -0.75], [-1.2, -0.75]], a = P.map(([x, z]) => aGround(x, z, m)), b = P.map(([x, z]) => aGround(x, z, { ...m, y: hy + 0.05 })), sd = P.map(([x, z]) => aGround(x + 0.07, z - 0.05, { ...m, y: hy + 0.07 }));
    const poly = (p, f) => { c.fillStyle = f; c.beginPath(); p.forEach(([x, y]) => c.lineTo(x, y)); c.closePath(); c.fill(); }; c.save(); c.filter = fxBlur(c, 26); poly(sd, "rgba(0,0,0,.5)"); c.restore(); fxWarp(c, fxOnce("faceSide", 840, 525, (q) => { q.fillStyle = "#0D0F12"; q.beginPath(); q.roundRect(0, 0, 840, 525, 27); q.fill(); }), b, 8, 5); fxWarp(c, v, a, 16, 11);
  },
  // 连着报几个数，版式一动不动，只换数字和背景。rows = [[这是什么, 数字, 单位], …]，o.imgs 每个数的实拍，o.ats 每个数的秒数
  数字卡换数: (c, o, t) => {
    const g = PG(), R = o.rows, st = o.step || 1.9, at = (i) => (o.ats ? o.ats[i] : i * st), i = R.reduce((a, _, j) => (t >= at(j) ? j : a), 0), u = t - at(i), [nm, num, un = ""] = R[i], x = 170, y = 590;
    fxAt(c, W / 2, H / 2, (c) => aPic(c, aImg(o, i), { x: 0, y: 0, w: W, h: H }), 1.03 + 0.012 * u); const G = c.createLinearGradient(0, 0, W, 0); G.addColorStop(0, "rgba(8,10,14,.86)"); G.addColorStop(0.55, "rgba(8,10,14,.62)"); G.addColorStop(1, "rgba(8,10,14,.34)"); c.fillStyle = G; c.fillRect(0, 0, W, H);
    const z = Math.min(...R.map((r) => fxFit(c, String(r[1]), 420, 1150))), s = String(num), w = fxW(c, s, z), e = i ? aK(u, 0, 0.32, ease.outExpo) : aK(u, 0.1, 0.6, ease.outExpo); fxT(c, nm, x + 6, y - z * 0.74, 66, "#D8DCE1", "left"); fxClip(c, 0, y - z * 0.56, W, z * 1.12, (c) => { fxT(c, s, x, y + z * 0.5 * (1 - e), z, "#FFFFFF", "left"); fxT(c, un, x + w + 28, y + z * 0.235 + z * 0.5 * (1 - e), z / 3, "#FFFFFF", "left"); });
  },
  // 一张总图串全片：推进一格去讲，讲完退回来，下一格亮。rows = [[名字], …]，o.imgs 每格的画面，o.hi 从第几格开始讲，o.ats 每格推进去的秒数；o.停 在里面待几秒
  总图反复回来: (c, o, t) => {
    const g = PG(), R = o.rows, n = R.length, hold = o.停 || 1.1, st = o.step || 0.9 + 0.6 + hold + 0.6, at = (i) => (o.ats ? o.ats[i] : 1.1 + i * st), i = R.reduce((a, _, j) => (t >= at(j) - 0.85 ? j : a), 0), m = n > 4 ? Math.ceil(n / 2) : n, rows = Math.ceil(n / m), gap = 70, w = (W - 240 - (m - 1) * gap) / m, h = (w * 9) / 16, rh = h + 150, y0 = H / 2 - 10 - (rows * rh - 60) / 2, B = (j) => ({ x: 120 + (j % m) * (w + gap), y: y0 + Math.floor(j / m) * rh, w, h });
    const T1 = at(i), k = aK(t, T1, 0.6, ease.io) * (1 - aK(t, T1 + 0.6 + hold, 0.6, ease.io)), b = B(i), Z = Math.pow(W / w, k), fx = b.x + b.w / 2, fy = b.y + b.h / 2, s = Z, q = (Z - 1) / (W / w - 1); fxFill(c);
    c.save(); c.translate(lerp(fx, W / 2, q), lerp(fy, H / 2, q)); c.scale(s, s); c.translate(-fx, -fy);
    if (n > 1) { c.strokeStyle = palA(g.mu, 0.5); c.lineWidth = 5; for (let j = 0; j < n - 1; j++) { const a = B(j), d = B(j + 1); if (a.y !== d.y) continue; c.beginPath(); c.moveTo(a.x + a.w, a.y + a.h / 2); c.lineTo(d.x, d.y + d.h / 2); c.stroke(); } }
    R.forEach(([s], j) => { const a = B(j), e = aK(t, 0.05 + j * 0.1, 0.5, ease.outExpo), on = j === i ? aK(t, T1 - 0.7, 0.3) : j === i - 1 ? aLeave(t, T1 - 0.75, 0.3) : 0; fxA(c, e, (c) => { aPic(c, aImg(o, j), a); if (on < 1) { c.fillStyle = palA(g.bg, 0.62 * (1 - on)); c.fillRect(a.x, a.y, a.w, a.h); } fxA(c, 1 - k * 2, (c) => fxT(c, s, a.x + a.w / 2, a.y + a.h + 62, fxFit(c, s, 68, a.w + 30), on > 0.5 ? g.pop : g.mu)); }); }); c.restore();
  },
  // 脸旁的小牌自己长大铺满，词拆成两半上下错开，先讲后半个，再讲前半个。rows = [[前半, 意思], [后半, 意思]]，o.img 真人画面，o.x / o.y 小牌位置，o.at 开始铺开，o.ats = [讲后半, 讲前半]
  生词铺开拆讲: (c, o, t) => {
    const g = PG(), [[A, a1], [B, b1]] = o.rows, T0 = o.at ?? 1.5, [t1, t2] = o.ats || [T0 + 1.1, T0 + 2.9], f0 = 104, wA = fxW(c, A, f0), wB = fxW(c, B, f0), w = wA + wB + 84, h = 176, x = o.x ?? 1240, y = o.y ?? 330, e = aK(t, 0.35, 0.42, ease.outExpo), u = aK(t, T0, 0.62, ease.io), v = aK(t, t1 - 0.45, 0.55, ease.io);
    if (u < 1) fxAt(c, W / 2, H * 0.4, (c) => aPic(c, aImg(o), { x: 0, y: 0, w: W, h: H }), 1.02 + 0.06 * u); if (e <= 0) return;
    const r = [lerp(x, 0, u), lerp(y, 0, u), lerp(w * e, W, u), lerp(h, H, u)]; aSh(c, 0.4 * (1 - u), 30, 12, (c) => { c.fillStyle = mxHex(aPlate, g.light ? aPlate : g.bg, u); c.fillRect(...r); });
    const Z = Math.min(300, (1500 / (wA + wB)) * f0), z = lerp(f0, Z, u), zz = lerp(z, Math.min(330, (980 / Math.max(wA, wB)) * f0), v), sA = (wA / f0) * zz, sB = (wB / f0) * zz, cx = r[0] + (u > 0 ? r[2] : w) / 2, cy = r[1] + r[3] / 2 + 4, L0 = cx - (sA + sB) / 2, hb = aK(t, t1, 0.25) * aLeave(t, t2, 0.3), ha = aK(t, t2, 0.25), dim = (k) => mxHex("#FFFFFF", "#7E858E", v * (1 - k)), xa = lerp(L0, 210, v), xb = lerp(L0 + sA, W - 210 - sB, v), ya = lerp(cy, 330, v), yb = lerp(cy, 690, v);
    fxClip(c, ...r, (c) => { fxT(c, A, xa, ya, zz, mxHex(dim(ha), g.pop, ha), "left", huaOf(A)); fxT(c, B, xb, yb, zz, mxHex(dim(hb), g.pop, hb), "left", huaOf(B)); const say = (s, X, Y, k, al) => s && fxA(c, k, (c) => fxT(c, s, X, Y + 24 * (1 - k), fxFit(c, s, 64, 760), "#E9ECEF", al)); say(b1, xb - 60, yb + 20, aK(t, t1 + 0.25, 0.45, ease.outExpo), "right"); say(a1, xa + sA + 60, ya + 20, aK(t, t2 + 0.25, 0.45, ease.outExpo), "left"); });
  },
  // 数很大时用：色块从左往右伸，数字一位位跟着露出来，伸到头单位才出。rows = [[这是什么, 数字, 单位]]，数字写全，不写“亿”
  色块带出数字: (c, o, t) => {
    const g = PG(), [nm, num, un = ""] = o.rows[0], s = [...(/^\d+$/.test(num) ? fxNum(+num) : String(num))], x = 150, T = 1.4, uz = 120, uw = un ? fxW(c, un, uz) + 40 : 0, z = fxFit(c, s.join(""), 330, W - 300 - uw - 90), W0 = s.map((ch) => fxW(c, ch, z)), full = W0.reduce((a, b) => a + b, 0) + 90, k = ease.io(clamp((t - 0.3) / T)), head = full * k, y = 540, h = z * 1.16; fxA(c, aK(t, 0, 0.4), (c) => fxT(c, nm, x + 4, y - h / 2 - 70, 66, g.fg, "left"));
    fxSk(c, g.ac, [x, y - h / 2, head, h]); let X = x + 45; s.forEach((ch, i) => { const e = clamp((head - (X - x) - W0[i] * 0.55) / (W0[i] * 0.7)); if (e > 0) fxClip(c, x, y - h / 2, head, h, (c) => fxA(c, e * 1.6, (c) => fxT(c, ch, X, y + 26 * (1 - ease.out(e)) + z * 0.02, z, fxInk(g.ac), "left"))); X += W0[i]; });
    if (un) fxA(c, aK(t, 0.3 + T - 0.05, 0.4), (c) => fxT(c, un, x + full + 40 - 24 * (1 - aK(t, 0.3 + T - 0.05, 0.5, ease.outExpo)), y + z * 0.28, uz, g.fg, "left"));
  },
  // 外文原文涂亮一行，译文从那一行拉出来往上叠。rows = [[原文一行, 译文], …]，o.底 背后很淡的词，说明这是什么文件；o.img 有原件截图就传，再用 o.行 = [[横 %, 竖 %, 宽 %, 高 %], …] 指出每句在哪；o.ats 每句的秒数
  译文从原文拉出: (c, o, t) => {
    const g = PG(), R = o.rows, st = o.step || 1.7, at = (i) => (o.ats ? o.ats[i] : 0.7 + i * st), px = 470, pw = 1330, py = 70, ph = 1120, f = 46, z = 1 + 0.025 * clamp(t / 6), im = o.img && fxSize(o.img)[0], word = o.底 || ""; [...word].forEach((s, i, A) => fxT(c, s, 240, H / 2 - 40 + (i - (A.length - 1) / 2) * 330, 330, palA(g.fg, 0.1)));
    const line = (i) => (im && o.行 ? [px + (o.行[i][0] / 100) * pw, py + (o.行[i][1] / 100) * ph, (o.行[i][2] / 100) * pw, (o.行[i][3] / 100) * ph] : [px + 90, 640 + i * 92 - 34, fxW(c, R[i][0], fxFit(c, R[i][0], f, pw - 200)) + 20, 68]);
    fxAt(c, W / 2, 600, (c) => { aPaper(c, px, py, pw, ph, "#F4F0E6", { seed: 4 }); const mark = (i) => { const [x, y, w, h] = line(i), e = aK(t, at(i), 0.4, ease.io); c.fillStyle = "#8FD9AE"; c.fillRect(x - 10, y, (w + 10) * e, h); };
      if (im) { fxClip(c, px, py, pw, ph, (c) => c.drawImage(o.img, px, py, pw, (pw * fxSize(o.img)[1]) / fxSize(o.img)[0])); c.save(); c.globalCompositeOperation = "multiply"; R.forEach((_, i) => mark(i)); c.restore(); }
      else { c.fillStyle = "rgba(40,42,48,.15)"; [0.42, 0, 0.96, 0.9, 0.98, 0.93, 0.6].forEach((k, i) => k && c.fillRect(px + 90, 150 + i * 62, (pw - 180) * k, i ? 14 : 26)); for (let i = 0; i < 4; i++) c.fillRect(px + 90, 640 + R.length * 92 + i * 62, (pw - 180) * [0.97, 0.9, 0.95, 0.4][i], 14); R.forEach(([s], i) => { mark(i); fxT(c, s, px + 90, 640 + i * 92, fxFit(c, s, f, pw - 200), "#22252A", "left"); }); }
      const bh = 128, slot = line(0)[1] - 34 - bh; R.forEach(([, s], i) => { const a = at(i) + 0.32, e = aK(t, a, 0.5, ease.outExpo); if (e <= 0) return; let up = 0; for (let j = i + 1; j < R.length; j++) up += aK(t, at(j) + 0.32, 0.5, ease.outExpo); const L = line(i), sz = fxFit(c, s, 78, pw - 150), w = fxW(c, s, sz) + 80, x = px + 60, y = lerp(L[1], slot, e) - up * (bh + 16), hh = lerp(L[3], bh, e), ww = lerp(L[2], w, e); aSh(c, 0.35, 26, 10, (c) => { c.fillStyle = aPlate; c.fillRect(x, y, ww, hh); }); fxClip(c, x, y, ww, hh, (c) => fxA(c, e * 2 - 0.4, (c) => fxT(c, s, x + 40, y + hh / 2 + 3, sz, "#FFFFFF", "left"))); });
    }, z);
  },
});
const fxAct = (n, c, t, t0, o = {}) => { if (t < t0) return; c.save(); easeWith(o.ease, () => FX.act[n](c, o, (t - t0) * (o.rate || 1))); c.restore(); };
const fxDim = (g) => { const p = (s, i) => parseInt(s.slice(i, i + 2), 16); return "#" + [1, 3, 5].map((i) => Math.round(lerp(p(g.bg, i), p(g.mu, i), g.light ? 0.62 : 0.72)).toString(16).padStart(2, "0")).join(""); };   // 还没讲到的内容：看得见，但不抢
// 一位一位滚动的数字：每一列自己转到位。k 0–1 从 a 滚到 b
const fxRoll = (c, a, b, k, x, y, z, col, al = "center") => { const A = String(a), B = String(b), n = Math.max(A.length, B.length), dw = fxW(c, "0", z) * 1.02, X0 = al === "left" ? x : al === "right" ? x - n * dw : x - (n * dw) / 2; for (let i = 0; i < n; i++) { const p = A.padStart(n, " ")[i], q = B.padStart(n, " ")[i], e = ease.io(clamp((k - (n - 1 - i) * 0.06) / (1 - (n - 1) * 0.06))), cx = X0 + (i + 0.5) * dw; if (p === q) { fxT(c, p, cx, y, z, col); continue; } const f = p === " " ? 0 : +p, to = q === " " ? 0 : +q, turn = 10 + ((to - f + 10) % 10), pos = f + turn * e, d = Math.floor(pos), fr = pos - d; fxClip(c, cx - dw, y - z * 0.56, dw * 2, z * 1.12, (c) => { [[d, -fr], [d + 1, 1 - fr]].forEach(([m, o]) => { const first = m === f && p === " ", last = q === " "; fxA(c, (first ? 0 : 1) * (last ? 1 - e : 1) * clamp(1.5 - 1.6 * Math.abs(o)), (c) => fxT(c, String(m % 10), cx, y + o * z * 1.12, z, col)); }); }); } };
Object.assign(FX.data, {
  // 实物本身就是图表：先完整出现，再切走要讲的那一块。d = [[名字, 占百分之几], …]，o.hi 切哪块，o.img 俯拍的圆形实物照片（不传就画一张披萨）
  实物就是图表: (c, d, o, t) => {
    const g = PG(), hi = o.hi ?? 0, S = d.reduce((a, v) => a + v[1], 0), r = Math.min(o.h, o.w) * 0.47, x = o.x + o.w * 0.36, y = o.y + o.h / 2, p = d[hi][1] / S, a0 = -Math.PI * p, a1 = Math.PI * p, e = aK(t, 0, 0.7, ease.outExpo), u = aK(t, 1.3, 0.8), out = 120 * u;
    const pie = (c) => { if (o.img && fxSize(o.img)[0]) { c.save(); c.beginPath(); c.arc(x, y, r, 0, 7); c.clip(); fxCover(c, o.img, x - r, y - r, 2 * r, 2 * r); c.restore(); return; } const G = c.createRadialGradient(x, y, r * 0.8, x, y, r); G.addColorStop(0, "#C9822F"); G.addColorStop(0.55, "#D79A4B"); G.addColorStop(1, "#A6622A"); c.fillStyle = G; c.beginPath(); c.arc(x, y, r, 0, 7); c.fill(); c.fillStyle = "#B8391F"; c.beginPath(); c.arc(x, y, r * 0.875, 0, 7); c.fill(); const Q = c.createRadialGradient(x - r * 0.2, y - r * 0.2, 20, x, y, r * 0.86); Q.addColorStop(0, "#F8D77A"); Q.addColorStop(0.8, "#EDB953"); Q.addColorStop(1, "#DE9A3C"); c.fillStyle = Q; c.beginPath(); for (let i = 0; i <= 60; i++) { const a = (i / 60) * Math.PI * 2, q = r * (0.835 + 0.018 * Math.sin(a * 9) + 0.012 * Math.sin(a * 17 + 1)); c.lineTo(x + q * Math.cos(a), y + q * Math.sin(a)); } c.fill();
      for (let i = 0; i < 46; i++) { const a = fxR(i) * 6.283, q = r * 0.78 * Math.sqrt(fxR(i + 50)); c.fillStyle = i % 2 ? "rgba(196,112,38,.35)" : "rgba(255,240,186,.55)"; c.beginPath(); c.ellipse(x + q * Math.cos(a), y + q * Math.sin(a), 10 + 22 * fxR(i + 90), 7 + 12 * fxR(i + 130), a, 0, 7); c.fill(); } [[0, 0.12], [0.75, 0.52], [1.75, 0.6], [2.8, 0.5], [3.75, 0.62], [4.7, 0.5], [5.6, 0.62], [3.3, 0.22]].forEach(([a, q], i) => { const X = x + q * r * Math.cos(a), Y = y + q * r * Math.sin(a), z = r * 0.105; aSh(c, 0.3, 10, 5, (c) => { c.fillStyle = "#B5331F"; c.beginPath(); c.arc(X, Y, z, 0, 7); c.fill(); }); c.strokeStyle = "#8E2415"; c.lineWidth = 4; c.beginPath(); c.arc(X, Y, z - 2, 0, 7); c.stroke(); for (let j = 0; j < 6; j++) { c.fillStyle = "rgba(240,160,130,.55)"; c.beginPath(); c.arc(X + (fxR(i * 9 + j) - 0.5) * z * 1.3, Y + (fxR(i * 7 + j + 40) - 0.5) * z * 1.3, 4, 0, 7); c.fill(); } }); [[0.35, 0.36], [1.25, 0.4], [2.3, 0.7], [4.2, 0.36], [5.15, 0.72], [6.05, 0.36]].forEach(([a, q]) => { const X = x + q * r * Math.cos(a), Y = y + q * r * Math.sin(a); c.fillStyle = "#3F7A35"; c.beginPath(); c.ellipse(X, Y, 30, 13, a * 2, 0, 7); c.fill(); c.strokeStyle = "#6CA556"; c.lineWidth = 2.5; c.beginPath(); c.moveTo(X - 24 * Math.cos(a * 2), Y - 24 * Math.sin(a * 2)); c.lineTo(X + 24 * Math.cos(a * 2), Y + 24 * Math.sin(a * 2)); c.stroke(); }); };
    const L = fxL(4, pie), wed = (c, s, f, dx) => { c.save(); c.translate(dx, 0); c.beginPath(); c.moveTo(x, y); c.arc(x, y, r + 30, s, f); c.closePath(); c.clip(); c.drawImage(L, 0, 0); c.restore(); };
    fxA(c, e * 2, (c) => fxAt(c, x, y, (c) => { c.fillStyle = "rgba(0,0,0,.28)"; c.beginPath(); c.ellipse(x + 8, y + 26, r * 1.02, r * 1.0, 0, 0, 7); c.filter = fxBlur(c, 18); fxA(c, 1 - 0.6 * u, (c) => c.fill()); c.filter = "none"; if (u <= 0) return c.drawImage(L, 0, 0); wed(c, a1, a0 + Math.PI * 2, 0); aSh(c, 0.35, 26, 12, (c) => wed(c, a0, a1, out)); }, lerp(0.86, 1, e), lerp(0.86, 1, e), -14 * (1 - e)));
    const k = aK(t, 1.9, 0.6, ease.outExpo), tx = x + r + out + 90; if (k > 0) { c.strokeStyle = g.mu; c.lineWidth = 4; c.beginPath(); c.moveTo(x + r + out + 14, y); c.lineTo(lerp(x + r + out + 14, tx, k), y); c.stroke(); fxA(c, k * 2 - 0.6, (c) => { const s = String(Math.round(p * 100)), w = fxT(c, s, tx + 24, y - 20, 230, g.pop, "left"); fxT(c, "%", tx + 34 + w, y + 32, 92, g.pop, "left"); fxT(c, d[hi][0], tx + 30, y + 150, fxFit(c, d[hi][0], 62, W - tx - 60), g.fg, "left"); }); }
  },
  // 实物一件件掉下来摞高，越往后越快，最后一件落定数字停住。d = [[一件叫什么, 几件]]，o.img 一件东西的侧面抠图（不传就画硬币），最多真摞 40 件
  摞给你看: (c, d, o, t) => {
    const g = PG(), [nm, num] = d[0], n = Math.min(40, Math.round(num)), T = 2.6, by = o.y + o.h - 10, th = Math.min(46, (o.h - 260) / n), w = 330, x = o.x + o.w * 0.34, at = (i) => T * (1 - (1 - (i + 1) / n) ** 1.9 * 1) * 0.0 + T * Math.pow((i + 1) / n, 0.58), fall = 0.26; let cnt = 0, top = by; c.fillStyle = palA(g.mu, 0.4); c.fillRect(o.x, by + 14, o.w, 4);
    const coin = (c, X, Y, i) => { if (o.img && fxSize(o.img)[0]) { const [a, b] = fxSize(o.img), H1 = th * (o.厚 || 1.6); c.drawImage(o.img, X - (H1 * a) / b / 2, Y - H1, (H1 * a) / b, H1); return; } const ry = 30, G = c.createLinearGradient(X - w / 2, 0, X + w / 2, 0); G.addColorStop(0, "#8F939A"); G.addColorStop(0.28, "#E4E6E9"); G.addColorStop(0.55, "#B4B8BE"); G.addColorStop(1, "#797D84"); c.fillStyle = G; c.beginPath(); c.ellipse(X, Y, w / 2, ry, 0, 0, Math.PI); c.lineTo(X - w / 2, Y - th); c.ellipse(X, Y - th, w / 2, ry, 0, Math.PI, 0, true); c.closePath(); c.fill(); c.strokeStyle = "rgba(60,64,70,.35)"; c.lineWidth = 1.5; for (let j = 1; j < 30; j++) { const a = (j / 30) * Math.PI, X1 = X - (w / 2) * Math.cos(a), Y1 = Y + ry * Math.sin(a); c.beginPath(); c.moveTo(X1, Y1); c.lineTo(X1, Y1 - th); c.stroke(); } c.fillStyle = "#D5D8DC"; c.beginPath(); c.ellipse(X, Y - th, w / 2, ry, 0, 0, 7); c.fill(); c.strokeStyle = "#9A9EA5"; c.lineWidth = 3; c.beginPath(); c.ellipse(X, Y - th, w / 2 - 16, ry - 7, 0, 0, 7); c.stroke(); };
    for (let i = 0; i < n; i++) { const a = at(i), u = (t - a + fall) / fall; if (u <= 0) continue; const Y = by - i * th, y = u >= 1 ? Y : lerp(Y - 760, Y, u * u), jx = (fxR(i + 5) - 0.5) * 16; if (u >= 1) { cnt = i + 1; top = Y - th; } fxA(c, u * 4, (c) => coin(c, x + jx, y, i)); }
    if (cnt) { const v = cnt >= n ? num : Math.round((num * cnt) / n), k = aK(t, T, 0.35, ease.outBack), X = x + 270, s = String(v), z = lerp(150, 210, k), y = Math.min(by - 90, top + 50), wd = fxT(c, s, X, y, z, cnt >= n ? g.pop : g.fg, "left"); fxT(c, nm, X + wd + 26, y + 40, 72, g.fg, "left"); }
  },
  // 数字就写在画面空出来的地方：货架上的东西一件件被拿走，空位里露出数字。d = [[名字, 数字, 拿走几件]]，o.img 一件商品的抠图（不传就画饮料瓶）
  数字长在画面里: (c, d, o, t) => {
    const g = PG(), [nm, num, take = 5] = d[0], m = 9, n = 3, cw = o.w / m, ch = o.h / n, s0 = Math.max(0, Math.floor((m - take) / 2)), e = aK(t, 0, 0.6, ease.outExpo); c.translate(0, 40 * (1 - e)); c.globalAlpha *= e;
    const can = (c, x, y, h, i) => { if (o.img && fxSize(o.img)[0]) { const [a, b] = fxSize(o.img), w = (h * a) / b; c.drawImage(o.img, x - w / 2, y - h, w, h); return; } const w = h * 0.36, f = ["#B23A2E", "#2F6B57", "#C98A2B"][i % 3], G = c.createLinearGradient(x - w / 2, 0, x + w / 2, 0); G.addColorStop(0, fxHue(f, 0.55)); G.addColorStop(0.3, fxHue(f, 1.25)); G.addColorStop(0.62, f); G.addColorStop(1, fxHue(f, 0.5)); c.fillStyle = G; c.beginPath(); c.moveTo(x - w * 0.2, y - h); c.lineTo(x + w * 0.2, y - h); c.lineTo(x + w * 0.2, y - h * 0.84); c.quadraticCurveTo(x + w / 2, y - h * 0.76, x + w / 2, y - h * 0.62); c.lineTo(x + w / 2, y - 8); c.quadraticCurveTo(x + w / 2, y, x + w / 2 - 8, y); c.lineTo(x - w / 2 + 8, y); c.quadraticCurveTo(x - w / 2, y, x - w / 2, y - 8); c.lineTo(x - w / 2, y - h * 0.62); c.quadraticCurveTo(x - w / 2, y - h * 0.76, x - w * 0.2, y - h * 0.84); c.closePath(); c.fill(); c.fillStyle = "#E8E4D8"; c.fillRect(x - w * 0.23, y - h * 1.03, w * 0.46, h * 0.07); c.fillStyle = "rgba(247,243,232,.92)"; c.fillRect(x - w / 2, y - h * 0.5, w, h * 0.25); c.fillStyle = f; c.fillRect(x - w * 0.3, y - h * 0.41, w * 0.6, h * 0.06); };
    for (let j = 0; j < n; j++) { const y = o.y + (j + 1) * ch - 26; c.fillStyle = "rgba(0,0,0,.16)"; c.fillRect(o.x - 30, o.y + j * ch, o.w + 60, ch - 26); for (let i = 0; i < m; i++) { const x = o.x + (i + 0.5) * cw, gone = j === 1 && i >= s0 && i < s0 + take, u = gone ? clamp((t - 0.9 - (i - s0) * 0.16) / 0.45) : 0; if (u >= 1) continue; fxClip(c, o.x - 30, j * ch + o.y - (gone ? 400 : 0), o.w + 60, ch - 26 + (gone ? 400 : 0), (c) => fxA(c, 1 - u * u, (c) => can(c, x, y - 240 * ease.in(u), ch * 0.8, i + j))); } c.fillStyle = g.light ? "#B79B70" : "#6E5A41"; c.fillRect(o.x - 40, y, o.w + 80, 22); c.fillStyle = "rgba(255,255,255,.16)"; c.fillRect(o.x - 40, y, o.w + 80, 4); }
    const k = aK(t, 0.95 + take * 0.16, 0.6, ease.outExpo), X = o.x + (s0 + take / 2) * cw, Y = o.y + 2 * ch - 26, s = String(num), z = fxFit(c, s, ch * 0.72, take * cw * 0.62), w1 = fxW(c, s, z), z2 = z * 0.34, w2 = fxW(c, nm, z2), L = X - (w1 + w2 + 20) / 2; fxClip(c, o.x + s0 * cw, Y - ch + 26, take * cw, ch - 26, (c) => { const y = Y - z * 0.46 + ch * (1 - k); fxT(c, s, L, y, z, g.pop, "left"); fxT(c, nm, L + w1 + 20, y + z * 0.24, z2, g.fg, "left"); });
  },
  // 不写“亿”，把每一个零都写出来，长短自己说话。d = [[名字, 数], [名字, 数]]
  把零写全: (c, d, o, t) => {
    const g = PG(), F = (v) => Math.round(v).toLocaleString("en-US"), L = d.map((v) => F(v[1])), big = L.reduce((a, b) => (b.length > a.length ? b : a)), z = fxFit(c, big, 250, o.w), rh = o.h / d.length, hi = o.hi ?? 0;
    d.forEach(([s], i) => { const a = 0.15 + i * 1.7, S = L[i], y = o.y + rh * (i + 0.5), u = (t - a) / 1.1; if (u <= 0) return; fxA(c, u * 5, (c) => fxT(c, s, o.x, y - z * 0.78, 58, g.mu, "left")); let x = o.x; [...S].forEach((ch, j) => { const e = clamp((u - (j / big.length) * 0.75) / 0.25), w = fxW(c, ch, z); if (e > 0) { const n = ch >= "0" && ch <= "9" && e < 1 ? String(Math.floor(fxR(j * 13 + Math.floor(t * 24)) * 10)) : ch; fxA(c, e * 3, (c) => fxT(c, n, x + w / 2, y + 20 * (1 - e), z, i === hi ? g.pop : g.fg)); } x += w; }); });
  },
  // 标签和数字的位置都不动：标签只换不一样的那个字，数字原地滚到新数再变色。d = [[原来叫什么, 数], [现在叫什么, 数]]，o.unit 单位
  同一格换数: (c, d, o, t) => {
    const g = PG(), [[A, a], [B, b]] = d, T0 = o.at ?? 1.4, k = clamp((t - T0) / 1.1), u = aK(t, T0, 0.45), cx = o.x + o.w / 2, cy = o.y + o.h * 0.56, z = 380, e = aK(t, 0, 0.5, ease.outExpo), cs = [...B], zl = 100, wl = fxW(c, B, zl); fxA(c, e, (c) => {
      let x = cx - wl / 2; if ([...A].length !== cs.length) { fxA(c, 1 - u, (c) => fxT(c, A, cx, cy - 290, zl, g.fg)); fxA(c, u, (c) => fxT(c, B, cx, cy - 290, zl, g.fg)); } else cs.forEach((ch, i) => { const p = [...A][i], w = fxW(c, ch, zl); if (p === ch) fxT(c, ch, x + w / 2, cy - 290, zl, g.fg); else fxClip(c, x - 8, cy - 290 - zl * 0.6, w + 16, zl * 1.2, (c) => { fxT(c, p, x + w / 2, cy - 290 - zl * 1.2 * u, zl, g.fg); fxT(c, ch, x + w / 2, cy - 290 + zl * 1.2 * (1 - u), zl, g.fg); }); x += w; });
      const n = Math.max(String(a).length, String(b).length), dw = fxW(c, "0", z) * 1.02, un = o.unit || "", uw = un ? fxW(c, un, 110) + 24 : 0; fxRoll(c, a, b, k, cx - uw / 2, cy, z, k >= 1 ? g.pop : g.fg); if (un) fxT(c, un, cx - uw / 2 + (n * dw) / 2 + 24, cy + 90, 110, k >= 1 ? g.pop : g.fg, "left"); });
  },
  // 主体旁边先空着一个框，停一秒，数字落进去，框轻轻一震。d = [[框上面的字, 数字]]，o.img 主体
  先留空再填: (c, d, o, t) => {
    const g = PG(), [nm, v] = d[0], im = o.img && fxSize(o.img)[0], T0 = o.at ?? 1.9, u = clamp((t - T0) / 0.26), q = t > T0 + 0.26 ? Math.exp(-9 * (t - T0 - 0.26)) * Math.sin(42 * (t - T0 - 0.26)) : 0, e = aK(t, 0, 0.6, ease.outExpo), bw = im ? o.w * 0.46 : o.w * 0.62, bh = 330, bx = im ? o.x + o.w - bw : o.x + (o.w - bw) / 2, by = o.y + o.h / 2 - bh / 2 + 30 + 10 * q;
    if (im) fxA(c, e, (c) => { const iw = o.w * 0.46; aSh(c, 0.35, 40, 16, (c) => { c.fillStyle = "#fff"; c.fillRect(o.x, o.y + 60, iw, o.h - 120); }); fxCover(c, o.img, o.x, o.y + 60, iw, o.h - 120, 1.02 + 0.03 * clamp(t / 5)); }); const L = 2 * (bw + bh), k = aK(t, 0.35, 0.7); fxA(c, k * 2, (c) => fxT(c, nm, bx, by - 70, 68, g.fg, "left")); c.strokeStyle = u >= 1 ? g.popLine : g.mu; c.lineWidth = 8; c.setLineDash([L * k, L]); if (k > 0) c.strokeRect(bx, by, bw, bh); c.setLineDash([]);
    if (u > 0) { const s = String(v), z = fxFit(c, s, 240, bw - 80); fxClip(c, bx + 4, by + 4, bw - 8, bh - 8, (c) => fxT(c, s, bx + bw / 2, by + bh / 2 + 6 - (bh * 0.5 + z * 0.6) * (1 - u * u), z, g.pop)); }
  },
});
Object.assign(FX.cut, {
  // 主角不走：别的东西散开，新画面从主角身后长出来。o.subject(c) 主角的抠像（按最终位置画），o.parts = [[画, 往哪散 x, y], …] 上一镜里会散开的东西
  主角带去下一镜: (c, k, A, B, o) => {
    const e = ease.flow(clamp(k / 0.8)), x = o.x, y = o.y; A(c); (o.parts || []).forEach(([d, dx, dy], i) => { const u = ease.in(clamp((k - i * 0.03) / 0.5)); fxA(c, 1 - u * u, (c) => { c.translate(dx * u, dy * u); d(c); }); });
    const v = fxL(5, (h) => { B(h); h.globalCompositeOperation = "destination-in"; const r = Math.max(1, 1500 * e), G = h.createRadialGradient(x, y, r * 0.62, x, y, r); G.addColorStop(0, "#000"); G.addColorStop(1, "transparent"); h.fillStyle = k > 0.8 ? "#000" : G; h.fillRect(0, 0, W, H); }); fxA(c, k > 0 ? 1 : 0, (c) => fxAt(c, x, y, (c) => c.drawImage(v, 0, 0), lerp(1.12, 1, ease.out(clamp(k)))));
    if (o.subject) fxA(c, 1 - clamp((k - 0.9) / 0.1), (c) => fxAt(c, x, y, o.subject, 1 + 0.035 * Math.sin(Math.PI * k)));
  },
  // 一直往后退：刚才那一整屏，原来只是环境里的一块屏幕、一扇窗。o.box = {x, y, w, h} 上一镜在下一镜里占的位置（16:9）；下一镜自己要画着它
  后退才看见全貌: (c, k, A, B, o) => {
    const b = o.box || { x: 660, y: 330, w: 600, h: 337.5 }, e = ease.io(k), z = Math.exp(lerp(Math.log(W / b.w), 0, e)), q = z > 1 ? (z - 1) / (W / b.w - 1) : 0, cx = lerp(W / 2, b.x + b.w / 2, q), cy = lerp(H / 2, b.y + b.h / 2, q); c.save(); c.translate(W / 2, H / 2); c.scale(z, z); c.translate(-cx, -cy); B(c); fxA(c, o.box ? 1 : 1 - clamp((k - 0.65) / 0.3), (c) => fxClip(c, b.x, b.y, b.w, b.h, (c) => { c.translate(b.x, b.y); c.scale(b.w / W, b.h / H); A(c); })); c.restore();
  },
  // 按下快门，上一镜缩成一张带白边的照片滑走，下一镜从另一张照片放大成全屏。o.text 照片下面的参数，默认不写
  画面里的动作当转场: (c, k, A, B, o) => {
    const g = PG(); fxFill(c); const card = (d, s, x, y, r, cap, a = 1) => { const m = 36 * clamp((1 - s) * 4), w = W * s, h = H * s; fxA(c, a, (c) => { c.save(); c.translate(x, y); c.rotate((r * Math.PI) / 180); if (m > 0.5) aSh(c, 0.4, 44, 18, (c) => { c.fillStyle = "#FBFAF6"; c.fillRect(-w / 2 - m, -h / 2 - m, w + 2 * m, h + 2 * m + (cap ? 64 * clamp((1 - s) * 4) : 0)); }); c.save(); c.beginPath(); c.rect(-w / 2, -h / 2, w, h); c.clip(); c.scale(s, s); c.translate(-W / 2, -H / 2); d(c); c.restore(); if (cap) fxA(c, (1 - s) * 4 - 1, (c) => fxT(c, cap, -w / 2, h / 2 + 50, 40, "#3A3C41", "left")); c.restore(); }); };
    const a = ease.flow(clamp((k - 0.1) / 0.36)), go = ease.in(clamp((k - 0.48) / 0.3)), n = ease.flow(clamp((k - 0.52) / 0.48)), up = ease.out(clamp((k - 0.42) / 0.25)); if (k > 0.42) card(B, lerp(0.5, 1, n), lerp(W + 700, W / 2, Math.max(up * 0.62, n)), lerp(H * 0.56, H / 2, n), lerp(7, 0, n)); if (k < 0.8) card(A, lerp(1, 0.5, a), lerp(W / 2, -900, go), lerp(H / 2, H * 0.47, a), -5 * a - 8 * go, o.text); const s = k < 0.1 ? Math.sin(Math.PI * clamp(k / 0.1)) : 0; if (s > 0) { c.fillStyle = "#050608"; const h = (H / 2) * s; c.fillRect(0, 0, W, h); c.fillRect(0, H - h, W, h); }
  },
});
Object.assign(FX.text, {
  // 原句留着看得见，只划掉一处，旁边手写改过来。写法：原句|划掉的那几个字|改成
  划掉改字: (c, s, o, t) => {
    const g = PG(), [L, d = "", n = ""] = s.split("|"), z = fxFit(c, L, o.size, 1640), w = fxW(c, L, z), x0 = o.x - w / 2, i = L.indexOf(d), a = x0 + fxW(c, L.slice(0, Math.max(0, i)), z), dw = fxW(c, d, z), e = ease.outExpo(clamp(t / 0.6)), k = ease.io(clamp((t - 1.2) / 0.32)), m = clamp((t - 1.75) / 0.6); fxA(c, e, (c) => { fxT(c, L, x0, o.y, z, o.col || g.fg, "left"); }); if (i < 0 || !d) return;
    if (k > 0) { c.strokeStyle = g.popLine; c.lineCap = "round"; c.lineJoin = "round"; c.lineWidth = z * 0.075; c.beginPath(); for (let j = 0; j <= 24; j++) { const u = (j / 24) * k; c.lineTo(a - 14 + (dw + 28) * u, o.y + z * (0.05 - 0.09 * u) + 5 * Math.sin(u * 9 + 1)); } c.stroke(); }
    if (m > 0) fxAt(c, a + dw / 2, o.y - z * 0.98, (c) => { const f = `MaShan, LongCang, "Kaiti SC", KaiTi, ${huaOf(s)}`, Z = z * 0.98, W1 = fxW(c, n, Z, f); fxClip(c, a + dw / 2 - W1 / 2 - 20, o.y - z * 1.9, (W1 + 40) * ease.io(m), z * 1.9, (c) => fxT(c, n, a + dw / 2, o.y - z * 0.98, Z, g.pop, "center", f)); }, 1, 1, -4);
  },
  // 让这个词自己演出意思。写法：词|变大、词|变弱、词|去除、词|拉开
  字演自己的意思: (c, s, o, t) => {
    const g = PG(), [w, m = "变大"] = s.split("|"), z = fxFit(c, w, o.size, 1500), e = ease.outExpo(clamp(t / 0.5)), k = ease.flow(clamp((t - 0.9) / 0.9)), col = o.col || g.fg; fxA(c, e * 2, (c) => {
      if (m === "变弱") return fxAt(c, o.x, o.y, (c) => { fxA(c, 1 - k, (c) => fxT(c, w, o.x, o.y, z, col)); fxA(c, k, (c) => fxT(c, w, o.x, o.y, z, fxDim(g))); }, 1 - 0.62 * k);
      if (m === "去除") { c.font = `${z}px ${huaOf(s)}`; c.textAlign = "center"; c.textBaseline = "middle"; c.strokeStyle = palA(g.mu, 0.9 * k); c.lineWidth = 4; if (k > 0) c.strokeText(w, o.x, o.y); const W1 = fxW(c, w, z), X = o.x - W1 / 2 - 30; fxClip(c, X + (W1 + 60) * k, o.y - z, (W1 + 60) * (1 - k), z * 2, (c) => fxT(c, w, o.x, o.y, z, col)); return; }
      if (m === "拉开") { const C = [...w], n = C.length, gap = z * 0.75 * k; C.forEach((ch, i) => fxT(c, ch, o.x + (i - (n - 1) / 2) * (z + gap), o.y, z, col)); return; }
      const q = ease.outExpo(clamp((t - 0.9) / 0.7)), Z = Math.min(2.6, 1760 / fxW(c, w, z)); fxAt(c, o.x, lerp(o.y, H / 2, q), (c) => fxT(c, w, o.x, lerp(o.y, H / 2, q), z, q > 0.02 ? g.pop : col), lerp(0.6, Z, q)); });
  },
  // 同一组字先占满屏亮相，再缩到左上角当标注，后面不再写第二遍。露出来的是照片就写 o.上图 = true，字会变白。o.tx / o.ty 缩到哪，o.ts 缩到多大（字号）
  大字退成标注: (c, s, o, t) => {
    const g = PG(), z = fxFit(c, s, o.size * 1.9, 1700), w = fxW(c, s, z), e = ease.outExpo(clamp(t / 0.45)), k = ease.flow(clamp((t - 1.1) / 0.9)), ts = o.ts || 84, q = lerp(1, ts / z, k), x = lerp(o.x - w / 2, o.tx ?? 120, k), y = lerp(o.y, o.ty ?? 120, k); fxA(c, e * 2, (c) => fxAt(c, x, y, (c) => { fxT(c, s, x, y, z, o.col || g.fg, "left"); if (o.上图 && k > 0) fxA(c, k, (c) => aLit(c, s, x, y, z, "#FFFFFF", "left")); }, q * lerp(1.12, 1, e)));
  },
});
Object.assign(FX.bg, {
  // 巨大的淡年份在最底下往上翻，前面照常放事件。o.word = "2019|2021|2024"，o.step 每个几秒，o.ats 每个的秒数；翻到最后一个就停住
  年份在背后翻: (c, t, o = {}) => {
    fxFill(c); fxKey(c); const g = PG(), Y = /\|/.test(o.word || "") ? o.word.split("|") : /^\d/.test(o.word || "") ? [o.word] : ["2019", "2021", "2024", "2027"], st = o.step || 2.6, at = (i) => (o.ats ? o.ats[i] : i * st), z = Math.min(760, 1900 / (0.62 * Math.max(...Y.map((s) => s.length)))); let p = 0; for (let i = 1; i < Y.length; i++) p += aK(t, at(i) - 0.45, 0.9, ease.flow);
    Y.forEach((s, i) => { const y = H / 2 + (i - p) * H * 0.98 - 10 * Math.sin(t * 0.5); if (y < -500 || y > H + 500) return; [...s].forEach((ch, j, a) => fxT(c, ch, W / 2 + (j - (a.length - 1) / 2) * z * 0.6, y + (i - p) * j * 60, z, palA(g.fg, g.light ? 0.1 : 0.085))); });
  },
});

// 花字、词云、数据统一支持 o.ease（换曲线）和 o.rate（整体快慢）
for (const kind of ["text", "cloud", "data"]) for (const [n, f] of Object.entries(FX[kind])) FX[kind][n] = (c, s, o, t) => easeWith(o && o.ease, () => f(c, s, o, t * ((o && o.rate) || 1)));

// ---------- 什么时候用（预览网页和分镜查重都读这里；必须保持 JSON 写法）----------
// ---------- 小角色和图标当配件（学参考片：角色很小、动作很小，信息由数据条、气泡、字来说） ----------
// 画一个角色或图标，站在 (x, y) 上，高 h。i 是图片，或 (c, x, y, h) => 自己画；没给就画一个小人
const fxProp = (c, i, x, y, h, col) => { if (typeof i === "function") return i(c, x, y, h); if (i && fxSize(i)[0]) { const [a, b] = fxSize(i), w = (h * a) / b; c.save(); if (i.像素) c.imageSmoothingEnabled = false; c.drawImage(i, x - w / 2, y - h, w, h); c.restore(); return; } c.fillStyle = col || PG().fg; c.beginPath(); c.arc(x, y - h * 0.83, h * 0.16, 0, 7); c.fill(); c.beginPath(); c.roundRect(x - h * 0.2, y - h * 0.62, h * 0.4, h * 0.62, [h * 0.2, h * 0.2, h * 0.05, h * 0.05]); c.fill(); };
// 头顶气泡：尖角指着 (x, y)，k 0–1 长出来
const fxBubble = (c, s, x, y, size, k, o = {}) => { if (k <= 0) return; const g = PG(), w = fxW(c, s, size) + size * 1.1, h = size * 1.7, top = y - h - size * 0.42; fxA(c, k * 2, (c) => fxAt(c, x, y, (c) => { c.fillStyle = o.bg || g.fg; c.beginPath(); c.roundRect(x - w / 2, top, w, h, size * 0.42); c.fill(); c.beginPath(); c.moveTo(x - size * 0.3, top + h - 1); c.lineTo(x + size * 0.3, top + h - 1); c.lineTo(x, y); c.fill(); fxT(c, s, x, top + h / 2 + size * 0.04, size, o.col || g.bg); }, 0.6 + 0.4 * ease.outExpo(clamp(k)))); };
Object.assign(FX.data, {
  // 一条分好格的数据，小人在上面走到要讲的那格，走过的格子变色。d = [[格子名, 占几份, 格里的字]]；o.img 小人，o.高 多高，o.步 走一格几秒，o.说 到了以后气泡里的话
  小人走到那格: (c, d, o, t) => { const g = PG(), hi = o.hi ?? d.length - 1, sum = d.reduce((a, v) => a + (v[1] || 1), 0), bh = o.条高 || 130, y = o.y + o.h * 0.56, H0 = o.高 || 150, st = o.步 || 0.34, t0 = o.at ?? 0.75; let x = o.x; const X = d.map((v) => { const w = (o.w * (v[1] || 1)) / sum, r = [x, w]; x += w; return r; }), mid = X.map(([a, w]) => a + w / 2), u = clamp((t - t0) / (st * Math.max(1, hi)), 0, 1) * hi, i = Math.min(hi, Math.floor(u)), f = i < hi ? ease.io(u - i) : 0, px = lerp(mid[i], mid[Math.min(hi, i + 1)], f), done = t0 + st * hi;
    d.forEach((v, j) => { const e = fxS(t, j, 0.035, 0.5), [a, w] = X[j], was = j < hi ? clamp((px - a) / w) : 0, hot = j === hi ? clamp((t - done) / 0.22) : 0; if (!e) return; const dy = (1 - e) * 60; fxA(c, e, (c) => { fxSk(c, palA(g.fg, 0.16), [a + 3, y + dy, w - 6, bh], { 连: true }); if (was) { fxSk(c, g.ac, [a + 3, y + dy, (w - 6) * was, bh], { 连: true }); } if (hot) { fxA(c, hot, (c) => fxSk(c, o.警 ? PAL.alert : g.pop, [a + 3, y + dy, w - 6, bh], { 连: true })); } fxT(c, v[0], a + w / 2, y + bh + 52 + dy, fxFit(c, v[0], 44, w * 0.94), j === hi && hot > 0.5 ? g.fg : g.mu); if (v[2]) fxT(c, v[2], a + w / 2, y + bh / 2 + dy, fxFit(c, v[2], 48, w * 0.8), hot > 0.5 ? (o.警 ? fxInk(PAL.alert) : fxInk(g.pop)) : was > 0.5 ? fxInk(g.ac) : g.fg); }); });
    const a = clamp((t - 0.35) / 0.3), hop = i < hi ? 14 * Math.sin(Math.PI * (u - i)) : 0, bob = 1 + 0.01 * Math.sin(t * 4); fxA(c, a, (c) => { c.save(); c.translate(px, y - hop); c.scale(1 / bob, bob); fxProp(c, o.img, 0, 0, H0); c.restore(); }); if (o.说) fxBubble(c, o.说, px, y - H0 - 12, o.说号 || 58, clamp((t - done - 0.12) / 0.3)); },
  // 一排排小图标当计数单位，一眼看出差多少。d = [[名字, 数]]；o.每 一个图标代表多少（默认让最多的那行摆 12 个），o.img 图标，o.unit 单位。名字和数字在上，图标在下，宽度全留给图标
  图标计数: (c, d, o, t) => { const g = PG(), m = Math.max(...d.map((v) => v[1])), per = o.每 || m / 12, most = Math.ceil(m / per - 1e-6), lh = o.h / d.length, num = Math.min(120, lh * 0.38), iw = Math.min(lh * 0.5, o.w / most);
    d.forEach(([s, v], j) => { const y = o.y + lh * j, k = v / per, on = j === (o.hi ?? -1), T0 = j * 0.7, q = clamp((t - T0 - 0.3) / 1.2), r = ease.io(q), yi = y + num * 1.15 + iw / 2; fxA(c, (t - T0) / 0.3, (c) => { const w = fxT(c, s, o.x, y + num * 0.55, num * 0.52, g.fg, "left"); fxT(c, fxNum(v * r) + (o.unit || ""), o.x + w + 34, y + num * 0.5, on ? num : num * 0.72, on ? g.pop : g.mu, "left"); });
      for (let i = 0; i < Math.ceil(k - 1e-6); i++) { const e = ease.outExpo(clamp((t - T0 - 0.3 - (i / most) * 1.1) / 0.35)), x = o.x + iw * i; if (e <= 0) continue; fxClip(c, x, yi - iw, iw * Math.min(1, k - i), iw * 2, (c) => fxA(c, e, (c) => fxProp(c, o.img, x + iw / 2, yi + iw * 0.45 + 24 * (1 - e), iw * 0.9, on ? g.pop : g.mu))); } }); },
  // 图标带两三个字，念到一个出一个：第一个先在中间，后面的来了它就缩小往上让。d = [[字, 图标]]；o.ats 每个几秒出，不写就每 1.1 秒一个
  图标带字: (c, d, o, t) => { const g = PG(), n = d.length, A = o.ats || d.map((_, i) => i * 1.1), cx = o.x + o.w / 2, cy = o.y + o.h / 2, gap = Math.min(220, o.h / n), idx = d.reduce((a, _, i) => (t >= A[i] ? i : a), -1); if (idx < 0) return; const pos = (i, m) => { const sh = m ? 1 - Math.min(0.32, 0.14 * m) : 1; return [cx + (i - m / 2) * Math.min(230, o.w * 0.13), cy + (i - m / 2) * gap, sh]; }, k = idx ? ease.io(clamp((t - A[idx]) / 0.5)) : 1;
    for (let i = 0; i <= idx; i++) { const p = pos(i, idx), q = i < idx ? pos(i, idx - 1) : p, x = lerp(q[0], p[0], k), y = lerp(q[1], p[1], k), z = 116 * lerp(q[2], p[2], k), e = ease.outExpo(clamp((t - A[i] - (i ? 0.14 : 0)) / 0.5)), [s, im] = d[i], tw = fxW(c, s, z), ih = z * 1.75, L = x - (tw + ih + 26) / 2; fxA(c, e, (c) => { fxProp(c, im || o.img, L + ih / 2 - 50 * (1 - e), y + ih / 2, ih, g.ac); fxT(c, s, L + ih + 26 + 30 * (1 - e), y, z, i === idx ? g.fg : palA(g.fg, 0.72), "left"); }); } },
});
const FX_USE = {
"in": {"贴镜缩位":"一段的开头，主角自带气势登场","弹性升起":"人物、产品从下方站上来","侧滑减速":"从最近的画外进，最通用","圆点长开":"接住上一镜的一个小点或图标","遮罩上推":"图表、截图安静地进","光标条扫开":"标题、表头、一句结论","翻牌展开":"卡片揭晓，答案翻出来","错向拼合":"长图、海报、几张图拼一张","纸张叠落":"资料、文档、新闻一份份来","画线成框":"流程图节点、界面局部","像素成形":"讲生成、清晰度、数字化","条带扫开":"节奏快的素材开场","故障闪现":"出错、风险、反转","撕纸贴上":"人物介绍、旧资料、轻松段落","扇形展开":"一组里挑一个","聚光照出":"悬念、关键人物、谜底","网格翻开":"图片墙、多素材合集","斜面滑入":"手机、网页、界面截图","弹跳落地":"有分量的东西落下来：产品、结论、价格","鼓面弹平":"弹窗、警告、界面突然贴到眼前","文件夹抽出":"翻出一份报告、财报、公告"},
"out": {"掉落出画":"被淘汰、被否定","整页上推":"讲完一页，往下翻","左右拆开":"从中间让出下一个主角","收成色块":"下一镜从这个色块长出来","合拢成线":"线留下来，接时间轴或分隔线","缩到角落":"先放着，后面还要对照","虚化当底":"原地变背景，上面出标题","压暗当底":"原地变背景，上面出数据","像素消散":"消失、过期、被替代","甩出画外":"节奏快，马上换下一个","吸入一点":"汇总、归到一个工具里","渐变黑场":"整条视频的最后一镜，默认用它","光标条扫走":"标题退场，和扫开配对"},
"cut": {"圆形扩散":"从刚讲到的那个点扩开","字形穿越":"换大章节，穿过关键词","斜条扫屏":"换话题，节奏快","格子翻页":"一组素材换成另一组","横向甩镜":"并列的下一个、同一条线上往前","推进一点":"从全局钻进一个细节","拉成卡片墙":"原来它只是很多个里的一个","前景遮挡":"用和内容有关的东西挡一下换镜","叠纸上推":"资料、文档一页盖一页","主体留下换背景":"同一个人或产品，换场景","分屏滑开":"先并排对比，再进入第二个","百叶条":"两张同构图画面的前后对比","框长成下一镜":"点一个按钮、标签，进入它的内容","翻页":"故事、历史、翻到下一章","波形扭曲":"回忆、梦境、声音相关","立体翻格":"一面换成另一面、旧版换新版、大反转","网点推进":"换到下一段，中间的字一直读得清","主角带去下一镜":"两镜讲同一个人或产品，主角不走，新画面从身后长出来（要抠像）","后退才看见全貌":"讲完一个，才发现它只是其中一块、一扇窗、一台电视","画面里的动作当转场":"讲拍照、作品、案例，按下快门换下一张"},
"text": {"逐字升起":"主标题，通用","放大落定":"最重的一句结论","反白逐块":"并列短词、参数名","空心填实":"从没有到有、进度","中英叠排":"术语、专有名词（下面有小字，备注了才用）","大数字小单位":"价格、时长、数量","左右立字":"人物或产品在中间，两边立字","竖排标题":"人文、历史、章节","贴片标题":"新闻、资料、小标题","撕纸标签":"轻松吐槽、人物标签","扫光点亮":"品牌、产品名","上下合拢":"对撞、结合、反转","打字光标":"提示词、指令、搜索","错落弹字":"活泼情绪词","数字翻牌":"价格、日期、倒计时","旧词翻新词":"改名、升级、观点纠正（写法：旧词|新词）","主体压字":"超大字垫在人物或产品后面","高速冲入":"讲速度、效率，或节奏突然加快","故障换字":"出错后变好、旧说法被推翻（写法：旧词|新词）","遮罩错推":"干净利落的标题","立体翻字":"揭晓答案、公布名字","粒子聚字":"从无到有、大量数据凝成一个结果","句中开窗":"话说到一半露出画面，再放大成全屏（写法：前半句|后半句）","译文盖行":"引用外文原句，当场换成中文（写法：原文|译文）","盖章":"下判断：假的、取消、已通过","拆词细讲":"一个难词拆成两半，先讲其中一半（写法：先放一边的|接着要讲的）","缩写展开":"解释缩写，字母各自长成完整的词（写法：Pan|Tilt|Zoom）","划掉改字":"反转、吐槽，原话留着看怎么改（写法：原句|划掉的字|改成）","字演自己的意思":"只有一个形容词最重要（写法：词|变大、变弱、去除、拉开）","大字退成标注":"年份、章名先亮相，再缩到角上当标注"},
"cloud": {"中心分层":"一个概念带出很多关键词","词云收拢":"说了很多，其实就是一个词","环形旋转":"概念多、信息包围","弹幕横流":"很多人在说、观众反应","评论堆叠":"用户评论、聊天记录","放大镜扫过":"一堆里找到那一个","词填字形":"很多功能组成一个产品","节点连线":"一个工具连着很多能力","气泡围绕":"人群的想法、需求","词墙点亮":"逐个排查，最后定住一个","液滴相融":"几样东西合成一个，最多 6 个词","窗口叠满":"同一件事没完没了：报错、弹窗、广告、通知"},
"data": {"灰柱一亮":"几个里突出一个","横条竞长":"排名、跑分","饼图张开":"占比","人形计数":"百分之多少的人","算式逐项":"成本、省多少钱怎么算","折线推末段":"趋势，重点看最近","圆面积对比":"体量差距很大","表格十字定位":"参数表里找一格","时间轴游标":"版本迭代、发展史","堆叠分段":"时间、预算怎么分","圆环进度":"两三个完成度、得分","数字此消彼长":"一个涨一个跌","快慢赛跑":"比生成速度、等待时间（传真实秒数）","头像跑线":"某个人或产品一下子冲高、跌下来","涨跌染色":"同一条线上，先跌了哪段又涨了哪段","区间点名":"两条线对比，指出哪一段、因为什么","流程接龙":"先做甲，再做乙，最后得到丙","抽行浮起":"从一张表里抽出要讲的那行，数字留在旁边","逐月回本":"花一笔钱，几个月省回来","人群换色":"很多人从这边换到那边：换工具、口碑反转","投钱出钱":"同样的钱投进两种做法，回来的差多少","关卡变红":"流程没走、审核没过，被拦下来","拆层传导":"一样东西分几层，热量、数据怎么一层层传","零件喊话":"几个需求抢同一份预算、时长、空间","小人走到那格":"第几天、第几档、排到哪：一条数据上走到那格","图标计数":"差多少一眼看出：一个图标代表一份","图标带字":"两三个并列的原因、成本、步骤，念到谁谁出来","实物就是图表":"占比，直接从实物上切走一块","摞给你看":"金额、数量没感觉，换成一摞实物","数字长在画面里":"卖掉多少、少了多少，数字写在空出来的地方","把零写全":"几百亿和几十亿放一起，长短自己说话","同一格换数":"预期和实际、原价和现价，位置不动只换数","先留空再填":"全片最重要的一个数"},
"act": {"长文急停":"念到报道、合同、公告里的一句，停在原文那两行","从一叠里抽一页":"出处很厚、认真查过，抽出一页给人看","圆光圈出来":"照片、界面里只看一处，再移到下一处","同图只改一处":"两种做法只差一步，图不动，只换那一格","讲到谁谁亮":"几样东西轮着讲、参数很多，念到谁谁亮","左边原因右边结果":"调一个参数，画面跟着变","打开外壳":"讲内部构造、里面有什么、少了什么","规则演一遍":"规定、门槛、流程，谁能过谁被拦","旧信息褪淡让位":"一屏说到第二层意思，不清场，直接出结论","字贴着东西的角度":"年份、数量、型号，像本来就写在桌上","人名贴着人走":"照片、实拍里介绍人","实拍让出半边":"实拍不想断，又要讲图表","顺着一条线走":"步骤、关系、时间，一站一站讲","老画面回来":"回答开头的问题，全片收尾","翻牌揭穿":"标价和真相、说法和事实","借它自己的样子":"讲游戏、软件、手机，用它自己的界面说话","词贴脸旁": "人还在说话，冒出一个生词，不切走", "侧栏逐条": "真人镜头里说两三条，说一条出一条", "标签贴着面走": "产品、界面上几处一个个点名，镜头在动", "数字卡换数": "连着报几个数，版式不变只换数", "总图反复回来": "超过三步或三个对象，一直告诉观众讲到哪了", "生词铺开拆讲": "解释一个词，拆成两半先讲后半个", "色块带出数字": "数很大，让位数自己说话", "译文从原文拉出": "外文报道、文件，摆出原文再给译文"},
"bg": {"细网格":"默认，AI 工具和教程","光带灰雾":"严肃、行业分析","纸纹":"资料、历史、人文","流动渐变":"生活、产品、口播画框外","淡大字":"有明确主题词的一段","角标点阵":"参数、原理","斜色带":"节奏快、对比","星空地平线":"未来、科技概念","等高线":"安静的信息页","几何拼贴":"人物、观点、杂志感","同类物散落":"品类介绍（传 icon 换图案）","聚光台面":"单个产品、单个人物","视差纵深":"需要纵深感的标题页、章节页","虚焦年份":"按年份讲的一段，数字退到后面","原文压底":"引用报道、公告、规定，后面真有一篇","实拍染色":"有相关实拍，要在上面放数据或字","展厅巨字":"介绍一件产品，名字立在它身后","灯管反光地":"开场、收尾、一个主角亮相","弧线航迹":"讲走势、起落、一段旅程的章节页","方格色圆":"拆解功能、讲原理，浅底最好看","灰带取景":"参数、镜头、规格","旧纸拼贴":"历史、观点，配黑白抠图","锋面对切":"两方对立的章节页，只放几秒","同图虚化":"竖图、小图、截图放不满屏时","图墙慢移":"很多作品、很多案例","放射速度线":"对峙、冲击的一两秒","题材地平":"食品、地方、自然；传 icon 换成本题的东西","年份在背后翻":"讲几年里的变化，年份在后面往上翻"},
"link": {"一点散开":"接下来要讲的几项，先排出来再逐个点亮","图形变身":"同一个东西的几种形态：文字、图片、视频","沿线带字":"从上一镜的点走到下一镜的点，顺路带一句话"}
};
// 按用途找（规则 0.6）：先想清这一镜要干什么，再从这几组里挑；一个动效可以在几组里。没列进来的是通用款，按类别找
const FX_FOR = {
  摆证据: ["in/纸张叠落", "in/文件夹抽出", "in/撕纸贴上", "in/斜面滑入", "in/错向拼合", "in/遮罩上推", "in/聚光照出", "text/译文盖行", "text/贴片标题", "text/盖章", "cloud/放大镜扫过", "cloud/词墙点亮", "cloud/评论堆叠", "cloud/弹幕横流", "cloud/窗口叠满", "data/抽行浮起", "data/表格十字定位", "cut/叠纸上推", "act/长文急停", "act/从一叠里抽一页", "act/圆光圈出来", "act/人名贴着人走", "act/字贴着东西的角度", "act/翻牌揭穿", "act/译文从原文拉出"],
  讲原理: ["in/画线成框", "in/像素成形", "text/拆词细讲", "text/缩写展开", "text/空心填实", "text/打字光标", "cloud/节点连线", "cloud/中心分层", "cloud/词填字形", "cloud/液滴相融", "data/流程接龙", "data/关卡变红", "data/拆层传导", "data/时间轴游标", "link/图形变身", "link/一点散开", "cut/推进一点", "act/同图只改一处", "act/讲到谁谁亮", "act/左边原因右边结果", "act/打开外壳", "act/规则演一遍", "act/旧信息褪淡让位", "act/顺着一条线走", "act/借它自己的样子", "act/词贴脸旁", "act/侧栏逐条", "act/标签贴着面走", "act/生词铺开拆讲", "act/总图反复回来"],
  报数字: ["text/大数字小单位", "text/数字翻牌", "data/算式逐项", "data/灰柱一亮", "data/横条竞长", "data/人形计数", "data/图标计数", "data/小人走到那格", "data/人群换色", "data/饼图张开", "data/堆叠分段", "data/圆环进度", "data/折线推末段", "data/头像跑线", "data/涨跌染色", "data/逐月回本", "out/压暗当底", "data/实物就是图表", "data/摞给你看", "data/数字长在画面里", "data/先留空再填", "act/实拍让出半边", "act/数字卡换数", "act/色块带出数字"],
  作对比: ["data/圆面积对比", "data/数字此消彼长", "data/快慢赛跑", "data/区间点名", "data/投钱出钱", "data/零件喊话", "text/旧词翻新词", "text/故障换字", "text/上下合拢", "in/翻牌展开", "in/扇形展开", "cut/分屏滑开", "cut/百叶条", "cut/立体翻格", "cut/主体留下换背景", "out/掉落出画", "data/把零写全", "data/同一格换数", "text/划掉改字", "act/翻牌揭穿", "act/同图只改一处"],
  换镜头: ["cut/圆形扩散", "cut/字形穿越", "cut/斜条扫屏", "cut/格子翻页", "cut/横向甩镜", "cut/推进一点", "cut/拉成卡片墙", "cut/前景遮挡", "cut/叠纸上推", "cut/主体留下换背景", "cut/分屏滑开", "cut/百叶条", "cut/框长成下一镜", "cut/翻页", "cut/波形扭曲", "cut/立体翻格", "cut/网点推进", "link/沿线带字", "link/一点散开", "link/图形变身", "out/收成色块", "out/合拢成线", "out/缩到角落", "out/左右拆开", "out/吸入一点", "in/圆点长开", "text/句中开窗", "cut/主角带去下一镜", "cut/后退才看见全貌", "cut/画面里的动作当转场", "act/老画面回来", "act/顺着一条线走", "text/大字退成标注"],
};
// 库里的动效用户都认可，全部能直接用（没有“还没挑”这一档）。以后真有要用户先看的，才临时写进来
const FX_NEW = [];
