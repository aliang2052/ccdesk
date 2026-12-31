// 时间轴的“动效”行：不出画面地把全片走一遍，算出每个动效现在的起止时间。只读，换动效走 fxpanel.js。
// 做法：临时把 FXE.in / out / cut / text / hl 换成记录用的，走完立刻还原；视频也换成空白画布，不会触发跳转。
'use strict';
const FXT = (() => {
  const o = {KIND: {in: '进场', out: '出场', cut: '转场', text: '花字', cloud: '词云', data: '数据图表', link: '串场', hl: '高亮', real: '实物花字', set: '成套花字', own: '特制'}}, r3 = v => Math.round(v * 1000) / 1000; let items = [], sig = null;
  // 专门写在镜头里、不在动效库的；镜头里这几处的时间改了，scenes.js 末尾的清单也要改
  const OWN = () => window.OWNFX || [];      // 写在 scenes.js 末尾
  function build() {
    const m = new Map(), keep = {}, F = D.FPS, ctx = Object.assign(document.createElement('canvas'), {width: 32, height: 18}).getContext('2d'), blank = Object.assign(document.createElement('canvas'), {width: 192, height: 108}), video = E.video; let now = 0, shot = null;
    const rec = (id, a, d) => { if (now < a - .1 || now > a + d + .1) return; const k = `${id}|${a.toFixed(2)}`, g = FXE.get(id), q = m.get(k); if (q) q.last = now; else m.set(k, {key: k, kind: id.split('/')[1].replace(/\d+$/, ''), name: g.n, a, b: a + d, shot, last: now, edited: g.ch || Object.keys(g.o).length > 0}); };
    const R = {
      in: (id, c, b, t, t0, draw, {dur} = {}) => { const g = FXE.get(id); if (g) { const d = g.o.dur || dur || .9; rec(id, FXE.when(id, t0, d * easeAt(g.o.ease || 'outCubic').arrive), d); } if (t >= t0) draw(c); },
      out: (id, c, b, t, t0, draw, {dur} = {}) => { const g = FXE.get(id), d = g && (g.o.dur || dur || .7); if (g) rec(id, FXE.when(id, t0), d); if (t < t0 + (d || 0)) draw(c); },
      cut: (id, c, t, A, B) => { const g = FXE.get(id); if (g) { const s = D.shots.find(q => String(q.i) === g.s.shot).start, h = FXE.hit(g.s.shot, g.o.word), d = g.o.dur || g.s.d.dur, a = Math.max(s, h === null ? s : h - d / 2); rec(id, a, d); if (t < a + d) A(c); } B(c); },
      text: (id, c, s, x, t, t0) => { const g = FXE.get(id); if (g) rec(id, FXE.when(id, t0, .25), .9 / (g.ch ? 1 : g.o.rate || g.s.d.rate || 1)); },
      hl: (id, c, t, a, b, draw, col, r, x = {}) => { const g = FXE.get(id); if (!g) return false; if (!x.over && !x.fixed) a = FXE.when(id, a); if (t <= a || t >= b + .3) return false; rec(id, a, b - a); draw(c); return true; },
      bg: () => {},
    };
    E.video = () => blank; for (const k in R) { keep[k] = FXE[k]; FXE[k] = R[k]; }
    try { for (const s of D.shots) for (let f = Math.round(s.start * F), z = Math.round(s.end * F); f < z; f += 3) { now = (f + .5) / F; shot = s; ctx.reset(); ctx.scale(1 / 60, 1 / 60); try { VIS[s.i](ctx, now); } catch (e) { console.warn('动效行', s.i, now, e); } } }
    finally { E.video = video; Object.assign(FXE, keep); }
    items = [...m.values()].map(q => ({...q, b: Math.min(q.b, q.last > shotAt(q.last).end - .11 ? shotAt(q.last).end : q.last + .1), shot: q.shot.i}));      // 高亮常写成“一直到镜头结束”，按真正看得到的时间截住
    for (const s of D.shots) FXE.list(s.i).filter(e => !e.id && e.k !== 'bg').forEach((e, j) => {           // 用户自己加的，时间规则和 fx.js 的 render / overlay 一致
      const q = e.o || {}, h = FXE.hit(s.i, q.word), d = Math.min(q.dur || .9, (s.end - s.start) * .8); let a, b;
      if (KIT.has(e.k, e.n)) { items.push({key: `${s.i}+${j}`, kind: e.k, name: e.n, a: FXE.kitAt(e, s), b: s.end, shot: s.i, edited: true}); return; }
      if (e.k === 'out') { a = s.end - d; b = s.end; } else if (e.k === 'cut' || e.k === 'in') { a = Math.max(s.start, h === null ? s.start : h - d / 2); b = a + d; } else if (e.k === 'hl' && q.on && FXE.words(s.i).some(w => w.key === q.on)) { const w = FXE.words(s.i).find(w => w.key === q.on); a = Math.max(w.at, h ?? 0); b = Math.max(a + .6, Math.min(s.end, w.b)); } else { a = Math.max(s.start, h === null ? s.start + (e.k === 'hl' ? .8 : .3) : h - (e.k === 'hl' ? 0 : .25)); b = s.end; }
      items.push({key: `${s.i}+${j}`, kind: e.k, name: e.n, a, b, shot: s.i, edited: true});
    });
    for (const [name, a, b] of OWN()) items.push({key: 'own|' + name, kind: 'own', name, a, b, shot: shotAt(a).i});
    // 同时出现的往下错开，最多三层；一簇里有三层才压薄
    const end = []; let grp = []; items.sort((p, q) => p.a - q.a || p.b - q.b).forEach(q => { q.a = r3(q.a); q.b = r3(q.b); if (end.every(v => v <= q.a)) grp = []; let l = end.findIndex(v => v <= q.a); if (l < 0) l = end.length; end[l] = q.b; q.lane = Math.min(l, 2); grp.push(q); q.grp = grp; });
    items.forEach(q => { q.rows = Math.max(2, ...q.grp.map(p => p.lane + 1)); }); items.forEach(q => { delete q.grp; });
  }
  o.reset = () => { sig = null; FXE.bgReset(); };
  o.list = () => { const fx = ED.doc.fx || {}, s = Object.keys(fx).length ? JSON.stringify([fx, ED.doc.subs]) : ''; if (s !== sig) { sig = s; build(); } return items; };
  return o;
})();
