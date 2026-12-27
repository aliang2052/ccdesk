"""全量对话全文搜索：并行扫 Claude（含套壳）jsonl、Codex SQLite、agy jsonl、pi jsonl 和 dsh 明文镜像，逐行流式读，支持新搜索打断旧搜索。"""
import json, os, re, sqlite3, sys, threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import agents
import agy
import codex
import dsh
import pi

WIN = sys.platform == "win32"
HOME = Path.home()
PROJECTS = HOME / ".claude/projects"
CLAUDE_KEEP = (b'{"type":"user"', b'{"type":"assistant"', b'{"type":"attachment"')
DEFAULT_WHO = ""
_MAX_WHO = 256
_seq = 0
_gens = OrderedDict()
_gen_lock = threading.Lock()


def _norm_who(who):
    return who[:64] if isinstance(who, str) and who else DEFAULT_WHO


def cancel(who=DEFAULT_WHO):
    """推进指定页面的搜索序号，只打断同一个 who 的旧搜索。"""
    global _seq
    key = _norm_who(who)
    with _gen_lock:
        _seq += 1
        _gens[key] = _seq
        _gens.move_to_end(key)
        while len(_gens) > _MAX_WHO:
            _gens.popitem(last=False)
        return _seq


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _human_text(d):
    """与 server.human_text 保持一致：只取人说的话，排除工具结果、系统注入和压缩摘要。"""
    if d.get("isMeta") or d.get("isCompactSummary"):
        return ""
    origin = d.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return ""
    t = _text_of((d.get("message") or {}).get("content"))
    t = re.sub(r"<system-reminder>.*?</system-reminder>", "", t, flags=re.S)
    t = re.sub(r"</?pasted_content[^>]*>", "", t).strip()
    if t.startswith("<") or t.startswith("[Request interrupted"):
        return ""
    return t


def _queued(d):
    a = d.get("attachment") or {}
    if a.get("type") != "queued_command" or a.get("commandMode") not in (None, "prompt"):
        return None
    return {"type": "user", "uuid": a.get("source_uuid"), "origin": a.get("origin"),
            "timestamp": d.get("timestamp") or a.get("timestamp"), "message": {"content": a.get("prompt")}}


def _compile_words(words):
    """把查询词编译成 JSON 转义后的字节模式，按长度倒序排列以尽早拒绝不匹配的行。"""
    raw_checks = []   # 不含大小写字母的词：直接扫原始字节，省去整行 lower()
    low_checks = []   # 含 ASCII 字母的词：在 line.lower() 上匹配
    seen = set()
    for w in sorted(words, key=len, reverse=True):
        lw = w.lower()
        if lw in seen:
            continue
        seen.add(lw)
        # 含非 ASCII 大小写字母（如重音字母）时不做字节预筛，留给解析后精确匹配
        if any(ord(c) >= 128 and c.lower() != c.upper() for c in w):
            continue
        esc = json.dumps(lw, ensure_ascii=False)[1:-1]
        esc_b = esc.encode("utf-8")
        esc_a = json.dumps(lw, ensure_ascii=True)[1:-1].lower().encode("ascii")
        # Go 序列化 json 会把 < > & 转成 \u003c 等
        go_esc = esc.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        go_b = go_esc.encode("utf-8") if go_esc != esc else None
        if lw == w.upper() and go_b is None:
            raw_checks.append((esc_b, esc_a))
        else:
            low_checks.append((esc_b, esc_a, go_b))
    return raw_checks, low_checks


def _line_may_match(line, raw_checks, low_checks):
    low_line = None
    for esc_b, esc_a in raw_checks:
        if esc_b not in line:
            if esc_a == esc_b or b"\\u" not in line:
                return False
            if low_line is None:
                low_line = line.lower()
            if esc_a not in low_line:
                return False
    if low_checks:
        if low_line is None:
            low_line = line.lower()
        for esc_b, esc_a, go_b in low_checks:
            if esc_b not in low_line:
                if go_b is not None and go_b in low_line:
                    continue
                if esc_a == esc_b or b"\\u" not in low_line or esc_a not in low_line:
                    return False
    return True


def snippet(text, lows):
    """取首个命中词前后约 60 字，保留原文大小写并去掉换行。"""
    clean = re.sub(r"\s+", " ", text).strip()
    low = clean.lower()
    pos = len(clean)
    hit_len = 0
    for w in lows:
        p = low.find(w)
        if 0 <= p < pos or (p == pos and len(w) > hit_len):
            pos, hit_len = p, len(w)
    if pos >= len(clean):
        return clean[:120]
    start = max(0, pos - 60)
    end = min(len(clean), pos + hit_len + 60)
    return ("…" if start > 0 else "") + clean[start:end] + ("…" if end < len(clean) else "")


def _record(hits, sid, txt, lows):
    low_txt = txt.lower()
    if all(w in low_txt for w in lows):
        cur = hits.get(sid)
        if cur is None:
            hits[sid] = {"n": 1, "text": snippet(txt, lows)}
        else:
            cur["n"] += 1


def _search_claude(files, raw_checks, low_checks, lows, cancelled):
    hits = {}
    failed = False
    if files is None:
        files = []
        for aid, root in agents.claude_roots():
            proj = PROJECTS if aid == "claude" else (root / "projects")
            try:
                if not proj.exists():
                    continue
                os.listdir(proj)
                files.extend((p.stem, str(p)) for p in proj.glob("*/*.jsonl"))
            except OSError:
                failed = True
    for sid, path in files:
        if cancelled():
            return hits, failed
        try:
            with open(path, "rb") as f:
                for idx, line in enumerate(f):
                    if idx and idx % 2000 == 0 and cancelled():
                        return hits, failed
                    if line.startswith(b'{"type":"') and not line.startswith(CLAUDE_KEEP):
                        continue
                    if b'"isSidechain":true' in line[:600]:
                        continue
                    # 工具结果行通常很长且不含正文 text 块，先排除免得白做 lower/json.loads
                    if b'"tool_result"' in line and b'"text"' not in line:
                        continue
                    if not _line_may_match(line, raw_checks, low_checks):
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("type") == "attachment":
                        d = _queued(d) or {}
                    kind = d.get("type")
                    if kind not in ("user", "assistant") or d.get("isSidechain"):
                        continue
                    if kind == "user":
                        txt = _human_text(d)
                    else:
                        txt = _text_of((d.get("message") or {}).get("content")).strip()
                    if txt:
                        _record(hits, sid, txt, lows)
        except FileNotFoundError:
            continue
        except OSError:
            failed = True
    return hits, failed


def _search_agy(files, raw_checks, low_checks, lows, cancelled):
    hits = {}
    failed = False
    db_path = agy.ROOT / "conversation_summaries.db"
    if files is None:
        try:
            if not (agy.ROOT / "conversations").exists() and not db_path.exists():
                return hits, False
            alive = {p.stem for p in (agy.ROOT / "conversations").glob("*.db")}
            info = {}
            if db_path.exists():
                if WIN:
                    c = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
                else:
                    c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1)
                try:
                    c.row_factory = sqlite3.Row
                    info = {r["conversation_id"]: dict(r) for r in c.execute(
                        "select conversation_id, (parent_conversation_id<>'' or spawner_conversation_id<>'') as is_child from conversation_summaries")}
                finally:
                    c.close()
            files = [(sid, str(agy.transcript(sid))) for sid in alive if not (info.get(sid) or {}).get("is_child")]
        except (OSError, sqlite3.Error):
            return hits, True
    elif not files and db_path.exists():
        # 索引库存在但列表为空时核对一次，以免索引库损坏被静默吞掉
        try:
            if WIN:
                c = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
            else:
                c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1)
            try:
                c.execute("select 1 from conversation_summaries limit 1").fetchone()
            finally:
                c.close()
        except sqlite3.Error:
            failed = True
    for sid, path in files:
        if cancelled():
            return hits, failed
        try:
            with open(path, "rb") as f:
                for idx, line in enumerate(f):
                    if idx and idx % 2000 == 0 and cancelled():
                        return hits, failed
                    if b'"USER_INPUT"' not in line and b'"PLANNER_RESPONSE"' not in line:
                        continue
                    if not _line_may_match(line, raw_checks, low_checks):
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    kind = d.get("type")
                    if kind == "USER_INPUT":
                        txt = agy.user_text(d)
                    elif kind == "PLANNER_RESPONSE":
                        txt = (d.get("content") or "").strip()
                    else:
                        continue
                    if txt:
                        _record(hits, sid, txt, lows)
        except FileNotFoundError:
            continue  # 有的 agy 对话没有文字记录文件
        except OSError:
            failed = True
    return hits, failed


def _like_pattern(w):
    esc = json.dumps(w, ensure_ascii=False)[1:-1]
    return "%" + esc.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _search_codex(codex_ids, words, lows, cancelled):
    hits = {}
    has_db = bool(list(codex.ROOT.glob("state_*.sqlite")) or list(codex.ROOT.glob("thread_history_*.sqlite")))
    if codex_ids is None:
        if not has_db:
            return hits, False
        try:
            codex_ids = {r[0] for r in codex.query("state", f"select id from threads where {codex.LIVE}")}
        except (sqlite3.Error, OSError):
            return hits, True
    if not codex_ids:
        if has_db:
            try:
                codex.query("state", "select 1 from threads limit 1")
            except (sqlite3.Error, OSError):
                return hits, True
        return hits, False
    if cancelled():
        return hits, False
    # 只在可被 SQLite LIKE（ASCII 大小写无关）覆盖的词上加 SQL 过滤，避免漏掉非 ASCII 大小写变体
    sql_words = [w for w in words if not any(ord(c) >= 128 and c.lower() != c.upper() for c in w)]
    conds = ["item_type in ('userMessage', 'agentMessage')"]
    args = []
    for w in sql_words:
        conds.append("item_json like ? escape '\\'")
        args.append(_like_pattern(w))
    sql = "select thread_id, item_type, item_json from thread_items where " + " and ".join(conds)
    try:
        rows = codex.query("thread_history", sql, tuple(args))
    except (sqlite3.Error, OSError):
        return hits, True
    for tid, kind, raw in rows:
        if cancelled():
            return hits, False
        if tid not in codex_ids:
            continue
        try:
            d = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if kind == "userMessage":
            txt = codex.user_text(d.get("content"))
        elif kind == "agentMessage":
            txt = codex.reply_text(d.get("text"))
        else:
            continue
        if txt:
            _record(hits, tid, txt, lows)
    return hits, False


def _search_pi(files, raw_checks, low_checks, lows, cancelled):
    hits = {}
    failed = False
    if files is None:
        base = pi.ROOT / "sessions"
        try:
            if not base.exists():
                return hits, False
            os.listdir(base)
            files = [(sid, str(p)) for sid, p in pi.session_files()]
        except OSError:
            return hits, True
    for sid, path in files:
        if cancelled():
            return hits, failed
        try:
            with open(path, "rb") as f:
                for idx, line in enumerate(f):
                    if idx and idx % 2000 == 0 and cancelled():
                        return hits, failed
                    if b'"message"' not in line[:200] or not _line_may_match(line, raw_checks, low_checks):
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("type") != "message":
                        continue
                    msg = d.get("message") or {}
                    role = msg.get("role")
                    if role == "user":
                        txt = pi._text_of(msg.get("content")).strip()
                    elif role == "assistant" and msg.get("stopReason") != "error":
                        txt = pi._text_of(msg.get("content")).strip()
                    else:
                        continue
                    if txt:
                        _record(hits, sid, txt, lows)
        except FileNotFoundError:
            continue
        except OSError:
            failed = True
    return hits, failed


def _search_dsh(files, raw_checks, low_checks, lows, cancelled):
    hits = {}
    failed = False
    if files is None:
        try:
            files = [(sid, str(p)) for sid, p in dsh.session_files()]
        except OSError:
            return hits, True
    for sid, path in files:
        if cancelled():
            return hits, failed
        try:
            with open(path, "rb") as f:
                for idx, line in enumerate(f):
                    if idx and idx % 2000 == 0 and cancelled():
                        return hits, failed
                    if b'"user/message"' not in line[:120] and b'"assistant/message"' not in line[:120]:
                        continue
                    if not _line_may_match(line, raw_checks, low_checks):
                        continue
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    kind = d.get("type")
                    data = d.get("data")
                    if not isinstance(data, dict):
                        continue
                    if kind == "user/message":
                        src = data.get("source")
                        if not isinstance(src, dict) or src.get("kind") != "user":
                            continue
                        txt = dsh._text_of(data.get("content")).strip()
                    elif kind == "assistant/message":
                        msg = data.get("message")
                        txt = dsh._text_of(msg.get("content")).strip() if isinstance(msg, dict) else ""
                    else:
                        continue
                    if txt:
                        _record(hits, sid, txt, lows)
        except FileNotFoundError:
            continue
        except OSError:
            failed = True
    return hits, failed


def search(query, claude_files=None, agy_files=None, codex_ids=None, pi_files=None, dsh_files=None, who=DEFAULT_WHO):
    """并行搜索全部来源；返回 {"hits": {编号: {"n": 条数, "text": 摘录}}, "partial": [失败来源]}。"""
    key = _norm_who(who)
    my = cancel(key)
    words = [w for w in (query or "").split() if w]
    if not words:
        return {"hits": {}, "partial": []}
    lows = [w.lower() for w in words]
    raw_checks, low_checks = _compile_words(words)

    def cancelled():
        with _gen_lock:
            cur = _gens.get(key)
            return cur is not None and cur != my

    with ThreadPoolExecutor(max_workers=5) as ex:
        f_claude = ex.submit(_search_claude, claude_files, raw_checks, low_checks, lows, cancelled)
        f_codex = ex.submit(_search_codex, codex_ids, words, lows, cancelled)
        f_agy = ex.submit(_search_agy, agy_files, raw_checks, low_checks, lows, cancelled)
        f_pi = ex.submit(_search_pi, pi_files, raw_checks, low_checks, lows, cancelled)
        f_dsh = ex.submit(_search_dsh, dsh_files, raw_checks, low_checks, lows, cancelled)
        results = [
            ("claude", f_claude.result()),
            ("codex", f_codex.result()),
            ("agy", f_agy.result()),
            ("pi", f_pi.result()),
            ("dsh", f_dsh.result()),
        ]

    if cancelled():
        return {"hits": {}, "partial": [], "cancelled": True}
    hits = {}
    partial = []
    for name, (part_hits, failed) in results:
        hits.update(part_hits)
        if failed:
            partial.append(name)
    return {"hits": hits, "partial": partial}
