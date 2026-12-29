"""pi 1.10 对话适配：解析树状 JSONL、读取模型与上下文上限、检测运行状态。"""
import base64, json, os, re, secrets, subprocess, sys, time
from pathlib import Path

import docs
import osapi

WIN = sys.platform == "win32"

HOME = Path.home()
ROOT = HOME / ".pi/agent"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
TOOLS = {"read": "读取", "write": "写入", "edit": "修改", "bash": "运行命令", "grep": "搜索", "find": "搜索", "ls": "列目录"}

_store_cache = {"stamp": None, "models": [], "windows": {}, "names": {}}
_settings_cache = {"stamp": None, "default": ""}


def _sessions_dir():
    return Path(ROOT) / "sessions"


def sid_of_file(path):
    """从文件名 <timestamp>_<sid>.jsonl 提取对话编号。"""
    name = Path(path).name
    hits = UUID_RE.findall(name)
    if hits:
        return hits[-1].lower()
    stem = Path(path).stem
    return stem.rsplit("_", 1)[-1] if "_" in stem else stem


def session_files():
    """枚举全部 pi 对话文件：[(sid, Path)]。"""
    base = _sessions_dir()
    if not base.is_dir():
        return []
    out = []
    try:
        for p in base.glob("*/*.jsonl"):
            if p.is_file():
                out.append((sid_of_file(p), p))
    except OSError:
        return []
    return out


def path_of(sid):
    """查找 sid 对应的 pi 对话文件；没有返回 None。"""
    base = _sessions_dir()
    if not base.is_dir() or not isinstance(sid, str) or not sid:
        return None
    try:
        hits = list(base.glob(f"*/*_{sid}.jsonl"))
        if hits:
            return hits[0]
        hits = list(base.glob(f"*/{sid}.jsonl"))
        return hits[0] if hits else None
    except OSError:
        return None


def is_session_path(path):
    try:
        if WIN:
            return osapi.win_eq(os.path.realpath(Path(path).parent.parent), os.path.realpath(_sessions_dir()))
        return Path(os.path.realpath(Path(path).parent.parent)) == Path(os.path.realpath(_sessions_dir()))
    except OSError:
        return False


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _tool_line(call):
    name = str(call.get("name") or "")
    if name.startswith("mcp__"):
        label = " · ".join(name.split("__")[1:])
    else:
        label = TOOLS.get(name, name or "工具")
    args = call.get("arguments")
    detail = ""
    if isinstance(args, dict):
        detail = next((args[k] for k in ("path", "file_path", "command", "pattern", "query", "url", "description")
                       if isinstance(args.get(k), str) and args[k]), "")
    return label, detail.replace(str(HOME), "~")[:300]


def feed(s, d):
    """累积列表摘要，字段与 Claude 的摘要一致。"""
    if not isinstance(d, dict):
        return
    ts = d.get("timestamp") or ""
    if isinstance(ts, str) and ts:
        s["start"] = s["start"] or ts
        s["ts"] = max(s["ts"], ts)
    kind = d.get("type")
    if kind == "session":
        cwd = d.get("cwd")
        if isinstance(cwd, str) and cwd and cwd not in s["cwds"]:
            s["cwds"].append(cwd)
    elif kind == "session_info":
        name = d.get("name")
        if isinstance(name, str) and name.strip():
            s["title"] = name.strip()
    elif kind == "model_change":
        prov, mid = d.get("provider") or "", d.get("modelId") or ""
        if mid:
            s["model"] = f"{prov}/{mid}" if prov else str(mid)
    elif kind == "message":
        msg = d.get("message")
        if not isinstance(msg, dict):
            return
        role = msg.get("role")
        content = msg.get("content")
        if role == "user":
            has_img = isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content)
            t = _text_of(content).strip() or ("[图]" if has_img else "")
            if t:
                s["turns"] += 1
                s["first"] = s["first"] or t[:600]
                s["prompt"] = t[:600]
                s["search"] = (s["search"] + "\n" + t[:2000].lower())[-40000:]
                docs.note(s, t)
        elif role == "assistant":
            sr = msg.get("stopReason") or ""
            if sr not in ("error", "aborted"):
                u = msg.get("usage")
                if isinstance(u, dict):
                    n = sum(int(u.get(k) or 0) for k in ("input", "cacheRead", "cacheWrite", "output"))
                    if n > 0:
                        s["ctx"] = n
                        prov, mid = msg.get("provider") or "", msg.get("model") or ""
                        if mid:
                            s["model"] = f"{prov}/{mid}" if prov else str(mid)
            if sr != "error":
                t = _text_of(content).strip()
                if t:
                    s["reply"] = t[:3000]


class PiChat:
    """增量读取 pi 树状 JSONL：保留紧凑条目，重建当前分支的内容块，只给有变化的块新 rev。"""

    def __init__(self, path, ino=None):
        self.path, self.ino, self.offset, self.rev = str(path), ino, 0, 0
        self.epoch = secrets.token_hex(6)
        self.blocks = []
        self.nodes = {}      # entry_id -> compact tuple
        self.parent = {}     # entry_id -> parent_id
        self.leaf = None
        self.prev_branch = []
        self.seq = 0
        self.open, self.out, self.last = {}, {}, ""

    def update(self):
        changed = False
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            for line in f:
                if not line.endswith(b"\n"):
                    break  # 半行留待下次
                at = self.offset
                self.offset += len(line)
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict) or d.get("type") == "session":
                    continue
                self._ingest(d, at)
                changed = True
        if not changed:
            return
        branch = self._active_branch()
        switched = len(branch) < len(self.prev_branch) or branch[:len(self.prev_branch)] != self.prev_branch
        self.prev_branch = branch
        fresh = self._build(branch)
        if switched or len(fresh) < len(self.blocks):
            self.epoch, self.blocks = secrets.token_hex(6), []
        for i, b in enumerate(fresh):
            old = self.blocks[i] if i < len(self.blocks) else None
            if old and {k: v for k, v in old.items() if k not in ("i", "rev")} == b:
                fresh[i] = old
            else:
                self.rev += 1
                fresh[i] = dict(b, i=i, rev=self.rev)
        self.blocks = fresh

    def _ingest(self, d, at):
        kind = d.get("type")
        raw_id = d.get("id")
        real_id = raw_id if isinstance(raw_id, str) and raw_id else ""
        if not real_id:
            self.seq += 1
            eid = f"_seq_{self.seq}"
            pid = self.leaf
        else:
            eid = real_id
            pid = d.get("parentId")
        ts = d.get("timestamp") or ""
        # parentId 为空的 custom 条目（如 pi-web:side）不能当成叶子
        if kind == "custom" and pid is None:
            return
        self.parent[eid] = pid
        self.leaf = eid
        if kind == "compaction":
            self.nodes[eid] = ("compaction", ts)
            return
        if kind != "message":
            self.nodes[eid] = ("skip", ts)
            return
        msg = d.get("message")
        if not isinstance(msg, dict):
            self.nodes[eid] = ("skip", ts)
            return
        role = msg.get("role")
        if role == "user":
            content = msg.get("content")
            text = _text_of(content).strip()
            images = []
            if isinstance(content, list):
                img_n = sum(1 for b in content if isinstance(b, dict) and b.get("type") == "image")
                images = [[at, i] for i in range(img_n)]
            self.nodes[eid] = ("user", real_id, text, images, ts)
        elif role == "assistant":
            sr = str(msg.get("stopReason") or "")
            err = str(msg.get("errorMessage") or "")[:200]
            content = msg.get("content")
            parts = []
            if isinstance(content, list):
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "thinking":
                        th = re.sub(r"\s+", " ", str(b.get("thinking") or "")).strip()[:600]
                        if th:
                            parts.append(("think", th))
                    elif bt == "text":
                        tx = str(b.get("text") or "")
                        if tx.strip():
                            parts.append(("text", tx))
                    elif bt == "toolCall":
                        cid = str(b.get("id") or "")
                        name, detail = _tool_line(b)
                        parts.append(("tool", cid, name, detail))
            elif isinstance(content, str) and content.strip():
                parts.append(("text", content))
            u = msg.get("usage")
            if isinstance(u, dict):
                in_tok = max(0, int(u.get("input") or 0)) + max(0, int(u.get("cacheWrite") or 0))
                out_tok = max(0, int(u.get("output") or 0))
                cache_tok = max(0, int(u.get("cacheRead") or 0))
            else:
                in_tok = out_tok = cache_tok = 0
            self.nodes[eid] = ("assistant", sr, err, parts, (in_tok, out_tok, cache_tok), ts)
        elif role == "toolResult":
            cid = str(msg.get("toolCallId") or "")
            self.nodes[eid] = ("toolResult", cid, ts)
        else:
            # system 等消息不留大内容，只保留树节点
            self.nodes[eid] = ("skip", ts)

    def _active_branch(self):
        chain = []
        seen = set()
        cur = self.leaf
        while cur and cur in self.nodes and cur not in seen:
            seen.add(cur)
            chain.append(cur)
            cur = self.parent.get(cur)
        chain.reverse()
        return chain

    def _build(self, branch):
        out = []
        self.open, self.out, self.last = {}, {}, ""
        pending_err = None
        turn_in = turn_out = turn_cache = 0
        last_text_idx = None

        def step(kind, text, detail, ts):
            if not out or out[-1]["k"] != "steps":
                out.append({"k": "steps", "items": [], "start": self.last or ts, "end": ts})
            out[-1]["items"].append([kind, text, detail])
            if ts and ts > (out[-1]["end"] or ""):
                out[-1]["end"] = ts

        def flush_err():
            nonlocal pending_err
            if pending_err is not None:
                out.append({"k": "note", "text": "没有成功：" + (pending_err or "请求失败")})
                pending_err = None

        for eid in branch:
            node = self.nodes[eid]
            nk = node[0]
            ts = node[-1]
            if nk == "user":
                flush_err()
                _, real_id, text, images, ts = node
                self.open.clear()
                self.out.clear()
                turn_in = turn_out = turn_cache = 0
                last_text_idx = None
                if text or images:
                    b = {"k": "user", "text": text, "images": images, "ts": ts}
                    if real_id:
                        b["at"] = real_id
                    out.append(b)
            elif nk == "compaction":
                flush_err()
                out.append({"k": "note", "text": "前面的内容已压缩，对话从这里继续"})
            elif nk == "toolResult":
                _, cid, ts = node
                if cid:
                    self.open.pop(cid, None)
                if out and out[-1]["k"] == "steps" and ts and ts > (out[-1]["end"] or ""):
                    out[-1]["end"] = ts
            elif nk == "assistant":
                _, sr, err, parts, (in_tok, out_tok, cache_tok), ts = node
                if sr == "error":
                    # pi 会自动重试；先记下错误，若后面有成功回复就清掉
                    pending_err = err
                    self.last = ts or self.last
                    continue
                pending_err = None
                turn_in += in_tok
                turn_out += out_tok
                turn_cache += cache_tok
                if out_tok > 0:
                    self.out[eid] = out_tok
                for p in parts:
                    pk = p[0]
                    if pk == "think":
                        step("think", p[1], "", ts)
                    elif pk == "text":
                        if sr == "toolUse":
                            step("text", p[1], "", ts)
                        else:
                            if last_text_idx is not None:
                                out[last_text_idx].pop("usage", None)
                            out.append({"k": "text", "text": p[1], "ts": ts})
                            last_text_idx = len(out) - 1
                    elif pk == "tool":
                        cid, name, detail = p[1], p[2], p[3]
                        step("tool", name, detail, ts)
                        if cid:
                            self.open[cid] = [name, detail, ts]
                if last_text_idx is not None and (turn_in + turn_out + turn_cache) > 0:
                    out[last_text_idx]["usage"] = {"in": turn_in, "out": turn_out, "cache": turn_cache}
                if sr == "aborted":
                    self.open.clear()
                    out.append({"k": "note", "text": "你中断了这次执行"})
            if ts:
                self.last = ts
        flush_err()
        return out

    def doing(self):
        tools = list(self.open.values())
        return {"tool": tools[-1] if tools else None, "tools": len(tools), "out": sum(self.out.values()), "last": self.last}


def image(sid, at, n, path=None):
    """按字节偏移读取用户消息里的第 n 张 base64 图片。"""
    p = Path(path) if path else path_of(sid)
    if not p or not p.is_file():
        raise ValueError("找不到图片")
    with open(p, "rb") as f:
        f.seek(at)
        d = json.loads(f.readline())
    content = (d.get("message") or {}).get("content") or []
    imgs = [b for b in content if isinstance(b, dict) and b.get("type") == "image"]
    img = imgs[n]
    mime = img.get("mimeType") or ""
    if mime not in IMAGE_TYPES or not isinstance(img.get("data"), str):
        raise ValueError("不支持的图片")
    return mime, base64.b64decode(img["data"])


def status(sid):
    """最后一条有效消息是 user/toolResult 或 assistant 的 toolUse -> busy；否则 idle；文件还没生成 -> busy。"""
    p = path_of(sid)
    if not p or not p.is_file():
        return "busy"
    try:
        size = p.stat().st_size
    except OSError:
        return "busy"
    if size == 0:
        return "busy"
    # 末尾可能有很大的 toolResult，先看最后 256KB，找不到消息再扩大窗口
    for want in (262144, 4_194_304, size):
        try:
            with open(p, "rb") as f:
                start = max(0, size - want)
                f.seek(start)
                chunk = f.read()
        except OSError:
            return "idle"
        if not chunk.endswith(b"\n"):
            # 去掉末尾未写完的半行
            cut = chunk.rfind(b"\n")
            chunk = chunk[:cut + 1] if cut >= 0 else b""
        lines = chunk.splitlines()
        if start > 0 and lines:
            lines = lines[1:]  # 开头可能切在行中
        for line in reversed(lines):
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            if d.get("type") == "custom" and d.get("parentId") is None:
                continue
            if d.get("type") == "message":
                msg = d.get("message") or {}
                role = msg.get("role")
                if role in ("user", "toolResult"):
                    return "busy"
                if role == "assistant":
                    return "busy" if msg.get("stopReason") == "toolUse" else "idle"
        if start == 0:
            break
    return "busy"


def _load_models():
    auth_p = Path(ROOT) / "auth.json"
    store_p = Path(ROOT) / "models-store.json"
    st_auth = (auth_p.stat().st_mtime_ns, auth_p.stat().st_size) if auth_p.is_file() else None
    st_store = (store_p.stat().st_mtime_ns, store_p.stat().st_size) if store_p.is_file() else None
    stamp = (str(ROOT), st_auth, st_store)
    if _store_cache["stamp"] == stamp:
        return _store_cache
    # auth.json 只读键名，绝不读也不留任何凭据值
    auth_keys = set()
    if st_auth is not None:
        try:
            parsed = json.loads(auth_p.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                auth_keys = {str(k) for k in parsed.keys()}
        except (OSError, ValueError):
            auth_keys = set()
    models_out, windows, names = [], {}, {}
    if st_store is not None:
        try:
            store = json.loads(store_p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            store = {}
        if isinstance(store, dict):
            for prov, info in store.items():
                if not isinstance(info, dict) or not isinstance(info.get("models"), list):
                    continue
                for m in info["models"]:
                    if not isinstance(m, dict) or not m.get("id"):
                        continue
                    mid = str(m["id"])
                    full_id = f"{prov}/{mid}"
                    mname = str(m.get("name") or mid)
                    cw = int(m.get("contextWindow") or 0)
                    if cw > 0:
                        windows[full_id] = cw
                        windows.setdefault(mid, cw)
                    names[full_id] = mname
                    names.setdefault(mid, mname)
                    if prov in auth_keys:
                        models_out.append({"id": full_id, "name": mname})
    _store_cache.update(stamp=stamp, models=models_out, windows=windows, names=names)
    return _store_cache


def models():
    """返回 models-store.json 里、且 provider 在 auth.json 有登录的模型列表。"""
    return [dict(m) for m in _load_models()["models"]]


def context_window(model_spec):
    if not model_spec:
        return 0
    w = _load_models()["windows"]
    if model_spec in w:
        return w[model_spec]
    if "/" in model_spec:
        return w.get(model_spec.split("/", 1)[1], 0)
    return 0


def model_name(model_spec):
    if not model_spec:
        return ""
    n = _load_models()["names"]
    return n.get(model_spec) or (n.get(model_spec.split("/", 1)[1]) if "/" in model_spec else "") or model_spec


def default_model():
    """读取 settings.json 里的默认模型。"""
    p = Path(ROOT) / "settings.json"
    st = (p.stat().st_mtime_ns, p.stat().st_size) if p.is_file() else None
    stamp = (str(ROOT), st)
    if _settings_cache["stamp"] == stamp:
        return _settings_cache["default"]
    val = ""
    if st is not None:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                prov = str(d.get("defaultProvider") or "").strip()
                mod = str(d.get("defaultModel") or "").strip()
                if mod:
                    val = f"{prov}/{mod}" if prov and "/" not in mod else mod
        except (OSError, ValueError):
            val = ""
    _settings_cache.update(stamp=stamp, default=val)
    return val


def args(sid, skip, text="", model="", new=False, look=False):
    """新开和继续都用 pi --session-id <编号>；look 为侧聊只读，skip 时加 --approve。"""
    cmd = ["pi"]
    if sid:
        cmd += ["--session-id", sid]
    if look:
        cmd += ["--tools", "read,grep,find,ls"]
    elif skip:
        cmd.append("--approve")
    if model:
        cmd += ["--model", model]
    if text:
        cmd += ["--", text]
    return cmd


def _parse_etime(s):
    """解析 ps -o etime= 的 [[dd-]hh:]mm:ss 为秒数。"""
    s = s.strip()
    days = 0
    if "-" in s:
        d, s = s.split("-", 1)
        days = int(d)
    parts = [int(x) for x in s.split(":")]
    if len(parts) == 2:
        h, m, sec = 0, parts[0], parts[1]
    elif len(parts) == 3:
        h, m, sec = parts
    else:
        return 0
    return days * 86400 + h * 3600 + m * 60 + sec


def _header_cwd(path):
    try:
        with open(path, "rb") as f:
            line = f.readline(65536)
        d = json.loads(line)
        return str(d.get("cwd") or "") if isinstance(d, dict) and d.get("type") == "session" else ""
    except (OSError, ValueError):
        return ""


def _check_proc(r, allow_empty=True):
    rc = r.returncode if isinstance(r.returncode, int) else 0
    err = r.stderr.strip() if isinstance(r.stderr, str) else ""
    if rc == 0 or (allow_empty and rc == 1 and not err):
        return
    raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")


def running(strict=False):
    """查找在外部终端里运行的 pi 进程并匹配对应对话；不确定或出错返回 {}，strict=True 时抛错。"""
    if not Path(ROOT).exists():
        return {}
    if WIN:
        try:
            term_mod = sys.modules.get("term")
            web_pids = {int(t.proc.pid) for t in term_mod.alive() if getattr(t, "proc", None)} if term_mod and hasattr(term_mod, "alive") else set()
            procs_map, direct = {}, {}
            for p in osapi.procs():
                pid = p["pid"]
                if pid in web_pids:
                    continue
                name = (p.get("name") or "").lower()
                cmd = p.get("cmdline") or ""
                is_pi = name in ("pi.exe", "pi") or bool(re.search(r'(?:^|[\s"\\/])pi(?:\.(?:exe|cmd|bat|js|mjs))?(?:"|\s|$)', cmd, re.I))
                if not is_pi:
                    continue
                oneshot = bool(re.search(r"(?:^|\s)(?:-p|--print)(?:\s|=|$)", cmd))
                m_sid = re.search(r"(?:^|\s)--session-id(?:=|\s+)([0-9a-f-]{36})\b", cmd, re.I)
                if m_sid:
                    direct[m_sid[1].lower()] = (pid, oneshot)
                else:
                    procs_map[pid] = (p.get("start") or 0.0, oneshot)
            result = {}
            for sid, (pid, oneshot) in direct.items():
                result[sid] = {"tty": "??", "status": "busy" if oneshot else status(sid), "name": "", "pid": pid}
            if not procs_map:
                return result
            by_cwd = {}
            for pid in procs_map:
                c = osapi.cwd(pid)
                if c:
                    key = (osapi.win_norm(os.path.realpath(c)) or c).casefold()
                    by_cwd.setdefault(key, []).append(pid)
            unique = {c: pids[0] for c, pids in by_cwd.items() if len(pids) == 1}
            if not unique:
                return result
            by_dir_files = {}
            for sid, fp in session_files():
                hc = _header_cwd(fp)
                if not hc:
                    continue
                rc = (osapi.win_norm(os.path.realpath(hc)) or hc).casefold()
                if rc in unique:
                    try:
                        by_dir_files.setdefault(rc, []).append((fp.stat().st_mtime, sid))
                    except OSError:
                        continue
            for rc, pid in unique.items():
                start_ts, oneshot = procs_map[pid]
                cands = [(mt, sid) for mt, sid in by_dir_files.get(rc, ()) if start_ts <= 0 or mt >= start_ts - 2]
                if not cands:
                    continue
                _, sid = max(cands)
                result[sid] = {"tty": "??", "status": "busy" if oneshot else status(sid), "name": "", "pid": pid}
            return result
        except Exception:
            if strict:
                raise
            return {}
    try:
        term_mod = sys.modules.get("term")
        web_pids = {str(t.proc.pid) for t in term_mod.alive()} if term_mod and hasattr(term_mod, "alive") else set()
        now = time.time()
        pr = subprocess.run(["ps", "-axo", "pid=,tty=,etime=,comm=,command="], capture_output=True, text=True, errors="replace", timeout=10)
        if strict:
            _check_proc(pr, allow_empty=False)
        out = pr.stdout
        procs = {}
        direct = {}
        for line in out.splitlines():
            parts = line.split(None, 4)
            if len(parts) < 5:
                continue
            pid, tty, etime, comm, cmd = parts
            if pid in web_pids:
                continue
            if os.path.basename(comm) == "pi" or re.match(r"^(?:\S*/)?pi(?:\s|$)", cmd):
                oneshot = bool(re.search(r"(?:^|\s)(?:-p|--print)(?:\s|=|$)", cmd))
                if tty == "??" and not oneshot:
                    continue
                try:
                    start_ts = now - _parse_etime(etime)
                except ValueError:
                    continue
                m_sid = re.search(r"(?:^|\s)--session-id(?:=|\s+)([0-9a-f-]{36})\b", cmd, re.I)
                if m_sid:
                    direct[m_sid[1].lower()] = (pid, tty, oneshot)
                else:
                    procs[pid] = (tty, start_ts, oneshot)
        result = {}
        for sid, (p, tty, oneshot) in direct.items():
            result[sid] = {"tty": tty, "status": "busy" if oneshot else status(sid), "name": "", "pid": int(p)}
        if not procs:
            return result
        cwds = {}
        pid = ""
        lr = subprocess.run(["/usr/sbin/lsof", "-w", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(procs)],
                            capture_output=True, text=True, timeout=10)
        if strict:
            _check_proc(lr, allow_empty=True)
        lsof = lr.stdout
        for line in lsof.splitlines():
            if line[:1] == "p":
                pid = line[1:]
            elif line[:1] == "n" and pid:
                cwds[pid] = os.path.realpath(line[1:])
        by_cwd = {}
        for p, cwd in cwds.items():
            by_cwd.setdefault(cwd, []).append(p)
        # 同一目录有多个 pi 进程时不猜，直接跳过
        unique = {cwd: pids[0] for cwd, pids in by_cwd.items() if len(pids) == 1}
        if not unique:
            return result
        by_dir_files = {}
        for sid, fp in session_files():
            c = _header_cwd(fp)
            if not c:
                continue
            rc = os.path.realpath(c)
            if rc in unique:
                try:
                    mtime = fp.stat().st_mtime
                except OSError:
                    continue
                by_dir_files.setdefault(rc, []).append((mtime, sid))
        for rc, p in unique.items():
            tty, start_ts, oneshot = procs[p]
            cands = [(mt, sid) for mt, sid in by_dir_files.get(rc, ()) if mt >= start_ts - 2]
            if not cands:
                continue
            _, sid = max(cands)
            result[sid] = {"tty": tty, "status": "busy" if oneshot else status(sid), "name": "", "pid": int(p)}
        return result
    except Exception:
        if strict:
            raise
        return {}
