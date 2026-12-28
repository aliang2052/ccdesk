"""本机文件：列目录、打开、新建文件夹、重命名、移到废纸篓，以及置顶的常用目录。"""
import json, os, re, stat, subprocess, threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
HOME = str(Path.home())
PLACES = HERE / "places.json"  # 置顶的目录，按置顶先后
MOST = 3000
lock = threading.Lock()


class Problem(Exception):
    pass


def full(p):
    if not isinstance(p, str) or "\0" in p:
        raise Problem("路径无效")
    p = HOME + p[1:] if p == "~" or p.startswith("~/") else p
    if not os.path.isabs(p):
        raise Problem("路径无效")
    return os.path.normpath(p)


def short(p):
    return "~" + p[len(HOME):] if p == HOME or p.startswith(HOME + "/") else p


def natural(name):
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"([0-9]+)", name.lower()) if x]


def why(e):
    if isinstance(e, PermissionError):
        return "macOS 没允许读取这里。可以到“系统设置 → 隐私与安全性 → 文件与文件夹”里允许“对话管理”"
    return "文件夹已经不在了" if isinstance(e, (FileNotFoundError, NotADirectoryError)) else f"读取失败：{e.strerror or e}"


def one(asked, hidden):
    out = {"asked": asked, "abs": "", "items": [], "more": 0, "error": ""}
    try:
        out["abs"] = p = full(asked)
        with os.scandir(p) as it:
            for e in it:
                if e.name.startswith(".") and not hidden or e.name in (".DS_Store", ".localized"):
                    continue
                try:
                    is_dir = e.is_dir() and not e.name.endswith(".app")
                    st = e.stat()
                except OSError:  # 失效的快捷链接
                    is_dir, st = False, e.stat(follow_symlinks=False)
                out["items"].append({"name": e.name, "dir": is_dir, "size": None if e.is_dir() else st.st_size,
                                     "ts": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    except Problem as e:
        out["error"] = str(e)
    except OSError as e:
        out["error"] = why(e)
    out["items"].sort(key=lambda x: (not x["dir"], natural(x["name"])))
    out["more"] = max(0, len(out["items"]) - MOST)
    del out["items"][MOST:]
    return out


def many(paths, hidden):
    if not isinstance(paths, list) or len(paths) > 200:
        raise Problem("请求无效")
    return [one(p, hidden) for p in paths]


def exists(p):
    p = full(p)
    if not os.path.lexists(p):
        raise Problem("已经不在了：" + short(p))
    return p


def run(*args):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise Problem("没有成功，请重试")
    if r.returncode:
        raise Problem("没有成功：" + (r.stderr.strip().splitlines() or ["未知原因"])[-1][:200])


def valid(name):
    name = name.strip() if isinstance(name, str) else ""
    if not name or name in (".", "..") or re.search(r"[/:\x00-\x1f]", name) or len(name.encode()) > 255:
        raise Problem("名字不能为空，也不能带 / 或 :")
    return name


APPS = {str(HERE), HOME + "/work/claude-sessions"}  # 本程序的目录


def movable(p, used=()):
    """能不能在网页里改名或移到废纸篓。拿不准的一律不许，让人到访达里做。返回真实路径。

    used 是所有对话用过的目录：这些目录和它们的上级一动，对话就接不上，项目也可能整个被移走。"""
    p = os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p))
    inside = lambda x, y: x == y or x.startswith(y.rstrip("/") + "/")
    top = next((r for r in (HOME, "/private/tmp") if inside(p, r)), None) or (re.match(r"/Volumes/[^/]+", p) or [None])[0]
    if not top or p == top:
        raise Problem("这个位置不能在网页里改名或删除，请到访达里处理")
    parts = p[len(top):].strip("/").split("/")
    if top == HOME and (len(parts) < 2 or parts[0].startswith(".") or parts[0] in ("Library", "Applications")):
        raise Problem("个人目录的第一层和系统文件夹不能在网页里改名或删除，请到访达里处理")
    if any(inside(p, x) or inside(x, p) for a in APPS for x in (a, os.path.realpath(a))):
        raise Problem("里面有对话管理台自己的文件，不能在网页里改名或删除")
    if any(inside(x, p) for a in used for x in (full(a), os.path.realpath(full(a)))):
        raise Problem("这是项目文件夹，里面开过对话，不能在网页里改名或删除，请到访达里处理")
    return p


def do(what, path, name=None, used=()):
    p = exists(path)
    if what in ("rename", "trash"):
        p = movable(p, used)
    if what in ("open", "view"):
        try:
            real = os.path.realpath(p)
            st = os.stat(real)
        except OSError as e:
            raise Problem("已经不在了：" + short(p) if isinstance(e, FileNotFoundError) else why(e))
        _, is_run = _classify(real, st)
        if is_run:
            run("/usr/bin/open", "-R", p)
            return "这是可以运行的文件，已在访达中显示"
        run("/usr/bin/open", real)
        return "已打开"
    if what == "reveal":
        run("/usr/bin/open", "-R", p)
        return "已在访达中显示"
    try:
        if what == "mkdir":
            os.mkdir(os.path.join(p, valid(name)))
            return "已新建"
        if what == "rename":
            to = os.path.join(os.path.dirname(p), valid(name))
            if os.path.lexists(to) and not (os.path.samefile(p, to) and to != p):
                raise Problem("已经有同名的了")
            os.rename(p, to)
            moved(p, to)
            return "已重命名"
    except FileExistsError:
        raise Problem("已经有同名的了")
    except OSError as e:
        raise Problem(f"没有成功：{e.strerror or e}")
    if what == "trash":
        run("/usr/bin/trash", p)
        return "已移到电脑的系统废纸篓"
    raise Problem("请求无效")


def pins():
    try:
        return [p for p in json.loads(PLACES.read_text()) if isinstance(p, str)]
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        raise Problem("置顶目录的记录读取失败：" + str(PLACES))


def keep(list_):
    tmp = PLACES.with_suffix(".tmp")
    tmp.write_text(json.dumps(list_, ensure_ascii=False))
    tmp.replace(PLACES)


def pin(path, on):
    p = short(full(path))
    if on and not os.path.isdir(full(path)):
        raise Problem("文件夹已经不在了")
    with lock:
        keep([x for x in pins() if x != p] + [p] * bool(on))
    return "已置顶" if on else "已取消置顶"


def moved(a, b):
    """改名后，置顶的目录跟着改。"""
    a, b = short(a), short(b)
    with lock:
        try:
            old = pins()
        except Problem:
            return
        new = [b + x[len(a):] if x == a or x.startswith(a + "/") else x for x in old]
        if new != old:
            keep(new)


def places():
    try:
        return [{"path": p, "missing": not os.path.isdir(full(p))} for p in pins()]
    except Problem:
        return []


# 点开时可能直接执行或跳转的类型：不在网页里直接 open，只在访达中显示
RUN_EXT = {
    ".app", ".command", ".tool", ".sh", ".zsh", ".bash", ".py", ".rb", ".pl", ".js",
    ".scpt", ".applescript", ".workflow", ".terminal", ".pkg", ".mpkg", ".dmg", ".jar",
    ".action", ".shortcut", ".webloc", ".inetloc", ".fileloc", ".url",
    ".csh", ".tcsh", ".ksh", ".fish", ".mjs", ".cjs", ".pyw", ".scptd",
    ".mobileconfig", ".prefpane", ".saver", ".jnlp", ".exe", ".bat", ".cmd", ".ps1",
}
# 有可执行权限时，只有这些一看就是文档的才直接打开：python3.13 这种名字里带点的程序，光看扩展名认不出来
PLAIN_EXT = {
    ".md", ".txt", ".log", ".json", ".csv", ".tsv", ".xml", ".yaml", ".yml", ".toml", ".ini", ".html", ".htm", ".xhtml", ".css",
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pages", ".numbers", ".key", ".rtf",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".heic", ".bmp", ".tiff", ".mp3", ".wav", ".m4a", ".mp4", ".mov", ".mkv", ".zip", ".srt",
}
LINE_RE = re.compile(r"(?:#L\d+(?:C\d+)?(?:-L?\d+(?:C\d+)?)?|:\d+(?::\d+)?)$")


def _classify(real, st):
    """按真实文件判断是否为目录，以及是否属于可运行类型。"""
    ext = Path(real).suffix.lower()
    if stat.S_ISDIR(st.st_mode):
        is_run = ext in RUN_EXT
        return not is_run, is_run
    is_run = ext in RUN_EXT or (ext not in PLAIN_EXT and bool(st.st_mode & 0o111))
    return False, is_run


def _check_one(base, raw):
    if not isinstance(raw, str) or not raw or len(raw) > 1024 or any(ord(c) < 32 for c in raw):
        return None
    cands = []
    if raw[:7].lower() == "file://":
        u = urlparse(raw)
        if u.netloc not in ("", "localhost") or u.query:
            return None
        if u.fragment and not re.fullmatch(r"L\d+(?:C\d+)?(?:-L?\d+(?:C\d+)?)?", u.fragment):
            return None
        p = unquote(u.path)
        if not p or any(ord(c) < 32 for c in p) or not os.path.isabs(p):
            return None
        cands.append(os.path.normpath(p))
        if LINE_RE.search(p):
            trimmed = LINE_RE.sub("", p)
            if trimmed:
                cands.append(os.path.normpath(trimmed))
    elif re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", raw):
        return None
    else:
        items = [raw]
        if LINE_RE.search(raw):
            trimmed = LINE_RE.sub("", raw)
            if trimmed:
                items.append(trimmed)
        for s in items:
            if s == "~" or s.startswith("~/"):
                cands.append(os.path.normpath(HOME + s[1:]))
            elif os.path.isabs(s):
                cands.append(os.path.normpath(s))
            elif base:
                cands.append(os.path.normpath(os.path.join(base, s)))
                if s.startswith(("a/", "b/")) and len(s) > 2:
                    cands.append(os.path.normpath(os.path.join(base, s[2:])))
    for c in cands:
        try:
            os.stat(c)
            real = os.path.realpath(c)
            st = os.stat(real)
        except OSError:
            continue
        is_dir, is_run = _classify(real, st)
        return {"path": c, "dir": is_dir, "run": is_run}
    return None


def check_paths(cwd, paths):
    """批量校验路径是否存在，返回等长列表；不存在、坏输入或无权限的项返回 None。"""
    if not isinstance(paths, list) or len(paths) > 200:
        raise Problem("请求无效")
    base = ""
    if isinstance(cwd, str) and cwd and "\0" not in cwd:
        c = HOME + cwd[1:] if cwd == "~" or cwd.startswith("~/") else cwd
        if os.path.isabs(c) and os.path.isdir(c):
            base = os.path.normpath(c)
    return [_check_one(base, p) for p in paths]
