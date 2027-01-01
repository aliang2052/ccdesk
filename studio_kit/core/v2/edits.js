// 修改层：所有手动修改都存在 edits.json，不动 project.json 和 scenes.js。预览和导出读同一份。
'use strict';
const ED = (() => {
  const Q = new URLSearchParams(location.search), EXPORT = Q.has('export');
  const SUB0 = D.subs.map(s => [...s]), subKey = s => `${s[0]}|${s[1]}`;
  const SUBSTYLE = {size: 60, bottom: 92, show: true, box: 'auto'};      // box：字幕黑底，auto = 浅底时加
  const blank = () => ({rev: 0, texts: {}, theme: '', paper: '', skin: '', colors: {}, subs: {}, subStyle: {}, markers: [], audio: {}, fx: {}, base: '', colorsLight: {}, fonts: {}, glows: {}});
  let doc = blank(), src = '', list = [];
  const o = {EXPORT, SUB0, subKey, SUBSTYLE, blank, subStyle: {...SUBSTYLE}, get doc() { return doc; }, get list() { return list; }};
  // 一套配色在深底 / 浅底时的实际颜色。浅底：底、卡片、字、辅色、重点色都换成这套自带的浅底版；色块上的字按对比度挑深或浅
  o.pal = (theme, day) => {
    const p = PALETTES[PALETTES[theme] ? theme : THEME]; if (!day) return p.base === 'light' ? {...p, base: 'dark'} : p; const L = x => [1, 3, 5].reduce((s, i, n) => { const v = parseInt(x.slice(i, i + 2), 16) / 255; return s + [.2126, .7152, .0722][n] * (v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4); }, .05), on = c => L('#FFFFFF') / L(c) >= L(c) / L(p.ink) ? '#FFFFFF' : p.ink;
    return {...p, base: 'dark', day: true, dark: p.light, card: '#FFFFFF', text: p.ink, ink: p.light, accent: p.accentLight, onAccent: on(p.accentLight), pop: p.popLight, onPop: on(p.popLight)};
  };
  // 把一份修改应用到画面：配色 → 画面文字（重新执行 scenes.js）→ 字幕
  o.apply = d => {
    doc = {...blank(), ...d}; FONTS.set(doc); setPaper(PAPERS[doc.paper] ? doc.paper : PAPER0); setSkin(SKINS[doc.skin] ? doc.skin : SKIN0);
    NIGHT = {...o.pal(doc.theme, false), ...doc.colors}; PAL = doc.base === 'light' ? {...o.pal(doc.theme, true), ...doc.colorsLight} : NIGHT;      // 深底、浅底各记各的单独调整
    o.subStyle = {...SUBSTYLE, ...doc.subStyle};
    new Function(src + '\n//# sourceURL=scenes.js')();
    D.subs = SUB0.map(s => { const e = doc.subs[subKey(s)]; return e ? (e.hide ? null : [e.start ?? s[0], e.text ?? s[1], s[2], e.end ?? s[3]]) : s; }).filter(Boolean).sort((a, b) => a[0] - b[0]);
    if (window.READY) kitReady();
  };
  // 用户在面板里加了实物花字：素材到了再画出来。读不到：导出报错，预览提醒
  const kitReady = async () => { const L = [...KIT.kinds(doc)].filter(k => !KIT.ready(k)); if (!L.length) return; try { await Promise.all(L.map(KIT.load)); if (window.player && window.READY) player.refresh(); } catch (e) { if (EXPORT) throw new Error('实物花字素材读不出来：' + e.message); console.warn('实物花字素材读不出来', e); if (window.EDITOR && window.READY) EDITOR.warn('实物花字素材读不出来：' + e.message); } };
  const SNAP = Q.get('snap') ? '?snap=' + encodeURIComponent(Q.get('snap')) : '';      // 导出时读冻结的那一份
  const get = async u => { const r = await fetch(u, {cache: 'no-store'}); if (!r.ok) throw new Error(`${u} 读取失败（${r.status}）`); return r; };
  // 镜头里用到实物花字、实拍地面、老电视才读那几十兆素材（素材在规则文件夹里）。读不到：导出报错，预览照常打开并提醒
  const matReady = async s => { const L = [...KIT.kinds(doc)].map(KIT.load); if (/\b(fxReal|fxSet|fxMove|fxWalk|fxScene|MatLabel)\b/.test(s)) L.push(matLoad()); if (/\b(fxShot|fxMix|fxWalk|fxScene|GND)\b/.test(s)) L.push(gndLoad()); if (/\b(fxScr|scrCut|FXSCR)\b/.test(s)) L.push(scrLoad('lib/screens/')); try { await Promise.all(L); } catch (e) { if (EXPORT) throw new Error('实物花字素材读不出来：' + e.message); console.warn('实物花字素材读不出来', e); } };
  o.reload = async () => { src = await (await get('scenes.js' + SNAP)).text(); await matReady(src); FONTS.scan(src); FXT.reset(); };      // 镜头代码改了以后重新读
  o.load = async () => {
    await o.reload();
    const m = new Map();                                      // 可改的画面文字：scenes.js 里写成 TX('原文', 镜号…) 的都会列出来，单引号双引号都认
    for (const [, s1, s2, n] of src.matchAll(/TX\((?:'([^']*)'|"([^"]*)")((?:,\s*\d+)*)\)/g)) { const s = s1 ?? s2, a = m.get(s) || new Set(); n.split(',').forEach(x => x.trim() && a.add(+x)); m.set(s, a); }
    list = [...m].map(([text, a]) => ({text, shots: [...a]}));
    o.apply(await (await get('api/state' + SNAP)).json()); await kitReady();
  };
  return o;
})();
let NIGHT = PAL;                                             // 深底那套颜色。浅底时，压在视频和录屏上的字、框仍用它
const onVid = fn => { const p = PAL; PAL = NIGHT; try { return fn(); } finally { PAL = p; } };
const TX = s => ED.doc.texts[s] ?? s;
