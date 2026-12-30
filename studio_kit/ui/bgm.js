// BGM：放进来的顺序就是使用顺序。用原文件不复制；浏览器给不了路径，后台按“文件名＋大小”找回原位置，找不到再请用户选。
'use strict';
window.BGMP = (() => {
  const o = {}, api = (...a) => EDITOR.api(...a), h = (...a) => EDITOR.h(...a), isAudio = f => f.type.startsWith('audio/') || /\.(mp3|wav|m4a|aac|flac|aiff?|ogg)$/i.test(f.name); let list = [], miss = [], from = -1;
  o.order = () => list.map(q => q.id);
  o.split = fs => [fs.filter(isAudio), fs.filter(f => !isAudio(f))];
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b), take = r => { list = r.list; if (EDITOR.tab() === 'bgm') EDITOR.render(); };
  async function run(body, keep = true) { const was = o.order(); try { const r = await api('bgm', body); miss = r.missing || []; take(r); if (keep && !same(was, o.order())) EDITOR.pushUndo({bgm: was}); } catch (e) { EDITOR.warn(e.message); } }
  o.set = order => run({do: 'set', order}, false);                // 撤销、重做用
  o.load = async () => { try { take(await api('bgm')); } catch (_) {} };
  o.pick = () => run({do: 'pick'});
  o.add = async (fs, at) => { EDITOR.show('bgm'); await run({do: 'drop', at, files: fs.map(f => ({name: f.name, size: f.size}))}); };
  const move = (i, to) => { const L = o.order(), [x] = L.splice(i, 1); L.splice(to > i ? to - 1 : to, 0, x); if (!same(L, o.order())) run({do: 'set', order: L}); };
  o.panel = () => {
    const box = h('div', {className: 'songs'}), spot = e => { const L = [...box.querySelectorAll('.song')], i = L.findIndex(x => { const r = x.getBoundingClientRect(); return e.clientY < r.top || e.clientY < r.bottom && e.clientX < r.left + r.width / 2; }); return i < 0 ? L.length : i; };
    list.forEach((q, i) => box.append(h('span', {className: 'song' + (q.missing ? ' bad' : ''), draggable: true, tabIndex: 0, title: q.missing ? `找不到“${q.name}”的原文件，移除后重新选一次` : q.name + '\n拖动换顺序，或按 ← → 移动', ondragstart: e => { from = i; e.dataTransfer.setData('text/plain', q.name); }, ondragend: () => { from = -1; },
      onkeydown: e => { if (e.target !== e.currentTarget) return; const d = e.key === 'ArrowLeft' ? -1 : e.key === 'ArrowRight' ? 2 : 0; if (d && i + d >= 0 && i + d <= list.length) { e.preventDefault(); e.stopPropagation(); move(i, i + d); } if (e.key === 'Delete' || e.key === 'Backspace') run({do: 'set', order: o.order().filter(x => x !== q.id)}); }},
      h('span', {textContent: q.name}), h('button', {textContent: '✕', title: '移除', 'aria-label': '移除 ' + q.name, onclick: () => run({do: 'set', order: o.order().filter(x => x !== q.id)})}))));
    box.append(h('button', {className: 'add', textContent: list.length ? '＋' : '选择文件，或直接拖进来', 'aria-label': '添加音乐', onclick: o.pick}));
    box.addEventListener('dragover', e => e.preventDefault()); box.addEventListener('drop', e => { e.preventDefault(); e.stopPropagation(); const at = spot(e), fs = [...e.dataTransfer.files]; if (fs.length) { const [a] = o.split(fs); if (a.length) o.add(a, at); if (a.length < fs.length) EDITOR.warn('不是音频的文件没有加入'); } else if (from >= 0) move(from, at); from = -1; });
    return [h('h3', {textContent: 'BGM '}, h('small', {textContent: '按顺序播放，拖动可换序'})), box,
      miss.length ? h('p', {className: 'note bad'}, `没找到“${miss.join('”“')}”在电脑里的位置。`, h('button', {className: 'mini', textContent: '自己选一下', onclick: o.pick})) : null,
      list.length ? h('div', {className: 'line', style: 'margin-top:12px'}, h('button', {className: 'mini', textContent: '让 AI 按这个顺序配乐', title: '每首在哪里切换，由 AI 按内容定', onclick: () => MARKS.quick(`按 BGM 列表的顺序重新配乐：${list.map(q => `《${q.name}》`).join('，再到')}。每首在哪里切换按内容定。`)})) : null];
  };
  return o;
})();
