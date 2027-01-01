// 沉淀：AI 从这一期的意见和改动里整理提议，用户勾选、改字，选中的才写进剪辑规则文档。
'use strict';
const LEARN = (() => {
  const o = {}, h = (...a) => EDITOR.h(...a), KINDS = {反复调整: '反复调整的', 教训: '要记住的教训', 动效方案: '动效方案', 效果优化: '还能更好的地方'}, SEEN = 'ccdesk-learn:' + location.host;
  let d = null, at = 0, info = {}, sig = '', busy = false, fails = {}; const picked = new Set(), typed = {};      // typed：改过但还没写进去的字
  const wait = () => d && ['asked', 'doing'].includes(d.st), fresh = () => d ? d.items.filter(x => !x.saved) : [], val = (x, k) => (typed[x.id] || {})[k] ?? (k === 'swap' ? !!x.replaces : x[k]), set = (x, k, v) => { (typed[x.id] = typed[x.id] || {})[k] = v; };
  const seen = v => { try { if (v) localStorage.setItem(SEEN, v); return +localStorage.getItem(SEEN) || 0; } catch (_) { return 0; } };
  async function load() {
    at = Date.now(); try { const n = await EDITOR.api('learn'); if (JSON.stringify(n) === JSON.stringify(d)) return; d = n; const ids = new Set(fresh().map(x => x.id)); [...picked].forEach(i => ids.has(i) || picked.delete(i)); } catch (e) { if (!d) d = {st: 'bad', err: e.message, items: []}; }
    if (EDITOR.tab() === 'learn') EDITOR.render(); else o.badge();
  }
  async function act(b) { if (busy) return null; busy = true; try { const r = await EDITOR.api('learn', b); await load(); return r; } catch (e) { EDITOR.warn(e.message); return null; } finally { busy = false; if (EDITOR.tab() === 'learn') EDITOR.render(); } }
  async function ask() { if (await act({do: 'ask'}) && !info.bound) EDITOR.post({type: 'ccdesk-need-chat', n: 1, why: 'learn'}); }
  async function save() {
    const L = fresh().filter(x => picked.has(x.id)), r = await act({do: 'save', items: L.map(x => ({id: x.id, title: val(x, 'title'), rule: val(x, 'rule'), section: val(x, 'section'), swap: val(x, 'swap')}))}); if (!r) return;
    fails = r.fails; L.forEach(x => { if (!fails[x.id]) delete typed[x.id]; }); const bad = Object.keys(fails).length; EDITOR.render(); if (r.done) MARKS.toast(`${r.done} 条写进剪辑规则了` + (bad ? `，${bad} 条没写成` : ''), '', null, 4000); else EDITOR.warn(`没写成：${Object.values(fails)[0]}`);
  }
  const area = (x, k, name, max) => { const e = h('textarea', {value: val(x, k), maxLength: max, rows: 1, className: 'l' + k, 'aria-label': name, oninput: () => set(x, k, e.value), onkeydown: q => { q.stopPropagation(); if (q.key === 'Enter' && !q.isComposing) q.preventDefault(); }}); return e; };
  function card(x) {
    const old = x.replaces && h('label', {className: 'lold'}, h('input', {type: 'checkbox', checked: val(x, 'swap'), onchange: e => { set(x, 'swap', e.target.checked); EDITOR.render(); }}), h('span', {}, '替换掉旧规则：', h(val(x, 'swap') ? 's' : 'span', {textContent: x.replaces.trim().replace(/^([-*]|\d+\.) /, '').replace(/\*\*/g, '')})));
    const c = h('div', {className: 'card learn' + (picked.has(x.id) ? ' sel' : ''), 'data-id': x.id}, h('input', {type: 'checkbox', className: 'ltick', checked: picked.has(x.id), 'aria-label': '沉淀这一条：' + x.title, onchange: e => { if (e.target.checked) picked.add(x.id); else picked.delete(x.id); c.classList.toggle('sel', e.target.checked); EDITOR.foot(); }}),
      h('div', {className: 'lbody'}, area(x, 'title', '标题', 40), area(x, 'rule', '规则内容', 500), h('p', {className: 'note', textContent: x.why}), ...x.from.map(q => h('p', {className: 'note lfrom', title: q.text, textContent: `意见 ${q.n}：${q.text}`})), old || null,
        x.replaces && val(x, 'swap') ? null : h('label', {className: 'lsec'}, '写到', h('select', {'aria-label': '写到哪一节', onchange: e => set(x, 'section', e.target.value)}, ...d.sections.map(s => h('option', {value: s.no, textContent: `${s.no} ${s.name}`, selected: s.no === val(x, 'section')})))), fails[x.id] ? h('span', {className: 'bad', textContent: '没写成：' + fails[x.id]}) : null));
    return c;
  }
  const kept = x => h('div', {className: 'card done', style: 'cursor:default'}, h('b', {textContent: x.title}), h('p', {textContent: x.rule}), h('div', {className: 'head'}, h('span', {className: 'st ok', textContent: x.saved.old ? '已替换旧规则' : `已写到 ${x.section}`}), h('span', {className: 'grow'}), h('button', {className: 'mini', textContent: '撤回', title: '从规则文档里拿掉这一条' + (x.saved.old ? '，换回旧规则' : ''), disabled: busy, onclick: () => act({do: 'undo', id: x.id})})));
  o.panel = () => {
    if (Date.now() - at > 3000) load(); if (!d) return [h('p', {className: 'note', textContent: '正在读取…'})]; if (d.st === 'bad') return [h('p', {className: 'bad', textContent: d.err})];
    if (d.st === 'ready') seen(d.readyAt); const L = fresh(), K = d.items.filter(x => x.saved), none = !d.count && !d.adjusted, go = (t, c = 'pri') => h('button', {className: c, textContent: t, disabled: busy || none || d.sample || !d.doc, onclick: ask}), late = Date.now() / 1000 - d.at > 900, ob = info.outbox && info.outbox.channel === 'learn' ? info.outbox : null;
    const top = wait() ? h('div', {className: 'lwait'}, h('span', {className: 'st ' + (d.st === 'doing' && !late ? 'busy' : ob && ob.error || late ? 'ask' : 'wait'), textContent: d.st === 'asked' && !info.bound ? '还没选 AI，选好后自动开始' : d.st === 'doing' ? (late ? 'AI 很久没有动静了' : 'AI 正在整理，一般要几分钟') : ob && ob.error || '已发给 AI，等它开始'}),
        h('div', {className: 'line', style: 'margin:0'}, d.st === 'asked' && !info.bound ? h('button', {className: 'pri mini', textContent: '选 AI', onclick: () => EDITOR.post({type: 'ccdesk-need-chat', n: 1, why: 'learn'})}) : late || ob && ['failed', 'overdue'].includes(ob.status) ? go('再发一次', 'pri mini') : null, h('button', {className: 'mini', textContent: '先不整理了', disabled: busy, onclick: () => act({do: 'cancel'})})))
      : d.items.length || d.readyAt ? null : h('div', {className: 'empty'}, h('b', {textContent: '把这期的经验留给下一期'}), h('p', {textContent: 'AI 会回看你提过的意见和自己调过的地方，整理出反复调整的、踩过的坑、好用的动效和还能更好的地方。你勾选的才会写进剪辑规则。'}), go('让 AI 整理'),
        h('p', {className: 'note', style: 'margin-top:12px', textContent: d.sample ? '示例片不能沉淀。' : !d.doc ? '找不到剪辑规则文档。' : none ? '这期还没有提过意见，也没有调整过，暂时没东西可整理。' : `这期有 ${d.count} 条意见、${d.adjusted} 处调整。` + (d.exported ? '' : '导出成片后再整理会更全。')}));
    const lead = !wait() && d.readyAt ? h('p', {className: 'note', textContent: L.length ? '勾上想留下的，字可以直接改。没勾的不会写进规则。' : d.note || (K.length ? '提议都写进规则了。' : 'AI 看完了，这期没有值得沉淀的。')}) : null;
    return [top, lead, ...Object.entries(KINDS).flatMap(([k, n]) => { const v = L.filter(x => x.kind === k); return v.length ? [h('h3', {textContent: n}), ...v.map(card)] : []; }), ...(K.length ? [h('h3', {textContent: '已经写进规则'}), ...K.map(kept)] : []),
      !wait() && d.readyAt ? h('div', {className: 'line', style: 'margin-top:14px'}, h('button', {className: 'mini', textContent: '重新整理', title: '让 AI 再看一遍；没写进规则的提议会换成新的', disabled: busy || none, onclick: ask}), d.doc ? h('button', {className: 'mini', textContent: '看规则文档', onclick: () => act({do: 'open'})}) : null) : null];
  };
  o.foot = () => { const L = fresh(); if (!L.length) return []; const n = L.filter(x => picked.has(x.id)).length, all = n === L.length; return [h('div', {className: 'line', style: 'margin:0'}, h('button', {textContent: all ? '全不选' : '全选', onclick: () => { L.forEach(x => all ? picked.delete(x.id) : picked.add(x.id)); EDITOR.render(); }}), h('button', {className: 'pri', style: 'flex:1;justify-content:center', textContent: busy ? '正在写…' : n ? `写进规则 ${n} 条` : '勾选要留下的', disabled: !n || busy, onclick: save}))]; };
  o.badge = () => { const e = document.querySelector('#tabs [data-k=learn]'), n = info.learn && info.learn.st === 'ready' && info.learn.readyAt > seen() + .001 ? info.learn.n : 0; if (e) e.replaceChildren('沉淀', ...(n ? [h('b', {textContent: n})] : [])); };
  // 每 3 秒跟着连接状态来一次：AI 交回提议时提醒一下
  o.tick = q => {
    const was = info.learn, now = q.learn; if (!now) return; const s = JSON.stringify([now, q.bound, q.outbox && q.outbox.channel === 'learn' ? [q.outbox.status, q.outbox.error] : 0]); info = q; if (s === sig) return; const first = !sig; sig = s;
    if (!first || EDITOR.tab() === 'learn') { load(); if (EDITOR.tab() === 'learn') EDITOR.render(); } o.badge();
    if (was && now.readyAt > was.readyAt && EDITOR.tab() !== 'learn') MARKS.toast(now.n ? `AI 整理好了 ${now.n} 条经验` : 'AI 看完了，这期没有值得沉淀的', '看看', () => { document.getElementById('toast').hidden = true; EDITOR.show('learn'); }, 9000);
  };
  return o;
})();
