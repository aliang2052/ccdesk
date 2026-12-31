// 换字体的窗口：先给这期推荐的几款，想多看再展开整个字体包。只负责选，写进 edits.json 由调用的地方做。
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
  // {title, text 这句字, from 片子里现在的字体, cur 面板里刚挑过还没存的, others 同款的还有哪些处, solo 新加的花字} → {id, all} 或 null
  o.open = async q => {
    let L; try { L = await get(); } catch (e) { EDITOR.warn('字体清单读不出来：' + e.message); return null; }
    if (dlg) return null;
    return new Promise(done => {
      let pick = null, more = false, cat = '', find = '', busy = false; const faces = new Map(), cur = q.cur || q.from, text = q.text || '花字', short = [...text].slice(0, 14).join('');
      const io = new IntersectionObserver(E => E.forEach(e => { const d = e.target._d; if (e.isIntersecting) show(d, e.target); else drop(d.id + e.target._z); }), {rootMargin: '300px'});
      const drop = k => { const f = faces.get(k); if (f) { document.fonts.delete(f); faces.delete(k); } };
      const show = (d, card) => { const k = d.id + card._z; if (faces.has(k)) return; const f = new FontFace(`PV ${k}`, `url("api/fontfile?f=${encodeURIComponent(d.id)}")`, {weight: '900'}); faces.set(k, f); document.fonts.add(f); const s = card.querySelector('.s'); s.classList.add('wait'); f.load().then(() => s.classList.remove('wait'), () => { s.textContent = '这款打不开'; card.disabled = true; }); };
      const card = (d, z, tag) => { const bad = d.miss(text), c = h('button', {className: 'fcard', type: 'button', 'aria-pressed': pick === d.id, onclick: () => { pick = d.id; paint(); }}, h('span', {className: 's', style: `font-family:"PV ${d.id}${z}",sans-serif`, textContent: short}), h('span', {className: 'n'}, h('b', {textContent: d.n}), d.id === cur ? h('i', {textContent: '现在用的'}) : null, tag ? h('i', {textContent: tag}) : null), bad.length ? h('span', {className: 'bad', textContent: '缺字：' + bad.join(' ')}) : null, d.x ? h('span', {className: 'x', textContent: d.x}) : null); c._d = d; c._z = z; io.observe(c); return c; };
      const top = h('div', {className: 'fgrid big'}), all = h('div', {className: 'fgrid'}), pills = h('div', {className: 'pills'}), inp = h('input', {type: 'search', placeholder: '搜字体名', 'aria-label': '搜字体名', oninput: e => { find = e.target.value.trim().toLowerCase(); grid(); }}), box = h('div', {hidden: true}, h('div', {className: 'line'}, pills, inp), all), moreB = h('button', {onclick: () => { more = true; cat = cat || cats[0]; moreB.hidden = true; box.hidden = false; grid(); box.scrollIntoView({block: 'start', behavior: 'smooth'}); }}), tip = h('p', {className: 'ftip', role: 'status'}), one = h('button', {className: 'pri', onclick: () => end(false)}), alls = h('button', {onclick: () => end(true)});
      const cats = [...new Set(L.list.map(d => d.c))]; moreB.textContent = `更多字体（${L.list.length} 款）`;
      const used = [...FONTS.used()].filter(f => !L.rec.includes(f) && L.by.has(f)); top.append(...L.rec.filter(f => L.by.has(f)).map(f => card(L.by.get(f), '-r', '这期推荐')), ...used.map(f => card(L.by.get(f), '-r', '片子里在用')));
      pills.append(...cats.map(c => h('button', {textContent: c, onclick: () => { cat = c; find = inp.value = ''; grid(); }})));
      function grid() { [...all.children].forEach(c => { io.unobserve(c); drop(c._d.id + c._z); }); const R = L.list.filter(d => find ? d.n.toLowerCase().includes(find) : d.c === cat); all.replaceChildren(...R.map(d => card(d, '-a'))); if (!R.length) all.append(h('p', {className: 'note', textContent: '没有这个名字的字体'})); [...pills.children].forEach(b => b.setAttribute('aria-pressed', !find && b.textContent === cat)); paint(); }
      const n = q.others.length + (q.solo ? 0 : 1);
      function paint() {
        dlg.querySelectorAll('.fcard').forEach(c => c.setAttribute('aria-pressed', c._d.id === pick)); const no = !pick || pick === cur; one.disabled = alls.disabled = no || busy;
        one.textContent = '只换这一处'; alls.textContent = `全片都换（${n} 处）`; alls.hidden = !q.others.length; const T = []; if (no) { tip.textContent = pick ? '现在就是这一款' : '点一款看看'; return; }
        const d = L.by.get(pick), a = d.miss(text), b = d.miss(q.others.map(x => x.now).join('')).filter(c => !a.includes(c)); if (a.length) T.push(`这句缺“${a.join('')}”，会用默认字体顶上，看着不齐`);
        if (q.others.length) T.push(`“全片都换”只换现在用${o.name(q.from)}的花字，别的字体不动` + (b.length ? `；其他花字会缺“${b.slice(0, 12).join('')}”${b.length > 12 ? '等' : ''}` : ''));
        const now = FONTS.used(), kinds = new Set([...now, pick]); if (!now.has(pick) && kinds.size + 1 > 3) T.push(`只换这一处的话，全片会有 ${kinds.size + 1} 种字体（含字幕），建议最多 3 种`); tip.textContent = T.join('。') + (T.length ? '。' : '');
      }
      async function end(every) { busy = true; paint(); try { await api('font', {id: pick}); close({id: pick, all: every}); } catch (e) { busy = false; paint(); tip.textContent = '没换成：' + e.message; } }
      function close(v) { io.disconnect(); [...faces.keys()].forEach(drop); dlg.close(); dlg.remove(); dlg = null; done(v); }
      dlg = h('dialog', {id: 'fontdlg', 'aria-label': '换字体', oncancel: e => { e.preventDefault(); if (!busy) close(null); }}, h('header', {}, h('b', {textContent: '换字体'}), h('span', {textContent: q.title}), h('button', {className: 'mini', textContent: '取消', onclick: () => { if (!busy) close(null); }})), h('div', {className: 'fbody'}, top, moreB, box, L.note ? h('p', {className: 'note', textContent: L.note}) : null), h('footer', {}, tip, alls, one));
      document.body.append(dlg); paint(); dlg.showModal();
    });
  };
  // 参数 → 文字里直接换，马上生效
  o.item = async (text, i) => {
    const q = FONTS.item(text, i); if (!q) return; const r = await o.open({title: `第 ${q.shots.join('、')} 镜“${q.now}”`, text: q.now, from: q.font, others: FONTS.same(q.font).filter(x => x.key !== q.key)}); if (!r) return;
    EDITOR.change(d => { r.all ? FONTS.all(d, q.font, r.id) : FONTS.one(d, q.key, r.id); }); EDITOR.render(); const s = D.shots.find(s => s.i === i); if (s && !(player.t >= s.start && player.t < s.end)) player.seekPaused(s.start + (s.end - s.start) * .7);
  };
  return o;
})();
