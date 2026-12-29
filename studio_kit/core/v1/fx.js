// 动效替换层：scenes.js 里能换的动效都登记在 FXE.define（'镜号/类'），画的时候先看 edits.json 的 fx 有没有用户换过的。
// doc.fx = {镜号: [{k 类, n 名字, o 参数, id 哪一处}]}，某一镜一旦改过就存整份清单：清单里没有的那一处 = 用户去掉了；没有 id 的 = 用户新加的。
'use strict';
const fxM = (() => { const c = document.createElement('canvas').getContext('2d'); return (s, z) => fxW(c, s, z); })();
const FXE = (() => {
  let slots = {}, side = false; const o = {get side() { return side; }};
  const HIDE = ['主体留下换背景', '主体压字', ...(typeof FX_LINK_BIG === 'undefined' ? [] : FX_LINK_BIG)], BOX = [660, 390, 600, 300], FB = {x: 0, y: 0, w: W, h: H};      // 前两个要抠像素材，大串场要按这两镜的画面专门做，播放器里换不了
  o.HIDE = HIDE; o.define = t => { slots = {}; memo = {}; for (const id in t) { const [n, d, x = {}] = t[id], [shot, key] = id.split('/'); slots[id] = {id, shot, k: key.replace(/\d+$/, ''), n, d, ...x}; } };
  const mine = i => (ED.doc.fx || {})[i], order = () => D.shots.map(s => s.i);
  // 这一处现在用什么：{n, o 用户调过的, ch 换过名字, s}；null = 去掉了
  o.get = id => { const s = slots[id], l = mine(s.shot); if (!l) return {n: s.n, o: {}, ch: false, s}; const e = l.find(q => q.id === id); return e ? {n: e.n, o: e.o || {}, ch: e.n !== s.n, s} : null; };
  // 念到某个词是第几秒：按那条字幕的时长平分到每个字
  o.hit = (shot, word) => { const S0 = D.shots.find(s => String(s.i) === String(shot)); if (!word || !S0) return null; for (const [a, x, , b] of D.subs) { const i = x.indexOf(word); if (i < 0) continue; const t = a + (b - a) * i / x.length; if (t >= S0.start - .05 && t < S0.end) return t; } return null; };
  o.when = (id, t0, arrive = 0) => { const g = o.get(id), h = g && o.hit(g.s.shot, g.o.word); return h === null || h === undefined || !g ? t0 : h - arrive; };
  o.moved = id => { const g = o.get(id); return !!(g && g.o.word); };
  const lead = (g, dur, d = 'outCubic') => dur * easeAt(g.o.ease || d).arrive;
  o.in = (id, c, b, t, t0, draw, {dur, big, ...x} = {}) => { const g = o.get(id); if (!g) { if (t >= t0) draw(c); return; } const du = g.o.dur || dur; fxIn(g.n, c, g.ch && big || b, t, o.when(id, t0, lead(g, du)), draw, {...x, ...g.o, dur: du}); };
  o.live = (id, t, t0) => { const g = o.get(id); return !!g && t < t0 + (g.o.dur || g.s.d.dur); };                       // 出场还没演完
  o.out = (id, c, b, t, t0, draw, {dur, ...x} = {}) => { const g = o.get(id); if (!g) { if (t < t0) draw(c); return; } const du = g.o.dur || dur, a = o.when(id, t0), k = (t - a) / du; if (k >= 1 && !/当底|缩到角落/.test(g.n)) { if (!g.ch) fxOut(g.n, c, b, t, a, draw, {...x, dur: du}); return; } fxOut(g.n, c, b, t, a, draw, {...x, ...g.o, dur: du}); };
  o.cut = (id, c, t, A, B, x = {}) => { const g = o.get(id); if (!g) return B(c); const s0 = D.shots.find(q => String(q.i) === g.s.shot).start, h = o.hit(g.s.shot, g.o.word), du = g.o.dur || g.s.d.dur; fxCut(g.n, c, (t - Math.max(s0, h === null ? s0 : h - du * .5)) / du, A, B, {...(g.ch ? {} : x), ...g.o, text: g.o.s}); };
  o.text = (id, c, s, x, t, t0) => { const g = o.get(id); if (!g) return; if (x.pin) { const {x: _x, y: _y, ...q} = g.o; g.o = q; } const u = t - o.when(id, t0, .25); if (u > 0) FONTS.as(s, () => FX.text[g.n](c, s, {sub: '', ...x, rate: g.ch ? 1 : g.s.d.rate, ...g.o}, u)); };
  o.shift = (id, [x, y, w, h]) => { const g = o.get(id); return g && g.o.x !== undefined ? [x + g.o.x - val(g.s.d.x), y + g.o.y - g.s.d.y, w, h] : [x, y, w, h]; };       // 花字挪了位置，它的高亮跟着走
  o.hl = (id, c, t, a, b, draw, col, r, {pic, fixed, ...x} = {}) => {
    const g = o.get(id); if (!g) return false; if (!x.over && !fixed) a = o.when(id, a); const p = {...x, way: g.n}; if (g.ch) { delete p.pad; delete p.glow; if (!x.over) delete p.zoom; }
    if (g.o.zoom !== undefined && !x.over) p.zoom = g.o.zoom; if (g.o.dim !== undefined) p.dim = g.s.d.dim && x.dim !== undefined ? g.o.dim * x.dim / g.s.d.dim : g.o.dim;
    return g.n === '涂抹' && pic ? smear(c, t, a, b, draw, col, r) : popHL(c, t, a, b, draw, col, r, p);
  };
  const smear = (c, t, a, b, draw, col, [x, y, w, h]) => { if (t <= a || t >= b + .3) return false; draw(c); c.save(); c.globalCompositeOperation = 'multiply'; c.globalAlpha = 1 - clamp((t - b) / .3); c.fillStyle = col; c.fillRect(x, y, w * ease.io(clamp((t - a) / .45)), h); c.restore(); return true; };   // 画面里的字没法单独改色，只刷一道
  o.bg = (id, c, t) => { const g = o.get(id); if (!g) { c.fillStyle = PAL.dark; c.fillRect(0, 0, W, H); return; } FX.bg[g.n](c, t, {word: g.o.s || '工作流'}); };

  // ───────── 用户给这一镜新加的 ─────────
  const layers = {}, layer = (k, fn) => { const v = layers[k] = layers[k] || Object.assign(document.createElement('canvas'), {width: W, height: H}), g = v.getContext('2d'); g.reset(); fn(g); return c => c.drawImage(v, 0, 0); };
  const added = s => (mine(s.i) || []).filter(e => !e.id);
  // 压暗了再叠的、压在视频上的都用深底的颜色；只有加在底图镜头上的花字跟着浅底走
  const ground = s => !!slots[s.i + '/bg'] && PAL.day;
  const overlay = (c, s, t) => added(s).length && (ground(s) ? overlay_(c, s, t) : onVid(() => overlay_(c, s, t)));
  function overlay_(c, s, t) {                              // 花字、词云、数据、串场、高亮：盖在这一镜上面，镜头结束前 0.3 秒退掉
    for (const e of added(s)) {
      if (['in', 'out', 'cut'].includes(e.k)) continue; const q = e.o || {}, h = o.hit(s.i, q.word), u = t - Math.max(s.start, h === null ? s.start + (e.k === 'hl' ? .8 : .3) : h - (e.k === 'hl' ? 0 : .25)), a = 1 - sm(clamp((t - s.end + .3) / .3)); if (u <= 0 || a <= 0) continue;
      const veil = (v, k = clamp(u / .35)) => { c.save(); c.fillStyle = `rgba(6,8,12,${v * k * a})`; c.fillRect(0, 0, W, H); c.restore(); }, put = L => { c.save(); c.globalAlpha *= a; L(c); c.restore(); };
      if (e.k === 'text') { const L = layer('ov', g => FONTS.use(q.font, () => FX.text[e.n](g, q.s, {sub: '', gap: 620, ...q}, u))); c.save(); c.shadowColor = PAL.day ? 'transparent' : 'rgba(0,0,0,.85)'; c.shadowBlur = 18; c.shadowOffsetX = 4; c.shadowOffsetY = 6; put(L); c.restore(); }
      else if (e.k === 'cloud') { veil(.68); onVid(() => put(layer('ov', g => FX.cloud[e.n](g, q.ws, {x: W / 2, y: H / 2 - 20, T: 1.8, ...q}, u)))); }
      else if (e.k === 'data') { veil(.78); onVid(() => put(layer('ov', g => FX.data[e.n](g, q.rows, {x: 200, y: 110, w: 1520, h: 780, ...q}, u)))); }
      else if (e.k === 'link') { veil(.55); onVid(() => put(layer('ov', g => fxLink(e.n, g, u, 0, {...q, T: q.dur})))); }
      else if (e.k === 'hl') { if (word(s, q.on)) continue; const b = q.box || BOX, L = layer('ov', g => g.drawImage(c.canvas, 0, 0)), one = g => fxClip(g, ...b, L), t0 = t - u, t1 = Math.max(t0 + .6, s.end - .35); e.n === '涂抹' ? smear(c, t, t0, t1, one, PAL.pop, b) : popHL(c, t, t0, t1, one, PAL.pop, b, {way: e.n, zoom: q.zoom, dim: q.dim}); }
    }
  }
  const content = (c, s, t) => FONTS.at(s.i, () => { onWord(c, s, t, added(s).filter(e => e.k === 'hl' && word(s, (e.o || {}).on))); overlay(c, s, t); });

  // ───────── 高亮直接亮在花字上（用户 12-27：别只亮画面正中间一块）─────────
  // 花字是这里自己画的，不用认图：画到那个字时先拿下来，等别的都画完，再用高亮的做法放回去。key = 登记过的花字用它的 id，其他用 's:原文'，标签（带底色的字）用 'b:原文'
  const caps = [], PR = CanvasRenderingContext2D.prototype, spare = [], pad = i => { const v = spare[i] = spare[i] || Object.assign(document.createElement('canvas'), {width: W, height: H}), g = v.getContext('2d'); g.reset(); return g; };
  const LOOK = ['shadowColor', 'shadowBlur', 'shadowOffsetX', 'shadowOffsetY'], look = g => ({m: g.getTransform(), a: g.globalAlpha, l: LOOK.map(k => g[k])});
  const pxOf = f => parseFloat((f.match(/([\d.]+)px/) || [])[1]) || 0, rawOf = s => Object.keys(ED.doc.texts || {}).find(k => ED.doc.texts[k] === s) ?? s, same = (a, b) => String(a).toLowerCase() === String(b).toLowerCase(), onPlate = col => [PAL.onAccent, PAL.ink, PAL.onPop].some(x => same(x, col));
  // 跑一遍 fn，把 key 那个字抠出来不画；返回 (g, 要不要投影) => 把它画到 g 上。没碰到返回 null
  function lift(c, key, fn) {
    const base = c.getTransform().inverse(), ft = PR.fillText, di = PR.drawImage, q = {key, hit: false, cv: null, steps: []};
    q.take = (g, paint) => { const p = PAL; Object.assign(q, {hit: true, cv: g.canvas, st: look(g), paint: h => { const o = PAL; PAL = p; try { paint(h); } finally { PAL = o; } }}); };
    PR.fillText = function (s, x, y, ...r) { if (!q.hit && !q.busy && key === 's:' + rawOf(s) && pxOf(this.font) >= 60 && !onPlate(this.fillStyle)) { const f = [this.font, this.textAlign, this.textBaseline, this.fillStyle]; q.take(this, g => { [g.font, g.textAlign, g.textBaseline, g.fillStyle] = f; ft.call(g, s, x, y); }); return; } return ft.call(this, s, x, y, ...r); };
    PR.drawImage = function (...a) { di.apply(this, a); if (q.hit && a[0] === q.cv && this.canvas !== q.cv) { q.steps.push([look(this), a.slice(1)]); q.cv = this.canvas; } };
    caps.push(q); try { fn(); } finally { caps.pop(); PR.fillText = ft; PR.drawImage = di; }
    if (!q.hit || q.cv !== c.canvas) return null;
    const put = (g, v, m, sh, draw) => { g.save(); g.setTransform(m); g.globalAlpha *= v.a; if (sh) LOOK.forEach((k, i) => { g[k] = v.l[i]; }); draw(g); g.restore(); };
    const alpha = q.steps.reduce((a, [v]) => a * v.a, q.st.a);
    return Object.assign((g, sh = true) => {
      const last = m => g.getTransform().multiply(base).multiply(m); if (!q.steps.length) return put(g, q.st, last(q.st.m), sh, q.paint);
      let from = pad(0); put(from, q.st, q.st.m, sh, q.paint);
      q.steps.forEach(([v, a], i) => { const end = i === q.steps.length - 1, h = end ? g : pad(i + 1), src = from.canvas; put(h, v, end ? last(v.m) : v.m, sh, x => x.drawImage(src, ...a)); from = h; });
    }, {alpha});
  }
  const text0 = o.text; o.text = (id, c, ...a) => { const q = caps.find(x => x.key === id && !x.hit); if (!q) { caps.forEach(x => { x.busy = (x.busy || 0) + 1; }); try { return text0(id, c, ...a); } finally { caps.forEach(x => { x.busy--; }); } } const [, , t, t0] = a; if (t > o.when(id, t0, .25)) q.take(c, g => text0(id, g, ...a)); };
  function onWord(c, s, t, list) {
    if (!list.length) return VIS[s.i](c, t); const [e, ...rest] = list, q = e.o, w = word(s, q.on), h = o.hit(s.i, q.word), t0 = Math.max(w.at, h ?? 0), t1 = Math.max(t0 + .6, Math.min(s.end - .35, w.b - (w.b < s.end - .15 ? .25 : 0))), op = {way: e.n, zoom: q.zoom, dim: q.dim, ink: PAL.onPop, ...(e.n === '画框' && !w.plate ? {pad: 18} : {})};
    if (w.plate) { onWord(c, s, t, rest); const L = layer('ov', g => g.drawImage(c.canvas, 0, 0)); const one = g => fxClip(g, ...w.box, L); e.n === '涂抹' ? smear(c, t, t0, t1, one, PAL.pop, w.box) : popHL(c, t, t0, t1, one, PAL.pop, w.box, op); return; }
    const one = lift(c, w.key, () => onWord(c, s, t, rest)); if (!one) return; c.save(); c.globalAlpha *= one.alpha; const lit = popHL(c, t, t0, t1, one, PAL.pop, w.box, op); c.restore(); if (!lit) one(c);      // 字淡出时，框和线一起淡
  }
  // 这一镜有哪些字能亮：[{key, name, at 停稳, b 消失, box, plate 是不是标签, own 镜头里本来就有的高亮}]。不出画面地走一遍算出来，改过字或动效会重算
  let memo = {}; const word = (s, key) => key && o.words(s.i).find(w => w.key === key);
  const dry = fn => { const V = E.video, sd = side, blank = dry.b = dry.b || Object.assign(document.createElement('canvas'), {width: 192, height: 108}); side = true; E.video = () => blank; try { return fn(); } finally { E.video = V; side = sd; } };
  const quad = (m, x, y, w, h) => { const p = [[x, y], [x + w, y], [x, y + h], [x + w, y + h]].map(([a, b]) => m.transformPoint({x: a, y: b})), X = p.map(q => q.x), Y = p.map(q => q.y), l = Math.min(...X), u = Math.min(...Y); return [l, u, Math.max(...X) - l, Math.max(...Y) - u]; };
  const inkBox = cv => { const k = .5, v = Object.assign(document.createElement('canvas'), {width: W * k, height: H * k}), g = v.getContext('2d', {willReadFrequently: true}); g.drawImage(cv, 0, 0, W * k, H * k); const d = g.getImageData(0, 0, v.width, v.height).data; let a = 1e9, b = 1e9, x1 = -1, y1 = -1; for (let i = 3, n = 0; i < d.length; i += 4, n++) if (d[i] > 90) { const x = n % v.width, y = n / v.width | 0; if (x < a) a = x; if (x > x1) x1 = x; if (y < b) b = y; if (y > y1) y1 = y; } return x1 < 0 ? null : [a / k, b / k, (x1 - a + 1) / k, (y1 - b + 1) / k]; };
  o.words = i => {
    if (memo[i]) return memo[i]; const s = D.shots.find(q => String(q.i) === String(i)); if (!s || !VIS[s.i]) return []; memo[i] = [];
    const own = Object.values(slots).filter(x => x.shot === String(i) && x.k === 'hl' && o.get(x.id)), R = {}, c = Object.assign(document.createElement('canvas'), {width: 32, height: 18}).getContext('2d'), ft = PR.fillText, tx = o.text, hl = o.hl; let now = 0, inn = 0;
    const base = new DOMMatrix([1 / 60, 0, 0, 1 / 60, 0, 0]).inverse(), rel = g => g.canvas === c.canvas ? base.multiply(g.getTransform()) : g.getTransform(), note = (key, x) => { const L = R[key] = R[key] || [], q = L[L.length - 1]; if (q && now - q.b < .25) { q.b = now; if (x.box) q.boxes.push([now, x.box]); } else L.push({key, ...x, a: now, b: now, boxes: x.box ? [[now, x.box]] : []}); };
    PR.fillText = function (str, x, y, ...r) { const z = pxOf(this.font); if (!inn && z >= 60 && this.globalAlpha > .5 && String(str).trim().length > 1) { const raw = rawOf(str), pl = onPlate(this.fillStyle); if (!pl) note('s:' + raw, {name: str}); else if (this.textAlign === 'center') { const w = this.measureText(str).width; note('b:' + raw, {name: str, plate: true, box: quad(rel(this), x - w / 2 - z * .36, y - z * .75, w + z * .72, z * 1.42)}); } } return ft.call(this, str, x, y, ...r); };
    o.text = (id, g, str, x, t, t0) => { if (o.get(id) && t > o.when(id, t0, .25) && g.globalAlpha > .5) note(id, {name: String(str).replace('|', ' → '), rate: o.get(id).o.rate || slots[id].d.rate || 1}); inn++; try { text0(id, g, str, x, t, t0); } finally { inn--; } };
    o.hl = (id, g, t, a, b, draw, col, r, x = {}) => { const e = o.get(id); if (!e) return false; if (!x.over && !x.fixed) a = o.when(id, a); if (t > a && t < b) note(id, {name: '片子里现在亮的地方', own: true, over: !!x.over, box: quad(rel(g), ...r)}); return false; };
    try { dry(() => FONTS.at(s.i, () => { for (let t = s.start + .02; t < s.end - .02; t += .1) { now = t; c.reset(); c.setTransform(1 / 60, 0, 0, 1 / 60, 0, 0); try { VIS[s.i](c, t); } catch (e) { console.warn('找花字', i, e); } } })); } finally { PR.fillText = ft; o.text = tx; o.hl = hl; }
    const L = Object.values(R).map(a => a.reduce((p, q) => q.b - q.a > p.b - p.a ? q : p)).filter(q => own.length ? q.own : q.b - q.a >= .9);      // 本来就有高亮的镜头，只换那一处的样子
    const near = (q, t) => (q.boxes.find(x => x[0] >= t) || q.boxes[q.boxes.length - 1])[1];
    memo[i] = L.map(q => {
      const at = q.own ? q.a : Math.min(q.a + (q.rate ? .9 / q.rate + .1 : .5), q.b - .5), w = {key: q.key, name: q.name, at, b: q.b, plate: !!q.plate, own: !!q.own, over: !!q.over}; w.see = Math.min(w.at + .5, (w.at + w.b) / 2);
      if (q.own) w.box = near(q, w.see); else if (q.plate) { const m = q.boxes.filter(x => x[0] >= at).map(x => x[1]), z = m[0]; if (!z || m.some(b => Math.hypot(b[0] - z[0], b[1] - z[1]) > 30)) return null; w.box = z; }      // 还在挪的标签不列
      else dry(() => FONTS.at(s.i, () => { const g = pad(8), one = lift(g, w.key, () => VIS[s.i](g, at)), v = pad(9); if (one) { one(v, false); w.box = inkBox(v.canvas); } while (w.b > at + .7) { const x = lift(pad(8), w.key, () => VIS[s.i](spare[8].getContext('2d'), w.b)); if (x && x.alpha > .95) break; w.b -= .05; } w.see = Math.min(at + .5, (at + w.b) / 2); }));      // 字开始淡出，高亮就跟着收
      return w.box && w.box[2] > 20 && w.box[0] < W && w.box[1] < H ? w : null; }).filter(Boolean).sort((a, b) => a.at - b.at);
    return memo[i];
  };
  // 给面板的两张图：没有这个字的画面、单独这个字。先让视频停到 w.see 再调
  o.split = (i, w) => {
    const s = D.shots.find(q => q.i === i), A = pad(6), B = pad(7), hl = o.hl; let one = null;
    if (w.own) o.hl = (id, g, t, a, b, draw, col, r, x = {}) => { if (id !== w.key) return false; const m = g.getTransform(); if (one) return false; one = h => { h.setTransform(m); draw(h); }; return !w.over; };
    side = true; try { FONTS.at(i, () => { if (w.own || w.plate) VIS[i](A, w.see); else one = lift(A, w.key, () => VIS[i](A, w.see)); if (one) one(B); }); } finally { side = false; o.hl = hl; }
    const out = (g, type) => { const v = Object.assign(document.createElement('canvas'), {width: 960, height: 540}); v.getContext('2d').drawImage(g.canvas, 0, 0, 960, 540); return v.toDataURL(type, .85); };
    return {bg: out(A, 'image/jpeg'), fg: one ? out(B, 'image/webp') : ''};
  };
  // 画另一镜当垫底：它要的视频如果这一镜也在用，时间以这一镜为准，不然两边抢着跳会闪
  function aside(k, s, t, seen) { const V = E.video; side = true; E.video = (key, ts, r, sl = 0) => { const w = seen[key + ':' + sl]; return w ? V(key, ...w, sl) : V(key, ts, r, sl); }; try { return layer(k, g => content(g, s, t)); } finally { side = false; E.video = V; } }
  function main(s, t) { const V = E.video, seen = {}; E.video = (key, ts, r = 1, sl = 0) => { seen[key + ':' + sl] = [ts, r]; return V(key, ts, r, sl); }; try { return [layer('now', g => content(g, s, t)), seen]; } finally { E.video = V; } }
  o.render = (c, s, t) => {
    if (!VIS[s.i]) return; const l = added(s), all = D.shots, i = all.indexOf(s), prev = all[i - 1], next = all[i + 1];
    const io = l.find(e => ['cut', 'in'].includes(e.k) && prev && VIS[prev.i]), out = l.find(e => e.k === 'out' && (!next || VIS[next.i])), dur = e => Math.min((e.o || {}).dur || .9, (s.end - s.start) * .8);
    if (io) { const du = dur(io), h = o.hit(s.i, (io.o || {}).word), a = Math.max(s.start, h === null ? s.start : h - du * .5), k = (t - a) / du;
      if (k < 1) { const [B, seen] = main(s, t), A = aside('side', prev, t, seen), q = io.o || {}; if (io.k === 'cut') fxCut(io.n, c, k, A, B, {...q, text: q.s}); else { A(c); fxIn(io.n, c, FB, t, a, B, {...q, dur: du}); } return; } }
    if (out) { const du = dur(out), a = s.end - du; if (t > a) { const [A, seen] = main(s, t), B = next && aside('side', next, t, seen); if (B) B(c); else { c.fillStyle = '#000'; c.fillRect(0, 0, W, H); }      /* 最后一镜出场，后面是黑场 */ fxOut(out.n, c, FB, t, a, A, {...out.o, dur: du}); return; } }
    content(c, s, t);
  };

  // ───────── 给面板用 ─────────
  const val = v => typeof v === 'function' ? v() : v;
  o.shots = order; o.touched = i => !!mine(i);
  o.list = i => FONTS.at(i, () => {                                          // 这一镜现在的清单（带每一处的原样参数）
    const own = Object.values(slots).filter(s => s.shot === String(i)), pack = (s, e) => ({k: s.k, n: e ? e.n : s.n, o: {...(e && e.o)}, id: s.id, dn: s.n, d: Object.fromEntries([...Object.entries(s.d).map(([k, v]) => [k, val(v)]), ...(s.raw ? [['s', TX(s.raw)]] : [])]), no: s.no || [], keep: !!s.keep, raw: s.raw});
    const l = mine(i); return l ? l.map(e => e.id && slots[e.id] ? pack(slots[e.id], e) : {k: e.k, n: e.n, o: {...e.o}}) : own.map(s => pack(s));
  });
  o.origin = i => Object.values(slots).filter(s => s.shot === String(i)).map(s => ({k: s.k, n: s.n, o: {}, id: s.id}));
  o.kinds = i => ['in', 'out', 'cut', 'text', 'cloud', 'data', ...(slots[i + '/bg'] ? ['bg'] : []), 'link', 'hl'];
  return o;
})();
