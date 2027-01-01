// MG 动效组件（规则见 00 文档 5.5）。全部只依赖 t，可任意跳帧。放在 engine.js 之后加载。
// 微动：给布局松散的用（单独漂着、前后叠放、错落的图、道具、背景）；并列、对齐的和表格要加就很轻；字幕不用。t0 = 入场落定的时刻，之后 0.8 秒内慢慢动起来。
//   const [dx, dy, rot] = wiggle(t, 种子, { ax: 4, ay: 8, per: 3, rot: 0, t0 })   每个图层用不同种子；rot 单位是度，只给小道具
function wiggle(t, seed, o = {}) {
  const { ax = 4, ay = 8, per = 3, rot = 0, t0 = 0 } = o, k = ease.io(clamp((t - t0) / 0.8)), w = (2 * Math.PI) / per;
  const n = (s) => 0.72 * Math.sin(w * t + s * 12.99) + 0.28 * Math.sin(w * 1.63 * t + s * 78.23);
  return [ax * k * n(seed + 0.31), ay * k * n(seed + 0.67), rot * k * n(seed + 0.13)];
}
// 抠像 / 道具入场：从画外冲进来，带运动模糊拖影。返回偏移，配合 blurDraw 使用
const slideIn = (t, t0, dx, dy, dur = 0.9) => { const k = 1 - ease.outExpo(clamp((t - t0) / dur)); return [dx * k, dy * k]; };
// 运动模糊：draw(c, tt) 按时刻 tt 画一遍；在一帧的快门里取 n 份平均。只在快速移动时用，静止时传 n = 1。铺满画面的背景传 opaque = true，暗部不出色块
function blurDraw(ctx, t, draw, n = 8, shutter = 1 / 40, opaque = false) {
  if (n <= 1) return draw(ctx, t);
  const cv = ctx.canvas, L = (blurDraw.L = blurDraw.L || document.createElement("canvas")), A = (blurDraw.A = blurDraw.A || document.createElement("canvas"));
  for (const x of [L, A]) if (x.width !== cv.width || x.height !== cv.height) { x.width = cv.width; x.height = cv.height; }
  const l = L.getContext("2d"), a = A.getContext("2d"); a.setTransform(1, 0, 0, 1, 0, 0); a.clearRect(0, 0, A.width, A.height); a.globalCompositeOperation = opaque ? "source-over" : "lighter";
  for (let i = 0; i < n; i++) { l.setTransform(1, 0, 0, 1, 0, 0); l.clearRect(0, 0, L.width, L.height); l.save(); draw(l, t - shutter * (i / (n - 1) - 0.5)); l.restore(); a.globalAlpha = opaque ? 1 / (i + 1) : 1 / n; a.drawImage(L, 0, 0); }
  ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.drawImage(A, 0, 0); ctx.restore();
}
// 大字逐字升起：每个字从自己的遮罩里推上来，错开 step 秒
function charsUp(ctx, txt, x, y, size, col, t, t0, step = 0.07, font = HUA) {
  ctx.save(); ctx.font = `${size}px ${font}`; ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillStyle = col; let cx = x;
  for (const [i, ch] of [...txt].entries()) {
    const w = ctx.measureText(ch).width, k = ease.outExpo(clamp((t - t0 - i * step) / 0.7));
    if (k > 0) { ctx.save(); ctx.beginPath(); ctx.rect(cx - size * 0.12, y - size * 0.62, w + size * 0.24, size * 1.24); ctx.clip(); ctx.fillText(ch, cx, y + size * 1.2 * (1 - k)); ctx.restore(); }
    cx += w;
  }
  ctx.restore();
}
// 标签：先弹出小色块，再向右拉开成底板，文字从左往右露出
function tagIn(ctx, txt, x, y, size, bg, fg, t, t0, font = size < 90 && HUA === DA ? XIAO : HUA) {
  if (t < t0) return; ctx.save(); ctx.font = `${size}px ${font}`; ctx.textBaseline = "middle"; ctx.textAlign = "left";
  const W0 = ctx.measureText(txt).width + size * 0.8, h = size * 1.4, a = ease.outBack(clamp((t - t0) / 0.25)), b = ease.outExpo(clamp((t - t0 - 0.2) / 0.6)), w = lerp(h * 0.3, W0, b);
  ctx.beginPath(); ctx.roundRect(x, y - (h / 2) * a, w, h * a, 12); ctx.fillStyle = bg; ctx.fill(); ctx.clip(); ctx.fillStyle = fg; ctx.fillText(txt, x + size * 0.4 - 40 * (1 - b), y + size * 0.04); ctx.restore();
}

// ---------- 摄像机（规则见 00 文档 7.2）----------
// 把一段内容铺在一张大画布上，镜头在上面走。keys：[{ t, x, y, z, r, stop, live }]，x / y 是镜头对准的画布位置，z 缩放，r 度
//   stop: true 在这里停稳；不写就是匀滑经过，不停顿。live: true（只给第一个）一切进来镜头就已经在动，不从静止起步
function camAt(keys, t) {
  const n = keys.length, v = (i, p) => (p === "z" ? Math.log(keys[i].z ?? 1) : keys[i][p] ?? 0), out = {};
  if (t <= keys[0].t) return { x: v(0, "x"), y: v(0, "y"), z: Math.exp(v(0, "z")), r: v(0, "r") };
  let i = 0; while (i < n - 2 && t > keys[i + 1].t) i++;
  const h = keys[i + 1].t - keys[i].t, u = clamp((t - keys[i].t) / h), d = (j, p) => (v(j + 1, p) - v(j, p)) / (keys[j + 1].t - keys[j].t);
  // 经过点的速度取前后两段的调和平均：方向反了就归零，不会冲过头
  const m = (j, p) => { if (j === 0) return keys[0].live ? 1.8 * d(0, p) : 0; if (j === n - 1 || keys[j].stop) return 0; const a = d(j - 1, p), b = d(j, p); return a * b <= 0 ? 0 : (2 * a * b) / (a + b); };
  for (const p of ["x", "y", "z", "r"]) out[p] = (2 * u ** 3 - 3 * u * u + 1) * v(i, p) + (u ** 3 - 2 * u * u + u) * h * m(i, p) + (3 * u * u - 2 * u ** 3) * v(i + 1, p) + (u ** 3 - u * u) * h * m(i + 1, p);
  out.z = Math.exp(out.z); return out;
}
// 按镜头画一层：depth 1 = 主画面，< 1 = 远处（动得慢），> 1 = 前景（动得快）。标题、图例、字幕不要包进来，直接画在屏幕上
function camLayer(c, cam, depth, draw) {
  c.save(); c.translate(W / 2, H / 2); c.rotate((cam.r * Math.PI) / 180); const s = Math.pow(cam.z, depth); c.scale(s, s); c.translate(-cam.x * depth, -cam.y * depth); draw(c); c.restore();
}
// 镜头速度（像素/秒，按画面边缘算），大于 900 时给 blurDraw 开运动模糊
function camSpeed(keys, t) { const e = 1 / 60, a = camAt(keys, t - e), b = camAt(keys, t + e); return (Math.hypot(b.x - a.x, b.y - a.y) * b.z + Math.abs(Math.log(b.z / a.z)) * W / 2) / (2 * e); }
// 景深：离镜头中心越远越虚。返回模糊像素，用法 c.filter = `blur(${camBlur(cam, x, y)}px)`；拉到全景时自动变清楚
const camBlur = (cam, x, y, max = 7) => max * ease.io(clamp((Math.hypot(x - cam.x, y - cam.y) * cam.z - W * 0.42) / (W * 0.5))) * clamp((cam.z - 0.6) / 0.25);
// 图层拆开（规则见 7.3）：一张平面图拆成前后几层再合上。layers = [从后到前的画法 (c, w, h)]，k 0 = 合着，1 = 拆开
function layerSplit(c, layers, x, y, w, h, k, { gap = 0.42, skew = 0.16, scale = 0.62 } = {}) {
  const n = layers.length;
  layers.forEach((fn, i) => { const o = (i - (n - 1) / 2) * gap * w * k, s = lerp(1, scale, k); c.save(); c.translate(x + w / 2 + o, y + h / 2); c.transform(s * lerp(1, 0.72, k), s * skew * k, 0, s, 0, 0); c.translate(-w / 2, -h / 2); fn(c, w, h, k); c.restore(); });
}
