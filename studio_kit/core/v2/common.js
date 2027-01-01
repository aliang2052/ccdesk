// 公共时间线适配层；所有时间单位为秒（成片时间）。
'use strict';
const {seg, easeOut} = E, sm = u => { u = clamp(u); return u * u * (3 - 2 * u); };
const PRE = D.PRE || 0, EV = D.EV, VIS = {};
const S = Object.fromEntries(D.shots.map(s => [s.i, s]));
const shotAt = t => D.shots.find(s => s.start <= t && t < s.end);
E.setVideoSources(window.VSRC);
function full(ctx, key, ts, rate = 1) { const v = E.video(key, ts, rate); if (E.ready(v)) E.cover(ctx, v, 0, 0, W, H); }
function frame(ctx, outputTime) {
  ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.globalAlpha = 1; ctx.globalCompositeOperation = 'source-over'; ctx.filter = 'none'; ctx.shadowColor = 'transparent';
  ctx.fillStyle = palPlate(ctx, PG(false)); ctx.fillRect(0, 0, W, H);
  const t = (Math.floor((outputTime - PRE) * D.FPS + .05) + .5) / D.FPS;      // 对到帧中点：换人头和切镜头永远落在同一帧
  const shot = shotAt(t); if (shot) FXE.render(ctx, shot, t);
  const sub = D.subs.find(([a, , , b]) => a <= t && t < b); if (sub && ED.subStyle.show) subtitle(ctx, sub[1]);
}
// 字幕：得意黑 60px，白字 + 深色细描边；浅底时改成垫半透明黑底
function subtitle(ctx, txt) {
  ctx.save(); ctx.font = `${ED.subStyle.size}px ${ZIMU}`; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.lineJoin = 'round'; ctx.lineWidth = 7 * ED.subStyle.size / 60; ctx.strokeStyle = 'rgb(18,18,20)';
  const {size, bottom, box} = ED.subStyle;
  if (box === 'on' || (box === 'auto' && PAL.day)) {          // 黑底：全片每条都加，不随镜头一会儿有一会儿没有
    const w = ctx.measureText(txt).width + size * .8, h = size * 1.5;
    // 按字的实际墨迹对位：字落在黑底中间偏下（上边比下边多留一点）。统一量“国”字，免得黑底随每句的字上下跳；字本身不动，深底浅底来回切位置一样
    const m = ctx.measureText('国'), mid = H - bottom + (m.actualBoundingBoxDescent - m.actualBoundingBoxAscent) / 2 - size * .035;
    ctx.fillStyle = 'rgba(18,18,20,.82)'; ctx.beginPath(); ctx.roundRect((W - w) / 2, mid - h / 2, w, h, size * .2); ctx.fill();
  } else ctx.strokeText(txt, W / 2, H - bottom);
  ctx.fillStyle = '#fff'; ctx.fillText(txt, W / 2, H - ED.subStyle.bottom); ctx.restore();
}
