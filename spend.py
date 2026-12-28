"""各工具（Claude 含套壳 / Codex / agy / pi / dsh）的历史 token 消耗统计与增量扫描。仅用标准库。"""
import json, os, re, sqlite3, subprocess, sys, threading, time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import agents
import agy
import codex
import dsh
import osapi

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
HOME = Path.home()
DB = Path(os.environ["CS_SPEND_DB"]) if os.environ.get("CS_SPEND_DB") else HERE / "spend.db"
CLAUDE_DIR = HOME / ".claude/projects"
TRASH_DIR = HERE / "trash"
CODEX_DIR = HOME / ".codex"
AGY_DIR = HOME / ".gemini/antigravity-cli"
PI_DIR = HOME / ".pi/agent"

TOOLS = ("claude", "codex", "agy", "pi", "dsh")


def _tools():
    return [a["id"] for a in agents.all()]
BATCH = 1000
RECHECK = 25  # 扫完后至少隔这么久才接受下一次增量扫描，避免切换范围反复 stat
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
ISO_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:?\d{2})?$"
)

_lock = threading.Lock()
_init_lock = threading.Lock()
_busy = False
_done = 0
_total = 0
_last_done = 0.0
_failed = []
_schema_ready = set()

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    tool TEXT NOT NULL,
    key TEXT NOT NULL,
    at INTEGER NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    fresh INTEGER NOT NULL DEFAULT 0,
    write INTEGER NOT NULL DEFAULT 0,
    cached INTEGER NOT NULL DEFAULT 0,
    out INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (tool, key)
);
CREATE INDEX IF NOT EXISTS idx_events_at ON events(at);
CREATE TABLE IF NOT EXISTS files (
    path TEXT PRIMARY KEY,
    tool TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    ino INTEGER NOT NULL DEFAULT 0,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    offset INTEGER NOT NULL DEFAULT 0,
    done INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT ''
);
"""


def _connect(db_path=None):
    p = Path(db_path) if db_path is not None else Path(DB)
    p.parent.mkdir(parents=True, exist_ok=True)
    key = str(p)
    # 建库和切 WAL 必须串行，避免扫描线程与首个查询线程同时切 WAL 报 database is locked
    with _init_lock:
        existed = p.exists()
        c = sqlite3.connect(key, timeout=10)
        if not existed or key not in _schema_ready:
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.executescript(SCHEMA)
            _schema_ready.add(key)
        return c


def _parse_ts(s):
    """把 ISO 时间字符串转成 Unix 秒（浮点），兼容 Python 3.9（不支持尾随 Z 和任意位小数）。"""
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


def _is_uuidv7(u):
    return isinstance(u, str) and len(u) == 36 and u[14] == "7"


def _sid_from_path(path):
    hits = UUID_RE.findall(Path(path).name)
    return hits[-1].lower() if hits else Path(path).stem


def _file_row(conn, path):
    r = conn.execute(
        "SELECT size, ino, mtime_ns, offset, done, state FROM files WHERE path=?",
        (str(path),),
    ).fetchone()
    return r


def _save_file(conn, path, tool, size, ino, mtime_ns, offset, done, state=""):
    conn.execute(
        "INSERT OR REPLACE INTO files(path, tool, size, ino, mtime_ns, offset, done, state) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (str(path), tool, size, ino, mtime_ns, offset, int(bool(done)), state),
    )


def _flush_claude(conn, rows, tool="claude"):
    if not rows:
        return
    # 同一个 message.id 在单文件里会多次写入且输出数递增，跨文件分叉会复制历史；保留更完整（输出不减）的那条
    conn.executemany(
        "INSERT INTO events(tool, key, at, model, fresh, write, cached, out) "
        "VALUES (?,?,?,?,?,?,?,?) "
        "ON CONFLICT(tool, key) DO UPDATE SET "
        "at = CASE WHEN excluded.at > 0 AND (events.at = 0 OR excluded.out >= events.out) THEN excluded.at ELSE events.at END, "
        "model = CASE WHEN excluded.model != '' THEN excluded.model ELSE events.model END, "
        "fresh = CASE WHEN excluded.out >= events.out THEN excluded.fresh ELSE events.fresh END, "
        "write = CASE WHEN excluded.out >= events.out THEN excluded.write ELSE events.write END, "
        "cached = CASE WHEN excluded.out >= events.out THEN excluded.cached ELSE events.cached END, "
        "out = MAX(events.out, excluded.out)",
        [(tool, *r) for r in rows],
    )
    rows.clear()


def _scan_claude_file(conn, path, tool="claude"):
    st = os.stat(path)
    size, ino, mtime_ns = st.st_size, st.st_ino, st.st_mtime_ns
    prev = _file_row(conn, path)
    if prev and prev[0] == size and prev[1] == ino and prev[3] == size and prev[4]:
        return
    offset = 0
    last_at = 0
    if prev and prev[1] == ino and prev[3] <= size:
        offset = prev[3]
        if prev[5]:
            try:
                last_at = int(json.loads(prev[5]).get("at") or 0)
            except ValueError:
                last_at = 0
    batch = []
    with open(path, "rb") as f:
        f.seek(offset)
        for line in f:
            if not line.endswith(b"\n"):
                break  # 正在写入的半行留到下次再读
            offset += len(line)
            if b'"assistant"' not in line or b'"usage"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict) or d.get("type") != "assistant":
                continue
            msg = d.get("message")
            if not isinstance(msg, dict):
                continue
            model = msg.get("model") or ""
            if model == "<synthetic>":
                continue
            mid = msg.get("id")
            u = msg.get("usage")
            if not mid or not isinstance(u, dict):
                continue
            fresh = max(0, int(u.get("input_tokens") or 0))
            write = max(0, int(u.get("cache_creation_input_tokens") or 0))
            cached = max(0, int(u.get("cache_read_input_tokens") or 0))
            out = max(0, int(u.get("output_tokens") or 0))
            if fresh + write + cached + out <= 0:
                continue
            at = int(_parse_ts(d.get("timestamp"))) or last_at
            if at <= 0:
                continue
            last_at = at
            batch.append((str(mid), at, str(model), fresh, write, cached, out))
            if len(batch) >= BATCH:
                _flush_claude(conn, batch, tool)
                _save_file(conn, path, tool, size, ino, mtime_ns, offset, offset == size, json.dumps({"at": last_at}))
                conn.commit()
    _flush_claude(conn, batch, tool)
    _save_file(conn, path, tool, size, ino, mtime_ns, offset, offset == size, json.dumps({"at": last_at}))
    conn.commit()


def _flush_pi(conn, rows):
    if not rows:
        return
    conn.executemany(
        "INSERT INTO events(tool, key, at, model, fresh, write, cached, out) "
        "VALUES ('pi',?,?,?,?,?,?,?) "
        "ON CONFLICT(tool, key) DO UPDATE SET "
        "at = CASE WHEN excluded.at > 0 THEN excluded.at ELSE events.at END, "
        "model = CASE WHEN excluded.model != '' THEN excluded.model ELSE events.model END, "
        "fresh = MAX(events.fresh, excluded.fresh), "
        "write = MAX(events.write, excluded.write), "
        "cached = MAX(events.cached, excluded.cached), "
        "out = MAX(events.out, excluded.out)",
        rows,
    )
    rows.clear()


def _scan_pi_file(conn, path):
    st = os.stat(path)
    size, ino, mtime_ns = st.st_size, st.st_ino, st.st_mtime_ns
    prev = _file_row(conn, path)
    if prev and prev[0] == size and prev[1] == ino and prev[3] == size and prev[4]:
        return
    offset = 0
    last_at = 0
    last_model = ""
    if prev and prev[1] == ino and prev[3] <= size:
        offset = prev[3]
        if prev[5]:
            try:
                st_d = json.loads(prev[5])
                last_at = int(st_d.get("at") or 0)
                last_model = str(st_d.get("model") or "")
            except (ValueError, AttributeError):
                pass
    batch = []
    with open(path, "rb") as f:
        f.seek(offset)
        for line in f:
            if not line.endswith(b"\n"):
                break
            offset += len(line)
            has_usage = b'"usage"' in line
            has_mc = not has_usage and b'"model_change"' in line[:200]
            if not has_usage and not has_mc:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            kind = d.get("type")
            if kind == "model_change":
                if d.get("modelId"):
                    last_model = str(d["modelId"])
                continue
            u, model = None, ""
            if kind == "message":
                msg = d.get("message")
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    u = msg.get("usage")
                    model = str(msg.get("model") or "")
            elif kind in ("usage", "compaction", "branch_summary"):
                u = d.get("usage")
                model = str(d.get("model") or "")
            if not isinstance(u, dict):
                continue
            if model:
                last_model = model
            else:
                model = last_model
            fresh = max(0, int(u.get("input") or 0))
            write = max(0, int(u.get("cacheWrite") or 0))
            cached = max(0, int(u.get("cacheRead") or 0))
            out = max(0, int(u.get("output") or 0))
            if fresh + write + cached + out <= 0:
                continue
            ts_raw = str(d.get("timestamp") or "")
            at = int(_parse_ts(ts_raw)) or last_at
            if at <= 0:
                continue
            last_at = at
            eid = str(d.get("id") or "")
            key = f"{eid}|{ts_raw}" if eid else f"{Path(path).name}:{offset}|{ts_raw}"
            batch.append((key, at, model, fresh, write, cached, out))
            if len(batch) >= BATCH:
                _flush_pi(conn, batch)
                _save_file(conn, path, "pi", size, ino, mtime_ns, offset, offset == size, json.dumps({"at": last_at, "model": last_model}, ensure_ascii=False))
                conn.commit()
    _flush_pi(conn, batch)
    _save_file(conn, path, "pi", size, ino, mtime_ns, offset, offset == size, json.dumps({"at": last_at, "model": last_model}, ensure_ascii=False))
    conn.commit()


def _flush_dsh(conn, rows):
    if not rows:
        return
    conn.executemany(
        "INSERT INTO events(tool, key, at, model, fresh, write, cached, out) "
        "VALUES ('dsh',?,?,?,?,?,?,?) "
        "ON CONFLICT(tool, key) DO UPDATE SET "
        "at = CASE WHEN excluded.at > 0 THEN excluded.at ELSE events.at END, "
        "model = CASE WHEN excluded.model != '' THEN excluded.model ELSE events.model END, "
        "fresh = MAX(events.fresh, excluded.fresh), "
        "write = MAX(events.write, excluded.write), "
        "cached = MAX(events.cached, excluded.cached), "
        "out = MAX(events.out, excluded.out)",
        rows,
    )
    rows.clear()


def _scan_dsh_file(conn, path):
    st = os.stat(path)
    size, ino, mtime_ns = st.st_size, st.st_ino, st.st_mtime_ns
    prev = _file_row(conn, path)
    if prev and prev[0] == size and prev[1] == ino and prev[3] == size and prev[4]:
        return
    offset = 0
    last_at = 0
    last_model = ""
    if prev and prev[1] == ino and prev[3] <= size:
        offset = prev[3]
        if prev[5]:
            try:
                st_d = json.loads(prev[5])
                last_at = int(st_d.get("at") or 0)
                last_model = str(st_d.get("model") or "")
            except (ValueError, AttributeError):
                pass
    sid = _sid_from_path(path)
    batch = []
    with open(path, "rb") as f:
        f.seek(offset)
        for line in f:
            if not line.endswith(b"\n"):
                break
            offset += len(line)
            has_usage = b'"usage"' in line
            has_ctx = not has_usage and b'"request/context"' in line[:120]
            if not has_usage and not has_ctx:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            kind = d.get("type")
            data = d.get("data")
            if not isinstance(data, dict):
                continue
            if kind == "request/context":
                if data.get("model"):
                    last_model = str(data["model"])
                continue
            if kind != "assistant/message":
                continue
            u = data.get("usage")
            if not isinstance(u, dict):
                continue
            msg = data.get("message")
            src = msg.get("source") if isinstance(msg, dict) else None
            model = str(src.get("model") or "") if isinstance(src, dict) else ""
            if model:
                last_model = model
            else:
                model = last_model
            fresh = max(0, int(u.get("inputTokens") or 0))
            write = max(0, int(u.get("cacheWriteTokens") or 0))
            cached = max(0, int(u.get("cacheReadTokens") or 0))
            out = max(0, int(u.get("outputTokens") or 0))
            if fresh + write + cached + out <= 0:
                continue
            raw_t = d.get("time")
            at = int(raw_t // 1000) if isinstance(raw_t, (int, float)) and raw_t > 10**11 else (int(raw_t) if isinstance(raw_t, (int, float)) and raw_t > 0 else last_at)
            if at <= 0:
                continue
            last_at = at
            seq = d.get("seq")
            key = f"{sid}|{seq}" if seq is not None else f"{sid}|off:{offset}"
            batch.append((key, at, model, fresh, write, cached, out))
            if len(batch) >= BATCH:
                _flush_dsh(conn, batch)
                _save_file(conn, path, "dsh", size, ino, mtime_ns, offset, offset == size, json.dumps({"at": last_at, "model": last_model}, ensure_ascii=False))
                conn.commit()
    _flush_dsh(conn, batch)
    _save_file(conn, path, "dsh", size, ino, mtime_ns, offset, offset == size, json.dumps({"at": last_at, "model": last_model}, ensure_ascii=False))
    conn.commit()


def _codex_fallback_models():
    """从 state_*.sqlite 读取 {thread_id: model}，用于 rollout 里缺 turn_context 时补齐。"""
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
        if "model" not in cols:
            return {}
        return {r[0]: r[1] for r in c.execute("SELECT id, model FROM threads WHERE model IS NOT NULL AND model != ''")}
    except (sqlite3.Error, OSError):
        return {}
    finally:
        if c is not None:
            c.close()


def _flush_codex(conn, rows):
    if not rows:
        return
    conn.executemany(
        "INSERT INTO events(tool, key, at, model, fresh, write, cached, out) "
        "VALUES ('codex',?,?,?,?,?,?,?) "
        "ON CONFLICT(tool, key) DO UPDATE SET "
        "model = CASE WHEN excluded.model != '' THEN excluded.model ELSE events.model END",
        rows,
    )
    rows.clear()


def _codex_lower_priority():
    try:
        os.nice(10)
    except OSError:
        pass


def _parse_codex_lines(lines, state, fallback_models, path, on_event, allow_partial=False):
    """流式解析 Codex rollout 行；返回更新后的状态。"""
    sid = state.get("sid") or _sid_from_path(path)
    seen_meta = bool(state.get("seen_meta", False))
    model = state.get("model") or ""
    last_total = state.get("last_total")
    forked = bool(state.get("forked", False))
    in_own = bool(state.get("in_own", True))
    meta_ts = float(state.get("meta_ts") or 0.0)
    last_at = int(state.get("at") or 0)
    offset_delta = 0

    for line in lines:
        if not allow_partial and not line.endswith(b"\n"):
            break  # 未压缩文件末尾的半行留到下次
        offset_delta += len(line)
        head = line[:400]
        is_meta = b'"session_meta"' in head
        is_turn = not is_meta and b'"turn_context"' in head
        is_tc = not is_meta and not is_turn and b'"token_count"' in head and b'"info"' in line
        if not (is_meta or is_turn or is_tc):
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        pl = d.get("payload")
        if not isinstance(pl, dict):
            continue
        ts_raw = d.get("timestamp") or ""
        line_ts = _parse_ts(ts_raw)
        if line_ts > 0:
            last_at = int(line_ts)

        if is_meta and d.get("type") == "session_meta":
            # 分叉文件第 2 行常会带入父对话的 session_meta，只认首条，避免把 sid 改回父对话
            if not seen_meta:
                seen_meta = True
                if pl.get("id"):
                    sid = str(pl["id"])
                meta_ts = line_ts or _parse_ts(pl.get("timestamp"))
                if pl.get("forked_from_id"):
                    # 分叉对话开头会带入父对话历史，直到看到属于本对话的 turn_context 才开始计
                    forked = True
                    in_own = False
            continue

        if is_turn and d.get("type") == "turn_context":
            if pl.get("model"):
                model = str(pl["model"])
            if forked and not in_own:
                tid = str(pl.get("turn_id") or "")
                if _is_uuidv7(sid):
                    if _is_uuidv7(tid):
                        if tid >= sid:
                            in_own = True
                    elif line_ts > 0 and meta_ts > 0 and line_ts > meta_ts + 2.0:
                        in_own = True
                else:
                    # 非 UUIDv7（例如测试数据）：以时间戳严格晚于分叉时刻判断
                    if line_ts > 0 and meta_ts > 0 and line_ts > meta_ts + 0.5:
                        in_own = True
            continue

        if is_tc and pl.get("type") == "token_count":
            info = pl.get("info")
            if not isinstance(info, dict):
                continue
            tu = info.get("total_token_usage")
            lu = info.get("last_token_usage")
            if not isinstance(tu, dict) or not isinstance(lu, dict):
                continue
            tot = tu.get("total_tokens")
            if tot is None or tot == last_total:
                continue  # 累计值没变属于重复上报
            last_total = tot
            if forked and not in_own:
                continue  # 复制自父对话的历史记录，避免重复计算
            inp = max(0, int(lu.get("input_tokens") or 0))
            cached = max(0, int(lu.get("cached_input_tokens") or 0))
            write = max(0, int(lu.get("cache_write_input_tokens") or 0))
            out = max(0, int(lu.get("output_tokens") or 0))
            lu_tot = int(lu.get("total_tokens") or 0)
            # Codex 的 input_tokens 包含 cached_input_tokens；若未来出现 cache_write，按 total_tokens 判断是否已计入 input
            if write > 0 and lu_tot == inp + write + out:
                fresh = max(0, inp - cached)
            else:
                fresh = max(0, inp - cached - write)
            if fresh + write + cached + out <= 0:
                continue
            at = int(line_ts) if line_ts > 0 else last_at
            if at <= 0:
                continue
            key = f"{sid}|{ts_raw}|{tot}"
            use_model = model or fallback_models.get(sid, "")
            on_event((key, at, use_model, fresh, write, cached, out))

    new_state = {
        "sid": sid,
        "seen_meta": seen_meta,
        "model": model,
        "last_total": last_total,
        "forked": forked,
        "in_own": in_own,
        "meta_ts": meta_ts,
        "at": last_at,
    }
    return offset_delta, new_state


def _scan_codex_file(conn, path, fallback_models):
    p = Path(path)
    st = os.stat(p)
    size, ino, mtime_ns = st.st_size, st.st_ino, st.st_mtime_ns
    is_zst = p.name.endswith(".zst")
    prev = _file_row(conn, p)
    if is_zst:
        if prev and prev[4] == 1 and prev[0] == size and prev[1] == ino:
            return
        batch = []

        def on_event(ev):
            batch.append(ev)
            if len(batch) >= BATCH:
                _flush_codex(conn, batch)
                conn.commit()

        if WIN:
            proc = subprocess.Popen(
                ["zstd", "-dcq", str(p)],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=codex.ENV,
                **osapi.priority_kw(),
            )
        else:
            proc = subprocess.Popen(
                ["zstd", "-dcq", str(p)],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=codex.ENV,
                preexec_fn=_codex_lower_priority,
            )
        try:
            _parse_codex_lines(proc.stdout, {}, fallback_models, p, on_event, allow_partial=True)
            proc.stdout.close()
            rc = proc.wait()
        except Exception:
            proc.kill()
            try:
                proc.stdout.close()
            except OSError:
                pass
            proc.wait()
            raise
        if rc != 0:
            raise OSError(f"zstd 解压失败 (code={rc})")
        _flush_codex(conn, batch)
        _save_file(conn, p, "codex", size, ino, mtime_ns, size, 1, "")
        conn.commit()
        return

    if prev and prev[0] == size and prev[1] == ino and prev[3] == size and prev[4]:
        return
    offset = 0
    state = {}
    if prev and prev[1] == ino and prev[3] <= size:
        offset = prev[3]
        if prev[5]:
            try:
                state = json.loads(prev[5])
            except ValueError:
                state = {}

    batch = []

    def on_event(ev):
        batch.append(ev)
        if len(batch) >= BATCH:
            _flush_codex(conn, batch)
            conn.commit()

    with open(p, "rb") as f:
        f.seek(offset)
        delta, new_state = _parse_codex_lines(f, state, fallback_models, p, on_event)
    offset += delta
    _flush_codex(conn, batch)
    _save_file(conn, p, "codex", size, ino, mtime_ns, offset, offset == size, json.dumps(new_state, ensure_ascii=False))
    conn.commit()


def _packed_varints(b):
    out = []
    i, n = 0, len(b)
    while i < n:
        r = shift = 0
        while i < n:
            c = b[i]
            i += 1
            r |= (c & 127) << shift
            if c < 128:
                break
            shift += 7
        out.append(r)
    return out


def _pb_timestamp(b):
    """从 protobuf Timestamp (1=秒, 2=纳秒) 提取合理范围的秒数，否则返回 0。"""
    for k, v in agy.fields(b):
        if k == 1 and isinstance(v, int) and 1_000_000_000 <= v <= 4_000_000_000:
            return v
    return 0


def _agy_summary_ts(conv_id):
    """兜底读取 conversation_summaries.db 的 last_modified_time，避免无时间戳时落成今天。"""
    p = Path(AGY_DIR) / "conversation_summaries.db"
    if not p.exists():
        return 0
    c = None
    try:
        c = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=0.5)
        r = c.execute("SELECT last_modified_time FROM conversation_summaries WHERE conversation_id=?", (conv_id,)).fetchone()
        return int(_parse_ts(agy.iso(r[0]))) if r and r[0] else 0
    except (sqlite3.Error, OSError):
        return 0
    finally:
        if c is not None:
            c.close()


def _scan_agy_file(conn, path):
    p = Path(path)
    st = os.stat(p)
    wal = Path(str(p) + "-wal")
    wal_size = wal_mtime = 0
    try:
        wst = os.stat(wal)
        wal_size, wal_mtime = wst.st_size, wst.st_mtime_ns
    except OSError:
        pass
    size = st.st_size + wal_size
    ino = st.st_ino
    mtime_ns = max(st.st_mtime_ns, wal_mtime)

    prev = _file_row(conn, p)
    if prev and prev[0] == size and prev[1] == ino and prev[2] == mtime_ns and prev[4] == 1:
        return

    # 0 字节的占位库（尚未建表）直接跳过
    if size == 0:
        _save_file(conn, p, "agy", size, ino, mtime_ns, -1, 1, "")
        conn.commit()
        return

    last_idx = -1
    prev_at = 0
    if prev and prev[1] == ino:
        last_idx = prev[3]
        if prev[5]:
            try:
                prev_at = int(json.loads(prev[5]).get("at") or 0)
            except ValueError:
                prev_at = 0
    # 最后几条可能随流式完成被更新，重读最近 3 条
    start_idx = max(0, last_idx - 2) if last_idx >= 0 else 0

    ac = None
    try:
        ac = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=0.5)
        tables = {r[0] for r in ac.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "gen_metadata" not in tables:
            _save_file(conn, p, "agy", size, ino, mtime_ns, -1, 1, "")
            conn.commit()
            return
        rows = ac.execute("SELECT idx, data FROM gen_metadata WHERE idx >= ? ORDER BY idx", (start_idx,)).fetchall()
        if not rows:
            _save_file(conn, p, "agy", size, ino, mtime_ns, last_idx, 1, json.dumps({"at": prev_at}))
            conn.commit()
            return

        step_ts = {}
        rid_ts = {}
        if "steps" in tables:
            for sidx, md in ac.execute("SELECT idx, metadata FROM steps WHERE metadata IS NOT NULL"):
                if not isinstance(md, (bytes, bytearray)):
                    continue
                ts = 0
                rid = ""
                try:
                    for k, v in agy.fields(md):
                        if k == 1 and isinstance(v, bytes):
                            t = _pb_timestamp(v)
                            if t:
                                ts = t
                        elif k in (6, 7, 8) and not ts and isinstance(v, bytes):
                            t = _pb_timestamp(v)
                            if t:
                                ts = t
                        elif k == 35 and isinstance(v, bytes):
                            rid = v.decode("utf-8", "replace")
                except (IndexError, ValueError):
                    continue
                if ts:
                    step_ts[sidx] = ts
                    if rid:
                        rid_ts[rid] = ts
    except sqlite3.OperationalError as e:
        msg = str(e).lower()
        if "locked" in msg or "busy" in msg:
            return  # 库正被 agy 写着，下次再读
        raise
    finally:
        if ac is not None:
            ac.close()

    conv_id = p.stem
    parsed = []
    max_idx = last_idx
    for idx, data in rows:
        if idx > max_idx:
            max_idx = idx
        if not isinstance(data, (bytes, bytearray)):
            continue
        f1 = b""
        f2 = b""
        try:
            for k, v in agy.fields(data):
                if k == 1 and isinstance(v, bytes):
                    f1 = v
                elif k == 2 and isinstance(v, bytes):
                    f2 = v
            if not f1:
                continue
            f4 = b""
            f9 = b""
            m19 = ""
            m21 = ""
            for k, v in agy.fields(f1):
                if k == 4 and isinstance(v, bytes):
                    f4 = v
                elif k == 9 and isinstance(v, bytes):
                    f9 = v
                elif k == 19 and isinstance(v, bytes):
                    m19 = v.decode("utf-8", "replace")
                elif k == 21 and isinstance(v, bytes):
                    m21 = v.decode("utf-8", "replace")
            if not f4:
                continue
            fresh = out = write = cached = 0
            rid = ""
            for k, v in agy.fields(f4):
                if isinstance(v, int):
                    if k == 2:
                        fresh = max(0, v)
                    elif k == 3:
                        out = max(0, v)
                    elif k == 4:
                        write = max(0, v)
                    elif k == 5:
                        cached = max(0, v)
                elif k == 7 and isinstance(v, bytes):
                    rid = v.decode("utf-8", "replace")
            if fresh + write + cached + out <= 0:
                continue
            at = 0
            if f9:
                at = _pb_timestamp(f9)
                if not at:
                    for _, sv in agy.fields(f9):
                        if isinstance(sv, bytes):
                            t = _pb_timestamp(sv)
                            if t:
                                at = t
                                break
            if not at and rid:
                at = rid_ts.get(rid, 0)
            if not at and f2:
                for si in _packed_varints(f2):
                    if si in step_ts:
                        at = step_ts[si]
                        break
            parsed.append([idx, at, m21 or m19, fresh, write, cached, out])
        except (IndexError, ValueError):
            continue

    # 缺失时间戳时用相邻条目的时间补齐，绝不用今天代替
    cur_at = prev_at
    for item in parsed:
        if item[1] > 0:
            cur_at = item[1]
        elif cur_at > 0:
            item[1] = cur_at
    cur_at = 0
    for item in reversed(parsed):
        if item[1] > 0:
            cur_at = item[1]
        elif cur_at > 0:
            item[1] = cur_at
    if any(item[1] == 0 for item in parsed):
        fb = _agy_summary_ts(conv_id)
        if fb:
            for item in parsed:
                if item[1] == 0:
                    item[1] = fb

    ev_rows = [
        (f"{conv_id}:{idx}", at, model, fresh, write, cached, out)
        for idx, at, model, fresh, write, cached, out in parsed
        if at > 0
    ]
    if ev_rows:
        conn.executemany(
            "INSERT OR REPLACE INTO events(tool, key, at, model, fresh, write, cached, out) "
            "VALUES ('agy',?,?,?,?,?,?,?)",
            ev_rows,
        )
        prev_at = ev_rows[-1][1]
    _save_file(conn, p, "agy", size, ino, mtime_ns, max_idx, 1, json.dumps({"at": prev_at}))
    conn.commit()


def _trash_tool(box_dir):
    info_p = box_dir / "info.json"
    if info_p.is_file():
        try:
            d = json.loads(info_p.read_text(encoding="utf-8"))
            kind = d.get("kind")
            if kind in ("pi", "dsh"):
                return kind
            if isinstance(kind, str) and kind and kind not in ("agy", "codex"):
                return kind
            orig = d.get("path")
            if isinstance(orig, str) and orig:
                aid = agents.of_path(orig)
                if aid:
                    return aid
        except (OSError, ValueError):
            pass
    return "claude"


def _collect_files():
    """收集各工具所有候选文件，按修改时间倒序排列，使今天和本周的数据最先准。"""
    items = []
    failed = set()

    # 1. Claude（含所有已登记套壳）
    c_roots = [("claude", Path(CLAUDE_DIR))]
    for aid, root in agents.claude_roots():
        if aid != "claude":
            c_roots.append((aid, root / "projects"))
    for tool, root in c_roots:
        if not root.exists():
            continue
        try:
            os.listdir(root)
            for dirpath, _, filenames in os.walk(root):
                for fn in filenames:
                    if not fn.endswith(".jsonl"):
                        continue
                    p = Path(dirpath) / fn
                    try:
                        items.append((p.stat().st_mtime_ns, tool, p))
                    except FileNotFoundError:
                        continue
                    except OSError:
                        failed.add(tool)
        except OSError:
            failed.add(tool)

    # 1b. 管理台废纸篓里的 Claude / 套壳 / pi jsonl
    trash_root = Path(TRASH_DIR)
    if trash_root.exists():
        try:
            for name in os.listdir(trash_root):
                box = trash_root / name
                if not box.is_dir():
                    continue
                t_tool = _trash_tool(box)
                for dirpath, dirnames, filenames in os.walk(box):
                    if Path(dirpath) == box and "brain" in dirnames:
                        dirnames.remove("brain")
                    for fn in filenames:
                        if not fn.endswith(".jsonl"):
                            continue
                        p = Path(dirpath) / fn
                        try:
                            items.append((p.stat().st_mtime_ns, t_tool, p))
                        except FileNotFoundError:
                            continue
                        except OSError:
                            failed.add(t_tool)
        except OSError:
            failed.add("claude")

    # 2. Codex：sessions 与 archived_sessions 下的 rollout-*.jsonl / .jsonl.zst
    codex_root = Path(CODEX_DIR)
    for sub in ("sessions", "archived_sessions"):
        d = codex_root / sub
        if not d.exists():
            continue
        try:
            os.listdir(d)
            for dirpath, _, filenames in os.walk(d):
                for fn in filenames:
                    if not fn.startswith("rollout-"):
                        continue
                    if not (fn.endswith(".jsonl") or fn.endswith(".jsonl.zst")):
                        continue
                    p = Path(dirpath) / fn
                    try:
                        items.append((p.stat().st_mtime_ns, "codex", p))
                    except FileNotFoundError:
                        continue
                    except OSError:
                        failed.add("codex")
        except OSError:
            failed.add("codex")

    # 3. agy：conversations/*.db
    agy_convs = Path(AGY_DIR) / "conversations"
    if agy_convs.exists():
        try:
            for name in os.listdir(agy_convs):
                if not name.endswith(".db"):
                    continue
                p = agy_convs / name
                try:
                    mtime = p.stat().st_mtime_ns
                    wal = Path(str(p) + "-wal")
                    if wal.exists():
                        mtime = max(mtime, wal.stat().st_mtime_ns)
                    items.append((mtime, "agy", p))
                except FileNotFoundError:
                    continue
                except OSError:
                    failed.add("agy")
        except OSError:
            failed.add("agy")

    # 4. pi：sessions/*/*.jsonl
    pi_sess = Path(PI_DIR) / "sessions"
    if pi_sess.exists():
        try:
            os.listdir(pi_sess)
            for dirpath, _, filenames in os.walk(pi_sess):
                for fn in filenames:
                    if not fn.endswith(".jsonl"):
                        continue
                    p = Path(dirpath) / fn
                    try:
                        items.append((p.stat().st_mtime_ns, "pi", p))
                    except FileNotFoundError:
                        continue
                    except OSError:
                        failed.add("pi")
        except OSError:
            failed.add("pi")

    # 5. dsh：明文镜像
    try:
        for _, p in dsh.session_files():
            try:
                items.append((p.stat().st_mtime_ns, "dsh", p))
            except FileNotFoundError:
                continue
            except OSError:
                failed.add("dsh")
    except OSError:
        failed.add("dsh")

    items.sort(key=lambda x: x[0], reverse=True)
    return items, failed


def scan_sync(db_path=None, stop_after=None, tell=None):
    """同步执行一轮完整/增量扫描；返回 {"done", "total", "failed"}。"""
    global _busy, _done, _total, _last_done, _failed
    items, failed = _collect_files()
    with _lock:
        _total = len(items)
        _done = 0
        _failed = sorted(failed)

    conn = _connect(db_path)
    fallback_models = None
    done = 0
    try:
        for _, tool, path in items:
            if stop_after is not None and done >= stop_after:
                break
            try:
                if tool == "codex":
                    if fallback_models is None:
                        fallback_models = _codex_fallback_models()
                    _scan_codex_file(conn, path, fallback_models)
                elif tool == "agy":
                    _scan_agy_file(conn, path)
                elif tool == "pi":
                    _scan_pi_file(conn, path)
                elif tool == "dsh":
                    _scan_dsh_file(conn, path)
                else:
                    _scan_claude_file(conn, path, tool)
            except FileNotFoundError:
                pass
            except (OSError, sqlite3.Error, ValueError):
                failed.add(tool)
            done += 1
            with _lock:
                _done = done
                _failed = sorted(failed)
            if tell:
                tell(done, len(items), sorted(failed))
    finally:
        conn.close()
        with _lock:
            _last_done = time.time()
    return {"done": done, "total": len(items), "failed": sorted(failed)}


def start_scan(force=False):
    """确保后台至多只有一个扫描线程在跑；返回是否新启动。"""
    global _busy
    with _lock:
        if _busy:
            return False
        if not force and _last_done > 0 and time.time() - _last_done < RECHECK:
            return False
        _busy = True

    # 单独开一个低优先级进程扫：首次要读几十 GB，放在服务里会拖慢网页，内存也还不回来
    where = {"DB": DB, "CLAUDE_DIR": CLAUDE_DIR, "TRASH_DIR": TRASH_DIR, "CODEX_DIR": CODEX_DIR, "AGY_DIR": AGY_DIR,
             "PI_DIR": PI_DIR, "AGENTS_FILE": agents.FILE, "AGENTS_HOME": agents.HOME}

    def run():
        global _busy, _done, _total, _failed, _last_done
        ok = False
        try:
            if WIN:
                p = subprocess.Popen([sys.executable, "-X", "utf8", str(Path(__file__).resolve()), json.dumps({k: str(v) for k, v in where.items()})],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **osapi.priority_kw())
            else:
                p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), json.dumps({k: str(v) for k, v in where.items()})],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, preexec_fn=_codex_lower_priority)
            with p.stdout:
                for line in p.stdout:
                    d = json.loads(line)
                    with _lock:
                        _done, _total, _failed = d
            ok = p.wait() == 0
        except (OSError, ValueError):
            pass
        finally:
            with _lock:
                _busy = False
                _last_done = time.time()
                if not ok:
                    _failed = _tools()

    threading.Thread(target=run, daemon=True, name="spend-scan").start()
    return True


def reset_state():
    """测试辅助：重置内存中的扫描状态。"""
    global _busy, _done, _total, _last_done, _failed
    with _lock:
        _busy = False
        _done = 0
        _total = 0
        _last_done = 0.0
        _failed = []
        _schema_ready.clear()


def _blank_total():
    return {"fresh": 0, "write": 0, "cached": 0, "out": 0, "n": 0}


def _add_total(dst, fresh, write, cached, out, n):
    dst["fresh"] += fresh
    dst["write"] += write
    dst["cached"] += cached
    dst["out"] += out
    dst["n"] += n


def _sum_total(t):
    return t["fresh"] + t["write"] + t["cached"] + t["out"]


def _bucket_plan(rng, now_local, since_date):
    """返回 (start_ts, end_ts, unit, sql_expr, keys)。"""
    today = now_local.date()
    tz = now_local.tzinfo
    start_today = datetime(today.year, today.month, today.day, tzinfo=tz)
    end_tomorrow = start_today + timedelta(days=1)

    if rng == "today":
        day_s = today.strftime("%Y-%m-%d")
        keys = [f"{day_s} {h:02d}:00" for h in range(24)]
        return (
            int(start_today.timestamp()),
            int(end_tomorrow.timestamp()),
            "hour",
            "strftime('%Y-%m-%d %H:00', at, 'unixepoch', 'localtime')",
            keys,
        )

    if rng in ("7", "30"):
        days = int(rng)
        start_day = today - timedelta(days=days - 1)
        start_dt = datetime(start_day.year, start_day.month, start_day.day, tzinfo=tz)
        keys = [(start_day + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]
        return (
            int(start_dt.timestamp()),
            int(end_tomorrow.timestamp()),
            "day",
            "strftime('%Y-%m-%d', at, 'unixepoch', 'localtime')",
            keys,
        )

    # all：不设时间上限，避免机器时钟偏差漏掉事件
    if since_date is None:
        return 1, None, "month", "strftime('%Y-%m', at, 'unixepoch', 'localtime')", []

    first = min(since_date, today)
    months = (today.year - first.year) * 12 + (today.month - first.month) + 1
    if months > 24:
        keys = [str(y) for y in range(first.year, today.year + 1)]
        return 1, None, "year", "strftime('%Y', at, 'unixepoch', 'localtime')", keys
    if months < 3:
        wk_start = first - timedelta(days=first.weekday())
        wk_end = today - timedelta(days=today.weekday())
        keys = []
        d = wk_start
        while d <= wk_end:
            keys.append(d.strftime("%Y-%m-%d"))
            d += timedelta(days=7)
        return (
            1,
            None,
            "week",
            "date(at, 'unixepoch', 'localtime', '-6 days', 'weekday 1')",
            keys,
        )
    keys = []
    y, m = first.year, first.month
    while (y, m) <= (today.year, today.month):
        keys.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            y += 1
            m = 1
    return 1, None, "month", "strftime('%Y-%m', at, 'unixepoch', 'localtime')", keys


def query(rng="7", db_path=None, now=None):
    """只读聚合当前库里的统计数据，不触发扫描。"""
    if rng not in ("today", "7", "30", "all"):
        rng = "7"
    now_local = datetime.fromtimestamp(now).astimezone() if now is not None else datetime.now().astimezone()
    conn = _connect(db_path)
    try:
        min_row = conn.execute("SELECT MIN(at) FROM events WHERE at > 0").fetchone()
        min_at = min_row[0] if min_row and min_row[0] else 0
        since_date = datetime.fromtimestamp(min_at).astimezone().date() if min_at else None
        since = since_date.strftime("%Y-%m-%d") if since_date else ""

        start_ts, end_ts, unit, bucket_sql, keys = _bucket_plan(rng, now_local, since_date)
        if end_ts is None:
            where = "at >= ?"
            args = (start_ts,)
        else:
            where = "at >= ? AND at < ?"
            args = (start_ts, end_ts)

        tool_ids = _tools()
        grand = _blank_total()
        by_tool = {k: _blank_total() for k in tool_ids}
        by_model = {k: {} for k in tool_ids}

        for tool, model, fresh, write, cached, out, n in conn.execute(
            f"SELECT tool, model, SUM(fresh), SUM(write), SUM(cached), SUM(out), COUNT(*) "
            f"FROM events WHERE {where} GROUP BY tool, model",
            args,
        ):
            if tool not in by_tool:
                tool_ids.append(tool)
                by_tool[tool] = _blank_total()
                by_model[tool] = {}
            fresh, write, cached, out, n = int(fresh or 0), int(write or 0), int(cached or 0), int(out or 0), int(n or 0)
            _add_total(grand, fresh, write, cached, out, n)
            _add_total(by_tool[tool], fresh, write, cached, out, n)
            mname = model or "未知模型"
            m_tot = by_model[tool].setdefault(mname, _blank_total())
            _add_total(m_tot, fresh, write, cached, out, n)

        bucket_map = {k: {"at": k, **{t: 0 for t in tool_ids}} for k in keys}
        if keys:
            for bkey, tool, tot in conn.execute(
                f"SELECT {bucket_sql} AS bk, tool, SUM(fresh + write + cached + out) "
                f"FROM events WHERE {where} GROUP BY bk, tool",
                args,
            ):
                if bkey in bucket_map and tool in bucket_map[bkey]:
                    bucket_map[bkey][tool] += int(tot or 0)
    finally:
        conn.close()

    tools_out = []
    for k in tool_ids:
        mlist = sorted(
            [{"name": name, "total": tot} for name, tot in by_model[k].items()],
            key=lambda x: _sum_total(x["total"]),
            reverse=True,
        )
        if len(mlist) > 8:
            other = _blank_total()
            for item in mlist[8:]:
                t = item["total"]
                _add_total(other, t["fresh"], t["write"], t["cached"], t["out"], t["n"])
            mlist = mlist[:8] + [{"name": "其他", "total": other}]
        tools_out.append({"kind": k, "total": by_tool[k], "models": mlist})
    tools_out.sort(key=lambda x: _sum_total(x["total"]), reverse=True)

    with _lock:
        scan_info = {"busy": _busy, "done": _done, "total": _total}
        failed = list(_failed)

    return {
        "scan": scan_info,
        "failed": failed,
        "since": since,
        "unit": unit,
        "total": grand,
        "tools": tools_out,
        "buckets": [bucket_map[k] for k in keys],
    }


def summary(rng="7", trigger=True):
    """接口入口：需要时启动后台增量扫描，立即返回当前库里的聚合结果。"""
    if trigger:
        start_scan()
    return query(rng)


if __name__ == "__main__":
    cfg = json.loads(sys.argv[1])
    if "AGENTS_FILE" in cfg:
        agents.FILE = Path(cfg.pop("AGENTS_FILE"))
    if "AGENTS_HOME" in cfg:
        agents.HOME = Path(cfg.pop("AGENTS_HOME"))
    globals().update({k: Path(v) for k, v in cfg.items()})
    said = [0.0]

    def tell(*now):
        # 服务停了，这里写不进去就会报错退出，不会留下没人管的进程
        if now[0] == now[1] or time.time() - said[0] > 0.3:
            said[0] = time.time()
            print(json.dumps(now), flush=True)
    scan_sync(tell=tell)
