// 标记：点选、框选、画笔、直线、箭头、矩形、圆形、文字、橡皮；输入条浮在目标旁边，连线到时间轴；保存时自动截图。
'use strict';
const MARKS = (() => {
  const $ = id => document.getElementById(id), NS = 'http://www.w3.org/2000/svg', COLS = ['#6fb1ff', '#ff7a6b', '#ffc857', '#74d99f', '#ffffff'], WID = [5, 10, 18];
  const TOOLS = [['pick', '点选或拖出一块', 'V'], ['pen', '画笔', 'P'], ['line', '直线', 'L'], ['arrow', '箭头', 'A'], ['rect', '矩形', 'R'], ['oval', '圆形', 'O'], ['text', '写字', 'T'], ['erase', '橡皮', 'E']];
  const o = {sel: null}; let draft = null, tool = '', color = COLS[0], width = WID[1], filter = 'todo', order = 'time', act = null, comp, ta, R = {}, busy = false, sig = '', seq = 0;
  const S3 = v => Math.round(v * 1000) / 1000, h = (...a) => EDITOR.h(...a), ic = n => EDITOR.icon(n), list = () => ED.doc.markers, blank = () => ({id: null, t: S3(player.t), end: null, x: null, y: null, w: null, h: null, shapes: [], text: '', color, files: []});
  o.count = () => list().filter(m => !m.done).length; o.busy = () => !!draft || busy; const numOf = id => id ? list().findIndex(m => m.id === id) + 1 : list().length + 1;
  // 现在该显示的标记（带编号）；正在写的那条用草稿代替
  o.visible = () => { const v = list().map((m, i) => ({m, n: i + 1})).filter(q => (filter === 'all' || (filter === 'done') === !!q.m.done) && !(draft && draft.id === q.m.id)); if (draft && active()) v.push({m: draft, n: numOf(draft.id), draft: true}); return v; };
  const active = () => draft && (draft.id || draft.x !== null || draft.shapes.length || draft.text || tool || draft.files.length), placed = d => d.x !== null || d.shapes.length > 0;

  // ───────── 画面上的图形 ─────────
  const el = (n, a, kids = []) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); e.append(...kids); return e; };
  function shape(s, i) {
    const a = {fill: 'none', stroke: s.color, 'stroke-width': s.width, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'data-i': i}, [p, q] = [s.pts[0], s.pts[s.pts.length - 1]], box = [Math.min(p[0], q[0]), Math.min(p[1], q[1]), Math.abs(p[0] - q[0]), Math.abs(p[1] - q[1])];
    if (s.tool === 'pen') return el('path', {...a, d: 'M' + s.pts.map(v => v.join(' ')).join('L') + (s.pts.length < 2 ? 'l.1 0' : '')}); if (s.tool === 'line') return el('path', {...a, d: `M${p}L${q}`});
    if (s.tool === 'arrow') { const g = Math.atan2(q[1] - p[1], q[0] - p[0]), L = 22 + s.width * 2.4, w = d => `${q[0] - L * Math.cos(g + d)} ${q[1] - L * Math.sin(g + d)}`; return el('path', {...a, d: `M${p}L${q}M${w(.5)}L${q}L${w(-.5)}`}); }
    if (s.tool === 'rect') return el('rect', {...a, x: box[0], y: box[1], width: box[2], height: box[3], rx: 8}); if (s.tool === 'oval') return el('ellipse', {...a, cx: box[0] + box[2] / 2, cy: box[1] + box[3] / 2, rx: box[2] / 2, ry: box[3] / 2});
    const t = el('text', {x: p[0], y: p[1], fill: s.color, stroke: '#000a', 'stroke-width': 8, 'paint-order': 'stroke', 'font-size': 34 + s.width * 2.4, 'font-weight': 600, 'font-family': '-apple-system, PingFang SC, Microsoft YaHei, sans-serif', 'dominant-baseline': 'middle', 'data-i': i}); t.textContent = s.text; return t;
  }
  const anchorOf = m => { if (m.x !== null && m.x !== undefined) return m.w ? [m.x + m.w / 2, m.y] : [m.x, m.y]; const p = (m.shapes || []).flatMap(s => s.pts); return p.length ? [Math.min(...p.map(q => q[0])) / 2 + Math.max(...p.map(q => q[0])) / 2, Math.min(...p.map(q => q[1]))] : null; };
  function group(m, n, isDraft, badge = true) {
    const col = m.color || COLS[0], kids = [], a = anchorOf(m); if (m.x !== null && m.x !== undefined) { if (m.w) kids.push(el('rect', {x: m.x, y: m.y, width: m.w, height: m.h, rx: 10, fill: col + '14', stroke: '#0009', 'stroke-width': 9}), el('rect', {x: m.x, y: m.y, width: m.w, height: m.h, rx: 10, fill: 'none', stroke: col, 'stroke-width': 5})); else kids.push(el('circle', {cx: m.x, cy: m.y, r: 17, fill: 'none', stroke: '#0009', 'stroke-width': 9}), el('circle', {cx: m.x, cy: m.y, r: 17, fill: col + '33', stroke: col, 'stroke-width': 5})); }
    (m.shapes || []).forEach((s, i) => kids.push(shape(s, i))); if (a && badge) { const [x, y] = [clamp(a[0], 32, W - 32), Math.max(28, a[1] - (m.x === null || m.x === undefined ? 46 : m.w ? 0 : 48))], t = el('text', {x, y: y + 1, fill: '#0d1522', 'font-size': 27, 'font-weight': 700, 'font-family': '-apple-system', 'text-anchor': 'middle', 'dominant-baseline': 'central'}); t.textContent = n; kids.push(el('rect', {x: x - 27, y: y - 21, width: 54, height: 42, rx: 11, fill: col, stroke: '#0008', 'stroke-width': 2}), t); }
    const g = el('g', {class: isDraft ? 'draft' : 'pin', opacity: m.done ? .5 : 1}, kids); if (!isDraft) { g.append(el('title', {}, [m.text || ''])); g.addEventListener('click', () => o.open(m.id)); g.addEventListener('pointerdown', e => e.stopPropagation()); } return g;
  }
  const shows = (m, t) => m.t !== null && m.t !== undefined && (m.end ? t >= m.t - .02 && t <= m.end : Math.abs(t - m.t) < .4);
  o.paint = (force = false) => { const t = player.t, v = o.visible().filter(q => placed({x: null, shapes: [], ...q.m}) && (q.draft ? !player.playing && shows(q.m, t) : shows(q.m, t))), s = JSON.stringify([v.map(q => [q.m, q.n]), o.sel]); if (force || s !== sig) { sig = s; $('anno').replaceChildren(...v.map(q => group(q.m, q.n, q.draft))); } wire(); };

  // ───────── 输入条：平时停在画面下方，选了位置就浮到目标旁边 ─────────
  function build() {
    ta = h('textarea', {rows: 1, maxLength: 4000, placeholder: '写下要改的地方', 'aria-label': '修改意见'}); for (const k of ['top', 'left', 'right', 'files', 'bot']) R[k] = h('div', {className: 'row' + (k === 'top' ? ' tools' : '')}); R.files.style.flexWrap = 'wrap'; comp = h('div', {id: 'comp'}, R.top, h('div', {className: 'row'}, R.left, ta, R.right), R.files, R.bot); $('slot').append(comp);
    ta.addEventListener('input', () => { ensure().text = ta.value; grow(); if (!comp.classList.contains('on')) sync(); TL.paint(); }); ta.addEventListener('focus', () => { player.pause(); ensure(); sync(); });
    ta.addEventListener('blur', () => setTimeout(() => { if (draft && !active() && document.activeElement !== ta) { draft = null; sync(); } }, 150));
    ta.addEventListener('keydown', e => { if (e.isComposing || e.keyCode === 229) return; if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); save(); } if (e.key === 'Escape') { e.stopPropagation(); o.cancel(); } });
    ta.addEventListener('paste', e => { const f = [...e.clipboardData.files]; if (f.length) { e.preventDefault(); attach(f); } });
    for (const z of [comp, $('stage')]) { z.addEventListener('dragover', e => e.preventDefault()); z.addEventListener('drop', e => { e.preventDefault(); if (e.dataTransfer.files.length) { ensure(); attach([...e.dataTransfer.files]); } }); } sync();
  }
  const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(130, ta.scrollHeight) + 'px'; place(); }, ensure = () => draft || (draft = blank());
  function sync() {
    const on = !!active() || (!!draft && document.activeElement === ta), d = draft || blank(), I = (n, label, fn, a = {}) => h('button', {className: 'ico', innerHTML: ic(n), title: label, 'aria-label': label, onclick: fn, onmousedown: e => e.preventDefault(), ...a}); if (ta.value !== (draft ? draft.text : '')) ta.value = draft ? draft.text : '';
    ta.placeholder = tool === 'pick' ? '点画面上的位置，或拖出一块' : tool === 'erase' ? '点一下图形就擦掉' : tool === 'text' ? '点画面上要写字的位置' : tool ? '在画面上画，再写怎么改' : '写下要改的地方';
    const fl = floating(), swatch = () => COLS.map(c => h('button', {className: 'sw', style: `background:${c}`, title: '颜色', 'aria-label': '颜色 ' + c, 'aria-pressed': c === (draft ? draft.color : color), onmousedown: e => e.preventDefault(), onclick: () => { color = c; if (draft) draft.color = c; sync(); o.paint(true); TL.paint(); TL.frame(player.t); }}));
    const range = () => d.t === null ? [h('label', {}, '全片，不限时间')] : [h('label', {className: 'num'}, EDITOR.fmt(d.t)), h('label', {title: '这条意见管一段时间，不只这一帧'}, h('input', {type: 'checkbox', checked: !!d.end, onchange: e => { ensure().end = e.target.checked ? S3(Math.min(D.DUR, d.t + 2)) : null; sync(); TL.paint(); TL.frame(player.t); }}), '一段时间'), d.end ? h('label', {}, '到', h('input', {type: 'number', step: .1, style: 'width:70px', 'aria-label': '结束秒', value: d.end, onchange: e => { const v = S3(+e.target.value); if (v > d.t && v <= D.DUR) d.end = v; e.target.value = d.end; TL.paint(); TL.frame(player.t); }}), '秒') : null];
    const set = (r, kids) => { r.replaceChildren(...kids.filter(Boolean)); r.style.display = kids.length ? '' : 'none'; };
    set(R.top, !on || fl ? [] : [...(d.t === null ? [] : [...TOOLS.map(([k, n, key]) => I(k, `${n}（${key}）`, () => o.tool(tool === k ? '' : k), {'aria-pressed': tool === k})), h('span', {className: 'sep'}), ...swatch(), h('button', {className: 'mini', title: '线条粗细', textContent: ['细', '中', '粗'][WID.indexOf(width)], onmousedown: e => e.preventDefault(), onclick: () => { width = WID[(WID.indexOf(width) + 1) % 3]; sync(); }})]), h('span', {className: 'grow'}), ...range()]);
    set(R.left, [on ? h('span', {className: 'no', textContent: numOf(d.id)}) : h('button', {className: 'mini', style: 'display:inline-flex;gap:6px;align-items:center;height:30px', onclick: () => o.tool('pick')}, h('span', {innerHTML: ic('pick')}), '点选标记 ', h('kbd', {textContent: 'M'}))]);
    set(R.right, on ? [I('clip', '添加附件（也可以粘贴或拖进来）', pickFile), fl ? null : h('button', {className: 'mini', textContent: '取消', title: 'Esc', onmousedown: e => e.preventDefault(), onclick: o.cancel}), h('button', {className: 'pri mini', textContent: busy ? '正在存…' : '保存', disabled: busy, title: '回车保存，Shift+回车换行', onclick: save})] : []);
    set(R.files, on ? d.files.map((f, i) => chip(f, () => { d.files.splice(i, 1); sync(); })) : []);
    set(R.bot, on && fl ? [I('pen', '再画几笔（画笔、箭头、圆形…）', () => o.tool('pen')), ...swatch(), h('span', {className: 'sep'}), ...range(), h('span', {className: 'grow'}), h('button', {className: 'mini', textContent: '取消', title: 'Esc', onclick: o.cancel})] : []);
    comp.classList.toggle('on', on); grow();
  }
  const floating = () => !!(draft && !act && (!tool || tool === 'pick') && anchorOf({x: null, ...draft}));
  const chip = (f, del) => h('span', {className: 'chip'}, /\.(png|jpe?g|webp|gif)$/i.test(f.path) ? h('img', {src: f.path, alt: ''}) : null, h('span', {textContent: f.name, title: f.name}), del ? h('button', {textContent: '×', 'aria-label': '去掉 ' + f.name, onclick: del}) : null);
  const scr = (x, y) => { const r = $('c').getBoundingClientRect(); return [r.left + x / W * r.width, r.top + y / H * r.height]; };
  function place() {                                       // 只有点选、框选，或画完开始写字时才浮动，正在画的时候停在下方不挡画面
    if (!comp) return; const a = floating() && anchorOf({x: null, ...draft}); comp.classList.toggle('float', !!a); if (!a) { comp.style.left = comp.style.top = ''; wire(); return; }
    const st = $('viewer').getBoundingClientRect(), w = comp.offsetWidth, hh = comp.offsetHeight, bot = draft.w ? draft.y + draft.h : Math.max(a[1] + 20, ...draft.shapes.flatMap(s => s.pts.map(p => p[1]))), [ax, ay] = scr(...a), by = scr(0, bot)[1]; let y = ay - hh - 44; if (y < st.top + 6) y = by + 18; y = clamp(y, st.top + 6, innerHeight - hh - 8);
    comp.style.left = clamp(ax - w / 2, st.left + 6, Math.max(st.left + 6, st.right - w - 6)) + 'px'; comp.style.top = y + 'px'; wire();
  }
  function wire() { const p = $('wire').firstElementChild; if (!comp || !active() || draft.t === null || player.playing || $('tl').classList.contains('fold')) return p.setAttribute('d', ''); const c = comp.getBoundingClientRect(), [x1, y1] = TL.x(draft.t), x0 = c.left + c.width / 2, y0 = c.bottom, m = Math.max(30, (y1 - y0) / 2); p.setAttribute('d', `M${x0} ${y0}C${x0} ${y0 + m} ${x1} ${y1 - m} ${x1} ${y1 - 8}`); }
  o.place = place;

  // ───────── 工具和鼠标 ─────────
  o.tool = k => { tool = k; if (k) { player.pause(); ensure(); if (!shows(draft, player.t)) { if (!placed(draft)) draft.t = S3(player.t); else player.seekPaused(draft.t); } } document.body.classList.toggle('pick', !!k); document.body.classList.toggle('erase', k === 'erase'); sync(); o.paint(true); TL.paint(); TL.frame(player.t); };
  const pt = e => { const r = $('c').getBoundingClientRect(); return [Math.round(clamp((e.clientX - r.left) / r.width, 0, 1) * W), Math.round(clamp((e.clientY - r.top) / r.height, 0, 1) * H)]; };
  function pdown(e) {
    if (!tool || e.button || document.body.classList.contains('pan')) return; e.preventDefault(); const p = pt(e); ensure(); if (tool === 'erase') { const i = e.target.dataset && e.target.dataset.i; if (i !== undefined && e.target.closest('.draft')) draft.shapes.splice(+i, 1); else if (draft.x !== null) draft.x = draft.y = draft.w = draft.h = null; o.paint(true); return sync(); }
    if (tool === 'text') return typeText(e, p); $('anno').setPointerCapture(e.pointerId); act = {p, sx: e.clientX, sy: e.clientY}; if (tool === 'pick') Object.assign(draft, {x: p[0], y: p[1], w: null, h: null}); else { act.s = {tool, color: draft.color, width, pts: [p, p]}; draft.shapes.push(act.s); } o.paint(true); place();
  }
  function pmove(e) { if (!act) return; const p = pt(e), q = act.p; if (tool === 'pick') { const far = Math.hypot(e.clientX - act.sx, e.clientY - act.sy) > 6; Object.assign(draft, far ? {x: Math.min(p[0], q[0]), y: Math.min(p[1], q[1]), w: Math.max(4, Math.abs(p[0] - q[0])), h: Math.max(4, Math.abs(p[1] - q[1]))} : {x: q[0], y: q[1], w: null, h: null}); } else if (tool === 'pen') { const l = act.s.pts[act.s.pts.length - 1]; if (Math.hypot(l[0] - p[0], l[1] - p[1]) > 5) act.s.pts.push(p); } else act.s.pts[1] = p; o.paint(true); }
  function pup() { if (!act) return; const s = act.s; act = null; if (s && s.tool !== 'pen' && Math.hypot(s.pts[0][0] - s.pts[1][0], s.pts[0][1] - s.pts[1][1]) < 8) draft.shapes.pop(); if (tool === 'pick') { tool = ''; document.body.classList.remove('pick'); } sync(); o.paint(true); ta.focus(); }
  function typeText(e, p) { const old = $('txtIn'); if (old) old.remove(); const i = h('input', {id: 'txtIn', type: 'text', maxLength: 60, placeholder: '写字，回车确定', style: `left:${Math.min(e.clientX, innerWidth - 210)}px;top:${e.clientY - 15}px`}); let done = false; const end = ok => { if (done) return; done = true; const v = i.value.trim(); i.remove(); if (ok && v && draft) { draft.shapes.push({tool: 'text', color: draft.color, width, pts: [p], text: v}); o.paint(true); sync(); } }; i.onkeydown = q => { q.stopPropagation(); if (q.isComposing || q.keyCode === 229) return; if (q.key === 'Enter') end(true); if (q.key === 'Escape') end(false); }; i.onblur = () => end(true); document.body.append(i); setTimeout(() => i.focus()); }

  // ───────── 附件、截图、保存 ─────────
  const b64 = b => new Promise((r, j) => { const f = new FileReader(); f.onload = () => r(f.result.split(',')[1]); f.onerror = j; f.readAsDataURL(b); }), up = async (id, name, blob) => EDITOR.api('upload', {id, name, data: await b64(blob)});
  function pickFile() { const i = h('input', {type: 'file', multiple: true, onchange: () => attach([...i.files])}); i.click(); }
  async function attach(fs) { const d = ensure(); for (const f of fs) { if (d.files.length >= 6) { EDITOR.warn('一条标记最多 6 个附件'); break; } if (f.size > 10 * 1024 * 1024) { EDITOR.warn(`${f.name} 超过 10 MB，没有加`); continue; } try { d.files.push(await up('fj' + Date.now().toString(36) + (seq++), f.name || '粘贴的图片.png', f)); } catch (e) { EDITOR.warn(e.message); } } sync(); }
  async function shot(d, n) {                                 // 用户看到的那一帧加上标注，缩到 1280 宽
    await player.settle(d.t); const c = document.createElement('canvas'); c.width = 1280; c.height = 720; const g = c.getContext('2d'); g.drawImage(player.canvas, 0, 0, 1280, 720);
    if (placed(d)) { const s = el('svg', {xmlns: NS, viewBox: '0 0 1920 1080', width: 1280, height: 720}, [group(d, n, true)]), im = new Image(); im.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(new XMLSerializer().serializeToString(s)); await im.decode(); g.drawImage(im, 0, 0, 1280, 720); }
    return new Promise(r => c.toBlob(r, 'image/jpeg', .88));
  }
  async function save() {
    if (busy || !draft) return; if (!draft.text.trim() && !placed(draft) && !draft.files.length) { ta.focus(); return EDITOR.warn('写一句要怎么改'); } busy = true; tool = ''; document.body.classList.remove('pick', 'erase'); sync(); const d = draft;
    try {
      const old = d.id && list().find(m => m.id === d.id), id = d.id || Date.now().toString(36) + Math.random().toString(36).slice(2, 6), {id: _, ...rest} = d, s = d.t === null ? null : D.shots.find(q => q.start <= d.t && d.t < q.end), img = d.t === null ? null : (await up(id, '画面.jpg', await shot(d, numOf(d.id)))).path;
      const m = {...rest, id, text: d.text.trim(), shot: s ? s.i : null, shot_img: img, done: false, created: old ? old.created : new Date().toISOString()}; if (d.shapes.length === 0) delete m.shapes;
      EDITOR.change(q => { const i = q.markers.findIndex(v => v.id === id); if (i < 0) q.markers.push(m); else q.markers[i] = m; }); draft = null; o.sel = id; if (filter === 'done') filter = 'todo'; ta.blur(); EDITOR.show('marks');
    } catch (e) { EDITOR.warn('标记没存上：' + e.message); } finally { busy = false; sync(); o.paint(true); TL.paint(); TL.frame(player.t); }
  }
  o.cancel = () => { if (busy) return; const x = $('txtIn'); if (x) x.remove(); draft = null; tool = ''; act = null; document.body.classList.remove('pick', 'erase'); ta.blur(); sync(); o.paint(true); TL.paint(); TL.frame(player.t); };
  o.open = id => { if (busy) return; const m = list().find(q => q.id === id); if (!m) return; const same = draft && draft.id === id; if (draft && !same && (draft.text || placed(draft)) && !draft.id) { EDITOR.warn('先保存或取消正在写的这条'); return ta.focus(); } o.sel = id; if (m.t !== null && m.t !== undefined) player.seekPaused(m.t); if (!same) draft = {...blank(), x: null, shapes: [], files: [], ...JSON.parse(JSON.stringify(m))}; delete draft.shot_img; delete draft.reply; delete draft.done; delete draft.doneAt; delete draft.status; delete draft.statusAt; delete draft.note; delete draft.shot; tool = ''; document.body.classList.remove('pick', 'erase'); sync(); EDITOR.show('marks'); o.paint(true); ta.focus(); };
  o.focusCard = id => { o.sel = id; const m = list().find(q => q.id === id); if (m && m.t !== null && m.t !== undefined) player.seekPaused(m.t); EDITOR.render(); };
  o.remove = id => { if (draft && draft.id === id) { draft = null; tool = ''; sync(); } EDITOR.change(d => { d.markers = d.markers.filter(m => m.id !== id); }); EDITOR.render(); };
  o.setEnd = (q, v, tag) => { if (q.draft) { if (draft) draft.end = S3(v); sync(); TL.paint(); } else EDITOR.change(d => { const m = d.markers.find(k => k.id === q.m.id); if (m) m.end = S3(v); }, tag); };
  o.changed = () => { if (draft && draft.id && !list().some(m => m.id === draft.id)) { draft = null; sync(); } o.paint(true); };

  // ───────── 修改单 ─────────
  o.cards = shot => list().filter(m => m.shot === shot).map(m => $('panel').querySelector(`.card[data-id="${m.id}"]`)).filter(Boolean);      // 这一镜的标记
  o.panel = () => {
    const all = list().map((m, i) => ({m, n: i + 1})), f = {todo: q => !q.m.done, done: q => q.m.done, all: () => true}, v = all.filter(f[filter]); if (order === 'time') v.sort((a, b) => (a.m.t ?? -1) - (b.m.t ?? -1));
    const pill = (k, t) => h('button', {textContent: `${t} ${all.filter(f[k]).length}`, 'aria-pressed': filter === k, onclick: () => { filter = k; EDITOR.render(); o.paint(true); TL.paint(); TL.frame(player.t); }});
    return [h('div', {className: 'pills'}, pill('todo', '待处理'), pill('done', '已完成'), pill('all', '全部'), h('span', {className: 'grow'}), h('button', {className: 'mini', textContent: order === 'time' ? '按时间' : '按编号', title: '切换排序', onclick: () => { order = order === 'time' ? 'no' : 'time'; EDITOR.render(); }}), h('button', {className: 'ico', innerHTML: ic('plus'), title: '写一条全片的要求，不限时间', 'aria-label': '写一条全片的要求', onclick: () => { if (draft && active() && !draft.id) return ta.focus(); draft = {...blank(), t: null}; tool = ''; sync(); ta.focus(); }})),
      ...(v.length ? v.map(({m, n}) => h('div', {className: 'card' + (m.done ? ' done' : '') + (o.sel === m.id ? ' sel' : ''), tabIndex: 0, role: 'button', 'data-id': m.id, onclick: e => { if (!e.target.closest('button,a')) o.focusCard(m.id); }, onkeydown: e => { if (e.key === 'Enter' && e.target === e.currentTarget) o.open(m.id); }},
        h('div', {className: 'head'}, h('span', {className: 'no', textContent: n, style: `--c:${m.color || COLS[0]}`}), h('span', {className: 'num', textContent: m.t === null || m.t === undefined ? '全片' : EDITOR.fmt(m.t) + (m.end ? ' – ' + EDITOR.fmt(m.end) : '')}), h('span', {textContent: m.shot ? `第 ${m.shot} 镜` : ''}), h('span', {className: 'grow'})), badge(m), m.note && !m.done ? h('div', {className: 'reply', textContent: m.note}) : null,
        m.text ? h('p', {textContent: m.text}) : null, o.sel === m.id && m.shot_img ? h('img', {className: 'sh', src: m.shot_img, alt: '标记时的画面', loading: 'lazy'}) : null, m.files && m.files.length ? h('div', {className: 'line', style: 'margin:0'}, ...m.files.map(q => h('a', {href: q.path, target: '_blank', style: 'color:inherit;text-decoration:none'}, chip(q)))) : null, m.reply ? h('div', {className: 'reply', textContent: 'AI：' + m.reply}) : null,
        o.sel === m.id ? h('div', {className: 'acts'}, h('button', {className: 'mini', textContent: '编辑', onclick: () => o.open(m.id)}), h('button', {className: 'mini', textContent: m.done ? '重新打开' : '标为完成', onclick: () => { EDITOR.change(d => { const q = d.markers.find(k => k.id === m.id); q.done = !q.done; delete q.status; q.statusAt = Date.now() / 1000; delete q.note; }); EDITOR.render(); }}), h('button', {className: 'mini', textContent: '删除', onclick: () => o.remove(m.id)})) : null))
        : [h('div', {className: 'empty'}, h('b', {textContent: filter === 'done' ? '还没有改好的' : '还没有修改要求'}), filter === 'done' ? '' : '按 M 点画面上的位置，或拖出一块，写下怎么改。')])];
  };
  // ───────── 和负责 AI 的往来：没发送 → 已发送 → 已收到 → 处理中 → 已完成 ─────────
  let online = false, working = false; const ago = t => { const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 60 ? `${s} 秒` : s < 3600 ? `${Math.floor(s / 60)} 分 ${s % 60} 秒` : `${Math.floor(s / 3600)} 小时`; };
  const live = () => online || working;      // 两种都算“在”：在等你发，或正在改。所有提示只看这一个，免得上面说在改、下面说离线
  // 文案写给第一次用的同事看：说清现在怎样、要不要动手，不用“上线、断开、监听、终端”这类词（用户 2026-12-27）
  const stat = m => { if (m.done) return ['已完成', 'ok']; const on = live(), c = on ? 'wait' : 'off'; return {sent: [on ? '已发送，等待负责 AI 接单' : '已保存，等待负责 AI 接单', c], seen: [on ? 'AI 已接单，排队中' : '已接单，等待负责 AI 开始处理', c], doing: on ? [`AI 正在处理　${m.statusAt ? ago(m.statusAt) : ''}`, 'busy'] : ['尚未完成，等待负责 AI 继续处理', 'off'], ask: ['负责 AI 需要你确认，点“编辑”回复', 'ask']}[m.status] || ['还没发给负责 AI', '']; };
  const fresh = m => !m.done && (!m.status || m.status === 'ask'), badge = m => { const [t, c] = stat(m); return h('span', {className: 'st ' + c, 'data-st': m.id, textContent: t}); };
  const tick = () => document.querySelectorAll('[data-st]').forEach(e => { const m = list().find(q => q.id === e.dataset.st); if (!m) return; const [t, c] = stat(m); if (e.textContent !== t) e.textContent = t; e.className = 'st ' + c; });
  // 连接状态放在顶部“已保存”旁边；面板底部只在有事要做时才出现
  const queue = () => list().filter(m => !m.done && ['sent', 'seen', 'doing'].includes(m.status));
  o.link = () => { const q = queue(), n = q.length, e = $('link'), on = live(), doing = working || q.some(m => m.status === 'doing'), t = !on ? (n ? `${n} 条等待负责 AI 接单` : '等待负责 AI 接单') : doing && n ? `AI 正在处理，还剩 ${n} 条` : n ? `AI 已接 ${n} 条` : 'AI 在线';
    if (e.textContent !== t) e.textContent = t; e.className = on ? (n ? 'busy' : '') : n ? 'bad' : 'off'; e.title = on ? '写好修改要求，点“发给负责 AI”即可提交' : '修改要求照样可以写、可以发，都会存好；CCDesk 会在绑定的 AI 对话空闲时自动派单'; };
  o.online = (v, k = false) => { const was = live(); online = v; working = k; tick(); o.link(); if (was !== live()) EDITOR.foot(); };
  // 底部只在需要你动手时出现：有没发的 → 发送按钮；发了但还没人接单 → 告诉你怎么叫它。绝不弹窗、不开新终端（用户 2026-12-27 定）
  o.foot = (root, cmd) => {
    const un = list().filter(m => !m.done && !m.status), n = un.length, w = queue().length, out = [];
    if (n) out.push(h('button', {className: 'pri', style: 'justify-content:center', textContent: `发给负责 AI（${n} 条）`, onclick: () => { const ids = un.map(m => m.id), at = Date.now() / 1000; EDITOR.change(d => d.markers.forEach(m => { if (ids.includes(m.id)) { m.status = 'sent'; m.statusAt = at; } })); EDITOR.render(); }}));
    if (w && !live()) {
      const b = h('button', {style: 'justify-content:center', textContent: '复制接单命令', onclick: async () => { const s = `处理剪辑工作台标记。工程在“${root}”，先运行：${cmd}`; try { await navigator.clipboard.writeText(s); b.textContent = '已复制，去绑定的 AI 对话里粘贴'; } catch (_) { EDITOR.warn('浏览器不让复制，直接在绑定的 AI 对话里说“处理剪辑标记”也行'); } setTimeout(() => EDITOR.foot(), 4000); }});
      out.unshift(h('b', {textContent: `有 ${w} 条修改要求还没改完`}), h('span', {textContent: '要求都存好了，不会丢；CCDesk 会在绑定的 AI 对话空闲时自动派单。没绑定对话或等太久：点下面的按钮，到任意 AI 对话里粘贴、发送。'}), b);
    }
    return out;
  };
  o.key = e => { const k = e.key.toLowerCase(); if (k === 'm') { o.tool('pick'); return true; } if (e.key === 'Escape' && (draft || tool)) { o.cancel(); return true; } if (tool) { const t = TOOLS.find(q => q[2].toLowerCase() === k); if (t) { o.tool(t[0]); return true; } } return false; };
  o.init = () => { build(); const a = $('anno'); a.addEventListener('pointerdown', pdown); a.addEventListener('pointermove', pmove); a.addEventListener('pointerup', pup); a.addEventListener('pointercancel', pup); };
  return o;
})();
