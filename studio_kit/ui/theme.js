// 界面浅色 / 深色：auto = 跟随电脑，也可通过网址 ?ui=light|dark|auto 或 CCDesk 父页面安全 postMessage 同步。
const UI = (() => {
  const K = 'ui-theme', M = matchMedia('(prefers-color-scheme: light)'), o = {NAMES: {auto: '跟随电脑', light: '浅色', dark: '深色'}, mode: 'auto', onchange: null};
  const Q = new URLSearchParams(location.search);
  const okOrigin = orig => /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(orig);
  const read = () => {
    const q = Q.get('ui');
    if (q && q in o.NAMES) { o.mode = q; return; }
    try { const v = localStorage.getItem(K); o.mode = v in o.NAMES ? v : 'auto'; } catch (_) {}
  };
  const show = () => {
    const v = o.mode === 'auto' ? (M.matches ? 'light' : 'dark') : o.mode;
    if (document.documentElement.dataset.ui === v) return;
    document.documentElement.dataset.ui = v;
    if (o.onchange) o.onchange(v);
  };
  o.set = v => { if (!(v in o.NAMES)) return; o.mode = v; try { localStorage.setItem(K, v); } catch (_) {} show(); };
  M.addEventListener('change', show);
  addEventListener('storage', e => { if (e.key === K || e.key === null) { read(); show(); } });
  addEventListener('message', e => {
    if (!e.data || e.data.type !== 'ccdesk-theme' || !okOrigin(e.origin)) return;
    if (e.data.mode in o.NAMES) o.set(e.data.mode);
  });
  read(); show();
  return o;
})();
