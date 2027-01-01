// 换动效：打开 fxlib.html（动效库的选用面板），选完写进 edits.json 的 fx，画面马上变。替换规则在 fx.js。
'use strict';
window.FXP = (() => {
  const $ = id => document.getElementById(id), P = () => window.player, o = {}, CN = {in: '进场', out: '出场', cut: '转场', text: '花字', cloud: '词云弹幕', data: '数据图表', bg: '底图', link: '串场', hl: '重点高亮', real: '实物花字', set: '成套花字'};
  let dlg, fr, ready = false, cur = null, back = 0, rows = [];
  const shotAtT = t => D.shots.find(s => s.start <= t && t < s.end) || D.shots[D.shots.length - 1];
  const grab = async t => { await P().settle(t); const c = document.createElement('canvas'); c.width = 960; c.height = 540; c.getContext('2d').drawImage(P().canvas, 0, 0, 960, 540); return c.toDataURL('image/jpeg', .82); };
  const line = s => D.subs.filter(q => q[3] > s.start + .05 && q[0] < s.end - .05).map(q => q[1]).join(' ');
  const used = i => { const u = {}; for (const s of D.shots) if (s.i !== i) for (const e of FXE.list(s.i)) if (e.k !== 'bg' && !(e.k === 'hl' && e.n === '放大')) { const a = u[e.k + '/' + e.n] = u[e.k + '/' + e.n] || []; if (!a.includes(s.i)) a.push(s.i); } return u; };
  // 面板读的是规则文件夹里最新的动效库，项目用的是锁定的那一版，两边名字可能不一样：项目里没有的不给选；面板不认识的（老动效），保存时原样留着
  const panel = () => { try { return fr.contentWindow.eval('FX_USE'); } catch (_) { return FX_USE; } }, mine = k => k === 'hl' ? HL_USE : FX_USE[k] || {}, theirs = k => k === 'hl' ? (() => { try { return fr.contentWindow.eval('HL_USE'); } catch (_) { return HL_USE; } })() : panel()[k] || {};
  const lacks = () => ['in', 'out', 'cut', 'text', 'cloud', 'data', 'bg', 'link', 'hl', 'real', 'set'].flatMap(k => Object.keys(theirs(k)).filter(n => !(n in mine(k))));
  function send() { if (ready && cur && cur.msg) fr.contentWindow.postMessage({...cur.msg, hide: [...FXE.HIDE, ...lacks()]}, location.origin); }
  o.open = async (i, cat, nth = 0, add = false) => {
    const s = i === undefined ? shotAtT(P().t) : D.shots.find(q => q.i === i); if (!s || (dlg && dlg.open)) return; P().pause(); back = P().t; cur = {s};
    if (!dlg) { dlg = EDITOR.h('dialog', {id: 'fxdlg', oncancel: e => e.preventDefault()}, EDITOR.h('p', {className: 'wait', textContent: '正在取这一镜的画面…'})); fr = EDITOR.h('iframe', {title: '换动效', src: 'fxlib.html'}); dlg.append(fr); document.body.append(dlg); }
    dlg.classList.add('busy'); dlg.showModal();
    try {
      const k = D.shots.indexOf(s), pv = D.shots[k - 1], inside = back > s.start + .8 && back < s.end - .1, prev = pv ? await grab(pv.end - .12) : '', img = await grab(inside ? back : s.start + (s.end - s.start) * .7), list = FXE.list(s.i);
      const fontOf = e => { if (e.k !== 'text') return e; const q = e.id && FONTS.item(e.raw, s.i), f = q ? q.font : (e.o.font || FONTS.base(ED.doc)), {font, ...x} = e.o; return {...e, o: x, font: FONTP.info(f)}; }; const words = []; for (const w of FXE.words(s.i).sort((a, b) => (back >= b.at && back <= b.b) - (back >= a.at && back <= a.b) || b.box[3] - a.box[3]).slice(0, 5)) { await P().settle(w.see); words.push({key: w.key, name: w.name, box: w.box, plate: w.plate, own: w.own, over: w.over, ...FXE.split(s.i, w)}); }      // 高亮直接在这几个花字上演
      cur.msg = {type: 'fx-open', full: true, add, glow: !!FXE.setGlow, cat, nth: Math.max(0, nth), fonts: FONTP.info(FONTS.base(ED.doc)), kinds: FXE.kinds(s.i), hide: FXE.HIDE, pal: PALETTES[ED.doc.theme] ? ED.doc.theme : THEME, ...(typeof PAPER === 'undefined' ? {} : {paper: PAPER}), ...(typeof SKIN === 'undefined' ? {} : {skin: SKIN}), used: used(s.i),
        shot: {no: s.i, line: line(s), text: '', img, prev, words, col: {pop: NIGHT.pop, ink: NIGHT.onPop}, fx: list.map(fontOf), whole: ['in', 'out'].filter(k => !list.some(e => e.id && e.k === k))}}; send();
    } catch (e) { dlg.close(); EDITOR.warn('取画面失败：' + e.message); } finally { P().seekPaused(back); }
  };
  function save(list) {
    const s = cur.s, i = s.i, texts = {}, font = [], miss = [], old = FXE.list(i); list = [...list, ...old.filter(e => !(e.n in theirs(e.k)))]; let got = list.some(e => e.id && e.k === 'cut'), drop = false;
    const fx = list.map(e => { const q = {...e.o}, src = e.id && old.find(x => x.id === e.id); if (src && src.raw && q.s !== undefined) { texts[src.raw] = q.s; delete q.s; } if (q.word && FXE.hit(i, q.word) === null) { miss.push(q.word); delete q.word; } if (e.k === 'bg' && src && src.o.bgp && !q.bgp) q.bgp = src.o.bgp; const r = {k: e.k, n: e.n, o: q, ...(e.id ? {id: e.id} : {})}; if (e.k === 'text' && e.font) { if (!e.id && e.font.id !== FONTS.base(ED.doc)) q.font = e.font.id; if (e.font.from) font.push([r, src && src.raw, e.font]); } return r; })
      .filter(e => { if (e.id || !['cut', 'in'].includes(e.k)) return true; if (got) { drop = true; return false; } got = true; return true; });       // 一镜开头只能有一个整屏的转场或进场
    const same = JSON.stringify(fx) === JSON.stringify(FXE.origin(i)), before = JSON.stringify([ED.doc.fx[i], ED.doc.texts, ED.doc.fonts]);
    EDITOR.change(d => { if (same) delete d.fx[i]; else d.fx[i] = fx; for (const k in texts) if (texts[k] === k || !texts[k].trim()) delete d.texts[k]; else d.texts[k] = texts[k].slice(0, 60); font.forEach(([, raw, f]) => { if (f.all) FONTS.all(d, f.from, f.id); if (raw) FONTS.one(d, FONTS.item(raw, i, d).key, f.id); }); });
    if (miss.length) EDITOR.warn(`这一镜的字幕里没有“${miss.join('”“')}”，先按原来的时间出`); else if (drop) EDITOR.warn('一镜开头只能有一个转场，多出来的没有加');
    EDITOR.render(); if (JSON.stringify([ED.doc.fx[i], ED.doc.texts, ED.doc.fonts]) !== before) setTimeout(() => P().play(Math.max(0, s.start - .8), Math.min(D.DUR - .05, s.end + .6)), 260);      // 改完直接放这一镜给你看
  }
  addEventListener('message', e => { if (!fr || e.source !== fr.contentWindow || !e.data) return; const m = e.data; if (m.type === 'fx-ready') { ready = true; send(); } if (m.type === 'fx-shown') dlg.classList.remove('busy'); if (m.type === 'fx-save') { dlg.close(); save(m.fx); } if (m.type === 'fx-cancel') dlg.close(); if (m.type === 'fx-font') askFont(m); });
  // 面板里点“换字体”：选完先记在面板里，点面板的保存才写进去
  async function askFont(m) {
    const f = m.font || FONTP.info(FONTS.base(ED.doc)), from = f.from || f.id, key = !m.isNew && (FONTS.items().find(q => !q.add && q.now === m.was && q.shots.includes(cur.s.i)) || {}).key, r = await FONTP.open({title: `第 ${cur.s.i} 镜“${m.s}”`, text: m.s, from, cur: f.id, others: FONTS.same(from).filter(q => q.key !== key), solo: false}); if (!r) return;
    fr.contentWindow.postMessage({type: 'fx-font', font: {...FONTP.info(r.id), from, all: r.all}}, location.origin);
  }
  // “调整 → 动效”：全片每一镜用了什么
  o.tab = () => {
    const h = EDITOR.h; rows = [];
    return [h('p', {className: 'note', textContent: '点“换”挑动效、调参数，存好会自动放这一镜。没有动效的镜头也能加。'}), ...D.shots.map(s => {
      const L = FXE.list(s.i), on = FXE.touched(s.i), r = h('div', {className: 'fxr' + (on ? ' edited' : '')}, h('button', {className: 'mini num', textContent: `第 ${s.i} 镜`, title: '跳过去', onclick: () => P().seekPaused(s.start + .02)}),
        h('span', {}, ...(L.length ? [L.map(e => CN[e.k] + '：' + e.n).join('，')] : [h('i', {textContent: '没有动效'})])), h('button', {className: 'mini', textContent: '换', 'aria-label': `换第 ${s.i} 镜的动效`, onclick: () => o.open(s.i)}),
        on ? h('button', {className: 'mini', textContent: '还原', 'aria-label': `还原第 ${s.i} 镜的动效`, onclick: () => { EDITOR.change(d => { delete d.fx[s.i]; }); EDITOR.render(); }}) : null); rows.push(r); return r; })];
  };
  o.focus = i => { const r = rows[D.shots.findIndex(s => s.i === i)]; if (r) r.scrollIntoView({block: 'center'}); };
  o.row = i => rows[D.shots.findIndex(s => s.i === i)];
  return o;
})();
