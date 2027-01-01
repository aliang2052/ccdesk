// 点哪改哪：点画面上的字、字幕、素材出小菜单；右边“调整 → 选项”列出用了什么；时间轴的右键菜单、循环播放、拖动效都在这里。
// 只读引擎、不改引擎；改动仍写进 edits.json 的 subs / texts / fx / audio。
'use strict';
window.PICK = (() => {
  const $ = id => document.getElementById(id), P = () => window.player, h = (...a) => EDITOR.h(...a), o = {}, r3 = v => Math.round(v * 1000) / 1000, eq = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const CN = {in: '进场', out: '出场', cut: '转场', text: '花字', cloud: '词云弹幕', data: '数据图表', bg: '底图', link: '串场', hl: '重点高亮', real: '实物花字', set: '成套花字', own: '特制动效'};
  const shotNo = i => D.shots.find(s => s.i === i), now = () => D.shots.find(s => s.start <= P().t && P().t < s.end) || D.shots[D.shots.length - 1], short = s => s.length > 12 ? s.slice(0, 12) + '…' : s;

  // ───────── 一处动效：时间轴的 key 带着时间，挪了就变，这里统一用“哪一处”认它 ─────────
  o.idOf = q => q.kind === 'own' ? q.key : q.key.split('|')[0];
  const find = id => FXT.list().find(q => o.idOf(q) === id), added = l => l.filter(e => !e.id && e.k !== 'bg');
  const at = (l, id) => id.includes('/') ? l.find(e => e.id === id) : added(l)[+id.split('+')[1]];
  const info = q => { const e = at(FXE.list(q.shot), o.idOf(q)) || {o: {}}; return {...e, no: e.no || [], d: e.d || {}}; };
  // 在一份修改 d 里改第 i 镜的一处动效；改完和原来一样就不留
  o.fxIn = (d, i, id, fn) => { const base = JSON.parse(JSON.stringify(FXE.origin(i))), l = d.fx[i] || base, e = at(l, id); if (!e) return; e.o = e.o || {}; fn(e, l); if (eq(l, FXE.origin(i))) delete d.fx[i]; else d.fx[i] = l; };
  const edit = (q, fn, tag) => EDITOR.change(d => o.fxIn(d, q.shot, o.idOf(q), fn), tag);
  const lead = (q, e, dur) => { const u = !e.id; if (e.k === 'hl' || e.k === 'out') return 0; if (e.k === 'cut') return -dur / 2; if (e.k === 'in') return u ? -dur / 2 : -dur * easeAt(e.o.ease || 'outCubic').arrive; return -.25; };
  // 这一镜里念到的词：[{t 念到的时间, word}]。同一个词出现几次时往后多带几个字，保证引擎认的是这一处
  const seg = window.Intl && Intl.Segmenter ? new Intl.Segmenter('zh', {granularity: 'word'}) : null;
  o.words = i => {
    const s = shotNo(i), out = []; for (const [a, x, , b] of D.subs) {
      if (b <= s.start || a >= s.end) continue; const W0 = seg ? [...seg.segment(x)].filter(w => w.segment.trim()).map(w => [w.index, w.segment.length]) : [...x].map((c, k) => [k, 1]);
      for (const [k, n] of W0) { const t = a + (b - a) * k / x.length; if (t < s.start - .05 || t >= s.end) continue; if (n === 1 && '的了着是在就都也和与把被让给这那我你他她它吗呢吧啊'.includes(x[k])) continue; for (let m = n; k + m <= x.length; m++) { const w = x.slice(k, k + m).trim(), g = w && FXE.hit(i, w); if (g !== null && Math.abs(g - t) < .002) { out.push({t, word: w}); break; } } }
    } return out;
  };
  // 能不能拖、拖到哪：move 给一个想要的开始时间，返回吸附后的；len 给一个想要的长度
  o.drag = q => {
    if (q.kind === 'own') return {own: true}; const e = info(q), i = q.shot, s = shotNo(i), dur = q.b - q.a, fixed = e.no.includes('word') || !e.id && e.k === 'out', L = fixed ? [] : o.words(i), sh = lead(q, e, e.o.dur || e.d.dur || dur);
    const tg = L.map(w => ({...w, a: Math.max(e.id && e.k !== 'cut' ? 0 : s.start, w.t + sh)}));
    return {
      why: fixed ? '这个动效的时间是固定的，要改可以让 AI 来' : L.length ? '' : '这一镜没有口播，没有可以对准的字',
      move: a => { const n = tg.reduce((p, w) => !p || Math.abs(w.a - a) < Math.abs(p.a - a) ? w : p, null); return n && {a: n.a, b: n.a + dur, tip: `念到“${short(n.word)}”时`, go: () => edit(q, x => { x.o.word = n.word; })}; },
      len: ['in', 'out', 'cut'].includes(e.k) && !e.no.includes('dur') ? v => { const n = Math.round(clamp(v, .2, 2.5) * 20) / 20; return {a: q.a, b: q.a + n, tip: `${n} 秒`, go: () => edit(q, x => { x.o.dur = n; })}; }
        : e.k === 'text' && e.id && !e.no.includes('rate') ? v => { const n = Math.round(clamp(.9 / Math.max(.1, v), .5, 3) * 20) / 20; return {a: q.a, b: q.a + .9 / n, tip: `${n} 倍速`, go: () => edit(q, x => { x.o.rate = n; })}; } : null,
    };
  };

  // ───────── 画面上点到了什么 ─────────
  const pxOf = f => parseFloat((f.match(/([\d.]+)px/) || [])[1]) || 0, quad = (m, x, y, w, hh) => { const p = [[x, y], [x + w, y], [x, y + hh], [x + w, y + hh]].map(([a, b]) => m.transformPoint({x: a, y: b})), X = p.map(q => q.x), Y = p.map(q => q.y), l = Math.min(...X), u = Math.min(...Y); return [l, u, Math.max(...X) - l, Math.max(...Y) - u]; };
  const cvs = {}, pad = (k, w, hh) => { const c = cvs[k] = cvs[k] || Object.assign(document.createElement('canvas'), {width: w, height: hh}), g = c.getContext('2d', {willReadFrequently: k === 'ink'}); g.reset(); return g; };
  function ink(paint, m) { const g = pad('ink', W / 4, H / 4); g.setTransform(new DOMMatrix([.25, 0, 0, .25, 0, 0]).multiply(m)); paint(g); const d = g.getImageData(0, 0, W / 4, H / 4).data; let a = 1e9, b = 1e9, c = -1, e = -1; for (let i = 3, n = 0; i < d.length; i += 4, n++) if (d[i] > 70) { const x = n % (W / 4), y = n / (W / 4) | 0; if (x < a) a = x; if (x > c) c = x; if (y < b) b = y; if (y > e) e = y; } return c < 0 ? null : [a * 4, b * 4, (c - a + 1) * 4, (e - b + 1) * 4]; }
  let memo = {k: '', L: []};
  o.scan = () => {                                          // 照原样再画一遍（不出画面），记下每个字、每块素材画在哪
    const t = P().t, s = now(), key = JSON.stringify([t, ED.doc.fx, ED.doc.texts, ED.doc.subs, ED.doc.subStyle, ED.doc.fonts]); if (memo.k === key) return memo.L; const L = [], PR = CanvasRenderingContext2D.prototype, ft = PR.fillText, di = PR.drawImage, tx = FXE.text, keep = {...FX.text}, raws = new Map(ED.list.filter(q => q.shots.includes(s.i)).map(q => [ED.doc.texts[q.text] ?? q.text, q.text])); let inn = 0, id = null;
    PR.fillText = function (str, x, y, ...r) { const raw = !inn && this.globalAlpha > .3 && raws.get(String(str)); if (raw) { const z = pxOf(this.font), w = this.measureText(str).width, l = this.textAlign === 'center' ? x - w / 2 : ['right', 'end'].includes(this.textAlign) ? x - w : x, u = this.textBaseline === 'middle' ? y - z * .62 : this.textBaseline === 'top' ? y : y - z * .9; L.push({type: 'text', raw, box: quad(this.getTransform(), l, u, w, z * 1.24)}); } return ft.call(this, str, x, y, ...r); };
    PR.drawImage = function (im, ...a) { if (!inn && this.globalAlpha > .3 && (im instanceof HTMLVideoElement || im instanceof HTMLImageElement ? a.length >= 4 : a.length === 8)) { const [x, y, w, hh] = a.slice(-4); L.push({type: 'pic', box: quad(this.getTransform(), x, y, w, hh)}); } return di.call(this, im, ...a); };
    FXE.text = (k, ...a) => { const was = id; id = k; try { return tx(k, ...a); } finally { id = was; } };
    for (const n in keep) FX.text[n] = (g, str, x, u) => { inn++; try { const b = g.globalAlpha > .3 && ink(c => { c.textAlign = g.textAlign; c.textBaseline = g.textBaseline; keep[n](c, str, x, u); }, g.getTransform()); if (b) { const e = id && FXE.list(s.i).find(q => q.id === id); L.push({type: 'text', raw: e && e.raw, id, name: String(str), box: b}); } return keep[n](g, str, x, u); } finally { inn--; } };
    const g = pad('full', W, H); try { FXE.render(g, s, t); } catch (e) { console.warn('点选', e); } finally { PR.fillText = ft; PR.drawImage = di; FXE.text = tx; Object.assign(FX.text, keep); }
    const q = TL.subs().find(v => !v.hide && v.a <= t && t < v.b); if (q && ED.subStyle.show) { const z = ED.subStyle.size, w = fxW(g, q.text, z, typeof ZIMU === 'string' ? ZIMU : undefined) + z * .5; L.push({type: 'sub', i: q.i, name: q.text, box: [W / 2 - w / 2, H - ED.subStyle.bottom - z * .75, w, z * 1.5]}); }
    memo = {k: key, L: L.filter(v => v.box[2] > 8 && v.box[3] > 8 && !(v.type === 'pic' && Math.min(v.box[2], v.box[3]) < 60) && !(v.type === 'pic' && v.box[2] * v.box[3] > W * H * .85))}; return memo.L;      // 铺满整屏的素材算“空处”
  };
  const hitAt = ([x, y]) => { const inb = q => { const m = q.type === 'pic' ? 0 : 10, [a, b, w, hh] = q.box; return x >= a - m && x <= a + w + m && y >= b - m && y <= b + hh + m; }, L = o.scan().filter(inb).reverse(); return L.find(q => q.type !== 'pic') || L[0] || null; };
  const frameBox = b => { const e = $('hot') || $('frame').appendChild(h('div', {id: 'hot'})); e.hidden = !b; if (b) { const [x, y, w, hh] = b, l = clamp(x, 0, W), u = clamp(y, 0, H); Object.assign(e.style, {left: l / W * 100 + '%', top: u / H * 100 + '%', width: (clamp(x + w, 0, W) - l) / W * 100 + '%', height: (clamp(y + hh, 0, H) - u) / H * 100 + '%'}); } };
  // 鼠标停在能点的东西上，描一圈
  let hv = 0; o.hover = p => { clearTimeout(hv); if (pop) return; if (!p) return frameBox(null); hv = setTimeout(() => { if (pop) return; if (P().playing || MARKS.busy()) return frameBox(null); const q = hitAt(p); frameBox(q && q.box); $('stage').style.cursor = q ? 'pointer' : ''; }, 60); };

  // ───────── 小菜单 ─────────
  let pop = null; o.close = () => { if (!pop) return false; pop.remove(); pop = null; frameBox(null); return true; };
  function open(cls, x, y, items) {
    o.close(); pop = h('div', {className: 'pop ' + cls, role: 'menu', onkeydown: e => { const B = [...pop.querySelectorAll('button')], i = B.indexOf(document.activeElement), d = ['ArrowDown', 'ArrowRight'].includes(e.key) ? 1 : ['ArrowUp', 'ArrowLeft'].includes(e.key) ? -1 : 0; if (d) { e.preventDefault(); e.stopPropagation(); B[(i + d + B.length) % B.length].focus(); } if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); o.close(); } }},
      ...items.filter(Boolean).map(q => typeof q === 'string' ? h('span', {textContent: q}) : h('button', {role: 'menuitem', textContent: q[0], onclick: () => { o.close(); q[1](); }})));
    document.body.append(pop); pop.style.left = clamp(x, 6, innerWidth - pop.offsetWidth - 6) + 'px'; pop.style.top = clamp(y, 6, innerHeight - pop.offsetHeight - 6) + 'px';
  }
  o.note = (e, text, ...items) => open('bar4', e.clientX - 20, e.clientY - 46, [text, ...items]);
  const nth = (i, k, id) => Math.max(0, FXE.list(i).filter(e => e.k === k).findIndex(e => e.id === id)), swap = (i, k, n = 0) => FXP.open(i, k, n);
  const about = (what, box, span) => MARKS.about(what, box, span), bgId = i => FXE.bgOf(i), hasBg = i => !!bgId(i), swapBg = i => swap(+bgId(i).split('/')[0], 'bg');
  o.hasBg = hasBg; o.hasFx = i => FXE.list(i).some(e => e.k !== 'bg') || FXT.list().some(q => q.kind === 'own' && q.shot === i);
  o.bg = () => { const s = now(); if (hasBg(s.i)) EDITOR.one({type: 'bg', id: bgId(s.i), shot: s.i}); else about('这一镜是整屏实拍，底图换成'); };
  o.click = (p, e) => {
    if (o.close()) return; const q = hitAt(p), s = now(); if (!q) {
      TL.select(null); if (EDITOR.tab() === 'marks' && !MARKS.empty()) return open('bar4', e.clientX - 40, e.clientY + 14, [['看当前帧用了什么', () => EDITOR.one(null)], ['提意见', () => MARKS.about('', null)]]);      // 修改单正看着，不替你切走
      return EDITOR.one(null);
    }
    const r = $('c').getBoundingClientRect(), [x, y, w, hh] = q.box, X = r.left + (x + w / 2) / W * r.width, Y = r.top + y / H * r.height, below = r.top + (y + hh) / H * r.height + 8; let items;
    if (q.type === 'sub') items = [['改字', () => EDITOR.one({type: 'sub', id: q.i}, true)], ['样式', () => EDITOR.par('subs')], ['隐藏这句', () => hideSub(q.i)], ['让 AI 改', () => about(`字幕“${q.name}”`, q.box)]];
    else if (q.type === 'text') { const T = {type: 'text', id: q.raw, shot: s.i}; items = [q.raw && ['改字', () => EDITOR.one(T, true)], q.raw && ['调样式', () => FONTP.item(q.raw, s.i)], (q.id || !q.raw) && ['换动效', () => swap(s.i, 'text', q.id ? nth(s.i, 'text', q.id) : FXE.list(s.i).filter(v => v.k === 'text').findIndex(v => !v.id && v.o.s === q.name))], ['让 AI 改', () => about(`“${q.name || ED.doc.texts[q.raw] || q.raw}”`, q.box)]]; }
    else items = [['换动效', () => swap(s.i, 'in')], hasBg(s.i) && ['调底图', () => o.bg()], ['让 AI 换素材', () => about('这里的素材换成', q.box)]];
    open('bar4', 0, 0, items); const pw = pop.offsetWidth, ph = pop.offsetHeight; pop.style.left = clamp(X - pw / 2, 6, innerWidth - pw - 6) + 'px'; pop.style.top = (Y - ph - 8 < r.top ? Math.min(below, r.bottom - ph - 6) : Y - ph - 8) + 'px'; frameBox(q.box);
  };
  const hideSub = i => { const s = ED.SUB0[i], v = !(ED.doc.subs[ED.subKey(s)] || {}).hide; if (!v && EDITOR.subClash(i)) return; EDITOR.change(d => EDITOR.sset(d, s, 'hide', v, false)); if (EDITOR.tab() === 'par') EDITOR.render(); if (v) MARKS.toast('这句字幕藏起来了，时间轴上变灰的那条右键可以找回来', '', null, 3500); };

  // ───────── 时间轴右键：静音、隐藏、循环播放、提意见 ─────────
  o.context = (q, e) => {
    let a, b, name, first = null, more = []; if (q.type === 'sub') { ({a, b} = q.s); name = `字幕“${q.s.text}”`; first = [q.s.hide ? '显示这句' : '隐藏', () => hideSub(q.s.i)]; TL.select({type: 'sub', id: q.s.i}); }
    else if (q.type === 'audio') { a = q.a.start; b = Math.min(D.DUR, a + q.a.dur); name = `${['口播', '配乐', '音效'][q.a.lane] || '声音'}“${q.a.name}”`; first = [q.a.mute ? '取消静音' : '静音', () => { EDITOR.setTrack(q.a.id, {mute: !q.a.mute}); if (EDITOR.tab() === 'par') EDITOR.render(); }]; TL.select({type: 'audio', id: q.a.id}); if (q.a.lane) { const at = TL.timeAt(e); more = [['在这里分割', () => TL.cut('split', q.a.id, at)], ['删掉这段', () => TL.cut('del', q.a.id)]]; } }
    else if (q.type === 'fx') { a = Math.max(0, q.q.a - .3); b = Math.min(D.DUR, Math.max(q.q.b + .5, q.q.a + 1)); name = `${CN[q.q.kind]}“${q.q.name}”`; TL.select({type: 'fx', id: o.idOf(q.q), shot: q.q.shot}); } else if (q.type === 'shot') { a = q.s.start; b = q.s.end; name = ''; TL.select(null); } else return;
    open('ctx', e.clientX, e.clientY, [...more, first, ['循环播放', () => o.loop(a, b)], ['提意见', () => { const s = q.type === 'audio' ? [r3(a), r3(b)] : [r3(q.type === 'fx' ? q.q.a : a), r3(Math.min(q.type === 'fx' ? q.q.b : b, D.DUR))]; about(name, null, s); }]]); pop.querySelector('button').focus();
  };
  // 循环：引擎的“放一段”放完会停在开头，这里接着放；手动停在别处就算结束
  let L = null; const stop = () => { L = null; $('loopOff').hidden = true; }; o.loop = (a, b) => { L = [a, b]; const e = $('loopOff'); e.hidden = false; e.textContent = `停止循环 ${EDITOR.fmt(a).slice(1, 7)}–${EDITOR.fmt(b).slice(1, 7)}`; P().play(a, b); }; o.unloop = () => { if (!L) return false; stop(); P().pause(); return true; };
  let wait = false; o.tick = (t, playing) => { if (!L || wait) return; const [a, b] = L; if (playing ? t >= b + .05 || t < a - .3 : t >= b - .02 && t < b + .3) { wait = true; setTimeout(() => { wait = false; if (L) P().play(...L); }, 0); } else if (!playing && (t < a - .1 || t >= b + .3)) stop(); };

  // ───────── 右边：“调整 → 选项” ─────────
  // 选中一样东西时记住在第几镜；播放、换镜走到别处就回到“选项”。点“看效果”放的那一小段不算，正在打字也不打断
  let shown = null, held = null, own = {}; const covers = (v, s) => v.type === 'fx' || v.type === 'text' ? v.shot === s.i || (find(v.id) || {}).shot === s.i : v.type === 'bg' ? bgId(s.i) === v.id : v.type === 'sub' ? (q => !!q && q.a < s.end && q.b > s.start)(TL.subs()[v.id]) : v.type === 'audio' ? (q => !!q && q.start < s.end && q.start + q.dur > s.start)(TL.tracks().find(x => x.id === v.id)) : true;
  const gone = s => {
    const v = TL.sel, t = P().t, e = document.activeElement; if (!v) return; if (own.v !== v) { own = {v, i: s.i}; return; } if (held && t >= held[0] - .1 && t <= held[1] + .1) { own.i = s.i; return; } held = null; if (own.i === s.i) return;
    if (covers(v, s)) { own.i = s.i; return; } if ($('panel').contains(e) && (e.tagName === 'SELECT' || e.tagName === 'INPUT' && e.type !== 'range')) return; TL.select(null); shown = null; EDITOR.render();
  };
  const demo = (a, b) => { held = [a, b]; P().play(a, b); };
  o.sync = s => { if (s) gone(s); if (s && !TL.sel && shown !== s.i && !$('panel').contains(document.activeElement)) EDITOR.render(); };
  const btn = (t, f, x = {}) => h('button', {className: 'mini', textContent: t, onclick: f, ...x}), slide = (name, lo, hi, st, v, unit, set) => { const r = h('input', {type: 'range', min: lo, max: hi, step: st, value: v, 'aria-label': name}), n = h('input', {type: 'number', min: lo, max: hi, step: st, value: v, 'aria-label': name + '数值'}), put = x => { x = clamp(Number.isFinite(+x) ? +x : v, lo, hi); r.value = n.value = x; set(x); }; r.oninput = () => put(r.value); n.onchange = () => put(n.value); return h('div', {className: 'f', title: unit}, h('span', {textContent: name}), r, n); };
  const head = (t, small, ai) => h('div', {className: 'onehd'}, btn('← 返回', () => { TL.select(null); EDITOR.render(); }), h('b', {textContent: t}), h('small', {textContent: small || ''})), acts = (...k) => h('div', {className: 'line oneacts'}, ...k);
  o.tab = () => {
    const v = TL.sel, s = now();
    if (v && v.type === 'sub' && ED.SUB0[v.id]) { const q = TL.subs()[v.id], c = EDITOR.subCard(v.id); c.classList.add('one'); return [head('字幕', EDITOR.fmt(q.a)), c, acts(btn('字号、黑底等样式', () => EDITOR.par('subs')), btn('让 AI 改', () => about(`字幕“${TL.subs()[v.id].text}”`, null, [r3(q.a), r3(q.b)]))), h('p', {className: 'note', textContent: '在时间轴上拖两头改时长，拖中间挪位置。'})]; }
    if (v && v.type === 'audio' && TL.tracks().some(x => x.id === v.id)) { const q = TL.tracks().find(x => x.id === v.id); return [head(['口播', '配乐', '音效'][q.lane] || '声音', ''), EDITOR.trackCard(v.id), q.lane ? acts(btn('分割', () => TL.cut('split', v.id), {title: '在播放头这里切成两段（S）'}), btn('删左边', () => TL.cut('left', v.id), {title: '播放头左边的不要（Q）'}), btn('删右边', () => TL.cut('right', v.id), {title: '播放头右边的不要（W）'}), btn('删掉这段', () => TL.cut('del', v.id), {title: '删掉选中的这一段（Delete）'})) : null, acts(q.lane === 1 ? btn('换歌、调顺序', () => EDITOR.show('bgm')) : null, btn('让 AI 改', () => about(`${['口播', '配乐', '音效'][q.lane]}“${q.name}”`, null, [r3(q.start), r3(Math.min(D.DUR, q.start + q.dur))]))), h('p', {className: 'note', textContent: q.lane ? '点时间轴把播放头移到要剪的地方，再分割或删掉一边。' + (q.lane === 1 ? '配乐默认锁着，解锁后可以在时间轴上拖。' : '在时间轴上拖两头改时长，拖中间挪位置。') + '调完会自动重新混音。' : '口播的位置和画面对着，不能拖。'})]; }
    if (v && v.type === 'fx') { const q = find(v.id); if (q) return fxCard(q); }
    if (v && v.type === 'bg' && FXE.bgIds().includes(v.id)) return bgCard(v.id);
    if (v && v.type === 'text') { const q = ED.list.find(x => x.text === v.id); if (q) return textCard(q, v.shot); }
    shown = s.i; const L = FXE.list(s.i), rows = [], row = (n, val, ...b) => rows.push(h('div', {className: 'onerow'}, h('span', {textContent: n}), h('b', {textContent: val || '没有', className: val ? '' : 'none', title: val || ''}), ...b));
    const texts = ED.list.filter(q => q.shots.includes(s.i)); texts.forEach((q, j) => { const t = ED.doc.texts[q.text] ?? q.text; row(j ? '' : '画面文字', t, btn('改', () => EDITOR.one({type: 'text', id: q.text, shot: s.i}, true), {'aria-label': '改“' + t + '”'})); });
    if (hasBg(s.i)) { const g = FXE.get(bgId(s.i)); row('底图', g ? g.n + (g.o.bgp || g.o.font ? '（调过）' : '') : '纯色', btn('调', o.bg, {'aria-label': '调底图'})); } else row('底图', '整屏实拍', btn('让 AI 换', () => about('底图换成')));
    for (const k of ['in', 'cut', 'text', 'real', 'set', 'data', 'hl', 'cloud', 'link', 'out'].filter(k => FXE.kinds(s.i).includes(k))) { const E = L.filter(e => e.k === k); E.forEach((e, j) => row(CN[k], e.n, btn('换', () => swap(s.i, k, j), {'aria-label': `换${CN[k]}“${e.n}”`}))); }
    FXT.list().filter(q => q.kind === 'own' && q.shot === s.i).forEach(q => row('特制动效', q.name, btn('让 AI 改', () => about(`特制动效“${q.name}”`, null, [q.a, q.b]))));
    TL.tracks().filter(q => q.lane === 1 && q.start < s.end && q.start + q.dur > s.start).forEach(q => row('配乐', q.name, btn('调', () => EDITOR.one({type: 'audio', id: q.id}), {'aria-label': `调“${q.name}”`})));
    return [h('div', {className: 'onehd'}, h('b', {textContent: `第 ${s.i} 镜`}), h('small', {textContent: s.text}), FXE.touched(s.i) ? btn('还原动效', () => { EDITOR.change(d => { delete d.fx[s.i]; }); EDITOR.render(); }) : null), ...rows, h('button', {className: 'addfx', textContent: '＋ 加动效', onclick: () => FXP.open(s.i, 'text', 0, true)}), h('p', {className: 'note', textContent: '点画面上的字、字幕或素材，也能直接改。'})];
  };
  // ───────── 底图：速度、方向、深浅、透明度变化、文字 ─────────
  const DIRN = {左: '← 向左', 右: '→ 向右', 上: '↑ 向上', 下: '↓ 向下', 左上: '↖ 左上', 右上: '↗ 右上', 左下: '↙ 左下', 右下: '↘ 右下', 前进: '向前走', 后退: '向后退'};
  const bgShots = id => D.shots.filter(s => bgId(s.i) === id).map(s => s.i);
  function bgEdit(id, fn, tag) {                             // 参数和原样一样就不存；没有留下任何改动就整镜还原
    edit({shot: +id.split('/')[0], kind: 'bg', key: id}, e => { const p = {...FXE.BG0, ...e.o.bgp}; fn(p, e); for (const k in p) if (p[k] === FXE.BG0[k]) delete p[k]; if (Object.keys(p).length) e.o.bgp = p; else delete e.o.bgp; }, tag && 'bg' + tag + id);
  }
  // 不常用的收起来，展开过就一直开着；调过的在标题上写明
  const opened = {}, fold = (name, rows, on) => { if (!rows.length) return null; const d = h('details', {className: 'fold', open: !!opened[name], ontoggle: () => { opened[name] = d.open; }}, h('summary', {}, name, on ? h('small', {textContent: '调过'}) : null), ...rows); return d; };
  function bgCard(id) {
    const i = +id.split('/')[0], g = FXE.get(id), L = bgShots(id), hd = head('底图', L.length > 1 ? `第 ${L.join('、')} 镜共用` : `第 ${i} 镜`), redo = () => EDITOR.render(), ask = btn('让 AI 改', () => about(`底图“${g ? g.n : '纯色'}”`));
    if (!g) return [hd, h('h3', {textContent: '纯色'}), acts(btn('换一种', () => swap(i, 'bg')), ask)];
    const K = FXE.BGK[g.n] || {}, p = {...FXE.BG0, ...g.o.bgp}, out = [hd, h('h3', {textContent: g.n})], pct = x => Math.round(x * 100);
    const sl = (name, key, lo, hi, st, unit = '', to = x => x, from = x => x) => slide(name, lo, hi, st, r3(to(p[key])), unit, v => bgEdit(id, q => { q[key] = r3(from(v)); }, key));
    const pick = (name, key, opts) => h('label', {className: 'f2'}, name, h('select', {'aria-label': name, onchange: e => { bgEdit(id, q => { q[key] = e.target.value; if (key === 'fade' && e.target.value === '呼吸' && !q.low) q.low = .3; if (key === 'mat' && !e.target.value) q.matk = 1; }); redo(); }}, ...opts.map(([v, t]) => h('option', {value: v, textContent: t, selected: v === p[key]}))));
    if (K.word) { const inp = EDITOR.typed(h('input', {type: 'text', className: 'big', value: g.o.s || '', placeholder: '工作流', maxLength: 20, 'aria-label': '背景文字'}), v => bgEdit(id, (q, e) => { if (v.trim()) e.o.s = v.trim(); else delete e.o.s; }, 's')); out.push(inp, acts(btn('换字体：' + FONTP.name(g.o.font || FONTS.base(ED.doc)), () => bgFont(id)))); }
    const move = [], mat = []; if (K.anim) move.push(sl('动画快慢 倍', 'speed', 0, 4, .1, '0 就是不动，1 是原来的速度'));
    if (K.dirs) move.push(pick(K.own ? '方向' : '流动方向', 'dir', [['', K.own ? '原来的方向' : '不流动'], ...K.dirs.map(d => [d, DIRN[d]])])); if (K.dirs && !K.own && p.dir) move.push(sl('流动速度', 'flow', 10, 400, 5, '每秒走多少像素'));
    if (K.size) out.push(sl(K.word ? '字号 %' : '图案大小 %', 'size', K.size * 100, 250, 5, '', pct, x => x / 100)); if (K.word) out.push(sl('上下位置 %', 'y', -50, 50, 1, '0 是正中间，负数往上', pct, x => x / 100));
    out.push(sl('深浅 %', 'deep', 0, 300, 5, '图案有多明显，100 是原来的样子', pct, x => x / 100)); move.push(pick('透明度变化', 'fade', [['', '不变'], ['淡入', '淡入：慢慢出现'], ['淡出', '淡出：结尾慢慢消失'], ['呼吸', '呼吸：一明一暗']]));
    if (p.fade) move.push(sl(p.fade === '呼吸' ? '一轮 秒' : '用时 秒', 'per', .3, 10, .1), sl('最淡时 %', 'low', 0, 90, 5, '', pct, x => x / 100));
    if ('mat' in FXE.BG0) { mat.push(pick('质感', 'mat', [['', '原来的'], ['哑光', '哑光：细颗粒，不反光'], ['金属', '金属：拉丝，图案像刻上去的'], ['玻璃', '玻璃：透亮，边上有高光']])); if (p.mat) mat.push(sl('质感强弱 %', 'matk', 0, 200, 5, '质感有多明显，100 是标准', pct, x => x / 100)); }
    if (!K.gray) { const col = EDITOR.typed(h('input', {type: 'color', value: p.col || PG().ac, 'aria-label': '图案颜色'}), v => { bgEdit(id, q => { q.col = v; }, 'col'); }); col.onchange = redo; out.push(h('div', {className: 'f2'}, '图案颜色', h('div', {className: 'line', style: 'margin:0'}, col, h('span', {textContent: p.col ? '自己选的' : '跟着配色'}), p.col ? btn('跟着配色', () => { bgEdit(id, q => { q.col = ''; }); redo(); }) : null))); }
    const on = ks => ks.some(k => k in (g.o.bgp || {})); out.push(fold('动态', move, on(['speed', 'dir', 'flow', 'fade', 'per', 'low'])), fold('质感', mat, on(['mat', 'matk'])));
    const others = FXE.bgIds().filter(k => k !== id && FXE.get(k));
    out.push(acts(btn('换一种', () => swap(i, 'bg')), btn('看效果', () => { const [a, b] = FXE.bgSpan(id, now().start + .01); demo(a, Math.min(b, a + 8, D.DUR - .05)); }), btn('恢复默认', () => { bgEdit(id, (q, e) => { for (const k in q) q[k] = FXE.BG0[k]; delete e.o.font; delete e.o.s; }); redo(); }), ask),
      others.length ? acts(btn(`全片底图都用这套（${others.length + 1} 处）`, () => { const g = FXE.get(id), o1 = JSON.stringify(g.o); EDITOR.change(d => { for (const k of others) { const s = k.split('/')[0], base = JSON.parse(JSON.stringify(FXE.origin(s))), l = d.fx[s] || base, e = l.find(x => x.id === k); if (!e) continue; e.n = g.n; e.o = JSON.parse(o1); if (eq(l, FXE.origin(s))) delete d.fx[s]; else d.fx[s] = l; } }); MARKS.toast('全片底图都换成这一套了，按撤销可以退回', '', null, 3500); })) : null,
      h('p', {className: 'note', textContent: (L.length > 1 ? `第 ${L.join('、')} 镜用的是同一张底图，会一起变。` : '') + '只改底图，上面的字和素材不受影响。'}));
    return out;
  }
  async function bgFont(id) { const g = FXE.get(id), b = FONTS.base(ED.doc), cur = g.o.font || b, r = await FONTP.open({title: `底图文字“${g.o.s || '工作流'}”`, text: g.o.s || '工作流', from: cur, cur, others: [], solo: true}); if (!r) return; bgEdit(id, (q, e) => { if (r.id === b) delete e.o.font; else e.o.font = r.id; }); EDITOR.render(); }
  // 几镜共用一处底图，要先走一遍才知道；页面空下来、没在播放时做
  const scan = () => { if (!window.READY || P().playing) return setTimeout(scan, 400); FXE.bgScan(); EDITOR.onframe(P().t, false); if (EDITOR.tab() === 'par' && !$('panel').contains(document.activeElement)) EDITOR.render(); }; setTimeout(scan, 800);
  function fxCard(q) {
    const e = info(q), i = q.shot, s = shotNo(i), t = CN[q.kind], ask = btn('让 AI 改', () => about(`${t}“${q.name}”`, null, [q.a, q.b])), hd = head(t, `第 ${i} 镜`); if (q.kind === 'own') return [hd, h('h3', {textContent: q.name}), h('p', {className: 'note', textContent: '这个动效是为这一镜专门写的，这里调不了，可以让 AI 改。'}), acts(ask)];
    const d = o.drag(q), W1 = e.no.includes('word') || !e.id && e.k === 'out' ? [] : o.words(i), cur = e.o.word || '', out = [hd, h('h3', {textContent: q.name})], redo = () => EDITOR.render();
    if (W1.length) out.push(h('label', {className: 'f2'}, '对准哪个字', h('select', {onchange: x => { edit(q, k => { if (x.target.value) k.o.word = x.target.value; else delete k.o.word; }); redo(); replay(q); }}, h('option', {value: '', textContent: '默认时间'}), ...(cur && !W1.some(w => w.word === cur) ? [{word: cur}] : []).concat(W1).map(w => h('option', {value: w.word, textContent: `念到“${short(w.word)}”`, selected: w.word === cur})))));
    if (['in', 'out', 'cut'].includes(e.k) && !e.no.includes('dur')) out.push(slide('时长 秒', .2, 2.5, .05, r3(e.o.dur || e.d.dur || q.b - q.a), '', v => edit(q, k => { k.o.dur = v; }, 'fxd' + o.idOf(q))));
    if (e.k === 'link') out.push(slide('全程 秒', 1.5, 6, .05, e.o.dur || 3, '', v => edit(q, k => { k.o.dur = v; }, 'fxd' + o.idOf(q))));
    if (e.k === 'text' && !e.no.includes('rate')) out.push(slide('快慢 倍', .5, 3, .05, e.o.rate || e.d.rate || 1, '', v => edit(q, k => { k.o.rate = v; }, 'fxr' + o.idOf(q))));
    if (e.k === 'text' || e.k === 'set') out.push(...fxGlowBox(q));
    if (e.raw) out.push(...textInput(ED.list.find(x => x.text === e.raw) || {text: e.raw, shots: [i]}, i));
    out.push(acts(btn('换一种', () => swap(i, e.k, e.id ? nth(i, e.k, e.id) : FXE.list(i).filter(x => x.k === e.k).findIndex(x => !x.id && eq(x.o, e.o) && x.n === e.n))), btn('看效果', () => replay(q)), btn('去掉', () => { edit(q, (k, l) => l.splice(l.indexOf(k), 1)); TL.select(null); redo(); }), ask), d.why ? h('p', {className: 'note', textContent: d.why}) : h('p', {className: 'note', textContent: '在时间轴上拖动它，会自动对准念到的字' + (d.len ? '；拖右边改' + (e.k === 'text' ? '快慢。' : '时长。') : '。')}));
    return out;
  }
  const replay = q => { const v = find(o.idOf(q)) || q; setTimeout(() => demo(Math.max(0, v.a - .6), Math.min(D.DUR - .05, Math.max(v.b + .8, v.a + 1.5))), 200); };
  function textInput(q, i) {
    const cur = () => ED.doc.texts[q.text] ?? q.text, ot = q.shots.filter(x => x !== i), inp = EDITOR.typed(h('input', {type: 'text', className: 'big', value: cur(), maxLength: 60, 'aria-label': '画面文字', onblur: () => { inp.value = cur(); }}), v => EDITOR.change(d => { if (!v.trim() || v === q.text) delete d.texts[q.text]; else d.texts[q.text] = v; }, 'tx' + q.text));
    return [inp, h('p', {className: 'note', textContent: (ot.length ? `第 ${ot.join('、')} 镜也有这句，会一起变。` : '') + '清空就恢复原文“' + q.text + '”。'})];
  }
  // 质感、发光：get 拿现在的，put 存改动。tag 相同的连续拖动算一步，撤销一次退回去
  o.slide = (...a) => slide(...a);
  // 加材质是另一条路：勾上只出纸的选项，质感和发光收起来（记录还留着，取消勾选就回来）
  const swatch = n => { const v = h('canvas', {width: 132, height: 72}), c = v.getContext('2d'); texReady.catch(() => {}).then(() => { c.scale(.5, .5); fxPapSheet(c, {x: 22, y: 18, w: 220, h: 104}, 160, {...FX_GLOW0, pap: n}); }); return v; };
  const papBox = (g, put, redo, pick) => [h('div', {className: 'paps', role: 'group', 'aria-label': '用哪种纸'}, ...FX_PAPS.map(n => h('button', {type: 'button', title: PAPERS[n].用, 'aria-pressed': g.pap === n, onclick: () => { put({pap: n}); redo(); }}, swatch(n), h('span', {textContent: n})))), pick('纸边', 'cut', Object.entries(FX_PAP_CUT).map(([n, u]) => [n, `${n}：${u}`])), slide('歪几度', -12, 12, 1, g.rot, '0 是摆正', v => put({rot: v}, 'rot'))];
  const glowBox = o.glowBox = (get, put, ok = true, redo = () => EDITOR.render(), papOk = true) => {
    if (typeof FX_GLOW === 'undefined') return []; const g = {...FX_GLOW0, ...get()};
    const pick = (name, key, L) => h('label', {className: 'f2'}, name, h('select', {'aria-label': name, onchange: e => { put({[key]: e.target.value}); redo(); }}, ...L.map(([v, t]) => h('option', {value: v, textContent: t, selected: v === g[key]}))));
    const canPap = typeof fxPapOk !== 'undefined' && papOk, chk = canPap ? [h('label', {className: 'papon'}, h('input', {type: 'checkbox', checked: !!g.pap, onchange: e => { put({pap: e.target.checked ? FX_PAPS.includes(PAPER) ? PAPER : FX_PAPS[0] : ''}); redo(); }}), h('span', {textContent: '加材质'}), h('small', {textContent: '把字放到真纸上'}))] : [];
    if (canPap && g.pap) return [...chk, ...papBox(g, put, redo, pick)];
    const face = typeof FX_FACE === 'undefined' || !ok ? [] : [pick('质感', 'mat', [['', '正常：纯色'], ...Object.entries(FX_FACE).map(([n, u]) => [n, `${n}：${u}`])]), g.mat ? slide('质感强弱 %', 10, 200, 5, Math.round(g.matk * 100), '100 是标准', v => put({matk: v / 100}, 'matk')) : null].filter(Boolean);
    const out = [...chk, ...face, pick('发光', 'way', [['', '不发光'], ...Object.entries(FX_GLOW).map(([n, u]) => [n, `${n}：${u}`])])]; if (!g.way) return out;
    const col = EDITOR.typed(h('input', {type: 'color', value: g.col || PG().pop, 'aria-label': '光的颜色'}), v => put({col: v}, 'c')); col.onchange = redo;
    return [...out, slide('多亮 %', 10, 200, 5, fxGlowPc('k', g.k), '100 是标准', v => put({k: fxGlowV('k', v)}, 'k')), slide('光照多远 %', 20, 200, 5, fxGlowPc('r', g.r), '100 是标准', v => put({r: fxGlowV('r', v)}, 'r')), pick('怎么亮', 'move', Object.entries(FX_GLOW_MOVE).map(([n, u]) => [n, `${n}：${u}`])),
      h('div', {className: 'f2'}, '光的颜色', h('div', {className: 'line', style: 'margin:0'}, col, h('span', {textContent: g.col ? '自己选的' : '自动：深底跟字色，浅底用重点色'}), g.col ? btn('恢复自动', () => { put({col: ''}); redo(); }) : null))];
  };
  const fxGlowBox = q => glowBox(() => (info(q).o || {}).glow, (x, tag) => edit(q, k => { const n = fxGlowSet(k.o.glow, x); if (n) k.o.glow = n; else delete k.o.glow; }, tag && 'glow' + tag + o.idOf(q)), typeof FX_FACE === 'undefined' || fxFaceOk(info(q).k, info(q).n), undefined, typeof fxPapOk !== 'undefined' && fxPapOk(info(q).k, info(q).n));
  function textCard(q, i) {
    const e = FXE.list(i).find(x => x.raw === q.text), fx = e && FXT.list().find(x => o.idOf(x) === e.id);
    return [head('画面文字', `第 ${i} 镜`), ...textInput(q, i), ...(fx ? fxGlowBox(fx) : FXE.setGlow ? glowBox(() => FXE.glow(q.text, i), (x, tag) => EDITOR.change(d => FXE.setGlow(d, q.text, i, x), tag && 'glow' + tag + q.text)) : []), acts(btn('字体、颜色、大小', () => FONTP.item(q.text, i)), fx ? btn('动效：' + e.n, () => EDITOR.one({type: 'fx', id: e.id, shot: i})) : null, btn('让 AI 改', () => about(`“${ED.doc.texts[q.text] ?? q.text}”`)))];
  }
  // 点画面里面由 o.click 收（它要分清点到了什么）；点画面外的空处，小菜单、描边和选中一起取消
  document.addEventListener('pointerdown', e => {
    if (pop && !pop.contains(e.target) && !e.target.closest('#frame')) o.close();
    if (e.target.id === 'stage' && !e.button && TL.sel && !MARKS.busy() && !document.body.classList.contains('pan')) { TL.select(null); if (EDITOR.tab() === 'par') EDITOR.render(); }
  }, true); addEventListener('blur', () => o.close()); addEventListener('resize', () => o.close());
  return o;
})();
