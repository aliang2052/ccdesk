"""子任务汇总：识别各家对话派出的外部 CLI 任务与自带子 Agent，统一输出小窗进展。"""
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path

import agents
import agy
import codex
import dsh
import osapi
import pi

WIN = sys.platform == "win32"

FILE = Path(__file__).resolve().parent / "tasks.json"
UUID_RE = re.compile(r"\A[0-9a-f-]{36}\Z")
SUBAGENT_ID_RE = re.compile(r"\A([0-9a-f-]{36})\.agent-([0-9a-f]{8,40})\Z")
AGENT_FILE_RE = re.compile(r"\Aagent-([0-9a-f]{8,40})\.jsonl\Z")
# 严格只取这几个写着“是哪个对话派出来的”的环境变量，绝不读取、保留或输出任何其他环境变量
ENV_SID_RE = re.compile(r"(?<![A-Za-z0-9_])(?:CLAUDE_CODE_SESSION_ID|CODEX_THREAD_ID|ANTIGRAVITY_CONVERSATION_ID|DSH_SESSION_ID)=(?:session-)?([0-9a-f-]{36})(?![0-9a-f-])")
TOOL_USE_ID_RE = re.compile(rb'"tool_use_id"\s*:\s*"([^"\\]+)"')

BASH_AGY_RE = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?agyp?(?:\s|=|$)")
BASH_CODEX_RE = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?codex(?:\s+(?:--?\S+|\"[^\"]*\"|'[^']*'))*\s+exec(?:\s|$)")
BASH_PI_RE = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?pi(?:\s+--?\S+)*\s+-p(?:\s|=|$)")
BASH_DSH_RE = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?dsh(?:\s+--?\S+)*\s+(?:headless|--profile(?:=|\s+)headless)(?:\s|$)")
BASH_CLAUDE_RE = re.compile(r"(?:^|[\s;&|(])(?:\S*/)?claude(?:\s+--?\S+)*\s+-p(?:\s|=|$)")

MAX_TASKS = 60
HISTORY_WINDOW = 180
PREFIX_LEN = 24
MIN_PREFIX_LEN = 4
CHAT_CACHE_MAX = 80

_file_lock = threading.Lock()
_file_cache = {"stamp": None, "data": {}}
_env_lock = threading.Lock()
_env_cache = {}  # (pid, lstart) -> parent_sid or None（仅存这一个 36 位编号）
_web_lock = threading.Lock()
_web_ids = set()
_bash_lock = threading.Lock()
_bash_cache = {}      # path -> (size, ino, [(ts_epoch, kinds_set, cmd_c1, cmd_c2)])
_tool_res_cache = {}  # path -> (size, ino, set_of_tool_use_ids)
_chat_lock = threading.Lock()
_chat_cache = OrderedDict()  # task_id -> {"key": stamp, "chat": obj}
_mem_lock = threading.Lock()
_mem_children = {}  # parent_sid -> {child_id: {"sub": bool, "run": bool, "kind": str}}
_hist_parent = {}   # child_sid -> parent_sid
_bare_lock = threading.Lock()
_bare = {}  # 编号 -> 不留对话记录的一次性任务，见 scan_bare
_bare_at = 0.0
BARE_TTL = 3
BARE_KEEP = 200
_provider = None


def set_provider(fn):
    global _provider
    _provider = fn


def reset_caches():
    """测试用：清空内存缓存。"""
    with _file_lock:
        _file_cache.update(stamp=None, data={})
    with _env_lock:
        _env_cache.clear()
    with _web_lock:
        _web_ids.clear()
    with _bash_lock:
        _bash_cache.clear()
        _tool_res_cache.clear()
    with _chat_lock:
        _chat_cache.clear()
    with _mem_lock:
        _mem_children.clear()
        _hist_parent.clear()
    global _bare_at
    with _bare_lock:
        _bare.clear()
        _bare_at = 0.0


def is_subagent_id(sid):
    return isinstance(sid, str) and bool(SUBAGENT_ID_RE.fullmatch(sid))


def parse_subagent_id(sid):
    """合法返回 (parent_sid, hex_id)，否则返回 None。"""
    if not isinstance(sid, str):
        return None
    m = SUBAGENT_ID_RE.fullmatch(sid)
    return (m[1], m[2]) if m else None


def mark_web(sid):
    """登记网页自己启动的对话编号，一律不算子任务。"""
    if isinstance(sid, str) and sid:
        with _web_lock:
            _web_ids.add(sid)


def is_web(sid):
    with _web_lock:
        return sid in _web_ids


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _iso_from_ts(ts):
    if not ts or ts <= 0:
        return ""
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_iso(s):
    if not s or not isinstance(s, str):
        return 0.0
    try:
        t = s.strip()
        if t.endswith("Z"):
            t = t[:-1] + "+00:00"
        return datetime.fromisoformat(t).timestamp()
    except ValueError:
        return 0.0


def _flat(text, limit=120):
    t = re.sub(r"```[\s\S]*?(?:```|$)", " ", text or "").strip() or (text or "")
    t = re.sub(r"\s+", " ", t).strip()
    return t[:limit]


def _compact(text):
    return re.sub(r"\s+", "", text or "")


def _file_stamp(p):
    try:
        st = Path(p).stat()
        return (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(p), None, None)


def load():
    """读取 tasks.json；文件不存在或损坏时当空的，绝不抛出异常。"""
    p = Path(FILE)
    stamp = _file_stamp(p)
    with _file_lock:
        if _file_cache["stamp"] == stamp:
            return {k: dict(v) for k, v in _file_cache["data"].items()}
        data = {}
        if stamp[1] is not None:
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if (isinstance(k, str) and UUID_RE.fullmatch(k) and isinstance(v, dict)
                                and isinstance(v.get("parent"), str) and UUID_RE.fullmatch(v["parent"])
                                and v["parent"] != k):
                            data[k] = {
                                "parent": v["parent"],
                                "kind": str(v.get("kind") or ""),
                                "at": str(v.get("at") or ""),
                            }
            except (OSError, ValueError, TypeError):
                data = {}
        _file_cache.update(stamp=stamp, data=data)
        return {k: dict(v) for k, v in data.items()}


def save_links(updates):
    """原子写入 tasks.json（权限 0600），合并新增关系。"""
    if not updates:
        return
    p = Path(FILE)
    with _file_lock:
        current = {}
        if p.exists():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if (isinstance(k, str) and UUID_RE.fullmatch(k) and isinstance(v, dict)
                                and isinstance(v.get("parent"), str) and UUID_RE.fullmatch(v["parent"])
                                and v["parent"] != k):
                            current[k] = {
                                "parent": v["parent"],
                                "kind": str(v.get("kind") or ""),
                                "at": str(v.get("at") or ""),
                            }
            except (OSError, ValueError, TypeError):
                current = {}
        changed = False
        for cid, info in updates.items():
            if not (isinstance(cid, str) and UUID_RE.fullmatch(cid)):
                continue
            parent = info.get("parent")
            if not (isinstance(parent, str) and UUID_RE.fullmatch(parent)) or parent == cid:
                continue
            entry = {
                "parent": parent,
                "kind": str(info.get("kind") or ""),
                "at": str(info.get("at") or _now_iso()),
            }
            old = current.get(cid)
            if not old or old.get("parent") != entry["parent"] or (entry["kind"] and old.get("kind") != entry["kind"]):
                current[cid] = entry
                changed = True
        if not changed:
            return
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(current, f, ensure_ascii=False)
            if WIN:
                osapi.replace_retry(tmp, p)
            else:
                os.replace(tmp, p)
        except BaseException:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
        _file_cache.update(stamp=_file_stamp(p), data=current)


def _ps_lstarts(pids):
    """查询进程启动时间（不含环境变量），返回 {pid: lstart_str}。"""
    if not pids:
        return {}
    csv = ",".join(str(p) for p in sorted(set(pids)))
    try:
        r = subprocess.run(["ps", "-o", "pid=,lstart=", "-p", csv], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    out = {}
    for line in (r.stdout or "").splitlines():
        m = re.match(r"^\s*(\d+)\s+(.+?)\s*$", line)
        if m:
            out[int(m[1])] = m[2]
    return out


def _ps_env_session_ids(pids):
    """仅对未见过的进程读一次 ps eww，且只用正则取对话编号；其余内容立即丢弃。
    一层套一层派出来的会带着好几个编号，返回 {pid: (编号, …)}。"""
    if not pids:
        return {}
    csv = ",".join(str(p) for p in sorted(set(pids)))
    try:
        r = subprocess.run(["ps", "eww", "-o", "pid=,command=", "-p", csv], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    out = {}
    for line in (r.stdout or "").splitlines():
        m = re.match(r"^\s*(\d+)\s+(.*)$", line)
        if not m:
            continue
        pid = int(m[1])
        if re.match(r"(?:\S*/)?codex app-server(?:\s|$)", m[2]):
            out[pid] = None  # 后台服务代管很多对话，它身上的编号只说明当初是谁启动了服务
            continue
        out[pid] = tuple(dict.fromkeys(x.lower() for x in ENV_SID_RE.findall(m[2]))) or None
    return out


def read_env_parents(pids):
    """返回 {pid: 编号或 (编号, …)}，按 (pid, 启动时间) 缓存，避免重复调用 ps eww。"""
    valid = [int(p) for p in pids if isinstance(p, int) and p > 0]
    if not valid:
        return {}
    if WIN:
        pmap = {x["pid"]: x for x in osapi.procs()}
        starts = {pid: str(int((pmap[pid].get("start") or 0.0) * 1000)) for pid in valid if pid in pmap}
        if not starts:
            return {}
        with _env_lock:
            unseen = [pid for pid, ls in starts.items() if (pid, ls) not in _env_cache]
        if unseen:
            found = {pid: osapi.env_session_id(pid) for pid in unseen}
            with _env_lock:
                for pid in unseen:
                    ls = starts.get(pid)
                    if ls is not None:
                        _env_cache[(pid, ls)] = found.get(pid)
                if len(_env_cache) > 512:
                    alive_keys = {(pid, ls) for pid, ls in starts.items()}
                    for k in list(_env_cache):
                        if k not in alive_keys:
                            _env_cache.pop(k, None)
        out = {}
        with _env_lock:
            for pid, ls in starts.items():
                val = _env_cache.get((pid, ls))
                if val:
                    out[pid] = val
        return out
    starts = _ps_lstarts(valid)
    if not starts:
        return {}
    with _env_lock:
        unseen = [pid for pid, ls in starts.items() if (pid, ls) not in _env_cache]
    if unseen:
        found = _ps_env_session_ids(unseen)
        with _env_lock:
            for pid in unseen:
                ls = starts.get(pid)
                if ls is not None and pid in found:
                    _env_cache[(pid, ls)] = found[pid]
            if len(_env_cache) > 512:
                alive_keys = {(pid, ls) for pid, ls in starts.items()}
                for k in list(_env_cache):
                    if k not in alive_keys:
                        _env_cache.pop(k, None)
    out = {}
    with _env_lock:
        for pid, ls in starts.items():
            val = _env_cache.get((pid, ls))
            if val:
                out[pid] = val
    return out


def _as_tuple(v):
    return v if isinstance(v, tuple) else (v,) if v else ()


def owners_of(own_subs, bare=True):
    """{没有自己那一行的 -> 它的上级}：各家自带的子 Agent，加上不留记录的任务。它们再派的活挂到上级对话下面。"""
    out = {c: p for p, kids in (own_subs or {}).items() for c in kids if c != p}
    if bare:
        with _bare_lock:
            out.update({k: v["parent"] for k, v in _bare.items()})
    return out


def _top(sid, owners):
    seen = set()
    while sid in owners and sid not in seen:
        seen.add(sid)
        sid = owners[sid]
    return sid


def roll_up(own_subs):
    """子 Agent 又派了子 Agent 时，全部算到看得见的那个对话头上。"""
    owners, out = owners_of(own_subs, bare=False), {}
    for kids in (own_subs or {}).values():
        for c in kids:
            p = _top(c, owners)
            if p != c:
                out.setdefault(p, []).append(c)
    return out


def _nearest(ids, sid, above, saved, owners=None):
    """带着好几个编号时，直接派它的是最里面那个：别的编号都是那一个的上级。"""
    ids = list(dict.fromkeys(y for y in (_top(x, owners or {}) for x in ids if x != sid) if y != sid))
    ups = lambda x: {*above.get(x, ()), (saved.get(x) or {}).get("parent")}
    return next((x for x in ids if all(y == x or y in ups(x) for y in ids)), ids[0] if ids else None)


# 这些选项后面跟着一个值，找提示词时要一起跳过
_NO_VALUE = {"--ephemeral", "--json", "--skip-git-repo-check", "--full-auto", "--oss", "--yolo", "--strict-config",
             "--dangerously-bypass-approvals-and-sandbox", "--no-session-persistence", "--dangerously-skip-permissions",
             "-p", "--print", "--verbose", "--include-partial-messages", "--bare", "-c", "--continue"}


def _bare_info(cmd, claude_cmds=("claude",)):
    """认出不留对话记录的一次性命令，返回 (哪家, 标题) 或 None。只看命令本身，前面套着 shell 的不算。"""
    first, _, rest = cmd.partition(" ")
    name = re.sub(r"\.(?:exe|cmd)$", "", re.split(r"[/\\]", first.strip('"'))[-1], flags=re.I)
    words = [(m[0], m.start()) for m in re.finditer(r"\S+", rest)]
    if name == "codex":
        i = next((n for n, (w, _) in enumerate(words) if w == "exec"), None)
        kind, flag = "codex", "--ephemeral"
        if i is None:
            return None
        i += 1
    elif name in claude_cmds:
        kind, flag, i = name, "--no-session-persistence", 0
    else:
        return None
    no_value = _NO_VALUE - {"-c"} if kind == "codex" else _NO_VALUE
    seen, out = False, ""
    prompt = ""
    while i < len(words):
        w, at = words[i]
        if w == "-":  # 提示词从标准输入喂进去的，命令里看不到
            i += 1
            continue
        if not w.startswith("-"):
            prompt = rest[at:]
            break
        seen = seen or w == flag
        if w in ("-o", "--output-last-message") and i + 1 < len(words):
            out = os.path.splitext(re.split(r"[/\\]", words[i + 1][0])[-1])[0]
        i += 1 if "=" in w or w in no_value else 2
    if not seen:
        return None
    prompt = prompt.replace("\\012", " ")
    return kind, _flat(prompt, 60) or (_flat(out, 40) if out else "") or "一次性任务"


def _all_procs():
    """[(pid, 启动时间标记, 启动时刻, 命令)]"""
    if WIN:
        return [(x["pid"], str(int((x.get("start") or 0.0) * 1000)), x.get("start") or 0.0, x.get("cmdline") or "") for x in osapi.procs()]
    try:
        r = subprocess.run(["ps", "-ww", "-axo", "pid=,lstart=,etime=,command="], capture_output=True, text=True, errors="replace", timeout=10,
                           env={**{k: v for k, v in os.environ.items() if k != "LC_ALL"}, "LC_TIME": "C", "LC_CTYPE": "en_US.UTF-8"})  # 日期用英文好拆，中文提示词不能乱码
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode:
        return None
    out, now = [], time.time()
    for line in (r.stdout or "").splitlines():
        p = line.split(None, 7)
        if len(p) == 8 and p[0].isdigit():
            try:
                out.append((int(p[0]), " ".join(p[1:6]), now - dsh._parse_etime(p[6]), p[7]))
            except ValueError:
                continue
    return out


def scan_bare(live_maps, valid_parents, own_subs=None, claude_cmds=("claude",)):
    """codex exec --ephemeral、claude -p --no-session-persistence 不留对话记录，只能从进程里认。
    只记在内存里：跑完留一条“已完成”，ccdesk 重启后就没了。"""
    global _bare_at
    with _bare_lock:
        if time.time() - _bare_at < BARE_TTL:
            return
        _bare_at = time.time()
    procs = _all_procs()
    if procs is None:
        return
    found = [(pid, mark, start, hit) for pid, mark, start, cmd in procs if (hit := _bare_info(cmd, claude_cmds))]
    env = read_env_parents([x[0] for x in found]) if found else {}
    sid_of = {i.get("pid"): s for s, i in (live_maps.get("claude") or {}).items() if isinstance(i, dict)}
    ids = {pid: sid_of.get(pid) or str(uuid.uuid5(uuid.NAMESPACE_OID, f"ccdesk:{pid}:{mark}")) for pid, mark, _, _ in found}
    above = {ids[pid]: _as_tuple(env.get(pid)) for pid in ids}
    saved, now = load(), time.time()
    owners = {**owners_of(own_subs), **{sid: ups[0] for sid, ups in above.items() if len(ups) == 1 and ups[0] != sid}}
    with _bare_lock:
        alive = set()
        for pid, _, start, (kind, title) in found:
            sid = ids[pid]
            parent = _nearest(above[sid], sid, above, saved, {k: v for k, v in owners.items() if k != sid})
            if not parent or parent == sid or parent not in valid_parents:
                continue
            alive.add(sid)
            _bare[sid] = {"parent": parent, "kind": kind, "title": title, "start": _bare.get(sid, {}).get("start") or _iso_from_ts(start), "end": ""}
        for sid, v in _bare.items():
            if sid not in alive and not v["end"]:
                v["end"] = _iso_from_ts(now)
        for sid in sorted((s for s, v in _bare.items() if v["end"]), key=lambda s: _bare[s]["end"])[:-BARE_KEEP]:
            del _bare[sid]


def bare_running():
    """正在跑、又没有自己那一行的任务，网页把它们列在派活的对话下面。"""
    with _bare_lock:
        return sorted(({"id": k, "by": v["parent"], "kind": v["kind"], "title": v["title"], "start": v["start"]}
                       for k, v in _bare.items() if not v["end"]), key=lambda x: (x["start"], x["id"]))


def _bare_items(parent_sid):
    with _bare_lock:
        return [{"id": k, "kind": v["kind"], "sub": True, "bare": True, "title": v["title"], "state": "done" if v["end"] else "run",
                 "start": v["start"], "end": v["end"], "at": v["end"] or v["start"], "now": "" if v["end"] else "正在运行（没留对话记录，看不到过程）",
                 "last": "没留对话记录，看不到过程" if v["end"] else "", "lines": []}
                for k, v in _bare.items() if v["parent"] == parent_sid]


def busy_subs(own_subs, live_ids):
    """自带子 Agent 里哪些正在干活；父对话没开着的不用查。"""
    out = set()
    for parent, kids in roll_up(own_subs).items():
        if parent not in live_ids:
            continue
        for sid in kids:
            if sid in agy._index:
                busy = "RUNNING" in (agy._index[sid].get("status") or "")
            elif sid in dsh._stat_cache:
                busy = dsh.status(sid) == "busy"
            else:
                busy = codex.status(sid) == "busy"
            if busy:
                out.add(sid)
    return out


def observe(live_maps, claude_ids, excluded_ids=(), claude_kind_fn=None, own_subs=None):
    """从当前运行中的进程环境变量识别父子关系并落盘。"""
    with _web_lock:
        excluded = set(excluded_ids) | set(_web_ids)
    owners = owners_of(own_subs)
    candidates = []
    for base_kind, live in live_maps.items():
        if not isinstance(live, dict):
            continue
        for sid, info in live.items():
            if not isinstance(sid, str) or not UUID_RE.fullmatch(sid) or sid in excluded or sid in owners:
                continue
            pid = info.get("pid") if isinstance(info, dict) else None
            if not isinstance(pid, int) or pid <= 0:
                continue
            kind = (claude_kind_fn(sid) if (base_kind == "claude" and claude_kind_fn) else base_kind) or base_kind
            candidates.append((sid, kind, pid))
    if not candidates:
        return {}
    env_parents = read_env_parents(pid for _, _, pid in candidates)
    if not env_parents:
        return {}
    saved = load()
    now = _now_iso()
    to_save = {}
    above = {sid: _as_tuple(env_parents.get(pid)) for sid, _, pid in candidates}
    for sid, kind, pid in candidates:
        parent = _nearest(above[sid], sid, above, saved, owners)
        if not parent or parent == sid or parent not in claude_ids or sid in excluded:
            continue
        old = saved.get(sid)
        if not old or old.get("parent") != parent or (kind and old.get("kind") != kind):
            to_save[sid] = {"parent": parent, "kind": kind, "at": now}
    if to_save:
        save_links(to_save)
    return to_save


def list_info(live_ids, claude_ids, codex_ids, excluded_ids=(), existing_ids=None, codex_subs_cached=None, busy=None):
    """供 /api/list 使用：纯内存 + mtime 缓存的 tasks.json，绝不扫描对话文件。
    返回 (by_map: {子编号: 父编号}, counts: {父编号: [总数, 运行中数]})。
    """
    with _web_lock:
        excluded = set(excluded_ids) | set(_web_ids)
    valid_parents = set(claude_ids) | set(codex_ids)
    saved = load()
    by_map = {}
    per_parent = {}  # parent -> {child_id: is_running}

    for cid, info in saved.items():
        parent = info.get("parent")
        if cid in excluded or not parent or parent not in valid_parents or parent == cid:
            continue
        if existing_ids is not None and cid not in existing_ids and cid not in live_ids:
            continue
        by_map[cid] = parent
        per_parent.setdefault(parent, {})[cid] = cid in live_ids

    with _mem_lock:
        hist_copy = dict(_hist_parent)
        mem_copy = {p: dict(v) for p, v in _mem_children.items()}

    for cid, parent in hist_copy.items():
        if cid in excluded or cid in by_map or parent not in valid_parents or parent == cid:
            continue
        if existing_ids is not None and cid not in existing_ids and cid not in live_ids:
            continue
        by_map[cid] = parent
        per_parent.setdefault(parent, {})[cid] = cid in live_ids

    for parent, kids in mem_copy.items():
        if parent not in valid_parents:
            continue
        bucket = per_parent.setdefault(parent, {})
        for cid, meta in kids.items():
            if cid in excluded:
                continue
            if meta.get("sub"):
                # 子 Agent：沿用内存里记录的状态，若父已不在运行则降为非运行
                is_run = bool(meta.get("run")) and (parent in live_ids)
                bucket[cid] = is_run
            else:
                if existing_ids is not None and cid not in existing_ids and cid not in live_ids:
                    continue
                bucket[cid] = cid in live_ids

    if isinstance(codex_subs_cached, dict):
        for parent, sub_ids in roll_up(codex_subs_cached).items():
            if parent not in codex_ids:
                continue
            bucket = per_parent.setdefault(parent, {})
            for sid in sub_ids:
                if busy is not None:
                    bucket[sid] = sid in busy
                elif sid not in bucket:
                    bucket[sid] = sid in live_ids

    with _bare_lock:
        bare = {k: (v["parent"], not v["end"]) for k, v in _bare.items()}
    for cid, (parent, run) in bare.items():
        by_map.pop(cid, None)
        if parent in valid_parents:
            per_parent.setdefault(parent, {})[cid] = run

    counts = {}
    for parent, bucket in per_parent.items():
        if bucket:
            counts[parent] = [len(bucket), sum(1 for v in bucket.values() if v)]
    return by_map, counts


def _bash_command_kinds(cmd):
    kinds = set()
    if BASH_AGY_RE.search(cmd):
        kinds.add("agy")
    if BASH_CODEX_RE.search(cmd) or "codex exec" in cmd:
        kinds.add("codex")
    if BASH_PI_RE.search(cmd):
        kinds.add("pi")
    if BASH_DSH_RE.search(cmd):
        kinds.add("dsh")
    if BASH_CLAUDE_RE.search(cmd):
        kinds.add("claude")
    return kinds


def _commands_in(d, fam):
    """从一条记录里取出它跑过的命令，返回 [(时刻, 命令)]。"""
    if fam == "codex":
        p = d.get("payload")
        if not isinstance(p, dict) or p.get("type") not in ("function_call", "custom_tool_call"):
            return []
        cmd = p.get("arguments") if p["type"] == "function_call" else p.get("input")
        if not isinstance(cmd, str):
            return []
        try:
            a = json.loads(cmd)
            c = (a.get("cmd") or a.get("command")) if isinstance(a, dict) else None
            cmd = " ".join(map(str, c)) if isinstance(c, list) else c if isinstance(c, str) else cmd
        except ValueError:
            cmd = cmd.replace("\\n", "\n")
        return [(parse_iso(d.get("timestamp")), cmd)]
    if fam == "agy":
        return [(parse_iso(d.get("created_at")), c["args"]["CommandLine"]) for c in d.get("tool_calls") or ()
                if isinstance(c, dict) and isinstance(c.get("args"), dict) and isinstance(c["args"].get("CommandLine"), str)]
    data, t = d.get("data"), d.get("time")
    out, todo = [], [data]
    while todo:  # DS Harness 的命令可能在工具调用里，也可能套在回复的内容块里
        x = todo.pop()
        if isinstance(x, list):
            todo += x
        elif isinstance(x, dict):
            a = x.get("arguments", x.get("input"))
            if isinstance(a, str):
                try:
                    a = json.loads(a)
                except ValueError:
                    a = None
            if isinstance(a, dict) and isinstance(a.get("command"), str):
                out.append((t / 1000 if isinstance(t, (int, float)) else 0.0, a["command"]))
            todo += [v for v in x.values() if isinstance(v, (dict, list))]
    return out


def _scan_other_commands(parent_path, fam):
    """Codex、agy、DS Harness 对话里的派活命令，按 (size, ino) 缓存。"""
    p = Path(parent_path)
    try:
        st = p.stat()
        with _bash_lock:
            hit = _bash_cache.get(str(p))
        if hit and hit[:2] == (st.st_size, st.st_ino):
            return hit[2]
        calls = []
        with p.open("rb") as f:
            for line in f:
                if not any(w in line for w in (b"agy", b"codex", b"claude", b"dsh", b"pi ")):
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                for ts, cmd in _commands_in(d, fam) if isinstance(d, dict) else ():
                    kinds = _bash_command_kinds(cmd)
                    if kinds and ts:
                        calls.append((ts, kinds, _compact(cmd), _compact(cmd.replace('\\"', '"').replace("\\'", "'"))))
    except OSError:
        return []
    with _bash_lock:
        _bash_cache[str(p)] = (st.st_size, st.st_ino, calls)
    return calls


def _scan_parent_bash(parent_path):
    """快速扫描父对话 jsonl 里的 Bash 派发命令，按 (size, ino) 缓存。"""
    p = Path(parent_path)
    try:
        st = p.stat()
    except OSError:
        return []
    key = str(p)
    with _bash_lock:
        hit = _bash_cache.get(key)
        if hit and hit[0] == st.st_size and hit[1] == st.st_ino:
            return hit[2]
    calls = []
    try:
        with p.open("rb") as f:
            for line in f:
                if b'"Bash"' not in line or b'"tool_use"' not in line:
                    continue
                if b"agy" not in line and b"codex" not in line and b"-p" not in line and b"dsh" not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict) or d.get("isSidechain") or d.get("type") != "assistant":
                    continue
                ts = parse_iso(d.get("timestamp") or "")
                content = (d.get("message") or {}).get("content")
                if not isinstance(content, list):
                    continue
                for b in content:
                    if not isinstance(b, dict) or b.get("type") != "tool_use" or b.get("name") != "Bash":
                        continue
                    inp = b.get("input")
                    cmd = inp.get("command") if isinstance(inp, dict) else ""
                    if not isinstance(cmd, str) or not cmd:
                        continue
                    kinds = _bash_command_kinds(cmd)
                    if not kinds:
                        continue
                    c1 = _compact(cmd)
                    c2 = _compact(cmd.replace('\\"', '"').replace("\\'", "'"))
                    calls.append((ts, kinds, c1, c2))
    except OSError:
        return []
    with _bash_lock:
        _bash_cache[key] = (st.st_size, st.st_ino, calls)
    return calls


def _parent_tool_result_ids(parent_path):
    """快速扫描父对话中已收到 tool_result 的 tool_use_id 集合，按 (size, ino) 缓存。"""
    p = Path(parent_path)
    try:
        st = p.stat()
    except OSError:
        return set()
    key = str(p)
    with _bash_lock:
        hit = _tool_res_cache.get(key)
        if hit and hit[0] == st.st_size and hit[1] == st.st_ino:
            return hit[2]
    done = set()
    try:
        with p.open("rb") as f:
            for line in f:
                if b'"tool_result"' not in line:
                    continue
                if b'"isSidechain":true' in line[:260] or b'"isSidechain": true' in line[:260]:
                    continue
                for m in TOOL_USE_ID_RE.findall(line):
                    try:
                        done.add(m.decode("utf-8"))
                    except UnicodeDecodeError:
                        continue
    except OSError:
        return set()
    with _bash_lock:
        _tool_res_cache[key] = (st.st_size, st.st_ino, done)
    return done


def match_history(parent_sid, parent_path, candidates, existing_parents, excluded_ids=(), fam="claude"):
    """历史补认：Bash 命令含目标 CLI、开始时间在调用后 180 秒内、第一句前 24 字（去空白）出现在命令里。"""
    calls = _scan_parent_bash(parent_path) if fam == "claude" else _scan_other_commands(parent_path, fam)
    if not calls:
        return {}
    with _web_lock:
        excluded = set(excluded_ids) | set(_web_ids)
    matched = {}
    for cand_sid, kind, start_iso, first_text in candidates:
        if not cand_sid or cand_sid == parent_sid or cand_sid in excluded:
            continue
        owner = existing_parents.get(cand_sid)
        if owner and owner != parent_sid:
            continue
        cand_ts = parse_iso(start_iso)
        if cand_ts <= 0:
            continue
        prefix = _compact(first_text)[:PREFIX_LEN]
        if len(prefix) < MIN_PREFIX_LEN:
            continue
        fam = agents.family(kind) or kind
        for call_ts, kinds, c1, c2 in calls:
            if fam not in kinds:
                continue
            delta = cand_ts - call_ts
            if delta < 0 or delta > HISTORY_WINDOW:
                continue
            if prefix in c1 or prefix in c2:
                matched[cand_sid] = kind
                break
    return matched


def _get_cached_chat(task_id, kind, path, chat_cls, agy_chat_cls, sidechain=False):
    """复用 Chat / AgyChat / CodexChat / PiChat，独立 LRU 缓存，不挤占主查看器。"""
    with _chat_lock:
        entry = _chat_cache.get(task_id)
        if kind == "codex":
            c = entry["chat"] if (entry and isinstance(entry["chat"], codex.CodexChat)) else codex.CodexChat(task_id)
            _chat_cache[task_id] = {"chat": c, "stamp": None}
            _chat_cache.move_to_end(task_id)
            while len(_chat_cache) > CHAT_CACHE_MAX:
                _chat_cache.popitem(last=False)
            c.update()
            return c
        if not path or not os.path.exists(path):
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None
        stamp = (path, st.st_ino, st.st_size, st.st_mtime_ns, sidechain)
        if entry and entry.get("stamp") == stamp:
            _chat_cache.move_to_end(task_id)
            return entry["chat"]
        c = entry["chat"] if entry else None
        need_new = (
            c is None
            or getattr(c, "path", None) != path
            or getattr(c, "ino", None) != st.st_ino
            or st.st_size < getattr(c, "offset", 0)
            or (kind not in ("pi", "agy", "dsh") and getattr(c, "sidechain", False) != sidechain)
        )
        if need_new:
            if kind == "pi":
                c = pi.PiChat(path, st.st_ino)
            elif kind == "dsh":
                c = dsh.DshChat(path, st.st_ino)
            elif kind == "agy":
                c = agy_chat_cls(path, st.st_ino)
            else:
                c = chat_cls(path, st.st_ino, sidechain=sidechain)
        c.update()
        _chat_cache[task_id] = {"chat": c, "stamp": stamp}
        _chat_cache.move_to_end(task_id)
        while len(_chat_cache) > CHAT_CACHE_MAX:
            _chat_cache.popitem(last=False)
        return c


def _extract_from_chat(c):
    """从现有 Chat/AgyChat/CodexChat/PiChat 的 blocks 和 doing() 提取小窗所需字段。"""
    if c is None:
        return {"start": "", "at": "", "first": "", "last": "", "lines": [], "now": "", "open": False, "interrupted": False}
    blocks = c.blocks or []
    start = ""
    at = ""
    first = ""
    last = ""
    lines = []
    for b in blocks:
        bk = b.get("k")
        ts = b.get("ts") or b.get("start") or ""
        end = b.get("end") or b.get("ts") or ""
        if ts and not start:
            start = ts
        if end and end > at:
            at = end
        if bk == "user":
            if not first and b.get("text"):
                first = _flat(b["text"], 120)
        elif bk == "steps":
            for it in b.get("items") or ():
                if not isinstance(it, (list, tuple)) or len(it) < 2:
                    continue
                ik, ix = it[0], it[1] or ""
                iy = it[2] if len(it) > 2 else ""
                if ik == "tool":
                    txt = _flat(f"{ix}：{iy}" if iy else ix, 120)
                    if txt:
                        lines.append(["step", txt])
                elif ik == "text":
                    txt = _flat(ix, 120)
                    if txt:
                        lines.append(["step", txt[:120]])
                        last = txt[:160]
                elif ik == "think":
                    txt = _flat(ix, 114)
                    if txt:
                        lines.append(["step", ("思考：" + txt)[:120]])
        elif bk == "text":
            txt = _flat(b.get("text") or "", 160)
            if txt:
                last = txt
                lines.append(["text", txt[:120]])
        elif bk == "note":
            txt = _flat(b.get("text") or "", 120)
            if txt:
                lines.append(["step", txt])
    doing = {}
    try:
        doing = c.doing() or {}
    except Exception:
        doing = {}
    d_last = doing.get("last") or ""
    if d_last and d_last > at:
        at = d_last
    tool = doing.get("tool")
    now = ""
    if isinstance(tool, (list, tuple)) and tool:
        tname = str(tool[0] or "")
        tdetail = str(tool[1] or "") if len(tool) > 1 else ""
        now = _flat(f"{tname}：{tdetail}" if tdetail else tname, 120)
    last_block = blocks[-1] if blocks else None
    interrupted = False
    if last_block:
        if last_block.get("k") == "note" and ("中断" in (last_block.get("text") or "") or "没有成功" in (last_block.get("text") or "")):
            interrupted = True
        elif last_block.get("k") == "steps" and bool(tool):
            interrupted = True
    return {
        "start": start,
        "at": at,
        "first": first,
        "last": last[:160],
        "lines": lines[-4:],
        "now": now,
        "open": bool(tool),
        "interrupted": interrupted,
    }


def _file_mtime(path):
    try:
        return os.stat(path).st_mtime if path and os.path.exists(path) else 0.0
    except OSError:
        return 0.0


def _subagent_items(parent_sid, parent_path, parent_kind, parent_running, chat_cls, agy_chat_cls, now_ts):
    """枚举 Claude 家族父对话的自带子 Agent（<项目目录>/<父编号>/subagents/agent-<hex>.jsonl）。"""
    sub_dir = Path(parent_path).with_suffix("") / "subagents"
    if not sub_dir.is_dir():
        return []
    try:
        sub_real = sub_dir.resolve()
        entries = list(sub_dir.iterdir())
    except OSError:
        return []
    files = []
    for p in entries:
        m = AGENT_FILE_RE.fullmatch(p.name)
        if not m or not p.is_file():
            continue
        try:
            rp = p.resolve()
            rp.relative_to(sub_real)
        except (OSError, ValueError):
            continue
        files.append((m[1], p))
    if not files:
        return []

    metas = {}
    need_tool_results = False
    for hex_id, p in files:
        mp = sub_dir / f"agent-{hex_id}.meta.json"
        meta = {}
        if mp.is_file():
            try:
                raw = json.loads(mp.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    meta = raw
            except (OSError, ValueError):
                meta = {}
        metas[hex_id] = meta
        if meta.get("finished") is None and meta.get("toolUseId"):
            need_tool_results = True

    done_tool_ids = _parent_tool_result_ids(parent_path) if need_tool_results else set()
    items = []
    for hex_id, p in files:
        tid = f"{parent_sid}.agent-{hex_id}"
        meta = metas[hex_id]
        c = _get_cached_chat(tid, parent_kind, str(p), chat_cls, agy_chat_cls, sidechain=True)
        info = _extract_from_chat(c)
        finished = meta.get("finished")
        tool_use_id = meta.get("toolUseId") or ""
        if finished is True:
            state = "done"
        elif finished is False:
            state = "run" if parent_running else "stop"
        else:
            if tool_use_id and tool_use_id in done_tool_ids:
                state = "done"
            elif parent_running:
                state = "run"
            else:
                state = "stop"

        desc = str(meta.get("description") or "").strip()
        atype = str(meta.get("agentType") or "").strip()
        title = desc or (info["first"][:40] if info["first"] else "") or atype or f"子任务 {hex_id[:8]}"
        title = _flat(title, 60)

        mtime = _file_mtime(str(p))
        start = info["start"] or _iso_from_ts(mtime)
        at = info["at"] or _iso_from_ts(mtime)
        item = {
            "id": tid,
            "kind": parent_kind,
            "sub": True,
            "title": title,
            "state": state,
            "start": start,
            "end": "" if state == "run" else (at or start),
            "at": at or start,
            "now": (info["now"] or "正在思考") if state == "run" else "",
            "last": info["last"],
            "lines": info["lines"],
        }
        if state == "run":
            last_ts = max(parse_iso(item["at"]), mtime)
            item["quiet"] = max(0, int(now_ts - last_ts)) if last_ts > 0 else 0
        items.append(item)
    return items


def _codex_subagent_items(parent_sid, parent_running, live_codex, chat_cls, agy_chat_cls, now_ts):
    """枚举 Codex 父对话在 state_*.sqlite 里的子任务。"""
    subs, todo, seen = [], [parent_sid], {parent_sid}
    while todo:  # 子 Agent 再派的子 Agent 也算在这个对话头上
        for s in codex.subagents(todo.pop()):
            if s["id"] not in seen:
                seen.add(s["id"])
                subs.append(s)
                todo.append(s["id"])
    if not subs:
        return []
    items = []
    for s in subs:
        sid = s["id"]
        c = _get_cached_chat(sid, "codex", None, chat_cls, agy_chat_cls, sidechain=False)
        info = _extract_from_chat(c)
        in_live = sid in live_codex
        st = codex.status(sid)
        busy = st == "busy"
        if (busy and (in_live or parent_running)) or (in_live and not st):  # Codex 干完活不会马上关掉子 Agent，开着不等于在跑
            state = "run"
        elif busy or info["interrupted"]:
            state = "stop"
        else:
            state = "done"

        title = s.get("nickname") or s.get("name") or s.get("title") or info["first"][:40] or "Codex 子任务"
        title = _flat(title, 60)
        mtime = _file_mtime(s.get("rollout") or "")
        start = info["start"] or s.get("start") or _iso_from_ts(mtime)
        at = max(info["at"], s.get("at") or "") or _iso_from_ts(mtime)
        item = {
            "id": sid,
            "kind": "codex",
            "sub": True,
            "title": title,
            "state": state,
            "start": start,
            "end": "" if state == "run" else (at or start),
            "at": at or start,
            "now": (info["now"] or "正在思考") if state == "run" else "",
            "last": info["last"],
            "lines": info["lines"],
        }
        if state == "run":
            last_ts = max(parse_iso(item["at"]), mtime)
            item["quiet"] = max(0, int(now_ts - last_ts)) if last_ts > 0 else 0
        items.append(item)
    return items


def _own_subagent_items(fam, parent_sid, parent_running, chat_cls, agy_chat_cls, now_ts):
    """agy、dsh 自己派出的子 Agent。"""
    tool, items = agy if fam == "agy" else dsh, []
    for sid in roll_up(tool.subagent_counts_cached()).get(parent_sid, ()):
        path = agy.transcript(sid) if fam == "agy" else dsh.path_of(sid)
        if not path or not os.path.exists(path):
            continue
        info = _extract_from_chat(_get_cached_chat(sid, fam, str(path), chat_cls, agy_chat_cls))
        row, mtime = agy._index.get(sid) or {} if fam == "agy" else {}, _file_mtime(path)
        busy = "RUNNING" in (row.get("status") or "") if fam == "agy" else dsh.status(sid) == "busy"
        state = "run" if parent_running and busy else "stop" if busy or info["interrupted"] else "done"
        start, at = info["start"] or _iso_from_ts(mtime), info["at"] or _iso_from_ts(mtime)
        items.append({
            "id": sid, "kind": fam, "sub": True, "title": _flat(row.get("title") or info["first"][:40] or f"子任务 {sid[:8]}", 60),
            "state": state, "start": start, "end": "" if state == "run" else at, "at": at,
            "now": (info["now"] or "正在思考") if state == "run" else "", "last": info["last"], "lines": info["lines"],
            **({"quiet": max(0, int(now_ts - max(parse_iso(at), mtime)))} if state == "run" else {}),
        })
    return items


def of(parent_sid, ctx=None):
    """返回指定父对话的全部子任务列表（统一 4 种来源），并更新内存计数供 /api/list 使用。"""
    if ctx is None:
        if _provider is None:
            return []
        ctx = _provider(parent_sid)
    now_ts = time.time()
    parent_kind = ctx["kind_of"](parent_sid)
    parent_fam = agents.family(parent_kind) or parent_kind
    live_claude, live_agy, live_codex, live_pi, *live_rest = ctx["live"]
    live_dsh = live_rest[0] if live_rest else {}
    web_sids = ctx["web_sids"]
    side_ids = ctx["side_ids"]
    excluded = set(web_sids) | set(side_ids)
    with _web_lock:
        excluded |= set(_web_ids)

    live_by_fam = {
        "claude": live_claude,
        "agy": live_agy,
        "codex": live_codex,
        "pi": live_pi,
        "dsh": live_dsh,
    }
    parent_running = (parent_sid in web_sids) or any(parent_sid in x for x in live_by_fam.values())
    items = _bare_items(parent_sid)
    bare_ids = {t["id"] for t in items}
    seen_ids = set(bare_ids)

    if parent_fam:
        saved = load()
        existing_parents = {cid: v["parent"] for cid, v in saved.items()}
        cli_children = {}  # cid -> kind
        for cid, v in saved.items():
            if v.get("parent") == parent_sid and cid not in excluded and cid != parent_sid:
                cli_children[cid] = v.get("kind") or ctx["kind_of"](cid)

        parent_path = ctx["parent_path"] if parent_fam == "claude" else None
        hist_path = parent_path or (ctx.get("log_path") or (lambda *_: None))(parent_sid, parent_kind)
        if hist_path and os.path.exists(hist_path):
            subs = owners_of(ctx.get("own_subs"))
            hist = match_history(parent_sid, hist_path, [c for c in ctx["candidates"] if c[0] not in subs], existing_parents, excluded, parent_fam)
            if hist:
                with _mem_lock:
                    for cid in hist:
                        _hist_parent.setdefault(cid, parent_sid)
                for cid, k in hist.items():
                    cli_children.setdefault(cid, k)

        marks_map = ctx.get("marks") or {}
        summaries = ctx.get("summaries") or {}
        for cid, kind in cli_children.items():
            if cid in bare_ids:
                continue
            fam = agents.family(kind) or kind
            live_dict = live_by_fam.get(fam, {})
            # agy -p / codex exec / pi -p / claude -p 这类一次性进程只要还活着就是 run
            alive = cid in live_dict
            path = None if fam == "codex" else ctx["child_path"](cid, kind)
            summ = summaries.get(cid) or {}
            if not alive and not summ:
                if fam == "codex":
                    if codex.exists(cid) is None:
                        continue
                elif not path or not os.path.exists(path):
                    continue
            seen_ids.add(cid)
            c = _get_cached_chat(cid, fam, path, ctx["Chat"], ctx["AgyChat"], sidechain=False)
            info = _extract_from_chat(c)
            if alive:
                state = "run"
            elif info["interrupted"]:
                state = "stop"
            else:
                state = "done"

            mark_name = (marks_map.get(cid) or {}).get("name") or ""
            raw_title = (
                mark_name
                or summ.get("custom")
                or summ.get("title")
                or (info["first"][:40] if info["first"] else "")
                or _flat(summ.get("first") or "", 40)
                or cid[:8]
            )
            title = _flat(raw_title, 60)
            mtime = _file_mtime(path) if path else 0.0
            start = info["start"] or summ.get("start") or (saved.get(cid) or {}).get("at") or _iso_from_ts(mtime)
            at = max(info["at"], summ.get("ts") or "") or _iso_from_ts(mtime) or start

            now_text = ""
            if state == "run":
                now_text = info["now"]
                if not now_text and kind == "agy" and ctx.get("agy_glance"):
                    now_text = _flat(ctx["agy_glance"](cid) or "", 120)
                now_text = now_text or "正在思考"

            item = {
                "id": cid,
                "kind": kind,
                "sub": False,
                "title": title,
                "where": os.path.basename((summ.get("cwd") or (summ.get("cwds") or [""])[-1] or "").rstrip("/\\" if WIN else "/")),
                "state": state,
                "start": start,
                "end": "" if state == "run" else (at or start),
                "at": at or start,
                "now": now_text,
                "last": info["last"] or _flat(summ.get("reply") or "", 160),
                "lines": info["lines"],
            }
            if state == "run":
                last_ts = max(parse_iso(item["at"]), mtime)
                item["quiet"] = max(0, int(now_ts - last_ts)) if last_ts > 0 else 0
            items.append(item)

        if parent_path and os.path.exists(parent_path):
            for sub_item in _subagent_items(parent_sid, parent_path, parent_kind, parent_running, ctx["Chat"], ctx["AgyChat"], now_ts):
                if sub_item["id"] not in seen_ids:
                    seen_ids.add(sub_item["id"])
                    items.append(sub_item)

    if parent_fam == "codex":
        for sub_item in _codex_subagent_items(parent_sid, parent_running, live_codex, ctx["Chat"], ctx["AgyChat"], now_ts):
            if sub_item["id"] not in seen_ids:
                seen_ids.add(sub_item["id"])
                items.append(sub_item)

    if parent_fam in ("agy", "dsh"):
        for sub_item in _own_subagent_items(parent_fam, parent_sid, parent_running, ctx["Chat"], ctx["AgyChat"], now_ts):
            if sub_item["id"] not in seen_ids:
                seen_ids.add(sub_item["id"])
                items.append(sub_item)

    running_list = sorted([t for t in items if t["state"] == "run"], key=lambda t: (t["start"], t["at"]), reverse=True)
    other_list = sorted([t for t in items if t["state"] != "run"], key=lambda t: (t["end"] or t["at"] or t["start"], t["start"]), reverse=True)
    ordered = (running_list + other_list)[:MAX_TASKS]
    run_n = sum(1 for t in ordered if t["state"] == "run")

    with _mem_lock:
        if ordered:
            _mem_children[parent_sid] = {
                t["id"]: {"sub": bool(t.get("sub")), "run": t["state"] == "run", "kind": t["kind"]}
                for t in ordered
            }
        else:
            _mem_children.pop(parent_sid, None)

    return ordered


def response(parent_sid, ctx=None):
    """供 GET /api/tasks 使用：返回 {tasks, run, v}。"""
    ordered = of(parent_sid, ctx)
    run_n = sum(1 for t in ordered if t["state"] == "run")
    v = hashlib.md5(json.dumps({"tasks": ordered, "run": run_n}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"tasks": ordered, "run": run_n, "v": v}
