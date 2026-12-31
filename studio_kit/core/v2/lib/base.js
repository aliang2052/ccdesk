// 给动效库用的全局量：旧引擎 engine.js 的同名函数都收在 E 里，不会撞
'use strict';
const W = 1920, H = 1080, ZIMU = 'Sub', DA = 'Title, TitleS', XIAO = 'TitleS';     // Sub = 得意黑（字幕）；Title = 猴尊宋体（花字、标题）；TitleS = 普惠体粗，90px 以下的小标签自动用它
let HUA = DA;                               // 花字用哪款。用户换过字体时由 fonts.js 临时切换
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v)), lerp = (a, b, k) => a + (b - a) * k;
const ease = {
  lin: x => x, out: x => 1 - Math.pow(1 - x, 3), in: x => x * x * x, io: x => (x < .5 ? 4 * x * x * x : 1 - Math.pow(-2 * x + 2, 3) / 2),
  outExpo: x => (x >= 1 ? 1 : 1 - Math.pow(2, -10 * x)),
  ioExpo: x => (x <= 0 ? 0 : x >= 1 ? 1 : x < .5 ? Math.pow(2, 20 * x - 10) / 2 : 1 - Math.pow(2, 10 - 20 * x) / 2),
  flow: x => { if (x <= 0 || x >= 1) return clamp(x); let a = 0, b = 1, u = x; for (let i = 0; i < 24; i++) { u = (a + b) / 2; const v = 1 - u; if (3 * v * v * u * .6 + 3 * v * u * u * .01 + u * u * u < x) a = u; else b = u; } const v = 1 - u; return 3 * v * v * u * .01 + 3 * v * u * u + u * u * u; },
  outBack: x => { const c = 1.6; return 1 + (c + 1) * Math.pow(x - 1, 3) + c * Math.pow(x - 1, 2); },
};
const prog = (t, t0, dur, fn = ease.io) => fn(clamp((t - t0) / dur));
