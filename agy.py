"""agy（反重力 CLI）对话适配：只读它的索引和 JSON 记录，不碰它的数据库内容。"""
import json, os, re, sqlite3, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse

import osapi

WIN = sys.platform == "win32"

HOME = Path.home()
ROOT = HOME / ".gemini/antigravity-cli"
LOG = ".system_generated/logs/transcript_full.jsonl"
TOOLS = {"run_command": "运行命令", "read_file": "读取", "edit_file": "修改", "write_file": "写入", "search_web": "搜索网页",
         "manage_task": "管理后台任务", "update_steps": "更新计划", "invoke_subagent": "子任务", "schedule": "定时等待", "ask_question": "提问"}
_index = {}
_typed = {"mtime": None, "ids": set(), "texts": set()}


def transcript(sid):
    return ROOT / "brain" / sid / LOG


def index():
    """conversation_id -> 标题等；只取顶层且本机有数据的对话。读失败时沿用上次结果。"""
    global _index
    try:
        if WIN:
            c = sqlite3.connect((ROOT / "conversation_summaries.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        else:
            c = sqlite3.connect(f"file:{ROOT}/conversation_summaries.db?mode=ro", uri=True, timeout=1)
        try:
            c.row_factory = sqlite3.Row
            _index = {r["conversation_id"]: dict(r) for r in c.execute(
                "select conversation_id, title, preview, step_count, last_modified_time, workspace_uris, status,"
                " has_waiting_steps,"
                " (parent_conversation_id<>'' or spawner_conversation_id<>'') as is_child,"
                " coalesce(nullif(parent_conversation_id,''), spawner_conversation_id) as parent from conversation_summaries")}
        finally:
            c.close()
    except sqlite3.Error:
        pass
    return _index


def subagent_counts_cached():
    """{父对话: [它自己派出的子 Agent 编号]}，用最近一次读到的索引。"""
    out = {}
    for sid, r in list(_index.items()):
        if r.get("is_child") and r.get("parent") and r["parent"] != sid:
            out.setdefault(r["parent"], []).append(sid)
    return out


def typed():
    """你亲手输入过的对话；不在其中的是脚本用 -p 派出去的任务。"""
    p = ROOT / "history.jsonl"
    try:
        m = p.stat().st_mtime
        if m != _typed["mtime"]:
            ids, texts = set(), set()
            if WIN:
                with p.open(encoding="utf-8", errors="ignore") as lines:
                    for line in lines:
                        try:
                            d = json.loads(line)
                        except ValueError:
                            continue
                        if d.get("conversationId"):
                            ids.add(d["conversationId"])
                        elif d.get("display"):
                            texts.add(d["display"].strip()[:200])
            else:
                for line in p.open(errors="ignore"):
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("conversationId"):
                        ids.add(d["conversationId"])
                    elif d.get("display"):
                        texts.add(d["display"].strip()[:200])
            _typed.update(mtime=m, ids=ids, texts=texts)
    except OSError:
        pass
    return _typed


def iso(t):
    """2026-12-24 09:36:29.438471+00:00 -> ISO；空时间(0001 年)返回空串。"""
    return "" if not t or str(t).startswith("0001") else str(t).replace(" ", "T").replace("+00:00", "Z")


def workspace(uris):
    try:
        u = (json.loads(uris or "[]") or [""])[0]
    except ValueError:
        return ""
    if WIN and u.startswith("file://"):
        return osapi.win_file_uri_to_path(unquote(urlparse(u).path))
    return unquote(urlparse(u).path) if u.startswith("file://") else u


def user_text(d):
    t = d.get("content") or ""
    m = re.search(r"<USER_REQUEST>\n?(.*?)\n?</USER_REQUEST>", t, re.S)
    return (m[1] if m else re.sub(r"<([A-Z_]+)>.*?</\1>", "", t, flags=re.S)).strip()


def feed(s, d):
    """累积列表摘要，字段与 Claude 的摘要相同。"""
    ts = d.get("created_at") or ""
    s["start"] = s["start"] or ts
    s["ts"] = max(s["ts"], ts)
    if d.get("type") == "USER_INPUT":
        t = user_text(d) or ("[图]" if d.get("media") else "")
        if t:
            import docs
            docs.note(s,t)
            s["turns"] += 1
            s["first"] = s["first"] or t[:600]
            s["prompt"] = t[:600]
            s["search"] = (s["search"] + "\n" + t[:2000].lower())[-40000:]
    elif d.get("type") == "PLANNER_RESPONSE" and (d.get("content") or "").strip():
        s["reply"] = d["content"].strip()[:3000]


def finish(sid, s, info):
    """把索引里的标题、目录、时间补进摘要；空对话返回 None。"""
    s = dict(s)
    first_line = (info.get("preview") or "").strip().split("\n")[0]
    s["title"] = info.get("title") or s["title"] or ("" if s["first"] else first_line[:60])
    cwd = workspace(info.get("workspace_uris"))
    s["cwds"] = [cwd] if cwd else s["cwds"]
    s["ts"] = s["ts"] or iso(info.get("last_modified_time"))
    s["start"] = s["start"] or s["ts"]
    s["first"] = s["first"] or (info.get("preview") or "")[:600]
    if not s["ts"] or not (s["title"] or s["first"]):
        return None
    h = typed()
    s["auto"] = sid not in h["ids"] and s["first"].strip()[:200] not in h["texts"]
    return s


def fields(b):
    """逐个读出 protobuf 的字段：(编号, 值)。"""
    i, n = 0, len(b)

    def number():
        nonlocal i
        r = shift = 0
        while True:
            c = b[i]
            i += 1
            r |= (c & 127) << shift
            if c < 128:
                return r
            shift += 7
    while i < n:
        key = number()
        kind = key & 7
        if kind == 0:
            yield key >> 3, number()
        elif kind == 2:
            size = number()
            yield key >> 3, b[i:i + size]
            i += size
        elif kind in (1, 5):
            i += 8 if kind == 1 else 4
        else:
            return


_context = {}
_models = {}  # 对话 -> 最近一次请求用的完整模型编号，等级写在末尾


def context(sid):
    """最近一次请求的 [已用, 上限]，单位 token；上限是自动压缩的位置。只读。"""
    p = ROOT / "conversations" / f"{sid}.db"
    try:
        stamp = tuple(q.stat().st_mtime_ns if q.exists() else 0 for q in (p, Path(str(p) + "-wal")))
        if _context.get(sid, (0,))[0] == stamp:
            return _context[sid][1]
        if WIN:
            c = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        else:
            c = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=1)
        try:
            rows = c.execute("select data from gen_metadata order by idx desc limit 3").fetchall()
        finally:
            c.close()
        out = [0, 0]
        for (b,) in rows:
            name = model_in(b)
            if name:
                _models[sid] = name
                break
        for (b,) in rows:
            for want in (1, 9, 10):
                b = next((v for k, v in fields(b) if k == want and isinstance(v, bytes)), b"")
            d = {k: v for k, v in fields(b) if isinstance(v, int)}
            if d.get(1) and d.get(4):
                out = [d[1], d[4]]
                break
        _context[sid] = (stamp, out)
        return out
    except (OSError, sqlite3.Error, IndexError, TypeError):
        return _context.get(sid, (0, [0, 0]))[1]


def model_in(b):
    """一次请求的记录里写着用的哪个模型，如 gemini-4-neon-high。"""
    try:
        for want in (3, 28):
            b = next((v for k, v in fields(b) if k == want and isinstance(v, bytes)), b"")
        name = b.decode("ascii")
    except (IndexError, UnicodeDecodeError):
        return ""
    return name if re.fullmatch(r"[a-z0-9][a-z0-9.\-]{2,60}", name) else ""


def model_of(sid):
    context(sid)
    return _models.get(sid, "")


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


_db_usage_cache = {}


def _db_usage(path):
    """若 conversations/<sid>.db 存在 gen_metadata，返回 ({rid: (in,out,cache)}, {step_idx: (rid_or_idx, in,out,cache)})。"""
    try:
        # transcript path 形如 .../brain/<sid>/.system_generated/logs/transcript_full.jsonl
        sid = Path(path).parent.parent.parent.name
        dbp = ROOT / "conversations" / f"{sid}.db"
        if not dbp.is_file():
            return {}, {}
        stamp = tuple(q.stat().st_mtime_ns if q.exists() else 0 for q in (dbp, Path(str(dbp) + "-wal")))
        hit = _db_usage_cache.get(sid)
        if hit and hit[0] == stamp:
            return hit[1]
        if WIN:
            c = sqlite3.connect(dbp.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)
        else:
            c = sqlite3.connect(f"file:{dbp}?mode=ro", uri=True, timeout=1)
        try:
            tables = {r[0] for r in c.execute("select name from sqlite_master where type='table'")}
            if "gen_metadata" not in tables:
                res = ({}, {})
                _db_usage_cache[sid] = (stamp, res)
                return res
            rows = c.execute("select idx, data from gen_metadata order by idx").fetchall()
        finally:
            c.close()
        by_rid, by_step = {}, {}
        for idx, b in rows:
            if not isinstance(b, (bytes, bytearray)):
                continue
            f1 = f2 = b""
            for k, v in fields(b):
                if k == 1 and isinstance(v, bytes):
                    f1 = v
                elif k == 2 and isinstance(v, bytes):
                    f2 = v
            if not f1:
                continue
            f4 = next((v for k, v in fields(f1) if k == 4 and isinstance(v, bytes)), b"")
            if not f4:
                continue
            fresh = out_t = write = cached = 0
            rid = ""
            for k, v in fields(f4):
                if isinstance(v, int):
                    if k == 2:
                        fresh = max(0, v)
                    elif k == 3:
                        out_t = max(0, v)
                    elif k == 4:
                        write = max(0, v)
                    elif k == 5:
                        cached = max(0, v)
                elif k == 7 and isinstance(v, bytes):
                    rid = v.decode("utf-8", "replace")
            if fresh + write + cached + out_t <= 0:
                continue
            tup = (fresh + write, out_t, cached)
            ukey = rid or f"gm:{idx}"
            if rid:
                by_rid[rid] = tup
            if f2:
                for si in _packed_varints(f2):
                    by_step[si] = (ukey, tup)
        res = (by_rid, by_step)
        _db_usage_cache[sid] = (stamp, res)
        return res
    except (OSError, sqlite3.Error, IndexError, TypeError, ValueError):
        return {}, {}


def take(chat, d, at):
    """把一条记录转成网页的内容块。"""
    kind, ts = d.get("type"), d.get("created_at") or ""
    key = (d.get("step_index"), kind, ts, d.get("status"))
    if key in chat.seen:
        return
    chat.seen.add(key)
    steps = chat.blocks[-1] if chat.blocks and chat.blocks[-1]["k"] == "steps" else None
    if steps and kind != "USER_INPUT" and ts > (steps["end"] or ""):  # 记录里只有每步开始的时刻，下一条来了才知道上一步用到什么时候
        chat.rev += 1
        steps["end"], steps["rev"] = ts, chat.rev
    # 正在做的：调用时记下，之后每来一条结果去掉一个
    if kind in ("USER_INPUT", "PLANNER_RESPONSE"):
        chat.open.clear()
        if kind == "USER_INPUT":
            chat.out.clear()
            chat._reset_turn()
        elif isinstance(d.get("output_tokens"), int):
            chat.out[d.get("response_id") or key] = d["output_tokens"]
    elif chat.open:
        chat.open.pop(next(iter(chat.open)))
    if kind == "USER_INPUT":
        images = [[at, i] for i, m in enumerate(d.get("media") or []) if str(m.get("mime_type", "")).startswith("image/")]
        text = user_text(d)
        if text or images:
            si = d.get("step_index")
            at_id = str(si) if si is not None else f"off:{at}"
            chat.add(k="user", text=text, images=images, ts=ts, at=at_id)
    elif kind == "PLANNER_RESPONSE":
        u_src = d.get("usage") if isinstance(d.get("usage"), dict) else d
        inp = max(0, int(u_src.get("input_tokens") or u_src.get("input") or 0)) + max(0, int(u_src.get("cache_creation_input_tokens") or u_src.get("cache_write_input_tokens") or u_src.get("cacheWrite") or 0))
        out_t = max(0, int(u_src.get("output_tokens") or u_src.get("output") or 0))
        cache = max(0, int(u_src.get("cache_read_input_tokens") or u_src.get("cached_input_tokens") or u_src.get("cacheRead") or 0))
        rid = d.get("response_id") or ""
        ukey = rid or key
        if inp + cache == 0 and getattr(chat, "path", None):
            by_rid, by_step = _db_usage(chat.path)
            if rid and rid in by_rid:
                inp, out_t, cache = by_rid[rid]
            elif isinstance(d.get("step_index"), int) and d["step_index"] in by_step:
                ukey, (inp, out_t, cache) = by_step[d["step_index"]]
        if inp + out_t + cache > 0:
            prev = chat.turn_usage.get(ukey, (0, 0, 0))
            chat.turn_usage[ukey] = (max(prev[0], inp), max(prev[1], out_t), max(prev[2], cache))
        text, calls = d.get("content") or "", d.get("tool_calls") or []
        if isinstance(d.get("thinking"), str) and d["thinking"].strip():
            chat.step("think", re.sub(r"\s+", " ", d["thinking"]).strip()[:600], ts)
        if text.strip():
            chat.step("text", text, ts) if calls else chat._add_text(text, ts)
        chat._sync_turn_usage()
        for c in calls:
            a = c.get("args") if isinstance(c.get("args"), dict) else {}
            detail = next((a[k] for k in ("toolSummary", "CommandLine", "AbsolutePath", "TargetFile", "query", "Prompt")
                           if isinstance(a.get(k), str) and a[k]), "")
            if c.get("name") == "ask_question":
                chat.asked = [q.get("question", "") for q in a.get("questions") or [] if isinstance(q, dict)]
                detail = " / ".join(chat.asked)
            chat.step("tool", TOOLS.get(c.get("name"), c.get("name") or ""), ts, detail.replace(str(HOME), "~")[:300])
            if c.get("name") not in ("finish", "ask_question"):
                chat.open[len(chat.open)] = [TOOLS.get(c.get("name"), c.get("name") or ""), detail.replace(str(HOME), "~")[:300], ts]
    elif kind == "GENERIC" and getattr(chat, "asked", None):
        answers = re.findall(r"^A(\d+): (.*)$", d.get("content") or "", re.M)
        lines = [f"{chat.asked[int(n) - 1]}\n→ {'（跳过）' if a == 'User Skipped' else a}" for n, a in answers if 0 < int(n) <= len(chat.asked)]
        if lines:
            chat._reset_turn()
            chat.add(k="user", text="\n".join(lines), images=[], ts=ts)
        chat.asked = None
    elif kind == "CHECKPOINT":
        chat.add(k="note", text="前面的内容已压缩，对话从这里继续")
    chat.last = ts or chat.last


def image(brain, sid, d, n):
    """图片只允许取自该对话自己的文件夹。"""
    m = d["media"][n]
    rel = Path(m["uri"]).relative_to(ROOT / "brain" / sid)
    base = Path(brain).resolve()
    p = (base / rel).resolve()
    p.relative_to(base)
    return m["mime_type"], p.read_bytes()


def _check_proc(r, allow_empty=True):
    rc = r.returncode if isinstance(r.returncode, int) else 0
    err = r.stderr.strip() if isinstance(r.stderr, str) else ""
    if rc == 0 or (allow_empty and rc == 1 and not err):
        return
    raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")


def running(strict=False, *, sid=None, cached=False):
    """agy 运行时会占住 presence/<编号>.lock，据此找到进程和终端。"""
    if not ROOT.exists():
        return {}
    if WIN:
        pdir = ROOT / "presence"
        if not pdir.is_dir():
            return {}
        try:
            held = osapi.lock_holders(pdir, strict, sid, cached)
            out = {}
            for lp, hpids in held.items():
                if not hpids:
                    continue
                sid = Path(lp).stem
                i = _index.get(sid) or {}
                st = "waiting" if i.get("has_waiting_steps") else "busy" if "RUNNING" in (i.get("status") or "") else "idle"
                out[sid] = {"tty": "??", "status": st, "name": "", "pid": int(hpids[0])}
            return out
        except OSError:
            if strict:
                raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")
            return {}
    try:
        r = subprocess.run(["/usr/sbin/lsof", "-w", "-c", "agy", "-a", "-d", "0-9999", "-Fpn"],
                           capture_output=True, text=True, timeout=10)
        if strict:
            _check_proc(r, allow_empty=True)
        out = r.stdout
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        if strict:
            raise
        return {}
    pids, pid = {}, ""
    for line in out.splitlines():
        if line[:1] == "p":
            pid = line[1:]
        else:
            m = re.search(r"/antigravity-cli/(?:presence/([0-9a-f-]{36})\.lock|conversations/([0-9a-f-]{36})\.db)", line)
            if m and (m[1] or m[2] not in pids):
                pids[m[1] or m[2]] = pid
    if not pids:
        return {}
    try:
        pr = subprocess.run(["ps", "-o", "pid=,tty=", "-p", ",".join(set(pids.values()))], capture_output=True, text=True, timeout=10)
        if strict:
            _check_proc(pr, allow_empty=True)
        ps = pr.stdout
    except (OSError, subprocess.TimeoutExpired, RuntimeError):
        if strict:
            raise
        return {}
    ttys = dict(x.split()[:2] for x in ps.splitlines() if len(x.split()) >= 2)
    out = {}
    for sid, p in pids.items():
        if p in ttys:
            i = _index.get(sid) or {}
            st = "waiting" if i.get("has_waiting_steps") else "busy" if "RUNNING" in (i.get("status") or "") else "idle"
            out[sid] = {"tty": ttys[p], "status": st, "name": "", "pid": int(p)}
    return out


def model():
    """agy 自己记着的模型，新对话会接着用。"""
    try:
        if WIN:
            return str(json.loads((ROOT / "settings.json").read_text(encoding="utf-8")).get("model") or "")
        return str(json.loads((ROOT / "settings.json").read_text()).get("model") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def args(sid, skip, text="", model="", look=False, extra_dir=""):
    """标准启动参数；换命令、加代理由 agents.argv 按设置处理。look：侧聊，只看不改；是路径时为主对话的记录，所在文件夹要先放行。"""
    return ["agy", *(["--mode", "plan", *(["--add-dir", os.path.dirname(look)] if isinstance(look, str) else [])] if look else ["--dangerously-skip-permissions"] if skip else []), *(["--add-dir", extra_dir] if extra_dir else []), *(["--model", model] if model else []),
            *(["--resume", sid] if sid else []), *(["--prompt-interactive=" + text] if text else [])]


def opened_by(pid):
    """这个 agy 进程正开着哪个对话。"""
    if WIN:
        pdir = ROOT / "presence"
        if not pdir.is_dir():
            return ""
        try:
            pids = set(pid) if isinstance(pid, list) else {int(pid)}
            paths = [p for p, ids in osapi.lock_holders(pdir, cached=True).items() if pids.intersection(ids)]
            if len(paths) == 1 and pids.intersection(osapi.holders(paths)[paths[0]]):
                return Path(paths[0]).stem
        except (OSError, ValueError):
            pass
        return ""
    try:
        out = subprocess.run(["/usr/sbin/lsof", "-w", "-a", "-p", str(pid), "-d", "0-9999", "-Fn"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    hit = re.search(r"/antigravity-cli/presence/([0-9a-f-]{36})\.lock", out)  # 只认登记文件：刚启动时它会顺手打开别的旧对话
    return hit[1] if hit else ""


DOING = {"Generating": "正在组织回答", "Running command": "正在运行命令", "Searching web": "正在搜网页", "Searching": "正在搜索", "Reading": "正在读文件", "Editing": "正在改文件",
         "Writing": "正在写文件", "Thinking": "正在思考", "Signing in": "正在登录", "Loading": "正在载入", "Waiting": "正在等待", "Exploring": "正在查找", "Working": "正在处理"}


_RULE_RE = re.compile(r"^\s*[─━═\-]{20,}\s*$")
_BG_TASK_RE = re.compile(r"^\s*[●•◉○\u2800-\u28ff]\s*(?:\[(\d{2}:\d{2}:\d{2})\]\s*)?(.+?)\s+running\s*$", re.I)


def _clock_to_iso(hms):
    now = datetime.now().astimezone()
    if not hms:
        return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        hh, mm, ss = (int(x) for x in hms.split(":"))
        dt = now.replace(hour=hh, minute=mm, second=ss, microsecond=0)
        if dt.timestamp() > now.timestamp() + 60:
            dt = datetime.fromtimestamp(dt.timestamp() - 86400, tz=now.tzinfo)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def bg_tasks(seen):
    """识别 agy 终端底部输入框下方正在跑的后台任务行：● [22:36:21] cmd...  running。"""
    if not seen:
        return []
    lines = [l for l in seen.rstrip().splitlines() if l.strip()]
    if not lines:
        return []
    # 优先只看最后一条输入框底部分隔线下面的区域，避免误判历史输出
    rules = [i for i, l in enumerate(lines) if _RULE_RE.match(l)]
    tail = lines[rules[-1] + 1:] if rules else lines[-8:]
    if len(tail) > 12:
        tail = tail[-12:]
    out = []
    for line in tail:
        m = _BG_TASK_RE.match(line)
        if not m:
            continue
        hms, label = m.group(1), m.group(2).strip()
        if label:
            out.append([label[:48], _clock_to_iso(hms)])
    return out


_IDLE_PROMPT = re.compile(r"(?:\?\s*for shortcuts|Auto mode:|shift\+tab to cycle|Type a message)", re.I)
_BUSY_HINT = re.compile(r"\besc\s+to\s+(?:cancel|interrupt)\b", re.I)


def activity(seen):
    """终端底部状态区带转动小点的那一行：正在做的动作，或者正在想的那句话。"""
    lines = [ln for ln in (seen or "").splitlines() if ln.strip()]
    tail = lines[-10:]
    has_busy_hint = any(_BUSY_HINT.search(ln) for ln in tail[-4:])
    if not has_busy_hint and any(_IDLE_PROMPT.search(ln) for ln in tail[-4:]):
        return ""
    for line in reversed(tail):
        if "\u2800" <= line.lstrip()[:1] <= "\u28ff":
            t = re.sub(r"\s*(\d+h\s*)?(\d+m\s*)?(\d+(\.\d+)?s)?\s*$", "", line.strip()[1:].strip())
            t = re.sub(r"\s*(\.+|…)$", "", t)
            hit = next((v for k, v in DOING.items() if t == k or t.startswith(k + " ") and len(t) < 30), None)
            return hit or ("正在想：" + t if len(t) > 3 else "")
    return ""


def at_idle_prompt(seen):
    """终端底部已回到空闲输入提示符且无取消/中断提示。"""
    lines = [ln for ln in (seen or "").splitlines() if ln.strip()]
    tail = lines[-6:]
    if not tail or any(_BUSY_HINT.search(ln) for ln in tail):
        return False
    return any(_IDLE_PROMPT.search(ln) for ln in tail) and not activity(seen)


def status(sid):
    i = index().get(sid) or {}
    return "waiting" if i.get("has_waiting_steps") else "busy" if "RUNNING" in (i.get("status") or "") else "idle"


def turns(sid):
    i = index().get(sid) or {}
    return int(i.get("step_count") or 0)


def files(sid):
    """一个对话的全部文件：(原位置, 在废纸篓里的名字)。"""
    c = ROOT / "conversations"
    pairs = [(c / f"{sid}.db{x}", f"{sid}.db{x}") for x in ("-wal", "-shm", "")]
    return pairs + [(ROOT / "brain" / sid, "brain"), (ROOT / "annotations" / f"{sid}.pbtxt", f"{sid}.pbtxt")]
