// 面板里能直接点的“实物花字、成套花字”。播放器和换动效面板都加载这一份：面板照 f 出输入框，画面照 draw 画，两边看到的一样。
//   KIT[类][名字] = {T 演完几秒, d 默认参数, f 能调什么, full 自己占一屏, dim 默认把画面压暗多少, map 存的参数 → 动效要的参数}
//   f 里每项 [参数, 名称, 类型, 说明]，类型：t 一行字，l 一行一条，r 一行一条、逗号隔开几格，p 一条、逗号隔开几格，n 滑块 [最小, 最大, 步长]
//   天空压字、数字站人后要先抠出人物，面板里做不了，见 fx.js 的 HIDE，由 AI 写在镜头里
'use strict';
const KIT = (() => {
  const EG = '里面是示例，改成你的', LS = '一行一条', XY = d => ({x: 960, y: 540, ...d}), Z = (a, b) => ['size', '大小', 'n', '', [a, b, 2]], NUM = [['num', '数字', 't', '只写数字，单位写在下面'], ['unit', '单位', 't'], ['top', '上面的小字', 't']];
  const real = {
    撕纸人名条: {T: 4, d: {role: '主角', name: '林渊', lines: ['眉上有疤', '话少手快'], x: 420, y: 640, size: 150, rot: -5}, f: [['name', '名字', 't', EG], ['role', '身份', 't'], ['lines', '下面的小字', 'l', LS + '，可以不写'], Z(80, 260)]},
    胶带格纸: {T: 4, dim: .3, d: XY({top: '平均重抽', pre: '只要', num: '6', post: '次', size: 260}), f: [['num', '数字', 't', EG], ['pre', '数字前面', 't'], ['post', '数字后面', 't'], ['top', '上面的小字', 't'], Z(120, 360)], map: o => ({...o, mark: 1})},
    夹子便签: {T: 5.5, dim: .3, d: {seal: '优点', items: [['首帧稳定', '人物长相前后一致'], ['动作听话', '提示词写什么就做什么'], ['改得快', '只重抽坏掉的那一段']], x: 1200, y: 560, size: 70}, f: [['seal', '印章', 't'], ['items', '每一条', 'r', '一行一条：标题，说明'], Z(44, 90)], map: o => ({w: 9.6 * o.size, rot: 4, step: .6, ...o})},
    小票: {T: 5.2, dim: .5, d: {title: '消费单', rows: [['首帧生成', '12 张'], ['视频生成', '18 条'], ['配音', '3 段'], ['重抽', '6 次']], total: '39 次', x: 960, y: 822, size: 50}, f: [['title', '抬头', 't', EG], ['rows', '每一项', 'r', '一行一项：名称，数量'], ['total', '合计', 't'], Z(34, 60)], map: o => ({w: 10.4 * o.size, ...o})},
    吊牌: {T: 4.6, d: {text: '一次成片', back: '重抽 6 次', x: 720, y: 540, size: 140, flip: 1.7}, f: [['text', '正面', 't', EG], ['back', '翻过来', 't', '不写就不翻'], ['flip', '几秒时翻', 'n', '', [.6, 5, .1]], Z(70, 220)]},
    原文高亮: {T: 5.4, dim: .5, d: {lines: ['We ran the same prompt many times before the test, and most clips', 'had to be thrown away. *Once the first frame was fixed, the face, the*', '*clothes and the light stayed the same from one shot to the next.*', 'The rest of the work was mostly waiting and picking.'], zh: '首帧定住，前后就不变样', y: 500}, f: [['lines', '外文原文', 'l', LS + '，要亮的那段两头加 *'], ['zh', '译文', 't']], map: o => ({...o, lines: o.lines.join('').split('*').length > 2 ? o.lines : [`*${o.lines[0].replace(/\*/g, '') || ' '}*`, ...o.lines.slice(1).map(s => s.replace(/\*/g, ''))]})},
    剪字拼贴: {T: 4, d: XY({text: '又抽歪了', y: 760, size: 220}), f: [['text', '文字', 't', EG + '，2–6 个字'], Z(120, 320)]},
    拼贴名签: {T: 4.2, d: XY({text: '首帧定这只手', tag: '动作', y: 760, size: 130}), f: [['text', '名字', 't', EG], ['tag', '小标签', 't'], Z(70, 200)]},
    平色条: {T: 4, d: {lines: [['第', '3', '镜'], ['前后重抽', '6', '次，留下 1 条'], ['单条时长', '5', '秒']], x: 120, y: 620, size: 70}, f: [['lines', '每一行', 'r', '一行一条：前面的字，数字，后面的字'], Z(44, 100)]},
    译文贴纸条: {T: 4.6, full: 1, d: {by: 'Hands-on notes', lines: ['We tried the same prompt again and again,', 'and most of the clips were not usable.', 'Then we fixed the first frame. *It actually works.*', 'The face stays the same from shot to shot,', 'and the hands no longer melt into the sleeve.'], zh: '它真的能用'}, f: [['by', '出处', 't'], ['lines', '外文原文', 'l', LS + '，要贴译文的那句两头加 *'], ['zh', '译文', 't']], map: o => { const L = o.lines.map(s => (s.match(/\*/g) || []).length === 2 ? s : s.replace(/\*/g, '')), i = L.findIndex(s => s.includes('*')); return {...o, lines: i < 0 ? [`*${L[0]}*`, ...L.slice(1)] : L.map((s, j) => j === i ? s : s.replace(/\*/g, '')), hit: Math.max(0, i)}; }},
    传单盖章: {T: 4, dim: .5, d: XY({text: '假的', title: '一键成片', rows: ['不用抽卡', '不用学', '不花钱']}), f: [['title', '传单标题', 't', EG], ['rows', '传单上写的', 'l', LS + '，最多 3 条'], ['text', '印章', 't', '两个字最好看']], map: o => ({...o, rows: o.rows.slice(0, 3)})},
    课本批注: {T: 4.6, full: 1, d: {a: '图生', b: '视频', na: '先给它一张图', nb: '它让图动起来'}, f: [['a', '前半个词', 't', EG], ['na', '前半是什么意思', 't'], ['b', '后半个词', 't'], ['nb', '后半是什么意思', 't']]},
    稿纸改字: {T: 4, full: 1, d: {pre: '靠', a: '运气', b: '首帧', post: '出片'}, f: [['pre', '前面', 't'], ['a', '划掉的', 't', EG], ['b', '改成', 't'], ['post', '后面', 't']]},
    塑料标签机: {T: 4, d: {lines: ['首帧 01', '运镜 缓推'], x: 130, y: 700, size: 90}, f: [['lines', '每条标签', 'l', LS + '，最多 4 条'], Z(60, 130)], map: ({lines, x, y, size}) => ({size, items: lines.slice(0, 4).map((text, i) => ({x: x + (i % 2) * size * .6, y: y + i * size * 1.65, text, rot: i % 2 ? -1.5 : -3, at: i * .7, ...(i % 2 ? {col: '#1E1F22'} : {})}))})},
    机场翻牌: {T: 4, full: 1, d: {text: '2026', top: '', unit: ''}, f: [['text', '数字或短词', 't', EG + '，最多 6 位'], ['top', '上面的小字', 't'], ['unit', '单位', 't']]},
    红笔圈重点: {T: 4, dim: .45, d: {a: '抽卡之前，先定好', key: '首帧', b: '再说别的', x: 210, y: 300, size: 120}, f: [['key', '圈起来的词', 't', EG], ['a', '前半句', 't'], ['b', '后半句', 't'], Z(70, 150)]},
    词典缩写: {T: 4.4, full: 1, d: {title: 'PTZ  /  镜头的三种动法', rows: [['Pan', '左右摇'], ['Tilt', '上下摇'], ['Zoom', '推拉变焦']]}, f: [['title', '抬头', 't'], ['rows', '每个词', 'r', '一行一个：英文，中文']]},
    高低竖排: {T: 4, dim: .25, d: {cols: ['伸手', '够光'], side: '第三镜', x: 560, y: 180, size: 190}, f: [['cols', '竖着的字', 'l', '一行一列，最多 3 列'], ['side', '旁边的小字', 't'], Z(110, 260)]},
    输入框打字: {T: 4.2, full: 1, d: {text: '逆光，少年伸手去够光，镜头慢慢往前推'}, f: [['text', '打的字', 't', EG]]},
    数字压实拍: {T: 4, dim: .35, d: {num: '39', unit: '次', top: '做完这一条，总共重抽', foot: '', x: 130, y: 520, size: 480}, f: [...NUM, ['foot', '下面的小字', 't', '比如数据出处'], Z(240, 640)]},
    数字滚轮: {T: 4, dim: .45, d: {num: '39', unit: '次', top: '一条片子重抽了', x: 240, y: 760, size: 460}, f: [...NUM, Z(240, 600)]},
    数字当窗: {T: 4, full: 1, d: {num: '39', unit: '条', top: '全是同一张图生成的'}, f: NUM, map: (o, env) => ({...o, draw: g => env.pic(g)})},
    数字堆出来: {T: 4.2, full: 1, d: {num: '39', unit: '次', top: '一共重抽', keep: '最后留下这 1 条'}, f: [['num', '数字', 't', '3 到 200 之间'], ...NUM.slice(1), ['keep', '最后一句', 't']], map: (o, env) => ({...o, num: String(Math.max(3, Math.min(200, parseInt(o.num) || 3))), imgs: [env.img]})},
    数字一大一小: {T: 4, dim: .6, d: {a: ['39', '以前要抽'], b: ['6', '定住首帧后'], unit: '次'}, f: [['a', '先出的', 'p', '数字，说明'], ['b', '后出的', 'p', '数字，说明'], ['unit', '单位', 't']]},
    数字冲出画面: {T: 4, dim: .4, d: {num: '39', unit: '次', top: ['只为了', '这一个眼神']}, f: [['num', '数字', 't', EG + '，最多 3 位'], ['unit', '单位', 't'], ['top', '旁边的小字', 'l', LS + '，最多 2 行']]},
  };
  const set = Object.fromEntries(Object.entries(MAT_SET).map(([n, m]) => [n, {T: 4, dim: /天边|日出|填实|落定|故障/.test(n) ? .45 : .25, d: {s: n.startsWith('故障') ? '生成中|生成失败' : '写你的字', x: m.x, y: Math.min(m.y, n.startsWith('升起') ? 800 : 700), size: m.size}, f: [Z(80, 760)]}]));
  for (const k of [real, set]) for (const n in k) { const q = k[n]; if (!q.full) { q.d.dim = q.dim || 0; q.f = [...q.f, ['dim', '四周压暗', 'n', '%', [0, .8, .05]]]; } }
  for (const k of [real, set]) for (const n in k) { k[n].d.speed = 1; k[n].f = [...k[n].f, ['speed', '快慢', 'n', '', [.5, 2, .05]]]; }
  const o = {real, set}; let ok = false, job = null;
  // 素材用到才读：约 6 MB
  o.load = () => job = job || matLoad().then(() => { ok = true; });
  o.ready = () => ok;
  o.kinds = d => new Set(Object.values((d && d.fx) || {}).flat().filter(e => !e.id && o[e.k] && typeof o[e.k] === 'object').map(e => e.k));
  o.has = (k, n) => !!(['real', 'set'].includes(k) && o[k][n]);
  o.full = (k, n) => !!o[k][n].full;
  // env：pic(g) 把这一镜的画面画上去；img 同一画面的画布
  o.draw = (k, n, c, t, p, env) => {
    const K = o[k][n]; if (t <= 0) return; const {word, dim, speed = 1, ...q} = {...K.d, ...p}, u = t * speed;
    if (k === 'set') { const {s, x, y, size} = q, i = s.indexOf('|'); // 字多了自动缩小、往里挪，不出画
      const bad = n.startsWith('故障'), str = bad ? (i < 0 ? `${s}|${s}` : s) : s.slice(i + 1); if (n.startsWith('立字')) return fxSet(n, c, str, u, {x, y, size});
      c.save(); c.font = `${size}px ${MAT_SET[n].font}`; const w0 = Math.max(...str.split('|').map(x => c.measureText(x).width)) || 1, z = Math.min(size, size * 1740 / w0), w = w0 * z / size / 2 + 60; c.restore(); return fxSet(n, c, str, u, {x: clamp(x, w, W - w), y, size: z}); }
    fxReal(n, c, K.map ? K.map(q, env) : q, u);
  };
  // ───────── 换动效面板里的样子（播放器里没有 DEMO）─────────
  if (typeof DEMO !== 'undefined') {
    let err = '';
    const im = DEMO.im, len0 = DEMO.len, draw0 = DEMO.draw, pic = (g, k) => { const i = im[k] || im.a; if (i) fxCover(g, i, 0, 0, W, H); };
    for (const k of ['real', 'set']) DEMO.base[k] = n => ({...o[k][n].d});
    DEMO.len = (k, n, x) => o.has(k, n) ? o[k][n].T / ((x && x.speed) || 1) + 1.4 : len0(k, n, x);
    DEMO.draw = (k, n, c, t, p, q) => {
      if (!o.has(k, n)) return draw0(k, n, c, t, p, q); const now = q && im.s ? 's' : 'a'; c.save();
      try {
        if (!o.ready(k)) { o.load().catch(e => { err = '素材读不出来：' + e.message; }); c.fillStyle = '#17181B'; c.fillRect(0, 0, W, H); fxT(c, err || '正在读素材…', W / 2, H / 2, 60, '#A9ABB0'); return; }
        const K = o[k][n], x = {...K.d, ...p}; pic(c, now); if (x.dim) { c.fillStyle = `rgba(6,8,12,${x.dim * clamp(t / .35)})`; c.fillRect(0, 0, W, H); }
        fxGlow(c, c => o.draw(k, n, c, t - (o.full(k, n) ? 0 : .3), x, {pic: g => pic(g, now), img: im[now]}), k === 'set' && x.glow, t - .3);
      } finally { c.restore(); }
    };
    DEMO.fields = (k, n) => o.has(k, n) ? o[k][n].f : [];
  }
  return o;
})();
