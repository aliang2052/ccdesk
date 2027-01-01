// 重点高亮（规则见 00 文档 3.4）。默认只是放大一下、亮起来；另外几种按内容挑。看效果双击 动效库.html。
// 用法：场景其他内容都画完、字幕和小圆窗还没画时调用：
//   if (!popHL(ctx, t, t0, t1, one, PAL.pop, [x, y, w, h], { way: "放大", dim: 0 })) one(ctx);
//   one = (c) => 画重点(c)，只能画到参数 c 上。没到时间或已经讲完时返回 false，这时自己照常画。
//   t0 = 念到重点的时刻，t1 = 讲完的时刻（之后 0.3 秒退回普通样子）；box 是重点的范围。只依赖 t，可任意跳帧。
//   over: true  底下已经有原样、重点是盖在上面的放大版时用（页面局部放大），整层淡入淡出
//   zoom 放大多少（放大默认 0.12，其他默认 0）；dim 四周压暗多少（默认 0，不压暗）；glow 光晕强度；ink 涂抹时字的颜色；pad 画框、划线离重点多远
const HL_USE = {
  放大: "默认。数字、卡片、标签，原地放大一下就稳住",
  画框: "页面里的按钮、参数、一行字，框自己描一圈",
  划线: "价格、关键词，字下面划一道",
  涂抹: "长句、文章里的几个字，像荧光笔划过",
  退灰: "同类里只留一个，其他褪成灰，它不动",
  虚化: "素材、录屏、人物，四周变虚，像镜头对焦",
  砸下: "全片最重的一句，从大砸到位，一片最多 1 次",
  扫光: "品牌、产品首次亮相，一道光扫过，一片最多 1 次，平时不用",
};
// 先判断关系和时长，再选做法（规则 3.4）。rel：单个 / 对比 / 并列 / 旧到新 / 挑一个；sec：从念到重点到讲完有几秒
//   hlPlan("对比", 1.4) → { way, 主角, 陪衬, 时长 }
const HL_REL = {
  单个: { way: "放大", 主角: "放大高亮一下", 陪衬: "四周压暗约 35%" },
  对比: { way: "放大", 主角: "对抗色，放大高亮", 陪衬: "先出场，不放大不发光；念到它只恢复清楚，主角一直最大最亮" },
  并列: { way: "放大", 主角: "念到谁谁亮，用同一种做法", 陪衬: "没念到的压暗，念完全部一起恢复，不分高低" },
  旧到新: { way: "放大", 主角: "新的接过旧的位置，再放大一下", 陪衬: "旧的褪灰缩小，留着能看见" },
  挑一个: { way: "退灰", 主角: "不动，保留颜色", 陪衬: "其他一起褪灰" },
};
const hlLen = (sec) => (sec < 1 ? "短" : sec <= 3 ? "中" : "长");
const HL_LEN = { 短: "1 秒以内：只放大，不画框不划线", 中: "1–3 秒：放大，或按内容换画框、划线、涂抹、退灰", 长: "3 秒以上：先亮 1.4 秒，再把压暗和光晕收掉六成，重点留着颜色；之后靠慢推镜或讲到下一处细节，不重复放大" };
const hlPlan = (rel, sec, way) => { const r = HL_REL[rel], len = hlLen(sec); if (!r) throw new Error("没有这种关系：" + rel); return { ...r, way: len === "短" && rel !== "挑一个" ? "放大" : way || r.way, 时长: HL_LEN[len] }; };
// 念完很快就切走的重点：提前一点亮，并且不缩回去，亮着跟画面一起走。word 念到的秒数，end 画面开始移走的秒数；first 这一组的第一个；from 最早能亮的时刻（画面停稳之后）
//   hlWhen(187.37, 188.2, { first: true }) → { t0, stay }。stay 为 true：t1 填到画面走完之后，高亮跟着画面一起移走。揭晓答案、报数字的不要用，会剧透
const hlWhen = (word, end, { first = false, from = -1e9 } = {}) => { const need = first ? 1.5 : 1.3, lead = Math.max(0, Math.min(first ? 0.6 : 0.35, need - (end - word))), t0 = Math.max(from, word - lead); return { t0, stay: end - word < need + 0.3 }; };
// 弱化陪衬：把已经画好的一块变灰变暗。u 0–1；模型生成的效果画面传 gray: false，只压暗不改色
function hlWeak(ctx, [x, y, w, h], u, { gray = true, dark = 0.45, r = 14 } = {}) {
  if (u <= 0.002) return; const cv = ctx.canvas, B = (hlWeak.b = hlWeak.b || document.createElement("canvas")); if (B.width !== cv.width || B.height !== cv.height) { B.width = cv.width; B.height = cv.height; }
  const b = B.getContext("2d"); b.clearRect(0, 0, B.width, B.height); b.drawImage(cv, 0, 0);
  ctx.save(); ctx.beginPath(); ctx.roundRect(x, y, w, h, r); ctx.clip(); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.globalAlpha = 1; ctx.filter = `${gray ? `grayscale(${0.85 * u}) ` : ""}brightness(${1 - dark * u})`; ctx.drawImage(B, 0, 0); ctx.restore();
}
function popHL(ctx, t, t0, t1, draw, col, [bx, by, bw, bh], opt = {}) {
  const way = opt.way || "放大"; if (!HL_USE[way]) throw new Error("没有这种高亮：" + way);
  const cl = (v) => Math.max(0, Math.min(1, v)), eo = (v) => 1 - Math.pow(1 - cl(v), 3), io = (v) => { v = cl(v); return v * v * (3 - 2 * v); };
  const out = 1 - io((t - t1) / 0.3), on = eo((t - t0) / 0.3) * out; if (t <= t0 || on <= 0.002) return false;
  const cv = ctx.canvas, layer = (k) => {
    const L = (popHL[k] = popHL[k] || document.createElement("canvas"));
    if (L.width !== cv.width || L.height !== cv.height) { L.width = cv.width; L.height = cv.height; }
    const c = L.getContext("2d"); c.setTransform(1, 0, 0, 1, 0, 0); c.globalAlpha = 1; c.globalCompositeOperation = "source-over"; c.filter = "none"; c.clearRect(0, 0, L.width, L.height); return c;
  };
  const m = ctx.getTransform(), px = Math.hypot(m.a, m.b), sec = t1 - t0, q = sec < 1 ? 0.6 : 1, a = (t - t0) / q;   // 短于 1 秒：动作整体快四成
  const rest = sec > 3 ? 1 - 0.6 * io((t - t0 - 1.4) / 0.8) : 1;                       // 长于 3 秒：亮完把四周放回来，重点留着颜色
  // 大小：放大 = 0.3 秒到顶，再用 0.45 秒收回一半稳住；砸下 = 从大落到位
  const z = opt.zoom ?? (way === "放大" ? 0.12 : 0), k = way === "砸下" ? 1 + 0.45 * (1 - cl(a / 0.16) ** 2) : 1 + z * eo(a / 0.3) * (1 - 0.5 * io((a - 0.3) / 0.45)) * out;
  const A = layer("a"); A.setTransform(m); A.translate(bx + bw / 2, by + bh / 2); A.scale(k, k); A.translate(-bx - bw / 2, -by - bh / 2); A.save(); draw(A); A.restore();
  // 四周
  const dim = (opt.dim ?? 0) * on * rest, soft = way === "退灰" ? `grayscale(${on})` : way === "虚化" ? `blur(${7 * px * on * rest}px)` : "";
  ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0);
  if (soft) { const B = layer("b"); B.drawImage(cv, 0, 0); ctx.globalAlpha = 1; ctx.filter = soft; ctx.drawImage(B.canvas, 0, 0); ctx.filter = "none"; }
  ctx.fillStyle = `rgba(4,6,10,${dim})`; ctx.fillRect(0, 0, cv.width, cv.height);
  // 光晕：只有一层，平稳亮起，不闪
  const glow = opt.glow ?? { 放大: 0.4, 砸下: 0.45, 扫光: 0.4 }[way] ?? 0;
  if (glow > 0) {
    const G = layer("g"); G.drawImage(A.canvas, 0, 0); G.globalCompositeOperation = "source-in"; G.fillStyle = col; G.fillRect(0, 0, cv.width, cv.height);
    ctx.globalCompositeOperation = "screen"; ctx.globalAlpha = glow * on * rest; ctx.filter = `blur(${26 * px}px)`; ctx.drawImage(G.canvas, 0, 0); ctx.filter = "none"; ctx.globalCompositeOperation = "source-over";
  }
  const w = cl((a - 0.12) / 0.55);
  if (way === "扫光" && w > 0 && w < 1) {
    const band = Math.max(60, bw * 0.16), x = bx - band * 2 + (bw + band * 4) * w, g = A.createLinearGradient(x - band, by, x + band, by + bh * 0.35);
    g.addColorStop(0, "rgba(255,255,255,0)"); g.addColorStop(0.5, "rgba(255,255,255,.9)"); g.addColorStop(1, "rgba(255,255,255,0)");
    A.globalCompositeOperation = "source-atop"; A.fillStyle = g; A.fillRect(bx - 200, by - 200, bw + 400, bh + 400);
  }
  ctx.globalAlpha = opt.over ? on : way === "砸下" ? cl(a / 0.08) : 1; ctx.drawImage(A.canvas, 0, 0); ctx.restore();
  // 线条
  const p = io((a - 0.05) / 0.45), pad = opt.pad ?? (way === "画框" ? 0 : 14);
  if (way === "画框") { const r = opt.r ?? 12, X = bx - pad, Y = by - pad, w = bw + pad * 2, h = bh + pad * 2, len = 2 * (w + h); ctx.save(); ctx.globalAlpha *= out; ctx.strokeStyle = col; ctx.lineWidth = opt.lw ?? 7; ctx.lineCap = "round"; if (p < 1) ctx.setLineDash([len * p, len * 2]); ctx.beginPath(); ctx.roundRect(X, Y, w, h, r); ctx.stroke(); ctx.restore(); }
  if (way === "划线" && p > 0) { const y = by + bh + pad; ctx.save(); ctx.globalAlpha *= out; ctx.strokeStyle = col; ctx.lineWidth = opt.lw ?? 12; ctx.lineCap = "round"; ctx.beginPath(); ctx.moveTo(bx, y); ctx.lineTo(bx + bw * p, y); ctx.stroke(); ctx.restore(); }
  if (way === "涂抹" && p > 0) {
    const G = layer("g"); G.drawImage(A.canvas, 0, 0); G.globalCompositeOperation = "source-in"; G.fillStyle = opt.ink || "#111"; G.fillRect(0, 0, cv.width, cv.height);
    ctx.save(); ctx.globalAlpha *= out; ctx.beginPath(); ctx.rect(bx - pad, by - pad / 2, (bw + pad * 2) * p, bh + pad); ctx.clip(); ctx.fillStyle = col; ctx.fillRect(bx - pad, by - pad / 2, bw + pad * 2, bh + pad); ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.drawImage(G.canvas, 0, 0); ctx.restore();
  }
  return true;
}
