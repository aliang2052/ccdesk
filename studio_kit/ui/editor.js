// 编辑器主体：修改 / 撤销 / 自动保存、参数、声音、版本、导出、画面缩放、快捷键。改动立刻重画，0.6 秒后存到 edits.json。
'use strict';
window.EDITOR = (() => {
  const MAC = /Mac/.test(navigator.platform), UNDO = MAC ? '⌘Z' : 'Ctrl+Z', REDO = MAC ? '⇧⌘Z' : 'Ctrl+Shift+Z', SHOWIN = MAC ? '在访达里显示' : '在文件夹里显示';
  const $ = id => document.getElementById(id), P = () => window.player, copy = o => JSON.parse(JSON.stringify(o)), o = {};
  const PATHS = {look: 'M12 4a8 8 0 1 0 0 16zM12 4a8 8 0 0 1 0 16', undo: 'M8 5 4 9l4 4M4 9h9a5 5 0 0 1 0 10h-3', redo: 'm16 5 4 4-4 4M20 9h-9a5 5 0 0 0 0 10h3', out: 'M12 4v11m-4-4 4 4 4-4M5 19h14', play: 'M8 5v14l11-7z', pause: 'M8 5v14M16 5v14', hand: 'M8 12V6.5a1.5 1.5 0 0 1 3 0V11m0-5.500a1.500 1.500 0 0 1 3 0V11m0-4a1.500 1.500 0 0 1 3 0v7a6 6 0 0 1-6 6h-.5a6 6 0 0 1-4.700-2.300L4 14.500a1.500 1.500 0 0 1 2.300-1.900L8 14', cog: 'M4 7h10m4 0h2M4 17h2m4 0h10M16 5v4M8 15v4', minus: 'M6 12h12', plus: 'M12 6v12M6 12h12', vol: 'M4 10v4h3l4 4V6L7 10zM15 9a4 4 0 0 1 0 6M17.500 6.500a8 8 0 0 1 0 11', mute: 'M4 10v4h3l4 4V6L7 10zM15 10l5 5m0-5-5 5', fold: 'M5 5h14v14H5zM5 14h14', pick: 'M4 8V5a1 1 0 0 1 1-1h3m8 0h3a1 1 0 0 1 1 1v3m0 8v3a1 1 0 0 1-1 1h-3m-8 0H5a1 1 0 0 1-1-1v-3M12 9v6M9 12h6', pen: 'm4 20 1-4L16 5l3 3L8 19z', line: 'M5 19 19 5', arrow: 'M5 19 19 5m-9 0h9v9', rect: 'M4 6h16v12H4z', oval: 'M12 5c5 0 8 3 8 7s-3 7-8 7-8-3-8-7 3-7 8-7z', text: 'M5 7V5h14v2M12 5v14m-3 0h6', erase: 'm8 19-4-4L14 5l6 6-8 8zM9 10l6 6M8 19h12', clip: 'm19 11-7.500 7.500a4.500 4.500 0 0 1-6.400-6.400L13 4.200a3 3 0 0 1 4.300 4.300l-7.800 7.700a1.500 1.500 0 0 1-2.100-2.100l7-7'};
  o.icon = n => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${PATHS[n]}"${n === 'play' ? ' fill="currentColor"' : ''}/></svg>`;
  const h = o.h = (tag, a = {}, ...kids) => { const e = document.createElement(tag); for (const k in a) { if (a[k] === undefined) continue; if (k.startsWith('on')) e.addEventListener(k.slice(2), a[k]); else if (k in e && k !== 'list' && k !== 'style') e[k] = a[k]; else e.setAttribute(k, a[k]); } e.append(...kids.filter(x => x !== null && x !== undefined && x !== false)); return e; };
  const fmt = o.fmt = t => `${String(Math.floor(t / 60)).padStart(2, '0')}:${(Math.floor(t * 100 + .001) / 100 % 60).toFixed(2).padStart(5, '0')}`, size = b => b > 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.ceil(b / 1e3) + ' KB';
  const api = o.api = async (u, body) => { let r; try { r = await fetch('api/' + u, body === undefined ? {cache: 'no-store'} : {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}); } catch (_) { throw new Error('CCDesk 预览服务未响应，请在 CCDesk 中重新打开项目预览'); } const j = await r.json(); if (!r.ok) throw Object.assign(new Error(j.error || r.status), {code: r.status}); return j; };
  let wt = 0; o.warn = m => { const w = $('warn'); w.textContent = m; w.style.display = 'block'; clearTimeout(wt); wt = setTimeout(() => { w.style.display = 'none'; }, 4000); };
  const clean = s => s.replace(/、/g, ' ').replace(/[，。？！：；「」（）…\n]/g, '').trim();
  const typed = o.typed = (el, fn) => { let ime = false; el.addEventListener('compositionstart', () => { ime = true; }); el.addEventListener('compositionend', () => { ime = false; fn(el.value); }); el.addEventListener('input', () => { if (!ime) fn(el.value); }); return el; };

  // ───────── 修改、撤销、保存 ─────────
  let undo = [], redo = [], last = {}, dirty = false, saving = null, timer = 0, blocked = false, lost = false, tab = 'marks', sub = 'one', paint = 0, meta = {}, mixed = '{}', mixing = false;
  const body = d => { const {rev, ...x} = d; return x; }, look = d => { const {rev, markers, audio, ...x} = d; return JSON.stringify(x); };
  // 两边都改过：和上次同步的底稿比，各自改的都留下；只有同一处改得不一样才问
  let synced = {}; const STAT = ['status', 'statusAt', 'note', 'reply', 'done', 'doneAt'], eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  function merge3(b, m, t) {
    const clash = [], pick = (x, y, z, n) => { if (eq(y, x) || eq(y, z)) return z; if (!eq(z, x)) clash.push(n); return y; }, map = (x = {}, y = {}, z = {}, n) => { const r = {}; for (const k of new Set([...Object.keys(z), ...Object.keys(y)])) { const v = pick(x[k], y[k], z[k], n); if (v !== undefined) r[k] = v; } return r; };
    const N = {texts: '画面文字', colors: '颜色', colorsLight: '浅底颜色', subs: '字幕', subStyle: '字幕样式', audio: '声音', fx: '动效', fonts: '字体', glows: '花字的质感和发光'}, out = {theme: pick(b.theme, m.theme, t.theme, '配色'), paper: pick(b.paper || '', m.paper || '', t.paper || '', '纸张效果'), skin: pick(b.skin || '', m.skin || '', t.skin || '', '质感'), base: pick(b.base, m.base, t.base, '底色')}; for (const k in N) out[k] = map(b[k], m[k], t[k], N[k]);
    const by = l => new Map((l || []).map(q => [q.id, q])), B = by(b.markers), M = by(m.markers), T = by(t.markers), core = q => { if (!q) return q; const r = {...q}; STAT.forEach(k => delete r[k]); return r; }; out.markers = [];
    for (const id of new Set([...T.keys(), ...M.keys()])) {
      const x = B.get(id), y = M.get(id), z = T.get(id); if (!y || !z) { const one = y || z; if (!x || !eq(core(one), core(x))) out.markers.push(one); continue; }      // 一边删了、另一边没改内容，就算删了
      const r = map(core(x), core(y), core(z), '标记'), s = (y.statusAt || 0) > (z.statusAt || 0) ? y : z; STAT.forEach(k => { if (s[k] !== undefined) r[k] = s[k]; }); out.markers.push(r);
    }
    return {doc: out, clash: [...new Set(clash)]};
  }
  let seen = '';
  function repaint(now) { TL.paint(); MARKS.changed(); if (look(ED.doc) === seen) { TL.frame(P().t); return; } const go = () => { paint = 0; seen = look(ED.doc); try { ED.apply(ED.doc); P().refresh(); } catch (e) { o.warn('画面更新失败：' + e.message); } TL.frame(P().t); }; if (now) { clearTimeout(paint); go(); } else if (!paint) paint = setTimeout(go, 50); else TL.frame(P().t); }
  function setDoc(d, now) { d.rev = ED.doc.rev; for (const k in ED.doc) delete ED.doc[k]; Object.assign(ED.doc, ED.blank(), d); repaint(now); }
  const change = o.change = (fn, tag = '') => {
    const before = body(copy(ED.doc)), next = copy(ED.doc); fn(next); if (JSON.stringify(body(next)) === JSON.stringify(before)) return;
    const n = Date.now(); if (!(tag && last.tag === tag && (tag.startsWith('drag') || n - last.at < 1500))) { undo.push(before); if (undo.length > 200) undo.shift(); } last = {tag, at: n}; redo = []; setDoc(next); touched();
  };
  function touched() { dirty = true; clearTimeout(timer); if (!blocked) { state('正在保存', 'busy'); timer = setTimeout(save, 600); } chrome(); }      // 等着选“留哪个”时，提示和按钮一直留着
  const pushUndo = o.pushUndo = x => { undo.push(x); if (undo.length > 200) undo.shift(); last = {}; redo = []; chrome(); };
  o.quiet = fn => { const n = undo.length, r = redo; change(fn); undo.length = Math.min(n, undo.length); redo = r; last = {}; chrome(); };      // 发给 AI、接单这类状态变化不占撤销步数
  function step(from, to) { if (!from.length) return; const top = from[from.length - 1]; if (top.bgm) { from.pop(); to.push({bgm: BGMP.order()}); o.show('bgm'); BGMP.set(top.bgm); return chrome(); } to.push(body(copy(ED.doc))); last = {}; const d = from.pop(); d.markers = d.markers.map(m => { const c = ED.doc.markers.find(q => q.id === m.id); if (!c || (c.statusAt || 0) <= (m.statusAt || 0)) return m; const n = {...m}; for (const k of ['status', 'statusAt', 'note', 'reply', 'done', 'doneAt']) if (c[k] === undefined) delete n[k]; else n[k] = c[k]; return n; }); setDoc(d, true);   // 撤销只退你的修改，不退 负责 AI 的处理进度
    touched(); o.render(); }
  function save() { return saving || (saving = (async () => {
    clearTimeout(timer); const sent = JSON.stringify(body(ED.doc));
    try { const r = await api('save', {base: ED.doc.rev, doc: copy(ED.doc)}); ED.doc.rev = r.rev; synced = JSON.parse(sent); dirty = JSON.stringify(body(ED.doc)) !== sent; state(dirty ? '正在保存' : '已保存', dirty ? 'busy' : ''); if (dirty) timer = setTimeout(save, 200); else remix(); }
    catch (e) { if (e.code === 409) await conflict(); else state('没存上：' + e.message, 'bad', ['重试', save]); } finally { saving = null; }
  })()); }
  const flush = o.flush = async () => { for (let i = 0; i < 5 && dirty && !blocked; i++) await save(); if (dirty) throw new Error('修改还没存上，先看左上角的提示'); };
  async function conflict() {
    const d = await api('state'); await ED.reload(); const now = () => body(copy(ED.doc)), theirs = () => body(copy(d)), r = merge3(synced, now(), theirs());
    const go = (doc, send) => { if (blocked) { undo.push(now()); redo = []; } blocked = false; ED.doc.rev = d.rev; synced = theirs(); seen = ''; setDoc(copy(doc), true); dirty = send; o.render(); if (send) { state('正在保存', 'busy'); timer = setTimeout(save, 50); } else { state('已保存'); remix(); } };
    if (!r.clash.length) return go(r.doc, true);
    blocked = true; state(`${r.clash.join('、')}在另一个窗口也改了，同一处留哪个？`, 'bad', ['留这里的', () => go(merge3(synced, now(), theirs()).doc, true)], ['留那边的', () => go(merge3(synced, theirs(), now()).doc, true)]);      // 点的时候再合一次，等待期间改的也留下
  }
  // 底稿（scenes.js / data.js）换了要整页重载才会真的生效：先记住停在哪、右边开着哪页、撤销记录，载入后原样恢复
  let scenesVer = '', nextVer = ''; const KEEP = 'ccdesk-resume:' + location.pathname;
  const parses = s => { try { new Function(s); return true; } catch (_) { return false; } };
  const reload = o.reloadBase = () => {
    const at = {t: P().t, tab, sub, undo: undo.slice(-30), redo: redo.slice(-30), when: Date.now()};
    try { sessionStorage.setItem(KEEP, JSON.stringify(at)); } catch (_) { try { sessionStorage.setItem(KEEP, JSON.stringify({...at, undo: [], redo: []})); } catch (_) {} }
    location.reload();
  };
  async function refreshBase(ver) {
    if (ver !== nextVer) { nextVer = ver; return; }            // AI 可能分几次写，连着两次看到同一份才换
    if (P().playing) { state('底稿有更新，暂停后换上'); return; }
    const src = await Promise.all(['scenes.js', 'data.js'].map(f => fetch(f, {cache: 'no-store'}).then(r => r.ok ? r.text() : '')));
    if (!src.every(parses)) { scenesVer = ver; state('AI 写的底稿有错，先保留上一版画面', 'bad'); return; }
    if (dirty || saving || MARKS.busy() || P().playing) return;
    reload();
  }
  function resume() {
    let k = null; try { k = JSON.parse(sessionStorage.getItem(KEEP)); sessionStorage.removeItem(KEEP); } catch (_) {}
    if (!k || Date.now() - k.when > 60000) return; undo = [...(k.undo || []), ...undo]; redo = k.redo || []; sub = k.sub || sub; o.show(k.tab in TABS ? k.tab : tab); chrome();
    const go = () => { if (!window.READY) return setTimeout(go, 30); P().seekPaused(Math.min(k.t, D.DUR - 1 / D.FPS)); state('底稿已更新'); }; go();
  }
  async function poll() {
    if (dirty || saving || blocked || MARKS.busy() || ['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName) && $('panel').contains(document.activeElement)) return;
    try {
      const [d, w] = await Promise.all([api('state'), api('watch').catch(() => null)]);
      if (dirty || saving) return;
      const sv = w && w.scenesVer ? String(w.scenesVer) : ''; if (!scenesVer) scenesVer = sv;
      if (d.rev !== ED.doc.rev) {
        await ED.reload();
        if (dirty || saving || MARKS.busy()) return;
        seen = ''; undo.push(body(copy(ED.doc))); redo = []; ED.doc.rev = d.rev; synced = body(copy(d)); setDoc(d, true);
        o.render(); state('已更新'); remix();
      } else if (lost) state('已保存');
      lost = false;
      if (sv && sv !== scenesVer) await refreshBase(sv);
    } catch (e) { lost = true; state(e.message, 'bad'); }
  }
  async function remix() {                                   // 声音调整过：服务端重混一条，播放和导出用的是同一条
    if (mixing) return; const now = JSON.stringify(ED.doc.audio); if (now === mixed) return; mixing = true; state('正在混音', 'busy');
    try { const r = await api('mix'); mixed = now; P().setAudio(r.url); state(dirty ? '正在保存' : '已保存', dirty ? 'busy' : ''); } catch (e) { mixed = now; state('混音失败：' + e.message, 'bad', ['重试', () => { mixed = ''; remix(); }]); } finally { mixing = false; } if (!dirty && JSON.stringify(ED.doc.audio) !== mixed) remix();
  }
  function state(msg, cls = '', ...acts) { const s = $('saved'); s.className = cls; s.replaceChildren(msg, ...acts.map(([t, f]) => h('button', {className: 'mini', textContent: t, onclick: f}))); }
  function chrome() { $('undo').disabled = !undo.length; $('redo').disabled = !redo.length; const n = MARKS.count(); $('tabs').querySelector('[data-k=marks]').replaceChildren('修改单', ...(n ? [h('b', {textContent: n})] : [])); MARKS.link(); LEARN.badge(); o.foot(); }
  o.foot = () => $('foot').replaceChildren(...(tab === 'marks' ? MARKS.foot(meta.root) : tab === 'learn' ? LEARN.foot() : []));
  o.dropped = () => { if (tab === 'par' && ['one', 'subs', 'audio'].includes(sub)) o.render(); };

  // ───────── 参数：字幕 / 文字 / 颜色 / 声音 ─────────
  const sget = s => ED.doc.subs[ED.subKey(s)] || {}, sset = o.sset = (d, s, k, v, base) => { const key = ED.subKey(s), e = {...d.subs[key]}; if (v === base) delete e[k]; else e[k] = v; if (Object.keys(e).length) d.subs[key] = e; else delete d.subs[key]; };
  // 要重新显示的字幕和别的撞上了就不放出来：时间重叠会让整份修改都存不上
  o.subClash = i => { const L = TL.subs(), q = L[i], x = L.find(v => v.i !== i && !v.hide && q.a < v.b - 1e-6 && q.b > v.a + 1e-6); if (x) o.warn(`会和“${x.text}”重叠，先调开时间再显示`); return !!x; };
  let rows = [], textRows = []; const here = h('div', {className: 'here'});
  function subsTab() {
    const st = {...ED.SUBSTYLE, ...ED.doc.subStyle}, sty = (k, v) => change(d => { if (v === ED.SUBSTYLE[k]) delete d.subStyle[k]; else d.subStyle[k] = v; }, 'st' + k);
    const n = (k, lo, hi) => h('input', {type: 'number', min: lo, max: hi, value: st[k], style: 'width:62px', 'aria-label': k === 'size' ? '字幕字号' : '字幕离底边', onchange: e => { const v = Math.round(clamp(+e.target.value || ED.SUBSTYLE[k], lo, hi)); e.target.value = v; sty(k, v); }}); rows = [];
    const items = ED.SUB0.map((s, i) => {
      const e = sget(s), key = ED.subKey(s), times = () => { const x = sget(s); return [x.start ?? s[0], x.end ?? s[3]]; }, row = h('div', {className: 'sub'}), mark = () => { const x = sget(s); row.classList.toggle('off', !!x.hide); row.classList.toggle('edited', Object.keys(x).length > 0); hide.textContent = x.hide ? '显示' : '隐藏'; };
      const inp = typed(h('input', {type: 'text', value: e.text ?? s[1], maxLength: 60, 'aria-label': `第 ${i + 1} 条字幕`, onfocus: () => { const [a, b] = times(); if (P().t < a || P().t >= b) P().seekPaused(a + .05); TL.select({type: 'sub', id: i}); }, onblur: () => { inp.value = sget(s).text ?? s[1]; }}), v => { change(d => sset(d, s, 'text', clean(v) || s[1], s[1]), 'sub' + key); mark(); });
      const hide = h('button', {className: 'mini', onclick: () => { if (sget(s).hide && o.subClash(i)) return; change(d => sset(d, s, 'hide', !sget(s).hide, false)); mark(); }});
      const tm = (k, j) => h('input', {type: 'number', step: .05, value: e[k] ?? s[j], 'aria-label': k === 'start' ? '开始秒' : '结束秒', onchange: ev => { const v = Math.round(+ev.target.value * 1000) / 1000, [a, b] = times(), A = k === 'start' ? v : a, B = k === 'end' ? v : b, hit = TL.subs().find(q => q.i !== i && !q.hide && A < q.b - 1e-6 && B > q.a + 1e-6); if (!Number.isFinite(v) || A < 0 || A >= B || B > D.DUR || hit) { ev.target.value = times()[k === 'start' ? 0 : 1]; return o.warn(hit ? `会和“${hit.text}”重叠，没有改` : '时间不对，没有改'); } change(d => sset(d, s, k, v, s[j])); mark(); }});
      row.append(h('button', {className: 'mini num', textContent: fmt(times()[0]).slice(1, 7), onclick: () => P().seekPaused(times()[0] + .05)}), inp, hide, h('div', {className: 'times'}, tm('start', 0), '到', tm('end', 3), h('button', {className: 'mini', textContent: '还原', onmousedown: ev => ev.preventDefault(), onclick: () => { change(d => { delete d.subs[key]; }); o.render(); }}))); mark(); rows.push(row); return row;
    });
    return [h('div', {className: 'line'}, h('label', {}, h('input', {type: 'checkbox', checked: st.show, onchange: e => sty('show', e.target.checked)}), ' 显示'), h('label', {}, '黑底 ', h('select', {'aria-label': '字幕黑底', onchange: e => sty('box', e.target.value)}, ...[['auto', '自动'], ['on', '一直加'], ['off', '不加']].map(([v, t]) => h('option', {value: v, textContent: t, selected: v === st.box})))), h('label', {}, '字号 ', n('size', 24, 160)), h('label', {}, '离底边 ', n('bottom', 20, 1000))), h('p', {className: 'note', textContent: '黑底选“自动”，浅底时会加上，深底时不加。时间也可以直接在下面的时间轴上拖。标点会自动去掉。'}), ...items];
  }
  o.subCard = i => { subsTab(); return rows[i]; }; o.trackCard = id => audioTab().find(e => e.dataset && e.dataset.id === id);
  // 选中一样东西，右边只出它的参数；传空就是“选项”：这一镜用了什么
  o.one = (v, type) => { TL.select(v); sub = 'one'; $('panel').scrollTop = 0; o.show('par'); if (type) { const i = $('panel').querySelector('input[type=text]'); if (i) { i.focus({preventScroll: true}); i.select(); } } };
  o.par = k => { sub = k; $('panel').scrollTop = 0; o.show('par'); };
  o.focusSub = i => { sub = 'subs'; o.show('par'); if (rows[i]) { rows[i].scrollIntoView({block: 'center'}); rows[i].querySelector('input[type=text]').focus({preventScroll: true}); } };
  function textsTab() {                                      // 按镜头分组，顺序和时间轴一致；同样的文字在几镜里都有，改一处全部跟着变
    const same = {}, sync = text => { const all = FONTS.items(); same[text].forEach(q => { const v = ED.doc.texts[text] ?? text; if (document.activeElement !== q.inp) q.inp.value = v; q.box.classList.toggle('edited', text in ED.doc.texts); const it = all.find(x => !x.add && x.text === text && x.shots.includes(q.i)), f = it ? it.font : FONTS.DEF, miss = FONTP.miss(f, v); q.was.textContent = [f !== FONTS.DEF ? '字体：' + FONTP.name(f) : '', miss.length ? `这款字体缺“${miss.join('')}”` : '', text in ED.doc.texts ? '原文：' + text : ''].filter(Boolean).join('　'); q.was.classList.toggle('bad', !!miss.length); q.fb.title = '改字体、颜色、大小、质感。现在的字体：' + FONTP.name(f); q.fb.classList.toggle('on', f !== FONTS.DEF); }); };
    textRows = D.shots.map(s => ({s, L: ED.list.filter(q => q.shots.includes(s.i))})).filter(q => q.L.length).map(({s, L}) => {
      const box = h('div', {className: 'grpbox'}, h('button', {className: 'gh', title: '跳到这一镜', onclick: () => P().seekPaused(s.start + (s.end - s.start) * .7)}, h('span', {className: 'num', textContent: fmt(s.start).slice(1, 5)}), h('b', {textContent: `第 ${s.i} 镜`})), ...L.map(({text, shots}) => {
        const inp = typed(h('input', {type: 'text', value: ED.doc.texts[text] ?? text, maxLength: 60, 'aria-label': `第 ${s.i} 镜：${text}`, onblur: () => sync(text)}), v => { change(d => { if (!v.trim() || v === text) delete d.texts[text]; else d.texts[text] = v; }, 'tx' + text); sync(text); }), was = h('span', {className: 'was'}), o2 = shots.filter(i => i !== s.i && S[i]), fb = h('button', {className: 'mini', textContent: '改', title: '字体、颜色、大小、质感', 'aria-label': `改第 ${s.i} 镜“${text}”`, onclick: () => FONTP.item(text, s.i)}), e = h('div', {className: 'tx'}, inp, fb, o2.length ? h('span', {className: 'also', title: `第 ${o2.join('、')} 镜也有`, textContent: o2.length > 2 ? `另有 ${o2.length} 镜` : `第 ${o2.join('、')} 镜也有`}) : null, was);
        (same[text] = same[text] || []).push({inp, box: e, was, fb, i: s.i}); return e; }));
      return {box, shot: s.i, at: s.start}; });
    Object.keys(same).forEach(sync); return [h('p', {className: 'note', textContent: '同样的文字改一处，全片一起变；清空就恢复原文。改长了看一眼有没有顶到边。点“改”可以换字体、颜色、大小、质感。'}), ...textRows.map(q => q.box)];
  }
  const CN = {accent: '辅色（标签、箭头）', onAccent: '辅色块上的字', pop: '重点色', onPop: '重点色块上的字', text: '画面文字', dark: '底色', card: '卡片底色', muted: '次要内容', ink: '浅色标签上的字', alert: '警示色'};
  function colorsTab() {
    const th = PALETTES[ED.doc.theme] ? ED.doc.theme : THEME, day = ED.doc.base === 'light', base = ED.pal(th, day), C = day ? 'colorsLight' : 'colors';
    const paper = typeof PAPERS === 'undefined' ? [] : [h('div', {className: 'line'}, h('label', {}, '纸张效果 ', h('select', {'aria-label': '纸张效果', title: '没单独指定纸的撕纸、便签、纸标签用这一种', onchange: e => { change(d => { d.paper = e.target.value === PAPER0 ? '' : e.target.value; }); o.render(); }}, ...Object.entries(PAPERS).map(([k, p]) => h('option', {value: k, textContent: `${k}（${p.用}）`, selected: k === PAPER})))))];      // v1 引擎没有用纸和质感
    const skin = typeof SKINS === 'undefined' ? [] : [h('div', {className: 'line'}, h('label', {}, '图表和卡片质感 ', h('select', {'aria-label': '图表和卡片质感', title: '全片的柱子、圆环、卡片、气泡都用这一种；字的质感点那句花字单独调', onchange: e => { change(d => { d.skin = e.target.value === SKIN0 ? '' : e.target.value; }); o.render(); }}, ...Object.entries(SKINS).map(([k, p]) => h('option', {value: k, textContent: `${k}（${p.用}）`, selected: k === SKIN})))))];
    return [...paper, ...skin, h('div', {className: 'line'}, h('label', {}, '整套配色 ', h('select', {'aria-label': '整套配色', onchange: e => { change(d => { d.theme = e.target.value === THEME ? '' : e.target.value; d.colors = {}; d.colorsLight = {}; }); o.render(); }}, ...Object.entries(PALETTES).map(([k, p]) => h('option', {value: k, textContent: `${k} ${p.name}`, selected: k === th})))), h('span', {className: 'seg', role: 'group', 'aria-label': '底色'}, ...[['', '深底'], ['light', '浅底']].map(([v, n]) => h('button', {textContent: n, 'aria-pressed': v === ED.doc.base, onclick: () => { if (v === ED.doc.base) return; change(d => { d.base = v; }); o.render(); }})))), h('p', {className: 'note', textContent: '换整套会清掉下面的单独调整，可以撤销。深底和浅底的调整分开记，来回切不会丢。' + (day ? '压在视频和录屏上的字、框仍用深底的颜色，不然看不清。' : '')}),
      ...Object.entries(CN).map(([k, name]) => { const cur = () => ED.doc[C][k] || base[k], c = h('input', {type: 'color', value: cur().toLowerCase(), 'aria-label': name, oninput: e => { change(d => { if (e.target.value.toLowerCase() === base[k].toLowerCase()) delete d[C][k]; else d[C][k] = e.target.value; }, 'co' + k); }}); return h('div', {className: 'line'}, c, h('span', {style: 'flex:1', textContent: k === 'ink' && day ? '深色标签上的字' : name}), h('button', {className: 'mini', textContent: '还原', onclick: () => { change(d => { delete d[C][k]; }); o.render(); }})); })];
  }
  o.setTrack = (id, v, tag) => { const b = TL.base(id); change(d => { const e = {...d.audio[id], ...v}; for (const k in e) if (!(id !== b.id && ['start', 'offset', 'dur'].includes(k)) && e[k] === (b[k] ?? (k === 'mute' ? false : undefined))) delete e[k]; if (Object.keys(e).length) d.audio[id] = e; else delete d.audio[id]; }, tag); };
  function audioTab() {
    const F = (t, k, name, lo, hi, st) => { const r = h('input', {type: 'range', min: lo, max: hi, step: st, value: t[k], 'aria-label': t.name + name}), n = h('input', {type: 'number', min: lo, max: hi, step: st, value: t[k], 'aria-label': t.name + name + '数值'}), set = v => { v = clamp(Number.isFinite(+v) ? +v : t[k], lo, hi); r.value = n.value = v; o.setTrack(t.id, {[k]: v}, 'au' + t.id + k); }; r.oninput = () => set(r.value); n.onchange = () => set(n.value); return h('div', {className: 'f'}, h('span', {textContent: name}), r, n); };
    return [h('p', {className: 'note', textContent: '调完会自动重新混音，几秒后就能听到。总音量过高会自动压住，不会爆音。'}), ...TL.tracks().sort((a, b) => a.lane - b.lane || a.start - b.start).map(t => h('div', {className: 'trk' + (TL.sel && TL.sel.type === 'audio' && TL.sel.id === t.id ? ' sel' : ''), 'data-id': t.id}, h('div', {className: 'head'}, h('button', {className: 'mini num', textContent: fmt(t.start), title: '跳过去', onclick: () => { TL.select({type: 'audio', id: t.id}); P().seekPaused(t.start); }}), h('b', {textContent: t.name, style: 'flex:1'}), h('button', {className: 'mini', textContent: '静音', 'aria-pressed': !!t.mute, onclick: () => { o.setTrack(t.id, {mute: !t.mute}); o.render(); }}), h('button', {className: 'mini', textContent: '还原', title: '回到最初：分割、删掉的部分也合回来', disabled: !TL.touched(t.id), onclick: () => TL.restore(t.id)})), F(t, 'volume', '音量 dB', -40, 20, .5), t.lane ? F(t, 'fadeIn', '淡入 秒', 0, 10, .05) : null, t.lane ? F(t, 'fadeOut', '淡出 秒', 0, 10, .05) : null)), ...TL.gone().map(t => h('div', {className: 'line'}, h('span', {style: 'flex:1', textContent: `${t.name}（已删掉）`}), h('button', {className: 'mini', textContent: '找回来', onclick: () => TL.restore(t.id)})))];
  }
  o.focusTrack = id => { sub = 'audio'; o.show('par'); const e = $('panel').querySelector(`[data-id="${id}"]`); if (e) e.scrollIntoView({block: 'nearest'}); };
  o.focusFx = shot => { sub = 'fx'; o.show('par'); FXP.focus(shot); };
  const SUBT = {one: ['选项', PICK.tab], fx: ['动效', FXP.tab], subs: ['字幕', subsTab], texts: ['花字', textsTab], colors: ['配色', colorsTab], audio: ['音量', audioTab]};
  const parTab = () => [h('div', {className: 'pills stick'}, ...Object.entries(SUBT).map(([k, [n]]) => h('button', {textContent: n, 'aria-pressed': k === sub, onclick: () => { if (k === 'one') TL.select(null); sub = k; $('panel').scrollTop = 0; o.render(); }}))), ...SUBT[sub][1]()];

  // ───────── 版本 ─────────
  function verTab() {
    const name = h('input', {type: 'text', maxLength: 60, placeholder: '给这一版起个名字', 'aria-label': '版本名字', style: 'flex:1', onkeydown: e => { if (e.key === 'Enter' && !e.isComposing) keep(); }}), hist = h('div', {}, '正在读取…');
    const keep = async () => { if (!name.value.trim()) return name.focus(); try { await flush(); await api('checkpoint', {name: name.value}); name.value = ''; load(); } catch (e) { o.warn(e.message); } };
    const load = async () => { try { const l = await api('history'); hist.replaceChildren(...(l.length ? l.map(q => h('div', {className: 'card', style: 'cursor:default'}, h('div', {className: 'head'}, h('span', {textContent: new Date(q.time * 1000).toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'})}), h('span', {className: 'grow'}), h('button', {className: 'mini', textContent: '恢复到这版', onclick: async () => { try { const d = await api('history?id=' + encodeURIComponent(q.id)); change(x => { for (const k in x) if (k !== 'rev' && k !== 'markers') delete x[k]; const {rev, markers, ...r} = d; Object.assign(x, {...ED.blank(), rev: x.rev, markers: x.markers}, r); }); o.render(); o.warn(`已恢复，按 ${UNDO} 可以退回`); } catch (e) { o.warn(e.message); } }})), h('span', {textContent: q.name || '自动存档'}))) : [h('p', {className: 'note', textContent: '还没有存过版本。'})])); } catch (e) { hist.textContent = e.message; } };
    load(); return [h('div', {className: 'line'}, name, h('button', {textContent: '存一版', onclick: keep})), h('p', {className: 'note', textContent: '改动过程中也会自动存档。恢复旧版不会动修改单。'}), hist];
  }

  // ───────── 导出 ─────────
  const ex = {format: 'mp4', width: 1920, quality: 'high', a: 0, b: 0, tab: 'set', name: ''}; let dlg, exT = 0;
  // 导出进度小条：导出在后台跑，窗口收起后进度缩在顶部，不挡操作；点它能再打开窗口（用户 2026-12-27：导出时别的也要能干）
  let xT = 0, xSeen = false; const xTitle = document.title, xName = e => e.out.split('/').pop();
  async function chip(start) {
    clearTimeout(xT); if (start) xSeen = true; const c = $('exchip'); let e; try { e = await api('export'); } catch (_) { if (xSeen) xT = setTimeout(chip, 3000); return; }
    if (e.running || e.queued) xSeen = true; if (!xSeen) return; c.hidden = false; const busy = e.running || e.queued, bad = !busy && e.error, btn = (t, f) => h('button', {className: 'mini', textContent: t, onclick: f}), off = () => { c.hidden = true; xSeen = false; document.title = xTitle; };
    c.className = busy ? 'run' : bad || e.warn ? 'bad' : 'ok'; document.title = e.queued ? `导出排队中 · ${xTitle}` : e.running ? `${Math.floor(e.pct)}% 导出中 · ${xTitle}` : bad ? `导出没成功 · ${xTitle}` : `导好了 · ${xTitle}`;
    if (busy) {
      if (!c.querySelector('.go')) c.replaceChildren(h('button', {className: 'go', title: '点开看详情，或取消导出', onclick: exportDlg}, h('span', {className: 't'}), h('div', {className: 'bar'}, h('i', {}))));
      c.querySelector('.t').textContent = e.queued ? `导出排队中（前有 ${e.queuePos || 1} 个）` : `导出中 ${Math.floor(e.pct)}%${e.eta ? '　还要约 ' + e.eta : '　' + e.stage}`; c.querySelector('.bar i').style.width = (e.queued ? 0 : e.pct) + '%'; xT = setTimeout(chip, 1000); return;
    }
    if (bad) return c.replaceChildren(h('span', {className: 't', textContent: e.error, title: e.error}), btn('重新导出', () => { off(); exportDlg(); }), btn('✕', off));
    if (!e.out) return off();
    if (!e.warn) { c.hidden = true; return doneBar(e); }
    c.replaceChildren(h('span', {className: 't', textContent: `${e.warn ? '导好了，但要检查：' + e.warn : '导好了'}　${xName(e)}`, title: e.out}), btn(SHOWIN, () => api('reveal', {}).catch(q => o.warn(q.message))), btn('✕', off));
  }
  // 导好了：画面下面这一行先换成成片的操作，点 ✕ 变回来
  function doneBar(e) {
    const m = $('done'), n = xName(e), ext = n.split('.').pop().toLowerCase(), can = ['mp4', 'mov', 'wav', 'gif', 'png'].includes(ext), b = (t, f, c = 'mini') => h('button', {className: c, textContent: t, onclick: f}), save = b('存入资料空间', () => { save.disabled = true; save.textContent = '正在存…'; o.post({type: 'ccdesk-library'}); });
    m.replaceChildren(h('span', {className: 't', textContent: '成片导好了　' + n, title: e.out}), can ? b('播放成片', () => playOut(ext), 'pri mini') : null, parent !== window ? save : null, ['mp4', 'mov'].includes(ext) ? b('沉淀这期经验', () => o.show('learn')) : null, b(SHOWIN, () => api('reveal', {path: e.out}).catch(q => o.warn(q.message))), h('span', {className: 'grow'}), b('✕', () => { m.hidden = true; $('meta').hidden = false; xSeen = false; document.title = xTitle; })); [...m.childNodes].forEach(x => { if (x.nodeType === 3) x.remove(); });
    m.hidden = false; $('meta').hidden = true; o.saved = r => { save.textContent = r.ok ? '已存入资料空间' : '存入资料空间'; save.disabled = !!r.ok; if (!r.ok) o.warn(r.msg || '没存进去'); };
  }
  function playOut(ext) { P().pause(); const src = 'api/outfile?' + Date.now(), v = ext === 'wav' ? h('audio', {src, controls: true, autoplay: true}) : ['gif', 'png'].includes(ext) ? h('img', {src, alt: '成片'}) : h('video', {src, controls: true, autoplay: true}), d = h('dialog', {id: 'outdlg', onclose: () => { if (v.pause) v.pause(); d.remove(); }, onclick: e => { if (e.target === d) d.close(); }}, v, h('button', {className: 'ico', textContent: '✕', 'aria-label': '关闭', onclick: () => d.close()})); v.onerror = () => { d.close(); o.warn('这个文件浏览器放不了，点“' + SHOWIN + '”用播放器打开'); }; document.body.append(d); d.showModal(); }
  function exportDlg() {
    P().pause(); if (!ex.b) ex.b = D.DUR; if (!ex.name.trim()) ex.name = `${meta.title || document.title}_成片`; const FT = {mp4: 'MP4 视频', mov: 'MOV（ProRes，后期用）', gif: 'GIF 动图', png: '当前画面 PNG', zip: 'PNG 序列', wav: '只要声音 WAV'};
    if (dlg) dlg.remove(); dlg = h('dialog', {id: 'exdlg', onclose: () => { clearTimeout(exT); dlg.remove(); dlg = null; }}); document.body.append(dlg); const r2 = v => Math.round(v * 100) / 100;
    const view = () => {
      const tabs = h('div', {className: 'dh'}, h('div', {className: 'tabs'}, ...[['set', '导出'], ['rec', '最近导出']].map(([k, n]) => h('button', {textContent: n, 'aria-selected': ex.tab === k, onclick: () => { ex.tab = k; view(); }}))), h('button', {className: 'ico', textContent: '✕', 'aria-label': '关闭', onclick: () => dlg.close()}));
      if (ex.tab === 'rec') { const l = h('div', {style: 'padding:16px;max-height:60vh;overflow:auto'}, '正在读取…'); dlg.replaceChildren(tabs, l); api('exports').then(q => l.replaceChildren(...(q.length ? q.map(f => h('div', {className: 'line'}, h('span', {style: 'flex:1;overflow-wrap:anywhere', textContent: f.name, title: f.path}), h('span', {className: 'note', style: 'margin:0', textContent: `${f.dir}　${size(f.size)}`}), h('button', {className: 'mini', textContent: SHOWIN, onclick: () => api('reveal', {path: f.path}).catch(e => o.warn(e.message))}))) : [h('p', {className: 'note', textContent: '还没有导出过。'})]))).catch(e => { l.textContent = e.message; }); return; }
      const one = ex.format === 'png', pv = h('canvas', {width: 640, height: 360}), show = async t => { P().seekPaused(t); await new Promise(r => setTimeout(r, 180)); if (dlg) pv.getContext('2d').drawImage(P().canvas, 0, 0, 640, 360); }, len = h('span', {className: 'note', style: 'margin:0'});
      const two = h('div', {className: 'two'}), ra = h('input', {type: 'range', min: 0, max: D.DUR, step: .01, value: ex.a, 'aria-label': '从'}), rb = h('input', {type: 'range', min: 0, max: D.DUR, step: .01, value: ex.b, 'aria-label': '到'}), na = h('input', {type: 'number', step: .1, style: 'width:82px', 'aria-label': '开始秒'}), nb = h('input', {type: 'number', step: .1, style: 'width:82px', 'aria-label': '结束秒'});
      const put = () => { ra.value = ex.a; rb.value = ex.b; na.value = r2(ex.a); nb.value = r2(ex.b); two.style.setProperty('--a', ex.a / D.DUR * 100 + '%'); two.style.setProperty('--b', ex.b / D.DUR * 100 + '%'); len.textContent = `共 ${r2(ex.b - ex.a)} 秒`; }; let th = 0; const set = (k, v) => { v = Number.isFinite(+v) ? +v : ex[k]; ex[k] = k === 'a' ? clamp(v, 0, ex.b - .1) : clamp(v, ex.a + .1, D.DUR); put(); clearTimeout(th); th = setTimeout(() => show(Math.min(ex[k], D.DUR - .05)), 90); };
      ra.oninput = () => set('a', ra.value); rb.oninput = () => set('b', rb.value); na.onchange = () => set('a', na.value); nb.onchange = () => set('b', nb.value); two.append(ra, rb); put();
      const sel = (k, name, opts, off) => h('label', {className: 'fld'}, name, h('select', {disabled: off, onchange: e => { ex[k] = k === 'width' ? +e.target.value : e.target.value; if (k === 'format') { if (ex.format === 'gif') { ex.width = 640; if (ex.b - ex.a > 30) { ex.a = r2(Math.min(P().t, D.DUR - 1)); ex.b = r2(Math.min(ex.a + 5, D.DUR)); } } else if (ex.width === 640) ex.width = 1920; if (ex.format === 'zip' && ex.b - ex.a > 60) { ex.a = r2(Math.min(P().t, D.DUR - 1)); ex.b = r2(Math.min(ex.a + 5, D.DUR)); } view(); } }}, ...opts.map(([v, t]) => h('option', {value: v, textContent: t, selected: v === ex[k]}))));
      // 导出位置：默认是工程所在的文件夹，选过以后一直记着
      const where = h('div', {className: 'fld exdir'}), dirs = d => where.replaceChildren('导出到', h('div', {className: 'path' + (d.ok ? '' : ' bad'), title: d.path, textContent: d.show + (d.ok ? '' : '（打不开）')}), h('div', {className: 'line', style: 'margin:0'},
        h('button', {className: 'mini', textContent: '更改位置…', onclick: async e => { const b = e.target; b.disabled = true; b.textContent = '在弹出的窗口里选…'; try { dirs(await api('exportdir', {})); } catch (q) { o.warn(q.message); prog.textContent = q.message; b.disabled = false; b.textContent = '更改位置…'; } }}),
        d.default ? h('span', {textContent: '默认：工程所在的文件夹'}) : h('button', {className: 'mini', textContent: '用默认位置', onclick: () => api('exportdir', {default: true}).then(dirs).catch(q => o.warn(q.message))}), h('button', {className: 'mini', textContent: '打开', disabled: !d.ok, onclick: () => api('reveal', {dir: true}).catch(q => o.warn(q.message))})));
      // 文件名：先填好片名，直接改就行；重名时自动加 _2，不会覆盖
      const EXT = {mp4: '.mp4', mov: '.mov', gif: '.gif', png: '.png', zip: '.zip', wav: '.wav'}[ex.format], nm = h('input', {type: 'text', maxLength: 60, value: ex.name, 'aria-label': '文件名', style: 'flex:1;min-width:0', oninput: e => { ex.name = e.target.value; prog.textContent = ''; }, onkeydown: e => { if (e.key === 'Enter' && !e.isComposing && !go.disabled) { e.preventDefault(); nm.blur(); } }}), nameF = h('label', {className: 'fld'}, '文件名', h('div', {className: 'line', style: 'margin:0'}, nm, h('span', {textContent: EXT})), h('span', {textContent: '重名时会自动加 _2，不会覆盖原来的文件'}));
      where.textContent = '导出到'; api('exportdir').then(dirs).catch(q => { where.textContent = q.message; });
      const prog = h('div', {id: 'exprog', style: 'flex:1'}), go = h('button', {className: 'pri', textContent: '开始导出', onclick: async () => { if (!ex.name.trim()) { prog.textContent = '先给文件起个名字'; return nm.focus(); } go.disabled = true; try { await flush(); const whole = ex.a <= .02 && ex.b >= D.DUR - .02, q = {format: ex.format, width: ex.width, quality: ex.quality, name: ex.name}; if (one) q.start = P().t; else if (!whole || ['gif', 'zip'].includes(ex.format)) Object.assign(q, {start: ex.a, end: ex.b}); await api('export', q); dlg.close(); chip(true); } catch (e) { go.disabled = false; prog.textContent = e.message; } }});
      const track = async () => { clearTimeout(exT); if (!dlg || !prog.isConnected) return; let e; try { e = await api('export'); } catch (q) { prog.textContent = q.message; exT = setTimeout(track, 2000); return; } go.disabled = e.running; const r = e.report;
        prog.replaceChildren(...(e.queued ? [h('div', {className: 'line', style: 'margin:0'}, h('span', {style: 'flex:1', textContent: `导出排队中，前面还有 ${e.queuePos || 1} 个任务…`}), h('button', {className: 'mini', textContent: '取消排队', onclick: () => api('export/cancel', {})}))] : e.running ? [h('div', {className: 'bar'}, h('i', {style: `width:${e.pct}%`})), h('div', {className: 'line', style: 'margin:7px 0 0'}, h('span', {style: 'flex:1', textContent: `${Math.floor(e.pct)}%　${e.stage}　${e.detail}${e.eta ? '　还要约 ' + e.eta : ''}`}), h('button', {className: 'mini', textContent: '取消导出', onclick: () => api('export/cancel', {})}), h('button', {className: 'mini', textContent: '收起，后台导', onclick: () => dlg.close()}))] : e.error ? [h('span', {style: 'color:var(--bad)', textContent: e.error})] : e.out ? [h('div', {className: 'line', style: 'margin:0'}, h('span', {style: 'flex:1;overflow-wrap:anywhere', textContent: `${e.warn ? '导好了，但自查有问题：' + e.warn : r ? '导好了，自查通过' : '导好了'}　${e.out.split('/').pop()}　${e.detail}${r ? `　${r.frames} 帧${r.lufs !== null ? `　${r.lufs} LUFS，峰值 ${r.peak} dB` : ''}` : ''}`}), h('button', {className: 'mini', textContent: SHOWIN, onclick: () => api('reveal', {}).catch(q => o.warn(q.message))}))] : [])); if (e.running || e.queued) exT = setTimeout(track, 700); };
      dlg.replaceChildren(tabs, h('div', {className: 'db'}, h('div', {}, pv, one ? h('p', {className: 'note', style: 'margin-top:10px', textContent: `导出 ${fmt(P().t)} 这一帧`}) : h('div', {style: 'margin-top:12px'}, two, h('div', {className: 'line', style: 'margin-top:8px'}, na, '到', nb, len), h('div', {className: 'line'}, h('button', {className: 'mini', textContent: '开头用当前位置', onclick: () => set('a', P().t)}), h('button', {className: 'mini', textContent: '全片', onclick: () => { ex.a = 0; ex.b = D.DUR; put(); }})))),
        h('div', {}, nameF, sel('format', '格式', Object.entries(FT)), sel('width', '尺寸', [[3840, '3840 × 2160（4K）'], [1920, '1920 × 1080'], [1280, '1280 × 720'], [960, '960 × 540'], [640, '640 × 360']], ex.format === 'wav'), sel('quality', '画质', [['high', '高（成片用）'], ['mid', '中'], ['low', '低（文件小）']], ex.format !== 'mp4'), where, h('p', {className: 'note', textContent: ex.format === 'gif' ? 'GIF 没有声音，最长 30 秒。' : ex.format === 'zip' ? '最长 60 秒，没有声音。' : '点“开始导出”后窗口会收起，在后台导，进度在顶部。可以继续剪，新改的不会混进这一次。'}))), h('div', {className: 'df'}, prog, go));
      show(one ? P().t : ex.a); track();
    }; view(); dlg.showModal();
  }

  // ───────── 画面缩放、菜单 ─────────
  let zv = 100, px = 0, py = 0, pan = false, rate = 1, loopOn = false;
  function layout() { const s = $('stage'), w = s.clientWidth - 8, hh = s.clientHeight - 8, b = Math.max(80, Math.min(w, hh * 16 / 9)) * zv / 100, f = $('frame'); const mx = Math.max(0, (b - w) / 2) + 40, my = Math.max(0, (b * 9 / 16 - hh) / 2) + 40; px = zv <= 100 ? 0 : clamp(px, -mx, mx); py = zv <= 100 ? 0 : clamp(py, -my, my); f.style.width = b + 'px'; f.style.height = b * 9 / 16 + 'px'; f.style.transform = `translate(calc(-50% + ${px}px), calc(-50% + ${py}px))`; $('zoom').value = zv; $('zoomV').textContent = Math.round(zv) + '%'; MARKS.place(); }
  const zoom = v => { const n = clamp(v, 50, 400); px *= n / zv; py *= n / zv; zv = n; layout(); }, setPan = v => { pan = v; document.body.classList.toggle('pan', v); $('hand').setAttribute('aria-pressed', v); };
  function menu(at, items) { const old = document.querySelector('.menu'); if (old) { old.remove(); if (old.at === at) return; } const m = h('div', {className: 'menu', role: 'menu'}, ...items.map(q => q ? h('button', {role: 'menuitemradio', textContent: q[0], 'aria-checked': !!q[2], onclick: () => { m.remove(); q[1](); }}) : h('hr'))); m.at = at; document.body.append(m); const r = at.getBoundingClientRect(); m.style.left = clamp(r.right - m.offsetWidth, 6, innerWidth - m.offsetWidth - 6) + 'px'; m.style.top = (r.top - m.offsetHeight - 6 < 6 ? r.bottom + 6 : r.top - m.offsetHeight - 6) + 'px'; setTimeout(() => document.addEventListener('pointerdown', e => { if (!m.contains(e.target) && !at.contains(e.target)) m.remove(); }, {once: true})); }
  const setRate = v => { rate = v; P().speed(v); $('speed').textContent = v + '×'; try { localStorage.setItem('video-workbench-speed:' + location.pathname, v); } catch (_) {} };
  const full = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen().catch(() => {});
  function keys() { const K = [['空格', '播放 / 暂停'], ['← →', '前后 1 秒'], [', .', '逐帧'], ['↑ ↓', '上一个 / 下一个镜头'], ['在画面上拖', '框一块提意见'], ['点画面上的字', '改字、调样式、换动效'], ['时间轴右键', '分割配乐、静音、隐藏、循环播放、提意见'], ['S', '在播放头分割配乐或音效'], ['Q / W', '删掉播放头左边 / 右边的配乐'], ['Delete', '删掉选中的这一段配乐或音效'], ['M', '提意见，点一个位置'], ['V P L A R O T E', '标记时换工具：点选 画笔 直线 箭头 矩形 圆形 文字 橡皮'], ['回车', '发给 AI（Shift+回车换行）'], ['Esc', '取消；停止循环播放'], ['F', '全屏预览'], [`${UNDO} / ${REDO}`, '撤销 / 重做'], [MAC ? '⌘ + 滚轮' : 'Ctrl + 滚轮', '缩放画面或时间轴']], d = h('dialog', {style: 'width:480px', onclose: () => d.remove()}, h('div', {className: 'dh'}, h('div', {className: 'tabs'}, h('button', {textContent: '快捷键', 'aria-selected': true})), h('button', {className: 'ico', textContent: '✕', 'aria-label': '关闭', onclick: () => d.close()})), h('div', {className: 'keys', style: 'border-top:1px solid var(--line)'}, ...K.flatMap(([k, t]) => [h('kbd', {textContent: k}), h('span', {textContent: t})]))); document.body.append(d); d.showModal(); }

  // ───────── 刷新、快捷键、启动 ─────────
  const TABS = {marks: ['修改单', MARKS.panel], par: ['调整', parTab], ver: ['版本', verTab], learn: ['沉淀', LEARN.panel], bgm: ['', BGMP.panel]}; o.tab = () => tab;
  // 和 CCDesk 外壳说话：看到第几镜、有没有点进来、要不要选 AI。单独开窗口时没有外壳，就不发
  o.post = m => { if (parent !== window) parent.postMessage(m, '*'); }; let atShot = 0;
  let wasPlay = null;
  o.render = () => { const p = $('panel'), y = p.scrollTop; p.replaceChildren(...TABS[tab][1]().filter(Boolean)); p.scrollTop = y; $('tabs').querySelectorAll('button').forEach(b => b.setAttribute('aria-selected', b.dataset.k === tab)); $('bgmBtn').setAttribute('aria-pressed', tab === 'bgm'); chrome(); onframe(P().t, P().playing); };
  o.show = k => { if (tab !== k) $('panel').scrollTop = 0; tab = k; o.render(); if (k === 'marks') { const c = $('panel').querySelector('.card.sel'); if (c) c.scrollIntoView({block: 'nearest'}); } };
  // 右边列表跟着播放头：现在这一处亮起来并滚到中间。正在面板里操作时只保证看得见，不把列表从手底下挪走
  let key = '';
  function follow(t, s) {
    let els = [], k = ''; if (!s) return;
    if (tab === 'par' && sub === 'one') return PICK.sync(s);
    if (tab === 'marks') { els = MARKS.cards(s.i); k = s.i; }
    else if (tab === 'par' && sub === 'subs') { const i = TL.subs().findIndex(q => q.a <= t && t < q.b); if (i >= 0) els = [rows[i]]; k = i; }
    else if (tab === 'par' && sub === 'fx') { els = [FXP.row(s.i)]; k = s.i; }
    else if (tab === 'par' && sub === 'texts') { els = textRows.filter(q => q.shot === s.i).map(q => q.box); k = s.i; }
    else if (tab === 'par' && sub === 'audio') { const v = TL.tracks().filter(q => q.start <= t && t < q.start + q.dur).sort((a, b) => b.lane - a.lane); els = v.map(q => $('panel').querySelector(`.trk[data-id="${q.id}"]`)); k = v.map(q => q.id).join(); }
    k = `${tab}/${sub}/${k}`; els = els.filter(Boolean); if (k === key && (sub === 'texts' && here.isConnected || els.every(e => e.classList.contains('now')))) return;
    const p = $('panel'), moved = k !== key; key = k; p.querySelectorAll('.now').forEach(e => e.classList.remove('now')); here.remove();
    if (tab === 'par' && sub === 'texts') { if (!els.length) { here.textContent = `现在是第 ${s.i} 镜，没有可改的文字`; const n = textRows.find(q => q.at > s.start); n ? n.box.before(here) : p.append(here); els = [here]; } }
    els.forEach(e => e.classList.add('now')); if (moved && els[0]) els[0].scrollIntoView({block: p.contains(document.activeElement) ? 'nearest' : 'center'});
  }
  const onframe = o.onframe = (t, playing) => {
    if (wasPlay !== playing) { wasPlay = playing; $('play').innerHTML = o.icon(playing ? 'pause' : 'play'); $('play').setAttribute('aria-label', playing ? '暂停' : '播放'); MARKS.place(); }
    if (document.activeElement !== $('time')) $('time').value = fmt(t); $('frameNo').textContent = `${String(Math.floor(t * D.FPS + .01)).padStart(4, '0')} / ${Math.round(D.DUR * D.FPS)} 帧`; const s = D.shots.find(x => x.start <= t && t < x.end); $('shotName').textContent = s ? `第 ${s.i} 镜` : ''; if (!playing || !s || s.i !== atShot) { $('fxBtn').hidden = !s || !PICK.hasFx(s.i); $('bgBtn').hidden = !s || !PICK.hasBg(s.i); }      /* 这一镜没有动效、没有底图，就不放对应的按钮 */ if (s && s.i !== atShot) { atShot = s.i; o.post({type: 'ccdesk-at', shot: s.i}); } TL.frame(t, playing); MARKS.paint(); PICK.tick(t, playing);
    follow(t, s);
  };
  o.init = async () => {
    meta = await api('meta'); $('proj').textContent = meta.title; $('dur').textContent = '/ ' + fmt(D.DUR); seen = look(ED.doc); synced = body(copy(ED.doc));
    for (const [id, i] of [['undo', 'undo'], ['redo', 'redo'], ['hand', 'hand'], ['cog', 'cog'], ['zout', 'minus'], ['zin', 'plus'], ['fold', 'fold']]) $(id).innerHTML = o.icon(i);
    UI.onchange = () => {
      TL.paint();
      TL.frame(P().t);
      P().refresh();  // 暂停时也要重画当前帧
    };
    if ($('look')) { $('look').innerHTML = o.icon('look'); $('look').onclick = () => menu($('look'), Object.entries(UI.NAMES).map(([k, n]) => [n, () => UI.set(k), UI.mode === k])); }
    $('goExport').innerHTML = o.icon('out') + '导出';
    $('tabs').append(...Object.entries(TABS).filter(([, [n]]) => n).map(([k, [n]]) => h('button', {textContent: n, 'data-k': k, role: 'tab', onclick: () => o.show(k)})));
    TL.init(meta); MARKS.init(); chip(); $('undo').title = '撤销 ' + UNDO; $('redo').title = '重做 ' + REDO; $('undo').onclick = () => step(undo, redo); $('redo').onclick = () => step(redo, undo); $('goExport').onclick = exportDlg; $('fxBtn').onclick = () => FXP.open(); $('bgBtn').textContent = '调底图'; $('bgBtn').onclick = PICK.bg; $('loopOff').onclick = PICK.unloop; $('sayBtn').onclick = () => MARKS.write(); $('bgmBtn').onclick = () => o.show(tab === 'bgm' ? 'par' : 'bgm'); BGMP.load();
    if (parent !== window) document.documentElement.classList.add('embed');
    const vw = on => { $('view').hidden = !on; $('viewBtn').setAttribute('aria-expanded', on); }; $('viewBtn').onclick = () => vw($('view').hidden); document.addEventListener('pointerdown', e => { o.post({type: 'ccdesk-touch'}); if (!$('view').hidden && !e.target.closest('#view, #viewBtn, .menu')) vw(false); }, true);
    document.addEventListener('dragover', e => { if ([...e.dataTransfer.types].includes('Files')) e.preventDefault(); }); document.addEventListener('drop', e => { const fs = [...e.dataTransfer.files]; if (!fs.length || e.defaultPrevented) return; e.preventDefault(); const [a] = BGMP.split(fs); if (a.length) BGMP.add(a); else o.warn('音乐可以拖到这里；其他文件请拖到画面上，当作意见附件'); }); $('play').onclick = () => P().toggle();
    $('time').onkeydown = e => { e.stopPropagation(); if (e.key === 'Enter') { const p = $('time').value.split(':').map(Number), t = p.reduce((a, b) => a * 60 + b, 0); $('time').blur(); if (Number.isFinite(t)) P().seekPaused(t); } if (e.key === 'Escape') $('time').blur(); }; $('time').onfocus = () => { P().pause(); $('time').select(); };
    $('speed').onclick = () => menu($('speed'), [.5, .75, 1, 1.25, 1.5, 2, 3].map(v => [v + '×', () => setRate(v), v === rate])); let r = 1; try { r = Number(localStorage.getItem('video-workbench-speed:' + location.pathname)) || 1; } catch (_) {} setRate(clamp(r, .25, 4));
    $('cog').onclick = () => menu($('cog'), [['全屏预览', full], ['循环播放', () => { loopOn = !loopOn; P().loop(loopOn); }, loopOn], null, ['快捷键', keys]]);
    $('zoom').oninput = () => zoom(+$('zoom').value); $('fit').onclick = () => { px = py = 0; zoom(100); setPan(false); }; $('hand').onclick = () => setPan(!pan); let g = null; const st = $('stage'); st.addEventListener('pointerdown', e => { if (!pan) return; g = [e.clientX - px, e.clientY - py]; st.setPointerCapture(e.pointerId); }); st.addEventListener('pointermove', e => { if (g) { px = e.clientX - g[0]; py = e.clientY - g[1]; layout(); } }); st.addEventListener('pointerup', () => { g = null; }); st.addEventListener('wheel', e => { e.preventDefault(); if (e.ctrlKey || e.metaKey) zoom(zv * Math.exp(-e.deltaY * .01)); else if (zv > 100) { px -= e.deltaX; py -= e.deltaY; layout(); } }, {passive: false});
    document.addEventListener('fullscreenchange', () => { document.body.classList.toggle('fs', !!document.fullscreenElement); layout(); }); new ResizeObserver(layout).observe(st); addEventListener('beforeunload', e => { if (dirty || MARKS.busy()) e.preventDefault(); });
    document.addEventListener('keydown', e => {
      const T = e.target, typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(T.tagName) && T.type !== 'range' && T.type !== 'checkbox'; if (document.querySelector('dialog[open]')) return;
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'z') { if (T.closest('#comp') || T.id === 'txtIn') return; e.preventDefault(); return e.shiftKey ? step(redo, undo) : step(undo, redo); }
      if (e.key === 'Escape' && (PICK.close() || !MARKS.busy() && PICK.unloop())) return e.preventDefault(); if (typing || e.metaKey || e.ctrlKey || e.altKey) return; if (MARKS.key(e)) return e.preventDefault(); const t = P().t, go = v => { e.preventDefault(); P().seekPaused(v); };
      if (e.code === 'Space') { e.preventDefault(); if (T.tagName === 'BUTTON') T.blur(); P().toggle(); } else if (T.type === 'range') return; else if (e.key === 'ArrowLeft') go(t - 1); else if (e.key === 'ArrowRight') go(t + 1); else if (e.key === ',') go(t - 1 / D.FPS); else if (e.key === '.') go(t + 1 / D.FPS); else if (e.key.toLowerCase() === 'f') full(); else if (['s', 'q', 'w'].includes(e.key.toLowerCase())) { const id = TL.under(); if (id) { e.preventDefault(); TL.cut({s: 'split', q: 'left', w: 'right'}[e.key.toLowerCase()], id); } } else if ((e.key === 'Delete' || e.key === 'Backspace') && TL.sel && TL.sel.type === 'audio') { e.preventDefault(); TL.cut('del', TL.sel.id); }
      else if (e.key === 'ArrowUp') go((D.shots.filter(s => s.start + .05 < t).pop() || D.shots[0]).start + .02); else if (e.key === 'ArrowDown') { const s = D.shots.find(s => s.start > t); if (s) go(s.start + .02); }
    });
    document.addEventListener('keyup', e => { if (e.code === 'Space' && e.target.tagName === 'BUTTON') e.preventDefault(); });
    addEventListener('message', e => { if (!e.data || !/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(e.origin)) return; if (e.data.type === 'ccdesk-visible' && !e.data.on) P().pause(); if (e.data.type === 'ccdesk-saved' && o.saved) o.saved(e.data); if (e.data.type === 'ccdesk-goto') { const s = D.shots.find(q => q.i === +e.data.shot); if (s) P().seekPaused(Math.min(s.start + Math.min(1, (s.end - s.start) / 2), D.DUR)); } });      // 切到分镜表时停下，不在后台出声
    try { scenesVer = String((await api('watch')).scenesVer || ''); } catch (_) {}
    layout(); o.render(); state('已保存'); resume(); if (Object.keys(ED.doc.audio).length) remix(); setInterval(poll, 3000); const cl = async () => { try { const q = await api('claude'); MARKS.online(q.online, q.working, q); LEARN.tick(q); } catch (_) { MARKS.online(false); } }; cl(); setInterval(cl, 3000);
  };
  return o;
})();
