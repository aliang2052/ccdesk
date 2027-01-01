"""Codex 对话适配：只读查询它的索引库和内容库；归档、恢复、删除一律走官方命令。"""
import base64, contextlib, json, os, re, secrets, shlex, shutil, socket, sqlite3, struct, subprocess, sys, threading, time, tomllib, uuid
from datetime import datetime, timezone
from pathlib import Path

import agents, docs
import osapi

WIN = sys.platform == "win32"
HOME = Path.home()
ROOT = HOME / ".codex"
if WIN:
    ENV = dict(os.environ, PATH=f"{HOME}\\.local\\bin;" + os.environ.get("PATH", ""))
else:
    ENV = dict(os.environ, PATH=f"{HOME}/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:" + os.environ.get("PATH", ""))
IMAGE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
LIVE = "archived=0 and source not like '{%' and coalesce(thread_source,'') not in ('subagent','guardian_review','tui_side_chat')"
_rows = {}
_subs = {"stamp": None, "by_parent": {}}


def _state_stamp():
    files = sorted(ROOT.glob("state_*.sqlite"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    if not files:
        return None
    f = files[-1]
    try:
        st = f.stat()
        wal = Path(str(f) + "-wal")
        wst = wal.stat() if wal.exists() else None
        return (str(f), st.st_mtime_ns, st.st_size, wst.st_mtime_ns if wst else 0, wst.st_size if wst else 0)
    except OSError:
        return None


def subagents(parent_sid=None):
    """读取 state_*.sqlite 中 Codex 自己派出的子任务，只读打开并按文件时间戳缓存。"""
    stamp = _state_stamp()
    if stamp is None:
        return [] if parent_sid else {}
    if _subs["stamp"] != stamp:
        by_parent = {}
        try:
            rows = query(
                "state",
                "select id, coalesce(updated_at_ms, updated_at*1000), nullif(recency_at_ms,0),"
                " coalesce(created_at_ms, created_at*1000), cwd, name, title, source, rollout_path, archived"
                " from threads where source like '{\"subagent\"%'",
            )
            for sid, upd, recent, created, cwd, name, title, source, rollout, archived in rows:
                try:
                    src = json.loads(source)
                except (ValueError, TypeError):
                    continue
                if not isinstance(src, dict):
                    continue
                sub = src.get("subagent")
                spawn = sub.get("thread_spawn") if isinstance(sub, dict) else None
                if not isinstance(spawn, dict):
                    continue
                parent = spawn.get("parent_thread_id")
                if not isinstance(parent, str) or not parent or parent == sid:
                    continue
                nick = spawn.get("agent_nickname") if isinstance(spawn.get("agent_nickname"), str) else ""
                by_parent.setdefault(parent, []).append({
                    "id": sid,
                    "parent": parent,
                    "nickname": nick.strip(),
                    "name": (name or "").strip(),
                    "title": (title or "").strip(),
                    "cwd": cwd or "",
                    "rollout": rollout or "",
                    "start": iso(created),
                    "at": iso(recent or upd),
                    "archived": bool(archived),
                })
            _subs.update(stamp=stamp, by_parent=by_parent)
        except sqlite3.Error:
            pass
    bp = _subs["by_parent"]
    if parent_sid is not None:
        return [dict(x) for x in bp.get(parent_sid, ())]
    return {k: [dict(x) for x in v] for k, v in bp.items()}


def subagent_counts_cached():
    """纯内存读取已缓存的 Codex 子任务 ID 映射，不扫文件不查库。"""
    return {k: [x["id"] for x in v] for k, v in _subs["by_parent"].items()}


def db(name):
    """只读打开。没有进程在用时库里没有 -shm，普通只读会失败，此时内容是静止的，可按不可变文件读。"""
    files = sorted(ROOT.glob(name + "_*.sqlite"), key=lambda p: int(re.sub(r"\D", "", p.stem) or 0))
    if not files:
        raise sqlite3.OperationalError("没有找到 Codex 的数据")
    f = files[-1]
    try:
        if WIN:
            c = sqlite3.connect(f.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
        else:
            c = sqlite3.connect(f"file:{f}?mode=ro", uri=True, timeout=2)
        c.execute("select 1 from sqlite_master limit 1").fetchone()
        return c
    except sqlite3.OperationalError:
        wal = Path(str(f) + "-wal")
        if wal.exists() and wal.stat().st_size:
            raise
        if WIN:
            return sqlite3.connect(f.resolve().as_uri() + "?immutable=1", uri=True, timeout=2)
        return sqlite3.connect(f"file:{f}?immutable=1", uri=True, timeout=2)


def query(name, sql, args=()):
    c = db(name)
    try:
        return c.execute(sql, args).fetchall()
    finally:
        c.close()


def iso(ms):
    return datetime.fromtimestamp((ms or 0) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def user_text(content):
    parts = []
    for p in content or []:
        if p.get("type") == "text":
            parts.append(p.get("text") or "")
        elif p.get("type") == "skill":
            parts.append("$" + (p.get("name") or ""))
    t = "\n".join(parts).strip()
    if t.startswith("<heartbeat>"):
        return ""  # 定时任务自动触发，不是你说的话
    m = re.search(r"^## My request[^\n]*:\s*\n(.*)", t, re.S | re.M)  # 桌面 App 会在前面附上文件清单
    return (m[1] if m else t).strip()


def reply_text(t):
    """定时任务的回复包在 <heartbeat> 里，只留正文。"""
    m = re.search(r"<message>(.*?)</message>", t or "", re.S) if (t or "").lstrip().startswith("<heartbeat>") else None
    return m[1].strip() if m else t or ""


def pictures(content):
    return [p for p in content or [] if p.get("type") in ("localImage", "image")]


def scan(blank):
    """返回 {编号: 摘要}；只重算有更新的对话。读库失败时沿用上次结果。"""
    try:
        c = db("state")
        try:
            cols = {r[1] for r in c.execute("pragma table_info(threads)").fetchall()}
            m_col = "model" if "model" in cols else "''"
            e_col = "reasoning_effort" if "reasoning_effort" in cols else "''"
            found = c.execute(
                "select id, coalesce(updated_at_ms, updated_at*1000), nullif(recency_at_ms,0), coalesce(created_at_ms, created_at*1000),"
                f" cwd, name, title, source, thread_source, rollout_path, {m_col}, {e_col} from threads where {LIVE}"
            ).fetchall()
        finally:
            c.close()
        stale = [r for r in found if r[0] not in _rows or _rows[r[0]]["upd"] != (r[1], r[5], r[10], r[11])]
        if stale:
            h = db("thread_history")
            try:
                for r in stale:
                    _rows[r[0]] = summary(h, r, blank())
            finally:
                h.close()
        for sid in set(_rows) - {r[0] for r in found}:
            del _rows[sid]
        subagents()
    except sqlite3.Error:
        pass
    try:  # 换模型不算更新，所以每次都看；旧版本的库没有这两列
        for sid, model, effort in query("state", f"select id, model, reasoning_effort from threads where {LIVE}"):
            if sid in _rows:
                _rows[sid].update(model=model or "", effort=effort or "")
    except sqlite3.Error:
        pass
    return _rows


def context(path):
    """记录末尾最近一次的 (已用, 上限)，单位 token。"""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            for want in (65536, 2_000_000):
                f.seek(max(0, size - want))
                for line in reversed(f.read().split(b"\n")):
                    if b'"token_count"' in line and b"last_token_usage" in line:
                        try:
                            d = json.loads(line)["payload"]["info"]
                            return d["last_token_usage"]["input_tokens"], d.get("model_context_window") or 0
                        except (ValueError, KeyError, TypeError):
                            continue
                if size <= want:
                    break
    except (OSError, TypeError):
        pass
    return 0, 0


_unpacking = set()


def old_context(sid):
    """旧对话的记录已被 Codex 压缩存放，只在打开它时到后台解压读一次。"""
    s = _rows.get(sid)
    if not s or s["ctx"] or sid in _unpacking:
        return
    _unpacking.add(sid)

    def run():
        try:
            path = query("state", "select rollout_path from threads where id=?", (sid,))[0][0] + ".zst"
            if not os.path.exists(path):
                return
            if WIN:
                p = subprocess.Popen(["zstd", "-dcq", path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV, **osapi.nowindow_kw())
            else:
                p = subprocess.Popen(["zstd", "-dcq", path], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ENV)
            clock = threading.Timer(60, p.kill)
            clock.start()
            last = None
            for line in p.stdout:
                if b'"token_count"' in line[:400] and b"last_token_usage" in line:
                    last = line
            p.wait()
            clock.cancel()
            if last and not p.returncode:
                d = json.loads(last)["payload"]["info"]
                s["ctx"], s["max"] = d["last_token_usage"]["input_tokens"], d.get("model_context_window") or 0
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, IndexError):
            pass
    threading.Thread(target=run, daemon=True).start()


def summary(h, r, s):
    sid, upd, recent, created, cwd, name, title, source, origin, rollout, mod, eff = r
    for (j,) in h.execute("select item_json from thread_items where thread_id=? and item_type='userMessage' order by rollout_ordinal", (sid,)):
        content = json.loads(j).get("content")
        t = user_text(content) or ("[图]" if pictures(content) else "")
        if t:
            s["turns"] += 1
            s["first"] = s["first"] or t[:600]
            s["prompt"] = t[:600]
            s["search"] = (s["search"] + "\n" + t[:2000].lower())[-40000:]
            docs.note(s, t)
    last = h.execute("select substr(json_extract(item_json,'$.text'),1,1500) from thread_items where thread_id=? and item_type='agentMessage'"
                     " order by rollout_ordinal desc limit 1", (sid,)).fetchone()
    s["ctx"], s["max"] = context(rollout)
    s.update(upd=(upd, name, mod, eff), title=name or "", reply=reply_text(last and last[0]), ts=iso(recent or upd), start=iso(created), cwds=[cwd],
             first=s["first"] or (title or "")[:600], auto=source == "exec" or origin == "automation",
             model=mod or "", effort=eff or "")
    return s


class Unsure(Exception):
    pass


def sure(sid, archived=None):
    """查询对话是否存在及归档状态；读库失败时抛 Unsure，与“没有这个对话”(None) 区分。"""
    try:
        r = query("state", "select archived, cwd from threads where id=?", (sid,))
    except (sqlite3.Error, OSError) as e:
        raise Unsure("暂时读不到 Codex 的记录，稍后再试") from e
    return r[0] if r and (archived is None or bool(r[0][0]) == archived) else None


def exists(sid, archived=None):
    try:
        return sure(sid, archived)
    except Unsure:
        return None


ITEMS = """select rollout_ordinal, turn_id, item_type, created_at_ms, coalesce(completed_at_ms, created_at_ms), updated_at_ordinal,
 case item_type
  when 'userMessage' then item_json when 'agentMessage' then item_json when 'plan' then item_json when 'fileChange' then item_json
  when 'commandExecution' then json_extract(item_json,'$.command')
  when 'mcpToolCall' then json_array(json_extract(item_json,'$.server'), json_extract(item_json,'$.tool'), json_extract(item_json,'$.arguments.title'))
  when 'webSearch' then json_extract(item_json,'$.query') when 'imageView' then json_extract(item_json,'$.path')
  when 'imageGeneration' then json_extract(item_json,'$.savedPath') when 'dynamicToolCall' then json_extract(item_json,'$.tool')
  when 'collabAgentToolCall' then json_extract(item_json,'$.tool') end
 from thread_items where thread_id=? and updated_at_ordinal>? and item_type not in ('reasoning','sleep','subAgentActivity','functionCallOutput')"""


_bases = {}
BIG_LOG = 30_000_000  # 日志超过这么大就在后台算用量


def bases(sid):
    """分出来的对话只存新内容，记录开头写着接在哪个对话的第几条之后。返回 [(前面的对话, 到第几条为止, 到第几个字节为止)]，由近到远。"""
    got = _bases.get(sid)
    if got is not None:
        return got
    got, cur, cap = [], sid, None
    while len(got) < 20:
        try:
            path = query("state", "select rollout_path from threads where id=?", (cur,))[0][0]
            if os.path.exists(path):
                with open(path, "rb") as f:
                    line = f.readline()
            else:
                with unzstd(path + ".zst", 0) as f:
                    line = f.readline()
            base = json.loads(line)["payload"].get("history_base")
        except (OSError, sqlite3.Error, IndexError, KeyError, TypeError, ValueError, AttributeError):
            if cur == sid:
                return got  # 记录还没写好，下次再看
            break
        if not isinstance(base, dict) or not isinstance(base.get("thread_id"), str) or not isinstance(base.get("end_ordinal_exclusive"), int):
            break
        cap = base["end_ordinal_exclusive"] if cap is None else min(cap, base["end_ordinal_exclusive"])
        cur = base["thread_id"]
        if cur == sid or any(cur == x[0] for x in got):
            break
        got.append((cur, cap, base.get("end_byte_offset") or 0))
    _bases[sid] = got
    return got


def holder(sid, at):
    """第 at 条实际存在哪个对话里。"""
    for base, end, _ in bases(sid):
        if at >= end:
            break
        sid = base
    return sid


def user_items(sid):
    """这个对话里你说过的话（含分支之前的），按先后。"""
    sql = "select rollout_ordinal, turn_id, item_json from thread_items where thread_id=? and item_type='userMessage' order by rollout_ordinal"
    out = {x[0]: x for x in query("thread_history", sql, (sid,))}
    for base, end, _ in bases(sid):
        out.update({x[0]: x for x in query("thread_history", sql, (base,)) if x[0] < end and x[0] not in out})
    return [out[k] for k in sorted(out)]


class CodexChat:
    """按编号从内容库取条目，只取有更新的；内容块变了才给新的 rev。"""

    def __init__(self, sid):
        self.sid, self.path, self.offset, self.log, self.now = sid, None, 0, None, None
        self.epoch, self.rev, self.blocks, self.items, self.upto = secrets.token_hex(6), 0, [], {}, -1
        self._u_offset, self._u_ino, self._u_cur_turn, self._u_last_total = 0, None, "", None
        self._u_by_turn, self._u_zst_done = {}, False
        self.before, self._joined, self._u_job = {}, False, None  # 分支之前那段每轮的用量；前面的内容接上没有；后台算用量的任务

    def _parse_usage_line(self, line):
        head = line[:400]
        is_turn = b'"turn_context"' in head or b'"task_started"' in head
        is_tc = not is_turn and b'"token_count"' in head and b'"info"' in line
        if not is_turn and not is_tc:
            return False
        try:
            d = json.loads(line)
        except ValueError:
            return False
        if not isinstance(d, dict):
            return False
        pl = d.get("payload")
        if not isinstance(pl, dict):
            return False
        if d.get("type") == "turn_context" and pl.get("turn_id"):
            self._u_cur_turn = str(pl["turn_id"])
            return False
        if d.get("type") == "event_msg" and pl.get("type") == "task_started" and pl.get("turn_id"):
            self._u_cur_turn = str(pl["turn_id"])
            return False
        if is_tc and pl.get("type") == "token_count":
            info = pl.get("info")
            if not isinstance(info, dict):
                return False
            tu = info.get("total_token_usage")
            lu = info.get("last_token_usage")
            if not isinstance(tu, dict) or not isinstance(lu, dict):
                return False
            tot = tu.get("total_tokens")
            if tot is None or tot == self._u_last_total:
                return False
            self._u_last_total = tot
            inp = max(0, int(lu.get("input_tokens") or 0))
            cached = max(0, int(lu.get("cached_input_tokens") or 0))
            write = max(0, int(lu.get("cache_write_input_tokens") or 0))
            out_t = max(0, int(lu.get("output_tokens") or 0))
            lu_tot = int(lu.get("total_tokens") or 0)
            if write > 0 and lu_tot == inp + write + out_t:
                fresh = max(0, inp - cached)
            else:
                fresh = max(0, inp - cached - write)
            in_val = fresh + write
            if in_val + out_t + cached > 0 and self._u_cur_turn:
                acc = self._u_by_turn.setdefault(self._u_cur_turn, [0, 0, 0])
                acc[0] += in_val
                acc[1] += out_t
                acc[2] += cached
                return True
        return False

    def _update_usage(self):
        changed = False
        try:
            if not self.log:
                hit = query("state", "select rollout_path from threads where id=?", (self.sid,))
                self.log = hit[0][0] if hit else None
        except (sqlite3.Error, IndexError, TypeError):
            return False
        if not self.log:
            return False
        try:
            if os.path.exists(self.log):
                st = os.stat(self.log)
                if st.st_ino != self._u_ino or st.st_size < self._u_offset:
                    self._u_offset, self._u_ino, self._u_cur_turn, self._u_last_total = 0, st.st_ino, "", None
                    self._u_by_turn.clear()
                    changed = True
                if st.st_size == self._u_offset:
                    return changed
                with open(self.log, "rb") as f:
                    f.seek(self._u_offset)
                    for line in f:
                        if not line.endswith(b"\n"):
                            break
                        self._u_offset += len(line)
                        if self._parse_usage_line(line):
                            changed = True
            elif not self._u_zst_done and os.path.exists(self.log + ".zst"):
                self._u_zst_done = True
                with unzstd(self.log + ".zst", 0) as f:
                    for line in f:
                        if self._parse_usage_line(line):
                            changed = True
        except OSError:
            pass
        return changed

    def join(self):
        """接上分支之前的内容，只做一次。"""
        self._joined = True
        for base, end, _ in bases(self.sid):
            for o, turn, kind, start, stop, _, data in query("thread_history", ITEMS, (base, -1)):
                if o < end:
                    self.items[o] = (turn, kind, iso(start), iso(stop), self.compact(kind, data, o))

    def _usage_before(self):
        own, self._u_by_turn = self._u_by_turn, self.before
        for base, _, size in reversed(bases(self.sid)):
            try:
                with open(query("state", "select rollout_path from threads where id=?", (base,))[0][0], "rb") as f:
                    left = size
                    for line in f:
                        left -= len(line)
                        if left < 0:
                            break
                        self._parse_usage_line(line)
            except (OSError, sqlite3.Error, IndexError, TypeError):
                pass
        self._u_by_turn, self._u_cur_turn, self._u_last_total = own, "", None

    def usage(self):
        """每轮用量。日志很大时（有的近 1 GB）放到后台读，读完再补上，不耽误先看内容。"""
        job = self._u_job
        if job == "done":
            return self._update_usage()
        if job is None:
            try:
                path = query("state", "select rollout_path from threads where id=?", (self.sid,))[0][0]
                big = (os.path.getsize(path) if os.path.exists(path) else BIG_LOG) + sum(x[2] for x in bases(self.sid))
            except (OSError, sqlite3.Error, IndexError, TypeError):
                return False
            side = CodexChat(self.sid)

            def run():
                side._usage_before()
                side._update_usage()
            if big < BIG_LOG:
                run()
            else:
                t = threading.Thread(target=run, daemon=True)
                t.start()
                self._u_job = (side, t)
                return False
        else:
            side, t = job
            if t.is_alive():
                return False
        for k in ("log", "before", "_u_offset", "_u_ino", "_u_cur_turn", "_u_last_total", "_u_by_turn", "_u_zst_done"):
            setattr(self, k, getattr(side, k))
        self._u_job = "done"
        return True

    def update(self):
        fresh_join = not self._joined
        if fresh_join:
            self.join()
        rows = query("thread_history", ITEMS, (self.sid, self.upto))
        u_changed = self.usage()
        if not rows and not u_changed and not (fresh_join and self.items):
            return
        for o, turn, kind, start, end, upd, data in rows:
            self.items[o] = (turn, kind, iso(start), iso(end), self.compact(kind, data, o))
            self.upto = max(self.upto, upd)
        fresh = self.build([self.items[o] for o in sorted(self.items)], {**self.before, **self._u_by_turn})
        if len(fresh) < len(self.blocks):
            self.epoch, self.blocks = secrets.token_hex(6), []
        for i, b in enumerate(fresh):
            old = self.blocks[i] if i < len(self.blocks) else None
            if old and {k: v for k, v in old.items() if k not in ("i", "rev")} == b:
                fresh[i] = old
            else:
                self.rev += 1
                fresh[i] = dict(b, i=i, rev=self.rev)
        self.blocks = fresh

    def doing(self):
        '''内容库要等动作做完才写；流水日志在开始时就写，从它的末尾看正在跑什么、这一轮输出了多少。'''
        try:
            if not self.log:
                self.log = query("state", "select rollout_path from threads where id=?", (self.sid,))[0][0]
            size = os.stat(self.log).st_size
            if self.now and self.now[0] == size:
                return self.now[1]
            with open(self.log, "rb") as f:
                f.seek(max(0, size - 400_000))
                lines = f.read().split(b"\n")
        except (OSError, IndexError, TypeError, sqlite3.Error):
            return None
        calls, total, base, last = {}, 0, 0, ""
        for line in lines:
            if not any(x in line[:400] for x in (b"_call", b"token_count", b"task_started")):
                continue
            try:
                d = json.loads(line)
                p, kind = d["payload"], d["payload"].get("type") or ""
                last = d.get("timestamp") or last
                if kind == "task_started":
                    calls, base = {}, total
                elif kind.endswith("_call_output"):
                    calls.pop(p.get("call_id"), None)
                elif kind.endswith("_call") and p.get("call_id"):
                    calls[p["call_id"]] = [*self.label(p), last]
                elif kind == "token_count" and p.get("info"):
                    total = p["info"]["total_token_usage"]["output_tokens"]
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        tools = list(calls.values())
        out = {"tool": tools[-1] if tools else None, "tools": len(tools), "out": max(0, total - base) if base or size <= 400_000 else 0, "last": last}
        self.now = (size, out)
        return out

    @staticmethod
    def label(p):
        raw = p.get("arguments") or p.get("input") or p.get("action") or ""
        raw = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False)
        if "apply_patch" in (p.get("name") or "") or "*** Begin Patch" in raw:
            m = re.search(r"\*\*\* (?:Update|Add|Delete) File: ([^\n\\]+)", raw)
            return "修改", (m[1] if m else "").replace(str(HOME), "~")
        m = re.search(r'"?(?:cmd|command)"?\s*:\s*(?:\[.*?)?"((?:[^"\\]|\\.)*)"', raw)
        if m:
            return "运行命令", re.sub(r"\s+", " ", m[1].replace('\\"', '"').replace("\\n", " ")).replace(str(HOME), "~")[:300]
        return p.get("name") or "工具", ""

    @staticmethod
    def compact(kind, data, o):
        if kind == "userMessage":
            c = json.loads(data).get("content")
            return user_text(c), [[o, n] for n in range(len(pictures(c)))]
        if kind == "agentMessage":
            d = json.loads(data)
            return reply_text(d.get("text")), d.get("phase")
        if kind == "plan":
            return json.loads(data).get("text") or "", "final_answer"
        if kind == "imageGeneration":
            return [[o, 0]] if data else []
        short = lambda t: (t or "").replace(str(HOME), "~")[:300]
        if kind == "commandExecution":
            m = re.match(r"^\S*/(?:zsh|bash|sh) -l?c (['\"]?)(.*)\1$", data or "", re.S)
            return "运行命令", short(m[2] if m else data)
        if kind == "fileChange":
            return "修改", short("、".join(c.get("path", "") for c in json.loads(data).get("changes") or []))
        if kind == "mcpToolCall":
            server, tool, title = json.loads(data)
            return f"{server} · {tool}", short(title if isinstance(title, str) else "")
        return {"webSearch": "搜索网页", "imageView": "查看图片", "collabAgentToolCall": "子任务"}.get(kind, "工具"), short(data)

    @staticmethod
    def build(items, usage_by_turn=None):
        out, last = [], ""
        last_text_by_turn = {}

        def step(kind, text, detail, start, end):
            if not out or out[-1]["k"] != "steps":
                out.append({"k": "steps", "items": [], "start": last or start, "end": end})
            out[-1]["items"].append([kind, text, detail])
            out[-1]["end"] = max(out[-1]["end"], end)

        for n, (turn, kind, start, end, v) in enumerate(items):
            if kind == "userMessage":
                if v[0] or v[1]:
                    b = {"k": "user", "text": v[0], "images": v[1], "ts": start}
                    if turn:
                        b["at"] = str(turn)
                    out.append(b)
            elif kind in ("agentMessage", "plan"):
                text, phase = v
                if phase is None:  # 旧版本没有标记：同一轮后面还有动作的算过程，否则算回复
                    after = items[n + 1] if n + 1 < len(items) else None
                    phase = "commentary" if after and after[0] == turn and after[1] not in ("userMessage", "contextCompaction") else "final_answer"
                if text.strip():
                    if phase == "commentary":
                        step("text", text, "", start, end)
                    else:
                        out.append({"k": "text", "text": text, "ts": end})
                        if turn:
                            last_text_by_turn[str(turn)] = len(out) - 1
            elif kind == "imageGeneration":
                if v:
                    out.append({"k": "image", "images": v, "ts": end})
            elif kind == "contextCompaction":
                out.append({"k": "note", "text": "前面的内容已压缩，对话从这里继续"})
            elif kind in ("enteredReviewMode", "exitedReviewMode"):
                continue
            else:
                step("tool", v[0], v[1], start, end)
            last = end
        if usage_by_turn:
            for turn, idx in last_text_by_turn.items():
                u = usage_by_turn.get(turn)
                if u and (u[0] + u[1] + u[2]) > 0:
                    out[idx]["usage"] = {"in": u[0], "out": u[1], "cache": u[2]}
        return out


def data_url(u):
    m = re.match(r"data:(image/[\w.+-]+);base64,(.*)", u or "", re.S)
    if not m or m[1] not in IMAGE.values():
        raise ValueError("不支持的图片")
    return m[1], base64.b64decode(m[2])


@contextlib.contextmanager
def unzstd(path, start):
    """打开压缩的旧日志并跳到 start。Python 3.14 自带解压，更早的版本借 Node（22.15 以上）。"""
    try:
        from compression import zstd
    except ImportError:
        zstd = None
    if zstd:
        with zstd.open(path, "rb") as f:
            f.seek(start)
            yield f
        return
    if WIN:
        node = shutil.which("node", path=ENV["PATH"])
        if not node:
            raise OSError("没有可用的解压工具")
        code = "require('fs').createReadStream(process.argv[1]).pipe(require('zlib').createZstdDecompress()).pipe(process.stdout)"
        p = subprocess.Popen([node, "-e", code, path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **osapi.nowindow_kw())
    else:
        nodes = sorted(Path(HOME).glob(".nvm/versions/node/v*/bin/node"), key=lambda p: [int(x) for x in re.findall(r"\d+", p.parts[-3])])
        node = str(nodes[-1]) if nodes else shutil.which("node", path=ENV["PATH"])
        if not node:
            raise OSError("没有可用的解压工具")
        code = "require('fs').createReadStream(process.argv[1]).pipe(require('zlib').createZstdDecompress()).pipe(process.stdout)"
        p = subprocess.Popen([node, "-e", code, path], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while start > 0:
            got = p.stdout.read(min(start, 1 << 20))
            if not got:
                break
            start -= len(got)
        yield p.stdout
    finally:
        p.kill()
        p.stdout.close()
        p.wait()


def from_rollout(sid, at, n):
    """原图文件已被清理时，从对话日志里取副本。按这一轮的起始位置定位，不从头扫。"""
    path = Path(query("state", "select rollout_path from threads where id=?", (sid,))[0][0])
    start = query("thread_history", "select t.rollout_byte_offset from thread_items i join thread_turns t on t.thread_id=i.thread_id and t.turn_id=i.turn_id"
                                    " where i.thread_id=? and i.rollout_ordinal=?", (sid, at))[0][0] or 0
    if path.exists():
        f = path.open("rb")
    else:
        f = unzstd(str(path) + ".zst", start)
        start = None
    best = None
    with f as f:
        if start is not None:
            f.seek(start)
        for count, line in enumerate(f):
            if count > 20000:
                break
            if b'"ordinal"' in line[:120]:
                m = re.search(rb'"ordinal":\s*(\d+)', line[:120])
                if m and int(m[1]) > at:
                    break
            if b'"input_image"' not in line or b'"role":"user"' not in line.replace(b'": "', b'":"')[:600]:
                continue
            shots = [c.get("image_url") for c in json.loads(line)["payload"].get("content") or [] if c.get("type") == "input_image"]
            if len(shots) > n:
                best = shots[n]
    return data_url(best)


def image(sid, at, n):
    """图片路径取自 Codex 自己的记录，不接受网页传入的路径。"""
    sid = holder(sid, at)
    kind, j = query("thread_history", "select item_type, item_json from thread_items where thread_id=? and rollout_ordinal=?", (sid, at))[0]
    d = json.loads(j)
    if kind == "imageGeneration":
        path = d["savedPath"]
    else:
        p = pictures(d.get("content"))[n]
        if p["type"] == "image":
            return data_url(p.get("url"))
        path = p["path"]
    p = Path(path)
    if not p.is_absolute():
        p = Path(exists(sid)[1]) / p
    if kind == "userMessage" and not p.is_file():
        return from_rollout(sid, at, n)
    if p.suffix.lower() not in IMAGE or p.stat().st_size > 60_000_000:
        raise ValueError("不支持的图片")
    return IMAGE[p.suffix.lower()], p.read_bytes()


def _check_proc(r, allow_empty=True):
    rc = r.returncode if isinstance(r.returncode, int) else 0
    err = r.stderr.strip() if isinstance(r.stderr, str) else ""
    if rc == 0 or (allow_empty and rc == 1 and not err):
        return
    raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")


def running(strict=False, *, sid=None, cached=False):
    """正在打开的对话都有写入锁。锁在桌面 App、后台服务或终端进程手里，后台服务代管的要再对应到终端窗口。"""
    if not ROOT.exists():
        return {}
    if WIN:
        ldir = ROOT / "thread-writer-locks"
        if not ldir.is_dir():
            return {}
        try:
            held = osapi.lock_holders(ldir, strict, sid, cached)
            holder = {Path(lp).stem: int(hpids[0]) for lp, hpids in held.items() if hpids}
            if not holder:
                return {}
            pmap = {x["pid"]: x for x in osapi.procs()}
            try:
                states = dict(query("thread_history", "select thread_id, status from thread_turns where (thread_id, rollout_ordinal) in"
                                    " (select thread_id, max(rollout_ordinal) from thread_turns where thread_id in (%s) group by 1)" % ",".join("?" * len(holder)), tuple(holder)))
            except sqlite3.Error:
                states = {}  # 历史库版本不符也不能丢掉已经查到的占用。
            result = {}
            for sid, pid in holder.items():
                info = pmap.get(pid) or {}
                cmd = info.get("cmdline") or info.get("exe") or info.get("name") or ""
                app = "ChatGPT" in cmd or "Codex.exe" in (info.get("name") or "")
                is_exec = bool(re.search(r"(?:^|\s)exec(?:\s|$)", cmd))
                st = "busy" if is_exec or states.get(sid) == "inProgress" else "idle"
                result[sid] = {"tty": "??", "near": [], "app": app, "status": st, "name": "", "pid": pid}
            return result
        except (OSError, sqlite3.Error, RuntimeError):
            if strict:
                raise
            return {}
    try:
        r = subprocess.run(["/usr/sbin/lsof", "-w", "-c", "codex", "-a", "-d", "0-9999", "-Fpn"], capture_output=True, text=True, timeout=10)
        if strict:
            _check_proc(r, allow_empty=True)
        out = r.stdout
        holder, pid = {}, ""
        for line in out.splitlines():
            if line[:1] == "p":
                pid = line[1:]
            else:
                m = re.search(r"/thread-writer-locks/([0-9a-f-]{36})\.lock$", line)
                if m:
                    holder[m[1]] = pid
        if not holder:
            return {}
        pr = subprocess.run(["ps", "-axo", "pid=,tty=,command="], capture_output=True, text=True, errors="replace", timeout=10)
        if strict:
            _check_proc(pr, allow_empty=False)
        procs = {}
        for line in pr.stdout.splitlines():
            p = line.split(None, 2)
            if len(p) == 3 and (p[0] in holder.values() or p[1] != "??" and re.match(r"(\S*/)?codex( |$)", p[2])):
                procs[p[0]] = (p[1], p[2])
        tuis = {p: v for p, v in procs.items() if v[0] != "??"}
        dirs = {}
        if tuis:
            lr = subprocess.run(["/usr/sbin/lsof", "-w", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(tuis)], capture_output=True, text=True, timeout=10)
            if strict:
                _check_proc(lr, allow_empty=True)
            pid = ""
            for line in lr.stdout.splitlines():
                if line[:1] == "p":
                    pid = line[1:]
                elif line[:1] == "n":
                    dirs[pid] = line[1:]
        states = dict(query("thread_history", "select thread_id, status from thread_turns where (thread_id, rollout_ordinal) in"
                            " (select thread_id, max(rollout_ordinal) from thread_turns where thread_id in (%s) group by 1)" % ",".join("?" * len(holder)), tuple(holder)))
        web_named, web_pids = {}, set()
        term_mod = sys.modules.get("term")
        if term_mod and hasattr(term_mod, "alive"):
            for t in term_mod.alive():
                if getattr(t, "kind", "") != "codex":
                    continue
                wp = str(getattr(getattr(t, "proc", None), "pid", "") or "")
                if not wp:
                    continue
                web_pids.add(wp)
                if getattr(t, "known", False) and getattr(t, "sid", ""):
                    web_named[t.sid] = wp
        named = {sid: p for sid in holder for p, v in tuis.items() if sid in v[1]}
        for sid, wp in web_named.items():
            if sid in holder and wp in tuis:
                named[sid] = wp
        claimed = set(named.values()) | web_pids
        here_map, daemon_sids = {}, set()
        for sid, p in holder.items():
            tty, cmd = procs.get(p, ("??", ""))
            if tty == "??" and "ChatGPT.app" not in cmd and "Codex.app" not in cmd and not re.search(r"(?:^|\s)exec(?:\s|$)", cmd):
                daemon_sids.add(sid)
                here_map[sid] = (exists(sid) or (0, ""))[1]
        result = {}
        for sid, p in holder.items():
            tty, cmd = procs.get(p, ("??", ""))
            near = []
            app = "ChatGPT.app" in cmd or "Codex.app" in cmd
            is_exec = bool(re.search(r"(?:^|\s)exec(?:\s|$)", cmd))
            daemon_held = sid in daemon_sids
            owner_pid = p
            if daemon_held:
                here = here_map.get(sid, "")
                free = [q for q in tuis if q not in claimed and dirs.get(q) == here]
                rivals = [x for x in daemon_sids if x not in named and here_map.get(x, "") == here]
                if sid not in named and not free:
                    continue  # 终端已关（或同目录仅剩网页已接管的进程），只是后台服务还没放开锁
                q = named.get(sid) or (free[0] if len(free) == 1 and len(rivals) == 1 else None)
                tty = tuis[q][0] if q else "??"
                if q:
                    owner_pid = q
                near = [] if sid in named else [tuis[x][0] for x in free]  # 只是目录对得上，要看过画面才能确定
            st = "busy" if is_exec or states.get(sid) == "inProgress" else "idle"
            result[sid] = {"tty": tty, "near": near, "app": app, "exec": is_exec, "daemon": daemon_held, "status": st, "name": "", "pid": int(owner_pid)}
        return result
    except (OSError, sqlite3.Error, subprocess.TimeoutExpired, RuntimeError):
        if strict:
            raise
        return {}


def command(sid, skip, first="", images=(), model="", effort=""):
    """first 是已经写好引号的第一句话（shell 片段）。"""
    return shlex.join(args(sid, skip, "", images, model=model, effort=effort)) + (" -- " + first if first else "")


def args(sid, skip, text="", images=(), model="", effort="", look=False, cd=""):
    """look：只看不改（侧聊用），放进只读沙箱，也不逐个来问。cd：切换工作目录。"""
    pics = [x for p in images for x in ("-i", p)]
    extra = []
    if model:
        extra += ["-m", model]
    if effort:
        extra += ["-c", f'model_reasoning_effort="{effort}"']
    if cd:
        extra += ["-C", cd]
    perm = ["-s", "read-only", "-a", "never"] if look else (["--dangerously-bypass-approvals-and-sandbox"] if skip else [])
    return ["codex", *(["resume", sid] if sid else []), *perm, *extra, *pics, *(["--", text] if text else [])]


def daemon():
    """Codex 命令行平时会接到本机的后台服务上跑，真正干活的是后台那个版本，往往比命令行新。返回它的程序路径，没有就是空的。"""
    exe = ROOT / "packages/app-server-daemon/current/bin/codex"
    if WIN or not exe.exists():
        return ""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(1)
        s.connect(os.path.realpath(ROOT / "app-server-control/app-server-control.sock"))
        return str(exe)
    except OSError:
        return ""
    finally:
        s.close()


def wake_daemon():
    """后台服务没开就先开好：平时直接运行 codex 时它也会自己开。"""
    if WIN or daemon() or not (ROOT / "packages/app-server-daemon/current/bin/codex").exists():
        return daemon()
    try:
        subprocess.run(agents.argv("codex", ["codex", "app-server", "daemon", "start"]), stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return daemon()


def ask_daemon(method, params, limit=5):
    """向后台服务发一个请求（本机套接字上的 WebSocket + JSON-RPC），返回结果；不成功抛 OSError。"""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(limit)
    end = time.time() + limit

    def send(d):
        b, mask = json.dumps(d).encode(), os.urandom(4)
        size = bytes([0x80 | len(b)]) if len(b) < 126 else b"\xfe" + struct.pack(">H", len(b)) if len(b) < 65536 else b"\xff" + struct.pack(">Q", len(b))
        s.sendall(b"\x81" + size + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(b)))

    def read(f, n):
        b = f.read(n)
        if len(b or b"") < n:
            raise OSError("后台服务断开了")
        return b

    def message(f):
        out = b""
        while True:
            a, n = read(f, 2)
            n &= 127
            n = struct.unpack(">H", read(f, 2))[0] if n == 126 else struct.unpack(">Q", read(f, 8))[0] if n == 127 else n
            if n > 50_000_000:
                raise OSError("回应太大")
            data = read(f, n)
            if a & 15 == 9:
                mask = os.urandom(4)
                sz = bytes([0x80 | len(data)]) if len(data) < 126 else b"\xfe" + struct.pack(">H", len(data))
                s.sendall(b"\x8a" + sz + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(data)))
                continue
            if a & 15 == 10:
                continue
            if a & 15 == 8:
                raise OSError("后台服务断开了")
            if a & 15 in (0, 1, 2):
                out += data
                if a & 128:
                    return json.loads(out)

    try:
        s.connect(os.path.realpath(ROOT / "app-server-control/app-server-control.sock"))
        s.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: "
                  + base64.b64encode(os.urandom(16)) + b"\r\n\r\n")
        with s.makefile("rb") as f:
            if b" 101 " not in f.readline():
                raise OSError("后台服务不接受连接")
            while f.readline() not in (b"\r\n", b""):
                pass
            send({"id": 0, "method": "initialize", "params": {"clientInfo": {"name": "ccdesk", "version": "1"}, "capabilities": {"experimentalApi": True}}})
            while time.time() < end:
                d = message(f)
                if "method" in d:
                    continue
                if d.get("error"):
                    raise OSError(str(d["error"].get("message") or "出错了"))
                if d.get("id") == 1:
                    return d.get("result") or {}
                send({"method": "initialized"})
                send({"id": 1, "method": method, "params": params})
        raise OSError("后台服务没有回应")
    except (ValueError, struct.error) as e:
        raise OSError(str(e)) from e
    finally:
        s.close()


def failed_turn(sid):
    """Only report the latest turn. Never replay user input from history."""
    try:
        rows = query("thread_history", "select turn_id,status,error_json from thread_turns "
                     "where thread_id=? order by rollout_ordinal desc limit 1", (sid,))
        if not rows or rows[0][1] != "failed":
            return None
        turn, _, raw = rows[0]
        err = json.loads(raw or "{}")
        msg = str(err.get("message") or "").lower()
        code = str(err.get("codexErrorInfo") or "").lower()
    except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
        return None
    if "out of credits" in msg:
        hint = "上次发送时工作区额度不足。额度恢复后可继续发送。"
    elif "usagelimit" in code or "rate limit" in msg:
        hint = "上次请求达到用量或频率限制，请稍后再试。"
    elif "active writer" in msg:
        hint = "上次会话被其他窗口占用，请确认没有正在执行的任务。"
    elif any(k in msg + code for k in ("network", "timeout", "timed out", "connection", "stream", "disconnect")):
        hint = "上次连接中断，请检查已完成的操作后再继续。"
    else:
        hint = "上一轮执行失败，请检查已完成的操作后再继续。"
    return {"turn": turn, "hint": hint}


def writer_open(sid):
    """A lock file may outlive its owner. Check actual open handles before resume."""
    path = ROOT / "thread-writer-locks" / (sid + ".lock")
    if not path.exists():
        return False
    if WIN:
        return bool(running(strict=True, sid=sid).get(sid))
    r = subprocess.run(["/usr/sbin/lsof", "-w", "-Fp", str(path)],
                       capture_output=True, text=True, timeout=3)
    _check_proc(r)
    return bool(r.stdout.strip())


def shared_status(sid, limit=2):
    """Only join a live thread. Never resume, fork, or change its settings here."""
    if not daemon():
        return None
    cursor = None
    while True:
        page = ask_daemon("thread/loaded/list", {"cursor": cursor}, limit)
        if sid in page["data"]:
            break
        cursor = page.get("nextCursor")
        if not cursor:
            return None
    thread = ask_daemon("thread/read", {"threadId": sid}, limit)["thread"]
    state = thread["status"]
    if state["type"] == "notLoaded":
        return None
    if thread.get("canAcceptDirectInput") is False:
        return "error"
    if state["type"] == "systemError":
        # Only the existing owner may start another turn after a terminal failure.
        return "retry" if thread.get("canAcceptDirectInput") is True and failed_turn(sid) else "error"
    if state["type"] == "idle":
        # The status notification can lag behind the persisted turn.
        return "busy" if status(sid) == "busy" else "idle"
    if state["type"] != "active":
        return "error"
    return "waiting" if state.get("activeFlags") else "busy"


def shared_send(sid, state, text, images, now=False):
    """A failed RPC may already have reached the server. Never retry via a TTY."""
    if state not in ("idle", "busy", "retry"):
        raise OSError("请先在原 Codex 窗口处理确认或错误")
    if text.startswith("/"):
        raise OSError("请在原 Codex 窗口执行斜杠命令")
    params = {"threadId": sid, "clientUserMessageId": str(uuid.uuid4()),
              "input": [*({"type":"localImage", "path":p} for p in images),
                        *([{"type":"text", "text":text, "text_elements":[]}] if text else [])]}
    if state == "busy" and not now:
        ask_daemon("thread/queue/add", params)
        return True
    if state == "busy":
        turns = ask_daemon("thread/turns/list", {"threadId":sid, "limit":1, "deferImages":True})["data"]
        if not turns or turns[0]["status"] != "inProgress":
            raise OSError("当前轮次已变化，请刷新后再发")
        params["expectedTurnId"] = turns[0]["id"]
        ask_daemon("turn/steer", params)
    else:
        ask_daemon("turn/start", params)
        # Give the daemon a moment to publish the new turn before another send.
        for _ in range(5):
            time.sleep(.03)
            if status(sid) == "busy":
                break
    return False


def set_live(sid, model="", effort=""):
    """直接改后台服务里这个对话的模型和等级：正在做的不受影响，下一句起生效，不用重开。
    后台没在管这个对话时返回 False。（它还记着这个对话时，重新打开所带的新模型会被忽略，所以打开前也要先这样改。）"""
    if not daemon():
        return False
    try:
        ask_daemon("thread/settings/update", {"threadId": sid, **({"model": model} if model else {}), **({"effort": effort} if effort else {})})
        return True
    except OSError:
        return False


def queue_add(sid, text, images=()):
    """它正忙时，把话放进 Codex 自己的排队里：这一轮做完它会接着做，没轮到之前可以撤回。放不进去返回 False。"""
    if not daemon():
        return False
    items = [*({"type": "localImage", "path": p} for p in images), *([{"type": "text", "text": text, "text_elements": []}] if text else [])]
    try:
        ask_daemon("thread/queue/add", {"threadId": sid, "clientUserMessageId": str(uuid.uuid4()), "input": items})
        return True
    except OSError:
        return False


def queue_drop(sid, text, images=()):
    """从排队里撤回一条；已经轮到、不在排队里了返回 False。"""
    want, cursor, hit = (_flat(text), list(images)), None, None
    while True:
        r = ask_daemon("thread/queue/list", {"threadId": sid, **({"cursor": cursor} if cursor else {})})
        for x in r.get("data") or ():
            parts = x.get("input") or ()
            if (_flat("".join(p.get("text") or "" for p in parts if p.get("type") == "text")), [p.get("path") for p in parts if p.get("type") == "localImage"]) == want:
                hit = x["id"]  # 有一样的就撤最后一条
        cursor = r.get("nextCursor")
        if not cursor:
            break
    return bool(hit) and bool(ask_daemon("thread/queue/delete", {"threadId": sid, "queuedSubmissionId": hit}).get("deleted"))


def last_done_turn(sid):
    """最近一轮已经做完的编号；侧聊从这里分出去。"""
    seen = [t for t in dict.fromkeys(str(r[1] or "") for r in user_items(sid)) if t]
    going = {r[0] for r in query("thread_history", "select turn_id from thread_turns where thread_id=? and status='inProgress'", (sid,))}
    return next((t for t in reversed(seen) if t not in going), "")


def keep_daemon(args):
    """带 -c 启动时 Codex 会撇开后台服务、用命令行自己的旧版本跑，新模型就用不了；明说接到后台才和平时一样。"""
    if "-c" not in args[:args.index("--") if "--" in args else len(args)] or not wake_daemon():
        return args
    end = args.index("--") if "--" in args else len(args)
    return [*args[:end], "--remote", "unix://", *args[end:]]


def _flat(s):
    return re.sub(r"\s+", "", s or "")


def _same_first(a, b):
    fa, fb = _flat(a), _flat(b)
    return bool(fa and fb) and (fa.startswith(fb[:200]) or fb.startswith(fa[:200]))


def _first_user_msg(h, sid):
    for (j,) in h.execute("select item_json from thread_items where thread_id=? and item_type='userMessage' order by rollout_ordinal", (sid,)):
        try:
            t = user_text(json.loads(j).get("content"))
        except (ValueError, AttributeError):
            t = ""
        if t:
            return t
    return ""


def born(cwd, since, taken, first="", started=None):
    """某个目录里、某个时刻之后新开的对话：优先比对第一句话，都没对上时等满 20 秒且仅剩一个候选才认。"""
    try:
        want = os.path.realpath(cwd)
        c = db("state")
        try:
            cols = {r[1] for r in c.execute("pragma table_info(threads)").fetchall()}
            msg_col = "first_user_message" if "first_user_message" in cols else "''"
            rows = c.execute(
                f"select id, cwd, {msg_col} from threads where {LIVE} and coalesce(created_at_ms, created_at*1000) >= ? "
                f"order by coalesce(created_at_ms, created_at*1000), id",
                (int(since * 1000),),
            ).fetchall()
        finally:
            c.close()
        cands = [(sid, msg or "") for sid, where, msg in rows if sid not in taken and (osapi.win_eq(os.path.realpath(where), want) if WIN else os.path.realpath(where) == want)]
        if not cands:
            return ""
        if _flat(first):
            need_hist = [sid for sid, msg in cands if not (msg or "").strip()]
            hist_msg = {}
            if need_hist:
                try:
                    h = db("thread_history")
                    try:
                        for sid in need_hist:
                            hist_msg[sid] = _first_user_msg(h, sid)
                    finally:
                        h.close()
                except sqlite3.Error:
                    pass
            for sid, msg in cands:
                if _same_first(first, msg or hist_msg.get(sid, "")):
                    return sid
        if time.time() - (since if started is None else started) > 20 and len(cands) == 1:
            return cands[0][0]
    except (sqlite3.Error, OSError):
        pass
    return ""


def turns(sid):
    try:
        return query("thread_history", "select count(*) from thread_turns where thread_id = ?", (sid,))[0][0]
    except (sqlite3.Error, OSError):
        return 0


def status(sid):
    try:
        hit = query("thread_history", "select status from thread_turns where thread_id = ? order by rollout_ordinal desc limit 1", (sid,))
    except (sqlite3.Error, OSError):
        return ""
    return "busy" if hit and hit[0][0] == "inProgress" else "idle"


_models_cache = {"stamp": None, "list": []}


def models():
    """读取 ~/.codex/models_cache.json 中的可选模型及推理强度列表。"""
    p = ROOT / "models_cache.json"
    try:
        st = p.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        if _models_cache["stamp"] == stamp:
            return _models_cache["list"]
        raw = json.loads(p.read_text(encoding="utf-8"))
        out, seen = [], set()
        for m in raw.get("models") or ():
            if not isinstance(m, dict) or m.get("visibility") != "list":
                continue
            slug = str(m.get("slug") or "").strip()
            if not slug or slug in seen:
                continue
            seen.add(slug)
            efforts = [str(r.get("effort")) for r in (m.get("supported_reasoning_levels") or ()) if isinstance(r, dict) and r.get("effort")]
            out.append({
                "id": slug,
                "name": str(m.get("display_name") or slug),
                "default_effort": str(m.get("default_reasoning_level") or ""),
                "efforts": efforts,
            })
        cur = model()
        if cur and cur not in seen:
            out.insert(0, {"id": cur, "name": cur, "default_effort": effort(), "efforts": ["low", "medium", "high", "xhigh", "max"]})
        _models_cache.update(stamp=stamp, list=out)
        return out
    except (OSError, ValueError, TypeError):
        cur = model()
        return [{"id": cur, "name": cur, "default_effort": effort(), "efforts": ["low", "medium", "high", "xhigh", "max"]}] if cur else []


def model():
    """Codex 自己记着的模型：在哪里切换过，新对话就接着用哪个。"""
    try:
        if WIN:
            return str(tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8")).get("model") or "")
        return str(tomllib.loads((ROOT / "config.toml").read_text()).get("model") or "")
    except (OSError, ValueError):
        return ""


def effort():
    """Codex 自己记着的推理等级。"""
    try:
        return str(tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8")).get("model_reasoning_effort") or "")
    except (OSError, ValueError):
        return ""


def official(action, sid):
    """archive / unarchive / delete；返回错误文字，成功返回空串。delete 的确认已在网页弹窗里完成。"""
    try:
        if WIN:
            env = agents.proxy_env("codex", ENV)
            args = agents.argv("codex", ["codex", action, *(["--force"] if action == "delete" else []), sid])
            cmd = osapi._resolve_argv(args, env=env)
            import plat
            r = subprocess.run(plat.command_line(cmd), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env, stdin=subprocess.DEVNULL, cwd=HOME, **osapi.nowindow_kw())
        else:
            r = subprocess.run(agents.argv("codex", ["codex", action, *(["--force"] if action == "delete" else []), sid]), capture_output=True, text=True, timeout=60, env=ENV, stdin=subprocess.DEVNULL, cwd=HOME)
    except (OSError, subprocess.TimeoutExpired) as e:
        return str(e)
    return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()[-200:] or "未知原因"
