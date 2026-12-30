"""在网页里看文件：文本代码、图片、PDF、音视频、Office、压缩包。只有 create() 和 save() 会动文件。

内容分两步取：describe() 说明这是什么、带上文字；图片这类由网页凭一次性的取件号到 /file/ 取。
"""
import base64, gzip, hashlib, html, mimetypes, os, plistlib, re, secrets, shutil, stat, subprocess, sys, tarfile, tempfile, threading, zipfile
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import disk
import osapi

WIN = sys.platform == "win32"

ROOM = 1_000_000  # 文字一次最多给这么多字节
MOST = 3000       # 压缩包最多列这么多项
IMAGE = {".png": "image/png", ".apng": "image/apng", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".jfif": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
         ".bmp": "image/bmp", ".ico": "image/x-icon", ".avif": "image/avif", ".svg": "image/svg+xml"}
CONVERT = {".heic", ".heif", ".tif", ".tiff", ".psd", ".icns", ".jp2", ".tga", ".dng", ".cr2", ".cr3", ".nef", ".arw", ".raf", ".rw2", ".orf"}  # 浏览器不认，先转成 PNG
VIDEO = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm", ".mkv": "video/webm", ".ogv": "video/ogg", ".3gp": "video/3gpp"}
AUDIO = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg", ".flac": "audio/flac"}
OFFICE = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".rtf", ".pages", ".numbers", ".key", ".odt"}
ZIPS = {".zip", ".jar", ".apk", ".aab", ".aar", ".ipa", ".xapk", ".apks", ".whl", ".war", ".epub", ".skill"}
TARS = {".tar", ".tgz", ".tbz", ".txz", ".7z", ".rar"}
if WIN:
    _win_user = re.sub(r"[^A-Za-z0-9_.-]", "_", os.environ.get("USERNAME") or "user")
    WORK = Path(tempfile.gettempdir()).resolve() / f"ccdesk-look-{_win_user}"
else:
    WORK = Path(tempfile.gettempdir()) / f"ccdesk-look-{os.getuid()}"  # 转换出来的预览，可以随时删
# HTML、SVG 里可能有脚本，而这个网页能操作对话：一律关进沙箱，不许运行脚本，也不许联网
CAGE = "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; frame-ancestors 'self'"
# 看网页效果：脚本能跑、能从 https 加载东西，但关在没有身份的沙箱里，读不到管理台，也读不到别的本机服务。{} 换成这一份的取件地址，本机只许取它
WEB = "sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-forms allow-modals allow-downloads; default-src {} https: data: blob: 'unsafe-inline' 'unsafe-eval'; form-action https:; frame-ancestors 'self'"
# 沙箱里一碰 localStorage 就报错，很多网页会因此停在半路，给一份只在内存里的
STORE = b"""<script>for(const k of["localStorage","sessionStorage"])try{window[k]}catch(e){const m=new Map,s={getItem:k=>m.has(k+"")?m.get(k+""):null,setItem:(k,v)=>{m.set(k+"",v+"")},removeItem:k=>{m.delete(k+"")},clear:()=>m.clear(),key:i=>[...m.keys()][i]??null,get length(){return m.size}};Object.defineProperty(window,k,{value:s,configurable:true})}</script>"""
tickets, lock, making, saving = OrderedDict(), threading.Lock(), threading.Lock(), threading.Lock()


def ticket(real, mime):
    """给一个文件发取件号。号是随机的，别的网页猜不到；同一个文件重复用同一个号。"""
    with lock:
        for k, v in tickets.items():
            if v == (real, mime):
                tickets.move_to_end(k)
                break
        else:
            k = secrets.token_urlsafe(18)
            tickets[k] = (real, mime)
            while len(tickets) > 2000:
                tickets.popitem(last=False)
    return "/file/" + k + "/"


def web_page(real):
    """网页的预览地址。它常会用到旁边和上几层文件夹里的图片、脚本，所以按原来的层级提供；最多往上三层，不到个人目录。"""
    top, home = os.path.dirname(real), os.path.realpath(Path.home())
    if WIN:
        users_dir = os.path.dirname(home)
        for _ in range(3):
            up = os.path.dirname(top)
            if (up == top or os.path.basename(top).startswith(".") or not os.path.basename(up)
                    or osapi.win_eq(up, home) or osapi.win_eq(up, users_dir)):
                break
            top = up
        return ticket(top, "web") + quote(os.path.relpath(real, top).replace("\\", "/"))
    for _ in range(3):
        up = os.path.dirname(top)
        if os.path.basename(top).startswith(".") or up in ("/", "/private", "/Volumes", "/Users", home):
            break
        top = up
    return ticket(top, "web") + quote(os.path.relpath(real, top))


def web_file(top, inner):
    """网页要的某个文件：只能在 top 里面，点开头的隐藏文件不给。"""
    if WIN:
        parts = inner.rstrip("/").split("/") if inner else []
        if inner.startswith("/") or any(x.startswith(".") or osapi.win_valid_name(x) for x in parts):
            raise disk.Problem("网页要的这个文件找不到")
        path = os.path.join(top, *parts)
        if not osapi.win_plain(path):
            raise disk.Problem("网页要的这个文件找不到")
        if os.path.isdir(path):
            path = os.path.join(path, "index.html")
        if not osapi.win_below(path, top) or not os.path.isfile(path):
            raise disk.Problem("网页要的这个文件找不到")
        real = osapi.win_long(path)
        if not osapi.win_below(real, top) or any(x.startswith(".") for x in os.path.relpath(real, top).split(os.sep)):
            raise disk.Problem("网页要的这个文件找不到")
        ext = os.path.splitext(real)[1].lower()
        return real, IMAGE.get(ext) or {".js": "text/javascript", ".mjs": "text/javascript"}.get(ext) or mimetypes.guess_type(real)[0] or "application/octet-stream"
    real = os.path.realpath(os.path.join(top, inner))
    if os.path.isdir(real):
        real = os.path.join(real, "index.html")
    if any(x.startswith(".") for x in inner.split("/")) or not real.startswith(os.path.realpath(top) + "/") or not os.path.isfile(real):
        raise disk.Problem("网页要的这个文件找不到")
    ext = os.path.splitext(real)[1].lower()
    return real, IMAGE.get(ext) or {".js": "text/javascript", ".mjs": "text/javascript"}.get(ext) or mimetypes.guess_type(real)[0] or "application/octet-stream"


def send_page(handler, real, rules):
    """网页本身：补上内存版 localStorage 再发。"""
    with open(real, "rb") as f:
        data = f.read()
    if data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        at = re.match(rb"(?is)(?:\xef\xbb\xbf)?\s*(?:<!--.*?-->\s*)*(?:<!doctype[^>]*>)?\s*(?:<html[^>]*>)?\s*(?:<head[^>]*>)?", data).end()
        data = data[:at] + STORE + data[at:]
    handler.send_response(200)
    handler.send_header("Content-Type", "text/html" + ("" if b"charset" in data[:len(STORE) + 4096].replace(STORE, b"").lower() or data[:2] in (b"\xff\xfe", b"\xfe\xff") else "; charset=utf-8"))
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "private, no-cache")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Referrer-Policy", "no-referrer")
    handler.send_header("Content-Security-Policy", rules)
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except (BrokenPipeError, ConnectionResetError):
        handler.close_connection = True


def fetch(path):
    """/file/<取件号>/<里面的文件> -> (真实路径, 类型)。取件号指向文件夹时，只能取它里面的文件。"""
    k, _, inner = path[len("/file/"):].partition("/")
    with lock:
        hit = tickets.get(k)
    if not hit:
        raise disk.Problem("这个链接已经失效，请重新打开文件")
    real, mime = hit
    if mime == "web":
        return web_file(real, inner)
    if WIN and not osapi.win_plain(real):
        raise disk.Problem("文件路径无效")
    if os.path.isdir(real):
        if WIN:
            return web_file(real, inner or "Preview.html")
        real = os.path.join(real, os.path.basename(inner) or "Preview.html")
        mime = mimetypes.guess_type(real)[0] or "application/octet-stream"
    return real, mime


def stamp(real):
    st = os.stat(real)
    return hashlib.md5(real.encode()).hexdigest()[:16] + f"-{st.st_mtime_ns:x}-{st.st_size:x}"


def made(real, make, tag=""):
    """转换一次，留着下次用；最多留 40 份。"""
    if WIN and not osapi.win_plain(WORK):
        raise disk.Problem("临时文件夹不可用")
    WORK.mkdir(mode=0o700, exist_ok=True)
    if WIN:
        if WORK.is_symlink() or osapi.is_reparse_point(WORK):
            raise disk.Problem("临时文件夹不可用")
    elif WORK.is_symlink() or WORK.stat().st_uid != os.getuid():
        raise disk.Problem("临时文件夹不可用")
    out = WORK / (stamp(real) + tag)
    with making:
        if WIN and not osapi.win_plain(out):
            raise disk.Problem("临时文件夹不可用")
        if not out.is_dir():
            tmp = Path(tempfile.mkdtemp(dir=WORK, prefix="new-"))
            try:
                make(tmp)
                tmp.rename(out)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        os.utime(out)
        for old in sorted((p for p in WORK.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime, reverse=True)[40:]:
            if WIN and (not re.fullmatch(r"[0-9a-f]{16}-[0-9a-f]+-[0-9a-f]+(?:-[a-z0-9]+)?", old.name) or not osapi.win_below(old, WORK)):
                continue
            shutil.rmtree(old, ignore_errors=True)
    return out


def tool(*args, wait=40):
    try:
        if WIN:
            return subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=wait, **osapi.nowindow_kw())
        return subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=wait)
    except (OSError, subprocess.TimeoutExpired):
        raise disk.Problem("转换预览没有成功")


def as_png(real):
    if WIN:
        raise disk.Problem("Windows 暂不支持转换这种图片，请点打开查看")
    def make(d):
        size = re.findall(rb"pixel\w+: (\d+)", tool("/usr/bin/sips", "-g", "pixelWidth", "-g", "pixelHeight", real, wait=15).stdout)
        less = ("--resampleHeightWidthMax", "4000") if any(int(x) > 4000 for x in size) else ()  # 只缩小，不放大
        tool("/usr/bin/sips", "-s", "format", "png", *less, real, "--out", str(d / "image.png"))
        if not (d / "image.png").exists():
            raise disk.Problem("这张图片转换不了")
    return str(made(real, make) / "image.png")


def _scope_css(css, prefix):
    """把工作表 CSS 选择器限定在指定容器内，避免多 Sheet 样式互相覆盖。"""
    def repl(m):
        sel = m.group(1).strip()
        if not sel or sel.startswith("@") or sel in ("from", "to") or sel.endswith("%"):
            return m.group(0)
        parts = [f"{prefix} {p.strip()}" for p in sel.split(",") if p.strip()]
        return ", ".join(parts) + " {"
    return re.sub(r"(?m)([^{}@;]+)\{", repl, css)


def _inline_assets(html_text, base_dir):
    """把 qlmanage 生成的本地 CSS/小图内联进单页，避免 sandbox iframe 因隔离源加载不到子资源。"""
    def repl_css(m):
        f = base_dir / os.path.basename(m.group(1))
        if f.is_file():
            return "<style>" + f.read_text(errors="replace") + "</style>"
        return m.group(0)

    def repl_img(m):
        q, ref = m.group(1), m.group(2)
        f = base_dir / os.path.basename(ref)
        if f.is_file() and f.stat().st_size <= 5_000_000:
            mime = IMAGE.get(f.suffix.lower()) or mimetypes.guess_type(str(f))[0] or "application/octet-stream"
            b64 = base64.b64encode(f.read_bytes()).decode("ascii")
            return f"src={q}data:{mime};base64,{b64}{q}"
        return m.group(0)

    html_text = re.sub(r'<link\b[^>]*\bhref=["\'](Attachment[^"\']+\.css)["\'][^>]*>', repl_css, html_text, flags=re.I)
    html_text = re.sub(r'\bsrc=(["\'])(Attachment[^"\']+\.(?:png|jpe?g|gif|webp|svg))\1', repl_img, html_text, flags=re.I)
    return html_text


def _flatten_workbook_preview(page, base_dir):
    """qlmanage 预览 Excel/Numbers 会生成嵌套 iframe + JS 切换工作表，在无脚本沙箱里会被拦截成碎图标；改写成纯 HTML+CSS 单页标签。"""
    text = page.read_text(errors="replace")
    if "<iframe" not in text.lower():
        inlined = _inline_assets(text, base_dir)
        if inlined != text:
            page.write_text(inlined)
        return
    tabs = re.findall(r'<div\s+class="TabHeader">(.*?)</div>\s*<a\s+href="([^"]+)"', text, re.S | re.I)
    if not tabs:
        m = re.search(r'<iframe\b[^>]*\bsrc=["\']([^"\']+\.html?)["\']', text, re.I)
        if m:
            tabs = [("Sheet1", m.group(1))]
    sheets = []
    for name, href in tabs:
        f = base_dir / os.path.basename(href)
        if not f.is_file():
            continue
        raw = _inline_assets(f.read_text(errors="replace"), base_dir)
        styles = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", raw, re.S | re.I))
        bm = re.search(r"<body[^>]*>(.*)</body>", raw, re.S | re.I)
        body = bm.group(1) if bm else raw
        sheets.append((html.unescape(re.sub(r"<[^>]+>", "", name)).strip() or f"Sheet{len(sheets) + 1}", styles, body))
    if not sheets:
        return
    title_m = re.search(r"<title>(.*?)</title>", text, re.S | re.I)
    title = title_m.group(1) if title_m else "表格预览"
    css_parts = [
        "html,body{margin:0;height:100%;font-family:-apple-system,'PingFang SC','Microsoft YaHei',Arial,sans-serif;font-size:12px;background:#fff;color:#111}",
        ".wb{display:flex;flex-direction:column;height:100%}",
        ".wb>input[type=radio]{display:none}",
        ".sheets{flex:1;min-height:0;overflow:auto;padding:8px}",
        ".pane{display:none}",
        ".tabs{flex:none;display:flex;gap:2px;padding:4px 8px 0;background:#f3f4f6;border-top:1px solid #d1d5db;overflow-x:auto}",
        ".tabs label{padding:6px 14px;border-radius:6px 6px 0 0;cursor:pointer;font-size:12.5px;color:#4b5563;user-select:none;white-space:nowrap;border:1px solid transparent;border-bottom:0}",
        ".tabs label:hover{background:#e5e7eb;color:#111}",
        "td{white-space:pre;font-family:-apple-system,'PingFang SC',Arial,sans-serif;font-size:12px}",
        "p{margin:0}",
        "table.worksheet{border-collapse:collapse;table-layout:fixed}",
        ".showGridlines,.showGridlines td,.showGridlines th{border:thin solid #d2d2df}",
    ]
    radios, panes, labels = [], [], []
    for i, (sname, sc, body) in enumerate(sheets):
        css_parts.append(f"#t{i}:checked~.sheets>#pane{i}{{display:block}}")
        css_parts.append(f"#t{i}:checked~.tabs label[for=t{i}]{{background:#fff;color:#111;font-weight:600;border-color:#d1d5db;margin-bottom:-1px;padding-bottom:7px}}")
        if sc:
            css_parts.append(_scope_css(sc, f"#pane{i}"))
        radios.append(f'<input type="radio" name="sh" id="t{i}"{" checked" if i == 0 else ""}>')
        panes.append(f'<div class="pane" id="pane{i}">{body}</div>')
        labels.append(f'<label for="t{i}">{html.escape(sname)}</label>')
    tab_bar = f'<div class="tabs">{"".join(labels)}</div>' if len(sheets) > 1 else ""
    out_html = (
        f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>'
        f'<style>{"".join(css_parts)}</style></head>'
        f'<body><div class="wb">{"".join(radios)}<div class="sheets">{"".join(panes)}</div>{tab_bar}</div></body></html>'
    )
    page.write_text(out_html)


def office(real):
    """用系统自带的“快速查看”转成网页。返回 (文件夹或文件, 种类)。"""
    if WIN:
        def make_win(d):
            try:
                with zipfile.ZipFile(real) as z:
                    name = next((n for n in ("QuickLook/Preview.pdf", "preview.jpg") if n in z.namelist()), None)
                    if name:
                        (d / ("Preview" + Path(name).suffix)).write_bytes(z.read(name))
            except (OSError, zipfile.BadZipFile):
                pass
            if not any(d.glob("Preview.*")):
                raise disk.Problem("Windows 暂不支持网页内预览 Office 文档，请点打开查看")
        out = made(real, make_win, "-o2")
        for p in (out / "Preview.pdf", out / "Preview.jpg"):
            if p.is_file() and osapi.win_plain(p):
                return p
        raise disk.Problem("找不到预览文件")
    def make(d):
        tool("/usr/bin/qlmanage", "-o", str(d), "-p", real)
        got = next(d.glob("*.qlpreview"), None)
        if got:
            for f in got.iterdir():
                if f.suffix != ".plist":
                    f.rename(d / f.name)
            shutil.rmtree(got)
        page = d / "Preview.html"
        pdfs = sorted(str(p) for p in d.glob("Attachment*.pdf"))
        if page.exists() and pdfs:  # 里面的矢量图是 PDF，只有 Safari 认
            tool("/usr/bin/sips", "-s", "format", "png", "--resampleHeightWidthMax", "1600", *pdfs, "--out", str(d))
            text = page.read_text(errors="replace")
            page.write_text(re.sub(r'(Attachment\d+)\.pdf', lambda m: m[1] + (".png" if (d / (m[1] + ".png")).exists() else ".pdf"), text))
        if page.exists():
            _flatten_workbook_preview(page, d)
        if not any(d.glob("Preview.*")):  # Pages 这几种自己带着一张预览
            try:
                with zipfile.ZipFile(real) as z:
                    name = next((n for n in ("QuickLook/Preview.pdf", "preview.jpg") if n in z.namelist()), None)
                    if name:
                        (d / ("Preview" + Path(name).suffix)).write_bytes(z.read(name))
            except (OSError, zipfile.BadZipFile):
                pass
        if not any(d.glob("Preview.*")):
            raise disk.Problem("这个文件转换不了预览")
    out = made(real, make, "-o2")
    hit = next(p for p in (out / "Preview.html", *sorted(out.glob("Preview.*"))) if p.exists())
    return hit


def human(data, whole):
    """字节转文字；看着不是文字就返回 None。"""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data[:len(data) // 2 * 2].decode("utf-16", "replace")
    if b"\0" in data:
        return None
    data = data.removeprefix(b"\xef\xbb\xbf")
    for code in ("utf-8", "gb18030"):
        for cut in range(1 if whole else 5):  # 从中间截断时，最后一个字可能不完整
            try:
                t = data[:len(data) - cut].decode(code)
            except UnicodeDecodeError:
                continue
            odd = sum(1 for c in t[:20000] if ord(c) < 32 and c not in "\t\n\r\f\x1b\b")
            return t if odd <= len(t[:20000]) * .02 else None
    t = data.decode("utf-8", "replace")
    return t if t.count("\ufffd") < max(4, len(t) * .01) else None


def hexed(data):
    return "\n".join(f"{i:08x}  {' '.join(f'{b:02x}' for b in data[i:i + 16]):<47}  {''.join(chr(b) if 32 <= b < 127 else '.' for b in data[i:i + 16])}" for i in range(0, len(data), 16))


def inside(real, ext):
    """压缩包里有什么：[[名字, 大小], …], 总数"""
    if ext in ZIPS or zipfile.is_zipfile(real):
        with zipfile.ZipFile(real) as z:
            all_ = [[i.filename, None if i.is_dir() else i.file_size] for i in z.infolist()]
    elif ext in (".7z", ".rar"):
        if WIN:
            tar_cmd = shutil.which("tar")
            if not tar_cmd:
                raise disk.Problem("这个压缩包读不了")
            r = tool(tar_cmd, "-tf", real, wait=20)
        else:
            r = tool("/usr/bin/tar", "-tf", real, wait=20)
        if r.returncode:
            raise disk.Problem("这个压缩包读不了")
        all_ = [[n, None] for n in r.stdout.decode("utf-8", "replace").splitlines()]
    else:
        all_ = []
        with tarfile.open(real) as t:
            for i in t:
                all_.append([i.name, i.size if i.isfile() else None])
                if len(all_) > 50_000:
                    break
    return all_[:MOST], len(all_)


def java(real):
    """.class 反汇编成能看的样子；没装 JDK 就算了（直接调 javap 会弹安装窗口）。"""
    if WIN:
        jp = shutil.which("javap")
        if not jp:
            return None
        r = tool(jp, "-p", "-c", real, wait=30)
        return r.stdout[:ROOM].decode("utf-8", "replace") if not r.returncode else None
    home = tool("/usr/libexec/java_home", wait=10)
    if home.returncode:
        return None
    r = tool(home.stdout.decode().strip() + "/bin/javap", "-p", "-c", real, wait=30)
    return r.stdout[:ROOM].decode("utf-8", "replace") if not r.returncode else None


def text(real, size, tail):
    """(文字, 第一行是第几行, 是否没给全)；不是文字返回 None"""
    with open(real, "rb") as f:
        if size <= ROOM:
            t = human(f.read(ROOM), True)
            return None if t is None else (t, 1, False)
        if not tail:
            t = human(f.read(ROOM), False)
            return None if t is None else (t.rsplit("\n", 1)[0], 1, True)
        at, n = size - ROOM, 1
        if size <= 400_000_000:
            left = at
            while left > 0:
                b = f.read(min(1 << 20, left))
                if not b:
                    break
                n, left = n + b.count(b"\n"), left - len(b)
        else:
            n = 0  # 太大，不数行号
        f.seek(at)
        head, _, data = f.read(ROOM).partition(b"\n")
        t = human(data, True)
        return None if t is None else (t, n + 1 if n else 0, True)


def coding(real, size):
    """能不能在网页里改：编码要能原样存回去才行。返回 (编码, 换行)，不行就是 None。"""
    if size > ROOM:
        return None
    with open(real, "rb") as f:
        data = f.read()
    for code in (("utf-8-sig",) if data.startswith(b"\xef\xbb\xbf") else ("utf-8", "gb18030")):
        try:
            t = data.decode(code)
            if t.encode(code) != data:
                continue
        except UnicodeError:
            continue
        crlf = t.count("\r\n")
        if t.count("\r") != crlf or crlf and t.count("\n") != crlf:  # 换行方式混着用，存回去会变样
            return None
        return code, "\r\n" if crlf else "\n"
    return None


def create(folder, name):
    """新建空文件。名字里可以带 / ，中间的文件夹会一起建好。"""
    base = disk.exists(folder)
    if not os.path.isdir(base):
        raise disk.Problem("文件夹已经不在了")
    if WIN:
        parts = [disk.valid(x) for x in re.split(r"[\\/]", name if isinstance(name, str) else "")]
    else:
        parts = [disk.valid(x) for x in name.strip().strip("/").split("/")] if isinstance(name, str) else [disk.valid("")]
    p = os.path.join(base, *parts)
    if WIN and (not osapi.win_plain(p, fixed=True) or not osapi.win_below(p, base)):
        raise disk.Problem("不能在此处新建文件")
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if WIN:
            with open(p, "x", encoding="utf-8"):
                pass
        else:
            with open(p, "x"):
                pass
    except FileExistsError:
        raise disk.Problem("已经有同名的了")
    except OSError as e:
        raise disk.Problem(f"没有成功：{e.strerror or e}")
    return p


def save(path, words, known, force=False):
    """把网页里改好的文字存回原文件。known 是网页打开时的版本，中途被别人改过就不盖掉。"""
    if not isinstance(words, str) or len(words) > 5 * ROOM:
        raise disk.Problem("内容太长，没有保存")
    if WIN and not osapi.win_plain(disk.full(path), fixed=True):
        raise disk.Problem("不能修改此路径")
    real = os.path.realpath(disk.exists(path))
    try:
        with saving:
            st = os.stat(real)
            if not stat.S_ISREG(st.st_mode):
                raise disk.Problem("这不是普通文件，不能保存")
            if known != f"{st.st_mtime_ns:x}-{st.st_size:x}" and not force:
                return {"clash": True}
            how = coding(real, st.st_size)
            if not how:
                raise disk.Problem("这个文件的编码或换行比较特殊，存回去会变样，没有保存")
            words = words.replace("\r\n", "\n").replace("\n", how[1])
            try:
                data = words.encode(how[0])
            except UnicodeError:
                raise disk.Problem("里面有这个文件的编码存不下的字，没有保存")
            with open(real, "r+b") as f:  # 写在原文件上，权限和快捷链接都不变
                old = f.read()
                try:
                    f.seek(0)
                    f.write(data)
                    f.truncate()
                    f.flush()
                    os.fsync(f.fileno())
                except OSError:  # 比如磁盘满了：把原来的内容放回去
                    f.seek(0)
                    f.write(old)
                    f.truncate()
                    raise
            st = os.stat(real)
            return {"v": f"{st.st_mtime_ns:x}-{st.st_size:x}", "size": st.st_size}
    except OSError as e:
        raise disk.Problem("没有保存：" + ("没有权限改这个文件" if isinstance(e, PermissionError) else e.strerror or str(e)))


def _raw_mime(real, ext):
    return IMAGE.get(ext) or VIDEO.get(ext) or AUDIO.get(ext) or mimetypes.guess_type(real)[0] or "application/octet-stream"


def download_url(real, name, ext=""):
    ext = (ext or Path(name or real).suffix).lower()
    return ticket(real, _raw_mime(real, ext)) + quote(name or os.path.basename(real)) + "?download=1"


def download_info(path):
    """快速生成原文件下载链接（不触发 Office/图片预览转换）。"""
    import phone
    p = disk.exists(path)
    if phone.protected(p):
        raise disk.Problem("不能下载连接资料")
    try:
        real = os.path.realpath(p)
        if phone.protected(real):
            raise disk.Problem("不能下载连接资料")
        st = os.stat(real)
        if stat.S_ISDIR(st.st_mode):
            raise disk.Problem("文件夹暂不支持直接下载")
        if not stat.S_ISREG(st.st_mode):
            raise disk.Problem("这不是普通文件，不能下载")
        name = os.path.basename(p)
        ext = Path(p).suffix.lower()
        return {"path": p, "name": name, "size": st.st_size, "download": download_url(real, name, ext)}
    except disk.Problem:
        raise
    except PermissionError:
        raise disk.Problem("macOS 没允许读取这个文件")
    except OSError as e:
        raise disk.Problem("已经不在了：" + disk.short(p) if isinstance(e, FileNotFoundError) else f"读取失败：{e.strerror or e}")


def describe(path, tail=False, known=""):
    """网页要显示这个文件所需的一切。known 是上次看到的版本，没变就只回一句没变。"""
    p = disk.exists(path)
    if WIN and not osapi.win_plain(p):
        raise disk.Problem("无法预览此路径")
    try:
        real = osapi.win_long(p) if WIN else os.path.realpath(p)
        st = os.stat(real)
        if stat.S_ISDIR(st.st_mode):
            raise disk.Problem("这是一个文件夹")
        if not stat.S_ISREG(st.st_mode):
            raise disk.Problem("这不是普通文件，看不了")
        ver = f"{st.st_mtime_ns:x}-{st.st_size:x}"
        if known == ver:
            return {"same": True}
        ext = Path(p).suffix.lower()
        name = os.path.basename(p)
        out = {"path": p, "short": disk.short(p), "name": name, "ext": ext[1:], "size": st.st_size, "v": ver, "type": "none",
               "download": download_url(real, name, ext),
               "ts": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        with open(real, "rb") as f:
            magic = f.read(16)
        return dict(out, **_what(real, ext, st.st_size, magic, tail))
    except disk.Problem:
        raise
    except PermissionError:
        if WIN:
            raise disk.Problem("没有权限读取这个文件")
        raise disk.Problem("macOS 没允许读取这个文件。可以到“系统设置 → 隐私与安全性 → 文件与文件夹”里允许“对话管理”")
    except OSError as e:
        raise disk.Problem("已经不在了：" + disk.short(p) if isinstance(e, FileNotFoundError) else f"读取失败：{e.strerror or e}")


def _what(real, ext, size, magic, tail):
    try:
        if ext in IMAGE and size:
            got = {"type": "image", "url": ticket(real, IMAGE[ext])}
            if ext == ".svg":
                t = text(real, size, False)
                got.update(text=t[0], first=1, cut=t[2], edit=bool(coding(real, size))) if t else None
            return got
        if ext in CONVERT and size:
            return {"type": "image", "url": ticket(as_png(real), "image/png")}
        if magic[:5] == b"%PDF-":
            return {"type": "pdf", "url": ticket(real, "application/pdf")}
        if ext in VIDEO and size:
            return {"type": "video", "url": ticket(real, VIDEO[ext])}
        if ext in AUDIO and size:
            return {"type": "audio", "url": ticket(real, AUDIO[ext])}
        if ext in OFFICE and magic[:4] in (b"PK\x03\x04", b"\xd0\xcf\x11\xe0", b"{\\rt"):  # .key 也可能是密钥文件，看开头才算数
            hit = office(real)
            if hit.suffix == ".html":
                wide = re.search(r'name="viewport" content="width=(\d+)', hit.read_text(errors="replace")[:20000])
                return {"type": "page", "url": ticket(str(hit.parent), "") + "Preview.html", "width": int(wide[1]) if wide and not ext.startswith(".xls") else 0}
            return {"type": "pdf", "url": ticket(str(hit), "application/pdf")} if hit.suffix == ".pdf" else {"type": "image", "url": ticket(str(hit), "image/jpeg")}
        if ext in ZIPS or ext in TARS or real.lower().endswith((".tar.gz", ".tar.bz2", ".tar.xz")):
            items, total = inside(real, ext)
            return {"type": "list", "items": items, "total": total}
        if magic[:8] == b"bplist00" and size < 20_000_000:
            with open(real, "rb") as f:
                t = plistlib.dumps(plistlib.load(f)).decode()
            return {"type": "text", "text": t[:ROOM], "first": 1, "cut": len(t) > ROOM, "ext": "xml", "note": "二进制 plist，已转成文字"}
        if magic[:2] == b"\x1f\x8b":
            with gzip.open(real) as f:
                data = f.read(ROOM + 1)
            t = human(data[:ROOM], len(data) <= ROOM)
            if t is not None:
                return {"type": "text", "text": t, "first": 1, "cut": len(data) > ROOM, "ext": Path(real[:-3]).suffix[1:].lower(), "note": "已解压"}
        if ext == ".class" and magic[:4] == b"\xca\xfe\xba\xbe":
            t = java(real)
            if t:
                return {"type": "text", "text": t, "first": 1, "cut": False, "ext": "java", "note": "编译后的 class，已反汇编"}
    except disk.Problem as e:
        note = str(e)
    except (ValueError, KeyError, EOFError, RuntimeError, StopIteration, zipfile.BadZipFile, tarfile.TarError, gzip.BadGzipFile, plistlib.InvalidFileException, NotImplementedError):
        note = "文件内容不完整，或格式和扩展名对不上"
    else:
        note = ""
    t = text(real, size, tail)
    if t:
        return {"type": "text", "text": t[0], "first": t[1], "cut": t[2], "tail": tail and t[2], "edit": bool(coding(real, size)), **({"page": web_page(real)} if ext in (".html", ".htm", ".xhtml") else {}), **({"note": note} if note else {})}
    with open(real, "rb") as f:
        return {"type": "hex", "text": hexed(f.read(4096)), "cut": size > 4096, "note": note}


def is_web_ticket(k):
    """取件号是否对应网页预览（sandbox 里带不上 cookie，允许只凭取件号访问）。"""
    with lock:
        return tickets.get(k, ("", ""))[1] == "web"


def send(handler, path, download=False):
    """把文件发给网页，支持只取一段：视频拖动进度要用；download=True 时强制作为附件下载。"""
    import phone
    real, mime = fetch(path)
    if phone.protected(real):
        raise disk.Problem("不能查看连接资料")
    k = path[len("/file/"):].partition("/")[0]
    web = is_web_ticket(k)
    rules = WEB.format(f"{getattr(handler, 'scheme', 'http')}://{handler.headers.get('Host')}/file/{k}/") if web else CAGE
    if web and mime == "text/html" and not download:
        return send_page(handler, real, rules)
    try:
        f = open(real, "rb")
    except OSError:
        raise disk.Problem("文件已经不在了")
    with f:
        size = os.fstat(f.fileno()).st_size
        a, b, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", handler.headers.get("Range") or "")
        if m and (m[1] or m[2]) and size:
            a, b = (int(m[1]), min(int(m[2] or b), b)) if m[1] else (max(0, size - int(m[2])), b)
            code = 206 if a <= b else 416
        handler.send_response(code)
        handler.send_header("Content-Type", mime + ("; charset=utf-8" if mime == "text/html" else ""))
        if download:
            fname = os.path.basename(real)
            ascii_name = re.sub(r'[^A-Za-z0-9._ -]+', '_', fname).strip(' .') or 'download'
            handler.send_header("Content-Disposition", f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{quote(fname)}')
        handler.send_header("Accept-Ranges", "bytes")
        handler.send_header("Cache-Control", "private, no-cache")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("Content-Security-Policy", "frame-ancestors 'self'" if mime == "application/pdf" else rules)
        handler.send_header("Cross-Origin-Resource-Policy", "same-origin" if not web and mime != "text/css" and not mime.startswith("image/") else "cross-origin")
        if code == 416:
            handler.send_header("Content-Range", f"bytes */{size}")
            handler.send_header("Content-Length", "0")
            return handler.end_headers()
        if code == 206:
            handler.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        left = b - a + 1
        handler.send_header("Content-Length", str(left))
        handler.end_headers()
        f.seek(a)
        try:
            while left > 0:
                data = f.read(min(1 << 18, left))
                if not data:
                    break
                handler.wfile.write(data)
                left -= len(data)
        except (BrokenPipeError, ConnectionResetError):  # 关掉了，或拖到别处去了
            handler.close_connection = True
