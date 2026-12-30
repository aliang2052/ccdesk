"""资料空间：从对话记录自动汇总生成的产物文件，支持归类、合集、手动添加与缩略图缓存。仅用标准库。"""
import hashlib, json, os, re, secrets, shutil, sqlite3, stat, subprocess, sys, tempfile, threading, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import unquote

import agents, agy, dsh, osapi

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
HOME = Path.home()
DB = Path(os.environ["CS_LIB_DB"]) if os.environ.get("CS_LIB_DB") else HERE / "library.db"
APP_DIR = HERE
CLAUDE_DIR = HOME / ".claude/projects"
CODEX_DIR = HOME / ".codex"
AGY_DIR = HOME / ".gemini/antigravity-cli"
PI_DIR = HOME / ".pi/agent"
LIB_DIR = HERE / "library"
THUMB_DIR = HERE / "thumbs"
PLACES_FILE = HERE / "places.json"

MAX_LINE_BYTES = 4 * 1024 * 1024
MAX_FILE_BYTES = 2 * 1024 * 1024 * 1024
SCAN_DAYS = 180
RECHECK = 30
PURGE_DELAY = 600
THUMB_TIMEOUT = 15
THUMB_FAIL_TTL = 600
SCRAP_DIR_LIMIT = 12
COMMIT_BATCH = 20
RULES_VERSION = 3

TYPE_EXTS = {
    "image": ("png", "jpg", "jpeg", "webp", "gif", "heic", "svg"),
    "sheet": ("xlsx", "xls", "csv", "numbers"),
    "doc": ("docx", "doc", "pdf", "pages"),
    "slide": ("pptx", "ppt", "key"),
    "web": ("html", "htm"),
    "media": ("mp4", "mov", "webm", "mp3", "wav", "m4a"),
    "pkg": ("apk", "aab", "dmg", "ipa", "zip"),
}
EXT_TYPE = {ext: t for t, exts in TYPE_EXTS.items() for ext in exts}
IMAGE_EXTS = set(TYPE_EXTS["image"])
VIDEO_EXTS = {"mp4", "mov", "webm"}
AUDIO_EXTS = {"mp3", "wav", "m4a"}
WEB_EXTS = set(TYPE_EXTS["web"])
MEDIA_SCRAP_EXTS = IMAGE_EXTS | VIDEO_EXTS
SIPS_EXTS = {"png", "jpg", "jpeg", "webp", "gif", "heic"}
NO_THUMB_EXTS = {"html", "htm", "xhtml", "svg", "mp3", "wav", "m4a", "apk", "aab", "dmg", "ipa", "zip"}
THUMB_EXTS = tuple(sorted((IMAGE_EXTS - {"svg"}) | set(TYPE_EXTS["doc"]) | set(TYPE_EXTS["slide"]) | set(TYPE_EXTS["sheet"]) | VIDEO_EXTS))
TABS = ("all", "mine", "image", "sheet", "doc", "slide", "web", "media", "pkg")

NOISE_DIRS = {
    "node_modules", "build", "res", "venv", ".venv", "site-packages",
    "Pods", "DerivedData", "__pycache__", "Library", ".git",
}
WIN_NOISE = {x.lower() for x in NOISE_DIRS}
WEB_CODE_DIRS = {"src", "assets", "dist", "public", "templates", "www"}
SCRAP_DIRS = (tempfile.gettempdir(), os.path.realpath(tempfile.gettempdir())) if WIN else ("/tmp", "/private/tmp", "/var/folders", "/private/var/folders")
SCRAP_NAME_RE = re.compile(r"shot|screen|screenshot|frame|debug|截图|抽帧|对比", re.I)

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
ISO_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})?$"
)
TS_BYTES_RE = re.compile(
    rb'"(?:timestamp|created_at)"\s*:\s*"(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"'
)
EXT_PAT = "|".join(sorted(EXT_TYPE.keys(), key=len, reverse=True))
EXT_BYTES_RE = re.compile(rb"\.(?:" + EXT_PAT.encode() + rb")(?![A-Za-z0-9_])", re.I)
EXT_STR_RE = re.compile(r"\.(?:" + EXT_PAT + r")(?![A-Za-z0-9_])", re.I)
PATH_RE = re.compile(
    r"""file://(?:localhost)?(/[^\r\n\t\0"'`<>|*?;,!{}\[\]（）【】「」『』《》“”‘’，。；、：！？]+?\.(?:""" + EXT_PAT + r"""))(?![A-Za-z0-9_])"""
    r"""|(?<![A-Za-z0-9_./\-~])((?:~/|/(?!/))(?:\\[ ()\[\]]|[^\r\n\t\0"'`<>|*?;,!{}\[\]\\（）【】「」『』《》“”‘’，。；、：！？])+?\.(?:""" + EXT_PAT + r"""))(?![A-Za-z0-9_])""",
    re.I,
)
INNER_START_RE = re.compile(r"(?<=[\s=(:])(?:~/|/(?!/))")
UNICODE_ESC_RE = re.compile(r"\\u([0-9a-fA-F]{4})")
SHELL_ESC_RE = re.compile(r"\\([ ()\[\]])")

_lock = threading.Lock()
_init_lock = threading.Lock()
_thumb_sem = threading.Semaphore(2)
_thumb_fail_lock = threading.Lock()
_thumb_fail = {}  # (real_path, mtime_ns) -> fail_ts
_busy = False
_done = 0
_total = 0
_last_done = 0.0
_started_at = 0.0
_schema_ready = set()
_sess_cnt_lock = threading.Lock()
_sess_cnt_cache = {"at": 0.0, "data": {}}


class Problem(Exception):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT NOT NULL UNIQUE,
    dir TEXT NOT NULL DEFAULT '',
    orig_path TEXT NOT NULL DEFAULT '',
    copied INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL,
    ext TEXT NOT NULL,
    type TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    mtime INTEGER NOT NULL DEFAULT 0,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    ts INTEGER NOT NULL DEFAULT 0,
    cwd TEXT NOT NULL DEFAULT '',
    cwd_manual INTEGER NOT NULL DEFAULT 0,
    sid TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT '',
    mine INTEGER NOT NULL DEFAULT 0,
    manual INTEGER NOT NULL DEFAULT 0,
    scrap INTEGER NOT NULL DEFAULT 0,
    missing INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    hidden_at INTEGER NOT NULL DEFAULT 0,
    added_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_files_ts ON files(ts DESC);
CREATE INDEX IF NOT EXISTS idx_files_cwd ON files(cwd);
CREATE INDEX IF NOT EXISTS idx_files_type ON files(type);
CREATE INDEX IF NOT EXISTS idx_files_hidden ON files(hidden);
CREATE INDEX IF NOT EXISTS idx_files_sid_dir ON files(sid, dir);
CREATE INDEX IF NOT EXISTS idx_files_cwd_ts ON files(cwd, ts DESC);

CREATE TABLE IF NOT EXISTS file_sessions (
    file_id INTEGER NOT NULL,
    sid TEXT NOT NULL,
    kind TEXT NOT NULL,
    cwd TEXT NOT NULL DEFAULT '',
    diff REAL NOT NULL DEFAULT 0,
    mention_ts INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (file_id, sid),
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    created_at INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS set_items (
    set_id INTEGER NOT NULL,
    file_id INTEGER NOT NULL,
    added_at INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (set_id, file_id),
    FOREIGN KEY (set_id) REFERENCES sets(id) ON DELETE CASCADE,
    FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_set_items_file ON set_items(file_id);

CREATE TABLE IF NOT EXISTS scan_files (
    path TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    sid TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    ino INTEGER NOT NULL DEFAULT 0,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    offset INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _connect(db_path=None):
    p = Path(db_path) if db_path is not None else Path(DB)
    p.parent.mkdir(parents=True, exist_ok=True)
    key = str(p)
    with _init_lock:
        existed = p.exists()
        if not existed:
            fd = os.open(key, os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
        c = sqlite3.connect(key, timeout=15)
        c.execute("PRAGMA foreign_keys=ON")
        if not existed or key not in _schema_ready:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.executescript(SCHEMA)
            for suffix in ("", "-wal", "-shm"):
                q = Path(key + suffix)
                if q.exists():
                    try:
                        os.chmod(q, 0o600)
                    except OSError:
                        pass
            _schema_ready.add(key)
        return c


def _parse_ts(s):
    if not s or not isinstance(s, str):
        return 0.0
    m = ISO_RE.match(s.strip())
    if not m:
        return 0.0
    y, mo, d, h, mi, sec, frac, tz = m.groups()
    yr = int(y)
    if yr < 1970:
        return 0.0
    us = int((frac or "")[:6].ljust(6, "0")) if frac else 0
    if not tz or tz == "Z":
        tzinfo = timezone.utc
    else:
        sign = 1 if tz[0] == "+" else -1
        tz_clean = tz[1:].replace(":", "")
        tzinfo = timezone(timedelta(hours=sign * int(tz_clean[:2]), minutes=sign * int(tz_clean[2:4])))
    try:
        return datetime(yr, int(mo), int(d), int(h), int(mi), int(sec), us, tzinfo=tzinfo).timestamp()
    except ValueError:
        return 0.0


def _birth_ts(st):
    bt = getattr(st, "st_birthtime", 0) or 0
    return float(bt) if bt > 0 else float(st.st_mtime)


def _expand(p):
    if not isinstance(p, str) or not p or "\0" in p:
        return ""
    if WIN:
        return osapi.win_expand(p, str(HOME))
    home_s = str(HOME)
    if p == "~":
        return os.path.normpath(home_s)
    if p.startswith("~/"):
        return os.path.normpath(home_s + p[1:])
    if os.path.isabs(p):
        return os.path.normpath(p)
    return ""


def short_path(p):
    if not p:
        return ""
    if WIN:
        got = osapi.win_short(p, str(HOME))
        if got.startswith("~"):
            return got
        hr = os.path.realpath(str(HOME))
        if not osapi.win_eq(hr, str(HOME)):
            return osapi.win_short(p, hr)
        return got
    home_s = str(HOME)
    if p == home_s or p.startswith(home_s + "/"):
        return "~" + p[len(home_s):]
    home_real = os.path.realpath(home_s)
    if home_real != home_s and (p == home_real or p.startswith(home_real + "/")):
        return "~" + p[len(home_real):]
    return p


def _inside(path, root):
    if not path or not root:
        return False
    if WIN:
        return osapi.win_inside(path, root)
    r = root.rstrip("/")
    if not r:
        return path.startswith("/")
    return path == r or path.startswith(r + "/")


def _sid_from_path(path):
    hits = UUID_RE.findall(Path(path).name)
    return hits[-1].lower() if hits else Path(path).stem


def _lower_priority():
    try:
        os.nice(10)
    except OSError:
        pass


def _exception_roots():
    roots = [
        str(Path(CODEX_DIR) / "generated_images"),
        str(Path(AGY_DIR) / "brain"),
    ]
    out = []
    for r in roots:
        out.append(os.path.normpath(r))
        rr = os.path.realpath(r)
        if rr != out[-1]:
            out.append(rr)
    return out


def is_noise_path(path):
    """判断是否落在噪音目录或管理台自身目录内；~/.codex/generated_images 与 agy brain 例外。"""
    if not path:
        return True
    if WIN and not osapi.win_plain(path):
        return True
    real = os.path.realpath(path)
    # 排除管理台自身目录（包含 files/、trash/、library/、thumbs/）
    app_s = os.path.normpath(str(APP_DIR))
    app_r = os.path.realpath(app_s)
    if _inside(path, app_s) or _inside(real, app_r) or _inside(real, app_s):
        return True

    # 两个例外目录：放过其前缀里的隐藏段（.codex / .gemini），仅检查其内部相对层级
    for ex in _exception_roots():
        if _inside(real, ex) or _inside(path, ex):
            base = ex if _inside(real, ex) else ex
            target = real if _inside(real, ex) else path
            rel = os.path.relpath(target, base)
            if rel == ".":
                return True
            for part in Path(rel).parts:
                if part in NOISE_DIRS or part.startswith(".") or WIN and part.lower() in WIN_NOISE:
                    return True
            return False

    # 位于 HOME 内时只检查 HOME 之下的层级（避免测试假 HOME 落在 .tmp 下被误判）
    home_s = os.path.normpath(str(HOME))
    home_r = os.path.realpath(home_s)
    if _inside(real, home_r):
        rel = os.path.relpath(real, home_r)
        parts = Path(rel).parts if rel != "." else ()
    elif _inside(path, home_s):
        rel = os.path.relpath(path, home_s)
        parts = Path(rel).parts if rel != "." else ()
    else:
        parts = Path(real).parts[1:]

    for part in parts:
        if part in NOISE_DIRS or part.startswith(".") or WIN and part.lower() in WIN_NOISE:
            return True
    return False


def is_agy_brain_scratch(path):
    """是否位于 agy brain 目录的 scratch/ 子目录下（任何类型都算过程文件）。"""
    if not path:
        return False
    real = os.path.realpath(path)
    brain_s = os.path.normpath(str(Path(AGY_DIR) / "brain"))
    brain_r = os.path.realpath(brain_s)
    for target, base in ((real, brain_r), (path, brain_s)):
        if _inside(target, base):
            rel = os.path.relpath(target, base)
            if rel != "." and "scratch" in Path(rel).parts[:-1]:
                return True
    return False


def is_web_code_path(path, git_cache=None):
    """网页文件所在上级目录（到 HOME 为止）含 .git，或路径含代码目录段时视为代码，不自动收。"""
    if not path:
        return False
    real = os.path.realpath(path)
    home_s = os.path.normpath(str(HOME))
    home_r = os.path.realpath(home_s)

    # 1. 路径含 /src/、/assets/、/dist/、/public/、/templates/、/www/
    if _inside(real, home_r):
        rel = os.path.relpath(real, home_r)
        dir_parts = Path(rel).parts[:-1] if rel != "." else ()
    elif _inside(path, home_s):
        rel = os.path.relpath(path, home_s)
        dir_parts = Path(rel).parts[:-1] if rel != "." else ()
    else:
        dir_parts = Path(real).parts[1:-1]
    if any(part in WEB_CODE_DIRS for part in dir_parts):
        return True

    # 2. 任一上级目录（到 HOME 为止）含 .git（worktree 下 .git 可能是文件，用 lexists）
    d = os.path.dirname(real)
    visited = []
    found = False
    while d and d != home_r and d != home_s:
        if WIN and (osapi.win_eq(d, home_r) or osapi.win_eq(d, home_s)):
            break
        if git_cache is not None and d in git_cache:
            found = git_cache[d]
            break
        if os.path.lexists(os.path.join(d, ".git")):
            found = True
            visited.append(d)
            break
        visited.append(d)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    if git_cache is not None:
        if found:
            # 只有真正命中 .git 的那层（visited[-1]）及它的子目录确定在 git 内
            for v in visited:
                git_cache[v] = True
        else:
            for v in visited:
                git_cache[v] = False
    return found


def is_temp_location(path):
    """是否位于临时目录或 agy brain 目录（过程图位置 / 手动添加时需复制的位置）。"""
    if not path:
        return False
    real = os.path.realpath(path)
    brain_s = os.path.normpath(str(Path(AGY_DIR) / "brain"))
    brain_r = os.path.realpath(brain_s)
    roots = (*SCRAP_DIRS, brain_s, brain_r)
    return any(_inside(path, r) or _inside(real, r) for r in roots)


def is_scrap_file(path, ext):
    """单文件维度的过程文件判定（不含同对话同目录 >12 张图规则）。"""
    if is_agy_brain_scratch(path):
        return True
    if any(_inside(p, r) for p in (path, os.path.realpath(path)) for r in SCRAP_DIRS):  # 系统临时目录里的，什么类型都算过程文件
        return True
    if ext not in MEDIA_SCRAP_EXTS:
        return False
    if is_temp_location(path):
        return True
    return bool(SCRAP_NAME_RE.search(os.path.basename(path)))


def _unescape_snippet(s):
    if r"\/" in s:
        s = s.replace(r"\/", "/")
    if r"\u" in s:
        s = UNICODE_ESC_RE.sub(lambda m: chr(int(m.group(1), 16)), s)
    return s


def _extract_from_text(s, out):
    if WIN:
        if not s or ("/" not in s and "\\" not in s) or not EXT_STR_RE.search(s):
            return
        st = s.strip()
        if (st.startswith(("~/", "~\\")) or osapi.win_isabs(st)) and "\n" not in st and "\r" not in st and "\0" not in st:
            ext = Path(st).suffix.lower().lstrip(".")
            if ext in EXT_TYPE:
                p = _expand(st)
                if p:
                    out.add(p)
        variants = (s, _unescape_snippet(s)) if (r"\/" in s or r"\u" in s) else (s,)
        win_rx = re.compile(r'file://([^\s"\'<>()\[\]]+)|([A-Za-z]:[\\/][^\s"\'<>|?*\r\n]+|~[\\/][^\s"\'<>|?*\r\n]+)')
        for text in variants:
            for m in win_rx.finditer(text):
                if m.group(1):
                    raw = osapi.win_file_uri_to_path(unquote(m.group(1)))
                else:
                    raw = m.group(2).rstrip(".,;:)]}")
                ext = Path(raw).suffix.lower().lstrip(".")
                if ext in EXT_TYPE:
                    p = _expand(raw)
                    if p:
                        out.add(p)
        return
    if not s or "/" not in s or not EXT_STR_RE.search(s):
        return
    # 若整段本身就是合法的绝对/~ 路径（支持文件名里含逗号等符号）
    st = s.strip()
    if (st.startswith("~/") or (st.startswith("/") and not st.startswith("//"))) and "\n" not in st and "\r" not in st and "\0" not in st:
        ext = Path(st).suffix.lower().lstrip(".")
        if ext in EXT_TYPE:
            p = _expand(SHELL_ESC_RE.sub(r"\1", st))
            if p:
                out.add(p)

    variants = (s, _unescape_snippet(s)) if (r"\/" in s or r"\u" in s) else (s,)
    for text in variants:
        for m in PATH_RE.finditer(text):
            if m.group(1):
                raw = unquote(m.group(1))
                p = _expand(raw)
                if p:
                    out.add(p)
                continue
            raw = SHELL_ESC_RE.sub(r"\1", m.group(2))
            p = _expand(raw)
            if p:
                out.add(p)
            # 若同一段里前面带了无扩展名路径（如 open /a/dir -o /b/out.png），拆分出内部路径起点
            for sm in INNER_START_RE.finditer(raw):
                sub = _expand(raw[sm.start():])
                if sub:
                    out.add(sub)


def _walk_json_strings(obj, out, depth=0):
    if depth > 12:
        return
    if isinstance(obj, str):
        if len(obj) > MAX_LINE_BYTES:
            return
        if not EXT_STR_RE.search(obj):
            return
        # 嵌套 JSON 字符串（如 Codex function_call.arguments）先拆开还原转义
        stripped = obj.strip()
        if len(stripped) >= 2 and stripped[0] in ("{", "["):
            try:
                nested = json.loads(stripped)
                _walk_json_strings(nested, out, depth + 1)
                return
            except ValueError:
                pass
        _extract_from_text(obj, out)
    elif isinstance(obj, dict):
        if obj.get("type") == "base64":
            return
        for k, v in obj.items():
            if k == "data" and isinstance(v, str) and len(v) > 2048 and " " not in v[:200] and "/" not in v[:200]:
                continue
            _walk_json_strings(v, out, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _walk_json_strings(item, out, depth + 1)


def extract_paths_from_line(line_bytes):
    """从单行 JSONL 字节提取所有候选绝对路径（已还原 JSON 转义与 ~）。"""
    if not line_bytes or len(line_bytes) > MAX_LINE_BYTES:
        return set()
    if b"/" not in line_bytes or not EXT_BYTES_RE.search(line_bytes):
        return set()
    out = set()
    try:
        obj = json.loads(line_bytes)
    except ValueError:
        text = line_bytes.decode("utf-8", "replace")
        _extract_from_text(text, out)
        return out
    _walk_json_strings(obj, out)
    return out


MS_TS_BYTES_RE = re.compile(rb'"(?:time|createdAt)"\s*:\s*(\d{10,16})')


def _line_timestamp(line_bytes):
    m = TS_BYTES_RE.search(line_bytes[:600]) or TS_BYTES_RE.search(line_bytes[-400:])
    if m:
        try:
            return _parse_ts(m.group(1).decode("ascii"))
        except (UnicodeDecodeError, ValueError):
            return 0.0
    m2 = MS_TS_BYTES_RE.search(line_bytes[:600]) or MS_TS_BYTES_RE.search(line_bytes[-400:])
    if m2:
        try:
            val = int(m2.group(1))
            return val / 1000.0 if val > 10**11 else float(val)
        except ValueError:
            return 0.0
    return 0.0


def _load_agy_cwds():
    """从 agy 的 conversation_summaries.db 只读获取 {sid: cwd}（子对话继承父对话目录）。"""
    db_p = Path(AGY_DIR) / "conversation_summaries.db"
    if not db_p.exists():
        return {}
    c = None
    try:
        c = sqlite3.connect(f"file:{db_p}?mode=ro", uri=True, timeout=1)
        rows = c.execute(
            "SELECT conversation_id, workspace_uris, parent_conversation_id, spawner_conversation_id "
            "FROM conversation_summaries"
        ).fetchall()
    except (sqlite3.Error, OSError):
        return {}
    finally:
        if c is not None:
            c.close()
    cwds = {}
    parents = {}
    for sid, uris, parent, spawner in rows:
        w = agy.workspace(uris)
        if w:
            cwds[sid] = os.path.normpath(w)
        if parent or spawner:
            parents[sid] = parent or spawner
    for sid, pid in parents.items():
        if sid not in cwds and pid in cwds:
            cwds[sid] = cwds[pid]
    return cwds


def _load_codex_cwds():
    """从 Codex state_*.sqlite 只读获取 {sid: cwd}。"""
    root = Path(CODEX_DIR)
    files = sorted(root.glob("state_*.sqlite"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    if not files:
        return {}
    f = files[-1]
    c = None
    try:
        try:
            c = sqlite3.connect(f"file:{f}?mode=ro", uri=True, timeout=1)
            c.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        except sqlite3.OperationalError:
            if c is not None:
                c.close()
                c = None
            wal = Path(str(f) + "-wal")
            if wal.exists() and wal.stat().st_size:
                return {}
            c = sqlite3.connect(f"file:{f}?immutable=1", uri=True, timeout=1)
        cols = {r[1] for r in c.execute("PRAGMA table_info(threads)")}
        if "cwd" not in cols:
            return {}
        return {
            r[0]: os.path.normpath(r[1])
            for r in c.execute("SELECT id, cwd FROM threads WHERE cwd IS NOT NULL AND cwd != ''")
        }
    except (sqlite3.Error, OSError):
        return {}
    finally:
        if c is not None:
            c.close()


def sources(days=SCAN_DAYS):
    """返回最近 days 天内修改过的来源对话列表：[(kind, 编号, 路径)]，按修改时间倒序。"""
    cutoff = time.time() - days * 86400 if days else 0
    found = []

    def add(kind, sid, p):
        if WIN and not osapi.win_plain(p):
            return
        try:
            st = os.stat(p)
        except OSError:
            return
        if st.st_mtime < cutoff:
            return
        found.append((st.st_mtime_ns, kind, sid, p))

    # 1. Claude: ~/.claude/projects/*/*.jsonl，以及自己添加的套壳 Claude 目录
    for kind, cdir in [("claude", Path(CLAUDE_DIR)), *((k, d / "projects") for k, d in agents.claude_roots() if k != "claude")]:
        try:
            for p in cdir.glob("*/*.jsonl"):
                add(kind, p.stem, p)
        except OSError:
            pass

    # pi: ~/.pi/agent/sessions/*/<时间>_<编号>.jsonl
    try:
        for p in (Path(PI_DIR) / "sessions").glob("*/*.jsonl"):
            add("pi", p.stem.rsplit("_", 1)[-1], p)
    except OSError:
        pass

    # dsh: 明文镜像
    try:
        for sid, p in dsh.session_files():
            add("dsh", sid, p)
    except OSError:
        pass

    # 2. Codex: ~/.codex/sessions/**/*.jsonl 和 archived_sessions/*.jsonl（跳过 .zst）
    xroot = Path(CODEX_DIR)
    sess = xroot / "sessions"
    if (osapi.win_plain(sess) and sess.exists() if WIN else sess.exists()):
        try:
            for dirpath, _, filenames in os.walk(sess):
                if WIN:
                    dirnames = _
                    dirnames[:] = [d for d in dirnames if d.lower() not in WIN_NOISE and osapi.win_plain(os.path.join(dirpath, d))]
                for fn in filenames:
                    if fn.endswith(".jsonl"):
                        p = Path(dirpath) / fn
                        add("codex", _sid_from_path(p), p)
        except OSError:
            pass
    arch = xroot / "archived_sessions"
    if arch.exists():
        try:
            for p in arch.glob("*.jsonl"):
                add("codex", _sid_from_path(p), p)
        except OSError:
            pass

    # 3. agy: brain/<sid>/.system_generated/logs/transcript_full.jsonl
    abrain = Path(AGY_DIR) / "brain"
    if abrain.exists():
        try:
            for entry in os.scandir(abrain):
                if not entry.is_dir():
                    continue
                tp = Path(entry.path) / agy.LOG
                if tp.exists():
                    add("agy", entry.name, tp)
        except OSError:
            pass

    found.sort(key=lambda x: x[0], reverse=True)
    return [(kind, sid, p) for _, kind, sid, p in found]


def _pick_claude_cwd(path, cwds):
    if not cwds:
        return ""
    folder = Path(path).parent.name
    for c in cwds:
        if re.sub(r"[^a-zA-Z0-9]", "-", c) == folder:
            return c
    return cwds[0]


# 由 server 接上：剪辑项目的素材、工程、配乐不自动收，成片由用户点了才存
skip_auto = None


def _record_auto_file(conn, real_path, st, sid, kind, cwd, mention_ts, now_ts, force_owner=False):
    """登记或更新自动收集的文件，并按最接近生成时间维护主归属与相关对话。"""
    ext = Path(real_path).suffix.lower().lstrip(".")
    ftype = EXT_TYPE.get(ext)
    if not ftype:
        return None
    b_ts = _birth_ts(st)
    ts_int = int(b_ts)
    mtime_int = int(st.st_mtime)
    diff = 0.0 if force_owner else abs((mention_ts or b_ts) - b_ts)
    parent_dir = os.path.dirname(real_path)
    name = os.path.basename(real_path)
    scrap = 1 if is_scrap_file(real_path, ext) else 0
    norm_cwd = _expand(cwd) if cwd else ""

    row = conn.execute(
        "SELECT id, hidden, manual, cwd_manual, scrap FROM files WHERE path=?",
        (real_path,),
    ).fetchone()
    if row:
        fid, hidden, manual, cwd_manual, old_scrap = row
        # 已被用户移出的自动文件不再回来；仅更新文件基础元信息和相关对话
        new_scrap = old_scrap if manual else max(old_scrap, scrap)
        conn.execute(
            "UPDATE files SET size=?, mtime=?, mtime_ns=?, missing=0, scrap=? WHERE id=?",
            (st.st_size, mtime_int, st.st_mtime_ns, new_scrap, fid),
        )
    elif skip_auto and skip_auto(real_path):
        return None
    else:
        cur = conn.execute(
            "INSERT INTO files(path, dir, orig_path, copied, name, ext, type, size, mtime, mtime_ns, ts, "
            "cwd, cwd_manual, sid, kind, mine, manual, scrap, missing, hidden, hidden_at, added_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,0,0,?,0,0,0,?)",
            (real_path, parent_dir, "", 0, name, ext, ftype, st.st_size, mtime_int, st.st_mtime_ns,
             ts_int, norm_cwd, 0, sid, kind, scrap, now_ts),
        )
        fid = cur.lastrowid
        manual = 0
        cwd_manual = 0

    # 更新该对话的提及记录（同一对话多次提及保留最接近生成时间的那次）
    old_s = conn.execute(
        "SELECT diff FROM file_sessions WHERE file_id=? AND sid=?",
        (fid, sid),
    ).fetchone()
    if old_s is None:
        conn.execute(
            "INSERT INTO file_sessions(file_id, sid, kind, cwd, diff, mention_ts) VALUES (?,?,?,?,?,?)",
            (fid, sid, kind, norm_cwd, diff, int(mention_ts or ts_int)),
        )
    elif diff < old_s[0] or (norm_cwd and old_s[0] == diff):
        conn.execute(
            "UPDATE file_sessions SET diff=MIN(diff, ?), cwd=CASE WHEN ?!='' THEN ? ELSE cwd END, "
            "mention_ts=CASE WHEN ?<diff THEN ? ELSE mention_ts END WHERE file_id=? AND sid=?",
            (diff, norm_cwd, norm_cwd, diff, int(mention_ts or ts_int), fid, sid),
        )

    # 重算最接近文件生成时间的主归属对话
    best = conn.execute(
        "SELECT sid, kind, cwd FROM file_sessions WHERE file_id=? ORDER BY diff ASC, mention_ts ASC, sid ASC LIMIT 1",
        (fid,),
    ).fetchone()
    if best and not manual:
        b_sid, b_kind, b_cwd = best
        if cwd_manual:
            conn.execute("UPDATE files SET sid=?, kind=? WHERE id=?", (b_sid, b_kind, fid))
        else:
            conn.execute(
                "UPDATE files SET sid=?, kind=?, cwd=CASE WHEN ?!='' THEN ? ELSE cwd END WHERE id=?",
                (b_sid, b_kind, b_cwd, b_cwd, fid),
            )
    return fid


def _update_scrap_bursts(conn):
    """同一对话在同一文件夹里生成超过 12 张图的，整批标为过程图（不改动手动添加的）。"""
    placeholders = ",".join("?" * len(IMAGE_EXTS))
    bursts = conn.execute(
        f"SELECT sid, dir FROM files "
        f"WHERE manual=0 AND sid!='' AND dir!='' AND ext IN ({placeholders}) "
        f"GROUP BY sid, dir HAVING COUNT(*) > ?",
        (*IMAGE_EXTS, SCRAP_DIR_LIMIT),
    ).fetchall()
    for sid, d in bursts:
        conn.execute(
            f"UPDATE files SET scrap=1 WHERE manual=0 AND sid=? AND dir=? AND ext IN ({placeholders})",
            (sid, d, *IMAGE_EXTS),
        )


def _get_meta_int(conn, key, default=0):
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return default


def _set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, str(value)))


def _clean_web_code(conn, git_cache=None):
    """清掉已收但属于网页代码的自动记录（手动加的、收藏的、在合集里的不动）。"""
    rows = conn.execute(
        "SELECT id, path FROM files "
        "WHERE type='web' AND manual=0 AND mine=0 "
        "AND id NOT IN (SELECT file_id FROM set_items)"
    ).fetchall()
    drop_ids = [fid for fid, path in rows if is_web_code_path(path, git_cache)]
    if drop_ids:
        conn.executemany("DELETE FROM files WHERE id=?", [(fid,) for fid in drop_ids])
    return len(drop_ids)


def _apply_rules(conn, git_cache=None):
    """规则版本变化时自动重算既有记录：清掉网页代码、重算 scrap，不丢 mine/hidden/合集/改过的项目。"""
    _clean_web_code(conn, git_cache)
    rows = conn.execute("SELECT id, path, ext, scrap FROM files WHERE manual=0").fetchall()
    updates = []
    for fid, path, ext, old_scrap in rows:
        new_scrap = 1 if is_scrap_file(path, (ext or "").lower()) else 0
        if new_scrap != old_scrap:
            updates.append((new_scrap, fid))
    if updates:
        conn.executemany("UPDATE files SET scrap=? WHERE id=?", updates)
    _update_scrap_bursts(conn)
    _set_meta(conn, "rules_version", RULES_VERSION)
    conn.commit()


def _scan_one_source(conn, kind, sid, path, agy_cwds, codex_cwds, now_ts, git_cache=None):
    p = Path(path)
    try:
        st = os.stat(p)
    except OSError:
        return
    size, ino, mtime_ns = st.st_size, st.st_ino, st.st_mtime_ns
    prev = conn.execute(
        "SELECT size, ino, mtime_ns, offset, state FROM scan_files WHERE path=?",
        (str(p),),
    ).fetchone()
    if prev and prev[0] == size and prev[1] == ino and prev[3] == size:
        return

    offset = 0
    state = {}
    if prev and prev[1] == ino and prev[3] <= size:
        offset = prev[3]
        if prev[4]:
            try:
                state = json.loads(prev[4])
            except ValueError:
                state = {}

    conv_start = float(state.get("start") or 0.0)
    conv_end = float(state.get("end") or 0.0)
    real_sid = state.get("sid") or sid
    cwds = list(state.get("cwds") or [])
    seen_meta = bool(state.get("seen_meta", False))
    last_ts = conv_end

    # raw_path -> list of mention timestamps（保留首次与最晚，便于精确计算与 birthtime 的距离）
    mentions = {}

    with open(p, "rb") as f:
        f.seek(offset)
        for line in f:
            if not line.endswith(b"\n"):
                break
            offset += len(line)
            if len(line) > MAX_LINE_BYTES:
                continue

            ts = _line_timestamp(line)
            if ts > 0:
                if conv_start == 0.0 or ts < conv_start:
                    conv_start = ts
                if ts > conv_end:
                    conv_end = ts
                last_ts = ts

            # 提取 cwd 与 Codex 真实 sid
            if kind not in ("codex", "agy") and b'"cwd"' in line[:600]:
                try:
                    d = json.loads(line)
                    c = d.get("cwd")
                    if isinstance(c, str) and c and c not in cwds:
                        cwds.append(c)
                except ValueError:
                    pass
            elif kind == "codex" and (b'"session_meta"' in line[:400] or (not cwds and b'"turn_context"' in line[:400])):
                try:
                    d = json.loads(line)
                    pl = d.get("payload") if isinstance(d, dict) else None
                    if isinstance(pl, dict):
                        if d.get("type") == "session_meta" and not seen_meta:
                            seen_meta = True
                            if pl.get("id"):
                                real_sid = str(pl["id"])
                        c = pl.get("cwd")
                        if isinstance(c, str) and c and c not in cwds:
                            cwds.append(c)
                except ValueError:
                    pass

            if b"/" not in line or not EXT_BYTES_RE.search(line):
                continue

            paths = extract_paths_from_line(line)
            if not paths:
                continue
            mts = ts if ts > 0 else last_ts
            for cand in paths:
                arr = mentions.get(cand)
                if arr is None:
                    mentions[cand] = [mts]
                elif len(arr) < 16 and mts not in arr:
                    arr.append(mts)

    if kind not in ("codex", "agy", "pi", "dsh"):
        cwd = _pick_claude_cwd(p, cwds)
    elif kind == "codex":
        cwd = cwds[0] if cwds else codex_cwds.get(real_sid, "")
    elif kind == "agy":
        cwd = agy_cwds.get(real_sid, "")
    else:
        cwd = cwds[0] if cwds else ""

    # 校验候选路径：存在、普通文件、>0 字节、不在噪音目录、生成时间在对话窗口内
    if mentions and conv_start > 0 and conv_end > 0:
        win_lo = conv_start - 60.0
        win_hi = conv_end + 120.0
        checked_real = {}
        for cand, mts_list in mentions.items():
            if WIN and not osapi.win_plain(cand):
                continue
            try:
                lst = os.stat(cand)
            except OSError:
                continue
            if not stat.S_ISREG(lst.st_mode) or lst.st_size <= 0:
                continue
            real = osapi.win_long(cand) if WIN else os.path.realpath(cand)
            try:
                rst = os.stat(real)
            except OSError:
                continue
            if not stat.S_ISREG(rst.st_mode) or rst.st_size <= 0:
                continue
            if is_noise_path(real):
                continue
            ext = Path(real).suffix.lower().lstrip(".")
            if ext in WEB_EXTS and is_web_code_path(real, git_cache):
                continue
            bt = _birth_ts(rst)
            if not (win_lo <= bt <= win_hi):
                continue
            # 同一 realpath 取最接近 birthtime 的提及时刻
            best_m = min(mts_list, key=lambda t: abs((t or bt) - bt))
            prev_m = checked_real.get(real)
            if prev_m is None or abs((best_m or bt) - bt) < abs((prev_m[1] or bt) - bt):
                checked_real[real] = (rst, best_m)

        for real, (rst, best_m) in checked_real.items():
            _record_auto_file(conn, real, rst, real_sid, kind, cwd, best_m, now_ts)

    new_state = {
        "sid": real_sid,
        "start": conv_start,
        "end": conv_end,
        "cwds": cwds[:4],
        "seen_meta": seen_meta,
    }
    conn.execute(
        "INSERT OR REPLACE INTO scan_files(path, kind, sid, size, ino, mtime_ns, offset, state) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (str(p), kind, real_sid, size, ino, mtime_ns, offset, json.dumps(new_state, ensure_ascii=False)),
    )


def _scan_codex_generated_images(conn, codex_cwds, now_ts, git_cache=None):
    """Codex 的 ~/.codex/generated_images/<编号>/ 整个目录都算产物。"""
    root = Path(CODEX_DIR) / "generated_images"
    if not root.exists():
        return
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for entry in entries:
        if WIN and not osapi.win_plain(entry.path):
            continue
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        sid = entry.name
        cwd = codex_cwds.get(sid, "")
        try:
            for dirpath, dirnames, filenames in os.walk(entry.path):
                dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in NOISE_DIRS]
                if WIN:
                    dirnames[:] = [d for d in dirnames if d.lower() not in WIN_NOISE and osapi.win_plain(os.path.join(dirpath, d))]
                for fn in filenames:
                    if fn.startswith("."):
                        continue
                    ext = Path(fn).suffix.lower().lstrip(".")
                    if ext not in EXT_TYPE:
                        continue
                    fp = os.path.join(dirpath, fn)
                    if WIN and not osapi.win_plain(fp):
                        continue
                    try:
                        real = os.path.realpath(fp)
                        st = os.stat(real)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode) or st.st_size <= 0:
                        continue
                    if is_noise_path(real):
                        continue
                    if ext in WEB_EXTS and is_web_code_path(real, git_cache):
                        continue
                    _record_auto_file(conn, real, st, sid, "codex", cwd, _birth_ts(st), now_ts, force_owner=True)
        except OSError:
            continue


def purge_hidden(conn=None, now=None):
    """清理超过 10 分钟的已移出手动记录；若有副本则移到系统废纸篓，绝不碰用户原文件。"""
    own = conn is None
    if own:
        conn = _connect()
    ts_now = time.time() if now is None else float(now)
    cutoff = int(ts_now - PURGE_DELAY)
    lib_root = os.path.realpath(str(LIB_DIR))
    purged = 0
    try:
        rows = conn.execute(
            "SELECT id, path, copied FROM files WHERE manual=1 AND hidden=1 AND hidden_at > 0 AND hidden_at <= ?",
            (cutoff,),
        ).fetchall()
        for fid, path, copied in rows:
            if copied:
                if WIN and (not osapi.win_below(path, str(LIB_DIR)) or not os.path.isfile(path)):
                    continue
                real = os.path.realpath(path)
                # 严格限定只对管理台 library/ 副本目录里的文件调用系统废纸篓
                if _inside(real, lib_root) and (not osapi.win_eq(real, lib_root) if WIN else real != lib_root) and os.path.lexists(real):
                    if WIN:
                        try:
                            osapi.trash([real])
                        except OSError:
                            continue
                    else:
                        try:
                            res = subprocess.run(["/usr/bin/trash", real], capture_output=True, text=True, timeout=30)
                        except (OSError, subprocess.TimeoutExpired):
                            continue  # 移废纸篓失败留到下次重试
                        if res.returncode != 0:
                            continue  # 返回码不为 0 时保留记录下次再试
                    parent = os.path.dirname(real)
                    if (not osapi.win_eq(parent, lib_root) if WIN else parent != lib_root) and _inside(parent, lib_root):
                        try:
                            os.rmdir(parent)
                        except OSError:
                            pass
            conn.execute("DELETE FROM files WHERE id=?", (fid,))
            purged += 1
        if purged:
            conn.commit()
    finally:
        if own:
            conn.close()
    return purged


def _refresh_missing(conn):
    """核对已入库文件是否还在：不在标 missing，回来就恢复。"""
    rows = conn.execute("SELECT id, path, size, mtime_ns, missing FROM files WHERE hidden=0").fetchall()
    changed = False
    for fid, path, size, mtime_ns, missing in rows:
        try:
            st = os.stat(path)
            alive = stat.S_ISREG(st.st_mode) and st.st_size > 0
        except OSError:
            st = None
            alive = False
        if alive:
            if missing or st.st_size != size or st.st_mtime_ns != mtime_ns:
                conn.execute(
                    "UPDATE files SET missing=0, size=?, mtime=?, mtime_ns=? WHERE id=?",
                    (st.st_size, int(st.st_mtime), st.st_mtime_ns, fid),
                )
                changed = True
        elif not missing:
            conn.execute("UPDATE files SET missing=1 WHERE id=?", (fid,))
            changed = True
    if changed:
        conn.commit()


def scan_sync(db_path=None, stop_after=None, tell=None):
    """同步执行一轮增量扫描；返回 {"done", "total"}。"""
    global _done, _total, _last_done
    items = sources()
    total = len(items) + 1  # +1 代表 Codex generated_images + 状态刷新
    with _lock:
        _total = total
        _done = 0

    conn = _connect(db_path)
    now_ts = int(time.time())
    agy_cwds = _load_agy_cwds()
    codex_cwds = _load_codex_cwds()
    git_cache = {}
    done = 0
    try:
        purge_hidden(conn, now=now_ts)
        # 规则版本号变更时自动重算：清网页代码、重算 scrap、重置 scan_files 游标（不丢 mine/hidden/合集/改过的项目）
        rules_ver = _get_meta_int(conn, "rules_version", 0)
        scan_ver = _get_meta_int(conn, "scan_rules_version", 0)
        if scan_ver != RULES_VERSION:
            conn.execute("DELETE FROM scan_files")
            _set_meta(conn, "scan_rules_version", RULES_VERSION)
        if rules_ver != RULES_VERSION:
            _apply_rules(conn, git_cache)
        else:
            if _clean_web_code(conn, git_cache):
                conn.commit()
        conn.commit()

        for kind, sid, path in items:
            if stop_after is not None and done >= stop_after:
                break
            try:
                _scan_one_source(conn, kind, sid, path, agy_cwds, codex_cwds, now_ts, git_cache=git_cache)
            except (OSError, sqlite3.Error, ValueError):
                pass
            done += 1
            if done % COMMIT_BATCH == 0:
                conn.commit()
            with _lock:
                _done = done
            if tell:
                tell(done, total)

        conn.commit()
        if stop_after is None or done < stop_after:
            _scan_codex_generated_images(conn, codex_cwds, now_ts, git_cache=git_cache)
            _update_scrap_bursts(conn)
            conn.commit()
            _refresh_missing(conn)
            done = total
            with _lock:
                _done = done
            if tell:
                tell(done, total)
        else:
            _update_scrap_bursts(conn)
            conn.commit()
    finally:
        conn.close()
        with _lock:
            _last_done = time.time()
    return {"done": done, "total": total}


def start_scan(force=False):
    """后台至多只有一个低优先级扫描子进程；距上次扫完不足 30 秒不重复启。"""
    global _busy, _started_at
    with _lock:
        if _busy:
            return False
        if not force and _last_done > 0 and time.time() - _last_done < RECHECK:
            return False
        _busy = True
        _started_at = time.time()

    where = {
        "DB": str(DB),
        "APP_DIR": str(APP_DIR),
        "HOME": str(HOME),
        "CLAUDE_DIR": str(CLAUDE_DIR),
        "CODEX_DIR": str(CODEX_DIR),
        "AGY_DIR": str(AGY_DIR),
        "PI_DIR": str(PI_DIR),
        "LIB_DIR": str(LIB_DIR),
        "PLACES_FILE": str(PLACES_FILE),
    }

    def run():
        global _busy, _done, _total, _last_done, _started_at
        try:
            if WIN:
                p = subprocess.Popen(
                    [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), json.dumps(where)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    **osapi.priority_kw(),
                )
            else:
                p = subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), json.dumps(where)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    preexec_fn=_lower_priority,
                )
            with p.stdout:
                for line in p.stdout:
                    d = json.loads(line)
                    with _lock:
                        _done, _total = int(d[0]), int(d[1])
            p.wait()
        except (OSError, ValueError):
            pass
        finally:
            with _lock:
                _busy = False
                _started_at = 0.0
                _last_done = time.time()

    threading.Thread(target=run, daemon=True, name="lib-scan").start()
    return True


def reset_state():
    """测试辅助：重置内存状态。"""
    global _busy, _done, _total, _last_done, _started_at
    with _lock:
        _busy = False
        _done = 0
        _total = 0
        _last_done = 0.0
        _started_at = 0.0
        _schema_ready.clear()
    with _thumb_fail_lock:
        _thumb_fail.clear()


def _public_dirs():
    home_s = os.path.normpath(str(HOME))
    out = set()
    if WIN:
        for d in (home_s, os.path.join(home_s, "Desktop"), os.path.join(home_s, "Downloads"), os.path.join(home_s, "Documents")):
            for v in (d, os.path.realpath(d)):
                n = osapi.win_norm(v)
                if n:
                    out.add(n.casefold())
        for drv in osapi.drives():
            out.add(drv.casefold())
        return out
    for d in (home_s, os.path.join(home_s, "Desktop"), os.path.join(home_s, "Downloads"), os.path.join(home_s, "Documents"), "/"):
        out.add(os.path.normpath(d))
        out.add(os.path.realpath(d))
    return out


def _pinned_dirs():
    try:
        if WIN:
            data = json.loads(Path(PLACES_FILE).read_text(encoding="utf-8"))
        else:
            data = json.loads(Path(PLACES_FILE).read_text())
        return [d for d in data if isinstance(d, str)]
    except (OSError, ValueError):
        return []


def infer_project(file_path, known_dirs=(), conn=None):
    """按包含该文件的最深已知项目目录推断项目，排除个人目录、桌面、下载、文稿。"""
    real = os.path.realpath(file_path)
    pub = _public_dirs()
    cands = []
    seen = set()

    all_dirs = list(known_dirs or ()) + _pinned_dirs()
    if conn is not None:
        for (c,) in conn.execute("SELECT DISTINCT cwd FROM files WHERE cwd != ''"):
            all_dirs.append(c)

    for raw in all_dirs:
        exp = _expand(raw)
        if not exp:
            continue
        rdir = os.path.realpath(exp)
        if WIN:
            key = (osapi.win_norm(rdir) or rdir).casefold()
            ekey = (osapi.win_norm(exp) or exp).casefold()
            if ekey in pub or key in pub or key in seen:
                continue
            seen.add(key)
        else:
            if exp in pub or rdir in pub or rdir in seen:
                continue
            seen.add(rdir)
        if _inside(real, rdir) and (not osapi.win_eq(real, rdir) if WIN else real != rdir):
            cands.append((len(Path(rdir).parts), len(rdir), exp))

    if not cands:
        return ""
    cands.sort(reverse=True)
    return cands[0][2]


def _copy_to_lib(src_real, name):
    clean = re.sub(r"[\x00-\x1f\x7f/:\\]", "_", os.path.basename(name)).strip().lstrip(".")[-160:] or "文件"
    lib_root = Path(LIB_DIR)
    if WIN and (osapi.win_valid_name(clean) or not osapi.win_plain(lib_root, fixed=True)):
        raise Problem("资料路径无效")
    lib_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    box = lib_root / (time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3))
    box.mkdir(mode=0o700)
    dst = box / clean
    shutil.copy2(src_real, dst)
    return os.path.realpath(str(dst))


def _save_bytes_to_lib(data, name):
    clean = re.sub(r"[\x00-\x1f\x7f/:\\]", "_", os.path.basename(name)).strip().lstrip(".")[-160:] or "image.png"
    lib_root = Path(LIB_DIR)
    if WIN and (osapi.win_valid_name(clean) or not osapi.win_plain(lib_root, fixed=True)):
        raise Problem("资料路径无效")
    lib_root.mkdir(mode=0o700, parents=True, exist_ok=True)
    box = lib_root / (time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3))
    box.mkdir(mode=0o700)
    dst = box / clean
    dst.write_bytes(data)
    return os.path.realpath(str(dst))


def add_files(paths, sid="", kind="", cwd="", known_dirs=(), db_path=None):
    """手动添加文件到资料空间；临时目录里的文件会复制一份到 HERE/library/。"""
    if isinstance(paths, str):
        paths = [paths]
    if not isinstance(paths, list) or not paths:
        raise Problem("请选择要添加的文件")

    conn = _connect(db_path)
    now_ts = int(time.time())
    added = []
    skipped_dirs = 0
    errors = []
    norm_given_cwd = _expand(cwd) if cwd else ""
    try:
        for raw in paths:
            exp = _expand(raw)
            if not exp or WIN and not osapi.win_plain(exp) or not os.path.lexists(exp):
                errors.append("文件不在了：" + str(raw))
                continue
            real = osapi.win_long(exp) if WIN else os.path.realpath(exp)
            try:
                st = os.stat(real)
            except OSError:
                errors.append("读不到文件：" + str(raw))
                continue
            if stat.S_ISDIR(st.st_mode):
                skipped_dirs += 1
                continue
            if not stat.S_ISREG(st.st_mode):
                errors.append("不是普通文件：" + os.path.basename(real))
                continue
            if st.st_size > MAX_FILE_BYTES:
                errors.append(f"{os.path.basename(real)} 超过 2 GB 上限")
                continue

            orig_path = ""
            copied = 0
            store_path = real
            b_ts = int(_birth_ts(st))
            name = os.path.basename(real)

            if is_temp_location(exp) or is_temp_location(real):
                # 同一临时文件（原路径+大小+mtime 未变）已复制过则复用，避免重复副本
                dup = conn.execute(
                    "SELECT id, path FROM files WHERE copied=1 AND orig_path=? AND size=? AND mtime_ns=?",
                    (real, st.st_size, st.st_mtime_ns),
                ).fetchone()
                if dup and os.path.isfile(dup[1]):
                    conn.execute(
                        "UPDATE files SET mine=1, hidden=0, hidden_at=0, missing=0, scrap=0 WHERE id=?",
                        (dup[0],),
                    )
                    added.append(dup[0])
                    continue
                store_path = _copy_to_lib(real, name)
                orig_path = real
                copied = 1
                st = os.stat(store_path)

            ext = Path(name).suffix.lower().lstrip(".")
            ftype = EXT_TYPE.get(ext, "other")
            parent_dir = os.path.dirname(store_path)

            # 归类：指定对话 cwd > 推断项目
            file_cwd = norm_given_cwd
            if not file_cwd and not sid:
                file_cwd = infer_project(orig_path or store_path, known_dirs, conn)

            existing = conn.execute(
                "SELECT id, sid, cwd, cwd_manual FROM files WHERE path=?",
                (store_path,),
            ).fetchone()
            if existing:
                fid, old_sid, old_cwd, cwd_manual = existing
                new_sid = old_sid or sid
                new_kind = kind if (not old_sid and sid) else None
                new_cwd = old_cwd if (cwd_manual or old_cwd) else file_cwd
                conn.execute(
                    "UPDATE files SET mine=1, hidden=0, hidden_at=0, missing=0, scrap=0, "
                    "size=?, mtime=?, mtime_ns=?, cwd=?, sid=?, "
                    "kind=CASE WHEN ? IS NOT NULL THEN ? ELSE kind END WHERE id=?",
                    (st.st_size, int(st.st_mtime), st.st_mtime_ns, new_cwd, new_sid, new_kind, new_kind or "", fid),
                )
                added.append(fid)
            else:
                cur = conn.execute(
                    "INSERT INTO files(path, dir, orig_path, copied, name, ext, type, size, mtime, mtime_ns, ts, "
                    "cwd, cwd_manual, sid, kind, mine, manual, scrap, missing, hidden, hidden_at, added_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,1,1,0,0,0,0,?)",
                    (store_path, parent_dir, orig_path, copied, name, ext, ftype, st.st_size,
                     int(st.st_mtime), st.st_mtime_ns, b_ts, file_cwd, sid, kind if sid else "", now_ts),
                )
                added.append(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()

    if not added:
        if skipped_dirs and not errors:
            raise Problem("暂不支持添加文件夹，请选择具体文件")
        raise Problem(errors[0] if errors else "没有添加任何文件")

    msg = f"已添加 {len(added)} 个文件到资料空间" if len(added) > 1 else "已添加到资料空间"
    if skipped_dirs:
        msg += f"（已跳过 {skipped_dirs} 个文件夹）"
    elif errors:
        msg += f"（另有 {len(errors)} 个未成功）"
    return {"message": msg, "ids": added}


def add_bytes(data, name, sid="", kind="", cwd="", db_path=None):
    """把对话里的内嵌图片（如 Claude base64 图片）保存副本并加入资料空间。"""
    if not data:
        raise Problem("图片内容为空")
    if len(data) > MAX_FILE_BYTES:
        raise Problem("文件超过 2 GB 上限")
    store_path = _save_bytes_to_lib(data, name)
    st = os.stat(store_path)
    ext = Path(store_path).suffix.lower().lstrip(".")
    ftype = EXT_TYPE.get(ext, "other")
    norm_cwd = _expand(cwd) if cwd else ""
    now_ts = int(time.time())
    conn = _connect(db_path)
    try:
        cur = conn.execute(
            "INSERT INTO files(path, dir, orig_path, copied, name, ext, type, size, mtime, mtime_ns, ts, "
            "cwd, cwd_manual, sid, kind, mine, manual, scrap, missing, hidden, hidden_at, added_at) "
            "VALUES (?,?,'',1,?,?,?,?,?,?,?,?,0,?,?,1,1,0,0,0,0,?)",
            (store_path, os.path.dirname(store_path), os.path.basename(store_path), ext, ftype, st.st_size,
             int(st.st_mtime), st.st_mtime_ns, now_ts, norm_cwd, sid, kind if sid else "", now_ts),
        )
        fid = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    return {"message": "已添加到资料空间", "ids": [fid]}


def _ids_arg(d):
    ids = d.get("ids")
    if ids is None and d.get("id") is not None:
        ids = [d.get("id")]
    if not isinstance(ids, list) or not ids:
        raise Problem("未选择文件")
    out = []
    for x in ids:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            raise Problem("文件编号无效")
    return out


def _clean_set_name(name):
    if not isinstance(name, str):
        raise Problem("合集名称无效")
    s = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()[:60]
    if not s:
        raise Problem("合集名称不能为空")
    return s


def act(d, known_dirs=(), session_info=None, db_path=None):
    """处理 POST /api/lib 的全部操作，返回 {message, ...}。"""
    if not isinstance(d, dict):
        raise Problem("请求无效")
    what = d.get("do")
    if what == "add":
        sid = d.get("sid") or ""
        kind = ""
        cwd = d.get("cwd") or ""
        if sid and callable(session_info):
            meta = session_info(sid)
            if meta:
                kind = meta.get("kind") or ""
                cwd = cwd or meta.get("cwd") or ""
        paths = d.get("paths") if d.get("paths") is not None else ([d["path"]] if d.get("path") else [])
        return add_files(paths, sid=sid, kind=kind, cwd=cwd, known_dirs=known_dirs, db_path=db_path)

    conn = _connect(db_path)
    now_ts = int(time.time())
    try:
        purge_hidden(conn, now=now_ts)
        if what in ("star", "unstar"):
            ids = _ids_arg(d)
            val = 1 if what == "star" else 0
            q = ",".join("?" * len(ids))
            conn.execute(f"UPDATE files SET mine=? WHERE id IN ({q})", (val, *ids))
            conn.commit()
            return {"message": "已收藏到“我添加的”" if val else "已取消收藏", "ids": ids}

        if what == "hide":
            ids = _ids_arg(d)
            q = ",".join("?" * len(ids))
            conn.execute(f"UPDATE files SET hidden=1, hidden_at=? WHERE id IN ({q})", (now_ts, *ids))
            conn.commit()
            n = len(ids)
            return {"message": f"已从资料空间移出 {n} 个文件（原文件未改动）" if n > 1 else "已从资料空间移出（原文件未改动）", "ids": ids}

        if what == "unhide":
            ids = _ids_arg(d)
            q = ",".join("?" * len(ids))
            cur = conn.execute(f"UPDATE files SET hidden=0, hidden_at=0 WHERE id IN ({q})", ids)
            conn.commit()
            if cur.rowcount == 0:
                raise Problem("已超出可撤销时间，无法恢复")
            return {"message": "已撤销移出", "ids": ids}

        if what == "project":
            ids = _ids_arg(d)
            raw_cwd = d.get("cwd")
            if raw_cwd is None:
                raise Problem("缺少项目目录")
            norm_cwd = _expand(raw_cwd) if raw_cwd else ""
            if raw_cwd and not norm_cwd:
                raise Problem("项目目录无效")
            q = ",".join("?" * len(ids))
            conn.execute(f"UPDATE files SET cwd=?, cwd_manual=1 WHERE id IN ({q})", (norm_cwd, *ids))
            conn.commit()
            label = Path(norm_cwd).name if norm_cwd else "未归类"
            return {"message": f"已归类到“{label}”", "ids": ids, "cwd": short_path(norm_cwd)}

        if what == "set-new":
            name = _clean_set_name(d.get("name"))
            try:
                cur = conn.execute("INSERT INTO sets(name, created_at) VALUES (?,?)", (name, now_ts))
                conn.commit()
            except sqlite3.IntegrityError:
                raise Problem(f"合集“{name}”已存在")
            return {"message": f"已新建合集“{name}”", "set": {"id": cur.lastrowid, "name": name, "n": 0}}

        if what == "set-rename":
            try:
                set_id = int(d.get("set"))
            except (TypeError, ValueError):
                raise Problem("合集编号无效")
            name = _clean_set_name(d.get("name"))
            try:
                cur = conn.execute("UPDATE sets SET name=? WHERE id=?", (name, set_id))
                conn.commit()
            except sqlite3.IntegrityError:
                raise Problem(f"合集“{name}”已存在")
            if cur.rowcount == 0:
                raise Problem("合集不存在")
            return {"message": f"已改名为“{name}”", "set": {"id": set_id, "name": name}}

        if what == "set-drop":
            try:
                set_id = int(d.get("set"))
            except (TypeError, ValueError):
                raise Problem("合集编号无效")
            cur = conn.execute("DELETE FROM sets WHERE id=?", (set_id,))
            conn.commit()
            if cur.rowcount == 0:
                raise Problem("合集不存在")
            return {"message": "已删除合集（文件未受影响）"}

        if what in ("set-add", "set-remove"):
            try:
                set_id = int(d.get("set"))
            except (TypeError, ValueError):
                raise Problem("合集编号无效")
            ids = _ids_arg(d)
            row = conn.execute("SELECT name FROM sets WHERE id=?", (set_id,)).fetchone()
            if not row:
                raise Problem("合集不存在")
            if what == "set-add":
                conn.executemany(
                    "INSERT OR IGNORE INTO set_items(set_id, file_id, added_at) VALUES (?,?,?)",
                    [(set_id, fid, now_ts) for fid in ids],
                )
                conn.commit()
                return {"message": f"已加入合集“{row[0]}”"}
            q = ",".join("?" * len(ids))
            conn.execute(f"DELETE FROM set_items WHERE set_id=? AND file_id IN ({q})", (set_id, *ids))
            conn.commit()
            return {"message": f"已从合集“{row[0]}”移出"}

        raise Problem("不支持的操作")
    finally:
        _invalidate_session_counts()
        conn.close()


def _pname_of(f_cwd, s_cwd):
    if s_cwd == "~":
        return "个人目录"
    return Path(f_cwd).name if f_cwd else "未归类"


def _build_where(scrap, cwd_vals=(), cwd_none=False, set_id=None, tab="", has_words=False):
    conds = ["f.hidden = 0"]
    params = []
    if not scrap:
        conds.append("(f.scrap = 0 OR f.mine = 1)")
    if cwd_none:
        conds.append("f.cwd = ''")
    elif cwd_vals:
        if len(cwd_vals) == 1:
            conds.append("f.cwd = ?")
            params.append(cwd_vals[0])
        else:
            conds.append("f.cwd IN (" + ",".join("?" * len(cwd_vals)) + ")")
            params.extend(cwd_vals)
    if set_id is not None:
        conds.append("EXISTS (SELECT 1 FROM set_items si_f WHERE si_f.set_id = ? AND si_f.file_id = f.id)")
        params.append(set_id)
    if tab == "mine":
        conds.append("f.mine = 1")
    elif tab and tab != "all":
        conds.append("f.type = ?")
        params.append(tab)
    if has_words:
        conds.append("lib_match(f.name, f.cwd, f.sid) = 1")
    return " AND ".join(conds), params


def _pack_item(r, titles, file_sets):
    fid, name, path, ext, ftype, size, ts, mtime, f_cwd, sid, kind, mine, is_scrap, missing = r
    return {
        "id": fid,
        "name": name,
        "path": path,
        "ext": ext,
        "type": ftype,
        "size": size,
        "ts": ts,
        "mtime": mtime,
        "cwd": short_path(f_cwd),
        "sid": sid,
        "kind": kind,
        "title": titles.get(sid, "") if sid else "",
        "mine": bool(mine),
        "scrap": bool(is_scrap),
        "missing": bool(missing),
        "sets": file_sets.get(fid, []),
    }


def query(tab="", q="", cwd="", set_id=None, scrap=False, group="project", at=0, n=120,
          per_project=0, titles=None, trigger=True, db_path=None):
    """查询资料空间列表、计数、项目相册（含封面）、合集相册（含封面）、最近生成与扫描进度。"""
    titles = titles or {}
    tab = tab if tab in TABS else ""
    group = "time" if group == "time" else "project"
    at = max(0, int(at or 0))
    n = max(0, min(500, int(n if n is not None else 120)))
    per_project = max(0, min(50, int(per_project or 0)))
    want_set = None
    if set_id not in (None, ""):
        try:
            want_set = int(set_id)
        except (TypeError, ValueError):
            want_set = -1
    want_cwd_none = cwd == "__none__"
    cwd_vals = ()
    if not want_cwd_none and cwd:
        exp_cwd = _expand(cwd)
        if exp_cwd:
            real_cwd = os.path.realpath(exp_cwd)
            cwd_vals = (exp_cwd,) if real_cwd == exp_cwd else (exp_cwd, real_cwd)
        else:
            cwd_vals = (cwd,)
    words = [w for w in (q or "").strip().lower().split() if w]
    thumb_q = ",".join("?" * len(THUMB_EXTS))
    force_scan = False

    conn = _connect(db_path)
    try:
        # 规则版本号变更时立即重算既有记录，并安排一次后台重扫
        rules_ver = _get_meta_int(conn, "rules_version", 0)
        scan_ver = _get_meta_int(conn, "scan_rules_version", 0)
        if rules_ver != RULES_VERSION:
            _apply_rules(conn)
        if scan_ver != RULES_VERSION:
            force_scan = True

        if words:
            def _match_q(name, f_cwd, sid):
                s_cwd = short_path(f_cwd)
                pname = _pname_of(f_cwd, s_cwd)
                title = titles.get(sid, "") if sid else ""
                hay = f"{name}\n{pname}\n{s_cwd}\n{title}".lower()
                return 1 if all(w in hay for w in words) else 0
            conn.create_function("lib_match", 3, _match_q)

        # 1. 一次聚合算出各标签数量 + 过程文件数量
        w_cnt, p_cnt = _build_where(True, cwd_vals=cwd_vals, cwd_none=want_cwd_none, set_id=want_set, has_words=bool(words))
        inc_scrap = 1 if scrap else 0
        c_row = conn.execute(
            f"SELECT "
            f"COALESCE(SUM(CASE WHEN f.scrap=1 AND f.mine=0 THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) AND f.mine=1 THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) AND f.type='image' THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) AND f.type='sheet' THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) AND f.type='doc' THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) AND f.type='slide' THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) AND f.type='web' THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) AND f.type='media' THEN 1 ELSE 0 END), 0), "
            f"COALESCE(SUM(CASE WHEN (? OR f.scrap=0 OR f.mine=1) AND f.type='pkg' THEN 1 ELSE 0 END), 0) "
            f"FROM files f WHERE {w_cnt}",
            (inc_scrap, inc_scrap, inc_scrap, inc_scrap, inc_scrap, inc_scrap, inc_scrap, inc_scrap, inc_scrap, *p_cnt),
        ).fetchone()
        counts = {
            "scrap": c_row[0], "all": c_row[1], "mine": c_row[2],
            "image": c_row[3], "sheet": c_row[4], "doc": c_row[5],
            "slide": c_row[6], "web": c_row[7], "media": c_row[8], "pkg": c_row[9],
        }
        if tab == "mine":
            total = counts["mine"]
        elif tab and tab != "all":
            total = counts.get(tab, 0)
        else:
            total = counts["all"]

        # 2. 一条窗口函数 SQL 算出全部项目的数量、最新时间和前 3 张封面（按当前 tab/set/q/scrap 筛选）
        w_proj, p_proj = _build_where(scrap, set_id=want_set, tab=tab, has_words=bool(words))
        proj_rows = conn.execute(
            f"WITH filtered AS ("
            f"  SELECT f.id, f.cwd, f.ext, f.type, f.mtime, f.ts, f.missing, "
            f"         CASE WHEN f.missing=0 AND f.ext IN ({thumb_q}) THEN 1 ELSE 0 END AS has_thumb "
            f"  FROM files f WHERE {w_proj}"
            f"), ranked AS ("
            f"  SELECT id, cwd, ext, type, mtime, ts, missing, "
            f"         COUNT(*) OVER (PARTITION BY cwd) AS cnt, "
            f"         MAX(ts) OVER (PARTITION BY cwd) AS max_ts, "
            f"         ROW_NUMBER() OVER (PARTITION BY cwd ORDER BY has_thumb DESC, ts DESC, id DESC) AS rn "
            f"  FROM filtered"
            f") "
            f"SELECT cwd, cnt, max_ts, id, ext, type, mtime, missing "
            f"FROM ranked WHERE rn <= 3 "
            f"ORDER BY (cwd = '') ASC, max_ts DESC, cwd ASC, rn ASC",
            (*THUMB_EXTS, *p_proj),
        ).fetchall()
        proj_map = {}
        for f_cwd, cnt, max_ts, fid, ext, ftype, mtime, missing in proj_rows:
            p = proj_map.get(f_cwd)
            if p is None:
                s_cwd = short_path(f_cwd)
                p = {
                    "cwd": s_cwd,
                    "name": _pname_of(f_cwd, s_cwd),
                    "n": cnt,
                    "ts": max_ts,
                    "covers": [],
                }
                proj_map[f_cwd] = p
            p["covers"].append({
                "id": fid, "ext": ext, "type": ftype, "mtime": mtime, "missing": bool(missing),
            })
        projects_out = sorted(
            proj_map.values(),
            key=lambda x: (x["cwd"] == "", -x["ts"], x["name"].lower()),
        )

        # 3. 一条窗口函数 SQL 算出全部合集的数量、最新时间和前 3 张封面（按当前 tab/cwd/q/scrap 筛选）
        w_sets, p_sets = _build_where(scrap, cwd_vals=cwd_vals, cwd_none=want_cwd_none, tab=tab, has_words=bool(words))
        set_rows = conn.execute(
            f"WITH filtered AS ("
            f"  SELECT f.id, f.ext, f.type, f.mtime, f.ts, f.missing, "
            f"         CASE WHEN f.missing=0 AND f.ext IN ({thumb_q}) THEN 1 ELSE 0 END AS has_thumb "
            f"  FROM files f WHERE {w_sets}"
            f"), sf AS ("
            f"  SELECT si.set_id, f.id AS file_id, f.ext, f.type, f.mtime, f.ts, f.missing, f.has_thumb "
            f"  FROM set_items si JOIN filtered f ON f.id = si.file_id"
            f"), ranked AS ("
            f"  SELECT s.id AS set_id, s.name AS set_name, s.created_at, "
            f"         sf.file_id, sf.ext, sf.type, sf.mtime, sf.ts, sf.missing, "
            f"         COUNT(sf.file_id) OVER (PARTITION BY s.id) AS cnt, "
            f"         COALESCE(MAX(sf.ts) OVER (PARTITION BY s.id), 0) AS max_ts, "
            f"         ROW_NUMBER() OVER (PARTITION BY s.id ORDER BY sf.has_thumb DESC, sf.ts DESC, sf.file_id DESC) AS rn "
            f"  FROM sets s LEFT JOIN sf ON sf.set_id = s.id"
            f") "
            f"SELECT set_id, set_name, cnt, max_ts, file_id, ext, type, mtime, missing "
            f"FROM ranked WHERE rn <= 3 "
            f"ORDER BY (cnt = 0) ASC, max_ts DESC, created_at ASC, set_id ASC, rn ASC",
            (*THUMB_EXTS, *p_sets),
        ).fetchall()
        sets_map = {}
        sets_out = []
        for sid_, sname, cnt, max_ts, fid, ext, ftype, mtime, missing in set_rows:
            so = sets_map.get(sid_)
            if so is None:
                so = {"id": sid_, "name": sname, "n": cnt, "ts": max_ts, "covers": []}
                sets_map[sid_] = so
                sets_out.append(so)
            if fid is not None:
                so["covers"].append({
                    "id": fid, "ext": ext, "type": ftype, "mtime": mtime, "missing": bool(missing),
                })

        # 4. 分页条目 + 最近生成（仅按项目根视图第一页时取最新 16 条）
        w_items, p_items = _build_where(
            scrap, cwd_vals=cwd_vals, cwd_none=want_cwd_none, set_id=want_set, tab=tab, has_words=bool(words),
        )
        root_project_view = (
            group == "project" and not cwd_vals and not want_cwd_none and want_set is None and not words
        )
        page_rows = []
        recent_rows = []
        if n > 0:
            if root_project_view:
                per_sql = "WHERE proj_rn <= ?" if per_project > 0 else ""
                per_args = (per_project,) if per_project > 0 else ()
                page_rows = conn.execute(
                    f"WITH base AS ("
                    f"  SELECT f.id, f.name, f.path, f.ext, f.type, f.size, f.ts, f.mtime, "
                    f"         f.cwd, f.sid, f.kind, f.mine, f.scrap, f.missing, "
                    f"         MAX(f.ts) OVER (PARTITION BY f.cwd) AS proj_ts, "
                    f"         ROW_NUMBER() OVER (PARTITION BY f.cwd ORDER BY f.ts DESC, f.id DESC) AS proj_rn "
                    f"  FROM files f WHERE {w_items}"
                    f") "
                    f"SELECT id, name, path, ext, type, size, ts, mtime, cwd, sid, kind, mine, scrap, missing "
                    f"FROM base {per_sql} "
                    f"ORDER BY (cwd = '') ASC, proj_ts DESC, cwd ASC, ts DESC, id DESC "
                    f"LIMIT ? OFFSET ?",
                    (*p_items, *per_args, n, at),
                ).fetchall()
                if at == 0:
                    recent_rows = conn.execute(
                        f"SELECT f.id, f.name, f.path, f.ext, f.type, f.size, f.ts, f.mtime, "
                        f"       f.cwd, f.sid, f.kind, f.mine, f.scrap, f.missing "
                        f"FROM files f WHERE {w_items} "
                        f"ORDER BY f.ts DESC, f.id DESC LIMIT 16",
                        p_items,
                    ).fetchall()
            else:
                page_rows = conn.execute(
                    f"SELECT f.id, f.name, f.path, f.ext, f.type, f.size, f.ts, f.mtime, "
                    f"       f.cwd, f.sid, f.kind, f.mine, f.scrap, f.missing "
                    f"FROM files f WHERE {w_items} "
                    f"ORDER BY f.ts DESC, f.id DESC LIMIT ? OFFSET ?",
                    (*p_items, n, at),
                ).fetchall()

        # 5. 一次性拉取本页与最近生成条目的所属合集
        need_ids = {r[0] for r in page_rows} | {r[0] for r in recent_rows}
        file_sets = {}
        if need_ids:
            id_q = ",".join("?" * len(need_ids))
            for sid_, fid in conn.execute(
                f"SELECT set_id, file_id FROM set_items WHERE file_id IN ({id_q})",
                tuple(need_ids),
            ):
                file_sets.setdefault(fid, []).append(sid_)
    finally:
        conn.close()

    if trigger:
        start_scan(force=force_scan)

    page_items = [_pack_item(r, titles, file_sets) for r in page_rows]
    recent_items = [_pack_item(r, titles, file_sets) for r in recent_rows]

    with _lock:
        elapsed = round(time.time() - _started_at, 2) if _busy and _started_at > 0 else 0.0
        scan_info = {"busy": _busy, "done": _done, "total": _total, "elapsed": elapsed}

    return {
        "items": page_items,
        "recent": recent_items,
        "total": total,
        "counts": counts,
        "projects": projects_out,
        "sets": sets_out,
        "scan": scan_info,
    }


def _invalidate_session_counts():
    with _sess_cnt_lock:
        _sess_cnt_cache["at"] = 0.0


def session_counts(db_path=None):
    """每个对话产生的资产数量（非隐藏、非过程或已收藏），用于对话顶部徽章。"""
    if db_path is None:
        with _sess_cnt_lock:
            if time.time() - _sess_cnt_cache["at"] < 4.0 and _sess_cnt_cache["data"] is not None:
                return dict(_sess_cnt_cache["data"])
    conn = _connect(db_path)
    try:
        rows = conn.execute(
            "SELECT u.sid, COUNT(DISTINCT u.fid) FROM ("
            "  SELECT f.sid AS sid, f.id AS fid FROM files f WHERE f.hidden=0 AND (f.scrap=0 OR f.mine=1) AND f.sid<>''"
            "  UNION "
            "  SELECT fs.sid AS sid, f.id AS fid FROM file_sessions fs JOIN files f ON f.id=fs.file_id"
            "  WHERE f.hidden=0 AND (f.scrap=0 OR f.mine=1) AND fs.sid<>''"
            ") u GROUP BY u.sid"
        ).fetchall()
        out = {r[0]: int(r[1]) for r in rows if r[0] and r[1]}
    except sqlite3.Error:
        out = {}
    finally:
        conn.close()
    if db_path is None:
        with _sess_cnt_lock:
            _sess_cnt_cache["at"] = time.time()
            _sess_cnt_cache["data"] = out
    return dict(out)


def session_files(sid, tab="", q="", scrap=False, titles=None, scan_source=None, db_path=None):
    """查询指定对话产生的全部资产；如传入 scan_source=(kind, log_path)，先增量扫描该对话记录。"""
    sid = (sid or "").strip()
    if not sid:
        raise Problem("对话编号无效")
    titles = titles or {}
    tab = tab if tab in TABS else ""
    words = [w for w in (q or "").strip().lower().split() if w]

    conn = _connect(db_path)
    try:
        rules_ver = _get_meta_int(conn, "rules_version", 0)
        if rules_ver != RULES_VERSION:
            _apply_rules(conn)
        if scan_source and len(scan_source) == 2:
            s_kind, s_path = scan_source
            if s_kind and s_path and os.path.isfile(str(s_path)):
                try:
                    now_ts = int(time.time())
                    agy_cwds = _load_agy_cwds() if s_kind == "agy" else {}
                    codex_cwds = _load_codex_cwds() if s_kind == "codex" else {}
                    if _scan_one_source(conn, s_kind, sid, str(s_path), agy_cwds, codex_cwds, now_ts):
                        conn.commit()
                        _invalidate_session_counts()
                except Exception:
                    pass

        base_sql = "f.hidden=0 AND (f.sid=? OR EXISTS (SELECT 1 FROM file_sessions fs WHERE fs.file_id=f.id AND fs.sid=?))"
        all_rows = conn.execute(
            f"SELECT f.id, f.name, f.path, f.ext, f.type, f.size, f.ts, f.mtime, "
            f"       f.cwd, f.sid, f.kind, f.mine, f.scrap, f.missing "
            f"FROM files f WHERE {base_sql} ORDER BY f.ts DESC, f.id DESC",
            (sid, sid),
        ).fetchall()

        # 实时核验存在性（单对话一般几十个文件以内，极快）
        changed_miss = []
        checked = []
        for r in all_rows:
            fid, name, path, ext, ftype, size, ts, mtime, f_cwd, f_sid, kind, mine, is_scrap, missing = r
            now_miss = 0 if os.path.exists(path) else 1
            if now_miss != int(missing):
                changed_miss.append((now_miss, fid))
            checked.append((fid, name, path, ext, ftype, size, ts, mtime, f_cwd, f_sid, kind, mine, is_scrap, now_miss))
        if changed_miss:
            conn.executemany("UPDATE files SET missing=? WHERE id=?", changed_miss)
            conn.commit()

        if words:
            def _hit(r):
                hay = f"{r[1]}\n{short_path(r[8])}\n{r[2]}".lower()
                return all(w in hay for w in words)
            checked = [r for r in checked if _hit(r)]

        counts = {"scrap": 0, "all": 0, "mine": 0, "image": 0, "sheet": 0, "doc": 0, "slide": 0, "web": 0, "media": 0, "pkg": 0}
        for r in checked:
            is_scrap, mine, ftype = bool(r[12]), bool(r[11]), r[4]
            if is_scrap and not mine:
                counts["scrap"] += 1
            if scrap or not is_scrap or mine:
                counts["all"] += 1
                if mine:
                    counts["mine"] += 1
                if ftype in counts:
                    counts[ftype] += 1

        filtered = []
        for r in checked:
            is_scrap, mine, ftype = bool(r[12]), bool(r[11]), r[4]
            if not scrap and is_scrap and not mine:
                continue
            if tab == "mine" and not mine:
                continue
            if tab and tab not in ("all", "mine") and ftype != tab:
                continue
            filtered.append(r)

        need_ids = {r[0] for r in filtered}
        file_sets = {}
        if need_ids:
            id_q = ",".join("?" * len(need_ids))
            for sid_, fid in conn.execute(f"SELECT set_id, file_id FROM set_items WHERE file_id IN ({id_q})", tuple(need_ids)):
                file_sets.setdefault(fid, []).append(sid_)
    finally:
        conn.close()

    items = [_pack_item(r, titles, file_sets) for r in filtered]
    return {"sid": sid, "items": items, "total": len(items), "counts": counts}


def thumb(file_id, db_path=None):
    """凭库内 id 生成或读取 480px 缩略图，返回 (mime, bytes) 或 None（由前端显示类型图标）。"""
    try:
        fid = int(file_id)
    except (TypeError, ValueError):
        return None
    if fid <= 0:
        return None

    conn = _connect(db_path)
    try:
        row = conn.execute("SELECT path, ext FROM files WHERE id=? AND hidden=0", (fid,)).fetchone()
    finally:
        conn.close()
    if not row:
        return None

    real_path, ext = row
    if WIN and not osapi.win_plain(real_path):
        return None
    ext = (ext or "").lower()
    # html/htm 绝不交给 qlmanage（会执行网页脚本）；音视频里的音频、安装包、svg 也直接交由前端显示图标
    if ext in NO_THUMB_EXTS:
        return None

    try:
        st = os.stat(real_path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size <= 0:
        return None

    fail_key = (real_path, st.st_mtime_ns)
    now = time.time()
    with _thumb_fail_lock:
        failed_at = _thumb_fail.get(fail_key)
        if failed_at is not None:
            if now - failed_at < THUMB_FAIL_TTL:
                return None
            _thumb_fail.pop(fail_key, None)

    tdir = Path(THUMB_DIR)
    tdir.mkdir(mode=0o700, parents=True, exist_ok=True)
    use_sips = ext in SIPS_EXTS
    out_ext = ".jpg" if use_sips and ext in ("jpg", "jpeg", "heic") else ".png"
    mime = "image/jpeg" if out_ext == ".jpg" else "image/png"
    key_hash = hashlib.sha256(f"{real_path}\0{st.st_mtime_ns}\0{st.st_size}".encode()).hexdigest()[:24]
    cached_jpg = tdir / (key_hash + ".jpg")
    cached_png = tdir / (key_hash + ".png")
    for cand, cmime in ((cached_jpg, "image/jpeg"), (cached_png, "image/png")):
        if cand.is_file() and cand.stat().st_size > 0:
            return cmime, cand.read_bytes()
    cached = cached_jpg if out_ext == ".jpg" else cached_png

    with _thumb_sem:
        for cand, cmime in ((cached_jpg, "image/jpeg"), (cached_png, "image/png")):
            if cand.is_file() and cand.stat().st_size > 0:
                return cmime, cand.read_bytes()
        tmp_dir = Path(tempfile.mkdtemp(dir=tdir, prefix="t-"))
        try:
            produced = None
            if WIN:
                tmp_out = tmp_dir / "out.png"
                if osapi.thumb(real_path, str(tmp_out), 480) and tmp_out.is_file() and tmp_out.stat().st_size > 0:
                    produced = tmp_out
                    cached = tdir / (key_hash + ".png")
                    mime = "image/png"
            else:
                if use_sips:
                    tmp_out = tmp_dir / ("out" + out_ext)
                    fmt = "jpeg" if out_ext == ".jpg" else "png"
                    cmd = ["/usr/bin/sips", "-Z", "480", "-s", "format", fmt]
                    if fmt == "jpeg":
                        cmd += ["-s", "formatOptions", "80"]
                    cmd += [real_path, "--out", str(tmp_out)]
                    r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=THUMB_TIMEOUT)
                    if r.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 0:
                        produced = tmp_out
                if produced is None:
                    # 其他格式（含 sips 不支持的 webp 等）走 qlmanage -t -s 480
                    r = subprocess.run(
                        ["/usr/bin/qlmanage", "-t", "-s", "480", "-o", str(tmp_dir), real_path],
                        capture_output=True, stdin=subprocess.DEVNULL, timeout=THUMB_TIMEOUT,
                    )
                    if r.returncode == 0:
                        pngs = sorted(tmp_dir.glob("*.png"))
                        if pngs and pngs[0].stat().st_size > 0:
                            produced = pngs[0]
                            if out_ext != ".png":
                                cached = tdir / (key_hash + ".png")
                                mime = "image/png"
            if produced is not None:
                data = produced.read_bytes()
                tmp_dst = tdir / f".{key_hash}.{secrets.token_hex(4)}.tmp"
                tmp_dst.write_bytes(data)
                if WIN:
                    osapi.replace_retry(tmp_dst, cached)
                else:
                    tmp_dst.replace(cached)
                return mime, data
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    with _thumb_fail_lock:
        if len(_thumb_fail) > 4000:
            _thumb_fail.clear()
        _thumb_fail[fail_key] = time.time()
    return None


if __name__ == "__main__":
    cfg = json.loads(sys.argv[1])
    for k in ("DB", "APP_DIR", "HOME", "CLAUDE_DIR", "CODEX_DIR", "AGY_DIR", "PI_DIR", "LIB_DIR", "PLACES_FILE"):
        if k in cfg:
            globals()[k] = Path(cfg[k])
    said = [0.0]

    def tell(done, total):
        if done == total or time.time() - said[0] > 0.3:
            said[0] = time.time()
            print(json.dumps([done, total]), flush=True)

    scan_sync(tell=tell)
