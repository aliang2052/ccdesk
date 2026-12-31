// 缓动曲线（规则见 00 文档 5.4）。放在 engine.js 之后、motion.js 之前加载；看效果双击 动效库.html。
// 30 条公式和名字照 https://easings.net/zh-cn ，去掉前缀 ease：easeOutQuart → ease.outQuart。旧名字 in / out / io 就是 Cubic，outBack 沿用模板原来的回弹量。
//   easeTone(语气, 动作, 字每秒)         → { ease, dur }    按台词挑曲线和时长；动作：进 / 移 / 出
//   easeHit(关键词秒, 曲线名, 时长, 对准) → 开始秒          让“到位”或“最快”那一刻落在关键词上
//   fxIn / fxOut / fxCut 的 o.ease 换主曲线；花字、词云、数据的 o.ease 换曲线，o.rate 整体加快或放慢（1.3 = 快三成）
{
  const { pow, sin, cos, sqrt, PI } = Math, IO = (f) => (x) => (x < 0.5 ? f(2 * x) / 2 : 1 - f(2 - 2 * x) / 2), flip = (f) => (x) => 1 - f(1 - x);
  const put = (n, f, out = flip(f), io = IO(f)) => Object.assign(ease, { ["in" + n]: f, ["out" + n]: ease["out" + n] || out, ["inOut" + n]: io });
  put("Sine", (x) => 1 - cos((x * PI) / 2)); put("Quad", (x) => x * x); put("Cubic", (x) => x ** 3); put("Quart", (x) => x ** 4); put("Quint", (x) => x ** 5);
  put("Expo", (x) => (x <= 0 ? 0 : pow(2, 10 * x - 10))); put("Circ", (x) => 1 - sqrt(1 - x * x));
  const c1 = 1.70158, c2 = c1 * 1.525; put("Back", (x) => (c1 + 1) * x ** 3 - c1 * x * x, undefined, IO((x) => (c2 + 1) * x ** 3 - c2 * x * x));
  const el = (x) => (x <= 0 ? 0 : x >= 1 ? 1 : -pow(2, 10 * x - 10) * sin(((x * 10 - 10.75) * 2 * PI) / 3)); put("Elastic", el, undefined, IO((x) => (x <= 0 ? 0 : x >= 1 ? 1 : -pow(2, 10 * x - 10) * sin(((10 * x - 11.125) * 2 * PI) / 4.5))));
  const bo = (x) => (x < 1 / 2.75 ? 7.5625 * x * x : x < 2 / 2.75 ? 7.5625 * (x -= 1.5 / 2.75) * x + 0.75 : x < 2.5 / 2.75 ? 7.5625 * (x -= 2.25 / 2.75) * x + 0.9375 : 7.5625 * (x -= 2.625 / 2.75) * x + 0.984375); put("Bounce", flip(bo), bo);
  ease.linear = ease.lin;
}
// 会冲过头或来回弹的：只给位移和缩放用，不给透明度、颜色、裁切、转场
const EASE_SPRING = /Back|Elastic|Bounce/;
// 每条曲线的脾气：arrive 第一次走到 95% 的位置（眼睛觉得“到了”），fast 最快的位置
const EASE_AT = {};
const easeAt = (n) => EASE_AT[n] || (EASE_AT[n] = (() => { const f = ease[n]; if (!f) throw new Error("没有这条曲线：" + n); let arrive = null, fast = 0, v = 0; for (let i = 0; i <= 1000; i++) { const x = i / 1000; if (arrive == null && f(x) >= 0.95) arrive = x; if (i < 1000) { const d = f(x + 0.001) - f(x); if (d > v + 1e-9) { v = d; fast = x; } } } return { arrive, fast }; })());
const easeHit = (word, n, dur, at = "到位") => word - dur * (at === "最快" ? easeAt(n).fast : easeAt(n).arrive);

// 语气 → 曲线和时长（秒）。时长按 5.6 字/秒定（一期实测 135 条字幕的中位数），easeTone 会按这一句的实际语速缩放
const EASE_TONE = {
  平叙: { 进: ["outCubic", 0.6], 移: ["inOutCubic", 0.9], 出: ["inCubic", 0.4], 听: "正常讲解，不抢话" },
  列举: { 进: ["outQuart", 0.4], 移: ["inOutQuart", 0.6], 出: ["inQuad", 0.25], 听: "一连串名字、步骤，说得快" },
  强调: { 进: ["outExpo", 0.45], 移: ["inOutQuint", 0.7], 出: ["inQuart", 0.3], 听: "咬字重、句子短，下结论" },
  揭晓: { 进: ["outQuint", 0.7], 移: ["inOutExpo", 1.2], 出: ["inExpo", 0.5], 听: "先铺垫，再报答案或数字" },
  舒缓: { 进: ["outSine", 1.0], 移: ["inOutSine", 1.8], 出: ["inSine", 0.7], 听: "讲感受、愿景、收尾" },
  俏皮: { 进: ["outBack", 0.5], 移: ["inOutBack", 0.8], 出: ["inBack", 0.4], 听: "吐槽、玩笑、轻松话" },
  重击: { 进: ["outBounce", 0.8], 移: ["inOutCirc", 0.6], 出: ["inQuint", 0.3], 听: "打、砸、掉、爆这类动作词" },
  机械: { 进: ["linear", 0.4], 移: ["linear", 1.0], 出: ["linear", 0.3], 听: "计数、进度、匀速滚动" },
};
const easeTone = (tone, act = "进", cps = 5.6) => { const r = (EASE_TONE[tone] || {})[act]; if (!r) throw new Error(`没有这个语气或动作：${tone} ${act}`); return { ease: r[0], dur: +(r[1] * clamp(5.6 / cps, 0.75, 1.35)).toFixed(2) }; };

// 临时把动效里的主曲线换成 name，跑完换回来；画内容的回调不受影响
const EASE_MAIN = ["flow", "outExpo", "in", "out", "io", "ioExpo", "outBack"];
const easeWith = (name, run, ...draws) => {
  if (!name) return run(...draws); const f = ease[name]; if (!f) throw new Error("没有这条曲线：" + name);
  const old = EASE_MAIN.map((k) => ease[k]), on = () => EASE_MAIN.forEach((k) => (ease[k] = f)), off = () => EASE_MAIN.forEach((k, i) => (ease[k] = old[i]));
  on(); try { return run(...draws.map((d) => (c) => { off(); try { d(c); } finally { on(); } })); } finally { off(); }
};

// 什么时候用（动效库.html 读这里）
const EASE_USE = {
  linear: "计数、进度条、赛跑、字幕滚动；位移别用，像机器", inSine: "很轻的离场，淡出", outSine: "舒缓的进场，慢慢停", inOutSine: "跟着整句走的慢推镜、呼吸感",
  inQuad: "列举时上一项让位", outQuad: "小标签、次要元素进场", inOutQuad: "短距离挪一下位置", inCubic: "默认离场", outCubic: "默认进场", inOutCubic: "默认场内移动",
  inQuart: "说完就走，下一句要接上", outQuart: "语速快时的进场，列举", inOutQuart: "列举时整排换位", inQuint: "突然被抽走、被否掉", outQuint: "揭晓时进场，冲进来后长长地停稳", inOutQuint: "强调时重新构图，中间一下到位",
  inExpo: "憋住，最后一瞬间冲走，接硬切", outExpo: "下结论，一出来就到位", inOutExpo: "推镜到答案，最快那一刻对准关键词", inCirc: "最后一刻猛地加速，接撞击", outCirc: "被甩进来后急刹", inOutCirc: "甩镜，中间像一刀",
  inBack: "离场前先往回缩一下，像起跳", outBack: "图标、贴纸、俏皮花字", inOutBack: "两个东西互换位置，带点性格", inElastic: "基本不用，进场前乱抖，看着像出错", outElastic: "夸张的笑点，一片最多一次", inOutElastic: "基本不用，两头都抖",
  inBounce: "基本不用，离场前弹几下很拖", outBounce: "东西掉到地上，触地那下对准动作词", inOutBounce: "基本不用，动作太碎",
};
