// 两个窗口：o.open 只选字体（换动效面板、底图文字用），写进去由调用的地方做；o.item 改花字，字体、颜色、大小、质感都在里面改。
'use strict';
window.FONTP = (() => {
  const o = {}, h = (...a) => EDITOR.h(...a); let lib = null, dlg = null;
  const api = async (p, b) => { const r = await fetch('api/' + p, b ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(b)} : {cache: 'no-store'}), j = await r.json(); if (!r.ok) throw new Error(j.error || r.status); return j; };
  const get = async () => {
    if (lib) return lib; const j = await api('fonts'), at = new Map([...j.chars].map((c, i) => [c, i])); lib = {list: j.list, by: new Map(j.list.map(d => [d.id, d])), rec: j.rec, note: j.note || ''};
    j.list.forEach(d => { FONTS.NAMES[d.id] = d.n; const b = d.cover && atob(d.cover); d.miss = s => { if (!b) return []; return [...new Set(String(s).replace(/\s/g, ''))].filter(c => { const i = at.get(c); return i === undefined || !(b.charCodeAt(i >> 3) >> (i & 7) & 1); }); }; }); return lib;
  };
  o.init = () => get().catch(e => console.warn('字体清单读不出来', e));
  o.name = f => FONTS.NAMES[f] || f; o.miss = (f, s) => { const d = lib && lib.by.get(f); return d ? d.miss(s) : []; };
  o.info = f => ({id: f, n: o.name(f), url: FONTS.url(f)});
  // 字体格子，换字体和改花字共用：先给这期推荐的几款，再展开整个字体包。q = {text, cur 现在用的, pick(id)}
  function cards(L, q) {
    let on = null, more = false, cat = '', find = '', say = q.text || '花字'; const faces = new Map(), text = () => say, short = () => [...say].slice(0, 14).join('');
    const io = new IntersectionObserver(E => E.forEach(e => { const d = e.target._d; if (e.isIntersecting) show(d, e.target); else drop(d.id + e.target._z); }), {rootMargin: '300px'});
    const drop = k => { const f = faces.get(k); if (f) { document.fonts.delete(f); faces.delete(k); } };
    const show = (d, card) => { const k = d.id + card._z; if (faces.has(k)) return; const f = new FontFace(`PV ${k}`, `url("api/fontfile?f=${encodeURIComponent(d.id)}")`, {weight: '900'}); faces.set(k, f); document.fonts.add(f); const s = card.querySelector('.s'); s.classList.add('wait'); f.load().then(() => s.classList.remove('wait'), () => { s.textContent = '这款打不开'; card.disabled = true; }); };
    const card = (d, z, tag) => { const bad = d.miss(text()), c = h('button', {className: 'fcard', type: 'button', 'aria-pressed': on === d.id, onclick: () => { on = d.id; mark(); q.pick(d.id); }}, h('span', {className: 's', style: `font-family:"PV ${d.id}${z}",sans-serif`, textContent: short()}), h('span', {className: 'n'}, h('b', {textContent: d.n}), d.id === q.cur ? h('i', {textContent: '现在用的'}) : null, tag ? h('i', {textContent: tag}) : null), h('span', {className: 'bad', textContent: bad.length ? '缺字：' + bad.join(' ') : ''}), d.x ? h('span', {className: 'x', textContent: d.x}) : null); c._d = d; c._z = z; io.observe(c); return c; };
    const top = h('div', {className: 'fgrid big'}), all = h('div', {className: 'fgrid'}), pills = h('div', {className: 'pills'}), inp = h('input', {type: 'search', placeholder: '搜字体名', 'aria-label': '搜字体名', oninput: e => { find = e.target.value.trim().toLowerCase(); grid(); }}), box = h('div', {hidden: true}, h('div', {className: 'line'}, pills, inp), all), moreB = h('button', {onclick: () => { more = true; cat = cat || cats[0]; moreB.hidden = true; box.hidden = false; grid(); box.scrollIntoView({block: 'start', behavior: 'smooth'}); }});
    const cats = [...new Set(L.list.map(d => d.c))]; moreB.textContent = `更多字体（${L.list.length} 款）`;
    const used = [...FONTS.used()].filter(f => !L.rec.includes(f) && L.by.has(f)); top.append(...L.rec.filter(f => L.by.has(f)).map(f => card(L.by.get(f), '-r', '这期推荐')), ...used.map(f => card(L.by.get(f), '-r', '片子里在用')));
    pills.append(...cats.map(c => h('button', {textContent: c, onclick: () => { cat = c; find = inp.value = ''; grid(); }})));
    function grid() { [...all.children].forEach(c => { io.unobserve(c); drop(c._d.id + c._z); }); const R = L.list.filter(d => find ? d.n.toLowerCase().includes(find) : d.c === cat); all.replaceChildren(...R.map(d => card(d, '-a'))); if (!R.length) all.append(h('p', {className: 'note', textContent: '没有这个名字的字体'})); [...pills.children].forEach(b => b.setAttribute('aria-pressed', !find && b.textContent === cat)); mark(); }
    function mark() { [top, all].forEach(x => x.querySelectorAll('.fcard').forEach(c => c.setAttribute('aria-pressed', c._d.id === on))); }
    if (q.wide) { more = true; cat = cats[0]; moreB.hidden = true; box.hidden = false; grid(); }      // 改花字的窗口够宽，整个字体库直接铺开
    return {els: [top, moreB, box, L.note ? h('p', {className: 'note', textContent: L.note}) : null].filter(Boolean), mark: id => { on = id; mark(); }, close: () => { io.disconnect(); [...faces.keys()].forEach(drop); },
      text: s => { say = s || '花字'; [top, all].forEach(x => x.querySelectorAll('.fcard').forEach(c => { const bad = c._d.miss(say); if (!c.disabled) c.querySelector('.s').textContent = short(); c.querySelector('.bad').textContent = bad.length ? '缺字：' + bad.join(' ') : ''; })); }};
  }
  // {title, text 这句字, from 片子里现在的字体, cur 面板里刚挑过还没存的, others 同款的还有哪些处, solo 新加的花字} → {id, all} 或 null
  o.open = async q => {
    let L; try { L = await get(); } catch (e) { EDITOR.warn('字体清单读不出来：' + e.message); return null; }
    if (dlg) return null;
    return new Promise(done => {
      let pick = null, busy = false; const cur = q.cur || q.from, text = q.text || '花字';
      const tip = h('p', {className: 'ftip', role: 'status'}), one = h('button', {className: 'pri', onclick: () => end(false)}), alls = h('button', {onclick: () => end(true)}), grid = cards(L, {text, cur, pick: id => { pick = id; paint(); }});
      const n = q.others.length + (q.solo ? 0 : 1);
      function paint() {
        const no = !pick || pick === cur; one.disabled = alls.disabled = no || busy;
        one.textContent = '只换这一处'; alls.textContent = `全片都换（${n} 处）`; alls.hidden = !q.others.length; const T = []; if (no) { tip.textContent = pick ? '现在就是这一款' : '点一款看看'; return; }
        const d = L.by.get(pick), a = d.miss(text), b = d.miss(q.others.map(x => x.now).join('')).filter(c => !a.includes(c)); if (a.length) T.push(`这句缺“${a.join('')}”，会用默认字体顶上，看着不齐`);
        if (q.others.length) T.push(`“全片都换”只换现在用${o.name(q.from)}的花字，别的字体不动` + (b.length ? `；其他花字会缺“${b.slice(0, 12).join('')}”${b.length > 12 ? '等' : ''}` : ''));
        const now = FONTS.used(), kinds = new Set([...now, pick]); if (!now.has(pick) && kinds.size + 1 > 3) T.push(`只换这一处的话，全片会有 ${kinds.size + 1} 种字体（含字幕），建议最多 3 种`); tip.textContent = T.join('。') + (T.length ? '。' : '');
      }
      async function end(every) { busy = true; paint(); try { await api('font', {id: pick}); close({id: pick, all: every}); } catch (e) { busy = false; paint(); tip.textContent = '没换成：' + e.message; } }
      function close(v) { grid.close(); dlg.close(); dlg.remove(); dlg = null; done(v); }
      dlg = h('dialog', {id: 'fontdlg', 'aria-label': '换字体', oncancel: e => { e.preventDefault(); if (!busy) close(null); }}, h('header', {}, h('b', {textContent: '换字体'}), h('span', {textContent: q.title}), h('button', {className: 'mini', textContent: '取消', onclick: () => { if (!busy) close(null); }})), h('div', {className: 'fbody'}, ...grid.els), h('footer', {}, tip, alls, one));
      document.body.append(dlg); paint(); dlg.showModal();
    });
  };
  // ───────── 改花字：左边选字体，右边改这句字的其他东西。在小画面里试，点保存才写进去，撤销一次全退回 ─────────
  const url0 = FONTS.url, temp = new Set(); FONTS.url = f => temp.has(f) ? `api/fontfile?f=${encodeURIComponent(f)}` : url0(f);      // 试用还没放进工程的字体，直接从字体库读
  o.item = async (text, i) => {
    let L; try { L = await get(); } catch (e) { EDITOR.warn('字体清单读不出来：' + e.message); return; }
    if (dlg || !FONTS.item(text, i)) return; const s = D.shots.find(q => q.i === i), more = typeof FX_GLOW0 !== 'undefined' && 'ink' in FX_GLOW0; if (!s) return; const t0 = player.t; player.pause();
    return new Promise(done => {
      // ops：改了什么，按先后记着。试的时候套在一份拷贝上画，保存时原样套到正式的上面；同一处再改就换掉前一次的
      const ops = new Map(), build = skip => { const d = JSON.parse(JSON.stringify(ED.doc)); for (const [k, f] of ops) if (k !== skip) f.fn(d); return d; }, same = new Map();
      let draft = build(), cur, T = s.start, seen = null, spot = null, raf = 0, busy = false, dead = false;
      const set = (k, fn, x = {}) => { ops.set(k, {fn, ...x}); draft = build(); paint(); }, drop = k => { if (ops.delete(k)) { draft = build(); paint(); } };
      const view = h('canvas', {width: W, height: H, 'aria-label': '改完的样子'}), pc = view.getContext('2d'), side = h('div', {className: 'fside'}), form = h('div', {className: 'fform'}), tip = h('p', {className: 'ftip', role: 'status'}), ok = h('button', {className: 'pri', textContent: '保存', onclick: () => end()}), no = h('button', {textContent: '取消', onclick: () => shut()});
      const inDraft = fn => { const real = ED.doc; try { ED.apply(draft); return fn(); } finally { ED.apply(real); } };
      function show(t = T) {
        if (dead) return; const P = CanvasRenderingContext2D.prototype, ft = P.fillText, now = draft.texts[cur.text] ?? cur.text; let got = null, at = null;
        P.fillText = function (str, ...r) { if (String(str) === now && typeof this.fillStyle === 'string' && !got) { got = this.fillStyle; const m = this.measureText(str), q = this.getTransform().transformPoint({x: r[0] + (m.actualBoundingBoxRight - m.actualBoundingBoxLeft) / 2, y: r[1] + (m.actualBoundingBoxDescent - m.actualBoundingBoxAscent) / 2}); at = [q.x, q.y]; } return ft.call(this, str, ...r); };
        try { inDraft(() => frame(pc, t)); } catch (e) { tip.textContent = '这样改画不出来：' + e.message; } finally { P.fillText = ft; } if (t === T) { seen = got; spot = at; }
      }
      // 在小画面上点哪里，这句字的正中就到哪里；按住拖会跟着走。镜头自己在缩放时一步到不了，所以按差多少再补
      let goal = null, drag = 0; const spotAt = e => { const r = view.getBoundingClientRect(); return [clamp((e.clientX - r.left) / r.width) * W, clamp((e.clientY - r.top) / r.height) * H]; };
      const step = () => { drag = 0; if (goal && !dead && cur.move) { cur.move(goal); show(); } };
      view.onpointerdown = e => { if (e.button || busy) return; cancelAnimationFrame(raf); raf = 0; show(); if (!cur.move || !cur.move.ok()) { tip.textContent = '这句字的位置跟着镜头里的动画走，在这里挪不动，可以点画面上的字“让 AI 改”'; return; } view.setPointerCapture(e.pointerId); goal = spotAt(e); step(); };
      view.onpointermove = e => { if (goal) { goal = spotAt(e); drag = drag || requestAnimationFrame(step); } };
      view.onpointerup = view.onpointercancel = () => { if (!goal) return; cancelAnimationFrame(drag); for (let k = 0; k < 4; k++) step(); goal = null; fill(); };
      let need = 0; const paint = () => { if (!need && !raf) need = requestAnimationFrame(() => { need = 0; show(); }); status(); };
      const replay = () => { cancelAnimationFrame(raf); const a = Math.max(s.start, cur.from - .3), b = Math.min(s.end - .05, Math.max(T, a + 2)), at = performance.now(), go = () => { const t = a + (performance.now() - at) / 1000; if (dead) return; if (t >= b) { raf = 0; return show(); } show(t); raf = requestAnimationFrame(go); }; go(); };
      const fontTag = () => 'font|' + cur.key, was = () => FONTS.item(cur.text, i, build(fontTag())).font, mine = () => FONTS.item(cur.text, i, draft).font, now = () => draft.texts[cur.text] ?? cur.text;
      const setFont = (id, all) => { const from = was(), key = cur.key; if (id === from) return drop(fontTag()); if (id !== FONTS.DEF) temp.add(id); set(fontTag(), d => all ? FONTS.all(d, from, id) : FONTS.one(d, key, id), {font: id, all}); FONTS.ready().then(() => paint()); };
      function status() {
        const op = ops.get(fontTag()), f = mine(), T = [], d = L.by.get(f), miss = d ? d.miss(now()) : []; grid.mark(f); ok.disabled = busy || !ops.size; ok.textContent = busy ? '正在保存' : '保存';
        if (miss.length) T.push(`这款字体缺“${miss.join('')}”，会用默认字体顶上，看着不齐`); if (op && op.all && d) { const bad = d.miss(FONTS.items(draft).filter(q => q.font === f).map(q => q.now).join('')).filter(c => !miss.includes(c)); if (bad.length) T.push(`其他花字会缺“${bad.slice(0, 12).join('')}”`); }
        const n = FONTS.used(draft).size + 1; if (op && n > 3) T.push(`全片会有 ${n} 种字体（含字幕），建议最多 3 种`); tip.textContent = T.join('。') || (ops.size ? '改动还没保存' : '左边点一款字体，右边改别的');
      }
      // ── 右边 ──
      const raws = ED.list.filter(q => q.shots.includes(i) && FONTS.item(q.text, i)), pills = h('div', {className: 'pills', role: 'group', 'aria-label': '这一镜的字'}, ...raws.map(q => h('button', {textContent: ED.doc.texts[q.text] ?? q.text, onclick: () => use(q.text)})));
      const row = (name, ...k) => h('div', {className: 'f2'}, h('span', {textContent: name}), h('div', {className: 'line', style: 'margin:0'}, ...k));
      function use(tx) {
        const it = FONTS.item(tx, i), q = ED.list.find(x => x.text === tx), e = FXE.list(i).find(x => x.raw === tx), w = FXE.words(i).find(x => e ? x.key === e.id : x.key === 's:' + tx || x.key === 'b:' + tx);
        cur = {text: tx, key: it.key, shots: q.shots, e, from: w ? w.at - .5 : s.start}; T = w ? Math.min(w.at + .6, (w.at + w.b) / 2) : s.start + (s.end - s.start) * .7; cancelAnimationFrame(raf); raf = 0;
        [...pills.children].forEach((b, k) => b.setAttribute('aria-pressed', raws[k].text === tx)); player.seekPaused(T); grid.text(now()); show(); side.scrollTop = 0; fill(); status(); for (const ms of [200, 500, 900]) setTimeout(() => { if (!dead && !raf) show(); }, ms);      // 等视频停到位再补画
      }
      function fill() {
        const {text: tx, e} = cur, list = [], ot = cur.shots.filter(x => x !== i), inp = EDITOR.typed(h('input', {type: 'text', className: 'big', value: now(), maxLength: 60, 'aria-label': '文字'}), v => { const q = pills.children[raws.findIndex(x => x.text === tx)]; set('tx|' + tx, d => { if (!v.trim() || v === tx) delete d.texts[tx]; else d.texts[tx] = v; }); q.textContent = now(); grid.text(now()); });
        list.push(inp, h('p', {className: 'note', textContent: (ot.length ? `第 ${ot.join('、')} 镜也有这句，会一起变。` : '') + `清空就恢复原文“${tx}”。`}));
        const n = FONTS.same(was(), build(fontTag())).length, all = () => !!(ops.get(fontTag()) || {}).all, seg = h('span', {className: 'seg', role: 'group', 'aria-label': '字体换哪些'}, ...[['只换这一处', false], [`全片同款 ${n} 处`, true]].map(([t, v]) => h('button', {textContent: t, 'aria-pressed': same.get(tx) === v || !same.has(tx) && all() === v, onclick: ev => { same.set(tx, v); [...seg.children].forEach(b => b.setAttribute('aria-pressed', b === ev.target)); if (ops.has(fontTag())) setFont(mine(), v); }}))); if (n > 1) list.push(row('换字体时', seg));
        const fx = e && e.id, base = fx && FXE.base && FXE.base(e.id), rec = () => (fx ? (inDraft(() => (FXE.list(i).find(x => x.id === e.id) || {o: {}}).o)) : inDraft(() => FXE.glow(tx, i))) || {};
        const put = x => { if (fx) { const next = {...rec(), ...x}; for (const k in next) if (next[k] === undefined) delete next[k]; set('fx|' + e.id, d => PICK.fxIn(d, i, e.id, k => { for (const p of ['size', 'x', 'y', 'col', 'glow']) if (next[p] === undefined) delete k.o[p]; else k.o[p] = next[p]; })); } else { const next = {...FX_GLOW0, ...rec(), ...x}; set('gl|' + tx, d => FXE.setGlow(d, tx, i, next)); } };
        const R = more ? rec() : {}, lim = (v, m) => Math.round(Math.max(-m, Math.min(m, v)));
        cur.move = !more ? null : fx ? ([X, Y]) => { const b = FXE.base(e.id), p = b.m.inverse().transformPoint({x: X, y: Y}); put({x: b.x + lim(p.x - b.x, 1920), y: b.y + lim(p.y - b.y, 1080)}); } : ([X, Y]) => { if (!spot) return; const g = rec(); put({dx: lim((g.dx || 0) + X - spot[0], 1920), dy: lim((g.dy || 0) + Y - spot[1], 1080)}); };
        if (cur.move) cur.move.ok = () => fx ? !!(base && !base.pin && base.x != null && base.y != null) : !!spot; view.classList.toggle('mv', !!cur.move); view.title = cur.move ? '点哪里，字就到哪里；也能按住拖' : '';
        if (more && (!fx || base && !FX_COL_NO.includes(e.n))) {
          const k = fx ? 'col' : 'ink', shown = () => R[k] || seen || (base && base.col) || PG().fg, hex = v => (fxRgb(v) || ['#ffffff'])[0], ci = EDITOR.typed(h('input', {type: 'color', value: hex(shown()), 'aria-label': '颜色'}), v => put({[k]: v})); ci.onchange = () => fill();
          list.push(row('颜色', ci, ...[['文字色', PG().fg], ['重点色', PG().pop], ['辅色', PG().ac]].map(([t, c]) => h('button', {className: 'sw', title: t, 'aria-label': t, style: `background:${c}`, onclick: () => { put({[k]: hex(c)}); fill(); }})), R[k] ? h('button', {className: 'mini', textContent: '恢复原来的', onclick: () => { put({[k]: fx ? undefined : ''}); fill(); }}) : null));
        }
        if (more && !fx) list.push(PICK.slide('大小 %', 40, 200, 1, Math.round((R.z || 1) * 100), '100 是原来的大小', v => put({z: v / 100})), PICK.slide('左右', -1920, 1920, 2, R.dx || 0, '往右是正，0 是原位', v => put({dx: v})), PICK.slide('上下', -1080, 1080, 2, R.dy || 0, '往下是正，0 是原位', v => put({dy: v})));
        if (more && fx && base) { if (base.size) list.push(PICK.slide('大小 %', 40, 200, 1, Math.round((R.size || base.size) / base.size * 100), '100 是原来的大小', v => put({size: v === 100 ? undefined : Math.round(base.size * v / 100)}))); if (!base.pin && base.x != null) for (const [t, k, m] of [['左右', 'x', 1920], ['上下', 'y', 1080]]) list.push(PICK.slide(t, -m, m, 2, Math.round((R[k] ?? base[k]) - base[k]), '0 是原位', v => put({[k]: v ? base[k] + v : undefined}))); }
        if (FXE.setGlow) list.push(...PICK.glowBox(() => fx ? rec().glow : rec(), x => put(fx ? {glow: fxGlowSet(rec().glow, x) || undefined} : x), !fx || typeof fxFaceOk === 'undefined' || fxFaceOk('text', e.n), fill, !fx || typeof fxPapOk !== 'undefined' && fxPapOk('text', e.n)));
        if (more && !fx && !seen) list.push(h('p', {className: 'note', textContent: '这一刻的画面上没直接画出这句字，颜色、大小这些可能改不动，可以点画面上的字“让 AI 改”。'}));
        if (fx) list.push(row('动效', h('button', {className: 'mini', textContent: `${e.n}，换一种`, onclick: async () => { if (!ops.size || await end()) { if (!dead) shut(true); FXP.open(i, 'text', FXE.list(i).filter(v => v.k === 'text').findIndex(v => v.id === e.id)); } }})));
        form.replaceChildren(...list);
      }
      async function end() {
        busy = true; status(); try { const use = new Set([...ops.values()].map(q => q.font).filter(Boolean)); for (const f of use) await api('font', {id: f}); use.forEach(f => temp.delete(f)); EDITOR.change(d => { for (const q of ops.values()) q.fn(d); }); shut(true); return true; }
        catch (e) { busy = false; status(); tip.textContent = '没存成：' + e.message; return false; }
      }
      function shut(kept) { if (busy && !kept) return; dead = true; cancelAnimationFrame(raf); cancelAnimationFrame(need); temp.clear(); grid.close(); dlg.close(); dlg.remove(); dlg = null; if (!kept) player.seekPaused(t0); EDITOR.render(); player.refresh(); done(!!kept); }
      const grid = cards(L, {wide: true, text: ED.doc.texts[text] ?? text, cur: FONTS.item(text, i).font, pick: id => setFont(id, !!(same.get(cur.text) ?? (ops.get(fontTag()) || {}).all))});
      side.append(h('div', {className: 'fview'}, view, h('button', {className: 'mini', textContent: '放一遍', onclick: replay})), raws.length > 1 ? pills : '', form);
      dlg = h('dialog', {id: 'fontdlg', className: 'wide', 'aria-label': '改花字', oncancel: e => { e.preventDefault(); shut(); }}, h('header', {}, h('b', {textContent: '改花字'}), h('span', {textContent: `第 ${i} 镜`})), h('div', {className: 'fbody'}, ...grid.els), side, h('footer', {}, tip, no, ok));
      document.body.append(dlg); dlg.showModal(); use(text);
    });
  };
  return o;
})();
