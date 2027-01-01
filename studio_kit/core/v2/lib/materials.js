// 真材质：像真东西的标签、花字、大数字，和花字配法（2026-12-31 并入，用户说都留）。放在 library.js 之后加载；看效果双击 动效库.html。
//   await matLoad()                              先读素材和字体，全片读一次；默认在本文件旁边的 material/ 里找
//   fxReal(名字, c, {文字、位置…}, 已过秒)         真材质：每种要填什么，看 动效库.html 右边的“写法”
//   fxSet(名字, c, 文字, 已过秒, {x, y, size, …})  花字配法：动作还是库里的花字，字体、位置、大小、重点色已经配好
// 全部只依赖传入的时间，可任意跳帧。离屏画布占 fxL 的 3、4、5 号。素材来源和授权见 material/素材来源.md。
// 原则：字要有出处，先定它印在哪、写在哪、贴在哪，再决定怎么动。一律不画下划线。
const MAT_USE = {
  "real": {
  "撕纸人名条": "人物、角色、品牌出场",
  "胶带格纸": "一句话给出结论数字",
  "夹子便签": "两三条优缺点、清单",
  "小票": "一项一项加起来的钱、次数、时间",
  "吊牌": "价格、产地、身份，说的和真的不一样",
  "原文高亮": "引用外文文件里的一段，边亮边翻译",
  "剪字拼贴": "吐槽、情绪词",
  "拼贴名签": "给画面里的人和东西贴名字",
  "平色条": "两三行带数字的小标题",
  "译文贴纸条": "引用外文原话，整页原文留着",
  "传单盖章": "否定一个说法、下结论",
  "课本批注": "解释一个词的两半各是什么意思",
  "稿纸改字": "推翻旧说法、纠正误会",
  "塑料标签机": "参数名、型号",
  "机场翻牌": "整屏只揭晓一个数：年份、倒计时",
  "红笔圈重点": "一句话里只有一个词要记住",
  "词典缩写": "讲清楚一个缩写",
  "高低竖排": "章节、地点、有情绪的一句",
  "天空压字": "开场、章节大标题，人挡住字的一角",
  "输入框打字": "念提示词、演示怎么写",
  "数字压实拍": "一镜只讲一个数，画面有空的一侧",
  "数字滚轮": "花费、次数、播放量一路涨上去",
  "数字当窗": "数字和画面说的是同一件事",
  "数字堆出来": "真的很多，最后只留下一个",
  "数字站人后": "人物和数字有关：集数、年龄、第几次",
  "数字一大一小": "前后对比、两家对比",
  "数字冲出画面": "全片最重的一个数"
},
  "set": {
  "升起·左下宋体": "平静的一句陈述",
  "落定·泼墨顶满": "一个词砸下来",
  "填实·片头编号": "进度、第几次",
  "扫光·天边刻宋": "希望、转机",
  "合拢·横贯下方": "两方对上、转折",
  "冲入·靠右放大": "提速、节奏突然变快",
  "故障·靠左港黑": "出错、崩掉",
  "错推·左上宋体": "小标题、换话题",
  "翻字·立在地上": "揭晓、轻松一点的段落",
  "聚字·日出泼墨": "从无到有",
  "立字·人物两侧": "人物出场，两边各站两个字"
}
};
const MAT_ONCE = ["剪字拼贴", "传单盖章", "机场翻牌", "数字冲出画面", "落定·泼墨顶满", "聚字·日出泼墨"];
// 字体代号 → material/fonts/ 里的文件。中文名的两款授权不让改字体文件，必须用原文件，不要裁字、转格式、改名
const MAT_FONTS = { LBTitle: "优设标题黑.ttf", LBPen: "千图马克手写体.ttf", LBGang: "LBGang.woff", LBFat: "LBFat.woff", LBSong: "LBSong.woff", LBMing: "LBMing.woff", TXKe: "TXKe.woff", TXCon: "TXCon.woff", TXInk: "TXInk.woff", TXWolf: "TXWolf.woff", MatSerif: "MatSerif.woff" };
const MAT_DIR = new URL("material/", document.currentScript.src).href;
const MatLabel = (() => {
  const S = 1.5, IM = {}, C = {};
  const F = { 名: "LBTitle", 笔: "LBPen", 票: "LBGang", 厚: "LBFat", 宋: "LBSong", 明: "LBMing", 报: 'MatSerif, NotoSerif, "Songti SC", serif' };
  const LIST = ["纸纹_细.jpg", "纸纹_揉皱.jpg", "纸纹_牛皮.jpg", "长尾夹.png", "美纹胶带_1.png", "美纹胶带_2.png", "美纹胶带_4.png", "牛皮胶带_2.png", "牛皮胶带_3.png", "牛皮胶带_4.png", "布基胶带_3.png", "小票机.png", "小票机_前片.png"];
  const load = async (dir) => {
    await Promise.all(LIST.map((n) => new Promise((ok, no) => { const i = new Image(); i.onload = () => { IM[n.replace(/\..*/, "")] = i; ok(); }; i.onerror = () => no(new Error("缺素材 " + n)); i.src = dir + n; })));
    await Promise.all(Object.entries(MAT_FONTS).map(async ([n, file]) => { const f = new FontFace(n, `url("${dir}fonts/${encodeURIComponent(file)}")`, n === "MatSerif" ? { weight: "200 900" } : {}); document.fonts.add(await f.load()); }).concat(document.fonts.load(`40px ${HUA}`, "工")));
  };
  // 一条边的起伏：大弯、小弯、毛刺四层叠起来，比等距折线像真的撕口
  const vn = (x, s) => { const i = Math.floor(x), f = x - i, u = f * f * (3 - 2 * f); return lerp(fxR(i + s), fxR(i + 1 + s), u) * 2 - 1; };
  const rough = (x, s) => vn(x / 170, s) + 0.5 * vn(x / 52, s + 91) + 0.3 * vn(x / 17, s + 173) + 0.2 * vn(x / 5, s + 311) + 0.1 * vn(x / 2, s + 407);
  // 四条边里 tear 写到的是撕的，其余是裁刀切的；grow 是往外多出来的白芯宽度
  const edge = (w, h, seed, tear, amp, grow) => {
    const P = [], g = (x, k) => (grow ? grow * (0.25 + 0.75 * Math.abs(vn(x / 60, seed + k + 700))) + 1.5 * vn(x / 4, seed + k + 800) : 0);
    const off = (x, k, side) => (tear.includes(side) ? amp * rough(x, seed + k) + g(x, k) : 0.6 * vn(x / 90, seed + k));
    for (let x = 0; x <= w; x += 2) P.push([x, -off(x, 0, "上")]);
    for (let y = 0; y <= h; y += 2) P.push([w + off(y, 1000, "右"), y]);
    for (let x = w; x >= 0; x -= 2) P.push([x, h + off(x, 2000, "下")]);
    for (let y = h; y >= 0; y -= 2) P.push([-off(y, 3000, "左"), y]);
    return P;
  };
  const path = (c, P) => { c.beginPath(); P.forEach((p, i) => (i ? c.lineTo(p[0], p[1]) : c.moveTo(p[0], p[1]))); c.closePath(); };
  const tile = (c, n, x, y, w, h, z, a, op = "multiply") => { const i = IM[n]; c.save(); c.globalCompositeOperation = op; c.globalAlpha = a; for (let u = x; u < x + w; u += i.width * z) for (let v = y; v < y + h; v += i.height * z) c.drawImage(i, u, v, i.width * z, i.height * z); c.restore(); };
  const M = 60;   // 四周留边
  // 画一次存起来：图本身一张，影子一张
  let pre = "";   // fxReal 按这一处的文字、大小、配色给缓存加前缀，同名不同内容不会串
  const bake = (key, w, h, draw) => {
    if (!/^(bg|fl[^y])/.test(key)) key = pre + PAPER + key;
    if (C[key]) return C[key];
    const mk = () => Object.assign(document.createElement("canvas"), { width: Math.ceil((w + 2 * M) * S), height: Math.ceil((h + 2 * M) * S) });
    const v = mk(), g = v.getContext("2d"); g.scale(S, S); g.translate(M, M); draw(g);
    const sh = (px) => { const u = mk(), q = u.getContext("2d"); q.filter = `blur(${px * S}px)`; q.drawImage(v, 0, 0); q.filter = "none"; q.globalCompositeOperation = "source-in"; q.fillStyle = "#000"; q.fillRect(0, 0, u.width, u.height); return u; };
    return (C[key] = { v, a: sh(2.5), b: sh(16), w, h });
  };
  // 贴到画面上。lift 0 是贴紧，1 是离开画面：离得越高影子越远越淡（光从左上来）
  const put = (c, B, x, y, { rot = 0, sc = 1, lift = 0, a = 1, near = 0.42, far = 0.34 } = {}) => {
    if (a <= 0) return; const W2 = B.w + 2 * M, H2 = B.h + 2 * M, r = (rot * Math.PI) / 180;
    const one = (im, dx, dy, k) => { c.save(); c.globalAlpha *= k * a; c.translate(x + dx, y + dy); c.rotate(r); c.scale(sc, sc); c.drawImage(im, -W2 / 2, -H2 / 2, W2, H2); c.restore(); };
    one(B.a, 2 + 10 * lift, 3 + 14 * lift, near * (1 - 0.8 * lift)); one(B.b, 7 + 40 * lift, 11 + 60 * lift, far * (1 - 0.35 * lift)); one(B.v, 0, 0, 1);
  };
  // 一张纸：col 纸色，crease 褶皱多深，core 撕口露出的白芯多宽，grid 画不画格子，ink(c) 印在纸上的字
  const lean = (P, w, h, [a, b]) => P.map(([x, y]) => [x, y + (x / w) * ((1 - y / h) * a - (y / h) * b)]);   // 右头上边压下去 a、下边抬起来 b
  const sheet = (g, w, h, { taper = [0, 0], col = "#F3EFE6", seed = 1, tear = "", amp = 7, core = 0, crease = 0, grid = 0, tex = "纸纹_细", grain = 0.9, ink, own } = {}) => {
    const Q = own || !fxTex("细") ? null : fxLab(); if (Q) { col = Q.col; grid = Q.格 ? grid || 30 : 0; } const flat = Q && Q.料 === "纯";   // 纸张效果；own: true 是这张纸有自己的颜色（彩条、传单、整页原文）
    if (core) { g.save(); path(g, lean(edge(w, h, seed, tear, amp, core), w, h, taper)); g.clip(); g.fillStyle = Q ? Q.芯 : "#F7F4EE"; g.fillRect(-M, -M, w + 2 * M, h + 2 * M); if (!flat) tile(g, "纸纹_细", -M, -M, w + 2 * M, h + 2 * M, 0.5, 1); g.restore(); }
    const P = lean(edge(w, h, seed, tear, amp, 0), w, h, taper); g.save(); path(g, P); g.clip();
    g.fillStyle = col; g.fillRect(-M, -M, w + 2 * M, h + 2 * M);
    if (grid) { g.strokeStyle = "rgba(70,95,125,.22)"; g.lineWidth = 1.2; g.beginPath(); for (let x = -M + 9; x < w + M; x += grid) { g.moveTo(x, -M); g.lineTo(x, h + M); } for (let y = -M + 4; y < h + M; y += grid) { g.moveTo(-M, y); g.lineTo(w + M, y); } g.stroke(); }
    if (ink) ink(g);
    if (Q) { fxGrit(g, { x: -M, y: -M, w: w + 2 * M, h: h + 2 * M }, Q.细, Q.料); fxGrit(g, { x: -M, y: -M, w: w + 2 * M, h: h + 2 * M }, Q.皱 * (crease ? 1 : 0.35), "皱"); } else tile(g, tex, -M, -M, w + 2 * M, h + 2 * M, 0.7, grain);                                  // 纹理盖在字上面，字才像印进去的
    if (crease && !Q) tile(g, "纸纹_揉皱", -M - seed * 7, -M - seed * 5, w + 3 * M + seed * 7, h + 3 * M + seed * 5, 0.95, crease);
    if (!flat) { const q = g.createLinearGradient(0, 0, w, h); q.addColorStop(0, "rgba(255,255,255,.10)"); q.addColorStop(0.5, "rgba(255,255,255,0)"); q.addColorStop(1, "rgba(0,0,0,.10)"); g.fillStyle = q; g.fillRect(-M, -M, w + 2 * M, h + 2 * M); }
    if (core) { g.strokeStyle = "rgba(0,0,0,.22)"; g.lineWidth = 1.6; path(g, P); g.stroke(); }
    g.restore();
  };
  const tx = (g, s, x, y, z, col, f, al = "left", wt = "") => { g.font = `${wt} ${z}px ${f}`; g.textAlign = al; g.textBaseline = "middle"; g.fillStyle = col; g.fillText(s, x, y); return g.measureText(s).width; };
  const mw = (s, z, f, wt = "") => { const g = (C._m = C._m || document.createElement("canvas").getContext("2d")); g.font = `${wt} ${z}px ${f}`; return g.measureText(s).width; };
  // 字距按字挤一点：标题类收 3%
  const tight = (g, s, x, y, z, col, f, k = -0.03, wt = "") => { for (const h of s) { tx(g, h, x, y, z, col, f, "left", wt); x += mw(h, z, f, wt) + z * k; } return x; };
  const tw = (s, z, f, k = -0.03, wt = "") => [...s].reduce((a, h) => a + mw(h, z, f, wt) + z * k, 0) - z * k;
  // 一行里大小不一的字，底边对齐、挨着排：[[字, 字号, 颜色, 字体, 和前一段的间隔], ...]，返回右端
  const line = (g, x, base, A) => { A.forEach(([s, z, col, f, gap = 0]) => { x += gap; for (const h of s) { g.font = `${z}px ${f}`; g.textAlign = "left"; g.textBaseline = "alphabetic"; g.fillStyle = col; g.fillText(h, x, base + (/[\x00-\xff]/.test(h) ? z * 0.035 : 0)); x += mw(h, z, f) - z * 0.035; } }); return x; };
  // 胶带：真胶带照片。先按下一头再抹到另一头；tint 可换颜色，默认是美纹纸的米黄
  const tape = (c, n, x, y, w, rot, k, { h, tint = "#EADBB0", a = 0.93 } = {}) => {
    if (k <= 0) return; const i = IM[n], hh = h || (w * i.height) / i.width;
    const B = bake(`t${n}${w}${hh}${tint}`, w, hh, (g) => { g.drawImage(i, 0, 0, w, hh); if (tint) { g.globalCompositeOperation = "source-atop"; g.globalAlpha = 0.78; g.fillStyle = tint; g.fillRect(-M, -M, w + 2 * M, hh + 2 * M); g.globalCompositeOperation = "multiply"; g.globalAlpha = 0.9; g.filter = "grayscale(1) brightness(1.62) contrast(1.35)"; g.drawImage(i, 0, 0, w, hh); g.filter = "none"; g.globalCompositeOperation = "destination-in"; g.globalAlpha = 1; g.drawImage(i, 0, 0, w, hh); } });
    c.save(); c.translate(x, y); c.rotate((rot * Math.PI) / 180); c.beginPath(); c.rect(-w / 2 - M, -hh / 2 - M, (w + 2 * M) * k, hh + 2 * M); c.clip(); c.rotate((-rot * Math.PI) / 180); put(c, B, 0, 0, { rot, a, near: 0.3, far: 0.12 }); c.restore();
  };
  // 拍下来：从高处落到画面上，影子由远变近，落定时轻轻一沉，不弹
  const slap = (t, d = 0.34) => { const k = clamp(t / d), e = 1 - Math.pow(1 - k, 3); return { k, lift: 1 - e, sc: lerp(1.22, 1, e) * (1 - 0.012 * Math.sin(Math.PI * clamp((t - d) / 0.16))), a: clamp(t / 0.07) }; };
  const out = {};

  // 1 撕纸人名条：身份小、名字大，同一行底边对齐，把彩条撑满；说明小字一行比一行往右错。w 写宽一点，右头才伸得到人物身后
  out.撕纸人名条 = (c, o, t) => {
    if (t < 0) return; const { x, y, name, role = "", lines = [], size: z = 150, col = PG().pop, rot = -7, from = 1 } = o, a = z * 0.56, s2 = z * 0.3, pl = z * (o.tuck ?? 0.4), w = Math.max(tw(role, a, F.名) + tw(name, z, F.名) + pl + z * 0.7, o.w || 0), h = z * 1.04, n = lines.length, h2 = n * s2 * 1.28 + z * 0.16;
    const B = bake(`n2${name}${lines}${z}${w}`, w * 0.97, h2 + z * 0.4, (g) => sheet(g, w * 0.97, h2 + z * 0.4, { col: "#D9DADB", seed: 23, tear: "上下右", amp: 9, core: 13, crease: 0.6, taper: [0, z * 0.12], ink: (g) => lines.forEach((l, i) => line(g, pl + z * (0.1 + 0.2 * i), z * 0.4 + s2 * (1.0 + i * 1.28), [[l, s2, "#1A1918", F.名]])) }));
    const A = bake(`n1${name}${role}${z}${col}${w}`, w, h, (g) => sheet(g, w, h, { own: true, col, seed: 7, tear: "上下右", amp: 8, core: 15, crease: 0.6, taper: [-z * 0.1, 0], ink: (g) => line(g, pl, h * 0.86, [[role, a, "#171513", F.名], [name, z, "#171513", F.名, z * 0.07]]) }));
    const e = (d) => ease.outExpo(clamp((t - d) / 0.7)), go = (d) => from * -(w + 200) * (1 - e(d)), r = (rot * Math.PI) / 180, mv = (B, d, dy, rr) => { const q = go(d); put(c, B, x + q * Math.cos(r) - dy * Math.sin(r), y + q * Math.sin(r) + dy * Math.cos(r), { rot: rot + rr, a: t >= d ? 1 : 0 }); };
    if (n) mv(B, 0.16, h * 0.5 + h2 * 0.5 - z * 0.1, 0.9); mv(A, 0, 0, 0);
  };

  // 2 胶带贴格纸：一个结论数字。字左对齐成一块，三档大小，行距咬紧；纸是扁长条，右头收窄；字是正的，歪的是纸边和胶带。空白留在右边，mark 是压在右下角纸边上的小贴片
  out.胶带格纸 = (c, o, t) => {
    if (t < 0) return; const { x, y, pre = "", num, post = "", top = "", size: z = 300, col = "#C1122F", rot = 0, mark } = o, a1 = z * 0.5, a2 = z * 0.6, K = "#111113", R = [[pre, a2, K, HUA], [num, z, col, HUA, z * 0.05], [post, a2, K, HUA, z * 0.03]], C0 = (C._l = C._l || document.createElement("canvas").getContext("2d")), wr = Math.max(line(C0, 0, 0, R), tw(top, a1, HUA)), pl = z * 0.55, w = wr + pl + z * 0.85, b1 = z * 0.68, b2 = z * (top ? 1.5 : 0.95), h = b2 + z * 0.34;
    const B = bake(`g${pre}${num}${post}${top}${z}`, w, h, (g) => sheet(g, w, h, { col: "#FAFAF8", seed: 41, tear: "上下", amp: 10, core: 8, crease: 0.12, grid: z * 0.105, taper: [z * 0.24, z * 0.05], ink: (g) => { if (top) line(g, pl, b1, [[top, a1, K, HUA]]); line(g, pl, b2, R); } }));
    const s = slap(t), P = (u, v) => [x + u, y + v]; put(c, B, x, y, { rot: rot + 6 * s.lift, sc: s.sc, lift: s.lift, a: s.a });
    const tk = (d) => ease.out(clamp((t - d) / 0.16)); tape(c, "美纹胶带_2", ...P(-w * 0.465, h * 0.36), z * 0.92, 37, tk(0.46), { h: z * 0.2, tint: "#E4DDA6" }); tape(c, "美纹胶带_4", ...P(w * 0.45, -h * 0.27), z * 0.92, 37, tk(0.62), { h: z * 0.21, tint: "#E4DDA6" });
    if (mark) { const q = slap(t - 0.85, 0.22), m = z * 0.5, D = bake(`gm${m}`, m, m, (g) => { const u = m / 2, arc = (lw, cc) => { g.strokeStyle = g.fillStyle = cc; g.lineWidth = lw; g.lineJoin = "round"; g.beginPath(); g.arc(u, u, m * 0.3, -0.5, 4.5); g.stroke(); const px = u + m * 0.3 * Math.cos(-0.5), py = u + m * 0.3 * Math.sin(-0.5); g.beginPath(); g.moveTo(px - m * 0.2, py - m * 0.02); g.lineTo(px + m * 0.17, py - m * 0.22); g.lineTo(px + m * 0.13, py + m * 0.2); g.closePath(); g.fill(); if (lw > m * 0.18) { g.lineWidth = m * 0.09; g.stroke(); } }; arc(m * 0.25, "#15120A"); arc(m * 0.16, "#F6C21C"); }); if (t > 0.85) put(c, D, ...P(w * 0.4, h * 0.42), { rot: -12 + 60 * q.lift, sc: q.sc, lift: q.lift, a: q.a }); }
  };

  // 盖章用：印泥不匀，边上缺一点
  const stamp = (c, s, x, y, z, rot, t, col = "#C8242F") => {
    if (t < 0) return; const w = mw(s, z, HUA) + z * 0.7, h = z * 1.5, B = bake(`s${s}${z}${col}`, w, h, (g) => { g.strokeStyle = col; g.lineWidth = z * 0.09; g.strokeRect(z * 0.06, z * 0.06, w - z * 0.12, h - z * 0.12); g.lineWidth = z * 0.025; g.strokeRect(z * 0.17, z * 0.17, w - z * 0.34, h - z * 0.34); tx(g, s, w / 2, h * 0.53, z, col, HUA, "center"); g.globalCompositeOperation = "destination-out"; for (let i = 0; i < 900; i++) { const q = fxR(i * 3 + 5), u = fxR(i + 77) * w, v = fxR(i + 991) * h, m = 0.5 + 0.5 * vn(u / 40 + v / 55, 5); g.globalAlpha = 0.25 + 0.6 * m; g.beginPath(); g.ellipse(u, v, 0.4 + 2.6 * q * q * q * (0.4 + m), 0.4 + 1.6 * q * q, q * 6, 0, 7); g.fill(); } });
    const k = clamp(t / 0.13), W2 = w + 2 * M, H2 = h + 2 * M; fxAt(c, x, y, (c) => { c.globalAlpha *= 0.9 * k; c.globalCompositeOperation = "multiply"; c.drawImage(B.v, x - W2 / 2, y - H2 / 2, W2, H2); }, lerp(1.7, 1, k * k), lerp(1.7, 1, k * k), rot);
  };

  // 卷角的纸：左上和右下两个角往里卷，露出更亮的背面，卷起的地方压一道弧形影子。x / y 是纸中心，U 是卷角沿上边占多长，k 卷起多少（0 平，1 卷好），每帧现画，所以能跟着纸一起动
  const curlSheet = (c, B, x, y, w, h, U, k) => {
    const u = Math.max(0.02, k) * U, out = (sx, first) => { const X = (v) => sx * (v - w / 2), Y = (v) => sx * (v - h / 2); first ? c.moveTo(X(0), Y(h * 0.5)) : c.lineTo(X(0), Y(h * 0.5)); c.lineTo(X(0), Y(u * 0.36)); c.quadraticCurveTo(X(0), Y(u * 0.275), X(u * 0.06), Y(u * 0.252)); c.lineTo(X(u * 0.58), Y(u * 0.055)); c.quadraticCurveTo(X(u * 0.726), Y(0), X(u * 1.05), Y(0)); };
    const shape = () => { c.beginPath(); out(1, true); c.lineTo(w / 2, -h / 2); out(-1, false); c.lineTo(-w / 2, h / 2); c.closePath(); }, m = c.getTransform(), q = Math.hypot(m.a, m.b);
    c.save(); c.translate(x, y); c.fillStyle = "#FBF9F1"; [[34, 10, 16, 0.42], [5, 2, 3, 0.45]].forEach(([b, dx, dy, a]) => { c.shadowColor = `rgba(0,0,0,${a})`; c.shadowBlur = b * q; c.shadowOffsetX = dx * q; c.shadowOffsetY = dy * q; shape(); c.fill(); }); c.shadowColor = "transparent";
    shape(); c.clip(); c.drawImage(B.v, -w / 2 - M, -h / 2 - M, w + 2 * M, h + 2 * M);
    [0, Math.PI].forEach((a) => { c.save(); c.rotate(a); c.translate(-w / 2, -h / 2);
      const blob = (cx, cy, rx, ry, rot, al) => { c.save(); c.translate(cx * u, cy * u); c.rotate(rot); c.scale(rx * u, ry * u); const g = c.createRadialGradient(0, 0, 0, 0, 0, 1); g.addColorStop(0, `rgba(196,176,130,${al})`); g.addColorStop(0.45, `rgba(208,190,150,${al * 0.5})`); g.addColorStop(1, "rgba(225,212,180,0)"); c.fillStyle = g; c.globalCompositeOperation = "multiply"; c.fillRect(-1, -1, 2, 2); c.restore(); };
      blob(0.52, 0.13, 0.62, 0.26, -0.36, 0.85); blob(0.04, 0.32, 0.3, 0.17, -0.1, 0.6);
      const flap = () => { c.beginPath(); c.moveTo(u * 0.05, u * 0.256); c.quadraticCurveTo(u * 0.17, u * 0.235, u * 0.285, u * 0.325); c.quadraticCurveTo(u * 0.36, u * 0.15, u * 0.59, u * 0.051); c.closePath(); };
      const s = a ? -1 : 1; c.shadowColor = "rgba(95,80,40,.45)"; c.shadowBlur = u * 0.07 * q; c.shadowOffsetX = s * u * 0.012 * q; c.shadowOffsetY = s * u * 0.025 * q; const g = c.createLinearGradient(u * 0.3, u * 0.15, u * 0.35, u * 0.29); g.addColorStop(0, "#EDE7D2"); g.addColorStop(0.45, "#FBF8EC"); g.addColorStop(1, "#FFFFFB"); c.fillStyle = g; flap(); c.fill(); c.shadowColor = "transparent"; c.restore(); });
    c.restore();
  };

  // 3 夹子便签：两三条优缺点。纸从上面垂下来，夹子夹住，盖一个章
  out.夹子便签 = (c, o, t) => {
    if (t < 0) return; const { x, y, items, seal = "", size: z = 60, w = 760, rot = 3, step = 0.5 } = o, lh = z * 2.2, h = items.length * lh + z * 1.45;
    const n = items.length, vis = (i) => clamp((t - 0.6 - i * step) / 0.35), B = bake(`c${w}${h}`, w, h, (g) => sheet(g, w, h, { col: "#FCFAF3", seed: 61, amp: 0, grain: 0.35 }));
    const e = ease.outExpo(clamp(t / 0.65)), sw = 2.6 * Math.exp(-3.2 * t) * Math.sin(7 * t);
    fxAt(c, x, y - h / 2, (c) => {
      curlSheet(c, B, x, y, w, h, z * 3.1, ease.io(clamp((t - 0.12) / 0.55)) * (1 + 0.16 * Math.exp(-3 * t) * Math.sin(9 * t)) + 0.012 * Math.sin(1.4 * t));
      items.forEach(([a, b], i) => { const k = vis(i); if (k <= 0) return; const X = x - w / 2 + z * 0.62, Y = y - h / 2 + z * 1.68 + i * lh; fxClip(c, X - 10, Y - z, (w - z) * ease.io(k) + 10, z * 2.5, (c) => { c.save(); c.globalCompositeOperation = "multiply"; tx(c, String(i + 1), X + z * 0.82, Y, z * 1.4, "#C8242F", F.名, "right"); tx(c, a, X + z * 0.95, Y, z, "#1F2A3A", HUA); if (b) tx(c, b, X + z * 0.97, Y + z * 0.94, z * 0.68, "#2C3542", '"PuHuiMedium", ' + HUA); c.restore(); }); });
      if (seal) stamp(c, seal, x + w / 2 - z * 0.95, y - h / 2 + z * 1.2, z * 1.12, 11, t - 0.6 - n * step - 0.25);
      const i = IM.长尾夹, ch = z * 3.6, cw = (ch * i.width) / i.height, K = bake(`k${ch}`, cw, ch, (g) => { g.filter = "contrast(.92) brightness(1.5)"; g.drawImage(i, 0, 0, cw, ch); }); put(c, K, x, y - h / 2 - ch * 0.28);
    }, 1, 1, rot + sw);
    if (e < 1) return;
  };

  // 4 小票：一项一项加起来的钱、次数。小票机从下面升上来，纸从出纸口一格一格打出来，抬头先出来、合计最后出来；打完撕下来歪一点，再划圈
  //   x 是出纸口中间，y 是出纸口高度。机身分两层，纸夹在中间：先画整机，再画纸，最后画纸前面的机身和撕纸刀
  out.小票 = (c, o, t) => {
    if (t < 0) return; const { x, y: sy, title, rows, total, size: z = 38, w = 470, rot = -2.5, T = 2, t0 = 0.55 } = o, end = z * (3.95 + rows.length * 1.16), h = end + z * 4.6;
    const B = bake(`r${title}${total}${z}${rows.length}`, w, h, (g) => {
      const zig = 13, P = [[0, 0]]; for (let u = 0; u < w; u += zig) P.push([u + zig / 2, -7], [Math.min(w, u + zig), 0]); for (let u = w; u > 0; u -= zig) P.push([u - zig / 2, h + 7], [Math.max(0, u - zig), h]);
      g.save(); path(g, P); g.clip(); g.fillStyle = "#F5F5F3"; g.fillRect(-20, -20, w + 40, h + 40); const K = "#26272B", L = z * 0.8, R = w - z * 0.8, dash = (v) => { g.strokeStyle = K; g.lineWidth = 2; g.setLineDash([9, 7]); g.beginPath(); g.moveTo(L, v); g.lineTo(R, v); g.stroke(); g.setLineDash([]); };
      tx(g, title, w / 2, z * 1.15, z * 1.15, K, F.票, "center"); tx(g, "* * * * *", w / 2, z * 2.05, z * 0.6, K, F.票, "center"); dash(z * 2.55); tx(g, "项目", L, z * 3.05, z * 0.6, K, F.票); tx(g, "数量", R, z * 3.05, z * 0.6, K, F.票, "right");
      rows.forEach(([a, b], i) => { const v = z * 4 + i * z * 1.16; tx(g, a, L, v, z * 0.86, K, F.票); tx(g, b, R, v, z * 0.86, K, F.票, "right"); }); dash(end); tx(g, "合计", L, end + z * 1.5, z * 0.86, K, F.票); line(g, R - tw(total, z * 2, HUA, -0.035), end + z * 1.98, [[total, z * 2, "#151517", HUA]]);
      tx(g, "THANK YOU!", w / 2, end + z * 3.0, z * 0.5, K, HUA, "center"); let u = L; for (let i = 0; u < R; i++) { const q = 2 + Math.floor(fxR(i + 9) * 4) * 1.6; if (i % 2 === 0) { g.fillStyle = K; g.fillRect(u, end + z * 3.4, Math.min(q, R - u), z * 0.75); } u += q; }
      for (let i = 0; i < 26; i++) { g.fillStyle = `rgba(245,245,243,${0.12 + 0.35 * fxR(i)})`; g.fillRect(fxR(i + 40) * w, 0, 1.2 + fxR(i + 80) * 2, h); }   // 热敏打印头掉的细白线
      tile(g, "纸纹_细", 0, 0, w, h, 0.5, 0.5); tile(g, "纸纹_揉皱", -80, -300, w + 90, h + 310, 1.5, 0.07); const q = g.createLinearGradient(0, 0, w, 0); q.addColorStop(0, "rgba(0,0,0,.13)"); q.addColorStop(0.16, "rgba(255,255,255,.12)"); q.addColorStop(0.8, "rgba(0,0,0,0)"); q.addColorStop(1, "rgba(0,0,0,.12)"); g.fillStyle = q; g.fillRect(0, 0, w, h); g.restore();
    });
    const N = rows.length + 7, tp = t - t0, k = clamp(tp / T) * N, st = tp <= 0 ? 0 : Math.min(N, Math.floor(k) + ease.out(clamp((k % 1) / 0.55))) / N, on = tp > 0 && tp < T, r0 = ease.outExpo(clamp((tp - T - 0.2) / 0.5));
    const q = w / 562, dn = (1 - ease.outExpo(clamp(t / 0.6))) * 560, jx = on ? Math.sin(t * 170) * 0.9 : 0, jy = on && k % 1 < 0.55 ? 1.2 : 0, MW = 1600 * q, MH = 1200 * q, mx = x - 800 * q + jx, my = sy - 366 * q + dn + jy, up = z * 0.95 * r0, y = sy + h / 2 - h * st - up;   // 562、800、366 是渲染图里纸宽和出纸口的位置
    const dk = (n) => C[n + "暗"] || (C[n + "暗"] = (() => { const v = Object.assign(document.createElement("canvas"), { width: 1600, height: 1200 }), g = v.getContext("2d"); g.filter = "brightness(.62) contrast(1.12)"; g.drawImage(IM[n], 0, 0); return v; })());   // 机身压暗，别抢纸
    c.drawImage(dk("小票机"), mx, my, MW, MH);
    if (st > 0) { c.save(); c.beginPath(); c.rect(0, -H, W, H + sy + jy + 8 * q); c.clip(); put(c, B, x + jx * 0.6, y, { rot: rot * r0, lift: 0.14 * r0, near: 0.5 }); if (r0 < 1) { const g = c.createLinearGradient(0, sy - 80 * q, 0, sy); g.addColorStop(0, "rgba(10,11,14,0)"); g.addColorStop(1, "rgba(10,11,14,.5)"); c.globalAlpha *= 1 - r0; c.fillStyle = g; c.fillRect(x - w / 2, Math.max(sy - 80 * q, y - h / 2), w, 90 * q); } c.restore(); }
    c.drawImage(dk("小票机_前片"), mx, my, MW, MH);
    if (on) { const lx = mx + 997 * q, ly = my + 523 * q, a = 0.35 + 0.35 * Math.sin(t * 22); c.save(); c.globalCompositeOperation = "screen"; const g = c.createRadialGradient(lx, ly, 0, lx, ly, 46 * q); g.addColorStop(0, `rgba(70,255,130,${a})`); g.addColorStop(1, "rgba(70,255,130,0)"); c.fillStyle = g; c.fillRect(lx - 60, ly - 60, 120, 120); c.restore(); }
    if (o.circle !== false) { const q = ease.io(clamp((tp - T - 0.65) / 0.45)), r = (rot * Math.PI) / 180, v = end + z * 1.3 - h / 2, cw = tw(total, z * 2, HUA) / 2, u = w / 2 - z * 0.8 - cw, cx = x + u * Math.cos(r) - v * Math.sin(r), cy = y + u * Math.sin(r) + v * Math.cos(r); if (q > 0) { c.save(); c.strokeStyle = "#D3202C"; c.lineCap = "round"; for (let i = 0; i < 90 * q; i++) { const a = -2.4 + (i / 90) * 7.1, b = -2.4 + ((i + 1.2) / 90) * 7.1, f = (a) => [cx + (cw + z * 0.42 + a * 1.6) * Math.cos(a), cy + (z * 1.2 + a * 1.4) * Math.sin(a)]; c.lineWidth = 6 + 2.2 * Math.sin(a * 1.3); c.beginPath(); c.moveTo(...f(a)); c.lineTo(...f(b)); c.stroke(); } c.restore(); } }
  };

  // 5 吊牌：产地、价格、身份。牌子横着，孔在左头，绳圈套在它说的那样东西上；白底框贴着字，黑字撑满。写 back 就在 flip 秒翻过来换字。x / y 是孔的位置
  out.吊牌 = (c, o, t) => {
    if (t < 0) return; const { x, y, text, back, flip = 1.6, size: z = 84, col = "#C1122F", seed = 0, rot = -3 } = o, tx0 = z * 0.86, w = Math.max(tw(text, z, HUA), back ? tw(back, z, HUA) : 0) + tx0 + z * 0.42, h = z * 1.62, hx = z * 0.36;
    const mk = (s, k) => bake(`p${s}${z}${col}${w}`, w, h, (g) => { const u = z * 0.36; g.save(); g.beginPath(); g.moveTo(u, 0); g.lineTo(w - 14, 0); g.quadraticCurveTo(w, 0, w, 14); g.lineTo(w, h - 14); g.quadraticCurveTo(w, h, w - 14, h); g.lineTo(u, h); g.lineTo(0, h - u); g.lineTo(0, u); g.closePath(); g.moveTo(hx + 12, h / 2); g.arc(hx, h / 2, 12, 0, 7, true); g.clip("evenodd"); g.fillStyle = "#C6A276"; g.fillRect(0, 0, w, h); tile(g, "纸纹_牛皮", 0, 0, w, h, 0.6, 0.9); g.fillStyle = "#FBFAF6"; g.beginPath(); g.roundRect(z * 0.66, z * 0.14, w - z * 0.8, h - z * 0.28, 10); g.fill(); const ww = tw(s, z, HUA, -0.035); line(g, z * 0.66 + (w - z * 0.8 - ww) / 2, h * 0.5 + z * 0.36, [[s, z, k ? col : "#111113", HUA]]); tile(g, "纸纹_细", 0, 0, w, h, 0.45, 0.8); const q = g.createLinearGradient(0, 0, w, h); q.addColorStop(0, "rgba(255,255,255,.12)"); q.addColorStop(1, "rgba(0,0,0,.12)"); g.fillStyle = q; g.fillRect(0, 0, w, h); g.restore(); g.strokeStyle = "#8D7340"; g.lineWidth = 6; g.beginPath(); g.arc(hx, h / 2, 14, 0, 7); g.stroke(); });
    const p = slap(t, 0.32), tf = back ? t - flip : -1, sw = 7 * Math.exp(-2.4 * t) * Math.sin(8 * t + seed) + (tf > 0 ? 3 * Math.exp(-2.6 * tf) * Math.sin(8 * tf) : 0), k = back ? ease.io(clamp(tf / 0.42)) : 0, sy = Math.cos(k * Math.PI), B = mk(k > 0.5 ? back : text, k > 0.5), lp = clamp((t - 0.05) / 0.3);
    const rope = (dy, cc, lw) => { c.save(); c.strokeStyle = cc; c.lineWidth = lw; c.lineCap = "round"; c.beginPath(); c.moveTo(x, y + dy); c.bezierCurveTo(x - z * 0.7, y - z * 0.75 + dy, x - z * 1.75, y - z * 0.5 + dy, x - z * 1.65, y + z * 0.12 + dy); c.bezierCurveTo(x - z * 1.55, y + z * 0.62 + dy, x - z * 0.6, y + z * 0.45 + dy, x + 3, y + 3 + dy); c.stroke(); c.restore(); };
    fxAt(c, x, y, (c) => fxAt(c, x, y, (c) => put(c, B, x - hx + w / 2, y, { sc: 1, lift: p.lift + 0.08, a: p.a }), 1, Math.max(0.03, Math.abs(sy))), p.sc, p.sc, rot + sw); fxA(c, lp, (c) => { rope(7, "rgba(0,0,0,.35)", 6); rope(0, "#5E442B", 6.5); rope(-1, "#C9A67C", 3); });
  };

  // 6 平色条：多行信息用，和标题栏（库里的贴片标题）是两种东西。不加纹理、不加圆角、不加大影子；底条贴着字，几行错开，数字比底条大一点、探出去
  //   lines: [["截至", "2026", "年"], ...]，每行中间那段是数字，用斜体大一号
  out.平色条 = (c, o, t) => {
    const { x, y, lines, size: z = 46, col = "#C8242F", ink = "#FFFFFF", shift = [0, 0, 0, 0], step = 0.14 } = o; let yy = y;
    lines.forEach((L, i) => { const [a, n = "", b = ""] = L, nz = z * 1.6, pa = z * 0.3, wa = a ? mw(a, z, F.报, 700) + z * 0.14 : 0, wn = n ? mw(n, nz, F.报, "italic 700") + z * 0.16 : 0, w = pa * 2 + wa + wn + (b ? mw(b, z, F.报, 700) : 0), h = z * 1.36, X = x + (shift[i % 4] || 0) * (z / 46), k = ease.outExpo(clamp((t - i * step) / 0.6)), q = ease.outExpo(clamp((t - i * step - 0.16) / 0.55)); if (k <= 0) { yy += h + z * 0.07; return; }
      c.fillStyle = col; c.fillRect(X, yy, w * k, h);
      fxA(c, q, (c) => { let u = X + pa - 26 * (1 - q); const v = yy + h * 0.53; if (a) { tx(c, a, u, v, z, ink, F.报, "left", 700); u += wa; } if (n) { c.save(); c.shadowColor = "rgba(0,0,0,.28)"; c.shadowBlur = 8; c.shadowOffsetY = 3; tx(c, n, u, v - z * 0.13, nz, ink, F.报, "left", "italic 700"); c.restore(); u += wn; } if (b) tx(c, b, u, v, z, ink, F.报, "left", 700); });
      yy += h + z * 0.07; });
  };

  // 高亮＋对应翻译：一段外文原文横在压暗的实拍上，讲到的那几行被红底逐行刷过去、字变白；刷完，黑底译文条从最后一个字后面接着出来，压低半行
  //   lines 里用 * 圈出要高亮的一段，可以跨行；zh 是译文。只管引用原文，不当标题用
  out.原文高亮 = (c, o, t) => {
    if (t < 0) return; const { y = H / 2, lines, zh, col = "#C8242F", at = 0.8 } = o, f = F.报, raw = lines.map((l) => l.replace(/\*/g, "")), z = Math.min(60, (60 * (W - 180)) / Math.max(...raw.map((l) => mw(l, 60, f, 500)))), lh = z * 1.34, h = lines.length * lh + z * 0.9, x0 = 90, top = y - h / 2, Y = (i) => top + z * 0.45 + lh * (i + 0.5);
    let on = false; const seg = []; lines.forEach((l, i) => { let u = 0; l.split("*").forEach((p, j) => { if (j) on = !on; const w = mw(p, z, f, 500); if (on && p) seg.push([i, u, w]); u += w; }); });
    const e = ease.outExpo(clamp(t / 0.55)), B = bake(`yg${zh}${z}`, W, h, (g) => { g.beginPath(); g.rect(0, 0, W, h); g.clip(); g.fillStyle = "#F1EFEA"; g.fillRect(0, 0, W, h); raw.forEach((l, i) => tx(g, l, x0, Y(i) - top, z, "#1B1A19", f, "left", 500)); tile(g, "纸纹_细", 0, 0, W, h, 0.7, 0.7); });
    c.save(); c.beginPath(); c.rect(0, y - (h / 2 + 40) * e, W, (h + 80) * e); c.clip(); put(c, B, W / 2, y); c.restore();
    const sp = 2600; let d = at, end = at; seg.forEach(([i, u, w]) => { const k = ease.io(clamp((t - d) / (w / sp))); d += w / sp; end = d; if (k <= 0) return; fxClip(c, x0 + u - z * 0.14, Y(i) - lh / 2 + 1, (w + z * 0.28) * k, lh - 2, (c) => { c.fillStyle = col; c.fillRect(0, Y(i) - lh, W, lh * 2); tx(c, raw[i], x0, Y(i), z, "#FFFFFF", f, "left", 500); }); });
    const [li, lu, lw] = seg[seg.length - 1], zz = z * (o.zs || 1.05), ww = tw(zh, zz, f, 0.01, 700) + zz * 1.1, fit = x0 + lu + lw + z * 0.5 + ww <= W - 40, X = fit ? x0 + lu + lw + z * 0.5 : Math.max(40, Math.min(x0 + lu + z, W - 40 - ww)), yt = fit ? Y(li) - lh * 0.12 : Y(li) + lh * 0.5 + 4, q = ease.outExpo(clamp((t - end - 0.1) / 0.6)); if (q > 0) fxClip(c, X, yt, ww * q, zz * 1.56, (c) => { c.fillStyle = "#131313"; c.fillRect(X, yt, ww, zz * 1.56); tight(c, zh, X + zz * 0.55, yt + zz * 0.8, zz, "#FFFFFF", f, 0.01, 700); });
  };

  // 7 剪字拼贴：每个字从不同的旧印刷品上剪下来，字体、纸、大小、角度都不一样，一张张按上去
  out.剪字拼贴 = (c, o, t) => {
    if (t < 0) return; const { x, y, text, size: z = 190, step = 0.1 } = o, g0 = PG(), S5 = [["#F3EEE2", "#1A1816", F.厚, 1.06, 0.5], [o.col || g0.pop, "#171310", F.宋, 1.2, 0.35], ["#23211F", "#F4EFE4", F.名, 0.98, 0.45], ["#D8C39B", "#A81E24", F.明, 1.1, 0.4], [o.col2 || g0.ac, "#FFFFFF", F.厚, 0.92, 0.5]], A = [...text], W1 = A.map((h, i) => z * S5[i % 5][3] * 1.04), tot = W1.reduce((a, b) => a + b * 0.95, 0); let u = x - tot / 2;
    A.forEach((h, i) => { const [bg, ink, f, m, cr] = S5[i % 5], s = z * m, w = W1[i], hh = s * (1.2 + 0.1 * fxR(i + 3)), X = u + w / 2, Y = y + (fxR(i + 60) - 0.5) * z * 0.2, r = (fxR(i + 31) - 0.5) * 13; u += w * 0.95; const q = t - i * step; if (q < 0) return;
      const B = bake(`j${h}${i}${z}${bg}`, w, hh, (g) => { const j = (n) => (fxR(i * 9 + n) - 0.5) * z * 0.13, P = [[j(1), j(2)], [w * 0.52, j(3) * 0.6], [w + j(4), j(5)], [w + j(6), hh + j(7)], [w * 0.45, hh + j(8) * 0.6], [j(9), hh + j(10)]]; g.save(); path(g, P); g.clip(); g.fillStyle = bg; g.fillRect(-M, -M, w + 2 * M, hh + 2 * M); if (i % 5 === 0 || i % 5 === 3) { g.globalAlpha = 0.13; g.fillStyle = ink; for (let a = 0; a < w + 30; a += 7) for (let b = 0; b < hh + 30; b += 7) { g.beginPath(); g.arc(a + (Math.round(b / 7) % 2) * 3.5, b, 1.5, 0, 7); g.fill(); } g.globalAlpha = 1; } tx(g, h, w / 2, hh * 0.53, s, ink, f, "center"); tile(g, "纸纹_细", -M, -M, w + 2 * M, hh + 2 * M, 0.6, 1); tile(g, "纸纹_揉皱", -M - i * 90, -M - i * 60, w + 3 * M + i * 90, hh + 3 * M + i * 60, 0.9, cr); g.restore(); g.save(); g.strokeStyle = "rgba(255,255,255,.55)"; g.lineWidth = 1.6; g.beginPath(); g.moveTo(...P[5]); g.lineTo(...P[0]); g.lineTo(...P[1]); g.lineTo(...P[2]); g.stroke(); g.restore(); });
      const p = slap(q, 0.24); put(c, B, X, Y, { rot: r + 12 * p.lift * (i % 2 ? 1 : -1), sc: p.sc, lift: p.lift, a: p.a }); });
  };

  // 8 胶带写字：给画面里的东西临时贴个名字。真胶带一抹，再用马克笔写
  out.胶带写字 = (c, o, t) => {
    if (t < 0) return; const { x, y, text, size: z = 74, rot = -4, kind = "美纹胶带_4", tint = "#EBDDB4", ink = "#1B1A1C" } = o, w = mw(text, z, F.笔) + z * 1.15, h = z * 1.24, k = ease.out(clamp(t / 0.26)); tape(c, kind, x, y, w, rot, k, { h, tint, a: 0.97 });
    fxAt(c, x, y, (c) => { let u = x - mw(text, z, F.笔) / 2; [...text].forEach((ch, i) => { const cw = mw(ch, z, F.笔), q = clamp((t - 0.36 - i * 0.13) / 0.16); if (q > 0) fxClip(c, u - 4, y - z, (cw + 8) * q, z * 2, (c) => { c.save(); c.globalCompositeOperation = "multiply"; c.globalAlpha *= 0.93; tx(c, ch, u, y + z * 0.04 + (fxR(i + 5) - 0.5) * z * 0.07, z, ink, F.笔); c.restore(); }); u += cw; }); }, 1, 1, rot);
  };
  // 细颗粒：一小块噪点反复铺，纸和墨都靠它去掉“太干净”
  const grit = (g, x, y, w, h, a, z = 1.5) => { const v = C._grit || (C._grit = (() => { const v = Object.assign(document.createElement("canvas"), { width: 256, height: 256 }), q = v.getContext("2d"), d = q.createImageData(256, 256); for (let i = 0; i < 65536; i++) { const n = 150 + 105 * fxR(i * 1.37 + 11); d.data[i * 4] = d.data[i * 4 + 1] = d.data[i * 4 + 2] = n; d.data[i * 4 + 3] = 255; } q.putImageData(d, 0, 0); return v; })()); g.save(); g.globalCompositeOperation = "multiply"; g.globalAlpha = a; g.imageSmoothingEnabled = true; for (let u = x; u < x + w; u += 256 * z) for (let k = y; k < y + h; k += 256 * z) g.drawImage(v, u, k, 256 * z, 256 * z); g.restore(); };
  // 纸纤维：短弯丝，深浅都有
  const fibre = (g, x, y, w, h, n, seed) => { g.save(); g.lineCap = "round"; for (let i = 0; i < n; i++) { const u = x + fxR(i * 3 + seed) * w, v = y + fxR(i * 5 + seed + 1) * h, a = fxR(i * 7 + seed + 2) * 6.28, l = 5 + 16 * fxR(i + seed + 3), b = (fxR(i * 2 + seed + 4) - 0.5) * 9; g.strokeStyle = i % 5 < 3 ? `rgba(70,62,50,${0.1 + 0.2 * fxR(i + 5)})` : `rgba(255,255,255,${0.4 + 0.5 * fxR(i + 6)})`; g.lineWidth = 0.6 + 0.9 * fxR(i + 7); g.beginPath(); g.moveTo(u, v); g.quadraticCurveTo(u + Math.cos(a) * l * 0.5 - Math.sin(a) * b, v + Math.sin(a) * l * 0.5 + Math.cos(a) * b, u + Math.cos(a) * l, v + Math.sin(a) * l); g.stroke(); } g.restore(); };
  // 手画箭头：P 起点、弯点、终点，笔迹有粗细，最后两笔箭头
  const arrow = (c, [a, b, d], w, k, col) => { if (k <= 0) return; const q = (u) => [0, 1].map((n) => (1 - u) * (1 - u) * a[n] + 2 * u * (1 - u) * b[n] + u * u * d[n]), dr = (f, k, w) => { for (let i = 0; i < 90 * k; i++) { const u = i / 90; c.lineWidth = w * (0.72 + 0.4 * Math.sin(u * 2.6 + 0.4) + 0.14 * vn(u * 11, 7)); c.beginPath(); c.moveTo(...f(u)); c.lineTo(...f(Math.min(1, u + 1.3 / 90))); c.stroke(); } }; c.save(); c.strokeStyle = col; c.lineCap = "round"; dr(q, clamp(k / 0.6), w); const r = Math.atan2(d[1] - b[1], d[0] - b[0]); [[2.5, 0.6], [-2.6, 0.8]].forEach(([e, t0]) => { const m = [d[0] + Math.cos(r + e) * w * 5.4, d[1] + Math.sin(r + e) * w * 5.4], kk = clamp((k - t0) / 0.2); if (kk > 0) dr((u) => [lerp(d[0], m[0], u), lerp(d[1], m[1], u)], kk, w); }); c.restore(); };

  // 拼贴名签：给画面里的人和东西贴名字。一层压一层：平滑色卡、粗纤维撕纸、磨旧的粗标题字、左上角一小段写着小字的真胶带，再画个箭头指过去
  //   text 主字，tag 小胶带上的字，card 色卡颜色，to 箭头 [起点, 弯点, 终点]（画面坐标）
  out.拼贴名签 = (c, o, t) => {
    if (t < 0) return; const { x, y, text, tag = "", size: z = 130, rot = -4, card = "#F6D21B", tint = "#F0A02C", seed = 3, to } = o, tw0 = tw(text, z, F.名, -0.01), w = tw0 + z * 0.62, h = z * 1.3, r = (rot * Math.PI) / 180, P = (u, v) => [x + u * Math.cos(r) - v * Math.sin(r), y + u * Math.sin(r) + v * Math.cos(r)];
    const A = bake(`pc${text}${z}${card}`, w + z * 0.5, h, (g) => { const W1 = w + z * 0.5; g.save(); path(g, [[0, z * 0.2], [W1, -z * 0.06], [W1 - z * 0.3, h + z * 0.02], [z * 0.14, h - z * 0.16]]); g.clip(); g.fillStyle = card; g.fillRect(-M, -M, W1 + 2 * M, h + 2 * M); g.fillStyle = "rgba(120,70,0,.16)"; for (let u = 0; u < W1; u += 8) for (let v = 0; v < h; v += 8) { g.beginPath(); g.arc(u + (Math.round(v / 8) % 2) * 4, v, 1.1 + (1.5 * u) / W1, 0, 7); g.fill(); } grit(g, -M, -M, W1 + 2 * M, h + 2 * M, 0.35); g.restore(); });
    const B = bake(`pp${text}${z}`, w, h, (g) => {
      const T = Object.assign(document.createElement("canvas"), { width: Math.ceil(w * S), height: Math.ceil(h * S) }), q = T.getContext("2d"); q.scale(S, S); tight(q, text, z * 0.3, h * 0.53, z, "#100F0F", F.名, -0.01);   // 字单独画，磨掉一点墨再印上去
      q.globalCompositeOperation = "destination-out"; for (let i = 0; i < w * 5; i++) { const u = fxR(i * 3 + seed) * w, v = fxR(i * 5 + seed + 7) * h, k = 0.5 + 0.5 * vn(u / 55 + v / 40, 31), e = fxR(i + 17); if (e > k * 0.8) continue; q.globalAlpha = 0.35 + 0.6 * fxR(i + 23); q.beginPath(); q.ellipse(u, v, 0.4 + 2.1 * e * e, 0.4 + 1.3 * fxR(i + 29) ** 2, e * 9, 0, 7); q.fill(); }
      sheet(g, w, h, { col: "#FFFEFA", seed: seed * 13 + 41, tear: "上下左右", amp: z * 0.075, core: z * 0.1, crease: 0.55, grain: 1, ink: (g) => { fibre(g, -M, -M, w + 2 * M, h + 2 * M, w * 1.5, seed); g.drawImage(T, 0, 0, w, h); } }); g.save(); path(g, edge(w, h, seed * 13 + 41, "上下左右", z * 0.075, z * 0.1)); g.clip(); grit(g, -M, -M, w + 2 * M, h + 2 * M, 0.3, 1.3); fibre(g, 0, 0, w, h, w * 0.35, seed + 50); g.restore();
    });
    const s1 = slap(t, 0.26), s2 = slap(t - 0.1, 0.28); put(c, A, ...P(z * 0.04, z * 0.02), { rot: rot - 1.2 - 8 * s1.lift, sc: s1.sc, lift: s1.lift, a: s1.a }); if (t > 0.1) put(c, B, x, y, { rot: rot + 6 * s2.lift, sc: s2.sc, lift: s2.lift + 0.03, a: s2.a, near: 0.55 });
    if (tag) { const zt = z * 0.27, wt = mw(tag, zt, HUA) + zt * 1.9, hh = zt * 1.55, k = ease.out(clamp((t - 0.45) / 0.16)), [tx0, ty0] = P(-w * 0.5 + wt * 0.3, -h * 0.5 + hh * 0.06), rt = rot - 13; tape(c, "美纹胶带_1", tx0, ty0, wt, rt, k, { h: hh, tint, a: 1 }); fxA(c, clamp((t - 0.6) / 0.1), (c) => fxAt(c, tx0, ty0, (c) => { c.save(); c.globalCompositeOperation = "multiply"; tx(c, tag, tx0, ty0 + zt * 0.05, zt, "#1C140A", HUA, "center"); c.restore(); }, 1, 1, rt)); }
    if (to) { const k = clamp((t - 0.75) / 0.5); arrow(c, to.map(([a, b]) => [a + 3, b + 5]), z * 0.085, k, "rgba(20,14,6,.9)"); arrow(c, to, z * 0.085, k, card); }
  };
  return { load, scope: (s) => (pre = s), tape, stamp, ...out, kit: { S, M, F, bake, put, sheet, tile, path, vn, tx, tight, tw, mw, slap, line, curlSheet } };
})();

const MatText = (() => {
  const K = MatLabel.kit, { S, M, bake, put, sheet, tile, vn, tx, tight, tw, mw } = K;
  const F = { 刻宋: "TXKe", 窄黑: "TXCon", 泼墨: "TXInk", 批注: "LBPen", 猴宋: "LBSong", 港黑: "LBGang", 报: 'MatSerif, NotoSerif, "Songti SC", serif', 系统: '-apple-system, "PingFang SC", sans-serif' };
  const RED = "#C8242F", INK = "#1C1A18", p1 = (t, a, d, f = ease.io) => f(clamp((t - a) / d));
  // 手画的一笔：P 是经过的点，k 0→1 画到哪；粗细随笔压变，不是一条匀线
  const pen = (c, P, w, k, col = RED, seed = 1) => {
    if (k <= 0) return; const L = []; for (let i = 0; i < P.length - 1; i++) { const a = P[Math.max(0, i - 1)], b = P[i], d = P[i + 1], e = P[Math.min(P.length - 1, i + 2)]; for (let j = 0; j < 22; j++) { const u = j / 22, q = (n) => 0.5 * (2 * b[n] + (d[n] - a[n]) * u + (2 * a[n] - 5 * b[n] + 4 * d[n] - e[n]) * u * u + (3 * b[n] - a[n] - 3 * d[n] + e[n]) * u * u * u); L.push([q(0) + vn(i * 3 + u * 3, seed) * w * 0.22, q(1) + vn(i * 3 + u * 3, seed + 50) * w * 0.22]); } }
    const n = Math.floor(L.length * k); c.save(); c.strokeStyle = col; c.lineCap = "round"; for (let i = 0; i < n - 1; i++) { const u = i / L.length; c.lineWidth = w * (0.62 + 0.5 * Math.sin(Math.PI * Math.min(1, u * 1.25 + 0.12)) + 0.16 * vn(u * 9, seed + 9)); c.beginPath(); c.moveTo(...L[i]); c.lineTo(...L[i + 1]); c.stroke(); } c.restore();
  };
  // 荧光笔：正片叠底，两遍叠得不齐，两头深一点
  const marker = (c, x, y, w, h, k, col) => { if (k <= 0) return; c.save(); c.globalCompositeOperation = "multiply"; [[0, 0.8, 0], [h * 0.07, 0.42, 6]].forEach(([dy, a, dx], j) => { const kk = clamp(k * 1.12 - j * 0.12), P = []; if (kk <= 0) return; const R = x + dx + w * kk; for (let u = x - 8 + dx; u < R; u += 12) P.push([u, y + dy + vn(u / 90, 3 + j) * h * 0.05]); P.push([R + h * 0.1, y + dy + h * 0.1], [R, y + dy + h]); for (let u = R; u > x - 10; u -= 12) P.push([u, y + dy + h + vn(u / 110, 13 + j) * h * 0.05]); c.globalAlpha = a; c.fillStyle = col; K.path(c, P); c.fill(); }); c.restore(); };
  // 逐字写上去：每个字从左往右擦出来，高低歪一点
  const write = (c, s, x, y, z, col, f, t, step = 0.11) => { [...s].forEach((h, i) => { const w = mw(h, z, f), k = clamp((t - i * step) / (step * 1.2)); if (k > 0) fxClip(c, x - 6, y - z, (w + 12) * k, z * 2, (c) => tx(c, h, x, y + (fxR(i * 7 + 2) - 0.5) * z * 0.08, z, col, f)); x += w; }); return x; };
  const paperBg = (c, col = "#F1EDE4", crease = 0) => { const B = bake("bg" + col + crease, W, H, (g) => { g.fillStyle = col; g.fillRect(-M, -M, W + 2 * M, H + 2 * M); tile(g, "纸纹_细", -M, -M, W + 2 * M, H + 2 * M, 0.8, 1); if (crease) tile(g, "纸纹_揉皱", -M, -M, W + 2 * M, H + 2 * M, 1.7, crease); const q = g.createRadialGradient(W * 0.3, H * 0.1, 100, W * 0.45, H * 0.45, W * 0.75); q.addColorStop(0, "rgba(255,255,255,.35)"); q.addColorStop(0.5, "rgba(255,255,255,0)"); q.addColorStop(1, "rgba(40,30,15,.22)"); g.fillStyle = q; g.fillRect(-M, -M, W + 2 * M, H + 2 * M); }); c.drawImage(B.v, -M, -M, W + 2 * M, H + 2 * M); };
  const out = { pen, marker, write, paperBg };

  // 译文盖行：原文整页留着，荧光笔划过那一句，译文是一条黑纸条，贴在原句下面
  out.译文盖行 = (c, o, t) => {
    const { lines, hit, zh, by = "", col = "#FFD84A" } = o, z = 62, lh = 104, w = 1660, h = 1240, y0 = 250, L = lines[hit], [a, m, b] = L.split("*"), g0 = (s) => mw(s, z, F.报, 500), B = bake("yw" + zh, w, h, (g) => sheet(g, w, h, { own: true, col: fxPage("#F6F3EC"), seed: 5, crease: 0.18, ink: (g) => { tx(g, by, 110, 130, 34, "#8A857B", F.报); lines.forEach((s, i) => tx(g, s.replace(/\*/g, ""), 110, y0 + i * lh, z, INK, F.报, "left", 500)); } }));
    const k = p1(t, 0.7, 0.75), q = p1(t, 1.35, 0.6, ease.outExpo), zoom = 1.08 + 0.14 * p1(t, 0.5, 1.6) + 0.006 * t, cy = y0 + hit * lh - h / 2;
    c.save(); c.translate(W / 2, H / 2 + 20); c.scale(zoom, zoom); c.rotate(-0.05); c.transform(1, 0, -0.05, 1, 0, 0); c.translate(0, -cy * p1(t, 0.3, 1.4)); put(c, B, 0, 0, {}); c.translate(-w / 2, -h / 2); const x = 110 + (a ? g0(a) : 0), Y = y0 + hit * lh;
    marker(c, x - 6, Y - z * 0.6, g0(m) + 12, z * 1.18, k, col);
    if (q > 0) { const zz = 104, ww = tw(zh, zz, F.报, 0, 700) + 84, hh = 152; c.save(); c.translate(Math.min(x + 40, w - 150 - ww), Y + 52); c.rotate(0.012); c.shadowColor = "rgba(0,0,0,.35)"; c.shadowBlur = 14; c.shadowOffsetX = 5; c.shadowOffsetY = 8; c.beginPath(); c.rect(-30, -30, (ww + 60) * q, hh + 60); c.clip(); c.fillStyle = "#161515"; c.fillRect(0, 0, ww, hh); c.shadowColor = "transparent"; tight(c, zh, 42, hh * 0.52, zz, "#F6F3EC", F.报, 0, 700); c.restore(); }
    c.restore(); const v = c.createLinearGradient(0, 0, 0, H); v.addColorStop(0, "rgba(12,10,8,.62)"); v.addColorStop(0.3, "rgba(12,10,8,0)"); v.addColorStop(0.72, "rgba(12,10,8,0)"); v.addColorStop(1, "rgba(12,10,8,.7)"); c.fillStyle = v; c.fillRect(0, 0, W, H);
  };

  // 盖章：章要盖在被否定的那样东西上。纸先在，章砸下来，纸跟着一震，印泥一边重一边轻
  const seal = (s, z, col) => { const w = mw(s, z, F.刻宋) + z * 0.62, h = z * 1.42; return bake(`seal${s}${z}`, w, h, (g) => { g.strokeStyle = col; g.lineJoin = "round"; const box = (d, lw) => { g.lineWidth = lw; const P = []; for (let i = 0; i <= 60; i++) P.push([d + ((w - 2 * d) * i) / 60, d + vn(i / 5, 21) * 2.4]); for (let i = 0; i <= 30; i++) P.push([w - d + vn(i / 4, 31) * 2.4, d + ((h - 2 * d) * i) / 30]); for (let i = 60; i >= 0; i--) P.push([d + ((w - 2 * d) * i) / 60, h - d + vn(i / 5, 41) * 2.4]); for (let i = 30; i >= 0; i--) P.push([d + vn(i / 4, 51) * 2.4, d + ((h - 2 * d) * i) / 30]); K.path(g, P); g.stroke(); }; box(z * 0.05, z * 0.075); tx(g, s, w / 2, h * 0.52, z, col, F.刻宋, "center"); g.globalCompositeOperation = "destination-out"; for (let i = 0; i < 2600; i++) { const u = fxR(i * 2 + 1) * w, v = fxR(i * 3 + 2) * h, m = clamp(0.5 + 0.8 * vn(u / 70 + 3, 5) * vn(v / 60 + 9, 8) + 0.35 * vn(u / 23 + v / 31, 77)), q = fxR(i + 5); if (q > m) continue; g.globalAlpha = 0.35 + 0.6 * fxR(i + 9); g.beginPath(); g.ellipse(u, v, 0.6 + 3 * q * q, 0.5 + 1.8 * fxR(i + 13), q * 6, 0, 7); g.fill(); } g.globalAlpha = 1; const q = g.createRadialGradient(w * 0.93, h * 0.1, 0, w * 0.93, h * 0.1, w * 0.42); q.addColorStop(0, "rgba(0,0,0,.72)"); q.addColorStop(1, "rgba(0,0,0,0)"); g.fillStyle = q; g.fillRect(-M, -M, w + 2 * M, h + 2 * M); }); };
  out.盖章 = (c, o, t) => {
    const { x, y, text, title, rows, size: z = 270, at = 0.9 } = o, w = 1180, h = 800, B = bake("fly" + title, w, h, (g) => sheet(g, w, h, { own: true, col: "#EFD98C", seed: 9, crease: 0.55, ink: (g) => { g.strokeStyle = INK; g.lineWidth = 5; g.strokeRect(38, 38, w - 76, h - 76); tight(g, title, 92, 245, 380, INK, F.猴宋); rows.forEach((s, i) => { tx(g, "●", 100, 526 + i * 88, 30, INK, F.港黑); tx(g, s, 152, 526 + i * 88, 78, INK, F.港黑); }); } }));
    const q = t - at, hit = q > 0.12 ? Math.exp(-(q - 0.12) * 13) : 0, r = -2.5 + 1.5 * hit * Math.sin(q * 70);
    c.save(); c.filter = q > 0.12 ? `saturate(${lerp(1, 0.25, clamp((q - 0.12) / 0.5))}) brightness(${lerp(1, 0.86, clamp((q - 0.12) / 0.5))})` : "none"; put(c, B, x, y + 10 * hit, { rot: r, sc: 1 - 0.012 * hit }); c.restore();
    if (q > 0) { const k = clamp(q / 0.12), e = k * k, B2 = seal(text, z, "#C4161F"), W2 = B2.w + 2 * M, H2 = B2.h + 2 * M, X = x + 300, Y = y + 150 + 10 * hit; fxAt(c, X, Y, (c) => { c.globalAlpha *= 0.35 + 0.6 * k; c.globalCompositeOperation = "multiply"; c.drawImage(B2.v, X - W2 / 2, Y - H2 / 2, W2, H2); }, lerp(1.9, 1, e), lerp(1.9, 1, e), -13 + r); }
  };

  // 拆词细讲：像课本上的批注。整词先印着，红笔一撇分开，各在下面手写上意思；讲到哪半，另一半退淡
  out.拆词细讲 = (c, o, t) => {
    const { a, b, na, nb, size: z = 400, at = 0.8 } = o, sp = z * 0.02, wa = tw(a, z, F.刻宋, 0.02), wb = tw(b, z, F.刻宋, 0.02), gap = z * 0.36 * p1(t, at, 0.55), x = W / 2 - (wa + wb + gap) / 2, y = H * 0.42, off = p1(t, at + 2.1, 0.5), xb = x + wa + gap, yb = y + z * 0.66;
    paperBg(c, "#F0ECE2"); c.save(); c.globalCompositeOperation = "multiply"; const e = p1(t, 0, 0.5, ease.outExpo);
    fxA(c, e * (1 - 0.72 * off), (c) => { tight(c, a, x, y, z, INK, F.刻宋, 0.02); write(c, na, x + wa / 2 - mw(na, 120, F.批注) / 2, yb + 70, 120, RED, F.批注, t - at - 0.6, 0.08); });
    fxA(c, e, (c) => { tight(c, b, xb, y, z, INK, F.刻宋, 0.02); write(c, nb, xb + wb / 2 - mw(nb, 120, F.批注) / 2, yb + 70, 120, RED, F.批注, t - at - 1.5, 0.08); });
    pen(c, [[x + wa + gap / 2 + 34, y - z * 0.52], [x + wa + gap / 2 + 4, y], [x + wa + gap / 2 - 40, y + z * 0.5]], 11, p1(t, at + 0.05, 0.22, ease.out), RED, 2); c.restore();
  };

  // 旧词改新词：稿纸上改稿。旧词划两道，插入号，新词写在上面
  out.改稿 = (c, o, t) => {
    const { pre = "", a, b, post = "", at = 0.7 } = o, z = 236, L = [...(pre + a + post)], n = L.length + 2, x0 = (W - n * z) / 2, y0 = H * 0.6, i0 = 1; paperBg(c, "#F4F0E3");
    c.save(); c.globalCompositeOperation = "multiply"; c.strokeStyle = "rgba(92,140,96,.75)"; c.lineWidth = 4; for (let r = -2; r < 4; r++) { const Y = y0 + r * z * 1.42 - z * 0.5; for (let i = -3; i < n + 3; i++) c.strokeRect(x0 + i * z, Y, z, z); }
    L.forEach((h, i) => tx(c, h, x0 + (i + i0 + 0.5) * z, y0, z * 0.8, "#23282F", F.批注, "center")); const xa = x0 + (i0 + [...pre].length) * z, wa = [...a].length * z;
    pen(c, [[xa + 10, y0 - 12], [xa + wa * 0.5, y0 - 26], [xa + wa - 4, y0 - 8]], 13, p1(t, at, 0.26, ease.out), RED, 3); pen(c, [[xa + 2, y0 + 26], [xa + wa * 0.45, y0 + 14], [xa + wa + 12, y0 + 30]], 12, p1(t, at + 0.3, 0.24, ease.out), RED, 6);
    const cx = xa + wa + 6; pen(c, [[cx - 44, y0 - z * 0.42], [cx, y0 - z * 0.72], [cx + 42, y0 - z * 0.38]], 11, p1(t, at + 0.7, 0.22), RED, 7); const zz = 270; write(c, b, clamp(cx - mw(b, zz, F.批注) * 0.62, 80, W - 80 - mw(b, zz, F.批注)), y0 - z * 1.32, zz, RED, F.批注, t - at - 0.95, 0.15); c.restore();
  };

  // 标签机：塑料压字胶条，咔哒咔哒一格一格吐出来，贴在东西旁边。适合参数名、型号
  out.标签机 = (c, o, t) => {
    o.items.forEach(({ x, y, text, col = "#B3202A", rot = 0, at = 0 }) => { const q = t - at; if (q < 0) return; const z = o.size || 96, cw = z * 1.12, A = [...text], w = A.reduce((s, h) => s + (/[\x00-\xff]/.test(h) ? cw * 0.72 : cw), 0) + z * 0.9, h = z * 1.5; const B = bake(`dy${text}${col}${z}`, w, h, (g) => { g.fillStyle = col; g.fillRect(0, 0, w, h); const v = g.createLinearGradient(0, 0, 0, h); [[0, "rgba(255,255,255,.34)"], [0.07, "rgba(255,255,255,.08)"], [0.3, "rgba(255,255,255,.2)"], [0.42, "rgba(255,255,255,0)"], [0.9, "rgba(0,0,0,.16)"], [1, "rgba(0,0,0,.4)"]].forEach(([a, b]) => v.addColorStop(a, b)); g.fillStyle = v; g.fillRect(0, 0, w, h); let u = z * 0.45; A.forEach((s, i) => { const m = /[\x00-\xff]/.test(s) ? cw * 0.72 : cw, X = u + m / 2, Y = h * 0.52 + (fxR(i + 4) - 0.5) * 5; u += m; g.save(); g.filter = "blur(5px)"; g.globalAlpha = 0.5; tx(g, s, X, Y, z, "#fff", F.港黑, "center"); g.filter = "none"; g.globalAlpha = 0.6; tx(g, s, X + 2.5, Y + 3.5, z, "rgba(0,0,0,.75)", F.港黑, "center"); g.globalAlpha = 0.93; tx(g, s, X, Y, z, "#F3EDEA", F.港黑, "center"); g.restore(); }); for (let i = 0; i < 40; i++) { g.fillStyle = `rgba(255,255,255,${0.05 + 0.12 * fxR(i)})`; g.fillRect(fxR(i + 7) * w, fxR(i + 70) * h, 20 + 70 * fxR(i + 3), 1.2); } });
      const n = A.length + 1, k = Math.min(n, Math.floor(q / 0.09) + ease.out(clamp((q % 0.09) / 0.05))) / n; c.save(); c.translate(x, y); c.rotate((rot * Math.PI) / 180); c.beginPath(); c.rect(-M, -h, (w + 2 * M) * k, h * 3); c.clip(); c.rotate((-rot * Math.PI) / 180); const r = (rot * Math.PI) / 180; put(c, B, (w / 2) * Math.cos(r) - (h / 2) * Math.sin(r), (w / 2) * Math.sin(r) + (h / 2) * Math.cos(r), { rot, near: 0.5, far: 0.25 }); c.restore(); });
  };

  // 翻牌：整面机场翻牌屏，只有中间一行翻到数字；上半片真的折下来
  out.翻牌 = (c, o, t) => {
    const { text, top = "", unit = "" } = o, A = [...text], cw = 236, ch = 380, gx = 14, gy = 26, n = 8 + ([...text].length % 2), i0 = Math.floor((n - A.length) / 2), X0 = W / 2 - (n * (cw + gx)) / 2; c.fillStyle = "#0B0B0C"; c.fillRect(0, 0, W, H);
    const half = (h, up, k, x, y) => { const B = bake(`fl${h}${up}`, cw, ch / 2, (g) => { g.beginPath(); g.roundRect(0, 0, cw, ch / 2, up ? [16, 16, 2, 2] : [2, 2, 16, 16]); g.clip(); const v = g.createLinearGradient(0, 0, 0, ch / 2); up ? (v.addColorStop(0, "#37373A"), v.addColorStop(1, "#242426")) : (v.addColorStop(0, "#1D1D1F"), v.addColorStop(1, "#2C2C2F")); g.fillStyle = v; g.fillRect(0, 0, cw, ch / 2); if (h !== " ") tx(g, h, cw / 2, (up ? ch / 2 : 0) + 8, 350, "#F2EBD6", F.窄黑, "center"); tile(g, "纸纹_细", 0, 0, cw, ch / 2, 0.5, 0.7); g.fillStyle = "rgba(255,255,255,.10)"; g.fillRect(0, 0, cw, 2); }); fxAt(c, x, y + ch / 2, (c) => c.drawImage(B.v, x - cw / 2 - M, y + (up ? 0 : ch / 2) - M, cw + 2 * M, ch / 2 + 2 * M), 1, Math.max(0.01, k)); };
    for (let r = -1; r <= 1; r++) for (let i = 0; i < n; i++) { const x = X0 + i * (cw + gx) + cw / 2, y = H / 2 - ch / 2 + r * (ch + gy), d = r === 0 && i >= i0 && i < i0 + A.length ? A[i - i0] : " "; c.save(); if (r) c.globalAlpha = 0.45; if (d === " ") { half(" ", 1, 1, x, y); half(" ", 0, 1, x, y); } else { const m = 5 + (i - i0) * 2, st = 0.13, q = (t - 0.35) / st, j = Math.min(m, Math.floor(q)), f = q < 0 || j >= m ? 0 : q % 1, at = (u) => (u < 0 ? " " : u >= m ? d : /\d/.test(d) ? String((Number(d) + [7, 4, 9, 3, 6, 8, 1, 5][(m - u + i * 2) % 8]) % 10) : d), now = q < 0 ? " " : at(j - 1 + (j >= m ? 1 : 0)), nx = q < 0 ? " " : at(j); half(j >= m ? d : nx, 1, 1, x, y); half(j >= m ? d : now, 0, 1, x, y); if (j < m && q >= 0) f < 0.5 ? half(now, 1, 1 - f * 2, x, y) : half(nx, 0, f * 2 - 1, x, y); } c.fillStyle = "#070708"; c.fillRect(x - cw / 2, y + ch / 2 - 2.5, cw, 5); c.fillStyle = "#4A4A4E"; [-1, 1].forEach((s) => c.fillRect(x + (s * cw) / 2 - 5, y + ch / 2 - 18, 10, 36)); c.restore(); }
    const v = c.createRadialGradient(W * 0.4, H * 0.35, 200, W / 2, H / 2, W * 0.62); v.addColorStop(0, "rgba(0,0,0,0)"); v.addColorStop(1, "rgba(0,0,0,.62)"); c.fillStyle = v; c.fillRect(0, 0, W, H);
  };

  // 大数字：小字先说这是什么，数字顶天立地，单位蹲在脚边；颜色只用暖白，不用黄
  out.大数字 = (c, o, t) => {
    const { x, y, num, unit, top, foot = "", size: z = 560, col = "#F4EFE4" } = o, v = +num, e = ease.out(clamp((t - 0.15) / 1.1)), w = mw(num, z, F.窄黑), n = String(Math.round(v * e)); fxA(c, p1(t, 0, 0.4), (c) => { c.save(); c.shadowColor = "rgba(0,0,0,.45)"; c.shadowBlur = 40; tx(c, n, x + w, y, z, col, F.窄黑, "right"); c.restore(); tx(c, unit, x + w + z * 0.05, y + z * 0.27, z * 0.24, col, F.刻宋); tx(c, top, x + z * 0.03, y - z * 0.5, z * 0.105, col, F.港黑); });
    const k = p1(t, 0.9, 0.6, ease.outExpo); fxA(c, k, (c) => tx(c, foot, x + z * 0.03, y + z * 0.53, z * 0.07, "rgba(244,239,228,.72)", F.港黑));
  };

  // 划重点：整句话按轻重排大小，重点用另一种字体；红笔圈住，笔迹有轻重
  out.划重点 = (c, o, t) => {
    const { x, y, a, key, b = "", size: z = 120 } = o, e = p1(t, 0, 0.6, ease.outExpo), zk = z * 2.5, wk = tw(key, zk, F.刻宋), yk = y + z * 1.95; c.save(); c.shadowColor = "rgba(0,0,0,.5)"; c.shadowBlur = 24; fxA(c, e, (c) => tight(c, a, x + 30 * (1 - e), y, z, "#F2EDE3", F.报, 0.02, 600)); const e2 = p1(t, 0.25, 0.6, ease.outExpo); fxA(c, e2, (c) => { tight(c, key, x + 50 * (1 - e2), yk, zk, "#F7F2E8", F.刻宋); tight(c, b, x + wk + z * 0.25, yk + zk * 0.24, z, "#F2EDE3", F.报, 0.02, 600); }); c.restore();
    const cx = x + wk / 2, rx = wk * 0.58, ry = zk * 0.62, P = []; for (let i = 0; i <= 14; i++) { const u = -2.2 + (i / 14) * 7; P.push([cx + (rx + i * 2.4) * Math.cos(u), yk + (ry + i * 1.2) * Math.sin(u) + 6 * Math.cos(u * 2)]); } pen(c, P, 12, p1(t, 0.95, 0.6), "#D92B33", 5);
  };

  // 缩写展开：像词典里的一条。首字母大号红色排成一列，每行补全单词，右边是意思
  out.缩写 = (c, o, t) => {
    const { rows, title } = o, n = rows.length, lh = Math.min(250, 720 / n), x = 260, y0 = H / 2 - ((n - 1) * lh) / 2 + 40; paperBg(c, "#F2EFE7"); c.save(); c.globalCompositeOperation = "multiply"; tx(c, title, x, y0 - lh * 0.86, 46, "#8B857A", F.报); rows.forEach(([w, zh], i) => { const e = p1(t, 0.1 + i * 0.1, 0.5, ease.outExpo), q = p1(t, 0.8 + i * 0.42, 0.4), Y = y0 + i * lh, z = lh * 0.86; fxA(c, e, (c) => tx(c, w[0], x, Y + 6, z, RED, F.报, "left", 900)); const u = mw(w[0], z, F.报, 900); fxClip(c, x + u, Y - lh, 1100 * q, lh * 2, (c) => tx(c, w.slice(1), x + u + 4, Y + 6, z, INK, F.报, "left", 500)); fxA(c, p1(t, 1.05 + i * 0.42, 0.4), (c) => tx(c, zh, W - x, Y + 14, lh * 0.34, INK, F.刻宋, "right")); }); c.restore();
  };

  // 竖排标题：两行一高一低，压着画面走；字从上往下显出来，像书脊上的字
  out.竖排 = (c, o, t) => {
    const { x, y, cols, side = "", size: z = 270 } = o; c.save(); c.shadowColor = "rgba(0,0,0,.45)"; c.shadowBlur = 30; cols.forEach((s, j) => [...s].forEach((h, i) => { const e = p1(t, j * 0.28 + i * 0.13, 0.7, ease.outExpo), X = x - j * z * 1.06, Y = y + j * z * 0.4 + i * z * 1.02; fxA(c, e, (c) => fxClip(c, X - z, Y - z * 0.6, z * 2, z * 1.2 * e + 4, (c) => tx(c, h, X, Y - 26 * (1 - e), z, "#F6F1E6", F.猴宋, "center"))); })); const e = p1(t, 0.9, 0.6); [...side].forEach((h, i) => fxA(c, e * 0.85, (c) => tx(c, h, x - (cols.length - 0.28) * z * 1.06, y - z * 0.05 + i * 52, 40, "#F6F1E6", F.报, "center", 500))); c.restore();
  };

  // 主体压字：字站在天空和人之间，借天空的颜色；人物动一点，字动更少
  out.压字 = (c, o, t) => {
    const { text, size: z = 620, y = 420, sky, man } = o, e = p1(t, 0.1, 1, ease.outExpo), w = tw(text, z, F.泼墨, 0.1); sky(c, t); const L = fxL(4, (g) => { tight(g, text, W / 2 - w / 2, y + 90 * (1 - e), z, "#FFF6E3", F.泼墨, 0.1); g.globalCompositeOperation = "source-atop"; g.globalAlpha = 0.16; sky(g, t); g.globalAlpha = 1; const q = g.createLinearGradient(0, y - z / 2, 0, y + z * 0.6); q.addColorStop(0.35, "rgba(20,14,10,0)"); q.addColorStop(1, "rgba(20,14,10,.38)"); g.fillStyle = q; g.fillRect(0, 0, W, H); }); fxA(c, e, (c) => c.drawImage(L, 0, 0)); man(c, t);
  };

  // 打字：打在真的输入框里，用系统字体；光标停一下，再点发送
  out.输入框 = (c, o, t) => {
    const { text } = o, n = Math.min([...text].length, Math.max(0, Math.floor((t - 0.4) / 0.075))), z = 92, x = 210, y = 330, w = 1500, h = 450, done = 0.4 + [...text].length * 0.075, cs = [...text].slice(0, n), rows = [""]; cs.forEach((h) => { if (mw(rows.at(-1) + h, z, F.系统) > w - 160) rows.push(""); rows[rows.length - 1] += h; }); c.fillStyle = "#E9EAEC"; c.fillRect(0, 0, W, H); c.save(); c.translate(W / 2, H / 2); const s = 1.06 + 0.012 * t; c.scale(s, s); c.transform(1, -0.045, 0.03, 1, 0, 0); c.translate(-W / 2, -H / 2); c.save(); c.shadowColor = "rgba(30,35,45,.18)"; c.shadowBlur = 50; c.shadowOffsetX = 12; c.shadowOffsetY = 26; c.fillStyle = "#fff"; c.beginPath(); c.roundRect(x, y, w, h, 40); c.fill(); c.restore(); c.strokeStyle = "#D4D7DC"; c.lineWidth = 2.5; c.beginPath(); c.roundRect(x, y, w, h, 40); c.stroke(); let cx = x + 70; rows.forEach((s, i) => (cx = x + 70 + tx(c, s, x + 70, y + 105 + i * 125, z, "#1D2026", F.系统, "left", 500))); if (!n) tx(c, "描述你想要的画面", x + 70, y + 105, z, "#B4B8C0", F.系统); if (n < [...text].length || (t * 1.7) % 1 < 0.55) { c.fillStyle = "#1D2026"; c.fillRect(cx + 6, y + 55 + (rows.length - 1) * 125, 5, 100); }
    const p = p1(t, done + 0.3, 0.12) - p1(t, done + 0.45, 0.15), bx = x + w - 90, by = y + h - 85; fxAt(c, bx, by, (c) => { c.fillStyle = n ? "#1D2026" : "#C9CDD3"; c.beginPath(); c.arc(bx, by, 52, 0, 7); c.fill(); c.strokeStyle = "#fff"; c.lineWidth = 8; c.lineCap = c.lineJoin = "round"; c.beginPath(); c.moveTo(bx, by + 22); c.lineTo(bx, by - 22); c.moveTo(bx - 19, by - 4); c.lineTo(bx, by - 23); c.lineTo(bx + 19, by - 4); c.stroke(); }, 1 - 0.14 * p); c.restore();
  };
  // ---- 大数字的几种展现：同一条片子里换着用，别连着两处用同一种。数字和单位一律底边对齐，不加线 ----
  const LT = "#F5F0E6", bl = (c, s, x, y, z, col, f, al = "left", wt = "") => { c.font = `${wt} ${z}px ${f}`; c.textAlign = al; c.textBaseline = "alphabetic"; c.fillStyle = col; c.fillText(s, x, y); return c.measureText(s).width; };
  const soft = (c, fn, a = 0.5, b = 34) => { c.save(); c.shadowColor = `rgba(0,0,0,${a})`; c.shadowBlur = b; fn(c); c.restore(); };

  // 滚轮：每一位是一条数字带，像里程表一样滚到位，低位多滚几圈、晚一点停。x 左边，y 数字底边
  out.数字滚轮 = (c, o, t) => {
    const { x, y, num, unit = "", top = "", size: z = 520 } = o, A = [...num], cw = mw("0", z, HUA) * 1.02, T = 1.5; fxA(c, p1(t, 0, 0.4), (c) => bl(c, top, x + z * 0.04, y - z * 0.86, z * 0.13, LT, F.港黑));
    const R = fxL(5, (g) => { A.forEach((d, i) => { const n = 10 * (i + 1) + +d, k = clamp((t - 0.1) / (T + i * 0.35)), v = n * (1 - Math.pow(1 - k, 4)), f = Math.floor(v), u = v - f; fxA(g, p1(t, i * 0.08, 0.3), (g) => [0, 1].forEach((j) => bl(g, String((f + j) % 10), x + i * cw + cw / 2, y + (j - u) * z * 0.95, z, LT, HUA, "center"))); }); g.globalCompositeOperation = "destination-in"; const m = g.createLinearGradient(0, y - z * 0.86, 0, y + z * 0.14); m.addColorStop(0, "rgba(0,0,0,0)"); m.addColorStop(0.1, "#000"); m.addColorStop(0.88, "#000"); m.addColorStop(1, "rgba(0,0,0,0)"); g.fillStyle = m; g.fillRect(0, 0, W, H); }); c.drawImage(R, 0, 0);   // 上下两头淡出，像从滚筒边上转过去
    const e = p1(t, T + 0.1, 0.45, ease.outExpo); fxA(c, e, (c) => bl(c, unit, x + A.length * cw + z * 0.05, y, z * 0.3, LT, F.刻宋));
  };

  // 数字当窗：满屏的画面往里收，最后只在数字的笔画里继续放。draw(c, t) 是画面
  out.数字当窗 = (c, o, t) => {
    const { num, unit = "", top = "", size: z = 840, draw, bg = "#EFEAE0", ink = "#1B1917" } = o, e = p1(t, 0.5, 1, ease.ioExpo || ease.io), s = lerp(7, 1, e), w = mw(num, z, "LBFat"), x0 = W / 2 - w / 2 - z * 0.12, y = H * 0.53 + z * 0.35; draw(c, t); if (e <= 0) return;
    fxA(c, clamp(e * 3), (c) => { c.fillStyle = bg; c.fillRect(0, 0, W, H); }); const L = fxL(4, (g) => { g.save(); g.translate(W / 2, H / 2); g.scale(s, s); g.translate(-W / 2, -H / 2); bl(g, num, x0, y, z, "#000", "LBFat"); g.restore(); g.globalCompositeOperation = "source-in"; draw(g, t); }); c.drawImage(L, 0, 0);
    const q = p1(t, 1.4, 0.5, ease.outExpo); fxA(c, q, (c) => { bl(c, unit, x0 + w + z * 0.04, y, z * 0.22, ink, F.刻宋); bl(c, top, x0 + z * 0.03, y - z * 0.83, z * 0.075, ink, F.港黑); });
  };

  // 堆出来：每多一次就多一格画面，数字跟着数，数到几就真的有几格；最后只有留下的那格还有颜色。imgs 图片
  const cell = {}, ids = new WeakMap(); let idn = 0; const idOf = (m) => ids.get(m) || (ids.set(m, ++idn), idn); out.数字堆出来 = (c, o, t) => {
    const { num, unit = "", top = "", keep = "", imgs, size: z = 560, T = 1.9 } = o, N = +num, cols = Math.round(Math.sqrt((N * 16) / 9)) || 1, rows = Math.ceil(N / cols), cw = W / cols, ch = H / rows, n = t < 0.2 ? 0 : Math.min(N, Math.floor(N * Math.pow(clamp((t - 0.2) / T), 1.35) + 0.001)), end = p1(t, T + 0.25, 0.5);
    const pic = (i, gray) => cell[`${idOf(imgs[i % imgs.length])}_${i % 12}${gray}${cw}`] || (cell[`${idOf(imgs[i % imgs.length])}_${i % 12}${gray}${cw}`] = (() => { const v = Object.assign(document.createElement("canvas"), { width: Math.ceil(cw), height: Math.ceil(ch) }), g = v.getContext("2d"), m = imgs[i % imgs.length], s = Math.max(cw / m.width, ch / m.height) * (1.1 + 0.9 * fxR((i % 12) + 3)); g.filter = gray ? "grayscale(1) brightness(.5)" : "brightness(.9)"; g.drawImage(m, (cw - m.width * s) * fxR((i % 12) + 9), (ch - m.height * s) * 0.4, m.width * s, m.height * s); return v; })());
    c.fillStyle = "#0E0E10"; c.fillRect(0, 0, W, H); for (let i = 0; i < n; i++) { const x = (i % cols) * cw, y = Math.floor(i / cols) * ch, at = 0.2 + T * Math.pow((i + 1) / N, 1 / 1.35), k = clamp((t - at) / 0.16), s = lerp(1.25, 1, ease.out(k)), last = i === N - 1; fxAt(c, x + cw / 2, y + ch / 2, (c) => { c.drawImage(pic(i, 1), x + 2, y + 2, cw - 4, ch - 4); fxA(c, last ? 1 : 1 - Math.min(1, k * 0.4 + (t - at) * 1.6), (c) => c.drawImage(pic(i, 0), x + 2, y + 2, cw - 4, ch - 4)); }, s, s); if (last && end > 0) { c.save(); c.strokeStyle = "#D9A441"; c.globalAlpha = end; c.lineWidth = 7; c.strokeRect(x + 5, y + 5, cw - 10, ch - 10); c.restore(); } }
    const q = c.createRadialGradient(W * 0.42, H * 0.5, 100, W * 0.42, H * 0.5, W * 0.6); q.addColorStop(0, "rgba(8,8,10,.62)"); q.addColorStop(1, "rgba(8,8,10,0)"); c.fillStyle = q; c.fillRect(0, 0, W, H); const w = mw(num, z, F.窄黑), x = W * 0.42 - w / 2 - z * 0.1, y = H * 0.5 + z * 0.36;
    soft(c, (c) => { bl(c, String(n), x + w, y, z, LT, F.窄黑, "right"); bl(c, unit, x + w + z * 0.06, y, z * 0.26, LT, F.刻宋); bl(c, top, x + z * 0.03, y - z * 0.85, z * 0.1, LT, F.港黑); }, 0.8, 40); fxA(c, end, (c) => soft(c, (c) => bl(c, keep, Math.min(((N - 1) % cols) * cw + 4, W - 40 - mw(keep, 44, F.港黑)), H - ch - 24, 44, "#F0C46A", F.港黑), 0.9, 16));
  };

  // 站在人后：数字从地平线后面升起来，立在天和人之间，人挡住一角；光从背后来，数字下半截暗。sky、man 是两层画面
  out.数字站人后 = (c, o, t) => {
    const { x, y, num, unit = "", top = "", size: z = 760, sky, man } = o, e = p1(t, 0.15, 1.1, ease.outExpo), w = mw(num, z, F.报, 900); sky(c, t); const L = fxL(4, (g) => { g.save(); g.beginPath(); g.rect(0, 0, W, y + z * 0.04); g.clip(); bl(g, num, x, y + z * 0.85 * (1 - e), z, "#FFF3DC", F.报, "left", 900); g.restore(); g.globalCompositeOperation = "source-atop"; const q = g.createLinearGradient(0, y - z * 0.75, 0, y); q.addColorStop(0, "rgba(120,50,10,0)"); q.addColorStop(1, "rgba(70,24,6,.72)"); g.fillStyle = q; g.fillRect(0, 0, W, H); });
    c.drawImage(L, 0, 0); man(c, t); const q = p1(t, 0.9, 0.5, ease.outExpo); fxA(c, q, (c) => soft(c, (c) => { bl(c, top, x + z * 0.03, y - z * 0.82, z * 0.085, LT, F.报, "left", 600); bl(c, unit, x + w * 0.03, y + z * 0.21, z * 0.17, LT, F.刻宋); }));
  };

  // 一大一小：面积按真实比例。旧数字先站在中间，新数字从右边顶进来，把旧的挤到左边，旧的褪灰。a / b = [数字, 说明]
  out.数字一大一小 = (c, o, t) => {
    const { a, b, unit = "", size: z = 640, at = 1 } = o, zb = z * Math.sqrt(+b[0] / +a[0]), big = Math.max(z, zb), k0 = Math.min(1, (z * 1) / big), za = z * k0, z2 = zb * k0, wa = mw(a[0], za, HUA) + za * 0.3, wb = mw(b[0], z2, HUA) + z2 * 0.34, gap = 170, e = p1(t, at, 0.75, ease.outExpo), y = H * 0.72, xa = lerp(W / 2 - wa / 2, W / 2 - (wa + gap + wb) / 2, e), xb = Math.max(lerp(W + 60, W / 2 - (wa + gap + wb) / 2 + wa + gap, e), xa + wa + 30), i = p1(t, 0, 0.5, ease.outExpo);
    const one = (d, z, x, col, al) => fxA(c, al, (c) => { const w = bl(c, d[0], x, y, z, col, HUA); bl(c, unit, x + w + z * 0.04, y, Math.max(56, z * 0.22), col, HUA); bl(c, d[1], x + z * 0.03, y - z * 0.76 - 34, 60, col, F.港黑); }); one(a, za, xa, xMixC(LT, "#77736C", e), i); if (e > 0) one(b, z2, xb, "#FF5A4A", clamp(e * 4));
  };
  const xMixC = (a, b, k) => { const p = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)), A = p(a), B = p(b); return `rgb(${A.map((v, i) => Math.round(lerp(v, B[i], k))).join(",")})`; };

  // 冲出画面：数字大到装不下，下边和左边切掉一点，镜头慢慢往后退；说明和单位放在右上的空处
  out.数字冲出画面 = (c, o, t) => {
    const { num, unit = "", top = [], size: z = 1280, col = LT } = o, N = +num, w = mw(num, z, HUA), n = Math.round(N * ease.out(clamp((t - 0.05) / 0.9))), s = 1 + 0.22 * (1 - p1(t, 0, 1.6, ease.outExpo)) - 0.006 * t, tx0 = -z * 0.03 + w + z * 0.05; c.save(); c.translate(W * 0.3, H * 0.6); c.scale(s, s); c.translate(-W * 0.3, -H * 0.6); fxA(c, p1(t, 0, 0.2), (c) => soft(c, (c) => bl(c, String(n), -z * 0.03 + w, H + z * 0.09, z, col, HUA, "right"), 0.5, 60)); c.restore();
    const q = p1(t, 0.7, 0.5, ease.outExpo); fxA(c, q, (c) => soft(c, (c) => { bl(c, unit, tx0, 212, 190, col, F.刻宋); top.forEach((s, i) => bl(c, s, tx0 + 6, 284 + i * 62, 48, col, F.港黑)); }));
  };
  return { F, ...out };
})();

const MAT_SET = {   // 动作用哪个花字、什么字体、放哪、多大；tint 是只在这一处换的重点色，跟着底图走
  "升起·左下宋体": { fx: "逐字升起", font: "LBSong", x: 640, y: 880, size: 128 },
  "落定·泼墨顶满": { fx: "放大落定", font: "TXInk", x: 1015, y: 540, size: 760 },
  "填实·片头编号": { fx: "空心填实", font: "TXCon", x: 680, y: 780, size: 400 },
  "扫光·天边刻宋": { fx: "扫光点亮", font: "TXKe", x: 600, y: 270, size: 240, tint: { accent: "#FFB061", muted: "#B5A596" } },
  "合拢·横贯下方": { fx: "上下合拢", font: "TXWolf", x: 960, y: 830, size: 380 },
  "冲入·靠右放大": { fx: "高速冲入", font: "LBTitle", x: 1240, y: 560, size: 520 },
  "故障·靠左港黑": { fx: "故障换字", font: "LBGang", x: 720, y: 560, size: 270, tint: { accent: "#C8242F", pop: "#8E8A84", muted: "#A9A59E" } },
  "错推·左上宋体": { fx: "遮罩错推", font: "LBSong", x: 430, y: 240, size: 215 },
  "翻字·立在地上": { fx: "立体翻字", font: "LBFat", x: 960, y: 820, size: 360 },
  "聚字·日出泼墨": { fx: "粒子聚字", font: "TXInk", x: 960, y: 500, size: 560, tint: { accent: "#FFB061" } },
  "立字·人物两侧": { fx: "左右立字", font: "TXKe", x: 960, y: 215, size: 210, gap: 610 },
};
const MAT_FN = {"译文贴纸条": "译文盖行", "传单盖章": "盖章", "课本批注": "拆词细讲", "稿纸改字": "改稿", "塑料标签机": "标签机", "机场翻牌": "翻牌", "红笔圈重点": "划重点", "词典缩写": "缩写", "高低竖排": "竖排", "天空压字": "压字", "输入框打字": "输入框", "数字压实拍": "大数字"};
let matP = null; const matLoad = (dir = MAT_DIR) => (matP = matP || MatLabel.load(dir));
const fxReal = (n, c, o, t) => {
  if (!MAT_USE.real[n]) throw new Error("真材质里没有“" + n + "”"); const k = MAT_FN[n] || n;
  MatLabel.scope(JSON.stringify(o, (key, v) => (/^(x|y|at|step|T|t0|imgs)$/.test(key) || typeof v === "function" ? undefined : v)) + HUA + PAL.pop + PAL.accent + PG().light); c.save(); try { (MatLabel[k] || MatText[k])(c, o, t); } finally { c.restore(); MatLabel.scope(""); }
};
const fxSet = (n, c, s, t, o = {}) => {
  const d = MAT_SET[n]; if (!d) throw new Error("花字配法里没有“" + n + "”"); if (t < 0) return; const { fx, font, tint, ...p } = d, h = HUA, q = PAL; HUA = font; if (tint) PAL = { ...PAL, ...tint };
  c.save(); try { FX.text[fx](c, s, { col: "#F5F0E6", ...p, ...o }, t); } finally { c.restore(); HUA = h; PAL = q; }
};
// 登记到动效库
Object.assign(FX_USE, MAT_USE); FX_ONCE.push(...MAT_ONCE);
for (const [u, L] of Object.entries({ 摆证据: ["原文高亮", "译文贴纸条", "小票"], 讲原理: ["课本批注", "词典缩写", "输入框打字"], 报数字: ["胶带格纸", "小票", "机场翻牌", ...Object.keys(MAT_USE.real).filter((n) => n.startsWith("数字"))], 作对比: ["数字一大一小", "吊牌", "稿纸改字", "传单盖章"] })) if (FX_FOR[u]) FX_FOR[u].push(...L.map((n) => "real/" + n));
