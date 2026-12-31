#!/usr/bin/env python3
"""把 storyboard.json 生成一个可双击打开的 HTML 分镜表（图片和片段都嵌在文件里，能直接发人）。
用法：python3 make_storyboard.py storyboard.json 输出.html      目标已存在就停下，换新版本号，不覆盖旧表。

每一镜的画面：一镜一行，动效镜头放一组关键画面，用 frames（规则 2.2）；真人、简单素材放一张，用 media。
  "frames": [{"film": 秒 或 "src": "图.png", "word": "念到的词", "cap": "这时画面在发生什么"}, …]
  动效镜头 3 张：开始、变化、落定；复杂的最多 5 张。按时间顺序排，最后一张是落定的样子。确实一张就够的，写 "onepic": "原因"；素材还没到的，写 "wait": "缺什么"
  "film" 是成片秒数，要先用同目录的 从工程截镜头.py 截成图，再拿它写出的新 json 来出表；"word" 念到哪个词、"cap" 画面在发生什么，每张都要写
media 默认只用前两种静态图；后两种会动的，要在最外层写 "clips": true 才放行（规则 2.2）：
  {"src": "素材.mp4", "at": 12.3}                       静态帧，真人口播等没有动效的镜头
  {"src": "图.png"}                                     静态图
  {"src": "素材.mp4", "in": 12.3, "out": 16.0}          片段，网页里直接播放；可加 "crop": "w:h:x:y"
  {"draw": "demo.html", "in": 0, "out": 4}              动效页：页面提供 window.draw(秒)、window.READY、<canvas id=stage>，逐帧渲染
  可选 "poster": 秒，指定没播放时显示哪一帧（默认片段 60% 处）
"fx"：这一镜用了动效库（web/library.js）里的哪些，写中文名，会自动查重：
  {"in": "侧滑减速", "out": "合拢成线", "cut": "圆形扩散", "text": "贴片标题", "cloud": "...", "data": "...", "bg": "细网格"}   多个就写成数组
  "bg"、"link" 同理；"hl" 是重点高亮的做法（web/highlight.js）
"own"：专门为这一镜做的设计，至少两层：动作、情绪（缓动和停顿）、质感、衔接；动效镜头 fx 和 own 至少写一个，否则不出表
"need"：观众听完这句还缺什么；"give"：这一镜的画面补了什么。除了真人、成片原声，每镜都要写，先写这两项再想画面和字（规则零章）
"note"：待确认，只放真要用户拍板的事；"memo"：备注，其他说明放这里
"tail"：true = 片尾黑场，不查 1.5 秒
"text"：大字。默认不写；写了就要在 "more" 里写它比口播多说了什么。全片 5 分钟以内最多 4 处（相邻几镜算 1 处），更长的每多 1 分钟加 1 处
"same"：大字和口播一样、但确实要放的原因，如“重音空镜，用户定的”；写了它就不用写 more
"label"：贴着东西的小标注，只写“这是谁、这是什么”，不算大字、不限次数
"shape"：这一镜的主要造型或版式，如 "三卡并排"、"天平"、"流程线"，可写数组；同名的全片最多出 2 次（相邻算 1 次）
"reuse"：有意让老画面、老造型再出现的原因，如“同一张图只改一处”；写了就不计入 shape、chart 的次数
"chart"：true / false，柱状、条形、推子这类图形镜头；不写就按画面说明里的字判断
"fxo"：调过的参数，如 {"in/侧滑减速": {"dur": 0.6, "ease": "outExpo", "word": "运镜"}}，一般由网页里“换动效”产生，不用手写
"palette"（写在最外层）：这期的配色代号（web/palettes.js 里的字母），换动效的面板按它上色
只查重、不出表：python3 make_storyboard.py --check storyboard.json
把用户在网页里换的动效写回分镜：python3 make_storyboard.py --apply 意见.txt storyboard.json 新的.json   （意见.txt = 用户发回来的整段文字）
"kind": "motion" = 有动画 / 动效，"clip" = 素材片段，"still" = 静态。相对路径按 json 所在文件夹算。"""
import asyncio, base64, json, math, os, re, subprocess, sys, tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__)); WEB = os.environ.get("JIANJI_WEB") or os.path.normpath(f"{HERE}/../../web")      # 动效库在剪辑规则文件夹里，由 studio_cli.py storyboard 传进来
VF = "scale=960:540:force_original_aspect_ratio=decrease,pad=960:540:(ow-iw)/2:(oh-ih)/2,setsar=1"


def ff(*a):
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, a)], capture_output=True, encoding='utf-8', errors='replace')
    if r.returncode: raise RuntimeError(r.stderr[-400:])


ENC = ["-an", "-c:v", "libx264", "-preset", "medium", "-crf", "25", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]


CN = {"in": "进场", "out": "出场", "cut": "转场", "text": "花字", "real": "真材质", "set": "花字配法", "cloud": "词云", "data": "数据", "act": "讲解画面", "bg": "底图", "link": "串场", "hl": "重点高亮"}
MORE = {"mix": "整镜", "mv": "运镜", "walk": "连着走", "d3": "三维", "scr": "屏幕"}      # 能登记，但不查重：这几类的名字不在 library.js 里


def pics(s):
    """这一镜要放的画面，统一成列表；没写就是空的。"""
    return s.get("frames") or ([s["media"]] if s.get("media") else [])


def check_frames(shots):
    """动效镜头要看得出开始、变化、落定（规则 2.2）。返回必须改的问题。"""
    out = []
    for s in shots:
        L = s.get("frames") or []; n = f'镜 {s["no"]}'; mo = s.get("kind") == "motion" and s.get("type") != "真人"
        if s.get("frames") and s.get("media"): out.append(f"{n}：frames 和 media 只写一个")
        if mo and len(L) < 3 and not s.get("onepic") and not s.get("wait"): out.append(f"{n}：动效镜头要放 3 张（开始、变化、落定），现在 {len(pics(s))} 张；一张就够的写 onepic 说明原因，素材没到的写 wait")
        if s.get("onepic") and len(pics(s)) != 1: out.append(f"{n}：写了 onepic 就只放 1 张，现在 {len(pics(s))} 张；素材没到的改写 wait")
        if len(L) > 5: out.append(f"{n}：放了 {len(L)} 张，最多 5 张。装不下说明该拆镜")
        if any(f.get("out") is not None or f.get("draw") or isinstance(f.get("film"), list) for f in L): out.append(f"{n}：frames 里只放静态图")
        if len(L) > 1 and any(not (f.get("cap") or "").strip() for f in L): out.append(f"{n}：每张都要写 cap，说明这时画面在发生什么")
        if any(not (f.get("word") or "").strip() for f in L): out.append(f"{n}：每张都要写 word，念到哪个词；没有口播的写“（停顿）”")
        t = [f["film"] for f in L if isinstance(f.get("film"), (int, float))]
        if t != sorted(set(t)): out.append(f"{n}：frames 没按时间顺序排，或有两张是同一刻")
    return out


def groups(ix):
    """把相邻的镜头并成一组：[3,4,9] → [[3,4],[9]]"""
    g = []
    for i in sorted(set(ix)): g[-1].append(i) if g and i - g[-1][-1] == 1 else g.append([i])
    return g


def check_fx(shots):
    """同一条片子里动效别重样：转场和惊喜款 1 次，其他最多 2 次、两次中间至少隔 3 镜；写了 reuse 的不算；相邻几镜连着用算一组、只算 1 次。底图不查次数，只提醒别超过 3 种。"""
    js = open(f"{WEB}/library.js", encoding="utf-8").read()
    lib = json.loads(re.search(r"const FX_USE = (\{.*?\n\});", js, re.S)[1]); once = json.loads(re.search(r"const FX_ONCE = (\[.*?\]);", js, re.S)[1])
    bk = re.search(r"const U = \{(.*?)\}; Object", open(f"{WEB}/backs.js", encoding="utf-8").read())[1]; lib["bg"].update(re.findall(r'(\S+?): "(.*?)"', bk))
    mt = open(f"{WEB}/materials.js", encoding="utf-8").read(); lib.update(json.loads(re.search(r"const MAT_USE = (\{.*?\n\});", mt, re.S)[1])); once += json.loads(re.search(r"const MAT_ONCE = (\[.*?\]);", mt)[1])
    hl = re.search(r"const HL_USE = \{(.*?)\n\};", open(f"{WEB}/highlight.js", encoding="utf-8").read(), re.S)[1]; lib["hl"] = re.findall(r"^  (\w+):", hl, re.M); once += ["砸下", "扫光"]
    used, bad, tip = {k: {} for k in CN}, [], []
    for i, s in enumerate(shots):
        fx = s.get("fx") or {}; again = bool(s.get("reuse"))
        for k, v in fx.items():
            if k in MORE: continue
            if k not in CN: bad.append(f'镜 {s["no"]}：fx 里没有“{k}”这一类'); continue
            for n in [v] if isinstance(v, str) else v:
                if n not in lib[k]: bad.append(f'镜 {s["no"]}：{CN[k]}里没有“{n}”，看 web/动效库.html')
                elif not again or k == "bg": used[k].setdefault(n, []).append((i, s["no"]))
    for k in CN:
        if k == "bg":
            if len(used[k]) > 3: tip.append(f"底图用了 {len(used[k])} 种，看着会散，收到 1–3 种")
            continue
        if k == "hl":   # 放大可以连着用，其他做法不要连着两处
            seq = sorted((i, no, n) for n, at in used[k].items() for i, no in at)
            tip += [f'重点高亮“{b[2]}”连着两处都用（镜 {a[1]}、{b[1]}），换一种或用放大' for a, b in zip(seq, seq[1:]) if a[2] == b[2] != "放大" and b[2] not in once]
        free = [n for n in lib[k] if n not in used[k] and n not in once]
        for n, at in used[k].items():
            grp = groups([x[0] for x in at]); g = len(grp)
            why = "是惊喜款，只能用 1 次" if n in once and g > 1 else "" if k == "hl" else f"是转场，用了 {g} 次，全片只用 1 次" if k in ("cut", "link") and g > 1 else f"用了 {g} 次，最多 2 次" if g > 2 else "两次隔得太近" if g == 2 and grp[1][0] - grp[0][-1] <= 3 else ""
            if why: tip.append(f'{CN[k]}“{n}”{why}（镜 {"、".join(str(a[1]) for a in at)}）。没用过的：{"、".join(free[:6]) or "都用过了"}')
    return bad, tip


def picker():
    """把 web/动效库.html 打成一个独立页面（代码、示例图、字体都嵌进去），给“换动效”用。只带动效和高亮，不带曲线、风格、字体三个标签。"""
    import io
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from PIL import Image
    h = open(f"{WEB}/动效库.html", encoding="utf-8").read(); b64 = lambda b: base64.b64encode(b).decode()
    for tag in (r"<!--MORE-->.*?<!--MORE-END-->", r"/\*MORE\*/.*?/\*MORE-END\*/"): h = re.sub(tag, "", h, flags=re.S)
    h = re.sub(r'<script src="([^"]+)"></script>', lambda m: "<script>" + open(f"{WEB}/{m[1]}", encoding="utf-8").read().replace("</script", "<\\/script") + "</script>", h)
    # 字体只留常用字（GB2312 一级，约 3755 个）加本页出现过的字，生僻字会显示成系统字体
    face = ""
    for fam, file in (("HouZun", "猴尊宋体.ttf"), ("PuHuiBold", "PuHui-Bold.ttf")):
        f = TTFont(f"{WEB}/fonts/{file}"); o = subset.Options(); o.flavor = "woff"; o.layout_features = []; o.hinting = False; o.notdef_outline = True
        s = subset.Subsetter(o); s.populate(text="".join(bytes([a, b]).decode("gb2312", "ignore") for a in range(0xA1, 0xD8) for b in range(0xA1, 0xFF)) + "".join(map(chr, range(32, 127))) + "¥￥" + h); s.subset(f)
        f.flavor = "woff"; w = io.BytesIO(); f.save(w); face += f"@font-face{{font-family:{fam};src:url(data:font/woff;base64,{b64(w.getvalue())})}}"
    h = re.sub(r"/\*FONTS\*/.*?/\*FONTS-END\*/", lambda _: face, h, flags=re.S)
    def img(n, fmt):
        i = Image.open(f"{WEB}/demo_img/{n}"); i.thumbnail((960, 960)); x = io.BytesIO(); (i if fmt == "webp" else i.convert("RGB")).save(x, fmt, quality=80); return f"data:image/{fmt};base64,{b64(x.getvalue())}"
    ims = {"a": img("a.jpg", "jpeg"), "b": img("b.jpg", "jpeg"), "h": img("h.jpg", "jpeg"), "cut": img("cut.png", "webp")}
    h = h.replace("</head>", f"<script>window.FX_EMBED=1;window.FX_IMG={json.dumps(ims)}</script></head>", 1)
    return json.dumps(h, ensure_ascii=False).replace("<", "\\u003c")


def apply(note, src, out):
    """把用户发回来的“动效数据”写进分镜 json，另存一份，不改原文件。"""
    if os.path.exists(out): sys.exit(f"已存在：{out}，换个名字")
    m = re.search(r"动效数据[^：]*：\s*(\{.*\})", open(note, encoding="utf-8").read())
    if not m: sys.exit("这段意见里没有“动效数据”，说明没换过动效")
    new = json.loads(m[1]); D = json.load(open(src, encoding="utf-8")); by = {str(s["no"]): s for s in D["shots"]}
    miss = [n for n in new if n not in by]
    if miss: sys.exit(f"分镜里没有这些镜号：{'、'.join(miss)}，是不是拿错版本了")
    for no, L in new.items():
        s = by[no]; fx = {}
        for e in L: fx.setdefault(e["k"], []).append(e["n"])
        s["fx"] = {k: v[0] if len(v) == 1 else v for k, v in fx.items()}; s["fxo"] = {f'{e["k"]}/{e["n"]}': e["o"] for e in L if e.get("o")}
        if not s["fxo"]: del s["fxo"]
    bad, tip = check_fx(D["shots"])
    if bad: sys.exit("动效名写错了：\n" + "\n".join(bad))
    json.dump(D, open(out, "x", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"改了 {len(new)} 镜（{'、'.join(new)}）→ {out}\n" + ("\n".join(tip) if tip else "动效查重：没有重样"))


CHART = re.compile(r"柱子|柱状|成本柱|积分柱|条形|推子|折线|饼图|进度条|水平仪|仪表盘|两根条|拼成.{0,3}条")


def check_plain(shots):
    """分镜干不干巴（规则 2.2）：不过关就不出表。返回必须改的问题。"""
    out = []; no = lambda L: "、".join(str(s["no"]) for s in L)
    nk = [s for s in shots if not s.get("kind") and len(s.get("frames") or []) > 1]
    if nk: out.append(f"镜 {no(nk)}：放了一组画面却没写 kind，会动的写 \"motion\"")
    fx = [s for s in shots if s.get("kind") == "motion" and "真人" != s.get("type") and not s.get("fx") and not s.get("own")]
    thin = [s for s in shots if s.get("kind") == "motion" and "真人" != s.get("type") and not s.get("fx") and s.get("own") and len(re.sub(r"\s", "", str(s["own"]))) < 15]
    if thin: out.append(f"镜 {no(thin)}：own 写得太短，看不出设计。写清动作、情绪、质感、衔接里的至少两样")
    if fx: out.append(f"镜 {no(fx)}：动效镜头没写设计。用了库里的写 fx，专门做的写 own（动作、情绪缓动、质感、衔接，至少两层）")
    sh = [s for s in shots if round(s["dur"] * 30) < 45 and not s.get("tail")]
    if sh: out.append(f"镜 {no(sh)}：短于 1.5 秒，合并或加长（规则 7.1）")
    shp = {}
    for i, s in enumerate(shots):
        for n in [] if s.get("reuse") else [s["shape"]] if isinstance(s.get("shape"), str) else s.get("shape") or []: shp.setdefault(n, []).append(i)
    for n, ix in shp.items():
        if len(groups(ix)) > 2: out.append(f"镜 {no([shots[i] for i in ix])}：造型“{n}”出了 {len(groups(ix))} 次，全片最多 2 次，换个样子；有意让它回来的写 reuse 说明原因")
    ch = [s for s in shots if not s.get("reuse") and (s["chart"] if "chart" in s else CHART.search(s.get("desc", "")))]
    nc = len(groups([i for i, s in enumerate(shots) if s in ch]))      # 连着几镜讲同一张图算 1 次
    if nc > 2: out.append(f"镜 {no(ch)}：柱子、推子这类图形出了 {nc} 次，全片最多 2 次，而且两次长得要明显不同；其余改用真实画面、实物")
    has = lambda s, k: bool(str(s.get(k) or "").strip())
    nd = [s for s in shots if s.get("type") not in ("真人", "成片") and not (has(s, "need") and has(s, "give"))]
    if nd: out.append(f"镜 {no(nd)}：先写“听完还缺什么”（need）和“画面补了什么”（give），再定画面和字（规则零章）")
    big = [i for i, s in enumerate(shots) if has(s, "text")]; mo = [shots[i] for i in big if not has(shots[i], "more") and not has(shots[i], "same")]
    if mo: out.append(f"镜 {no(mo)}：大字没写比口播多说了什么（more）。说不出来就去掉；只是名字、规格的改成小标注 label；确实要和口播一样的写 same 说明原因")
    mins = sum(s["dur"] for s in shots) / 60; top = 4 + max(0, math.ceil(mins - 5)); g = sum(1 for k, i in enumerate(big) if not (k and big[k - 1] == i - 1 and str(shots[i]["text"]).strip() == str(shots[i - 1]["text"]).strip()))      # 同一行字连着几镜才算 1 处
    if g > top: out.append(f"大字出了 {g} 处（镜 {no([shots[i] for i in big])}），这条片子最多 {top} 处，留最要紧的，其余交给画面或改成小标注")
    return out


def near(S, R):
    """同一镜相邻两张画面差别太小的，列出来提醒。"""
    import io
    from PIL import Image, ImageChops, ImageStat
    op = lambda b: Image.open(io.BytesIO(base64.b64decode(b))).convert("L").resize((192, 108)); out = []
    for s, L in zip(S, R):
        g = [op(j) for j, _ in L]
        for k, (a, b) in enumerate(zip(g, g[1:]), 1):
            if ImageStat.Stat(ImageChops.difference(a, b)).mean[0] < 1.2: out.append(f'镜 {s["no"]}：第 {k}、{k + 1} 张')
    return out


async def render(pages, tmp, fps=30):
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b = await p.chromium.launch(channel=__import__('os').environ.get('JIANJI_BROWSER','chrome'), args=["--allow-file-access-from-files"])
        for i, m, path in pages:
            n = round((m["out"] - m["in"]) * fps); d = f"{tmp}/r{i}"; os.makedirs(d)
            async def work(k):
                g = await b.new_page(); errs = []; g.on("pageerror", lambda e: errs.append(str(e)))
                await g.goto("file://" + path); await g.wait_for_function("window.READY", timeout=20000)
                for f in range(k, n, 5):
                    s = await g.evaluate("t=>{draw(t);return document.getElementById('stage').toDataURL('image/jpeg',.92)}", m["in"] + f / fps)
                    open(f"{d}/{f:05d}.jpg", "wb").write(base64.b64decode(s.split(",")[1]))
                if errs: raise RuntimeError(f"镜 {i} 动效页报错：{errs[0]}")
            await asyncio.gather(*map(work, range(5)))
            ff("-framerate", fps, "-i", f"{d}/%05d.jpg", "-c:v", "libx264", "-crf", 14, "-pix_fmt", "yuv420p", f"{tmp}/r{i}.mp4")
        await b.close()


def main(src, out):
    if out and os.path.exists(out): sys.exit(f"已存在：{out}\n为了不盖掉旧版，请换一个版本号。")
    base = os.path.dirname(os.path.abspath(src)); D = json.load(open(src, encoding="utf-8")); S = D["shots"]
    ids = [str(s["no"]) for s in S]; assert len(set(ids)) == len(ids), "镜号有重复"
    odd = [f'镜 {s["no"]}：fx 要写成 {{"cut": "圆形扩散", "bg": "细网格"}} 这样，现在是 {type(s["fx"]).__name__}' for s in S if s.get("fx") and not isinstance(s["fx"], dict)]
    odd += [f'镜 {s["no"]}：画面要写 film（成片秒）、src（图或视频）或 draw，现在只有 {"、".join(m) or "空的"}' for s in S for m in pics(s) if not any(m.get(k) is not None for k in ("film", "src", "draw"))]
    if odd: sys.exit("字段写法不对：\n" + "\n".join(odd))
    bad, tip = check_fx(S)
    if bad: sys.exit("动效名写错了：\n" + "\n".join(bad))
    if tip: sys.exit("动效重样，先改再出表：\n" + "\n".join(tip))
    ex = [f'镜 {s["no"]} {MORE[k]}“{v if isinstance(v, str) else "、".join(v)}”' for s in S for k, v in (s.get("fx") or {}).items() if k in MORE]
    print("动效查重：没有重样" + (f"。这几类只登记、没查重，自己看一眼：{'；'.join(ex)}" if ex else ""))
    dry = check_plain(S)
    if dry: sys.exit("分镜太干，先改再出表：\n" + "\n".join(dry))
    print("干巴检查：通过")
    few = check_frames(S)
    fm = [str(s["no"]) for s in S if any(m.get("film") is not None and not m.get("src") for m in pics(s))]
    if fm and out: few.append(f"镜 {'、'.join(fm)}：写的是成片秒数 film，先跑 从工程截镜头.py 截成图，再用它写出的 json 出表")
    if few: sys.exit("画面张数不对，先改再出表：\n" + "\n".join(few))
    clip = [str(s["no"]) for s in S if (s.get("media") or {}).get("out") is not None]
    if clip and not D.get("clips"): sys.exit(f"镜 {'、'.join(clip)}：高光帧是会动的片段。分镜表只放静态图（规则 2.2），动效留到成片做；用户点名要会动的，在最外层写 \"clips\": true")
    if out is None: return
    P = lambda f: os.path.join(base, os.path.expanduser(f))
    miss = [f'镜 {s["no"]}：{f}' for s in S for m in pics(s) for f in [m.get("src") or m.get("draw")] if f and not os.path.exists(P(f))]
    if miss: sys.exit("找不到素材：\n" + "\n".join(miss))
    with tempfile.TemporaryDirectory() as tmp:
        dr = [(i, s["media"], P(s["media"]["draw"])) for i, s in enumerate(S) if (s.get("media") or {}).get("draw")]
        if dr: asyncio.run(render(dr, tmp))

        def one(a):
            i, m = a
            f, t0, t1 = (f"{tmp}/r{i}.mp4", 0, m["out"] - m["in"]) if m.get("draw") else (P(m["src"]), m.get("in"), m.get("out"))
            vf = (f'crop={m["crop"]},' if m.get("crop") else "") + VF; jpg, mp4 = f"{tmp}/{i}.jpg", f"{tmp}/{i}.mp4"; clip = t1 is not None
            off = m["in"] if m.get("draw") else 0
            at = (m["poster"] - off if "poster" in m else t0 + (t1 - t0) * 0.6) if clip else m.get("at")
            ff(*(["-ss", at] if at is not None else []), "-i", f, "-frames:v", 1, "-vf", vf, "-q:v", 4, jpg)
            if clip: ff("-ss", t0, "-t", t1 - t0, "-i", f, "-vf", vf + ",fps=30", "-threads", 2, *ENC, mp4)
            rd = lambda x: base64.b64encode(open(x, "rb").read()).decode()
            return rd(jpg), rd(mp4) if clip else None

        with ThreadPoolExecutor(5) as e: W = [(i, k, m) for i, s in enumerate(S) for k, m in enumerate(pics(s))]; Z = list(e.map(one, [(i if s_.get("media") else f"{i}_{k}", m) for i, k, m in W for s_ in [S[i]]]))
        R = [[z for (i, _, _), z in zip(W, Z) if i == n] for n in range(len(S))]
        same = near(S, R)
        if same: print("前后两张几乎一样，看不出在动，换个时刻截：\n" + "\n".join(same))
    t = 0; blobs = []
    for s, L in zip(S, R):
        v = L[0][1] if L else None; fr = s.pop("frames", None)
        s["start"] = round(s.get("start", t), 2); t += s["dur"]; s.pop("media", None); s["img"] = bool(L); s["clip"] = bool(v)
        s.setdefault("kind", "clip" if v else "still")
        if len(L) > 1: s["pics"] = [{"word": f.get("word", ""), "cap": f["cap"]} for f in fr]
        for k, (j, _) in enumerate(L):      # 最后一张（落定）用 j-镜号，前面几张用 j-镜号-序号
            blobs.append(f'<script type="text/plain" id="j-{s["no"]}{"" if k == len(L) - 1 else f"-{k}"}">{j}</script>')
        if v: blobs.append(f'<script type="text/plain" id="v-{s["no"]}">{v}</script>')
    h = open(f"{HERE}/template.html", encoding="utf-8").read().replace('127.0.0.1:8785', '127.0.0.1:'+os.environ.get('FENJING_PORT', '8785'))      # 和分镜直连用同一个端口
    esc = lambda x: str(x).replace("&", "&amp;").replace("<", "&lt;")
    h = h.replace("__TITLE__", esc(f'{D["title"]} 分镜表 {D["version"]}')).replace("__DATA__", json.dumps(D, ensure_ascii=False).replace("</", "<\\/")).replace("__PICKER__", picker()).replace("__BLOBS__", "\n".join(blobs))
    open(out, "x", encoding="utf-8").write(h)
    print(f'{len(S)} 镜，{sum(map(len, R))} 张画面，{sum(s["clip"] for s in S)} 个可播放片段，{t:.1f} 秒，{os.path.getsize(out) / 1e6:.1f} MB → {out}')


if __name__ == "__main__":
    if len(sys.argv) == 5 and sys.argv[1] == "--apply": sys.exit(apply(*sys.argv[2:]))
    if len(sys.argv) != 3: sys.exit(__doc__)
    main(sys.argv[2], None) if sys.argv[1] == "--check" else main(*sys.argv[1:])
