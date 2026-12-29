// 时间轴：标尺 / 标记 / 镜头 / 动效 / 字幕 / 三条声音轨。一张画布画全部内容，播放头单独一层。
'use strict';
const TL = (() => {
  const $ = id => document.getElementById(id), GUT = 52, PAD = 8;
  const ROW = {rule: [0, 22], marks: [22, 22], shots: [46, 22], fx: [70, 34], subs: [106, 24], a0: [134, 34], a1: [170, 34], a2: [206, 34]}, HT = 244, LAB = [['标记', 'marks'], ['镜头', 'shots'], ['动效', 'fx'], ['字幕', 'subs'], ['口播', 'a0'], ['配乐', 'a1'], ['音效', 'a2']];
  const FXC = {cut: 'cut', in: 'in', out: 'out', text: 'text', cloud: 'text', data: 'text', link: 'cut', hl: 'hl', own: 'own'}      // 颜色在 editor.css 的 --t-*，浅色深色各一套;
  let tc, g, cw = 0, z = 1, x0 = 0, tracks = [], peaks = {}, locked = true, sel = null, dirty = true, drag = null, tip = null, follow = true, lastT = 0;
  const o = {sel: null}, zmin = () => (cw - GUT - PAD * 2) / D.DUR, X = t => GUT + PAD + (t - x0) * z, T = x => (x - GUT - PAD) / z + x0, fr = t => Math.round(Math.round(t * D.FPS) / D.FPS * 1000) / 1000;
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  o.tracks = () => tracks.map(t => ({...t, ...(ED.doc.audio[t.id] || {})})); o.base = id => tracks.find(t => t.id === id);
  o.subs = () => ED.SUB0.map((s, i) => { const e = ED.doc.subs[ED.subKey(s)] || {}; return {i, s, a: e.start ?? s[0], b: e.end ?? s[3], text: e.text ?? s[1], hide: !!e.hide, edited: Object.keys(e).length > 0}; });
  o.x = t => { const r = tc.getBoundingClientRect(); return [r.left + clamp(X(t), GUT, cw), r.top + 34]; };
  const lim = () => { z = clamp(z, zmin(), 240); x0 = clamp(x0, 0, Math.max(0, D.DUR - (cw - GUT - PAD * 2) / z)); };
  function slider() { $('tzoom').value = 100 * Math.log(z / zmin()) / Math.log(240 / zmin()); }
  function zoomTo(nz, px = X(player.t)) { const t = T(px); z = nz; lim(); x0 = t - (px - GUT - PAD) / z; lim(); slider(); o.paint(); }
  o.paint = () => { dirty = true; }; o.select = v => { sel = o.sel = v; dirty = true; };
  function clip(x, y, w, h, fill, stroke) { g.beginPath(); g.roundRect(x, y, Math.max(w, 2), h, Math.min(4, Math.max(w, 2) / 2)); g.fillStyle = fill; g.fill(); if (stroke) { g.strokeStyle = stroke; g.lineWidth = 1.5; g.stroke(); } }
  function label(s, x, y, w, col, h) { if (w < 16) return; g.save(); g.beginPath(); g.rect(x, y, w - 4, h); g.clip(); g.fillStyle = col; g.fillText(s, Math.max(x, GUT) + 6, y + h / 2 + .5); g.restore(); }
  function draw() {
    dirty = false; const d = devicePixelRatio || 1; if (tc.width !== Math.round(cw * d) || tc.height !== HT * d) { tc.width = Math.round(cw * d); tc.height = HT * d; tc.style.height = HT + 'px'; }
    g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, cw, HT); g.font = '11px -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif'; g.textBaseline = 'middle'; const C = {line: css('--line'), dim: css('--dim'), fg: css('--fg'), hi: css('--hi'), mark: css('--mark'), p2: css('--p2'), p3: css('--p3'), off: css('--off')}, V = {}; for (const k of ['cut', 'in', 'out', 'text', 'hl', 'own', 'sub', 'a0', 'a1', 'a2', 'w0', 'w1', 'w2', 'edit']) V[k] = css('--t-' + k);
    g.save(); g.beginPath(); g.rect(GUT, 0, cw - GUT, HT); g.clip();
    const step = [.1, .5, 1, 2, 5, 10, 20, 30, 60].find(s => s * z > 64) || 60; g.fillStyle = C.dim;
    for (let t = Math.floor(x0 / step) * step; t <= Math.min(D.DUR, T(cw)); t += step) { const x = X(t); g.fillStyle = C.line; g.fillRect(x, 14, 1, HT); g.fillStyle = C.dim; g.fillText(step < 1 ? t.toFixed(1) : `${Math.floor(t / 60)}:${String(Math.round(t % 60)).padStart(2, '0')}`, x + 4, 9); for (let k = 1; k < 5; k++) { g.fillStyle = C.line; g.fillRect(x + k * step * z / 5, 17, 1, 5); } }
    const vis = (a, b) => X(b) > GUT && X(a) < cw; let [y, h] = ROW.shots;
    D.shots.forEach((s, i) => { if (!vis(s.start, s.end)) return; const x = X(s.start), w = X(s.end) - x - 1; clip(x, y, w, h, i % 2 ? C.p2 : C.p3); label(`${s.i} ${s.text}`, x, y, w, C.dim, h); });
    [y, h] = ROW.fx; FXT.list().forEach(q => { if (!vis(q.a, q.b)) return; const hh = h / q.rows, yy = y + q.lane * hh, x = X(q.a), w = X(q.b) - x - 1, on = sel && sel.type === 'fx' && sel.id === q.key; clip(x, yy, w, hh - 1, V[FXC[q.kind] || 'own'], on ? C.hi : q.edited ? V.edit : null); if (q.rows === 2) label(q.name, x, yy, w, C.fg, hh - 1); });
    [y, h] = ROW.subs; o.subs().forEach(s => { if (!vis(s.a, s.b)) return; const x = X(s.a), w = X(s.b) - x - 1, on = sel && sel.type === 'sub' && sel.id === s.i; clip(x, y, w, h, s.hide ? C.p2 : V.sub, on ? C.hi : s.edited ? V.edit : null); label(s.text, x, y, w, s.hide ? C.dim : C.fg, h); });
    o.tracks().forEach(t => { if (!vis(t.start, t.start + t.dur)) return; const [y, h] = ROW['a' + t.lane], x = X(t.start), w = t.dur * z, on = sel && sel.type === 'audio' && sel.id === t.id; clip(x, y, w, h, t.mute ? C.p2 : V['a' + t.lane], on ? C.hi : null);
      const p = peaks[t.id]; if (p) { const k = Math.pow(10, t.volume / 20) * (t.lane === 1 ? 1.4 : 1), a = Math.max(x, GUT), b = Math.min(x + w, cw); g.fillStyle = t.mute ? C.off : V['w' + t.lane]; g.beginPath();
        for (let px = a; px < b; px += 1.5) { const s = T(px) - t.start, i0 = Math.floor((s + t.offset) * 50), i1 = Math.max(i0 + 1, Math.floor((s + 1.5 / z + t.offset) * 50)); let m = 0; for (let i = i0; i < i1; i++) if (p[i] > m) m = p[i]; const f = Math.min(1, t.fadeIn ? s / t.fadeIn : 1, t.fadeOut ? (t.dur - s) / t.fadeOut : 1), hh = Math.min(1, m / 100 * k * Math.max(0, f)) * (h - 6); g.rect(px, y + h / 2 - hh / 2, 1, Math.max(hh, .6)); } g.fill(); }
      label(t.name + (t.mute ? '（静音）' : ''), x, y, Math.max(w, 60), C.fg, 15); });
    [y, h] = ROW.marks; MARKS.visible().forEach(({m, n, draft}) => { if (m.t === null || m.t === undefined) return; const x = X(m.t), col = m.color || C.mark; if (m.end) { const w = X(m.end) - x; g.fillStyle = col + '44'; g.fillRect(x, y + 3, w, h - 6); g.fillStyle = col; g.fillRect(x, y + 3, 2, h - 6); g.fillRect(x + w - 3, y + 3, 3, h - 6); } if (x < GUT - 12 || x > cw + 12) return; g.globalAlpha = m.done ? .45 : 1; g.beginPath(); g.roundRect(x - 9, y + 3, 18, 16, 5); g.fillStyle = col; g.fill(); if (draft || MARKS.sel === m.id) { g.strokeStyle = C.fg; g.lineWidth = 2; g.stroke(); } g.fillStyle = '#0d1522'; g.font = '600 10px -apple-system'; g.textAlign = 'center'; g.fillText(n, x, y + 11.5); g.textAlign = 'left'; g.font = '11px -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif'; g.globalAlpha = 1; });
    g.restore(); g.fillStyle = C.dim; LAB.forEach(([t, k]) => g.fillText(t, 14, ROW[k][0] + ROW[k][1] / 2)); g.fillStyle = C.line; g.fillRect(GUT - 1, 0, 1, HT);
  }
  o.frame = (t, playing) => { if (!tc) return; let x = X(t); if (playing && follow && !drag && z > zmin() * 1.02 && (x > cw - 60 || x < GUT)) { x0 = t - 60 / z; lim(); dirty = true; x = X(t); } else if (!playing && !drag && t !== lastT && (x < GUT || x > cw)) { x0 = t - (cw - GUT) / 2 / z; lim(); dirty = true; x = X(t); } lastT = t; $('ph').style.transform = `translateX(${x}px)`; $('ph').style.visibility = x < GUT ? 'hidden' : ''; if (dirty) draw(); };
  function hit(x, y) {
    const t = T(x), row = Object.keys(ROW).find(k => y >= ROW[k][0] && y < ROW[k][0] + ROW[k][1] + 2), edge = (a, b) => { const w = (b - a) * z, e = Math.min(7, w / 4); return Math.abs(x - X(a)) < e ? 'a' : Math.abs(x - X(b)) < e ? 'b' : ''; };
    if (x < GUT) return {type: 'gut'};
    if (row === 'marks') { const v = MARKS.visible().filter(q => q.m.t !== null && q.m.t !== undefined).reverse(), e = v.find(({m}) => m.end && Math.abs(x - X(m.end)) < 6); if (e) return {type: 'mark', q: e, edge: 'b'}; const p = v.find(({m}) => Math.abs(x - X(m.t)) < 10) || v.find(({m}) => m.end && t > m.t && t < m.end); return p ? {type: 'mark', q: p, edge: ''} : {type: 'none'}; }
    if (row === 'shots') { const s = D.shots.find(s => s.start <= t && t < s.end); return s ? {type: 'shot', s} : {type: 'none'}; }
    if (row === 'fx') { const q = FXT.list().filter(q => x >= X(q.a) - 3 && x <= Math.max(X(q.b), X(q.a) + 3) + 1).map(q => [Math.abs(ROW.fx[0] + (q.lane + .5) * ROW.fx[1] / q.rows - y), q]).sort((a, b) => a[0] - b[0])[0]; return q ? {type: 'fx', q: q[1]} : {type: 'none'}; }
    if (row === 'subs') { const s = o.subs().find(s => t >= s.a - 3 / z && t < s.b); return s ? {type: 'sub', s, edge: edge(s.a, s.b)} : {type: 'none'}; }
    if (row && row[0] === 'a') { const a = o.tracks().filter(q => 'a' + q.lane === row).sort((p, q) => p.dur - q.dur).find(q => x >= X(q.start) - 4 && x <= Math.max(X(q.start + q.dur), X(q.start) + 8)); return a ? {type: 'audio', a, edge: locked || a.lane === 0 ? '' : edge(a.start, a.start + a.dur)} : {type: 'none'}; }
    return {type: 'rule'};
  }
  const pos = e => { const r = tc.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  function down(e) {
    if (e.button) return; const [x, y] = pos(e), h = hit(x, y); if (h.type === 'gut') return; tc.setPointerCapture(e.pointerId); drag = {h, x, moved: false, tag: 'drag' + Date.now(), t: T(x)};
    if (h.type === 'rule' || h.type === 'none') { drag.scrub = true; player.seekPaused(clamp(T(x), 0, D.DUR)); }
    if (h.type === 'sub') { drag.a = h.s.a; drag.b = h.s.b; const v = o.subs().filter(q => !q.hide && q.i !== h.s.i); drag.lo = Math.max(0, ...v.filter(q => q.b <= h.s.a + .001).map(q => q.b)); drag.hi = Math.min(D.DUR, ...v.filter(q => q.a >= h.s.b - .001).map(q => q.a)); }
  }
  function move(e) {
    const [x, y] = pos(e); if (!drag) { hover(x, y, e); return; } if (tip) { tip.remove(); tip = null; }
    if (drag.scrub) return player.seek(clamp(T(x), 0, D.DUR)); if (!drag.moved && Math.abs(x - drag.x) < 4) return; const {h} = drag, dt = T(x) - drag.t, r3 = v => Math.round(v * 1000) / 1000; drag.moved = true;
    if (h.type === 'sub') { let {a, b, lo, hi} = drag; if (h.edge === 'a') a = clamp(fr(a + dt), lo, b - .1); else if (h.edge === 'b') b = clamp(fr(b + dt), a + .1, hi); else { const w = b - a, n = clamp(fr(a + dt), lo, Math.max(lo, hi - w)); a = n; b = r3(n + w); if (b > hi) b = hi; } EDITOR.change(d => { EDITOR.sset(d, h.s.s, 'start', r3(a), h.s.s[0]); EDITOR.sset(d, h.s.s, 'end', r3(b), h.s.s[3]); }, drag.tag); }
    else if (h.type === 'audio' && !locked && h.a.lane) { const q = h.a, n = {}; if (h.edge === 'a') { const s = clamp(dt, -Math.min(q.offset, q.start), q.dur - .1); n.start = r3(q.start + s); n.offset = r3(q.offset + s); n.dur = r3(q.dur - s); } else if (h.edge === 'b') n.dur = r3(clamp(q.dur + dt, .1, q.len - q.offset)); else n.start = r3(clamp(q.start + dt, 0, D.DUR - .1)); EDITOR.setTrack(q.id, n, drag.tag); }
    else if (h.type === 'mark' && h.edge === 'b') MARKS.setEnd(h.q, fr(clamp(T(x), h.q.m.t + .1, D.DUR)), drag.tag);
  }
  function up(e) {
    if (!drag) return; const {h, moved, x} = drag; drag = null; dirty = true;
    if (moved) { EDITOR.dropped(); return; }
    if (h.type === 'mark') { if (!h.q.draft) MARKS.open(h.q.m.id); } else if (h.type === 'shot') player.seekPaused(h.s.start + .02); else if (h.type === 'sub') { o.select({type: 'sub', id: h.s.i}); player.seekPaused(h.s.a + .05); EDITOR.focusSub(h.s.i); } else if (h.type === 'fx') { const q = h.q; o.select({type: 'fx', id: q.key}); player.seekPaused(q.a + Math.min((q.b - q.a) * .5, .5)); EDITOR.focusFx(q.shot); } else if (h.type === 'audio') { o.select({type: 'audio', id: h.a.id}); player.seekPaused(clamp(T(x), 0, D.DUR)); EDITOR.focusTrack(h.a.id); }
  }
  function hover(x, y, e) {
    const h = hit(x, y); tc.style.cursor = h.edge ? 'ew-resize' : h.type === 'audio' ? (locked || !h.a.lane ? 'pointer' : 'grab') : ['mark', 'shot', 'sub', 'fx'].includes(h.type) ? 'pointer' : 'default';
    const s = h.type === 'sub' ? h.s.text : h.type === 'fx' ? `${FXT.KIND[h.q.kind]}　${h.q.name}　${(h.q.b - h.q.a).toFixed(1)} 秒${h.q.kind === 'own' ? '　（专门写的，发标记给负责 AI 改）' : '　双击换动效'}` : h.type === 'shot' ? `第 ${h.s.i} 镜 ${h.s.text}` : h.type === 'audio' ? `${h.a.name}　${h.a.volume.toFixed(1)} dB` : h.type === 'mark' ? h.q.m.text : ''; if (!s) { if (tip) tip.remove(); tip = null; return; }
    if (!tip) { tip = document.createElement('div'); tip.id = 'tip'; document.body.append(tip); } tip.textContent = s; tip.style.left = Math.min(e.clientX + 12, innerWidth - 330) + 'px'; tip.style.top = e.clientY - 32 + 'px';
  }
  o.init = m => {
    tracks = m.tracks; peaks = m.peaks; tc = $('tc'); g = tc.getContext('2d'); let vol = 1, muted = false;
    new ResizeObserver(() => { const fit = !cw || z <= zmin() * 1.001; cw = $('lanes').clientWidth; if (!cw) return; if (fit) z = zmin(); lim(); slider(); dirty = true; o.frame(player.t); }).observe($('lanes')); cw = $('lanes').clientWidth; z = zmin();
    tc.onpointerdown = down; tc.onpointermove = move; tc.onpointerup = up; tc.onpointercancel = () => { drag = null; }; tc.ondblclick = e => { const q = hit(...pos(e)); if (q.type === 'fx' && q.q.kind !== 'own') FXP.open(q.q.shot); }; tc.onpointerleave = () => { if (tip) tip.remove(); tip = null; };
    tc.addEventListener('wheel', e => { e.preventDefault(); if (e.ctrlKey || e.metaKey) zoomTo(z * Math.exp(-e.deltaY * .01), pos(e)[0]); else { x0 += (Math.abs(e.deltaX) > Math.abs(e.deltaY) ? e.deltaX : e.deltaY) / z; lim(); dirty = true; } o.frame(player.t); }, {passive: false});
    const re = f => () => { f(); o.frame(player.t); }; $('zin').onclick = re(() => zoomTo(z * 1.6)); $('zout').onclick = re(() => zoomTo(z / 1.6)); $('zfit').onclick = re(() => zoomTo(zmin())); $('tzoom').oninput = re(() => zoomTo(zmin() * Math.pow(240 / zmin(), $('tzoom').value / 100)));
    const lk = () => { $('lock').textContent = locked ? '声音已锁定' : '声音可拖动'; $('lock').title = locked ? '点一下解锁，才能在时间轴上拖动配乐和音效' : '点一下锁住，防止误拖'; $('lock').setAttribute('aria-pressed', !locked); }; $('lock').onclick = () => { locked = !locked; lk(); }; lk();
    const vm = () => { player.volume(vol, muted); $('mute').innerHTML = EDITOR.icon(muted ? 'mute' : 'vol'); $('mute').setAttribute('aria-pressed', muted); }; $('mute').onclick = () => { muted = !muted; vm(); }; $('vol').oninput = () => { vol = $('vol').value / 100; muted = false; vm(); }; vm();
    $('fold').onclick = () => { $('tl').classList.toggle('fold'); $('fold').setAttribute('aria-pressed', $('tl').classList.contains('fold')); };
  };
  return o;
})();
