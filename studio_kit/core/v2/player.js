// 播放器：声音做主时钟；暂停和拖动时精确跳帧；window.renderAt(t) 给导出用。界面在 editor.js / marks.js / timeline.js
'use strict';
(() => {
  const cv = document.getElementById('c'), ctx = cv.getContext('2d'), au = document.getElementById('mix'), load = document.getElementById('load'), warnEl = document.getElementById('warn');
  const DUR = D.DUR, FPS = D.FPS, ui = () => { if (!ED.EXPORT && window.READY) EDITOR.onframe(tCur, playing); };
  let tCur = 0, playing = false, exporting = false, drawErr = '', loopPlay = false, range = null;
  au.src = D.audio; au.preservesPitch = true;
  function draw(t, clock = null) {
    try { frame(ctx, t); if (drawErr) { drawErr = ''; warnEl.style.display = 'none'; } }
    catch (e) { ctx.reset(); if (drawErr !== e.message) { drawErr = e.message; warnEl.style.display = 'block'; warnEl.textContent = '这一镜画不出来，撤销刚才的修改试试：' + e.message; } }
    E.syncVideos(clock);
  }
  // 拖时间轴时一秒会来几十上百次：每次屏幕刷新最多画一遍，声音等手停下再定位（播放时 play 会按 tCur 重新对准）；补画的两遍也只留最后一次的
  let drew = false, need = false, late = [];
  const paintSeek = () => { drew = true; need = false; draw(tCur); ui(); };
  function seek(t) {
    tCur = E.clamp(t, 0, DUR - 1 / FPS); if (playing) { au.currentTime = tCur; return ui(); }
    E.setMode('seek'); late.forEach(clearTimeout); const again = () => !playing && !exporting && draw(tCur);
    late = [setTimeout(() => { if (!playing) au.currentTime = tCur; again(); }, 120), setTimeout(again, 400)];
    if (drew) need = true; else paintSeek();
  }
  function play(a, b) { range = b ? [a, b] : null; if (range) tCur = a; if (tCur >= DUR - .05) tCur = 0; au.currentTime = tCur; playing = true; E.setMode('play'); au.play().catch(() => {}); ui(); }
  function pause() { if (!playing) return; playing = false; range = null; au.pause(); E.setMode('seek'); tCur = Math.min(au.currentTime, DUR - 1 / FPS); draw(tCur); ui(); }
  function loop() {
    drew = false; if (playing) {
      tCur = Math.min(au.currentTime, DUR); const v = E.shownTime('aroll');
      if (range && tCur >= range[1]) { const [a] = range; pause(); seek(a); }
      else if (au.ended || tCur >= DUR) { pause(); if (loopPlay) { seek(0); play(); } }
      else { draw(v !== null && Math.abs(v - tCur) < .12 ? v : tCur, tCur); ui(); }      // 画面跟着口播真正显示的那一帧走，切镜头不会差一帧
    } else if (!exporting) { if (need) paintSeek(); else if (E.busy()) { drew = true; draw(tCur); } }
    requestAnimationFrame(loop);
  }
  window.renderAt = async t => {                 // 导出和截图：等视频全部跳到位再画最终一遍；画不出来直接报错
    exporting = true; tCur = t; E.setMode('seek'); playing = false; au.pause();
    try { frame(ctx, t); E.syncVideos(); await E.videosSettled(); frame(ctx, t); } finally { exporting = false; } ui(); return true;
  };
  window.player = {
    seek, play, pause, toggle: () => playing ? pause() : play(), refresh: () => { if (!playing) draw(tCur); }, seekPaused: t => { pause(); seek(t); },
    settle: async t => { pause(); await window.renderAt(t); }, speed: r => { au.playbackRate = r; E.setPreviewRate(r); }, loop: v => { loopPlay = v; }, volume: (v, m) => { au.volume = v; au.muted = m; },
    setAudio: url => { if (au.getAttribute('src') === url) return; const was = playing, t = tCur, r = au.playbackRate; au.src = url; au.addEventListener('loadedmetadata', () => { au.playbackRate = r; au.currentTime = was ? tCur : t; if (was && playing) au.play().catch(() => {}); }, {once: true}); },
    get t() { return tCur; }, get playing() { return playing; }, canvas: cv,
  };
  window.CORE_API_VERSION = 1;
  FONTS.onload = () => { if (window.READY && !ED.EXPORT) { ED.apply(ED.doc); player.refresh(); } };
  const preloadFonts = () => {
    const names = [...new Set([...document.fonts].map(f => f.family.replace(/^["']|["']$/g, '')).filter(Boolean))], all = names.map(f => document.fonts.load(`64px "${f}"`));
    return ED.EXPORT ? Promise.all(all) : Promise.allSettled(all);      // 导出时字体读不出来要报错，不能悄悄换成系统字体
  };
  Promise.all([ED.load().then(FONTS.ready), texReady, preloadFonts(), E.loadImages(window.ASSETS || [], (a, b) => { load.textContent = `正在加载素材… ${a} / ${b}`; })])
    .then(async () => { if (!ED.EXPORT) { await FONTP.init(); await EDITOR.init(); } load.style.display = 'none'; window.READY = true; seek(0); requestAnimationFrame(loop);
      E.probeVideos().then(bad => { window.VIDEO_BAD = bad; if (bad.length) { warnEl.style.display = 'block'; warnEl.textContent = `有 ${bad.length} 个视频素材读不出来（${bad.join('、')}），请用 Chrome 打开。`; } }); })
    .catch(e => { window.LOAD_ERROR = String(e.message || e); load.style.display = 'grid'; load.textContent = '打不开：' + window.LOAD_ERROR + '（CCDesk 预览服务未响应，请回到 CCDesk 重新打开这个项目）'; console.error(e); });
  let fc = 0, ft = performance.now(); const fpsEl = document.getElementById('fps');
  (function tick() { fc++; const n = performance.now(); if (n - ft > 1000) { fpsEl.textContent = playing ? `${Math.round(fc * 1000 / (n - ft))} fps` : ''; fc = 0; ft = n; } requestAnimationFrame(tick); })();
})();
