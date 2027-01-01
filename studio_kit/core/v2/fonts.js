// 花字换字体。edits.json 的 fonts = {'原文|镜号,镜号': 字体文件名}；'*' = 没单独记的花字用什么；没有就是猴尊宋体。用户新加的花字（fx 里没有 id 的）记在自己的 o.font。
// “一处” = 同一句字连着出现的那几镜（TX('原文', 镜号…) 的镜号有重叠就算一处）。画的时候按“这一镜 + 这句字”查字体。字体文件都在 fonts/，字幕和“艺术”两个字不参与。
'use strict';
const FONTS = (() => {
  const DEF = '猴尊宋体.ttf', o = {DEF, NAMES: {[DEF]: '猴尊宋体', 'PuHui-Bold.ttf': '阿里普惠体 粗'}, onload: null}, faces = new Map(), fam = f => f === DEF ? DA : `"HZ ${f}", ${DA}`;
  let list = [], byShot = new Map(), any = new Map(), shot = null, force = false;
  o.scan = src => {                                        // 从 scenes.js 里找出每一处
    const L = []; for (const [, t1, t2, n] of src.matchAll(/TX\((?:'([^']*)'|"([^"]*)")((?:,\s*\d+)*)\)/g)) { const text = t1 ?? t2, s = new Set(n.split(',').filter(x => x.trim()).map(Number)); if (!s.size) continue; for (let i = L.length; i--;) if (L[i].text === text && [...L[i].shots].some(x => s.has(x))) { L[i].shots.forEach(x => s.add(x)); L.splice(i, 1); } L.push({text, shots: s}); }
    list = L.map(q => { const shots = [...q.shots].sort((a, b) => a - b); return {text: q.text, shots, key: `${q.text}|${shots}`}; }).sort((a, b) => a.shots[0] - b.shots[0]);
  };
  const base = d => (d.fonts || {})['*'] || DEF;
  // 镜号后来变了也认得：原文相同、镜号有重叠
  const saved = (d, q) => { const F = d.fonts || {}; if (F[q.key]) return q.key; return Object.keys(F).find(k => { const i = k.lastIndexOf('|'); return i > 0 && k.slice(0, i) === q.text && k.slice(i + 1).split(',').some(n => q.shots.includes(+n)); }); };
  o.items = (d = ED.doc) => [...list.map(q => { const k = saved(d, q); return {...q, now: d.texts[q.text] ?? q.text, font: k ? d.fonts[k] : base(d)}; }),
    ...Object.entries(d.fx || {}).flatMap(([i, l]) => l.map((e, j) => (e.k === 'text' && !e.id) || (e.k === 'bg' && (e.o || {}).font) ? {key: `+${i}/${j}`, text: e.o.s, now: e.o.s || '', shots: [+i], font: e.o.font || base(d), add: [i, j]} : null).filter(Boolean))];
  o.item = (text, i, d) => o.items(d).find(q => !q.add && q.text === text && q.shots.includes(+i));
  o.base = base; o.same = (f, d) => o.items(d).filter(q => q.font === f);
  const put = (d, q, f) => { if (q.add) { const e = d.fx[q.add[0]][q.add[1]]; if (f === base(d)) delete e.o.font; else e.o.font = f; return; } d.fonts = d.fonts || {}; const k = saved(d, q); if (k) delete d.fonts[k]; if (f !== base(d)) d.fonts[q.key] = f; };
  o.one = (d, key, f) => { const q = o.items(d).find(q => q.key === key); if (q) put(d, q, f); };
  // 原来用 from 的全换成 to，用别的字体的不动；数字、单位这些不能单独点的，跟着默认那款走
  o.all = (d, from, to) => { const L = o.items(d), b = base(d) === from ? to : base(d); d.fonts = {}; if (b !== DEF) d.fonts['*'] = b; L.forEach(q => put(d, q, q.font === from ? to : q.font)); };
  o.used = (d = ED.doc) => new Set([base(d), ...o.items(d).map(q => q.font)]);
  o.url = f => `fonts/${encodeURIComponent(f)}`;
  function load(f) {
    if (f === DEF) return; const q = faces.get(f); if (q && !q.bad) return q.p; const face = new FontFace(`HZ ${f}`, `url("${o.url(f)}")`, {weight: '900'}), r = {bad: false}; document.fonts.add(face); faces.set(f, r);      // 可变粗细的字体固定用最粗
    r.p = face.load().then(() => { if (o.onload) o.onload(); }, () => { r.bad = true; document.fonts.delete(face); if (ED.EXPORT) throw new Error(`字体读不出来：${f}`); console.warn('字体读不出来', f); }); if (!ED.EXPORT) return r.p; r.p.catch(() => {}); return r.p;
  }
  o.set = d => {
    HUA = fam(base(d)); byShot = new Map(); any = new Map(); const many = new Set();
    for (const q of o.items(d)) { if (q.add) continue; const f = fam(q.font); for (const i of q.shots) { if (!byShot.has(i)) byShot.set(i, new Map()); byShot.get(i).set(q.now, f); } if (any.has(q.now) && any.get(q.now) !== f) many.add(q.now); any.set(q.now, f); } many.forEach(s => any.delete(s));
    o.used(d).forEach(load);
  };
  o.ready = () => Promise.all([...faces.values()].map(q => q.p));
  o.of = s => { if (force) return HUA; s = String(s); const m = shot !== null && byShot.get(shot); return (m && m.get(s)) || any.get(s) || HUA; };
  o.at = (i, fn) => { const p = shot; shot = +i; try { return fn(); } finally { shot = p; } };                                      // 这一段是在画第几镜
  const hold = (f, fn) => { const h = HUA, k = force; HUA = f; force = true; try { return fn(); } finally { HUA = h; force = k; } };
  o.as = (s, fn) => hold(o.of(s), fn);                       // 一句字拆成单字画的时候，整段都用这句字的字体
  o.use = (f, fn) => hold(f ? fam(f) : fam(base(ED.doc)), fn);
  return o;
})();
const HUA_OF = s => FONTS.of(s);                            // 动效库的 fxT / fxW 画字前会来问
