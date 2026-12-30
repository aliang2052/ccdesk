#!/usr/bin/env python3
"""Claude Code 对话管理台：扫描 ~/.claude，本机网页展示和直接对话，也可跳转/恢复终端。仅用标准库。"""
import base64, functools, gzip, hashlib, json, os, re, secrets, select, shlex, shutil, signal, sqlite3, subprocess, sys, tempfile, threading, time, unicodedata, uuid
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import agents
import agy
import asks
import autodoc
import branch
import choices
import codex
import disk
import docs
import dsh
import fulltext
import gitview
import library
import look
import naming
import nap
import osapi
import phone
import pi
import prefs
import preview
import rules
import share
import side
import sizes
import skills
import spend
import tasks
import term
import unread
import usage

term.tools.update(codex=codex, agy=agy, pi=pi, dsh=dsh)


def clean_env(env=None):
    """服务若是从某条 Claude 对话里启动的，清掉父会话标记，免得网页新开的对话都被误认成子任务。"""
    target = os.environ if env is None else env
    for k in ("CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        target.pop(k, None)


clean_env()

WIN = sys.platform == "win32"
HERE = Path(__file__).resolve().parent
HOME = Path.home()


def _read_app_version():
    try:
        v = (HERE / "VERSION").read_text(encoding="utf-8").strip()
        if v:
            return v
    except OSError:
        pass
    return "dev"


APP_VERSION = _read_app_version()


def _read_changelog():
    """解析根目录 CHANGELOG.md，返回按版本分组的更新条目（重要在前、小的在后）。"""
    path = HERE / "CHANGELOG.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    entries, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^##\s+v?([^\s(]+)(?:\s*\(([^)]+)\))?", line)
        if m:
            cur = {"version": m.group(1).strip(), "date": (m.group(2) or "").strip(), "items": []}
            entries.append(cur)
            continue
        if cur is not None:
            mi = re.match(r"^(?:\d+[.)、]\s*|[-*]\s+)(.+)$", line)
            if mi:
                cur["items"].append(mi.group(1).strip())
    return [e for e in entries if e["items"]]


def _android_update_info():
    """读取本机最新 Android App 版本与安装包信息，供手机端“检查更新”查询。"""
    gradle = HERE / "dev/android/app/build.gradle.kts"
    apk = HERE / "dev/android/app/build/outputs/apk/release/app-release.apk"
    ver_code, ver_name = 0, ""
    try:
        txt = gradle.read_text(encoding="utf-8", errors="replace")
        mc = re.search(r"versionCode\s*=\s*(\d+)", txt)
        mn = re.search(r'versionName\s*=\s*"([^"]+)"', txt)
        if mc:
            ver_code = int(mc.group(1))
        if mn:
            ver_name = mn.group(1).strip()
    except OSError:
        pass
    apk_ready = apk.is_file()
    apk_size = apk.stat().st_size if apk_ready else 0
    return {
        "server_version": APP_VERSION,
        "version_code": ver_code,
        "version_name": ver_name,
        "apk_ready": apk_ready,
        "apk_size": apk_size,
        "download_url": "/api/app/apk" if apk_ready else "",
    }
PROJECTS = HOME / ".claude/projects"
RUNNING = HOME / ".claude/sessions"
CACHE = HERE / "cache.json"
MARKS = HERE / "marks.json"  # 置顶、收藏、归档和自定义标题：{对话编号: {"pin": 时间, "star": 时间, "arch": 时间, "name": "新标题"}}
WEBOPEN = HERE / "webopen.json"  # 网页里开着的对话状态，用来在意外重启后识别上次中断的对话
TRASH = HERE / "trash"  # 管理台自己的废纸篓：系统废纸篓受 macOS 保护，本服务读不到
CACHE_VERSION = 4
PORT = int(os.environ.get("CS_PORT", "47821"))
HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
TOKEN = secrets.token_urlsafe(24)
THUMB = secrets.token_urlsafe(18)
CARRY_MAX_BYTES = 200 * 1024
SEARCH_LIMIT = 40000
UUID = re.compile(r"[0-9a-f-]{36}")
KEEP = (b'{"type":"ai-title"', b'{"type":"custom-title"', b'{"type":"user"', b'{"type":"assistant"')

lock = threading.Lock()
mark_lock = threading.Lock()
_webopen_lock = threading.Lock()
_webopen_saved = None
_lost = set()
_quitting = False
pool = ThreadPoolExecutor(5)
cache = {}      # Claude（含套壳）：记录文件路径 -> 摘要
agy_cache = {}  # agy：对话编号 -> 摘要
pi_cache = {}   # pi：对话编号 -> 摘要
dsh_cache = {}  # dsh：对话编号 -> 摘要


def claude_project_dirs():
    """[(agent_id, projects_Path)]；内置 claude 用 PROJECTS，兼容测试覆写。"""
    return [(aid, PROJECTS if aid == "claude" else root / "projects") for aid, root in agents.claude_roots()]


def claude_agent_of(path):
    """一个 Claude 记录文件属于哪个已登记 agent；不匹配返回 None。"""
    try:
        pp = Path(os.path.realpath(Path(path).parent.parent))
    except OSError:
        return None
    for aid, proj in claude_project_dirs():
        if pp == Path(os.path.realpath(proj)):
            return aid
    return agents.of_path(path)


def claude_file(sid):
    """在所有已登记 Claude 根目录下找 sid.jsonl。"""
    for _, proj in claude_project_dirs():
        hit = next(proj.glob(f"*/{sid}.jsonl"), None)
        if hit:
            return hit
    return None


def blank():
    return {"offset": 0, "title": "", "custom": "", "first": "", "prompt": "", "reply": "",
            "ts": "", "start": "", "cwds": [], "auto": False, "turns": 0, "search": "", "ctx": 0, "model": "", "docs": []}


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def human_text(d):
    """只取人真正输入的话，排除工具结果、系统注入和压缩摘要。"""
    if d.get("isMeta") or d.get("isCompactSummary"):
        return ""
    origin = d.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return ""
    t = text_of((d.get("message") or {}).get("content"))
    t = re.sub(r"<system-reminder>.*?</system-reminder>", "", t, flags=re.S)
    t = re.sub(r"</?pasted_content[^>]*>", "", t).strip()
    if t.startswith("<") or t.startswith("[Request interrupted"):
        return ""
    return t


def queued(d):
    """Claude 工作途中插进来的话存成 attachment，转成普通用户消息的样子。"""
    a = d.get("attachment") or {}
    if a.get("type") != "queued_command" or a.get("commandMode") not in (None, "prompt"):
        return None
    return {"type": "user", "uuid": a.get("source_uuid") or d.get("uuid"), "origin": a.get("origin"),
            "timestamp": d.get("timestamp") or a.get("timestamp"), "message": {"content": a.get("prompt")}}


def claude_human_user(d):
    """若这条记录是真人发出的用户消息，返回 (uid, text, content)；否则返回 None。与 Chat 渲染 user 块条件一致。"""
    if not isinstance(d, dict) or d.get("isSidechain"):
        return None
    orig = d
    if d.get("type") == "attachment":
        d = queued(d)
        if not d:
            return None
    elif d.get("type") != "user":
        return None
    if d.get("isMeta") or d.get("isCompactSummary"):
        return None
    origin = d.get("origin")
    if isinstance(origin, dict) and origin.get("kind") not in (None, "human"):
        return None
    content = (d.get("message") or {}).get("content")
    if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
        return None
    text = human_text(d)
    raw = text_of(content)
    cmd = re.search(r"<command-name>(.*?)</command-name>", raw, re.S)
    if cmd:
        args = re.search(r"<command-args>(.*?)</command-args>", raw, re.S)
        text = (cmd[1].strip() + " " + (args[1].strip() if args else "")).strip()
    has_img = isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content)
    if not text and not has_img:
        return None
    uid = d.get("uuid") or orig.get("uuid") or ""
    return (str(uid) if uid else "", text, content)


def feed(s, line):
    if line.startswith(b'{"type":"') and not line.startswith(KEEP):
        return
    try:
        d = json.loads(line)
    except ValueError:
        return
    if d.get("type") == "attachment":
        d = queued(d) or {}
    kind = d.get("type")
    if kind == "ai-title":
        s["title"] = d.get("aiTitle") or s["title"]
    elif kind == "custom-title":
        s["custom"] = d.get("customTitle") or ""
    elif d.get("subtype") == "compact_boundary" and not d.get("isSidechain"):
        s["ctx"] = (d.get("compactMetadata") or {}).get("postTokens") or 0  # 刚压缩完的大小，下一次回复后更准
    elif kind in ("user", "assistant") and not d.get("isSidechain"):
        ts = d.get("timestamp") or ""
        s["start"] = s["start"] or ts
        s["ts"] = max(s["ts"], ts)
        cwd = d.get("cwd")
        if cwd and cwd not in s["cwds"]:
            s["cwds"].append(cwd)
        if d.get("entrypoint") == "sdk-cli":
            s["auto"] = True
        elif d.get("entrypoint") == "cli":
            s["auto"] = False
        if kind == "assistant":
            context(s, d.get("message") or {})
        if kind == "user":
            t = human_text(d)
            if t:
                s["turns"] += 1
                s["first"] = s["first"] or t[:600]
                s["prompt"] = t[:600]
                s["search"] = (s["search"] + "\n" + t[:2000].lower())[-SEARCH_LIMIT:]
                docs.note(s, t)
        else:
            t = text_of((d.get("message") or {}).get("content")).strip()
            if t:
                s["reply"] = t[:3000]


def context(s, msg):
    """最近一次请求用掉的上下文（token）和模型。"""
    u = msg.get("usage") or {}
    n = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
    if n and msg.get("model") != "<synthetic>":
        s["ctx"], s["model"] = n, msg.get("model") or ""


def old_context(s, p):
    """升级前的缓存里没有这一项，只读文件末尾补上，不用全部重扫。"""
    s["ctx"], s["model"] = 0, ""
    with p.open("rb") as f:
        f.seek(max(0, s["offset"] - 1_000_000))
        for line in f.read(min(s["offset"], 1_000_000)).split(b"\n"):
            if b'"usage"' in line and b'"isSidechain":true' not in line and b'"assistant"' in line:
                try:
                    context(s, json.loads(line).get("message") or {})
                except (ValueError, AttributeError):
                    continue


def scan():
    """增量扫描：每个文件只读上次之后新增的部分。"""
    changed = False
    alive = set()
    for _, proj in claude_project_dirs():
        for p in proj.glob("*/*.jsonl"):
            key = str(p)
            try:
                st = p.stat()
            except OSError:
                continue
            size, ino = st.st_size, st.st_ino
            alive.add(key)
            s = cache.get(key)
            if s is None or size < s["offset"] or (s.get("ino") is not None and s["ino"] != ino):
                s = cache[key] = blank()
                changed = True
            if s.get("ino") is None:
                # 旧缓存没有 inode 时补记，不触发全量重扫
                s["ino"] = ino
                changed = True
            if "ctx" not in s:
                old_context(s, p)
                changed = True
            if size == s["offset"]:
                continue
            with p.open("rb") as f:
                f.seek(s["offset"])
                for line in f:
                    if not line.endswith(b"\n"):
                        break  # 正在写入的半行，下次再读
                    s["offset"] += len(line)
                    feed(s, line)
                    changed = True
    for key in set(cache) - alive:
        del cache[key]
        changed = True
    changed = scan_agy() or changed
    changed = scan_pi() or changed
    changed = scan_dsh() or changed
    if changed:
        tmp = CACHE.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        if WIN:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": CACHE_VERSION, "files": cache, "agy": agy_cache, "pi": pi_cache, "dsh": dsh_cache}, f, ensure_ascii=False)
            osapi.replace_retry(tmp, CACHE)
        else:
            with os.fdopen(fd, "w") as f:
                json.dump({"version": CACHE_VERSION, "files": cache, "agy": agy_cache, "pi": pi_cache, "dsh": dsh_cache}, f, ensure_ascii=False)
            tmp.replace(CACHE)


def scan_dsh():
    changed = False
    files = dict(dsh.session_files())
    for sid, p in files.items():
        try:
            st = p.stat()
        except OSError:
            continue
        size, ino = st.st_size, st.st_ino
        s = dsh_cache.get(sid)
        if s is None or s.get("path") != str(p) or size < s["offset"] or (s.get("ino") is not None and s["ino"] != ino):
            s = dsh_cache[sid] = dict(blank(), path=str(p), ino=ino, max=0)
            changed = True
        if size == s["offset"]:
            continue
        try:
            with p.open("rb") as f:
                f.seek(s["offset"])
                for line in f:
                    if not line.endswith(b"\n"):
                        break
                    s["offset"] += len(line)
                    changed = True
                    try:
                        dsh.feed(s, json.loads(line))
                    except (ValueError, AttributeError, TypeError):
                        continue
        except OSError:
            continue
    for sid in set(dsh_cache) - set(files):
        del dsh_cache[sid]
        changed = True
    return changed


def scan_pi():
    changed = False
    files = dict(pi.session_files())
    for sid, p in files.items():
        try:
            st = p.stat()
        except OSError:
            continue
        size, ino = st.st_size, st.st_ino
        s = pi_cache.get(sid)
        if s is None or s.get("path") != str(p) or size < s["offset"] or (s.get("ino") is not None and s["ino"] != ino):
            s = pi_cache[sid] = dict(blank(), path=str(p), ino=ino)
            changed = True
        if size == s["offset"]:
            continue
        try:
            with p.open("rb") as f:
                f.seek(s["offset"])
                for line in f:
                    if not line.endswith(b"\n"):
                        break
                    s["offset"] += len(line)
                    changed = True
                    try:
                        pi.feed(s, json.loads(line))
                    except (ValueError, AttributeError, TypeError):
                        continue
        except OSError:
            continue
    for sid in set(pi_cache) - set(files):
        del pi_cache[sid]
        changed = True
    return changed


def scan_agy():
    changed = False
    try:
        alive = {p.stem for p in (agy.ROOT / "conversations").glob("*.db")}
    except OSError:
        alive = set()
    info = agy.index()
    alive = {i for i in alive if not (info.get(i) or {}).get("is_child")}
    for sid in alive:
        s = agy_cache.get(sid)
        if s is None:
            s = agy_cache[sid] = blank()
            changed = True
        try:
            tp = agy.transcript(sid)
            st = tp.stat()
            size, ino = st.st_size, st.st_ino
            if size < s["offset"] or (s.get("ino") is not None and s["ino"] != ino):
                s = agy_cache[sid] = blank()
                changed = True
            if s.get("ino") is None:
                s["ino"] = ino
                changed = True
            if size == s["offset"]:
                continue
            with tp.open("rb") as f:
                f.seek(s["offset"])
                for line in f:
                    if not line.endswith(b"\n"):
                        break
                    s["offset"] += len(line)
                    changed = True
                    try:
                        agy.feed(s, json.loads(line))
                    except (ValueError, AttributeError, TypeError):
                        continue
        except OSError:
            continue  # 有的对话没有可读记录，仍按索引列出
    for sid in set(agy_cache) - alive:
        del agy_cache[sid]
        changed = True
    return changed


def running(strict=False):
    """sessionId -> {pid, tty, status, name}，遍历全部已登记 Claude 根目录并核对进程。"""
    found = {}
    cmds = {"claude"}
    for aid, root in agents.claude_roots():
        a = agents.get(aid)
        if a:
            cmds.add(Path(a["command"]).name)
        run_dir = RUNNING if aid == "claude" else root / "sessions"
        for p in run_dir.glob("*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8") if WIN else p.read_text())
                if WIN:
                    d["_agent"] = aid
                    d["_written"] = p.stat().st_mtime
                found[int(d["pid"])] = d
            except (OSError, ValueError, KeyError, TypeError):
                continue
    if not found:
        return {}
    if WIN:
        try:
            pmap = {x["pid"]: x for x in osapi.procs(fresh=strict) if x["pid"]}
            if strict and not pmap:
                raise OSError("进程列表不可用")
        except OSError:
            if strict:
                raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")
            return {}
        cmds_low = {c.lower().removesuffix(".exe").removesuffix(".cmd").removesuffix(".bat") for c in cmds}
        result = {}
        for pid, d in found.items():
            info = pmap.get(pid)
            if not info:
                continue
            exe = (info.get("name") or "").lower().removesuffix(".exe")
            cmd = info.get("cmdline") or ""
            if exe in cmds_low or exe == "node" and re.search(r"[\\/]claude-code[\\/]cli\.js(?:\"|\s|$)", cmd, re.I):
                result[d.get("sessionId")] = {
                    "pid": pid, "tty": "??", "since": d.get("startedAt") or 0, "status": d.get("status") or "",
                    "name": "" if d.get("nameSource") == "derived" else d.get("name") or "",
                    "job": d.get("jobId") if d.get("kind") == "bg" else None,
                    "start": info.get("start") or 0.0, "agent": d["_agent"], "written": d["_written"],
                }
        return result
    try:
        r = subprocess.run(["ps", "-o", "pid=,tty=,command=", "-p", ",".join(map(str, found))],
                           capture_output=True, text=True, errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        if strict:
            raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")
        return {}
    if strict:
        rc = r.returncode if isinstance(r.returncode, int) else 0
        err = r.stderr.strip() if isinstance(r.stderr, str) else ""
        if rc != 0 and not (rc == 1 and not err):
            raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")
    out = r.stdout
    result = {}
    for line in out.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and any(c in parts[2] for c in cmds):
            pid = int(parts[0])
            d = found[pid]
            result[d.get("sessionId")] = {"pid": pid, "tty": parts[1], "since": d.get("startedAt") or 0, "status": d.get("status") or "", "name": "" if d.get("nameSource") == "derived" else d.get("name") or "",
                                          "job": d.get("jobId") if d.get("kind") == "bg" else None}
    return result


def _running_strict(fn, sid=None):
    try:
        if WIN and fn in (agy.running, codex.running):
            return fn(strict=True, sid=sid)
        return fn(strict=True)
    except (RuntimeError, OSError, sqlite3.Error, subprocess.TimeoutExpired):
        raise Fail("暂时确认不了它是不是还在运行，稍后再试")


def project_dir(path, s):
    """恢复对话必须回到它所属的项目目录：优先取与存储目录名对应的 cwd。"""
    folder = Path(path).parent.name
    if WIN:
        fl = folder.casefold()
        for c in s["cwds"]:
            if re.sub(r"[^a-zA-Z0-9]", "-", c.rstrip("\\/")).casefold() == fl or re.sub(r"[^a-zA-Z0-9]", "-", c).casefold() == fl:
                return c
        return s["cwds"][0] if s["cwds"] else ""
    for c in s["cwds"]:
        if re.sub(r"[^a-zA-Z0-9]", "-", c) == folder:
            return c
    return s["cwds"][0] if s["cwds"] else ""


@functools.lru_cache(maxsize=20000)
def plain(t):
    # 去掉代码块；整段都是代码时只去围栏，免得变成空白
    t = re.sub(r"```.*?(```|$)", " ", t, flags=re.S).strip() or re.sub(r"```\w*", " ", t)
    t = re.sub(r"\[Image #\d+\]", "[图]", t)
    t = re.sub(r"^\s*\|?[\s:|-]+\|?\s*$", "", t, flags=re.M)
    t = re.sub(r":+codex-file-citation\{[^}\n]*\bpath=[\"']([^\"'\n]+)[\"'][^}\n]*\}", lambda m: Path(m[1]).name, t)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"^\s*(#+|[-*>]|\d+\.)\s+", "", t, flags=re.M)
    t = re.sub(r"\*\*|`", "", t).replace("|", " ")
    return re.sub(r"[ \t]+", " ", re.sub(r"\s*\n\s*", "\n", t)).strip()


def no_image(t):
    t = plain(t)
    return t.replace("[图]", "").strip() or t


def marks():
    try:
        return json.loads(MARKS.read_text(encoding="utf-8") if WIN else MARKS.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise Fail("置顶和收藏的记录读取失败：" + str(MARKS))


def write_marks(all_marks):
    tmp = MARKS.with_suffix(".tmp")
    if WIN:
        tmp.write_text(json.dumps(all_marks, ensure_ascii=False), encoding="utf-8")
        osapi.replace_retry(tmp, MARKS)
        return
    tmp.write_text(json.dumps(all_marks, ensure_ascii=False))
    tmp.replace(MARKS)


def save_mark(sid, key, on):
    """key 为 None 时清掉这个对话的全部标记。"""
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能操作")
    if not isinstance(sid, str) or not UUID.fullmatch(sid) or key not in ("pin", "star", "arch", None):
        raise Fail("请求无效")
    with mark_lock:
        all_marks = marks()
        m = all_marks.pop(sid, {}) if key else (all_marks.pop(sid, None), {})[1]
        m.pop(key, None)
        if key and on:
            m[key] = time.time()
        if m:
            all_marks[sid] = m
        write_marks(all_marks)
    return {"pin": ("已取消置顶", "已置顶"), "star": ("已取消收藏", "已收藏"), "arch": ("已取消归档，回到列表里了", "已归档"), None: ("", "")}[key][bool(on)]


def put_away(mark, ts):
    """归档的时刻；归档以后又接着聊过的不再算归档，自己回到列表里。"""
    at = mark.get("arch", 0)
    try:
        return at if at and datetime.fromisoformat((ts or "").replace("Z", "+00:00")).timestamp() <= at + 5 else 0
    except ValueError:
        return at


def bring_back(sid):
    """从废纸篓恢复的对话要能直接在列表里看到，不能又落进归档。"""
    done = restore(sid)
    try:
        save_mark(sid, "arch", False)
    except (Fail, OSError):
        pass
    return done


def save_name(sid, name):
    """保存或清除自定义标题；只改管理台自己的 marks.json，不碰原始对话文件。"""
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能操作")
    if not isinstance(sid, str) or not UUID.fullmatch(sid) or not isinstance(name, str):
        raise Fail("请求无效")
    clean = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", name).strip()[:100]
    with mark_lock:
        all_marks = marks()
        m = dict(all_marks.get(sid) or {})
        if clean:
            m["name"] = clean
        else:
            m.pop("name", None)
        if m:
            all_marks[sid] = m
        else:
            all_marks.pop(sid, None)
        write_marks(all_marks)
    return "已改标题" if clean else "已恢复原标题"


swapped = {}  # pi 刚换的模型要等下一条回复才写进记录：sid -> (换之前记录里的, 换成的)


def model_now(sid, s):
    now = s.get("model") or ""
    old, new = swapped.get(sid, (None, ""))
    if old is not None and old != now:  # 记录跟上了（或在终端里又换过），以记录为准
        swapped.pop(sid, None)
        return now
    return new or now


_UNSET = object()


def _cwd_override(sid, mark=_UNSET):
    """返回用户在 marks.json 中为对话指定的目录覆盖（已展开 ~）；未设置返回空串。"""
    if mark is _UNSET:
        if not isinstance(sid, str) or not UUID.fullmatch(sid):
            return ""
        try:
            mark = marks().get(sid)
        except Fail:
            mark = None
    ov = (mark or {}).get("cwd") if isinstance(mark, dict) else ""
    return os.path.expanduser(ov.strip()) if isinstance(ov, str) and ov.strip() else ""


def _set_cwd_mark(sid, dest):
    """在 marks.json 中写入或清除目录覆盖（dest 为空则清除）。"""
    with mark_lock:
        all_marks = marks()
        m = dict(all_marks.get(sid) or {})
        if dest:
            m["cwd"] = dest
        else:
            m.pop("cwd", None)
        if m:
            all_marks[sid] = m
        else:
            all_marks.pop(sid, None)
        write_marks(all_marks)


def _rewrite_jsonl_cwd(src, dst, dest, match_fn):
    """安全改写 JSONL 中匹配的顶层 cwd 字段，写入目标文件并保留原修改时间。返回修改的行数。"""
    st = src.stat()
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ccdesk-move-", suffix=".tmp", dir=str(dst.parent))
    tmp = Path(tmp_name)
    changed = 0
    try:
        with os.fdopen(fd, "wb") as out, src.open("rb") as inp:
            for idx, raw in enumerate(inp):
                wrote = False
                if b'"cwd"' in raw:
                    try:
                        d = json.loads(raw.decode("utf-8"))
                        if isinstance(d, dict) and match_fn(idx, d):
                            d["cwd"] = dest
                            nl = b"\n" if raw.endswith(b"\n") else b""
                            out.write(json.dumps(d, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + nl)
                            changed += 1
                            wrote = True
                    except (UnicodeDecodeError, ValueError):
                        pass
                if not wrote:
                    out.write(raw)
        try:
            os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
        except OSError:
            pass
        os.replace(tmp, dst)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return changed


def move_chat(sid, target_dir):
    """将对话移动到目标目录：Claude 与 pi 原生搬移会话文件并更新 cwd；Codex / agy / dsh 记录目录覆盖并在恢复时切换到新目录。"""
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能移动目录")
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    if (TRASH / sid).exists():
        raise Fail("请先从废纸篓恢复这个对话再移动")
    if side.of(sid):
        raise Fail("侧聊跟随主对话，请移动主对话")
    if not isinstance(target_dir, str) or not target_dir.strip():
        raise Fail("请选择目标目录")
    dest = os.path.abspath(os.path.expanduser(target_dir.strip()))
    if len(dest) > 1:
        dest = dest.rstrip("/")
    if not os.path.isdir(dest):
        raise Fail("目标目录不存在：" + target_dir.strip())
    short_dest = dest.replace(str(HOME), "~", 1)

    with start_lock:
        t = term.of(sid)
        if t:
            st = t.info().get("status")
            if t.opening or st in ("busy", "waiting"):
                raise Fail("对话正在运行中，请等它说完或先停止再移动")
            try:
                t.stop()
            except OSError:
                pass

        # 识别对话来源与当前原生目录
        kind = ""
        native_cwd = ""
        src_path = None
        if is_codex_id(sid):
            kind = "codex"
            if codex.running().get(sid):
                raise Fail("这个 Codex 对话正在运行中，请先结束后再移动")
            archived, native_cwd = codex.exists(sid)
            if archived:
                raise Fail("这个对话已归档，请先恢复")
        else:
            with lock:
                scan()
                hit = next(((k, dict(s)) for k, s in cache.items() if Path(k).stem == sid), None)
                if hit:
                    src_path = Path(hit[0])
                    kind = claude_agent_of(hit[0]) or "claude"
                    native_cwd = project_dir(hit[0], hit[1])
                elif sid in pi_cache:
                    kind = "pi"
                    src_path = pi.path_of(sid)
                    native_cwd = project_dir("", pi_cache[sid])
                elif sid in dsh_cache:
                    kind = "dsh"
                    native_cwd = project_dir("", dsh_cache[sid])
                elif sid in agy_cache:
                    kind = "agy"
                    s = agy.finish(sid, agy_cache[sid], agy.index().get(sid) or {})
                    native_cwd = project_dir("", s)
        if not kind:
            raise Fail("找不到这个对话，可能已被清理")

        # 检查外部终端是否正在运行
        ext_run = (running() if agents.family(kind) == "claude" else
                   pi.running() if kind == "pi" else
                   dsh.running() if kind == "dsh" else
                   agy.running() if kind == "agy" else {}).get(sid)
        if ext_run:
            raise Fail("这个对话正在终端里运行，请先结束后再移动")
        if kind == "dsh" and dsh.is_locked(sid):
            raise Fail("这个对话正在 DeepSeek Harness 里打开，请先关闭后再移动")

        old_cwd = _cwd_override(sid) or native_cwd
        short_old = old_cwd.replace(str(HOME), "~", 1) if old_cwd else ""
        if old_cwd and os.path.isdir(old_cwd) and os.path.realpath(old_cwd) == os.path.realpath(dest):
            return {"ok": True, "same": True, "id": sid, "cwd": short_dest, "old": short_old, "message": "对话已经在这个目录里了"}

        native_moved = False
        if agents.family(kind) == "claude":
            if not src_path or not src_path.is_file():
                raise Fail("找不到对话记录文件")
            old_folder = src_path.parent.name
            new_folder = re.sub(r"[^a-zA-Z0-9]", "-", dest)
            dst_dir = src_path.parent.parent / new_folder
            dst_file = dst_dir / src_path.name
            same_file = dst_file.exists() and os.path.samefile(src_path, dst_file)
            if dst_file.exists() and not same_file:
                raise Fail("目标目录中已存在同编号对话")
            old_real = os.path.realpath(native_cwd) if native_cwd and os.path.exists(native_cwd) else native_cwd
            def _match_claude(_idx, d):
                c = d.get("cwd")
                if not isinstance(c, str) or not c:
                    return False
                if c == native_cwd or re.sub(r"[^a-zA-Z0-9]", "-", c) == old_folder:
                    return True
                return bool(old_real and os.path.exists(c) and os.path.realpath(c) == old_real)
            changed = _rewrite_jsonl_cwd(src_path, dst_file, dest, _match_claude)
            if not same_file:
                try:
                    src_path.unlink()
                except OSError:
                    pass
                src_sub = src_path.with_suffix("")
                dst_sub = dst_dir / src_sub.name
                if src_sub.is_dir() and not dst_sub.exists():
                    shutil.move(str(src_sub), str(dst_sub))
                try:
                    src_path.parent.rmdir()
                except OSError:
                    pass
            _set_cwd_mark(sid, "" if changed else dest)
            with lock:
                cache.pop(str(src_path), None)
                cache.pop(str(dst_file), None)
                scan()
            native_moved = True
        elif kind == "pi":
            if not src_path or not src_path.is_file():
                raise Fail("找不到 pi 对话记录文件")
            new_folder = "--" + re.sub(r"[/\\:]", "-", dest.lstrip("/\\")) + "--"
            dst_dir = pi._sessions_dir() / new_folder
            dst_file = dst_dir / src_path.name
            same_file = dst_file.exists() and os.path.samefile(src_path, dst_file)
            if dst_file.exists() and not same_file:
                raise Fail("目标目录中已存在同编号对话")
            changed = _rewrite_jsonl_cwd(src_path, dst_file, dest, lambda idx, d: idx == 0 and d.get("type") == "session")
            if not same_file:
                try:
                    src_path.unlink()
                except OSError:
                    pass
                try:
                    src_path.parent.rmdir()
                except OSError:
                    pass
            _set_cwd_mark(sid, "" if changed else dest)
            with lock:
                pi_cache.pop(sid, None)
                scan_pi()
            native_moved = True
        else:
            same_native = bool(native_cwd and os.path.exists(native_cwd) and os.path.realpath(native_cwd) == os.path.realpath(dest))
            _set_cwd_mark(sid, "" if same_native else dest)

        side.retarget(sid, dest)
        with _list_lock:
            _list_last.clear()
        label = Path(dest).name or dest
        return {"ok": True, "id": sid, "cwd": short_dest, "old": short_old, "native": native_moved, "message": f"已移动到「{label}」"}


def make_row(path, s, run=None, kind="claude", sid=None, mark=None):
    cwd = _cwd_override(sid, mark) or project_dir(path, s)
    name = (mark or {}).get("name") or ""
    title = name or s["custom"] or (run or {}).get("name") or s["title"] or plain(s["first"])[:40] or "（无标题）"
    return {"id": sid or Path(path).stem, "kind": kind, "title": title, "named": bool(name), "cwd": osapi.win_short(cwd, str(HOME)) if WIN else cwd.replace(str(HOME), "~", 1),
            "project": Path(cwd).name if cwd else "", "intro": no_image(s["first"]), "prompt": no_image(s["prompt"]),
            "reply": plain(s["reply"])[:1500], "ts": s["ts"], "start": s["start"], "turns": s["turns"], "auto": s["auto"],
            "running": bool(run), "since": (run or {}).get("since", 0), "bg": bool((run or {}).get("job")), "status": (run or {}).get("status", ""),
            "model": model_now(sid, s) if kind in ("pi", "dsh", "codex", "agy") else s.get("model") or "",
            "effort": s.get("effort") or "", "missing": not (cwd and os.path.isdir(cwd))}


def search(pairs, query):
    words = query.lower().split()
    return [r for r, s in pairs
            if all(w in "\n".join((r["title"], r["cwd"], s["search"], r["reply"])).lower() for w in words)]


_live_lock = threading.Lock()
_live = {"at": 0, "value": None, "ok": None}
_LIVE_SOURCES = ("claude", "agy", "codex", "pi", "dsh")
UNREAD_FULL_SEC = 30


def _probe_run(fn):
    try:
        if WIN and fn in (agy.running, codex.running):
            return fn(cached=True), True
        return fn(strict=True), True
    except TypeError:
        try:
            return fn(), True
        except Exception:
            return {}, False
    except Exception:
        try:
            return fn(), False  # 确认不全时，能看到的照样列出来，只是不拿它判断“结束了”
        except Exception:
            return {}, False


def live_all():
    """查进程较慢，列表用 3 秒内的结果；跳转和删除仍会现查。"""
    with _live_lock:
        if time.time() - _live["at"] > 3:
            res = list(pool.map(_probe_run, (running, agy.running, codex.running, pi.running, dsh.running)))
            _live.update(value=[r[0] for r in res], ok=[r[1] for r in res], at=time.time())
        return _live["value"]


def _unread_snapshot(live_res, ok_flags, web_raw, turns_map=None):
    snap = {}
    ok_sources = {"web"}
    for idx, src in enumerate(_LIVE_SOURCES):
        if idx >= len(live_res):
            continue
        is_ok = True if ok_flags is None or idx >= len(ok_flags) else bool(ok_flags[idx])
        if is_ok:
            ok_sources.add(src)
        runs = live_res[idx] or {}
        for sid, info in runs.items():
            if not isinstance(sid, str) or not isinstance(info, dict):
                continue
            entry = {"status": info.get("status") or "", "web": False, "source": src}
            if turns_map is not None and sid in turns_map:
                entry["turns"] = turns_map[sid]
            snap[sid] = entry
    for sid, (t, raw_st) in web_raw.items():
        entry = {"status": raw_st, "web": True, "source": "web", "opening": bool(getattr(t, "opening", False))}
        if turns_map is not None and sid in turns_map:
            entry["turns"] = turns_map[sid]
        snap[sid] = entry
    return snap, ok_sources


def _turns_of(sid):
    """只在真的发生完成或未读对话进入 busy 时按需取 turns。"""
    with lock:
        scan()
        for k, s in cache.items():
            if Path(k).stem == sid:
                return int(s.get("turns") or 0)
        if sid in agy_cache:
            return int(agy_cache[sid].get("turns") or 0)
        if sid in pi_cache:
            return int(pi_cache[sid].get("turns") or 0)
        if sid in dsh_cache:
            return int(dsh_cache[sid].get("turns") or 0)
        cs = codex.scan(blank).get(sid)
        if cs:
            return int(cs.get("turns") or 0)
    return None


def unread_once(now=None):
    """后台未读巡检：listing 刚看过就跳过；不主动跑 scan()。

    没开网页时每 3 秒全查一遍要占两成多 CPU（lsof 很贵）：平时只看网页里开的和 Claude，别的工具隔 UNREAD_FULL_SEC 查一次。
    没查的来源不在 ok_sources 里，observe 不会当成结束了。"""
    if unread.recently_listed():
        return False
    if time.time() - _live["at"] >= UNREAD_FULL_SEC:
        live_res = live_all()
        ok_flags = _live["ok"] if live_res is _live["value"] else None
    else:
        got, ok = _probe_run(running)
        live_res, ok_flags = [got], [ok]
    web_raw = {}
    for t in term.alive():
        d = t.info()
        web_raw[t.sid] = (t, (d.get("status") or "") if isinstance(d, dict) else "")
    snap, ok_sources = _unread_snapshot(live_res, ok_flags, web_raw)
    return unread.observe(
        snap,
        ok_sources=ok_sources,
        turns_fn=_turns_of,
        is_slept=lambda sid: sid in nap.slept(),
        now=now,
        from_listing=False,
    )


def latest(claude, agy_items, codex_items, pi_items, dsh_items=()):
    """新对话的默认值：目录接着上一个新开的对话（不分是谁的），模型接着各自上次用的。"""
    talks = [(s["ts"], claude_agent_of(k) or "claude", k, s) for k, s in claude] + [
        (s["ts"], k, "", s) for k, l in (("agy", agy_items), ("codex", codex_items), ("pi", pi_items), ("dsh", dsh_items)) for _, s in l if s
    ]
    talks = sorted((t for t in talks if t[0] and not t[3]["auto"]), key=lambda t: t[0], reverse=True)
    # 目录看最近“新开”的，不看最近有动静的：一直在跑的老对话会把它占住
    cwd = next((c for _, _, k, s in sorted(talks, key=lambda t: t[3]["start"] or "", reverse=True) if (c := project_dir(k, s)) and os.path.isdir(c)), "")
    out = {"cwd": osapi.win_short(cwd, str(HOME)) if WIN else cwd.replace(str(HOME), "~", 1), "codex": codex.model(), "codex_effort": codex.effort(),
           "agy": agy.model(), "agy_effort": agy.effort(),
           "pi": pi.default_model() or next((s.get("model") or "" for _, kind, _, s in talks if kind == "pi" and s.get("model")), ""),
           "dsh": dsh.default_model() or next((s.get("model") or "" for _, kind, _, s in talks if kind == "dsh" and s.get("model")), "")}
    for aid, _ in agents.claude_roots():
        if aid == "claude":
            out[aid] = next(((wanted.get(Path(k).stem) or s.get("model") or "") for _, kind, k, s in talks if kind == "claude"), "")
        else:
            out[aid] = next((s.get("model") or "" for _, kind, _, s in talks if kind == aid and s.get("model")), "")
    return out


def _write_webopen(data):
    WEBOPEN.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".webopen.", dir=str(WEBOPEN.parent))
    try:
        if not WIN:
            os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        if WIN:
            osapi.replace_retry(tmp, WEBOPEN)
        else:
            os.replace(tmp, WEBOPEN)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_lost():
    """启动时读一次 webopen.json：上次还在忙/等确认且没在 term.terms 里的记为中断。"""
    global _webopen_saved, _quitting
    alive_ids = {x for t in term.terms if getattr(t, "alive", True) for x in (t.sid, *getattr(t, "old", ()))}
    found = set()
    try:
        raw = json.loads(WEBOPEN.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for sid, info in raw.items():
                if not isinstance(sid, str) or not UUID.fullmatch(sid) or not isinstance(info, dict):
                    continue
                if info.get("status") in ("busy", "waiting", "shell") and sid not in alive_ids:
                    found.add(sid)
    except (OSError, ValueError, TypeError):
        pass
    with _webopen_lock:
        _quitting = False
        _lost.clear()
        _lost.update(found)
        _webopen_saved = None
    return set(found)


def sync_webopen(cur):
    """把网页开着的对话状态顺手同步到 webopen.json；内容没变不写盘。"""
    global _webopen_saved
    with _webopen_lock:
        if _quitting:
            return
        prev = _webopen_saved if isinstance(_webopen_saved, dict) else {}
        now = int(time.time())
        out = {}
        for sid, st in sorted(cur.items()):
            if not isinstance(sid, str) or not UUID.fullmatch(sid):
                continue
            old = prev.get(sid)
            at = old["at"] if isinstance(old, dict) and old.get("status") == st and isinstance(old.get("at"), (int, float)) else now
            out[sid] = {"status": st, "at": at}
        for sid in sorted(_lost - out.keys()):  # 还没看过的“上次中断”也留着，连着重启两次不会丢
            old = prev.get(sid)
            out[sid] = {"status": "busy", "at": old["at"] if isinstance(old, dict) and isinstance(old.get("at"), (int, float)) else now}
        if out == _webopen_saved:
            return
        if _webopen_saved is None and not out and not WEBOPEN.exists():
            _webopen_saved = {}
            return
        try:
            _write_webopen(out)
            _webopen_saved = out
        except OSError:
            pass


def drop_lost(*sids):
    with _webopen_lock:
        for sid in sids:
            if sid:
                _lost.discard(sid)


def clear_webopen():
    """用户自己点停止服务时清空记录，不算中断。"""
    global _webopen_saved, _quitting
    with _webopen_lock:
        _quitting = True
        _lost.clear()
        try:
            _write_webopen({})
        except OSError:
            pass
        _webopen_saved = {}


def mark_lost_seen(d):
    if d.get("all") is True:
        with _webopen_lock:
            _lost.clear()
        return {"message": "已全部标为已看"}
    sid = d.get("id")
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("请求无效")
    drop_lost(sid)
    return {"message": "已标为已看"}


def listing(query, auto=False, keep=None, doc_query=""):
    with lock:
        scan()
        items = [(k, dict(s)) for k, s in cache.items()]
        info = agy.index()
        codex_items = list(codex.scan(blank).items())
        others = [(k, agy.finish(k, s, info.get(k) or {})) for k, s in agy_cache.items()]
        pi_items = [(k, dict(s)) for k, s in pi_cache.items()]
        dsh_items = [(k, dict(s)) for k, s in dsh_cache.items()]
    live_res = live_all()
    ok_flags = _live["ok"] if live_res is _live["value"] else None
    live, live_agy, live_codex = live_res[:3]
    live_pi = live_res[3] if len(live_res) > 3 else {}
    live_dsh = live_res[4] if len(live_res) > 4 else {}
    web_terms = {}
    web_raw = {}
    for t in term.alive():
        d = t.info()
        st = d.get("status") or ""
        web_raw[t.sid] = (t, st)
        web_terms[t.sid] = (t, "busy" if t.opening and st == "idle" else st)
    web = set(web_terms)
    live_ids = set(live) | set(live_agy) | set(live_codex) | set(live_pi) | set(live_dsh)
    reopened = live_ids | web
    slept_map = nap.slept()
    # 刚标记的先不清：进程正在退出，或 3 秒内的旧进程表里还有它，这时清掉“已休眠”就丢了
    back = [s for s in slept_map if s in reopened and time.time() - slept_map[s] > 30]
    if back:
        nap.wake(*back)
    procs = nap.table() if (web_terms or live) else None

    def mem_of(rid):
        if procs is None:
            return None
        pid = getattr(getattr(web_terms[rid][0], "proc", None), "pid", None) if rid in web_terms else (live[rid].get("pid") if rid in live else None)
        m = nap.usage(pid, procs) if pid else None
        return m if m else None

    try:
        marked = marks()
    except Fail:
        marked = {}  # 标记坏了也不影响看对话；写入时会报错，不会覆盖原文件
    all_branches = branch.load()
    # 脚本对话数量很大，没要求时不下发；正在运行、有标记、分支、被休眠或正在看的除外
    want = lambda sid, s, lv: auto or not s["auto"] or sid in lv or sid in web or sid in marked or sid in all_branches or sid in slept_map or sid == keep
    item_kinds = {k: claude_agent_of(k) or "claude" for k, _ in items}
    all_pairs = ([(make_row(k, s, live.get(Path(k).stem), item_kinds[k], mark=marked.get(Path(k).stem)), s) for k, s in items
                  if s["ts"] and (s["turns"] or s["reply"]) and want(Path(k).stem, s, live)]
                 + [(make_row("", s, live_agy.get(k), "agy", k, marked.get(k)), s) for k, s in others if s and want(k, s, live_agy)]
                 + [(make_row("", s, live_codex.get(k), "codex", k, marked.get(k)), s) for k, s in codex_items if want(k, s, live_codex)]
                 + [(make_row("", s, live_pi.get(k), "pi", k, marked.get(k)), s) for k, s in pi_items if s["ts"] and (s["turns"] or s["reply"]) and want(k, s, live_pi)]
                 + [(make_row("", s, live_dsh.get(k), "dsh", k, marked.get(k)), s) for k, s in dsh_items if s["ts"] and (s["turns"] or s["reply"]) and want(k, s, live_dsh)])
    if keep:
        codex.old_context(keep)
    known = side.load()
    claude_ids = {Path(k).stem for k, _ in items}
    codex_ids = {k for k, _ in codex_items}
    agy_ids = {k for k, s in others if s}
    excluded_ids = set(web) | {x for t in term.terms for x in (t.sid, *t.old)} | set(known)
    claude_kind_by_sid = {Path(k).stem: item_kinds[k] for k, _ in items}
    tasks.observe({"claude": live, "agy": live_agy, "codex": live_codex, "pi": live_pi, "dsh": live_dsh},
                  claude_ids, excluded_ids, claude_kind_fn=claude_kind_by_sid.get)
    existing_ids = claude_ids | agy_ids | codex_ids | {k for k, _ in pi_items} | {k for k, _ in dsh_items}
    have = existing_ids
    dsh_ids = {k for k, _ in dsh_items}
    by_map, task_counts = tasks.list_info(live_ids, claude_ids, codex_ids, excluded_ids, existing_ids, codex.subagent_counts_cached(),
                                          agy_ids=agy_ids, agy_subs_cached=agy.subagent_counts_cached(),
                                          dsh_ids=dsh_ids, dsh_subs_cached=dsh.subagent_counts_cached())
    aside = {k: v for k, v in known.items() if v["parent"] in have}  # 主对话删了的，侧聊就当普通对话列出来
    # 哪篇文档在哪些对话里用过；侧聊带着整份主对话，不算
    doc_used = docs.used((k, s) for k, s in [*((Path(k).stem, s) for k, s in items), *others, *codex_items, *pi_items, *dsh_items]
                         if s and not s["auto"] and k not in aside)
    # 不受搜索过滤的运行中列表（含网页里开着的）
    live_by_id = {}
    for r, _ in all_pairs:
        rid = r["id"]
        is_web = rid in web
        if not (r["running"] or is_web):
            continue
        st = (web_terms[rid][1] or r["status"]) if is_web else r["status"]
        title = ("侧聊：" + (known[rid].get("title") or r["title"])) if rid in known and not r["named"] else r["title"]
        item = {"id": rid, "kind": r["kind"], "title": title, "cwd": r["cwd"], "status": st,
                "web": is_web, "auto": r["auto"], "side": aside.get(rid, {}).get("parent", ""),
                "by": by_map.get(rid, ""), "missing": r["missing"]}
        m_bytes = mem_of(rid)
        if m_bytes is not None:
            item["mem"] = m_bytes
        live_by_id[rid] = item
    for sid, (t, st) in web_terms.items():
        if sid in live_by_id:
            continue
        cwd = t.cwd or ""
        title = ("侧聊：" + (known[sid].get("title") or "新对话")) if sid in known else "新对话"
        item = {"id": sid, "kind": t.kind, "title": title, "cwd": cwd.replace(str(HOME), "~", 1), "status": st,
                "web": True, "auto": False, "side": aside.get(sid, {}).get("parent", ""),
                "by": by_map.get(sid, ""), "missing": not (cwd and os.path.isdir(cwd))}
        m_bytes = mem_of(sid)
        if m_bytes is not None:
            item["mem"] = m_bytes
        live_by_id[sid] = item
    sync_webopen({sid: live_by_id[sid]["status"] for sid in web_terms})
    live_list = [live_by_id[k] for k in sorted(live_by_id)]
    rows = search(all_pairs, query)
    # 只查官方 Claude 的上下文上限；套壳的模型名绝不能送去跑 claude -p /context
    tops = usage.windows(sorted({s.get("model") or "" for k, s in items if item_kinds[k] == "claude"}))
    full = {Path(k).stem: [s.get("ctx") or 0, tops.get(s.get("model"), 0) if item_kinds[k] == "claude" else 0] for k, s in items}
    full.update({k: [s.get("ctx") or 0, s.get("max") or 0] for k, s in codex_items})
    full.update({k: [s.get("ctx") or 0, pi.context_window(s.get("model") or "")] for k, s in pi_items})
    full.update({k: [s.get("ctx") or 0, dsh.context_window(s.get("model") or "", s.get("max") or 0)] for k, s in dsh_items})
    for r in rows:
        r["web"] = r["id"] in web
        r["running"] = r["running"] or r["web"]
        if r["web"] and web_terms[r["id"]][1]:
            r["status"] = web_terms[r["id"]][1]
        if r["running"]:
            m_bytes = mem_of(r["id"])
            if m_bytes is not None:
                r["mem"] = m_bytes
        elif r["id"] in slept_map:
            r["nap"] = slept_map[r["id"]]
        r["want"] = wanted.get(r["id"], "")
        r["want_effort"] = wanted_effort.get(r["id"], "")
        r["ctx"] = agy.context(r["id"]) if r["kind"] == "agy" else full.get(r["id"], [0, 0])
        if r["kind"] == "agy" and not r.get("model"):
            r["model"] = agy.model_of(r["id"])
        m = marked.get(r["id"]) or {}
        r["pin"], r["star"], r["arch"] = m.get("pin", 0), m.get("star", 0), put_away(m, r["ts"])
        r["side"] = aside.get(r["id"], {}).get("parent", "")
        r["by"] = by_map.get(r["id"], "")
        br = all_branches.get(r["id"])
        if br:
            r["from"] = br["parent"]
    rows.sort(key=lambda r: (r["pin"], r["running"], r.get("start") or r["ts"], r["id"]), reverse=True)
    all_trashed = trashed()
    trashed_ids = {i["id"] for i in all_trashed}
    trash = search([(dict(make_row(i["path"], i["summary"], None, i.get("kind", "claude"), i["id"], marked.get(i["id"])), trashed=i["deleted"]), i["summary"]) for i in all_trashed], query)
    for r in trash:
        br = all_branches.get(r["id"])
        if br:
            r["from"] = br["parent"]
    trash.sort(key=lambda r: r["trashed"], reverse=True)
    sizes.refresh(TRASH)
    for r in rows + trash:
        r["size"] = sizes.get(r["id"])
        if r["id"] in known and not r["named"]:  # 分出来的记录开头和主对话一样，标题得用侧聊自己的第一句
            r["title"] = "侧聊：" + (known[r["id"]].get("title") or r["title"])
    with _webopen_lock:
        _lost.difference_update(reopened)
        lost_list = sorted(sid for sid in _lost if sid in existing_ids and sid not in trashed_ids)
    turns_map = {Path(k).stem: int(s.get("turns") or 0) for k, s in items}
    turns_map.update({k: int(s.get("turns") or 0) for k, s in others if s})
    turns_map.update({k: int(s.get("turns") or 0) for k, s in codex_items})
    turns_map.update({k: int(s.get("turns") or 0) for k, s in pi_items})
    turns_map.update({k: int(s.get("turns") or 0) for k, s in dsh_items})
    snap, ok_sources = _unread_snapshot(live_res, ok_flags, web_raw, turns_map=turns_map)
    unread.observe(snap, ok_sources=ok_sources, turns_fn=turns_map.get, slept_ids=set(slept_map), from_listing=True)
    auto_ids = (
        {Path(k).stem for k, s in items if s.get("auto")}
        | {k for k, s in others if s and s.get("auto")}
        | {k for k, s in codex_items if s.get("auto")}
        | {k for k, s in pi_items if s.get("auto")}
        | {k for k, s in dsh_items if s.get("auto")}
    )
    unread_out = {
        sid: n for sid, n in unread.counts().items()
        if n > 0 and sid in existing_ids and sid not in trashed_ids and sid not in aside and sid not in by_map
        and (sid not in auto_ids or bool(marked.get(sid)) or sid in all_branches)
    }
    row_kind_map = {r["id"]: r["kind"] for r in rows}
    for sid_w, (t_w, _) in web_terms.items():
        row_kind_map.setdefault(sid_w, t_w.kind)
    sides = [{"id": k, "parent": v["parent"], "title": v.get("title") or "", "at": v["at"],
              "kind": v.get("kind") or row_kind_map.get(k) or row_kind_map.get(v["parent"]) or "claude"}
             for k, v in aside.items() if v.get("at") and (k in have or k in web)]
    sides.sort(key=lambda x: x["at"])
    branches_list = [
        {"id": k, "parent": v["parent"], "at": v.get("at") or "", "mode": v.get("mode") or "", "n": v.get("n") or 0, "time": v.get("time") or ""}
        for k, v in all_branches.items() if k in existing_ids
    ]
    branches_list.sort(key=lambda x: x["time"])
    places_list = disk.places()
    repo_dirs = [r["cwd"] for r in rows if r.get("cwd")] + [r["cwd"] for r in trash if r.get("cwd")] + [x["path"] for x in places_list if x.get("path")]
    auto_map = autodoc.summaries()
    docs_list = [dict(x, auto=auto_map.get(x["id"])) for x in docs.listing(doc_query, doc_used)]
    return {"rows": rows, "trash": trash, "live": live_list, "lost": lost_list, "unread": unread_out, "web": len(web), "shells": [{"id": t.sid, "cwd": disk.short(t.cwd)} for t in term.open_shells()],
            "docs": docs_list, "doc_folders": docs.folders(), "models": usage.models(),
            "codex_models": codex.models(), "agy_models": agy.models(), "claude_efforts": list(CLAUDE_EFFORTS), "agy_efforts": list(agy.EFFORTS),
            "choices": choices.public(),
            "pi_models": pi.models(), "dsh_models": dsh.models(), "agents": agents.public(), "latest": latest(items, others, codex_items, pi_items, dsh_items),
            "places": places_list, "sides": sides, "branches": branches_list, "tasks": task_counts, "assets": library.session_counts(), "force": True, "repos": gitview.repos_of(repo_dirs),
            "nap": {"after": nap.after(), "choices": list(nap.CHOICES)},
            "prefs": prefs.snapshot(),
            "phone": phone.summary()}


_list_lock, _list_last = threading.Lock(), {}


def shared_listing(*args):
    """同时来一堆一样的请求时只算一次：排队等到时，若已有人在我来之后开始算过同样的，直接用它的。"""
    came = time.monotonic()
    with _list_lock:
        hit = _list_last.get("got")
        if hit and hit[0] == args and hit[1] >= came:
            return hit[2]
        began = time.monotonic()
        data = listing(*args)
        if WIN:
            data["os"] = "win"
        got = data, hashlib.md5(json.dumps(data, sort_keys=True).encode()).hexdigest()
        _list_last["got"] = (args, began, got)
        return got


_list_marks = {}  # 版本号 -> (每一项的摘要, [(对话编号, 摘要)])


def list_delta(data, v, old, marks=None):
    """手机手里有 old 这一版时，只给变了的部分。整份有好几百 KB，在外面走流量时不能每几秒发一遍。
    拿不准就返回 None，照旧发整份。"""
    def mark(x):
        return hashlib.md5(json.dumps(x, sort_keys=True).encode()).digest()
    if marks is None:
        marks = _list_marks
    with _list_lock:
        now = marks.pop(v, None) or ({k: mark(x) for k, x in data.items() if k != "rows"}, [(r["id"], mark(r)) for r in data["rows"]])
        marks[v] = now
        while len(marks) > 8:
            del marks[next(iter(marks))]
        was = marks.get(old)
    if not was:
        return None
    rest, rows = now
    before = dict(was[1])
    put = [i for i, (k, m) in enumerate(rows) if before.get(k) != m]
    kept = {k for k, m in rows if before.get(k) == m}
    # 没变的对话前后次序也得没变，手机才拼得回原样。
    if len(dict(rows)) != len(rows) or len(put) > len(rows) // 2 or [k for k, _ in rows if k in kept] != [k for k, _ in was[1] if k in kept]:
        return None
    ids = dict(rows)
    return {"delta": old, "v": v, "put": [[i, data["rows"][i]] for i in put], "drop": [k for k in before if k not in ids],
            "set": {k: data[k] for k in rest if was[0].get(k) != rest[k]}, "del": [k for k in was[0] if k not in rest]}


# 手机上简介默认隐藏，最新进展只有一行。搜索仍在原文上做，展开时再取这几项。
_PREVIEW = ("intro", "prompt", "reply")
_phone_more, _phone_marks = {}, {}


def phone_list(data, v, q):
    rows, trash = data["rows"], data["trash"]
    if "detail" in q:
        ids = set(q["detail"].split(",")[:100])
        return {"detail": {r["id"]: {k: r[k] for k in _PREVIEW} for r in rows + trash if r["id"] in ids}}

    def brief(r):
        out = {k: val for k, val in r.items() if k not in _PREVIEW}
        out["reply"] = r.get("reply", "")[:36]
        if not out["reply"] and r.get("prompt"):
            out["prompt"] = r["prompt"][:36]  # 引用菜单没有回复时显示提问
        return out

    if "ref" in q:
        words = q["ref"].lower().split()
        def matches(r):
            text = "\n".join(r[k] for k in ("title", "project", "cwd", *_PREVIEW)).lower()
            return all(w in text for w in words)
        fields = ("id", "kind", "title", "project", "cwd", "ts", "side", "auto", "named", "pin", "star")
        return {"rows": [dict({k: r.get(k) for k in fields}, reply=(r["reply"] or r["prompt"])[:48])
                         for r in rows if matches(r)]}

    v = "m1-" + v  # 手机和电脑的差异底稿不能混用
    if q.get("v") == v:
        return {"same": True}
    if "pending" in data.get("phone", {}):
        data = dict(data, phone={k: val for k, val in data["phone"].items() if k != "pending"})
    data = dict(data, rows=[brief(r) for r in rows], trash=[brief(r) for r in trash])
    if q.get("d") == "1":
        delta = list_delta(data, v, q.get("v"), _phone_marks)
        if delta:
            return delta
    if q.get("first") != "1" or len(rows) <= 60:
        return dict(data, v=v)
    # 先给全选、分组、计数和滚动需要的字段。按同一版的行号补齐，不怕中途有新对话插队。
    tail, more = [], []
    needed = set(data.get("unread", {})) | set(data.get("lost", []))
    for r in data["rows"][60:]:
        later = {} if r.get("pin") or r.get("running") or r["id"] in needed else {
            k: r[k] for k in ("reply", "prompt", "model", "ctx", "want", "start", "since", "bg") if k in r}
        tail.append({k: x for k, x in r.items() if k not in later})
        more.append(later)
    with _list_lock:
        _phone_more[v] = more
        while len(_phone_more) > 8:
            del _phone_more[next(iter(_phone_more))]
    return dict(data, rows=data["rows"][:60], tail=tail, v=v)


def phone_chat(data, q):
    blocks = data.pop("blocks")
    same = q.get("epoch") == data["epoch"]
    if same and "before" in q:
        blocks = blocks[:max(0, int(q["before"]))]
        data = {"epoch": data["epoch"]}
    else:
        # age 和 quiet 随时钟走，仍给网页更新这两个数。
        live = dict(data["live"])
        clock = {k: live.pop(k) for k in ("age", "quiet") if k in live}
        data["stamp"] = phone.stamp(dict(data, live=live))
        if same and not blocks and q.get("stamp") == data["stamp"]:
            return dict(same=True, **clock)
        if same and int(q.get("since") or 0):
            return dict(data, blocks=blocks)

    # 从末尾往前试整块，保留原来的 i 和 rev。单块也超限时留给用户主动展开。
    limit = 48 * 1024
    start = len(blocks)
    size = 1
    while start:
        at = max(0, start - size)
        raw = json.dumps(dict(data, blocks=blocks[at:]), ensure_ascii=False).encode()
        if len(raw) > limit and len(gzip.compress(raw, 5)) > limit:
            if size == 1:
                break
            size //= 2
        else:
            start = at
            size *= 2
    if blocks and start == len(blocks):
        if same and "before" in q:
            start -= 1
        else:
            last = blocks[-1]
            text = last.get("text") or next((x[1] for x in reversed(last.get("items", [])) if x[1]), "")
            data["preview"] = "这条消息很长，点上方按钮展开全文。\n…" + text[-6000:]
    return dict(data, blocks=blocks[start:], before=start)


def trash_info(sid):
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    try:
        if WIN:
            info = json.loads((TRASH / sid / "info.json").read_text(encoding="utf-8"))
        else:
            info = json.loads((TRASH / sid / "info.json").read_text())
    except (OSError, ValueError):
        raise Fail("回收站里找不到这个对话" if WIN else "废纸篓里找不到这个对话")
    info["id"] = sid
    if info.get("kind") in ("agy", "codex"):
        return info
    if info.get("kind") == "pi":
        if not info.get("path") or not pi.is_session_path(info["path"]):
            raise Fail("回收站里的记录不完整" if WIN else "废纸篓里的记录不完整")
        return info
    if info.get("kind") == "dsh":
        if not info.get("path") or not dsh.is_source_dir_path(info["path"]):
            raise Fail("回收站里的记录不完整" if WIN else "废纸篓里的记录不完整")
        return info
    path = Path(info["path"])
    aid = None
    if path.stem == sid:
        pp = Path(os.path.realpath(path.parent.parent))
        aid = next((a for a, proj in claude_project_dirs() if pp == Path(os.path.realpath(proj))), None)
    if not aid:
        raise Fail("回收站里的记录不完整" if WIN else "废纸篓里的记录不完整")
    info["kind"] = aid
    return info


def trashed():
    out = []
    for p in TRASH.glob("*/info.json"):
        try:
            if any((p.parent / (p.parent.name + x)).exists() for x in (".jsonl", ".db")) or (p.parent / "session").is_dir() or codex.exists(p.parent.name, True):
                out.append(trash_info(p.parent.name))
        except (Fail, KeyError, TypeError):
            continue
    return out


TOOLS = {"Bash": "运行命令", "Read": "读取", "Write": "写入", "Edit": "修改", "WebSearch": "搜索网页",
         "WebFetch": "打开网页", "Agent": "子任务", "Task": "子任务", "Skill": "使用技能", "ToolSearch": "查找工具"}
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


def tool_line(b):
    name, inp = b.get("name") or "", b.get("input") or {}
    if name.startswith("mcp__"):
        name = " · ".join(name.split("__")[1:])
    detail = ""
    if isinstance(inp, dict):
        detail = next((inp[k] for k in ("description", "file_path", "command", "query", "url", "skill", "pattern", "path")
                       if isinstance(inp.get(k), str) and inp[k]), "")
    return TOOLS.get(name, name), detail.replace(str(HOME), "~")[:300]


BG_ON = re.compile(r"(?:Command running in background with ID: |Command was moved to the background \(ID: |Async agent launched successfully\.\s*agentId: )(\w+)")
BG_OFF = re.compile(r"<task-id>(\w+)</task-id>.*?<status>\w+</status>", re.S)


class Chat:
    """一个对话的完整内容。随文件增长增量解析；每块带 rev，网页只取有变化的块。"""

    def __init__(self, path, ino=None, sidechain=False):
        self.path, self.ino, self.offset, self.rev = path, ino, 0, 0
        self.sidechain = sidechain
        self.epoch = secrets.token_hex(6)
        self.blocks, self.seen, self.last, self.api_err = [], set(), "", ""
        self.full = {}  # 还没出结果的命令原文，等你确认时要给你看完整的
        self.open, self.out = {}, {}  # 还没出结果的工具；这一轮每条回复的输出 token
        self.bg, self.names = {}, {}  # 放到后台还没做完的任务：编号 -> [名字, 开始时间]；调用编号 -> 名字
        self.turn_usage, self.turn_last_text = {}, None  # 这一轮按 message.id 去重的 (输入含缓存写, 输出, 读缓存)；本轮最后一条 text 块索引

    def add(self, **b):
        self.rev += 1
        self.blocks.append(dict(b, i=len(self.blocks), rev=self.rev))

    def _usage_dict(self):
        if not self.turn_usage:
            return None
        tin = sum(v[0] for v in self.turn_usage.values())
        tout = sum(v[1] for v in self.turn_usage.values())
        tcache = sum(v[2] for v in self.turn_usage.values())
        if tin + tout + tcache <= 0:
            return None
        return {"in": tin, "out": tout, "cache": tcache}

    def _sync_turn_usage(self):
        if self.turn_last_text is None:
            return
        u = self._usage_dict()
        b = self.blocks[self.turn_last_text]
        if u != b.get("usage"):
            if u:
                b["usage"] = u
            else:
                b.pop("usage", None)
            self.rev += 1
            b["rev"] = self.rev

    def _add_text(self, text, ts):
        if self.turn_last_text is not None:
            prev = self.blocks[self.turn_last_text]
            if "usage" in prev:
                prev.pop("usage", None)
                self.rev += 1
                prev["rev"] = self.rev
        u = self._usage_dict()
        kw = {"k": "text", "text": text, "ts": ts}
        if u:
            kw["usage"] = u
        self.add(**kw)
        self.turn_last_text = len(self.blocks) - 1

    def _reset_turn(self):
        self.turn_usage.clear()
        self.turn_last_text = None

    def step(self, kind, text, ts, detail=""):
        if not self.blocks or self.blocks[-1]["k"] != "steps":
            self.add(k="steps", items=[], start=self.last or ts, end=ts)
        b = self.blocks[-1]
        b["items"].append([kind, text, detail])
        b["end"] = ts or b["end"]
        self.rev += 1
        b["rev"] = self.rev

    def update(self):
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            for line in f:
                if not line.endswith(b"\n"):
                    break
                at, self.offset = self.offset, self.offset + len(line)
                if line.startswith(b'{"type":"') and not line.startswith(KEEP[2:]) and b'"api_error"' not in line:
                    continue
                try:
                    self.take(json.loads(line), at)
                except (ValueError, AttributeError, TypeError):
                    continue

    def local(self, raw, ts):
        """/context、/model 这类命令由 Claude Code 自己处理，命令和输出单独存放。"""
        cmd = re.search(r"<command-name>(.*?)</command-name>", raw, re.S)
        args = re.search(r"<command-args>(.*?)</command-args>", raw, re.S)
        out = re.search(r"<local-command-std(?:out|err)>(.*?)</local-command-std", raw, re.S)
        if cmd:
            self._reset_turn()
            self.add(k="user", text=(cmd[1].strip() + " " + (args[1].strip() if args else "")).strip(), images=[], ts=ts)
        elif out:
            text = re.sub(r"\x1b\[[0-9;]*m", "", out[1]).rstrip()
            if text.strip():
                self.add(k="text", text=text if "\n" not in text else "~~~\n" + text + "\n~~~", ts=ts)

    def track(self, kind, d, msg, content, ts):
        """记住正在做什么：调用了还没回结果的工具，和这一轮已经输出了多少 token。"""
        parts = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        if kind == "assistant":
            for b in parts:
                if b.get("type") == "tool_use" and b.get("id"):
                    self.open[b["id"]] = [*tool_line(b), ts]
                    cmd = (b.get("input") or {}).get("command") if isinstance(b.get("input"), dict) else None
                    if isinstance(cmd, str):
                        self.full[b["id"]] = cmd[:200_000]
            n = (msg.get("usage") or {}).get("output_tokens")
            if isinstance(n, int):  # 一条回复分几行存，每行都带着同一份用量
                self.out[msg.get("id")] = max(n, self.out.get(msg.get("id"), 0))
        else:
            if isinstance(d.get("origin"), dict) and d["origin"].get("kind") == "peer" and self.blocks and self.blocks[-1]["k"] == "text":
                self.out.clear()  # 上一轮已经答完，是别的会话来消息叫起来的新一轮，输出重新算
            done = [b.get("tool_use_id") for b in parts if b.get("type") == "tool_result"]
            for x in done:
                self.open.pop(x, None)
                self.full.pop(x, None)
            if not done and not d.get("isMeta"):
                self.open.clear()
                self.full.clear()
                self.out.clear()

    def behind(self, d):
        """记住放到后台的命令和子任务：开始时回一句编号，做完或被停掉时会来通知。"""
        a = d.get("attachment")
        content = a.get("prompt") if isinstance(a, dict) else (d.get("message") or {}).get("content")
        for b in content if isinstance(content, list) else [{"type": "text", "text": content}]:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                i = b.get("input") or {}
                if b.get("name") in ("Bash", "Agent", "Task"):
                    self.names[b.get("id")] = plain(str(i.get("description") or i.get("command") or "后台任务"))[:80]
                elif b.get("name") in ("TaskStop", "KillShell"):
                    self.bg.pop(str(i.get("task_id") or i.get("shell_id") or ""), None)
            elif b.get("type") == "tool_result":
                m = BG_ON.match(text_of(b.get("content")).lstrip()) if b.get("tool_use_id") in self.names else None
                if m:
                    self.bg[m[1]] = [self.names[b["tool_use_id"]], d.get("timestamp") or ""]
            elif b.get("type") == "text" and "<task-notification>" in str(b.get("text")):
                for x in BG_OFF.findall(b["text"]):
                    self.bg.pop(x, None)

    def doing(self):
        tools = list(self.open.values())
        out = {"bg": list(self.bg.values()), "tool": tools[-1] if tools else None, "tools": len(tools), "out": sum(self.out.values()), "last": self.last}
        if self.api_err:
            out["err"] = self.api_err
        return out

    def take(self, d, at):
        if not d.get("isSidechain"):
            self.behind(d)
        orig = d
        if d.get("type") == "attachment":
            d = queued(d) or {}
        kind, uid = d.get("type"), d.get("uuid")
        if d.get("subtype") == "local_command":
            return self.local(str(d.get("content") or ""), d.get("timestamp") or "")
        if kind == "system" and d.get("subtype") == "api_error" and not d.get("isSidechain"):
            err = d.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or (err.get("error") or {}).get("message") or err.get("type") or err.get("status") or "").strip()
            else:
                msg = str(err or d.get("message") or "").strip()
            att, mx = d.get("retryAttempt"), d.get("maxRetries")
            tail = f" · 重试 {att}/{mx}" if att and mx else (f" · 重试第 {att} 次" if att else "")
            self.api_err = (("API 错误：" + msg[:120]) if msg else "API error") + tail
            self.last = d.get("timestamp") or self.last
            return
        if kind not in ("user", "assistant") or (d.get("isSidechain") and not self.sidechain) or (uid and uid in self.seen):
            return
        if uid:
            self.seen.add(uid)
        ts, msg = d.get("timestamp") or "", d.get("message") or {}
        content = msg.get("content")
        self.track(kind, d, msg, content, ts)
        if kind == "assistant":
            if not d.get("isApiErrorMessage"):
                self.api_err = ""
            u = msg.get("usage")
            if isinstance(u, dict) and msg.get("model") != "<synthetic>":
                mid = msg.get("id") or uid or f"_at_{at}"
                inp = max(0, int(u.get("input_tokens") or 0)) + max(0, int(u.get("cache_creation_input_tokens") or 0))
                out_t = max(0, int(u.get("output_tokens") or 0))
                cache = max(0, int(u.get("cache_read_input_tokens") or 0))
                if inp + out_t + cache > 0:
                    prev = self.turn_usage.get(mid, (0, 0, 0))
                    self.turn_usage[mid] = (max(prev[0], inp), max(prev[1], out_t), max(prev[2], cache))
            emitted = False
            for b in content if isinstance(content, list) else [{"type": "text", "text": content}]:
                if b.get("type") == "text" and (b.get("text") or "").strip():
                    emitted = True
                    if msg.get("stop_reason") == "tool_use":
                        self.step("text", b["text"], ts)
                    else:
                        self._add_text(b["text"], ts)
                elif b.get("type") == "tool_use":
                    emitted = True
                    plan = (b.get("input") or {}).get("plan")
                    if b.get("name") == "ExitPlanMode" and isinstance(plan, str):
                        self._add_text(plan, ts)
                    else:
                        name, detail = tool_line(b)
                        self.step("tool", name, ts, detail)
            if d.get("isApiErrorMessage"):
                err_txt = str(d.get("error") or "").strip()
                if not emitted and err_txt:
                    self.add(k="note", text="API 错误：" + err_txt[:200])
                self.api_err = ("API 错误：" + err_txt[:120]) if err_txt else (self.api_err or "API error")
            self._sync_turn_usage()
        elif d.get("isCompactSummary"):
            self.add(k="note", text="前面的内容已压缩，对话从这里继续")
        else:
            if isinstance(d.get("origin"), dict) and d["origin"].get("kind") == "peer" and self.blocks and self.blocks[-1]["k"] == "text":
                self._reset_turn()
            res = d.get("toolUseResult")
            if isinstance(res, dict) and isinstance(res.get("answers"), dict) and res["answers"]:
                self._reset_turn()
                self.add(k="user", text="\n".join(f"{q}\n→ {a}" for q, a in res["answers"].items()), images=[], ts=ts)
            hu = claude_human_user(orig) if not self.sidechain else None
            if hu:
                self._reset_turn()
                hu_uid, text, hu_content = hu
                n = sum(isinstance(b, dict) and b.get("type") == "image" for b in hu_content) if isinstance(hu_content, list) else 0
                images = [[at, i] for i in range(n)]
                kw = {"k": "user", "text": text, "images": images, "ts": ts}
                if hu_uid:
                    kw["at"] = hu_uid
                self.add(**kw)
            else:
                text = human_text(d)
                raw = text_of(content)
                cmd = re.search(r"<command-name>(.*?)</command-name>", raw, re.S)
                if cmd and not d.get("isMeta"):
                    args = re.search(r"<command-args>(.*?)</command-args>", raw, re.S)
                    text = (cmd[1].strip() + " " + (args[1].strip() if args else "")).strip()
                images = []
                if not d.get("isMeta") and isinstance(content, list):
                    n = sum(isinstance(b, dict) and b.get("type") == "image" for b in content)
                    images = [[at, i] for i in range(n)]
                if text or images:
                    self.api_err = ""
                    self._reset_turn()
                    self.add(k="user", text=text, images=images, ts=ts)
                elif raw.startswith("[Request interrupted"):
                    self.add(k="note", text="你中断了这次执行")
        self.last = ts or self.last


class AgyChat(Chat):
    take = agy.take


chats = OrderedDict()
chat_lock = threading.Lock()
trash_lock = threading.Lock()


def path_of(sid, allow_trash=False):
    sub = tasks.parse_subagent_id(sid)
    if sub:
        parent_sid, hex_id = sub
        parent_path = Path(path_of(parent_sid, allow_trash=allow_trash))
        if parent_path.suffix != ".jsonl" or (claude_agent_of(parent_path) is None and not (allow_trash and parent_path.parent == TRASH / parent_sid)):
            raise Fail("对话编号无效")
        sub_dir = (parent_path.with_suffix("") / "subagents").resolve()
        if not sub_dir.is_dir():
            raise Fail("找不到这个子 Agent 记录")
        cand = sub_dir / f"agent-{hex_id}.jsonl"
        try:
            real = cand.resolve()
            real.relative_to(sub_dir)
        except (OSError, ValueError):
            raise Fail("对话编号无效")
        if real.parent != sub_dir or not real.is_file():
            raise Fail("找不到这个子 Agent 记录")
        return str(real)
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    with lock:
        path = next((k for k in cache if Path(k).stem == sid), None)
        if not path and sid in agy_cache:
            path = str(agy.transcript(sid))
            if not os.path.exists(path):
                raise Fail("这个 agy 对话没有可读的文字记录，可以点“继续”到终端里看")
        if not path and sid in pi_cache:
            path = pi_cache[sid].get("path")
        if not path and sid in dsh_cache:
            path = dsh_cache[sid].get("path")
    if not path:
        hit = claude_file(sid) or pi.path_of(sid) or dsh.path_of(sid)  # 刚新开的，列表还没扫到
        if not hit:
            ap = agy.transcript(sid)
            if ap.exists():
                hit = ap
        path = str(hit) if hit else None
    if not path and allow_trash:
        path = next((str(p) for p in (TRASH / sid / (sid + ".jsonl"), TRASH / sid / "brain" / agy.LOG) if p.exists()), None)
    if not path or not os.path.exists(path):
        raise Fail("找不到这个对话，可能已被清理")
    return path


def is_codex_id(sid):
    return isinstance(sid, str) and bool(UUID.fullmatch(sid)) and codex.exists(sid) is not None


def is_pi_id(sid):
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        return False
    if sid in pi_cache or pi.path_of(sid) is not None:
        return True
    p = TRASH / sid / "info.json"
    if p.is_file():
        try:
            if WIN:
                return json.loads(p.read_text(encoding="utf-8")).get("kind") == "pi"
            else:
                return json.loads(p.read_text()).get("kind") == "pi"
        except (OSError, ValueError):
            pass
    return False


def is_dsh_id(sid):
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        return False
    if sid in dsh_cache or dsh.source_of(sid) is not None or dsh.path_of(sid) is not None:
        return True
    p = TRASH / sid / "info.json"
    if p.is_file():
        try:
            if WIN:
                return json.loads(p.read_text(encoding="utf-8")).get("kind") == "dsh"
            else:
                return json.loads(p.read_text()).get("kind") == "dsh"
        except (OSError, ValueError):
            pass
    return False


def get_chat(sid, is_codex, path, is_pi=False, is_dsh=False):
    """在 chat_lock 下取得已更新的 Chat 对象，供查看和导出共用。"""
    c = chats.get(sid)
    if is_codex:
        c = chats[sid] = c or codex.CodexChat(sid)
    elif is_pi:
        st = os.stat(path)
        if c is None or not isinstance(c, pi.PiChat) or c.path != path or st.st_size < c.offset or c.ino != st.st_ino:
            c = chats[sid] = pi.PiChat(path, st.st_ino)
    elif is_dsh:
        st = os.stat(path)
        if c is None or not isinstance(c, dsh.DshChat) or c.path != path or st.st_size < c.offset or c.ino != st.st_ino:
            c = chats[sid] = dsh.DshChat(path, st.st_ino)
    else:
        st = os.stat(path)
        want_sc = tasks.is_subagent_id(sid)
        if c is None or isinstance(c, (pi.PiChat, dsh.DshChat)) or c.path != path or st.st_size < c.offset or c.ino != st.st_ino or getattr(c, "sidechain", False) != want_sc:
            c = chats[sid] = AgyChat(path, st.st_ino) if path.endswith(agy.LOG) else Chat(path, st.st_ino, sidechain=want_sc)
    chats.move_to_end(sid)
    while len(chats) > 4:
        chats.popitem(last=False)
    c.update()
    return c


glances = {}  # 对话编号 -> (什么时候看的, 看到什么)
err_glances = {}  # 外部终端报错缓存：对话编号 -> (什么时候看的, 报错行)

_TERM_ERR_SKIP = re.compile(
    r"^\s*(?:[─━═\-]{8,}|[❯›>]\s*$|▸▸|bypass permissions|shift\+tab|esc to interrupt|\? for shortcuts|context left|tokens?\b)",
    re.I,
)
_TERM_ERR_RE = re.compile(
    r"(?:"
    r"\bapi\s+error\b"
    r"|\bretrying(?:\.\.\.|…|\s+in\s+\d+)"
    r"|\breconnecting(?:\.\.\.|…|\s+\d+/\d+)"
    r"|\battempt\s+\d+\s*/\s*\d+"
    r"|\brate\s*limit(?:ed|\s+reached|\s+exceeded)?"
    r"|\boverloaded(?:_error)?"
    r"|\bstream\s+disconnected\b"
    r"|\bcredit\s+balance\s+is\s+too\s+low\b"
    r"|\b(?:invalid\s+api\s+key|authentication\s+failed|unauthorized|quota\s+exceeded)\b"
    r"|\bconnection\s+error\b"
    r"|\bhttp\s+(?:401|403|429|500|502|503|504|529)\b"
    r")",
    re.I,
)
_TERM_ERR_PFX = re.compile(r"^[\s*✻✶✢✳✴·•●○⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏⚠✖✗×⎿│]+")


def parse_term_error(seen):
    """从终端画面输入框紧上方提取当前 API/运行错误或重试提示，避免误抓历史输出。"""
    if not seen:
        return ""
    lines = [ln.rstrip() for ln in seen.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        return ""
    win = lines[-12:]
    rules = [i for i, x in enumerate(win) if re.match(r"^\s*[─━═]{12,}\s*$", x)]
    if len(rules) >= 2:
        cut = len(lines) - len(win) + rules[-2]
        tail = lines[:max(0, cut)]
    else:
        tail = list(lines)
        while tail and (not tail[-1].strip() or _TERM_ERR_SKIP.match(tail[-1])):
            tail.pop()
    checked = 0
    for raw in reversed(tail):
        if not raw.strip() or _TERM_ERR_SKIP.match(raw):
            continue
        checked += 1
        if re.match(r"^\s{2,}(?![*✻✶✢✳✴·•⚠✖✗×])", raw) and not re.search(r"\bapi\s+error\b|\bretrying\b|\breconnecting\b", raw, re.I):
            if checked >= 3:
                break
            continue
        cleaned = _TERM_ERR_PFX.sub("", raw).strip()
        if cleaned and _TERM_ERR_RE.search(cleaned):
            return cleaned[:160]
        if checked >= 3:
            break
    return ""


def term_err(sid, live):
    """读取网页终端或外部“终端”App 画面里的当前报错/重试行，供界面实时提示。"""
    if live.get("on"):
        t = term.of(sid)
        if not t or t.kind == "dsh":
            return ""
        return parse_term_error(t.look())
    run = next((x[sid] for x in live_all() if sid in x), None)
    if not run or run.get("tty") in (None, "", "??"):
        err_glances.pop(sid, None)
        return ""
    at, was = err_glances.get(sid, (0, ""))
    if time.time() - at > 2.0:
        err_glances[sid] = (time.time(), was)
        try:
            seen = osa(PEEK, "/dev/" + run["tty"])
            was = parse_term_error("\n".join(seen[2:].rstrip().splitlines()[-24:])) if seen.startswith("ok") else ""
        except Fail:
            was = ""
        err_glances[sid] = (time.time(), was)
    return was


def glance(sid, live):
    """反重力正在做什么：它的记录要等一步做完才写，只能看终端里转着小点的那一行。"""
    t = term.of(sid) if live["on"] else None
    if t:
        return agy.activity(t.look()) if live.get("status") == "busy" else ""
    run = live_all()[1].get(sid)
    if not run or run["status"] != "busy" or run["tty"] == "??":
        return ""
    at, was = glances.get(sid, (0, ""))
    if time.time() - at > 1.5:
        glances[sid] = (time.time(), was)  # 先占上，同时来的请求不重复去看
        try:
            was = agy.activity("\n".join(osa(LOOK, "/dev/" + run["tty"]).rstrip().splitlines()[-24:]))
        except Fail:
            was = ""
        glances[sid] = (time.time(), was)
    return was


cards, answering = {}, threading.Lock()  # 对话编号 -> (什么时候看的, 认出来的提问)


def ask_tty(sid):
    """等你确认的对话开在哪个终端窗口；不在“终端”App 里、或分不清是哪个，返回空。"""
    if WIN:
        return ""
    run = next((x[sid] for x in live_all() if sid in x), None)
    return "/dev/" + run["tty"] if run and run.get("status") == "waiting" and run.get("tty") not in (None, "", "??") else ""


def ask_card(sid, live):
    """它停下来问的是什么、有哪些选项。认不出来就没有，网页会让人到终端里处理。"""
    if live["on"]:
        t = term.of(sid)
        # 刚启动还没登记状态时，可能停在“信任这个文件夹吗”；Codex 这几种的“在等”是看画面猜的，画面一动就变回“忙”，所以忙的时候也看
        look = t and t.kind != "dsh" and (live.get("status") in ("waiting", "", None) or live["status"] == "busy" and agents.family(t.kind) != "claude")
        return asks.parse(t.look()) if look else None
    dev = ask_tty(sid)
    if not dev:
        cards.pop(sid, None)
        return None
    at, was = cards.get(sid, (0, None))
    if time.time() - at > 1.5:
        cards[sid] = (time.time(), was)  # 先占上，同时来的请求不重复去看
        try:
            seen = osa(PEEK, dev)
        except Fail:
            seen = ""
        was = asks.parse(seen[2:]) if seen.startswith("ok") else None
        cards[sid] = (time.time(), was)
    return was


def answer(d, far=False):
    """替你在终端里选一项。先重新看一眼画面，还是网页上那个提问才按，按完再看它有没有往下走。"""
    sid, n = d.get("id"), d.get("n")
    if not isinstance(sid, str) or type(n) is not int:
        raise Fail("请求无效")
    with answering:
        t = term.of(sid)
        dev = "" if t else ask_tty(sid)
        if not t and not dev:
            raise Fail("它现在没有在等你确认")
        if t and t.kind == "dsh":
            raise Fail("请求无效")
        if far and not t:  # 手机能操作的，只有网页里开着的对话
            raise Fail("这个对话开在电脑的终端里，请在电脑上选")

        def now():
            if t:
                return asks.parse(t.look())
            seen = osa(PEEK, dev)
            return asks.parse(seen[2:]) if seen.startswith("ok") else None
        card = now()
        if not card or card["sig"] != d.get("sig"):
            cards.pop(sid, None)
            raise Fail("提问已经变了，请看新的内容再选")
        if not 0 <= n < len(card["options"]) or card["options"][n].get("write"):
            raise Fail("这一项要到终端里打字")
        keys = asks.moves(card, n)
        if t:
            try:
                if keys:  # 先挪过去，看到光标停在那一项上了再按回车
                    t.key(keys)
                    for _ in range(30):
                        time.sleep(0.1)
                        card = now()
                        if not card or card["sig"] != d["sig"] or card["on"] == n:
                            break
                    if not card or card["sig"] != d["sig"] or card["on"] != n:
                        raise Fail("没能选中这一项，请到终端里处理")
                t.key("\r")
            except OSError:
                if WIN and isinstance(sys.exception(), term.InputError):
                    raise Fail(str(sys.exception()))
                raise Fail("这个对话已经结束")
        elif osa(TYPE, dev, keys) != "ok":  # 方向键和回车一次送进去，不会多出一个回车误答下一个提问
            raise Fail("终端窗口找不到了，请到终端里处理")
        cards.pop(sid, None)
        _live["at"] = 0
        for _ in range(10):
            time.sleep(0.3)
            card = now()
            if not card or card["sig"] != d["sig"]:
                return ""
        return "已经选了，但终端里还是同样的提问，可能是又问了一次"


def chat(sid, epoch, since):
    is_sub = tasks.is_subagent_id(sid)
    is_codex = not is_sub and is_codex_id(sid)
    is_pi = not is_sub and not is_codex and is_pi_id(sid)
    is_dsh = not is_sub and not is_codex and not is_pi and is_dsh_id(sid)
    live = {"on": False} if is_sub else term.state(sid)
    aside = None if is_sub else side.of(sid)
    br = None if is_sub else branch.of(sid)
    if live.get("moved"):
        _queue_move(sid, live["moved"])
    if aside and live.get("moved"):
        side.moved(sid, live["moved"], replace=(agents.family(live.get("kind") or aside.get("kind") or "") != "claude"))
    if is_dsh:
        dsh.sync_sid(sid)
    dsh_now, dsh_ask, agy_bg = "", None, []
    if live.get("on") and live.get("kind") == "dsh":
        t_live = term.of(sid)
        if t_live:
            d_info = t_live.info()
            dsh_now = d_info.get("now") or ""
            dsh_ask = d_info.get("ask")
    elif live.get("on") and live.get("kind") == "agy":
        t_live = term.of(sid)
        if t_live:
            agy_bg = t_live.info().get("bg") or []
    try:
        path = None if is_codex else path_of(sid, True)
    except Fail:
        if live["on"] or "failed" in live or "moved" in live or aside:  # 新对话、新侧聊还没写下第一条记录
            doing_val = {"now": glance(sid, live), **({"bg": agy_bg} if agy_bg else {})} if live.get("kind") == "agy" else ({"now": dsh_now, "ask": dsh_ask} if live.get("kind") == "dsh" else None)
            card = ask_card(sid, live) if live["on"] and live.get("kind") != "dsh" else None
            if card:
                doing_val = dict(doing_val or {}, card=card)
            t_err = term_err(sid, live)
            if t_err:
                doing_val = dict(doing_val or {}, err=t_err)
            aside_out = dict(aside, kind=aside.get("kind") or kind_of(aside["parent"]) or "claude") if aside else None
            return {"epoch": "new", "rev": 0, "blocks": [], "live": live, "side": aside_out, "branch": br, "doing": doing_val, "queue": _queue_public(sid)}
        raise
    card = None if is_sub or is_dsh else ask_card(sid, live)
    if card and live["on"] and live.get("status") == "busy":
        live = dict(live, status="waiting")
    now = dsh_now if is_dsh else (glance(sid, live) if not is_sub and not is_codex and not is_pi and path.endswith(agy.LOG) else "")
    t_err = "" if is_sub else term_err(sid, live)
    with chat_lock:
        c = get_chat(sid, is_codex, path, is_pi, is_dsh)
        if epoch != c.epoch:
            since = 0
        doing_d = dict(c.doing() or {}, now=now)
        if t_err:
            doing_d["err"] = t_err
        if agy_bg:
            doing_d["bg"] = agy_bg
        if dsh_ask:
            doing_d["ask"] = dsh_ask
        if card:
            doing_d["card"] = asks.whole(card, list(getattr(c, "full", {}).values()))
        aside_out = dict(aside, kind=aside.get("kind") or kind_of(sid) or "claude") if aside else None
        return {"epoch": c.epoch, "rev": c.rev, "live": live, "side": aside_out, "branch": br, "doing": doing_d, "queue": _queue_public(sid), "blocks": [dict(b) for b in c.blocks if b["rev"] > since]}


def chat_meta(sid):
    """取得对话元数据（标题、来源、目录、时间），废纸篓和全部来源都支持。"""
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    try:
        m = marks().get(sid)
    except Fail:
        m = None
    if (TRASH / sid / "info.json").exists():
        info = trash_info(sid)
        return make_row(info["path"], info["summary"], None, info.get("kind", "claude"), sid, m)
    if is_codex_id(sid):
        with lock:
            s = codex.scan(blank).get(sid)
        if not s:
            ex = codex.exists(sid)
            s = dict(blank(), cwds=[ex[1]] if ex and ex[1] else [])
        return make_row("", s, None, "codex", sid, m)
    with lock:
        scan()
        hit = next(((k, dict(s)) for k, s in cache.items() if Path(k).stem == sid), None)
        agy_s = agy.finish(sid, agy_cache[sid], agy.index().get(sid) or {}) if not hit and sid in agy_cache else None
        pi_s = dict(pi_cache[sid]) if not hit and agy_s is None and sid in pi_cache else None
        dsh_s = dict(dsh_cache[sid]) if not hit and agy_s is None and pi_s is None and sid in dsh_cache else None
    if hit:
        return make_row(hit[0], hit[1], None, claude_agent_of(hit[0]) or "claude", sid, m)
    if agy_s is not None:
        return make_row("", agy_s, None, "agy", sid, m)
    if pi_s is not None:
        return make_row("", pi_s, None, "pi", sid, m)
    if dsh_s is not None:
        return make_row("", dsh_s, None, "dsh", sid, m)
    path = path_of(sid, True)
    kind = "agy" if path.endswith(agy.LOG) else "pi" if pi.is_session_path(path) else "dsh" if dsh.is_session_path(path) else (claude_agent_of(path) or "claude")
    return make_row(path, blank(), None, kind, sid, m)


def fulltext_search(query, who=""):
    if not (query or "").strip():
        fulltext.cancel(who)
        return {"hits": {}, "partial": []}
    with lock:
        scan()
        have = {Path(k).stem for k in cache}
        aside = {k for k, v in side.load().items() if v["parent"] in have}  # 侧聊里带着整份主对话，不排除就会搜出重复的
        claude_files = [(Path(k).stem, k) for k in cache if Path(k).stem not in aside]
        agy_files = [(sid, str(agy.transcript(sid))) for sid in agy_cache]
        codex_ids = set(codex.scan(blank))
        pi_files = [(sid, s["path"]) for sid, s in pi_cache.items() if s.get("path")]
        dsh_files = [(sid, s["path"]) for sid, s in dsh_cache.items() if s.get("path")]
    return fulltext.search(query, claude_files=claude_files, agy_files=agy_files, codex_ids=codex_ids, pi_files=pi_files, dsh_files=dsh_files, who=who)


def whole_chat(sid):
    meta = chat_meta(sid)
    is_codex = meta["kind"] == "codex"
    is_pi = meta["kind"] == "pi"
    is_dsh = meta["kind"] == "dsh"
    if is_dsh:
        dsh.sync_sid(sid)
    path = None if is_codex else path_of(sid, True)
    with chat_lock:
        c = get_chat(sid, is_codex, path, is_pi, is_dsh)
        return meta, [dict(b, items=[list(x) for x in b["items"]]) if b.get("k") == "steps" else dict(b) for b in c.blocks]


def export_chat(sid, brief=False, carry=False):
    meta, blocks = whole_chat(sid)
    if carry:
        full = share.export(meta, blocks)
        if len(full["text"].encode("utf-8")) <= CARRY_MAX_BYTES:
            return dict(full, brief=False)
        res = share.brief(meta, blocks)
        if not res["text"]:
            return dict(full, brief=False)
        return dict(res, brief=True)
    if not brief:
        return share.export(meta, blocks)
    res = share.brief(meta, blocks)
    if not res["text"]:
        raise Fail("这个对话还没有内容")
    return res


def image(sid, at, n):
    if is_codex_id(sid):
        return codex.image(sid, at, n)
    is_pi = is_pi_id(sid)
    is_dsh = not is_pi and is_dsh_id(sid)
    path = path_of(sid, True)
    if is_pi:
        kind, data = pi.image(sid, at, n, path=path)
        if kind not in IMAGE_TYPES:
            raise Fail("不支持的图片")
        return kind, data
    if is_dsh:
        kind, data = dsh.image(sid, at, n, path=path)
        if kind not in IMAGE_TYPES:
            raise Fail("不支持的图片")
        return kind, data
    with open(path, "rb") as f:
        f.seek(at)
        d = json.loads(f.readline())
    if path.endswith(agy.LOG):
        kind, data = agy.image(path[:-len(agy.LOG)], sid, d, n)
        if kind not in IMAGE_TYPES:
            raise Fail("不支持的图片")
        return kind, data
    d = queued(d) or d
    src = [b for b in d["message"]["content"] if b.get("type") == "image"][n]["source"]
    if src.get("type") != "base64" or src.get("media_type") not in IMAGE_TYPES:
        raise Fail("不支持的图片")
    return src["media_type"], base64.b64decode(src["data"])


JUMP = '''on run argv
  set target to item 1 of argv
  tell application "Terminal"
    repeat with w in windows
      try
        repeat with t in tabs of w
          if tty of t is target then
            if miniaturized of w then set miniaturized of w to false
            set selected of t to true
            set frontmost of w to true
            activate
            return "ok"
          end if
        end repeat
      end try
    end repeat
  end tell
  return "none"
end run'''

# 开头垫一个空格：终端启动时若弹出 [y/n] 提问（compinit、oh-my-zsh 更新），会吃掉第一个字符，不能让它吃掉 cd 的 c
OPEN = '''on run argv
  tell application "Terminal"
    do script " " & (item 1 of argv)
    activate
  end tell
  return "ok"
end run'''


class Fail(Exception):
    pass


TAB = """on run argv
  tell application "Terminal"
    repeat with w in windows
      try
        repeat with t in tabs of w
          if tty of t is (item 1 of argv) then
            %s
          end if
        end repeat
      end try
    end repeat
  end tell
  return "none"
end run"""
TYPE = TAB % 'do script (item 2 of argv) in t\n            return "ok"'  # 送字加一个回车，不切换窗口
LOOK = TAB % 'return "ok" & (history of t)'
PEEK = LOOK.replace("on run argv\n", 'on run argv\n  if application "Terminal" is not running then return "none"\n', 1)  # 自动去看的用这个，不会把没开的“终端”打开


def osa(script, *args):
    if WIN:
        raise Fail("Windows 不支持直接控制外部终端窗口")
    try:
        r = subprocess.run(["osascript", "-", *args], input=script, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise Fail("终端没有响应。如果弹出了授权窗口，请点“允许”后再试。")
    if r.returncode:
        if "-1743" in r.stderr:
            raise Fail("没有控制“终端”的权限。请到 系统设置 → 隐私与安全性 → 自动化 里打开。")
        raise Fail("终端操作失败：" + r.stderr.strip()[:200])
    return r.stdout.strip()


def act_codex(sid, action, skip, model="", effort=""):
    run = _running_strict(codex.running, sid).get(sid) if WIN else codex.running().get(sid)
    if WIN:
        if action == "open" and run:
            if run["app"]:
                osapi.open_path("codex://threads/" + sid)
                return "已在 ChatGPT App 里打开"
            raise Fail("这个对话正在外部终端运行，请手动切换窗口")
        archived, cwd = codex.exists(sid)
        if archived:
            raise Fail("这个对话已归档，请先恢复")
        if not os.path.isdir(cwd):
            raise Fail("原目录已不存在：" + cwd)
        if action == "open":
            model, effort = wanted.get(sid, ""), wanted_effort.get(sid, "")
        check_codex_model(model)
        check_codex_effort(effort)
        osapi.open_terminal(agents.argv("codex", codex.args(sid if action == "open" else None, skip, model=model, effort=effort)), cwd, env=agents.proxy_env("codex"))
        return "已在新终端继续对话" if action == "open" else "已新开对话"
    if action == "open" and run:
        if run.get("app"):
            subprocess.run(["open", "codex://threads/" + sid], timeout=20)
            return "已在 ChatGPT App 里打开"
        if run.get("exec"):
            raise Fail("这个对话正在后台命令（codex exec）里运行，没有终端窗口可跳转")
        tty, state = codex_probe(sid, run)
        if state == "gone" and run.get("daemon") and run.get("status") != "busy":
            run = None
        else:
            if tty != "??" and osa(JUMP, "/dev/" + tty) == "ok":
                return "已跳转到终端"
            if state == "other":
                raise Fail("这个对话正在其他终端或编辑器里运行，无法自动跳转，请手动切换")
            raise Fail("这个对话正在运行，但分不清是哪个终端窗口（同一目录开了多个 Codex，或在后台运行），请手动切换")
    archived, native_cwd = codex.exists(sid)
    if archived:
        raise Fail("这个对话已归档，请先恢复")
    ov = _cwd_override(sid)
    cwd = ov or native_cwd
    if not cwd or not os.path.isdir(cwd):
        raise Fail("原目录已不存在：" + (cwd or "未知"))
    use_model = wanted.get(sid, "") if action == "open" else model
    use_effort = wanted_effort.get(sid, "") if action == "open" else effort
    check_codex_model(use_model)
    check_codex_effort(use_effort)
    osa(OPEN, "cd " + shlex.quote(cwd) + " && " + shlex.join(agents.argv("codex", codex.args(sid if action == "open" else None, skip, model=use_model, effort=use_effort, cd=cwd if (action == "open" and ov) else ""))))
    if action == "open":
        wanted.pop(sid, None)
        wanted_effort.pop(sid, None)
    return "已在新终端继续对话" if action == "open" else "已新开对话"


SETTINGS = HOME / ".claude/settings.json"
start_lock = threading.Lock()


def claude_args(skip, *rest, kind="claude"):
    return agents.argv(kind, ["claude", *(["--dangerously-skip-permissions"] if skip else []), *rest])


FILES = HERE / "files"  # 网页贴进来、又找不到原文件的，存在这里
PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
CONVERT = {".heic", ".heif", ".tif", ".tiff", ".bmp"}
# 网页拿不到文件的原始路径，但同一台电脑的剪贴板 / 拖拽板里有；系统要求逐次询问时就不读，改用副本
ORIGIN = """ObjC.import('AppKit');function run(a){
const pb=a[0]==='drag'?$.NSPasteboard.pasteboardWithName('Apple CFPasteboard drag'):$.NSPasteboard.generalPasteboard;
let ask=0;try{ask=Number(pb.accessBehavior)}catch(e){}
if(ask===1||ask===3)return '[]';
const l=pb.readObjectsForClassesOptions($([$.NSURL]),$({NSPasteboardURLReadingFileURLsOnlyKey:true}));
return JSON.stringify(l.isNil()?[]:l.js.map(u=>u.filePathURL.path.js))}"""


def same_name(a, b):
    return unicodedata.normalize("NFC", a).replace(":", "/") == unicodedata.normalize("NFC", b).replace(":", "/")


def origin(d):
    """按名字和大小在剪贴板 / 拖拽板里认出原文件，认不出的返回 null。"""
    files = d.get("files")
    if d.get("from") not in ("paste", "drag") or not isinstance(files, list):
        raise Fail("请求无效")
    if WIN:
        return [None] * len(files)
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", "-", d["from"]], input=ORIGIN, capture_output=True, text=True, timeout=4)
        paths = json.loads(r.stdout or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        paths = []
    out = []
    for f in files:
        hit = None
        for p in paths:
            try:
                if same_name(os.path.basename(p), str(f.get("name"))) and (os.path.isdir(p) or os.path.getsize(p) == f.get("size")):
                    hit = {"path": p, "dir": os.path.isdir(p)}
                    break
            except OSError:
                continue
        out.append(hit)
    return out


def new_file(name):
    name = re.sub(r"[\x00-\x1f\x7f/:\\]", "_", os.path.basename(name)).strip().lstrip(".")[-120:] or "文件"
    if WIN and (osapi.win_valid_name(name) or not osapi.win_plain(FILES, fixed=True)):
        raise Fail("文件路径无效")
    FILES.mkdir(mode=0o700, exist_ok=True)
    box = FILES / (time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3))
    box.mkdir(mode=0o700)
    return box / name


def split_files(files):
    """图片单独附进去，其他文件把路径写在话后面。"""
    images, others = [], []
    if not isinstance(files, list) or len(files) > 50:
        raise Fail("一次最多带 50 个文件")
    for p in files:
        if WIN and not osapi.win_plain(p):
            raise Fail("文件路径无效")
        if not isinstance(p, str) or not os.path.isabs(p) or re.search(r"[\x00-\x1f]", p) or not os.path.exists(p):
            raise Fail("文件已经不在了：" + str(p))
        ext = Path(p).suffix.lower()
        if ext in CONVERT and os.path.isfile(p):
            if WIN:
                others.append(p)
                continue
            to = new_file(Path(p).stem + ".jpg")
            try:
                ok = subprocess.run(["/usr/bin/sips", "-s", "format", "jpeg", p, "--out", str(to)], capture_output=True, timeout=30).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
            (images if ok and to.exists() else others).append(str(to) if ok and to.exists() else p)
        else:
            (images if ext in PICTURES and os.path.isfile(p) else others).append(p)
    return images, others


def message(text, files):
    images, others = split_files(files or [])
    text = clean_text(text, bool(images or others))
    return "\n".join([text] * bool(text) + others), images


def clean_text(text, may_empty=False):
    if not isinstance(text, str) or not text.strip() and not may_empty:
        raise Fail("还没有输入内容")
    if len(text.encode()) > 200_000:
        raise Fail("内容太长，请存成文件后把路径发给 Claude")
    return text.replace("\r\n", "\n").replace("\0", "").strip()


def web_start(sid, cwd, args, kind="claude", known=True, first=""):
    tasks.mark_web(sid)
    _live["at"] = 0
    try:
        return term.start(sid, cwd, args, kind, known, first=first)
    except OSError as e:
        raise Fail(f"启动失败：{e}")


def web_begin(sid, cwd, args, text, images, kind="claude"):
    tasks.mark_web(sid)
    if WIN and isinstance(term.plat.resolve(args[:1], term.agent_env(kind)), term.plat.Batch):
        # 侧聊的设置是固定 JSON，提示词则等 Claude 空闲再送入。
        tmp = None
        if "--settings" in args:
            tmp = tempfile.TemporaryDirectory()
            path = Path(tmp.name) / "settings.json"
            i = args.index("--settings") + 1
            path.write_text(args[i], encoding="utf-8")
            args = [*args[:i], str(path), *args[i+1:]]
        t = web_start(sid, cwd, args, kind)
        t._settings = tmp
        t.later(text, images)
        return
    if images:
        web_start(sid, cwd, args, kind).later(text, images)
    else:
        web_start(sid, cwd, [*args, "--", text], kind)


def _stop_job(sid, kind, run):
    job = run.get("job")
    fresh = _running_strict(running)
    if (not isinstance(job, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*", job)
            or [k for k, r in fresh.items() if r.get("job") == job] != [sid]
            or not run.get("start") or fresh[sid].get("start") != run["start"] or fresh[sid]["pid"] != run["pid"]
            or fresh[sid].get("agent") != kind or fresh[sid].get("written", 0) < run["start"]):
        raise Fail("无法确认后台任务，请手动退出")
    usage.shell(agents.argv(kind, ["claude", "stop", job]), 30, aid=kind)


def take_back(sid, run, kind="claude"):
    """对话被转成了 Claude 的后台代理：空闲时用官方命令停掉（记录保留），好在网页里接上。"""
    if run["status"] != "idle":  # 包括 shell：话说完了，但后台命令还在跑
        raise Fail("这个对话正在后台执行，等它做完再发")
    if WIN:
        _stop_job(sid, kind, run)
    else:
        usage.shell(agents.argv(kind, ["claude", "stop", run["job"]]), 30)
    for _ in range(30):
        if sid not in running():
            return
        time.sleep(0.2)
    raise Fail("没能把这个对话从后台接回来，请到终端里处理")


wanted = {}  # 对话编号 -> 下一句起要用的模型
wanted_effort = {}  # 对话编号 -> 下一句起要用的推理强度
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
CODEX_EFFORTS = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")

_q_lock = threading.Lock()
_msg_queue = {}  # sid -> [{"qid", "text", "send_text", "images", "files", "skip", "at"}]
_q_workers = set()


def _queue_public(sid):
    with _q_lock:
        return [{"qid": x["qid"], "text": x["text"], "files": x["files"], "at": x["at"]} for x in _msg_queue.get(sid, ())]


def _queue_move(old, new):
    if not old or not new or old == new:
        return
    with _q_lock:
        items = _msg_queue.pop(old, None)
        if items:
            _msg_queue.setdefault(new, []).extend(items)
            _ensure_queue_worker(new)


def _queue_clear(sid):
    with _q_lock:
        _msg_queue.pop(sid, None)


def _ensure_queue_worker(sid):
    if sid in _q_workers:
        return
    _q_workers.add(sid)

    def run():
        cur_sid = sid
        try:
            while True:
                with _q_lock:
                    q = _msg_queue.get(cur_sid)
                    if not q:
                        _msg_queue.pop(cur_sid, None)
                        return
                t = term.of(cur_sid)
                if not t or not t.alive:
                    _queue_clear(cur_sid)
                    return
                if t.sid != cur_sid:
                    _queue_move(cur_sid, t.sid)
                    cur_sid = t.sid
                    continue
                st = t.info().get("status")
                has_swap = bool(wanted.get(cur_sid) or wanted_effort.get(cur_sid))
                can_run = (st == "idle" if has_swap else st in ("idle", "shell")) and not t.opening
                if can_run:
                    with _q_lock:
                        q = _msg_queue.get(cur_sid)
                        if not q:
                            _msg_queue.pop(cur_sid, None)
                            return
                        item = q.pop(0)
                        if not q:
                            _msg_queue.pop(cur_sid, None)
                    try:
                        if has_swap:
                            say(cur_sid, item["send_text"], item["skip"], files=item["images"])
                        elif agents.family(t.kind) == "claude":
                            t.say(item["send_text"], item["images"])
                        else:
                            t.say(with_paths(item["send_text"], item["images"]))
                        drop_lost(cur_sid)
                        unread.clear(cur_sid)
                    except (OSError, Fail):
                        _queue_clear(cur_sid)
                        return
                    time.sleep(1.0)
                else:
                    time.sleep(0.25)
        finally:
            with _q_lock:
                _q_workers.discard(sid)
                _q_workers.discard(cur_sid)

    threading.Thread(target=run, daemon=True).start()


def unqueue(sid, qid):
    if not isinstance(sid, str) or not isinstance(qid, str) or not qid:
        raise Fail("请求无效")
    with _q_lock:
        q = _msg_queue.get(sid) or []
        idx = next((i for i, x in enumerate(q) if x["qid"] == qid), -1)
        if idx < 0:
            raise Fail("这条消息已经发给 AI 了，无法撤回")
        item = q.pop(idx)
        if not q:
            _msg_queue.pop(sid, None)
    return {"ok": True, "text": item["text"], "files": item["files"], "message": "已撤回排队消息"}


def recall(sid):
    """撤回正在执行的消息：还没真正送进终端就直接取消；已经开始执行则发 Esc 中断，让前端把内容退回输入框编辑。"""
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能操作")
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    t = term.of(sid)
    if not t:
        kind = kind_of(sid)
        fam = agents.family(kind) or kind
        run = (codex.running() if fam == "codex" else pi.running() if fam == "pi" else dsh.running() if fam == "dsh" else agy.running() if fam == "agy" else running()).get(sid)
        if run:
            raise Fail("这个对话在电脑终端里运行，请到终端按 Esc 中断")
        raise Fail("这个对话现在没有在网页里执行，无法撤回")
    cancelled = t.cancel_pending()
    if cancelled:
        return {"ok": True, "cancelled_pending": True, "text": cancelled.get("text") or "", "message": "已取消发送，内容已放回输入框"}
    st = t.info().get("status")
    try:
        t.key("\x1b")
    except OSError:
        raise Fail("这个对话已经结束")
    return {
        "ok": True,
        "cancelled_pending": False,
        "interrupted": st in ("busy", "waiting", ""),
        "message": "已中断执行并撤回，内容已放回输入框",
    }


def model_args(model):
    if model and model not in usage.MODELS:
        raise Fail("没有这个模型")
    return ["--model", model] if model else []


def effort_args(effort):
    if effort and effort not in CLAUDE_EFFORTS:
        raise Fail("不支持这个推理强度")
    return ["--effort", effort] if effort else []


def check_codex_model(model):
    if not model:
        return ""
    valid = {m["id"] for m in codex.models()}
    if valid and model not in valid and not re.fullmatch(r"[\w.:/-]{1,80}", model):
        raise Fail("没有这个模型")
    return model


def check_codex_effort(effort):
    if not effort:
        return ""
    if effort not in CODEX_EFFORTS:
        raise Fail("不支持这个推理强度")
    return effort


def check_agy_model(model):
    if not model:
        return ""
    if not agy.valid_model(model):
        raise Fail("没有这个模型")
    return model


def check_agy_effort(effort):
    if not effort:
        return ""
    if effort not in agy.EFFORTS:
        raise Fail("不支持这个推理强度")
    return effort


def check_pi_model(model):
    if not model:
        return ""
    valid = {m["id"] for m in pi.models()}
    if model not in valid:
        raise Fail("没有这个模型")
    return model


def check_dsh_model(model):
    if not model:
        return ""
    valid = {m["id"] for m in dsh.models()}
    if model not in valid:
        raise Fail("没有这个模型")
    return model


def can_swap(t):
    """换模型/推理强度要重启这个对话的进程，不能打断正在做的事。"""
    status = t.info().get("status")
    who = (agents.get(t.kind) or {}).get("name") or t.kind
    if status == "shell":
        raise Fail("这个对话还有后台命令在跑，等它跑完再切换")
    if status != "idle" or t.opening:
        raise Fail(f"{who} 还在忙，等它做完再切换")


def set_model(sid, model=None, effort=None):
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能操作")
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    t = term.of(sid)
    aside = side.of(sid)
    kind = t.kind if t else ((aside.get("kind") if aside else None) or kind_of(sid))
    if kind == "pi":
        check_pi_model(model or "")
        if t and t.info().get("status") == "idle" and not t.opening:
            cwd, skip = t.cwd, t.skip
            t.stop()
            wanted.pop(sid, None)
            web_start(sid, cwd, agents.argv("pi", pi.args(sid, skip, "", model or "")), "pi", True)
            if model:
                swapped[sid] = ((pi_cache.get(sid) or {}).get("model") or "", model)
            return "已切换模型" if model else "已恢复默认模型"
        if model:
            wanted[sid] = model
        else:
            wanted.pop(sid, None)
        return ("已预约，本轮完成后下一句生效" if t else "下一句起生效") if model else "不换了，继续用现在的模型"
    if kind == "dsh":
        check_dsh_model(model or "")
        if t and t.info().get("status") == "idle" and not t.opening:
            wanted.pop(sid, None)
            if model:
                try:
                    t.say(f"/model {model}")
                except OSError:
                    raise Fail("这个对话刚刚结束，请重试")
                swapped[sid] = ((dsh_cache.get(sid) or {}).get("model") or "", model)
                return "已切换模型"
            swapped.pop(sid, None)
            return "已恢复默认模型"
        if model:
            wanted[sid] = model
        else:
            wanted.pop(sid, None)
        return ("已预约，本轮完成后下一句生效" if t else "下一句起生效") if model else "不换了，继续用现在的模型"
    if kind == "codex":
        if model is not None:
            check_codex_model(model)
        if effort is not None:
            check_codex_effort(effort)
        live_ok = False
        if (model or effort) and codex.set_live(sid, model=model or "", effort=effort or ""):
            live_ok = True
            if model:
                wanted.pop(sid, None)
            if effort:
                wanted_effort.pop(sid, None)
            return "已实时切换 Codex 设置，下一句生效（无需重开）"
        if not live_ok:
            if model is not None:
                if model:
                    wanted[sid] = model
                else:
                    wanted.pop(sid, None)
            if effort is not None:
                if effort:
                    wanted_effort[sid] = effort
                else:
                    wanted_effort.pop(sid, None)
        busy = bool(t and (t.info().get("status") != "idle" or t.opening))
        return ("已预约，本轮完成后下一句生效" if busy else "下一句起生效") if (model or effort) else "已恢复默认设置"
    if kind == "agy":
        if model is not None:
            check_agy_model(model)
        if effort is not None:
            check_agy_effort(effort)
        if model is not None:
            if model:
                wanted[sid] = model
            else:
                wanted.pop(sid, None)
        if effort is not None:
            if effort:
                wanted_effort[sid] = effort
            else:
                wanted_effort.pop(sid, None)
        busy = bool(t and (t.info().get("status") != "idle" or t.opening))
        return ("已预约，本轮完成后下一句生效" if busy else "下一句起生效") if (model or effort) else "已恢复默认设置"
    if kind != "claude":
        raise Fail("这个工具不支持在这里换模型")
    if model is not None:
        model_args(model)
    if effort is not None:
        effort_args(effort)
    if model is not None:
        if model:
            wanted[sid] = model
        else:
            wanted.pop(sid, None)
    if effort is not None:
        if effort:
            wanted_effort[sid] = effort
        else:
            wanted_effort.pop(sid, None)
    busy = bool(t and (t.info().get("status") != "idle" or t.opening))
    return ("已预约，本轮完成后下一句生效" if busy else "下一句起生效") if (model or effort) else "已恢复默认设置"


def parked(t):
    """在终端画面里按 ← 之类会把对话转到后台，换成新编号；返回新编号。"""
    job = t.info().get("parkedJobId")
    return next((sid for sid, r in running().items() if job and r["job"] == job), None)


def kind_of(sid):
    if is_codex_id(sid):
        return "codex"
    if sid in agy_cache:
        return "agy"
    if is_pi_id(sid):
        return "pi"
    if is_dsh_id(sid):
        return "dsh"
    with lock:
        hit = next((k for k in cache if Path(k).stem == sid), None)
    if not hit:
        p = claude_file(sid)
        hit = str(p) if p else None
    return (claude_agent_of(hit) if hit else None) or "claude"


def with_paths(text, images):
    """没法贴图的地方，把图片路径写在正文后面，它们自己会去读。"""
    return "\n".join([text] * bool(text) + list(images))


def asking(dev):
    return bool(term.ASKING.search("\n".join(osa(LOOK, dev).rstrip().splitlines()[-18:])))


def shows(sid, seen):
    """这个终端画面里是不是这个 Codex 对话：找它最后两句提问或最后回复的结尾几行。"""
    if not seen or not seen.startswith("ok"):
        return False
    flat = lambda s: re.sub(r"[\W_]+", "", s)
    with chat_lock:
        blocks = [dict(b) for b in get_chat(sid, True, None).blocks]
    users = [b["text"] for b in reversed(blocks) if b["k"] == "user" and b.get("text")][:2]
    replies = [b["text"] for b in reversed(blocks) if b["k"] == "text" and b.get("text")][:2]
    marks = [flat(u)[:20] for u in users]
    for r in replies:
        marks += [flat(x)[-20:] for x in [x for x in r.splitlines() if x.strip()][-4:]]
    seen = flat(seen[2:])
    return any(len(m) >= 4 and m in seen for m in marks)


def codex_probe(sid, run):
    """判断 Codex 外部终端归属，返回 (tty, state)：ok / gone / other / ambig。"""
    near = run.get("near") or []
    if not near:
        tty = run.get("tty") or "??"
        return (tty, "ok" if tty != "??" else "ambig")
    views = [(x, osa(LOOK, "/dev/" + x)) for x in near]
    hits = [x for x, s in views if s.startswith("ok") and shows(sid, s)]
    if len(hits) == 1:
        return (hits[0], "ok")
    if len(hits) > 1:
        return ("??", "ambig")
    unseen = [x for x, s in views if not s.startswith("ok")]
    if not unseen:
        return ("??", "gone")
    if len(unseen) == len(views):
        return ("??", "other")
    return ("??", "ambig")


def codex_tty(sid, run):
    """对话开在哪个终端窗口。命令行里带着编号的直接认；否则逐个看画面，只有一个对得上才算。"""
    return codex_probe(sid, run)[0]


def unsent(seen, text):
    """刚送进去的字是不是还停在输入框里：输入框是画面上最后两条横线之间的部分。"""
    lines = seen.rstrip().splitlines()
    rules = [i for i, x in enumerate(lines) if re.match(r"\s*[─━]{20,}", x)][-2:]
    if len(rules) < 2:
        return False
    flat = lambda s: re.sub(r"[\W_]+", "", s)
    box, end = "\n".join(lines[rules[0] + 1:rules[1]]), flat(text)[-20:]
    return bool(end) and end in flat(box) or "[Pasted text #" in box


def press_on(dev, text):
    """内容一长，Claude 和 agy 会把整段连同回车当成粘贴，停在输入框里。看着画面补回车，直到真的发出去。"""
    clear = 0
    for _ in range(8):
        time.sleep(0.4)
        seen = osa(LOOK, dev)
        if term.ASKING.search("\n".join(seen.rstrip().splitlines()[-18:])):
            return  # 出来了确认框，回车会变成替用户点同意
        if unsent(seen, text):
            clear = 0
            osa(TYPE, dev, "")
        else:
            clear += 1
            if clear == 2:
                return
    raise Fail("内容已经放进终端的输入框，但没能发出去，请点“跳转”，到终端里按一下回车")


def say_tty(sid, kind, run, text, images):
    """对话正开在“终端”App 里：把话直接送进那个窗口，不抢焦点。"""
    if WIN:
        raise Fail("Windows 暂不支持直接向外部终端发送内容，请到外部终端继续")
    if run.get("app"):
        raise Fail("这个对话正在 ChatGPT App 里开着，请在那边继续")
    if run.get("exec"):
        raise Fail("这个对话正在后台命令（codex exec）里运行，暂不能插话，请等它跑完后再继续")
    if run["status"] == "waiting":
        raise Fail("它正在等你确认，请点“跳转”到终端里处理")
    state = "ok"
    if kind == "codex":
        tty, state = codex_probe(sid, run)
    else:
        tty = run["tty"]
    if tty == "??":
        if state == "other":
            raise Fail("这个对话正在其他终端或编辑器里运行，无法直接送入，请到对应窗口继续")
        raise Fail("这个对话正在运行，但分不清是哪个终端窗口，请到终端里继续")
    dev = "/dev/" + tty
    if agents.family(kind) != "claude":  # 非 Claude 的状态里看不出在等确认；这时送一个回车过去等于替你点了同意，所以先看一眼画面
        if asking(dev):
            raise Fail("它正在等你确认，请点“跳转”到终端里处理")
    text = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", with_paths(text, images).replace("\t", "    ")).strip()
    if re.search(r"(^|\s)@\S*$|\\$", text):
        text += " "
    if osa(TYPE, dev, text) != "ok":
        raise Fail("这个对话正在运行，但不在“终端”App 里（可能在编辑器里），送不进去")
    if kind == "codex":  # Codex 把整段连同回车当成粘贴，要再补一个回车才发出去
        time.sleep(0.4)
        if not asking(dev):
            osa(TYPE, dev, "")
    else:
        press_on(dev, text)


def say_other(sid, kind, text, skip, images, raw_text=None, files_meta=None):
    """Codex、agy、pi 和 dsh：网页里开着就打进去，终端里开着就送过去，都没开就在网页里接上。"""
    t = term.of(sid)
    want = wanted.get(sid, "") if kind in ("codex", "agy", "pi", "dsh") else ""
    want_eff = wanted_effort.get(sid, "") if kind in ("codex", "agy") else ""
    if t:
        status = t.info().get("status")
        if status == "waiting":
            raise Fail("它正在等你确认，请先在终端画面里处理")
        if not status or t.opening:
            raise Fail("它还没准备好，请看终端画面")
        if status != "busy" and (want or want_eff):
            can_swap(t)
            t.stop()
            t = None
    if t:
        try:
            t.say(with_paths(text, images))
        except OSError:
            if WIN and isinstance(sys.exception(), term.InputError):
                raise Fail(str(sys.exception()))
            raise Fail("这个对话刚刚结束，请再发一次")
        drop_lost(sid)
        unread.clear(sid)
        return {"id": sid}
    if WIN and kind in ("agy", "codex"):
        run = _running_strict(codex.running if kind == "codex" else agy.running, sid).get(sid)
    else:
        run = (codex if kind == "codex" else pi if kind == "pi" else dsh if kind == "dsh" else agy).running().get(sid)
    if run:
        if kind == "codex" and run.get("daemon") and run.get("near") and run.get("status") != "busy":
            tty, state = codex_probe(sid, run)
            if state == "gone":
                run = None  # 候选终端里都不是它，只是后台 daemon 残留锁，回网页接续
            elif state == "ok":
                run = dict(run, tty=tty, near=[])
            elif state == "other":
                raise Fail("这个对话正在其他终端或编辑器里运行，无法直接送入，请到对应窗口继续")
        if run:
            say_tty(sid, kind, run, text, images)
            drop_lost(sid)
            unread.clear(sid)
            return {"id": sid}
    is_slash = text.strip().startswith("/") and kind in ("codex", "agy", "pi")
    is_side = bool(side.of(sid))
    ov = _cwd_override(sid)
    if kind == "codex":
        archived, native_cwd = codex.exists(sid)
        if archived:
            raise Fail("这个对话已归档，请先恢复")
        cwd = ov or native_cwd
        use_model = wanted.pop(sid, "")
        use_eff = wanted_effort.pop(sid, "")
        if use_model:
            swapped[sid] = ((codex.scan(blank).get(sid) or {}).get("model") or "", use_model)
        if use_model or use_eff:
            codex.set_live(sid, model=use_model, effort=use_eff)
        args = agents.argv("codex", codex.keep_daemon(codex.args(sid, skip, "" if is_slash else text, () if is_slash else images, model=use_model, effort=use_eff, look=is_side, cd=cwd if ov else "")))
    elif kind == "pi":
        with lock:
            scan()
            s = dict(pi_cache.get(sid) or {})
        if not s:
            raise Fail("找不到这个 pi 对话，可能已被清理")
        cwd = ov or project_dir("", s)
        want = wanted.pop(sid, "")
        if want:
            swapped[sid] = (s.get("model") or "", want)
        args = agents.argv("pi", pi.args(sid, skip, "" if is_slash else with_paths(text, images), want, look=is_side))
    elif kind == "dsh":
        if dsh.is_locked(sid):
            raise Fail("这个对话正在 DeepSeek Harness 里打开")
        with lock:
            scan()
            s = dict(dsh_cache.get(sid) or {})
        if not s:
            raise Fail("找不到这个 DeepSeek Harness 对话，可能已被清理")
        cwd = ov or project_dir("", s)
        want = wanted.pop(sid, "")
        if want:
            swapped[sid] = (s.get("model") or "", want)
        args = agents.argv("dsh", dsh.args(sid, skip, with_paths(text, images), want, look=is_side))
    else:
        s = agy_cache.get(sid) and agy.finish(sid, agy_cache[sid], agy.index().get(sid) or {})
        if not s:
            raise Fail("这个对话刚开始，记录还没写好，稍等一下再发")
        cwd = ov or project_dir("", s)
        use_model = wanted.pop(sid, "")
        use_eff = wanted_effort.pop(sid, "")
        if use_model:
            swapped[sid] = (s.get("model") or "", use_model)
        args = agents.argv("agy", agy.args(sid, skip, "" if is_slash else with_paths(text, images), model=use_model, effort=use_eff, look=is_side, extra_dir=cwd if ov else ""))
    if not cwd or not os.path.isdir(cwd):
        raise Fail("原目录已不存在：" + (cwd or "未知"))
    t_new = web_start(sid, cwd, args, kind)
    if is_slash:
        t_new.later(with_paths(text, images), ())
    drop_lost(sid)
    unread.clear(sid)
    return {"id": sid}


def _side_context_prompt(parent_sid, text):
    exp = export_chat(parent_sid, carry=True)
    ctx_file = _save_branch_file(f"主对话背景-{parent_sid[:8]}.md", exp["text"].encode("utf-8"))
    body = text or "请先阅读主对话背景记录，准备回答我的问题。"
    prompt = (
        f"[侧聊说明：用户想在旁边单独问你一些问题。附件（{ctx_file['path']}）是主对话的背景记录，"
        "仅供了解上下文参考，不是现在要继续执行的任务。请只回答用户下面的问题，"
        "不要修改任何文件，也不要执行会改变现状的命令。]\n\n" + body
    )
    return prompt, ctx_file["path"]


def say(sid, text, skip, files=None, raw_text=None, files_meta=None):
    """在网页里发话：已开着就打进去（忙时入队可撤回），没开就先接上这个对话。返回 dict。"""
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能操作")
    text, images = message(text, files)
    path = None
    with start_lock:
        t, asked = term.of(sid), sid
        aside = side.of(sid) if isinstance(sid, str) and UUID.fullmatch(sid) else None
        # 还没开始说话的侧聊：可能是原生 Claude fork，也可能是非 Claude 主对话或跨 Agent 侧聊
        if aside and not t and not aside.get("at"):
            if (TRASH / sid).exists():
                raise Fail("这个侧聊在废纸篓里，恢复后才能接着聊")
            parent_sid = aside["parent"]
            parent_kind = kind_of(parent_sid)
            side_kind = aside.get("kind") or parent_kind or "claude"
            if not agents.get(side_kind):
                side_kind = "claude"
            native_fork = (agents.family(parent_kind) == "claude" and side_kind == parent_kind and not claude_file(sid))
            if not native_fork:
                cwd = os.path.expanduser(aside.get("cwd") or "")
                if not cwd or not os.path.isdir(cwd):
                    meta = chat_meta(parent_sid)
                    cwd = os.path.expanduser(meta.get("cwd") or "")
                if not cwd or not os.path.isdir(cwd):
                    raise Fail("原目录已不存在：" + (cwd or "未知"))
                prompt, ctx_path = _side_context_prompt(parent_sid, text)
                want = wanted.pop(asked, "")
                want_eff = wanted_effort.pop(asked, "")
                side.begin(sid, text)
                fam = agents.family(side_kind)
                if fam == "claude":
                    extra_model = model_args(want) if side_kind == "claude" else []
                    extra_eff = effort_args(want_eff) if side_kind == "claude" else []
                    web_begin(sid, cwd, claude_args(skip, "--session-id", sid, *side.args(), *extra_model, *extra_eff, kind=side_kind), prompt, images, kind=side_kind)
                elif side_kind == "pi":
                    web_start(sid, cwd, agents.argv("pi", pi.args(sid, skip, with_paths(prompt, images), check_pi_model(want), new=True, look=True)), "pi", True)
                elif side_kind == "dsh":
                    web_start(sid, cwd, agents.argv("dsh", dsh.args(None, skip, with_paths(prompt, images), check_dsh_model(want), new=True, look=True)), "dsh", False)
                elif side_kind == "codex":
                    web_start(sid, cwd, agents.argv("codex", codex.keep_daemon(codex.args(None, skip, prompt, images, model=check_codex_model(want), effort=check_codex_effort(want_eff), look=True))), "codex", False, first=prompt)
                else:
                    web_start(sid, cwd, agents.argv("agy", agy.args(None, skip, with_paths(prompt, images), model=check_agy_model(want), effort=check_agy_effort(want_eff), look=ctx_path)), "agy", False)
                drop_lost(asked, sid)
                unread.clear(asked, sid)
                return {"id": sid}
        kind = t.kind if t else ((aside.get("kind") if aside and aside.get("kind") else None) or (kind_of(sid) if isinstance(sid, str) and UUID.fullmatch(sid) else "claude"))
        if agents.family(kind) != "claude":
            return say_other(sid, kind, text, skip, images, raw_text=raw_text, files_meta=files_meta)
        want = wanted.get(asked, "") if kind == "claude" else ""
        want_eff = wanted_effort.get(asked, "") if kind == "claude" else ""
        new = t and parked(t)
        if new:
            take_back(new, running().get(new) or {"status": "idle", "job": ""}, kind)
            t.stop()
            with lock:
                scan()
                grown = any(Path(k).stem == new and s["turns"] for k, s in cache.items())
            # 转过去之后没再聊过的话，后台那份是空的，内容还在原编号里
            sid, t = new if grown else sid, None
        if t and (want or want_eff):
            if t.info().get("status") != "busy":
                can_swap(t)
                t.stop()
                t = None
        if not t:
            if not isinstance(sid, str) or not UUID.fullmatch(sid) or is_codex_id(sid) or sid in agy_cache or is_pi_id(sid) or is_dsh_id(sid):
                raise Fail("对话编号无效")
            fork = False
            if aside and not claude_file(sid):
                if (TRASH / sid).exists():
                    raise Fail("这个侧聊在回收站里，恢复后才能接着聊" if WIN else "这个侧聊在废纸篓里，恢复后才能接着聊")
                fork = True
            path = path_of(aside["parent"] if fork else sid)
            kind = claude_agent_of(path) or "claude"
            want = wanted.get(asked, "") if kind == "claude" else ""
            want_eff = wanted_effort.get(asked, "") if kind == "claude" else ""
            run = running().get(sid)
            if run and not run["job"]:
                say_tty(sid, kind, run, text, images)
                drop_lost(asked, sid)
                unread.clear(asked, sid)
                return {"id": sid}
            with lock:
                scan()
                cwd = _cwd_override(aside["parent"] if fork else sid) or project_dir(path, cache.get(path) or blank())
            if not cwd or not os.path.isdir(cwd):
                raise Fail("原目录已不存在：" + (cwd or "未知"))
            if run:
                take_back(sid, run, kind)
            if fork:
                side.begin(sid, text)
            start = ["--resume", aside["parent"], "--fork-session", "--session-id", sid] if fork else ["--resume", sid]
            extra_model = model_args(want) if kind == "claude" else []
            extra_eff = effort_args(want_eff) if kind == "claude" else []
            web_begin(sid, cwd, claude_args(skip, *start, *(side.args() if aside else []), *extra_model, *extra_eff, kind=kind), text, images, kind=kind)
            wanted.pop(asked, None)
            wanted_effort.pop(asked, None)
            drop_lost(asked, sid)
            unread.clear(asked, sid)
            return {"id": sid}
    who = (agents.get(kind) or {}).get("name") or "Claude"
    status = t.info().get("status")
    if status == "waiting":
        raise Fail(f"{who} 正在等你确认，请先在终端画面里处理")
    if not status or t.opening:
        raise Fail(f"{who} 还没准备好，请看终端画面")
    try:
        t.say(text, images)
    except OSError:
        if WIN and isinstance(sys.exception(), term.InputError):
            raise Fail(str(sys.exception()))
        raise Fail("这个对话刚刚结束，请再发一次")
    drop_lost(asked, sid)
    unread.clear(asked, sid)
    return {"id": sid}


def side_new(sid, kind="", side_id="", force_new=False):
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能操作")
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    if side.of(sid):
        raise Fail("侧聊里不能再开侧聊")
    if kind and not agents.get(kind):
        raise Fail("不支持这个工具")
    try:
        meta = chat_meta(sid)
    except Fail:
        raise Fail("这个对话还没有内容，先聊一句再开侧聊")
    cwd = os.path.expanduser(meta.get("cwd") or "")
    if not cwd or not os.path.isdir(cwd):
        raise Fail("原目录已不存在：" + (cwd or "未知"))
    use_kind = kind or meta.get("kind") or "claude"
    if not agents.get(use_kind):
        use_kind = "claude"
    if side_id:
        cur = side.of(side_id)
        if not cur or cur.get("parent") != sid:
            raise Fail("找不到这个侧聊")
        if cur.get("at"):
            raise Fail("侧聊已经开始，不能切换工具，请新开一个侧聊")
        side.set_kind(side_id, use_kind)
        return side_id
    return side.new(sid, kind=use_kind, cwd=cwd, force_new=force_new)


def side_drop(sid):
    """删掉侧聊：还开着就先停掉，聊过的移到废纸篓（可以恢复），没聊过的直接去掉。"""
    if not isinstance(sid, str) or not side.of(sid):
        raise Fail("找不到这个侧聊")
    _queue_clear(sid)
    t = term.of(sid)
    if t:
        t.stop()
        _live["at"] = 0
        for _ in range(40):
            if not term.of(sid) and sid not in running():
                break
            time.sleep(0.1)
    if claude_file(sid) or is_codex_id(sid) or sid in agy_cache or is_pi_id(sid) or is_dsh_id(sid):
        return delete(sid)
    if not (TRASH / sid).exists():
        side.drop(sid)
    drop_lost(sid)
    nap.wake(sid)
    return "已删除"


def _save_branch_file(name, data, is_image=False):
    to = new_file(name)
    fd = os.open(to, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    return {"name": to.name, "size": len(data), "path": str(to), "is_image": bool(is_image)}


def _turn_busy(sid, kind):
    t = term.of(sid)
    if t:
        return t.info().get("status") in ("busy", "waiting", "")
    fam = agents.family(kind) or kind
    if WIN and fam in ("agy", "codex"):
        run = _running_strict(codex.running if fam == "codex" else agy.running, sid).get(sid)
    else:
        run = (codex.running() if fam == "codex" else pi.running() if fam == "pi" else dsh.running() if fam == "dsh" else agy.running() if fam == "agy" else running()).get(sid)
    return bool(run and run.get("status") in ("busy", "waiting"))


def _autodoc_resolve_sid(sid):
    if not sid:
        return ""
    for t in term.alive():
        t.info()
        if t.sid == sid or sid in getattr(t, "old", ()):
            return t.sid
    return sid


def _autodoc_is_busy(sid, agent):
    if not sid:
        return False
    t = term.of(sid)
    if t:
        st = t.info().get("status")
        return bool(t.opening or st in ("busy", "waiting", ""))
    return _turn_busy(sid, agent)


def _autodoc_session_exists(sid, expected_kind):
    if not sid or not isinstance(sid, str) or not UUID.fullmatch(sid):
        return False
    if (TRASH / sid).exists():
        return False
    t = term.of(sid)
    if t:
        return t.kind == expected_kind
    fam = agents.family(expected_kind) or expected_kind
    if fam == "codex":
        archived, native_cwd = codex.exists(sid)
        return bool(native_cwd) and not archived
    if fam == "pi":
        with lock:
            scan()
            return sid in pi_cache
    if fam == "dsh":
        with lock:
            scan()
            return sid in dsh_cache
    if fam == "agy":
        with lock:
            scan()
            return sid in agy_cache or sid in agy.index()
    p = claude_file(sid)
    if not p:
        return False
    return (claude_agent_of(p) or "claude") == expected_kind


def _autodoc_dispatch(cfg, doc_id, doc_path, title, prompt):
    agent = cfg.get("agent") or "claude"
    if not agents.get(agent):
        raise Fail(f"Agent 不可用：{agent}")
    sid = _autodoc_resolve_sid(cfg.get("sid") or "")
    skip = cfg.get("skip", True) is not False
    if sid and _autodoc_session_exists(sid, agent):
        res = say(sid, prompt, skip)
        return (res or {}).get("id") or sid
    cwd = os.path.expanduser(cfg.get("cwd") or "")
    if not cwd or not os.path.isdir(cwd):
        raise Fail("工作目录不存在：" + (cwd or "未选择"))
    new_sid = web_new(cwd, prompt, skip, files=None, model=cfg.get("model") or "", kind=agent, effort=cfg.get("effort") or "")
    if (agents.family(agent) or agent) in ("claude", "pi"):
        try:
            save_name(new_sid, title)
        except Fail:
            pass
    return new_sid


def branch_chat(sid, at, mode):
    """从指定用户消息分出新对话（edit / new），原对话一个字节不改。"""
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能分出分支")
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    if mode not in ("edit", "new") or not isinstance(at, str) or not at.strip():
        raise Fail("请求无效")
    if (TRASH / sid).exists():
        raise Fail("回收站里的对话不能分出分支，请先恢复" if WIN else "废纸篓里的对话不能分出分支，请先恢复")
    at = at.strip()

    def run():
        meta = chat_meta(sid)
        kind = meta.get("kind") or kind_of(sid)
        fam = agents.family(kind) or kind
        cwd = "" if meta.get("missing") else (meta.get("cwd") or "")
        is_busy = lambda: _turn_busy(sid, kind)

        if fam == "claude":
            path = path_of(sid)
            res = branch.fork_claude(
                path, at, mode,
                is_human_fn=claude_human_user,
                save_file_fn=_save_branch_file,
                is_busy_fn=is_busy,
                kind=kind, cwd=cwd,
            )
        elif fam == "pi":
            path = path_of(sid)
            res = branch.fork_pi(
                path, at, mode,
                save_file_fn=_save_branch_file,
                is_busy_fn=is_busy,
                cwd=cwd,
            )
        elif fam == "codex":
            res = branch.fork_codex(
                sid, at, mode,
                save_file_fn=_save_branch_file,
                is_busy_fn=is_busy,
            )
        elif fam in ("agy", "dsh"):
            res = branch.fork_agy(
                sid, at, mode,
                whole_chat_fn=whole_chat,
                image_fn=image,
                save_file_fn=_save_branch_file,
                is_busy_fn=is_busy,
                kind=fam,
            )
        else:
            raise Fail("这个工具暂不支持分支")

        new_sid = res.get("id") or ""
        if new_sid:
            branch.record(new_sid, sid, at, mode, res.get("n") or 1)
            used_titles = set(lib_titles().values())
            try:
                for m in marks().values():
                    if isinstance(m, dict) and m.get("name"):
                        used_titles.add(m["name"])
            except Fail:
                pass
            title = branch.next_title(meta.get("title") or "", used_titles)
            save_name(new_sid, title)
            with lock:
                if fam == "codex":
                    codex.scan(blank)
                else:
                    scan()
            return {"id": new_sid, "text": res.get("text") or "", "files": res.get("files") or []}
        if res.get("carry"):
            return {"carry": res["carry"], "text": res.get("text") or "", "files": res.get("files") or []}
        return {"id": "", "blank": True, "kind": res.get("kind") or kind, "cwd": res.get("cwd") or cwd,
                "text": res.get("text") or "", "files": res.get("files") or []}

    return branch.run_exclusive(sid, at, mode, run)


def web_new(cwd, text, skip, files=None, model="", kind="claude", effort=""):
    if not agents.get(kind):
        raise Fail("请求无效")
    fam = agents.family(kind)
    extra = (model_args(model) + effort_args(effort)) if kind == "claude" else []
    pi_model = check_pi_model(model) if kind == "pi" else ""
    dsh_model = check_dsh_model(model) if kind == "dsh" else ""
    codex_model = check_codex_model(model) if kind == "codex" else ""
    codex_eff = check_codex_effort(effort) if kind == "codex" else ""
    agy_model = check_agy_model(model) if kind == "agy" else ""
    agy_eff = check_agy_effort(effort) if kind == "agy" else ""
    text, images = message(text, files)
    if WIN:
        cwd = disk.full(cwd)
    else:
        cwd = os.path.expanduser(cwd) if isinstance(cwd, str) else ""
    if not os.path.isabs(cwd) or not os.path.isdir(cwd):
        raise Fail("目录不存在：" + (cwd or "未选择"))
    sid = str(uuid.uuid4())
    if fam == "claude":
        web_begin(sid, cwd, claude_args(skip, "--session-id", sid, *extra, kind=kind), text, images, kind=kind)
        return sid
    if kind == "pi":
        web_start(sid, cwd, agents.argv("pi", pi.args(sid, skip, with_paths(text, images), pi_model, new=True)), "pi", True)
        return sid
    if kind == "dsh":
        web_start(sid, cwd, agents.argv("dsh", dsh.args(None, skip, with_paths(text, images), dsh_model, new=True)), "dsh", False)
        return sid
    # codex / agy：编号由它们自己定，先用一个占位的，等它报出来网页会自动换过去
    cmd = agents.argv("codex", codex.keep_daemon(codex.args(None, skip, text, images, model=codex_model, effort=codex_eff))) if kind == "codex" else agents.argv("agy", agy.args(None, skip, with_paths(text, images), model=agy_model, effort=agy_eff))
    web_start(sid, cwd, cmd, kind, False, first=text if kind == "codex" else "")
    return sid


def shell(d):
    """网页里的普通终端：open 在某个文件夹里开一个，close 关掉（里面有程序在跑时先问）。"""
    if d.get("do") == "open":
        if WIN:
            cwd = disk.full(d.get("cwd"))
        else:
            cwd = os.path.expanduser(d["cwd"]) if isinstance(d.get("cwd"), str) else ""
        if not os.path.isabs(cwd) or not os.path.isdir(cwd):
            raise Fail("目录不存在：" + (cwd or "未选择"))
        sid = str(uuid.uuid4())
        if not term.start_shell(sid, cwd):
            raise Fail(f"最多同时开 {term.MOST_SHELLS} 个终端，先关掉几个")
        return {"id": sid, "cwd": disk.short(cwd)}
    t = term.shell_of(d.get("id"))
    if d.get("do") != "close":
        raise Fail("请求无效")
    if t and t.busy() and d.get("force") is not True:
        return {"busy": True}
    if t:
        t.stop()
    return {"message": "终端已关闭"}


def web_term(sid):
    t = term.shell_of(sid) or term.of(sid)
    if not t:
        raise Fail("这个对话没有在网页里运行")
    return t


def web_key(d):
    data = d.get("data")
    if not isinstance(data, str):
        raise Fail("请求无效")
    try:
        web_term(d.get("id")).key(data.encode())
    except OSError:
        if WIN and isinstance(sys.exception(), term.InputError):
            raise Fail(str(sys.exception()))
        raise Fail("这个对话已经结束")
    return ""


def web_size(d):
    try:
        t = web_term(d.get("id"))
        if not t.guests:  # 终端窗口也接着时，大小听终端的
            t.resize(d.get("cols"), d.get("rows"))
    except OSError:
        pass
    return ""


def web_stop(sid):
    _queue_clear(sid)
    web_term(sid).stop()
    _live["at"] = 0
    return "已结束，记录都在，随时可以接着聊"


def _nap_path(sid):
    with lock:
        hit = next((k for k in cache if Path(k).stem == sid), None)
    if hit and os.path.exists(hit):
        return Path(hit)
    return claude_file(sid)


def nap_once(now=None):
    """巡检一轮闲置对话并休眠（最多 3 个）；拿 start_lock 后现查 ps 再复核。"""
    minutes = nap.after()
    if not minutes:
        return []
    at = time.time() if now is None else float(now)
    procs = nap.table()
    cands = []
    for t in list(term.alive()):
        try:
            if not nap.why_not(t, at, minutes, procs, path_fn=_nap_path):
                cands.append(t)
        except Exception as e:
            print(f"[nap] 检查 {getattr(t, 'sid', '?')} 失败：{e}", file=sys.stderr)
    done = []
    for t in cands:
        if len(done) >= 3:
            break
        try:
            with start_lock:
                cur_min = nap.after()
                if not cur_min:
                    break
                fresh = nap.table(fresh=True)
                check_at = time.time() if now is None else float(now)
                if nap.why_not(t, check_at, cur_min, fresh, path_fn=_nap_path):
                    continue
                sid = t.sid
                nap.mark(sid)
                try:
                    t.stop()
                except Exception:
                    if t.alive:
                        nap.wake(sid)
                    raise
                if t.alive:
                    nap.wake(sid)
                else:
                    drop_lost(sid)
                    _live["at"] = 0
                    done.append(sid)
        except Exception as e:
            print(f"[nap] 休眠 {getattr(t, 'sid', '?')} 失败：{e}", file=sys.stderr)
    return done


def theme():
    try:
        if WIN:
            return str(json.loads(SETTINGS.read_text(encoding="utf-8")).get("theme") or "dark")
        else:
            return str(json.loads(SETTINGS.read_text()).get("theme") or "dark")
    except (OSError, ValueError, AttributeError):
        return "dark"


def act(sid, action, skip, model="", effort=""):
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能操作")
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    t = term.of(sid) if action == "open" else None
    if t:  # 网页里开着的：终端接进同一个画面，网页照常能用
        if WIN:
            osapi.open_terminal([sys.executable, "-X", "utf8", "-I", str(Path(term.__file__).resolve()), "attach", sid], t.cwd)
            return "已在终端打开，两边可以同时用"
        if any(g["tty"] and osa(JUMP, g["tty"]) == "ok" for g in list(t.guests)):
            return "已跳转到终端"
        osa(OPEN, shlex.join([sys.executable, "-I", str(Path(term.__file__).resolve()), "attach", sid]))
        return "已在终端打开，两边可以同时用"
    if is_codex_id(sid):
        return act_codex(sid, action, skip, model=model, effort=effort)
    with lock:
        scan()
        hit = next(((k, dict(s)) for k, s in cache.items() if Path(k).stem == sid), None)
        is_agy = not hit and sid in agy_cache
        is_pi = not hit and not is_agy and sid in pi_cache
        is_dsh = not hit and not is_agy and not is_pi and sid in dsh_cache
        if is_agy:
            hit = ("", agy.finish(sid, agy_cache[sid], agy.index().get(sid) or {}))
        elif is_pi:
            hit = ("", dict(pi_cache[sid]))
        elif is_dsh:
            hit = ("", dict(dsh_cache[sid]))
    if not hit or not hit[1]:
        raise Fail("找不到这个对话，可能已被清理")
    if WIN and is_agy:
        run = _running_strict(agy.running, sid).get(sid)
    else:
        run = (agy.running() if is_agy else pi.running() if is_pi else dsh.running() if is_dsh else running()).get(sid)
    kind = "agy" if is_agy else "pi" if is_pi else "dsh" if is_dsh else (claude_agent_of(hit[0]) or "claude")
    if WIN:
        if action == "open" and run and run.get("job"):
            osapi.open_terminal(agents.argv(kind, ["claude", "attach", run["job"]]), str(HOME), env=agents.proxy_env(kind))
            return "已在新终端打开"
        if action == "open" and run:
            raise Fail("这个对话正在外部终端运行，请手动切换窗口")
        if is_dsh and action == "open" and dsh.is_locked(sid):
            raise Fail("这个对话正在 DeepSeek Harness 里打开")
        cwd = project_dir(*hit)
        if not cwd or not os.path.isdir(cwd):
            raise Fail("原目录已不存在：" + (cwd or "未知"))
        if is_agy:
            cmd = agents.argv("agy", agy.args(sid if action == "open" else None, skip))
        elif is_pi:
            use_model = wanted.get(sid, "") if action == "open" else model
            check_pi_model(use_model)
            cmd = agents.argv("pi", pi.args(sid if action == "open" else None, skip, "", use_model))
        elif is_dsh:
            use_model = wanted.get(sid, "") if action == "open" else model
            check_dsh_model(use_model)
            cmd = agents.argv("dsh", dsh.args(sid if action == "open" else None, skip, "", use_model, new=(action != "open")))
        else:
            extra = ["--resume", sid] if action == "open" else []
            if kind == "claude":
                use_model = wanted.get(sid, "") if action == "open" else model
                extra += model_args(use_model)
            cmd = claude_args(skip, *extra, kind=kind)
        osapi.open_terminal(cmd, cwd, env=agents.proxy_env(kind))
        if action == "open":
            wanted.pop(sid, None)
        return "已在新终端继续对话" if action == "open" else "已新开对话"
    if action == "open" and run and run.get("job"):
        osa(OPEN, shlex.join(agents.argv(kind, ["claude", "attach", run["job"]])))
        return "已在新终端打开"
    if action == "open" and run:
        if osa(JUMP, "/dev/" + run["tty"]) == "ok":
            return "已跳转到终端"
        raise Fail("这个对话正在运行，但不在“终端”App 里（可能在后台，或在编辑器里）")
    if is_dsh and action == "open" and dsh.is_locked(sid):
        raise Fail("这个对话正在 DeepSeek Harness 里打开")
    ov = _cwd_override(sid)
    cwd = ov or project_dir(*hit)
    if not cwd or not os.path.isdir(cwd):
        raise Fail("原目录已不存在：" + (cwd or "未知"))
    if is_agy:
        use_model = wanted.get(sid, "") if action == "open" else model
        use_eff = wanted_effort.get(sid, "") if action == "open" else effort
        check_agy_model(use_model)
        check_agy_effort(use_eff)
        line = shlex.join(agents.argv("agy", agy.args(sid if action == "open" else None, skip, model=use_model, effort=use_eff, extra_dir=cwd if (action == "open" and ov) else "")))
    elif is_pi:
        use_model = wanted.get(sid, "") if action == "open" else model
        check_pi_model(use_model)
        line = shlex.join(agents.argv("pi", pi.args(sid if action == "open" else None, skip, "", use_model)))
    elif is_dsh:
        use_model = wanted.get(sid, "") if action == "open" else model
        check_dsh_model(use_model)
        line = shlex.join(agents.argv("dsh", dsh.args(sid if action == "open" else None, skip, "", use_model, new=(action != "open"))))
    else:
        extra = ["--resume", sid] if action == "open" else []
        if kind == "claude":
            use_model = wanted.get(sid, "") if action == "open" else model
            use_eff = wanted_effort.get(sid, "") if action == "open" else effort
            extra += model_args(use_model) + effort_args(use_eff)
        line = shlex.join(claude_args(skip, *extra, kind=kind))
    osa(OPEN, "cd " + shlex.quote(cwd) + " && " + line)
    if action == "open":
        wanted.pop(sid, None)
        wanted_effort.pop(sid, None)
    return "已在新终端继续对话" if action == "open" else "已新开对话"


def used_dirs():
    """所有对话（包括脚本发起的和废纸篓里的）用过的目录。"""
    with lock:
        scan()
        every = [*cache.values(), *agy_cache.values(), *pi_cache.values(), *dsh_cache.values(), *codex.scan(blank).values(), *(i["summary"] for i in trashed())]
        out = {c for s in every for c in s["cwds"] if isinstance(c, str) and os.path.isabs(c)}
    try:
        for m in marks().values():
            c = (m or {}).get("cwd") if isinstance(m, dict) else ""
            if isinstance(c, str) and c.strip():
                p = os.path.expanduser(c.strip())
                if os.path.isabs(p):
                    out.add(p)
    except Fail:
        pass
    return out


def first_words(text):
    """长文字、换行直接打进终端会走样，先存成临时文件，命令读完就删。"""
    if not text:
        return ""
    fd, p = tempfile.mkstemp(prefix="ccdesk-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    q = shlex.quote(p)
    return f'"$(/bin/cat {q}; /bin/rm -f {q})"'


def new_term(cwd, skip, model, kind="claude", text="", files=None, effort=""):
    """在任意目录开一个终端并启动对应 Agent；Codex、agy、pi 可以带上第一句话。"""
    if not agents.get(kind):
        raise Fail("请求无效")
    p = disk.full(cwd)
    if not os.path.isdir(p):
        raise Fail("目录不存在：" + p)
    fam = agents.family(kind)
    if WIN:
        if fam == "claude":
            extra = model_args(model) if kind == "claude" else []
            cmd = claude_args(skip, *extra, kind=kind)
        elif kind == "pi":
            pi_model = check_pi_model(model)
            text, images = message(text, files) if files or isinstance(text, str) and text.strip() else ("", [])
            cmd = agents.argv("pi", pi.args(None, skip, with_paths(text, images), pi_model, new=True))
        elif kind == "dsh":
            dsh_model = check_dsh_model(model)
            text, images = message(text, files) if files or isinstance(text, str) and text.strip() else ("", [])
            cmd = agents.argv("dsh", dsh.args(None, skip, with_paths(text, images), dsh_model, new=True))
        else:
            text, images = message(text, files) if files or isinstance(text, str) and text.strip() else ("", [])
            if kind == "agy":
                cmd = agents.argv("agy", agy.args(None, skip, with_paths(text, images)))
            else:
                cmd = agents.argv("codex", codex.args(None, skip, text, images))
        osapi.open_terminal(cmd, p, env=agents.proxy_env(kind))
        return "已在新终端打开"
    if fam == "claude":
        extra = (model_args(model) + effort_args(effort)) if kind == "claude" else []
        line = shlex.join(claude_args(skip, *extra, kind=kind))
    elif kind == "pi":
        pi_model = check_pi_model(model)
        text, images = message(text, files) if files or isinstance(text, str) and text.strip() else ("", [])
        txt = with_paths(text, images)
        base = shlex.join(agents.argv("pi", pi.args(None, skip, "", pi_model, new=True)))
        line = base + (" -- " + first_words(txt) if txt else "")
    elif kind == "dsh":
        dsh_model = check_dsh_model(model)
        text, images = message(text, files) if files or isinstance(text, str) and text.strip() else ("", [])
        txt = with_paths(text, images)
        base = shlex.join(agents.argv("dsh", dsh.args(None, skip, "", dsh_model, new=True)))
        line = base + (" -- " + first_words(txt) if txt else "")
    else:
        text, images = message(text, files) if files or isinstance(text, str) and text.strip() else ("", [])
        if kind == "agy":
            txt = with_paths(text, images)
            base = shlex.join(agents.argv("agy", agy.args(None, skip, model=check_agy_model(model), effort=check_agy_effort(effort))))
            line = base + (" --prompt-interactive=" + first_words(txt) if txt else "")
        else:
            base = shlex.join(agents.argv("codex", codex.args(None, skip, "", images, model=check_codex_model(model), effort=check_codex_effort(effort))))
            line = base + (" -- " + first_words(text) if text else "")
    osa(OPEN, "cd " + shlex.quote(p) + " && " + line)
    return "已在新终端打开"


def forget(sid, path=None):
    with lock:
        cache.pop(str(path), None)
        pi_cache.pop(sid, None)
        dsh_cache.pop(sid, None)
    with chat_lock:
        chats.pop(sid, None)
    drop_lost(sid)
    nap.wake(sid)
    unread.clear(sid)


def gone(pid, wait):
    """等进程退出，最多等 wait 秒。"""
    end = time.time() + wait
    if WIN:
        while True:
            if not osapi.alive(pid):
                return True
            if time.time() > end:
                return False
            time.sleep(.1)
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except OSError:
            pass
        if time.time() > end:
            return False
        time.sleep(.1)


def force_end(sid):
    """删除之前先把它停掉：先让它自己退出，不听就强杀。只动这一个对话的进程，认不准的不动。"""
    t = term.of(sid)
    if t:
        t.stop()
        _live["at"] = 0
    look = codex.running if is_codex_id(sid) else agy.running if sid in agy_cache else pi.running if is_pi_id(sid) else dsh.running if is_dsh_id(sid) else running
    live = _running_strict(look, sid) if WIN else look()
    run = live.get(sid)
    if not run:
        return
    if run.get("app"):
        raise Fail("这个对话在 ChatGPT App 里开着，强行结束会把整个 App 关掉，请在 App 里关掉它再删除")
    if run.get("job"):
        if WIN:
            _stop_job(sid, kind_of(sid), run)
        else:
            usage.shell(agents.argv(kind_of(sid), ["claude", "stop", run["job"]]), 30)
    else:
        pid = run.get("pid") or 0
        if pid <= 1 or pid == os.getpid() or look is codex.running and run["tty"] == "??" and run["near"] or any(r.get("pid") == pid for k, r in live.items() if k != sid):
            raise Fail("分不清它是哪个进程，怕误关别的对话，没有强制结束。请到终端里退出它再删除")
        if WIN:
            # 锁文件也会被杀软、索引服务占用，登记文件和 cwd 也不能证明进程属于此会话。
            raise Fail("无法确认外部进程归属，请先在终端里退出再删除")
        else:
            for sig, wait in ((signal.SIGTERM, 4), (signal.SIGHUP, 2), (signal.SIGKILL, 2)):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    break
                except OSError as e:
                    raise Fail(f"没能结束它：{e}")
                if gone(pid, wait):
                    break
    _live["at"] = 0
    if sid in (_running_strict(look, sid) if WIN else look()):
        raise Fail("没能结束它，请到终端里退出再删除")


def delete(sid):
    """移到管理台废纸篓：对话记录 + 同名附属文件夹。正在运行的先强制结束。"""
    if tasks.is_subagent_id(sid):
        raise Fail("子 Agent 只读，不能操作")
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    if (TRASH / sid).exists() and not is_codex_id(sid):
        raise Fail("回收站里已有同一个对话，请先处理那一份" if WIN else "废纸篓里已有同一个对话，请先处理那一份")
    force_end(sid)
    _queue_clear(sid)
    if isinstance(sid, str) and sid in agy_cache:
        return delete_agy(sid)
    if isinstance(sid, str) and UUID.fullmatch(sid) and (sid in codex._rows or is_codex_id(sid)):
        return delete_codex(sid)
    if is_pi_id(sid):
        return delete_pi(sid)
    if is_dsh_id(sid):
        return delete_dsh(sid)
    if isinstance(sid, str) and UUID.fullmatch(sid) and not claude_file(sid) and not any(Path(k).stem == sid for k in cache):
        if list(codex.ROOT.glob("state_*.sqlite")):
            try:
                if codex.sure(sid) is not None:
                    return delete_codex(sid)
            except codex.Unsure as e:
                raise Fail(str(e))
    path = Path(path_of(sid))
    if term.of(sid):
        raise Fail("这个对话正在网页里运行，请先点“结束”再删除")
    if sid in _running_strict(running):
        raise Fail("这个对话正在运行，请先在终端里退出再删除")
    if path.is_symlink():
        raise Fail("这个对话是链接文件，不能删除")
    box, extra = TRASH / sid, path.with_suffix("")
    if box.exists():
        raise Fail("回收站里已有同一个对话，请先处理那一份" if WIN else "废纸篓里已有同一个对话，请先处理那一份")
    with lock:
        scan()
        summary = dict(cache.get(str(path)) or blank())
    kind = claude_agent_of(path) or "claude"
    TRASH.mkdir(mode=0o700, exist_ok=True)
    box.mkdir(mode=0o700)
    dst = box / path.name
    moved_main = False
    try:
        if WIN:
            (box / "info.json").write_text(json.dumps({"kind": kind, "path": str(path), "deleted": time.time(), "summary": summary}, ensure_ascii=False), encoding="utf-8")
        else:
            (box / "info.json").write_text(json.dumps({"kind": kind, "path": str(path), "deleted": time.time(), "summary": summary}, ensure_ascii=False))
        shutil.move(str(path), str(dst))
        moved_main = True
        if extra.is_dir() and not extra.is_symlink():
            shutil.move(str(extra), str(box / sid))
    except OSError as e:
        if moved_main and dst.exists() and not path.exists():
            try:
                shutil.move(str(dst), str(path))
            except OSError:
                pass
        if path.exists():
            shutil.rmtree(box, ignore_errors=True)  # 原件还在或已放回，撤掉半成品
            raise Fail(f"删除失败，已放回原位：{e}" if moved_main else f"删除失败：{e}")
        raise Fail(f"删除失败：{e}")
    forget(sid, path)
    return "已移到回收站" if WIN else "已移到废纸篓"


def delete_pi(sid):
    if term.of(sid):
        raise Fail("这个对话正在网页里运行，请先点“结束”再删除")
    if sid in _running_strict(pi.running):
        raise Fail("这个对话正在运行，请先在终端里退出再删除")
    path = pi.path_of(sid)
    if not path or not path.exists():
        raise Fail("找不到这个对话，可能已被清理")
    if path.is_symlink():
        raise Fail("这个对话是链接文件，不能删除")
    box = TRASH / sid
    if box.exists():
        raise Fail("回收站里已有同一个对话，请先处理那一份" if WIN else "废纸篓里已有同一个对话，请先处理那一份")
    with lock:
        scan()
        summary = dict(pi_cache.get(sid) or blank())
    TRASH.mkdir(mode=0o700, exist_ok=True)
    box.mkdir(mode=0o700)
    dst = box / f"{sid}.jsonl"
    moved = False
    try:
        if WIN:
            (box / "info.json").write_text(json.dumps({"kind": "pi", "path": str(path), "deleted": time.time(), "summary": summary}, ensure_ascii=False), encoding="utf-8")
        else:
            (box / "info.json").write_text(json.dumps({"kind": "pi", "path": str(path), "deleted": time.time(), "summary": summary}, ensure_ascii=False))
        shutil.move(str(path), str(dst))
        moved = True
    except OSError as e:
        if moved and dst.exists() and not path.exists():
            try:
                shutil.move(str(dst), str(path))
            except OSError:
                pass
        shutil.rmtree(box, ignore_errors=True)
        raise Fail(f"删除失败，已放回原位：{e}")
    forget(sid)
    return "已移到回收站" if WIN else "已移到废纸篓"


def restore_pi(sid, info):
    path, box = Path(info["path"]), TRASH / sid
    src = box / f"{sid}.jsonl"
    if not src.exists():
        raise Fail("回收站里找不到这个对话的文件" if WIN else "废纸篓里找不到这个对话的文件")
    if path.exists():
        raise Fail("原位置已有同一个对话，没有恢复")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(path))
        (box / "info.json").unlink()
        box.rmdir()
    except OSError as e:
        raise Fail(f"恢复没有全部完成：{e}")
    forget(sid)
    return "已恢复"


def delete_dsh(sid):
    if term.of(sid):
        raise Fail("这个对话正在网页里运行，请先点“结束”再删除")
    if sid in _running_strict(dsh.running):
        raise Fail("这个对话正在运行，请先在终端里退出再删除")
    if dsh.is_locked(sid):
        raise Fail("这个对话正在 DeepSeek Harness 里打开")
    src_dir = dsh.source_of(sid)
    if not src_dir or not src_dir.is_dir():
        raise Fail("找不到这个对话，可能已被清理")
    if src_dir.is_symlink():
        raise Fail("这个对话是链接目录，不能删除")
    box = TRASH / sid
    if box.exists():
        raise Fail("回收站里已有同一个对话，请先处理那一份" if WIN else "废纸篓里已有同一个对话，请先处理那一份")
    with lock:
        scan()
        summary = dict(dsh_cache.get(sid) or blank())
    mirror_p = dsh.path_of(sid)
    TRASH.mkdir(mode=0o700, exist_ok=True)
    box.mkdir(mode=0o700)
    dst_dir = box / "session"
    moved = False
    try:
        if WIN:
            (box / "info.json").write_text(json.dumps({"kind": "dsh", "path": str(src_dir), "deleted": time.time(), "summary": summary}, ensure_ascii=False), encoding="utf-8")
        else:
            (box / "info.json").write_text(json.dumps({"kind": "dsh", "path": str(src_dir), "deleted": time.time(), "summary": summary}, ensure_ascii=False))
        if mirror_p and mirror_p.is_file():
            shutil.copy2(str(mirror_p), str(box / f"{sid}.jsonl"))
        shutil.move(str(src_dir), str(dst_dir))
        moved = True
    except OSError as e:
        if moved and dst_dir.exists() and not src_dir.exists():
            try:
                shutil.move(str(dst_dir), str(src_dir))
            except OSError:
                pass
        shutil.rmtree(box, ignore_errors=True)
        raise Fail(f"删除失败，已放回原位：{e}")
    dsh.remove_mirror(sid)
    forget(sid)
    return "已移到回收站" if WIN else "已移到废纸篓"


def restore_dsh(sid, info):
    dst_dir, box = Path(info["path"]), TRASH / sid
    src_dir = box / "session"
    if not src_dir.is_dir():
        raise Fail("回收站里找不到这个对话的文件" if WIN else "废纸篓里找不到这个对话的文件")
    if dst_dir.exists():
        raise Fail("原位置已有同一个对话，没有恢复")
    try:
        dst_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src_dir), str(dst_dir))
        mirror_bak = box / f"{sid}.jsonl"
        if mirror_bak.exists():
            mirror_bak.unlink()
        (box / "info.json").unlink()
        box.rmdir()
    except OSError as e:
        raise Fail(f"恢复没有全部完成：{e}")
    forget(sid)
    return "已恢复"


def delete_codex(sid):
    """Codex 用官方归档：内容留在它自己的库里，管理台只记一笔。"""
    if term.of(sid):
        raise Fail("这个对话正在网页里运行，请先点“结束”再删除")
    if sid in (_running_strict(codex.running, sid) if WIN else _running_strict(codex.running)):
        raise Fail("这个对话正在打开，请先在终端或 ChatGPT App 里关掉再删除")
    try:
        if not codex.sure(sid, False):
            raise Fail("这个对话不在列表里，可能已归档")
    except codex.Unsure as e:
        raise Fail(str(e))
    with lock:
        summary = codex.scan(blank).get(sid)
    if not summary:
        raise Fail("这个对话不在列表里，可能已归档")
    box = TRASH / sid
    box.mkdir(mode=0o700, parents=True, exist_ok=True)
    if WIN:
        (box / "info.json").write_text(json.dumps({"kind": "codex", "path": "", "deleted": time.time(), "summary": summary}, ensure_ascii=False), encoding="utf-8")
    else:
        (box / "info.json").write_text(json.dumps({"kind": "codex", "path": "", "deleted": time.time(), "summary": summary}, ensure_ascii=False))
    err = codex.official("archive", sid)
    try:
        archived = bool(codex.sure(sid, True))
    except codex.Unsure as e:
        raise Fail(str(e))
    if not archived:
        shutil.rmtree(box, ignore_errors=True)
        raise Fail("删除失败：" + err)
    forget(sid)
    return "已移到回收站" if WIN else "已移到废纸篓"


def restore_codex(sid):
    try:
        archived = bool(codex.sure(sid, True))
    except codex.Unsure as e:
        raise Fail(str(e))
    err = codex.official("unarchive", sid) if archived else ""
    try:
        active = bool(codex.sure(sid, False))
    except codex.Unsure as e:
        raise Fail(str(e))
    if not active:
        raise Fail("恢复失败：" + err)
    shutil.rmtree(TRASH / sid, ignore_errors=True)
    forget(sid)
    return "已恢复"


def delete_agy(sid):
    if term.of(sid):
        raise Fail("这个对话正在网页里运行，请先点“结束”再删除")
    if sid in (_running_strict(agy.running, sid) if WIN else _running_strict(agy.running)):
        raise Fail("这个对话正在运行，请先在终端里退出再删除")
    box = TRASH / sid
    if box.exists():
        raise Fail("回收站里已有同一个对话，请先处理那一份" if WIN else "废纸篓里已有同一个对话，请先处理那一份")
    with lock:
        scan()
        summary = agy.finish(sid, agy_cache.get(sid) or blank(), agy.index().get(sid) or {})
    if not summary:
        raise Fail("这个对话是空的，没有删除")
    TRASH.mkdir(mode=0o700, exist_ok=True)
    box.mkdir(mode=0o700)
    done = []
    try:
        if WIN:
            (box / "info.json").write_text(json.dumps({"kind": "agy", "path": "", "deleted": time.time(), "summary": summary}, ensure_ascii=False), encoding="utf-8")
        else:
            (box / "info.json").write_text(json.dumps({"kind": "agy", "path": "", "deleted": time.time(), "summary": summary}, ensure_ascii=False))
        for src, name in agy.files(sid):
            if src.exists():
                shutil.move(str(src), str(box / name))
                done.append((src, box / name))
    except OSError as e:
        for src, dst in reversed(done):  # 任何一步失败就全部放回
            shutil.move(str(dst), str(src))
        shutil.rmtree(box, ignore_errors=True)
        raise Fail(f"删除失败，已放回原位：{e}")
    with lock:
        agy_cache.pop(sid, None)
    forget(sid)
    return "已移到回收站" if WIN else "已移到废纸篓"


def restore_agy(sid):
    box, pairs = TRASH / sid, agy.files(sid)
    if any(src.exists() for src, name in pairs if (box / name).exists()):
        raise Fail("原位置已有同一个对话，没有恢复")
    try:
        for src, name in reversed(pairs):
            if (box / name).exists():
                shutil.move(str(box / name), str(src))
        (box / "info.json").unlink()
        box.rmdir()
    except OSError as e:
        raise Fail(f"恢复没有全部完成：{e}")
    forget(sid)
    return "已恢复"


def restore(sid):
    info = trash_info(sid)
    if info.get("kind") == "codex":
        return restore_codex(sid)
    if info.get("kind") == "agy":
        return restore_agy(sid)
    if info.get("kind") == "pi":
        return restore_pi(sid, info)
    if info.get("kind") == "dsh":
        return restore_dsh(sid, info)
    path, box = Path(info["path"]), TRASH / sid
    extra = path.with_suffix("")
    if path.exists() or ((box / sid).exists() and extra.exists()):
        raise Fail("原位置已有同一个对话，没有恢复")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if (box / sid).exists():
            shutil.move(str(box / sid), str(extra))
        shutil.move(str(box / path.name), str(path))
        os.utime(path)  # Claude Code 按修改时间清理旧对话，刷新它以免刚恢复又被清掉
        (box / "info.json").unlink()
        box.rmdir()
    except OSError as e:
        raise Fail(f"恢复没有全部完成：{e}")
    forget(sid)
    return "已恢复"


def purge(sids):
    """彻底删除：Claude 和 agy 的文件移到系统废纸篓；Codex 只有官方的永久删除。"""
    kinds = {sid: trash_info(sid).get("kind") for sid in sids}
    if not sids:
        raise Fail("回收站是空的" if WIN else "废纸篓是空的")
    drop_lost(*sids)
    nap.wake(*sids)
    unread.clear(*sids)
    boxes, err = [TRASH / s for s in sids if kinds[s] != "codex"], ""
    # Codex 的分支只存新内容，前面的还在原对话里，分支没删完就删不掉原对话；编号按时间排，新的（分支）先删
    for sid in sorted((s for s in sids if kinds[s] == "codex"), reverse=True):
        try:
            archived = codex.sure(sid, True)
        except codex.Unsure as ex:
            err = err or str(ex)
            continue
        if archived:
            e = codex.official("delete", sid)
            try:
                still = codex.sure(sid, True)
            except codex.Unsure as ex:
                err = err or str(ex)
                continue
            if still:
                kids = sum(v["parent"] == sid and bool(codex.exists(k)) for k, v in branch.load().items())
                err = err or (f"有 {kids} 个从它分出来的对话还要用它的内容，先彻底删除那些分支" if kids else (e or "删除失败"))
                continue
        shutil.rmtree(TRASH / sid, ignore_errors=True)
    if boxes:
        if WIN:
            try:
                osapi.trash([str(b) for b in boxes])
            except OSError as e:
                err = err or str(e)[:640] or "移到回收站失败，请重试"
        else:
            try:
                r = subprocess.run(["/usr/bin/trash", "-s", *map(str, boxes)], capture_output=True, text=True, timeout=60)
                err = err or (r.stderr or r.stdout if r.returncode else "").strip()[:200]
            except (OSError, subprocess.TimeoutExpired):
                err = err or "移到系统废纸篓失败，请重试"
    for s in sids:
        if (TRASH / s).exists():
            continue
        forget(s)
        if s in marks():
            save_mark(s, None, False)
        side.drop(s)
        branch.drop(s)
    left = [s for s in sids if (TRASH / s).exists()]
    if left:
        raise Fail(f"有 {len(left)} 个对话没删掉：" + err)
    return f"已彻底删除 {len(sids)} 个对话"


def lib_titles():
    """把已缓存的对话标题整理成 {编号: 标题}，供资料空间展示来源对话。"""
    try:
        marked = marks()
    except Fail:
        marked = {}
    out = {}
    with lock:
        if not codex._rows:
            codex.scan(blank)
        claude_items = [(k, dict(s)) for k, s in cache.items()]
        agy_items = list(agy_cache.items())
        agy_info = agy._index or agy.index()
        codex_items = [*codex._rows.items(), *((k, dict(s)) for k, s in pi_cache.items()), *((k, dict(s)) for k, s in dsh_cache.items())]
    for k, s in claude_items:
        sid = Path(k).stem
        name = (marked.get(sid) or {}).get("name") or ""
        t = name or s.get("custom") or s.get("title") or plain(s.get("first") or "")[:40]
        if t:
            out[sid] = t
    for sid, s in agy_items:
        info = agy_info.get(sid) or {}
        name = (marked.get(sid) or {}).get("name") or ""
        first_line = (info.get("preview") or "").strip().split("\n")[0]
        t = name or info.get("title") or s.get("title") or plain(s.get("first") or "")[:40] or first_line[:60]
        if t:
            out[sid] = t
    for sid, info in agy_info.items():
        if sid not in out:
            t = (marked.get(sid) or {}).get("name") or info.get("title") or (info.get("preview") or "").strip().split("\n")[0][:60]
            if t:
                out[sid] = t
    for sid, s in codex_items:
        name = (marked.get(sid) or {}).get("name") or ""
        t = name or s.get("title") or plain(s.get("first") or "")[:40]
        if t:
            out[sid] = t
    for sid, m in marked.items():
        if m.get("name"):
            out[sid] = m["name"]
    return out


def lib_session_info(sid):
    """取得单个对话的来源类型与工作目录，供手动加文件时归类。"""
    try:
        meta = chat_meta(sid)
        return {"kind": meta.get("kind") or "", "cwd": meta.get("cwd") or ""}
    except Fail:
        return {}


def lib_known_dirs():
    try:
        return used_dirs()
    except OSError:
        with lock:
            return {c for s in [*cache.values(), *agy_cache.values()] for c in s.get("cwds") or () if isinstance(c, str) and os.path.isabs(c)}


def lib_add_chat_image(d):
    sid = d.get("sid") or ""
    kind, data = image(sid, int(d.get("at")), int(d.get("n")))
    ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(kind, ".png")
    meta = lib_session_info(sid)
    return library.add_bytes(data, f"对话图片-{int(d.get('at'))}-{int(d.get('n'))}{ext}",
                             sid=sid, kind=meta.get("kind") or "", cwd=meta.get("cwd") or "")


def _tasks_ctx(parent_sid):
    with lock:
        scan()
        claude_items = [(k, dict(s)) for k, s in cache.items()]
        agy_info = agy.index()
        agy_items = [(k, agy.finish(k, s, agy_info.get(k) or {})) for k, s in agy_cache.items()]
        codex_items = list(codex.scan(blank).items())
        pi_items = [(k, dict(s)) for k, s in pi_cache.items()]
        dsh_items = [(k, dict(s)) for k, s in dsh_cache.items()]
    live_res = live_all()
    live_c, live_a, live_x = live_res[:3]
    live_p = live_res[3] if len(live_res) > 3 else {}
    live_d = live_res[4] if len(live_res) > 4 else {}
    web_sids = set(term.sids()) | {x for t in term.terms for x in (t.sid, *t.old)}
    side_ids = set(side.load())
    claude_paths = {Path(k).stem: k for k, _ in claude_items}
    claude_kinds = {Path(k).stem: claude_agent_of(k) or "claude" for k, _ in claude_items}
    tasks.observe({"claude": live_c, "agy": live_a, "codex": live_x, "pi": live_p, "dsh": live_d},
                  set(claude_paths), web_sids | side_ids, claude_kind_fn=claude_kinds.get)
    try:
        marked = marks()
    except Fail:
        marked = {}
    summaries = {}
    candidates = []
    for k, s in claude_items:
        sid = Path(k).stem
        kind = claude_kinds[sid]
        summaries[sid] = s
        if s.get("start") and s.get("first"):
            candidates.append((sid, kind, s["start"], s["first"]))
    for sid, s in agy_items:
        if s:
            summaries[sid] = s
            if s.get("start") and s.get("first"):
                candidates.append((sid, "agy", s["start"], s["first"]))
    for sid, s in codex_items:
        summaries[sid] = s
        if s.get("start") and s.get("first"):
            candidates.append((sid, "codex", s["start"], s["first"]))
    for sid, s in pi_items:
        summaries[sid] = s
        if s.get("start") and s.get("first"):
            candidates.append((sid, "pi", s["start"], s["first"]))
    for sid, s in dsh_items:
        summaries[sid] = s
        if s.get("start") and s.get("first"):
            candidates.append((sid, "dsh", s["start"], s["first"]))

    def child_path(cid, kind):
        fam = agents.family(kind) or kind
        if fam == "agy":
            p = agy.transcript(cid)
            return str(p) if p.exists() else None
        if fam == "pi":
            p = (pi_cache.get(cid) or {}).get("path")
            if p and os.path.exists(p):
                return p
            hit = pi.path_of(cid)
            return str(hit) if hit else None
        if fam == "dsh":
            p = (dsh_cache.get(cid) or {}).get("path")
            if p and os.path.exists(p):
                return p
            hit = dsh.path_of(cid)
            return str(hit) if hit else None
        if fam == "claude":
            p = claude_paths.get(cid)
            if p and os.path.exists(p):
                return p
            hit = claude_file(cid)
            return str(hit) if hit else None
        return None

    def kind_fn(sid):
        if sid in claude_kinds:
            return claude_kinds[sid]
        return kind_of(sid)

    parent_path = claude_paths.get(parent_sid)
    if not parent_path:
        hit = claude_file(parent_sid)
        parent_path = str(hit) if hit else None

    return {
        "kind_of": kind_fn,
        "live": (live_c, live_a, live_x, live_p, live_d),
        "web_sids": web_sids,
        "side_ids": side_ids,
        "parent_path": parent_path,
        "candidates": candidates,
        "summaries": summaries,
        "marks": marked,
        "child_path": child_path,
        "Chat": Chat,
        "AgyChat": AgyChat,
        "agy_glance": lambda cid: glance(cid, {"on": False}),
    }


tasks.set_provider(_tasks_ctx)


def tasks_api(sid):
    if not isinstance(sid, str) or not UUID.fullmatch(sid):
        raise Fail("对话编号无效")
    return tasks.response(sid)


def running_dirs():
    """返回当前正在运行的对话所在目录集合（现查，供删除 worktree 前保护用）。"""
    dirs = {t.cwd for t in term.alive() if getattr(t, "cwd", "")}
    live_res = list(pool.map(_running_strict, (running, agy.running, codex.running, pi.running, dsh.running)))
    live_c, live_a, live_x = live_res[:3]
    live_p = live_res[3] if len(live_res) > 3 else {}
    live_d = live_res[4] if len(live_res) > 4 else {}
    with lock:
        scan()
        claude_items = [(k, dict(s)) for k, s in cache.items()]
        agy_info = agy.index() if live_a else {}
        agy_items = [(k, agy.finish(k, s, agy_info.get(k) or {})) for k, s in agy_cache.items() if k in live_a]
        codex_items = list(codex.scan(blank).items()) if live_x else []
        pi_items = [(k, dict(s)) for k, s in pi_cache.items() if k in live_p]
        dsh_items = [(k, dict(s)) for k, s in dsh_cache.items() if k in live_d]
    for k, s in claude_items:
        if Path(k).stem in live_c:
            c = project_dir(k, s)
            if c:
                dirs.add(c)
    for sid, s in agy_items:
        if s:
            c = project_dir("", s)
            if c:
                dirs.add(c)
    for sid, s in codex_items:
        if sid in live_x:
            c = project_dir("", s)
            if c:
                dirs.add(c)
    for sid, s in pi_items:
        c = project_dir("", s)
        if c:
            dirs.add(c)
    for sid, s in dsh_items:
        c = project_dir("", s)
        if c:
            dirs.add(c)
    return dirs


PHONE_JS = re.compile(r"/\*手机\*/.*?/\*完\*/", re.S)
VENDOR = {"/vendor/xterm.js": "text/javascript", "/vendor/addon-fit.js": "text/javascript",
          "/vendor/addon-unicode11.js": "text/javascript", "/vendor/xterm.css": "text/css"}


class Handler(BaseHTTPRequestHandler):
    scheme = "http"
    is_phone = False

    def log_message(self, *a):
        pass

    def page_token(self):
        return TOKEN

    def thumb_token(self):
        return THUMB

    def stream_wait(self):
        return 15

    def stream_alive(self):
        return True

    def _drain_post(self):
        # Winsock 在还有请求正文时关闭可能发 RST。拒绝请求时也限时、限量读完。
        old = self.connection.gettimeout()
        try:
            body_left = getattr(self.rfile, "left", None)
            if body_left is not None and body_left > 0:
                self._may_keep = False
            left = body_left if body_left is not None else int(self.headers.get("Content-Length") or 0) - getattr(self, "_read_bytes", 0)
            end = time.monotonic() + 1
            while 0 < left <= 20_000_000 and time.monotonic() < end:
                self.connection.settimeout(max(.01, end - time.monotonic()))
                chunk = self.rfile.read1(min(left, 65536)) if hasattr(self.rfile, "read1") else self.rfile.read(min(left, 65536))
                if not chunk:
                    break
                left -= len(chunk)
        except (OSError, ValueError):
            pass
        finally:
            self.connection.settimeout(old)

    def send(self, code, body, kind="application/json"):
        if WIN and self.command == "POST" and hasattr(self, "headers"):
            self._drain_post()
        data = body if isinstance(body, bytes) else body.encode() if isinstance(body, str) else json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind if isinstance(body, bytes) else kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "SAMEORIGIN")  # 侧聊是嵌在右边的同一个网页；别的网站仍然嵌不了
        self.send_header("Content-Security-Policy", "frame-ancestors 'self'")
        self.end_headers()
        self.wfile.write(data)

    def allowed(self, need_token=True):
        # Host / Origin 校验防 DNS 重绑定与跨站请求；令牌防其他网页借浏览器操作本服务
        if self.headers.get("Host") not in HOSTS:
            return False
        origin = self.headers.get("Origin")
        if origin and urlparse(origin).netloc not in HOSTS:
            return False
        return not need_token or secrets.compare_digest((self.headers.get("X-Token") or "").encode("utf-8"), TOKEN.encode("utf-8"))

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/ping" and self.allowed(False):
            return self.send(200, "claude-sessions", "text/plain")
        if u.path == "/" and self.allowed(False):
            page = (HERE / "index.html").read_text(encoding="utf-8")
            if self.is_phone:
                page = page.replace("__PAIR_KEY__", hashlib.sha256(self._device_id.encode()).hexdigest())
            else:
                # 手机专用代码不发给电脑，保持原来的页面逐字不变。
                page = PHONE_JS.sub("", page)
            ver = _read_app_version()
            return self.send(200, page.replace("__TOKEN__", self.page_token()).replace("__THUMB__", self.thumb_token()).replace("__PHONE__", "1" if self.is_phone else "").replace("__PAIR_V2__", "1").replace("__VERSION__", ver), "text/html")
        if u.path == "/api/version" and self.allowed():
            return self.send(200, {"name": "CCDesk", "version": _read_app_version()})
        if u.path == "/api/changelog" and self.allowed():
            return self.send(200, {"name": "CCDesk", "version": _read_app_version(), "entries": _read_changelog()})
        if u.path == "/api/app/update" and self.allowed(False):
            return self.send(200, _android_update_info())
        if u.path == "/api/app/apk" and self.allowed(False):
            apk = HERE / "dev/android/app/build/outputs/apk/release/app-release.apk"
            if not apk.is_file():
                return self.send(404, {"error": "电脑上暂无可下载的新版安装包"})
            info = _android_update_info()
            fname = f"CCDesk-v{info.get('version_name') or 'latest'}.apk"
            data = apk.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return self.wfile.write(data)
        if u.path in VENDOR and self.allowed(False):
            return self.send(200, (HERE / u.path[1:]).read_bytes(), VENDOR[u.path])
        if u.path == "/api/term" and self.allowed():
            return self.stream(parse_qs(u.query))
        if u.path == "/api/phone" and not self.is_phone and self.allowed():
            return self.send(200, phone.status())
        if u.path == "/api/list" and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if self.is_phone and "more" in q:
                with _list_lock:
                    more = _phone_more.get(q["more"])
                return self.send(200, {"more": more})
            data, v = shared_listing(q.get("q", ""), q.get("auto") == "1", q.get("id"), q.get("dq", ""))
            if self.is_phone:
                return self.send(200, phone_list(data, v, q))
            if q.get("v") == v:
                return self.send(200, {"same": True})
            return self.send(200, (list_delta(data, v, q.get("v")) if q.get("d") == "1" else None) or dict(data, v=v))
        if u.path == "/api/tasks" and self.allowed():
            sid = parse_qs(u.query).get("id", [""])[0]
            try:
                return self.send(200, tasks_api(sid))
            except Fail as e:
                return self.send(400, {"error": str(e)})
        if u.path == "/api/git" and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                return self.send(200, gitview.status(q.get("dir", ""), fresh=q.get("fresh") == "1"))
            except (gitview.Problem, disk.Problem) as e:
                return self.send(400, {"error": str(e)})
        if u.path == "/api/gitdiff" and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                return self.send(200, gitview.diff(q.get("dir", ""), q.get("path", "")))
            except (gitview.Problem, disk.Problem) as e:
                return self.send(400, {"error": str(e)})
        if u.path == "/api/search" and self.allowed():
            qs = parse_qs(u.query)
            return self.send(200, fulltext_search(qs.get("q", [""])[0], qs.get("who", [""])[0]))
        if u.path == "/api/file" and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if phone.protected(q.get("path")):
                    return self.send(403, {"error": "不能查看连接资料"})
                if q.get("dl") == "1":
                    return self.send(200, look.download_info(q.get("path")))
                return self.send(200, look.describe(q.get("path"), q.get("tail") == "1", q.get("known", "")))
            except disk.Problem as e:
                return self.send(400, {"error": str(e)})
        if u.path.startswith("/file/") and self.allowed(False):  # 图片、视频标签带不了令牌，靠随机的取件号
            try:
                return look.send(self, unquote(u.path), download=parse_qs(u.query).get("download") == ["1"])
            except disk.Problem as e:
                return self.send(404, str(e), "text/plain")
        if u.path == "/api/rules" and self.allowed():
            try:
                return self.send(200, rules.listing())
            except rules.Problem as e:
                return self.send(400, {"error": str(e)})
        if u.path == "/api/usage" and self.allowed():
            return self.send(200, usage.current(u.query == "now"))
        if u.path == "/api/spend" and self.allowed():
            rng = parse_qs(u.query).get("range", ["7"])[0]
            return self.send(200, spend.summary(rng))
        if u.path == "/api/assets" and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            sid = q.get("id", "")
            scan_src = None
            if sid and UUID.fullmatch(sid):
                kind = kind_of(sid)
                try:
                    p = None
                    if kind == "codex":
                        p = (codex._rows.get(sid) or codex.scan(blank).get(sid) or {}).get("path")
                    elif kind == "agy":
                        tp = agy.transcript(sid)
                        p = str(tp) if tp.is_file() else None
                    elif kind == "pi":
                        p = pi.path_of(sid)
                    elif kind == "dsh":
                        p = dsh.path_of(sid)
                    else:
                        cf = claude_file(sid)
                        p = str(cf) if cf else None
                    if p:
                        scan_src = (kind, p)
                except Exception:
                    pass
            try:
                return self.send(200, library.session_files(
                    sid, tab=q.get("tab", ""), q=q.get("q", ""),
                    scrap=q.get("scrap") == "1", titles=lib_titles(), scan_source=scan_src,
                ))
            except (ValueError, library.Problem) as e:
                return self.send(400, {"error": str(e)})
        if u.path == "/api/lib" and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                return self.send(200, library.query(
                    tab=q.get("tab", ""), q=q.get("q", ""), cwd=q.get("cwd", ""),
                    set_id=q.get("set", ""), scrap=q.get("scrap") == "1",
                    group=q.get("group", "project"), at=int(q.get("at") or 0),
                    n=int(q.get("n") if q.get("n") is not None else 120),
                    per_project=int(q.get("per") or 0),
                    titles=lib_titles(), trigger=q.get("noscan") != "1",
                ))
            except (ValueError, library.Problem) as e:
                return self.send(400, {"error": str(e)})
        if u.path.startswith("/lib-thumb/") and self.allowed(False):
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            tok = self.headers.get("X-Token") or q.get("token") or ""
            if not secrets.compare_digest(tok.encode("utf-8"), self.thumb_token().encode("utf-8")):
                return self.send(403, {"error": "请刷新页面"})
            raw_id = u.path[len("/lib-thumb/"):]
            if not raw_id.isdigit():
                return self.send(404, "not found", "text/plain")
            got = library.thumb(int(raw_id))
            if not got:
                return self.send(404, "not found", "text/plain")
            mime, data = got
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=86400")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.end_headers()
            return self.wfile.write(data)
        if u.path == "/api/skills" and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            return self.send(200, {"skills": skills.listing(os.path.expanduser(q.get("cwd", "")), q.get("kind") or "claude")})
        if u.path == "/api/preview/devices" and self.allowed():
            return self.send(200, preview.list_devices(exclude_ports=(PORT,)))
        if u.path == "/api/preview/shot" and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                mime, data, w, h = preview.screenshot(q.get("id", ""))
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                if w and h:
                    self.send_header("X-Width", str(w))
                    self.send_header("X-Height", str(h))
                self.end_headers()
                return self.wfile.write(data)
            except preview.Problem as e:
                return self.send(400, {"error": str(e)})
        if u.path == "/api/agents" and self.allowed():
            return self.send(200, {"agents": agents.public(), "found": agents.detect(), "problems": agents.problems()})
        if u.path == "/api/doc" and self.allowed():
            try:
                return self.send(200, docs.read(parse_qs(u.query).get("id", [""])[0]))
            except docs.Missing as e:
                return self.send(400, {"error": str(e)})
        if u.path == "/api/doc-image" and self.allowed():
            try:
                q = parse_qs(u.query)
                kind, data = docs.rel_image(q.get("doc", [""])[0], q.get("rel", [""])[0]) if q.get("rel") else docs.image(q.get("name", [""])[0])
                return self.send(200, data, kind)
            except docs.Missing as e:
                return self.send(400, {"error": str(e)})
        if u.path in ("/api/chat", "/api/image", "/api/export") and self.allowed():
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                if u.path == "/api/chat":
                    since = 0 if self.is_phone and "before" in q else int(q.get("since") or 0)
                    data = chat(q.get("id"), q.get("epoch"), since)
                    return self.send(200, phone_chat(data, q) if self.is_phone else data)
                if u.path == "/api/export":
                    return self.send(200, export_chat(q.get("id", ""), q.get("brief") == "1", q.get("carry") == "1"))
                kind, data = image(q.get("id"), int(q["at"]), int(q["n"]))
                return self.send(200, data, kind)
            except Fail as e:
                return self.send(400, {"error": str(e)})
            except (ValueError, KeyError, IndexError, TypeError, OSError, ImportError, sqlite3.Error):
                return self.send(400, {"error": "读取失败"})
        if u.path.startswith("/api/") and not self.allowed():
            return self.send(403, {"error": "请刷新页面"})
        self.send(404, {"error": "后台还没有这个功能，重启后才能用"})

    def stream(self, q):
        """终端画面：先回放已有内容，再持续推送，直到网页关掉或对话结束。"""
        try:
            t = web_term(q.get("id", [""])[0])
        except Fail as e:
            return self.send(400, {"error": str(e)})
        with t.more:
            at, first = t.base + len(t.buf), bytes(t.buf)
        self.send_response(200)
        for k, v in (("Content-Type", "application/octet-stream"), ("Cache-Control", "no-store"), ("X-Replay", str(len(first))),
                     ("X-Theme", theme()), ("X-Size", "%d,%d" % t.size)):
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(first)
            while self.stream_alive():
                with t.more:
                    t.more.wait_for(lambda: not t.alive or not self.stream_alive() or t.base + len(t.buf) > at, self.stream_wait())
                    if not self.stream_alive():
                        return
                    at = max(at, t.base)
                    data = bytes(t.buf[at - t.base:])
                    at += len(data)
                    done = not t.alive
                if data:
                    self.wfile.write(data)
                elif done:
                    return
                elif select.select([self.connection], [], [], 0)[0]:
                    return  # 网页已断开
        except OSError:
            pass

    def upload(self):
        """存一份网页贴进来的文件，返回它的路径。"""
        to = None
        try:
            left = int(self.headers.get("Content-Length") or 0)
            if WIN and left < 0:
                raise Fail("请求无效")
            if left > 1 << 30:
                raise Fail("文件超过 1 GB，请直接把文件路径发给 Claude")
            name, for_doc = unquote(self.headers.get("X-Name") or ""), bool(self.headers.get("X-Doc"))
            ref = ""
            if for_doc:
                to, ref = docs.new_image(name, self.headers.get("X-Doc"))
            else:
                to = new_file(name)
            with open(to, "xb") as f:
                while left:
                    data = self.rfile.read(min(left, 1 << 20))
                    if not data:
                        raise Fail("上传中断了")
                    if WIN:
                        self._read_bytes = getattr(self, "_read_bytes", 0) + len(data)
                    f.write(data)
                    left -= len(data)
            return self.send(200, {"path": str(to), "ref": ref or "images/" + to.name})
        except (Fail, docs.Missing, OSError, ValueError) as e:
            if to and for_doc:
                to.unlink(missing_ok=True)  # 文档的图片放在同一个文件夹里，只能删这一张
            elif to:
                shutil.rmtree(to.parent, ignore_errors=True)
            self.close_connection = True
            return self.send(400, {"error": str(e) if isinstance(e, (Fail, docs.Missing)) else f"文件没存下来：{e}"})

    def do_POST(self):
        if not self.allowed():
            return self.send(403, {"error": "请刷新页面"})
        if self.is_phone and self.path in ("/api/phone", "/api/agents", "/api/quit"):
            return self.send(403, {"error": "这项操作只能在电脑上进行"})
        if self.path == "/api/quit":
            clear_webopen()
            self.send(200, {"message": "已停止"})
            if WIN:
                self.wfile.flush()
            def bye():
                phone.stop()
                term.stop_all(quit_keeper=True)
                self.server.shutdown()
            return threading.Thread(target=bye).start()
        if self.path == "/api/upload":
            return self.upload()
        if self.path not in ("/api/open", "/api/new", "/api/delete", "/api/restore", "/api/purge", "/api/mark", "/api/rename", "/api/move", "/api/autoname", "/api/file", "/api/rules", "/api/side", "/api/side-drop", "/api/branch",
                             "/api/say", "/api/unqueue", "/api/recall", "/api/start", "/api/key", "/api/size", "/api/stop", "/api/model", "/api/origin", "/api/doc", "/api/doc-delete", "/api/doc-pin", "/api/doc-folder", "/api/doc-import", "/api/doc-auto", "/api/doc-link", "/api/dirs", "/api/disk", "/api/place", "/api/paths", "/api/agents", "/api/lib", "/api/worktree", "/api/shell", "/api/lost", "/api/seen", "/api/nap", "/api/prefs", "/api/phone", "/api/answer", "/api/preview"):
            return self.send(404, {"error": "不可用"})
        try:
            if WIN:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 <= n <= 20_000_000:
                    raise Fail("请求大小无效")
                body = self.rfile.read(n)
                self._read_bytes = len(body)
                d = json.loads(body)
            else:
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20_000_000)))
            if self.path in ("/api/file", "/api/disk") and phone.protected(d.get("path")):
                return self.send(403, {"error": "不能修改连接资料"})
            if self.path == "/api/agents":
                do = d.get("do")
                if do == "add":
                    a = agents.save(d)
                    _live["at"] = 0
                    return self.send(200, {"agent": a, "message": f"已添加 {a['name']}"})
                if do == "edit":
                    a = agents.edit(d)
                    return self.send(200, {"agent": a, "message": "已保存"})
                if do == "remove":
                    aid = d.get("id")
                    if any(t.kind == aid for t in term.alive()):
                        raise Fail("这个工具还有对话正在网页里运行，请先结束再移除")
                    agents.remove(aid)
                    _live["at"] = 0
                    return self.send(200, {"message": "已移除，对话记录都还在"})
                raise Fail("请求无效")
            jobs = {"/api/delete": lambda: delete(d.get("id")), "/api/restore": lambda: bring_back(d.get("id")),
                    "/api/mark": lambda: save_mark(d.get("id"), d.get("key") or "", d.get("on") is True),
                    "/api/rename": lambda: save_name(d.get("id"), d.get("name")),
                    "/api/purge": lambda: purge([d.get("id")]), "/api/side-drop": lambda: side_drop(d.get("id"))}
            web = {"/api/key": lambda: web_key(d), "/api/size": lambda: web_size(d), "/api/stop": lambda: web_stop(d.get("id")),
                   "/api/model": lambda: set_model(d.get("id"), d.get("model") if "model" in d else None, d.get("effort") if "effort" in d else None)}
            if self.path == "/api/move":
                with trash_lock:
                    return self.send(200, move_chat(d.get("id"), d.get("cwd")))
            if self.path == "/api/shell":
                return self.send(200, shell(d))
            if self.path == "/api/lost":
                return self.send(200, mark_lost_seen(d))
            if self.path == "/api/seen":
                res = unread.seen(d.get("ids"))
                with _list_lock:
                    _list_last.clear()
                return self.send(200, res)
            if self.path == "/api/nap":
                n = nap.set_after(d.get("after"))
                return self.send(200, {"after": n, "message": f"闲置 {n} 分钟后自动休眠" if n else "已关闭自动休眠"})
            if self.path == "/api/prefs":
                if self.is_phone and d.get("seed"):
                    return self.send(200, prefs.snapshot())
                return self.send(200, prefs.update(d.get("set"), seed=d.get("seed") is True))
            if self.path == "/api/answer":
                return self.send(200, {"message": answer(d, self.is_phone)})
            if self.path == "/api/preview":
                return self.send(200, preview.act(d, save_file_fn=lambda name, data: _save_branch_file(name, data, is_image=True)))
            if self.path == "/api/phone":
                return self.send(200, phone.action(d))
            if self.path == "/api/say":
                with autodoc.manual_send(d.get("manual")):
                    result = say(d.get("id"), d.get("text"), d.get("skip") is True, d.get("files"), raw_text=d.get("raw_text"), files_meta=d.get("files_meta"))
                return self.send(200, result)
            if self.path == "/api/unqueue":
                return self.send(200, unqueue(d.get("id"), d.get("qid")))
            if self.path == "/api/recall":
                return self.send(200, recall(d.get("id")))
            if self.path == "/api/start":
                with autodoc.manual_send(d.get("manual")):
                    result = {"id": web_new(d.get("cwd"), d.get("text"), d.get("skip") is True, d.get("files"), d.get("model") or "", d.get("kind") or "claude", d.get("effort") or "")}
                return self.send(200, result)
            if self.path == "/api/side":
                _sid = side_new(d.get("id"), d.get("kind") or "", d.get("side_id") or "", d.get("force_new") is True)
                return self.send(200, {"id": _sid, "kind": (side.of(_sid) or {}).get("kind") or ""})
            if self.path == "/api/branch":
                return self.send(200, branch_chat(d.get("id"), d.get("at"), d.get("mode")))
            if self.path == "/api/file":
                if d.get("do") == "new":
                    return self.send(200, {"path": look.create(d.get("path"), d.get("name"))})
                return self.send(200, look.save(d.get("path"), d.get("text"), d.get("known"), d.get("force") is True))
            if self.path == "/api/rules":
                return self.send(200, {"message": rules.save(d)})
            if self.path == "/api/autoname":
                return self.send(200, {"name": naming.suggest(*whole_chat(d.get("id")))})
            if self.path == "/api/doc":
                res = docs.save(d.get("id"), d.get("text"), d.get("base"), d.get("folder") or "", d.get("base_text"))
                autodoc.notify_user_save(res.get("id"))
                return self.send(200, res)
            if self.path == "/api/doc-link":
                if self.is_phone or sys.platform != "darwin" or not d.get("pick"):
                    raise Fail("请在 Mac 本机选择原文件")
                return self.send(200, {"ids": [docs.link(x) for x in docs.pick()]})
            if self.path == "/api/doc-delete":
                msg = docs.delete(d.get("id"))
                autodoc.remove(d.get("id"))
                return self.send(200, {"message": msg})
            if self.path == "/api/doc-auto":
                return self.send(200, autodoc.configure(d))
            if self.path == "/api/doc-pin":
                return self.send(200, {"message": docs.pin(d.get("id"), d.get("on") is True)})
            if self.path == "/api/doc-folder":
                do = d.get("do")
                if do == "create":
                    return self.send(200, {"folder": docs.folder_create(d.get("name"), d.get("parent") or "")})
                if do == "rename":
                    return self.send(200, {"message": docs.folder_rename(d.get("id"), d.get("name"))})
                if do == "delete":
                    return self.send(200, {"message": docs.folder_delete(d.get("id"))})
                if do in ("move-doc", "move_doc"):
                    return self.send(200, {"message": docs.move_doc(d.get("id"), d.get("folder") or "")})
                if do in ("move-folder", "move_folder"):
                    return self.send(200, {"message": docs.move_folder(d.get("id"), d.get("parent") or "")})
                if do in ("reorder-docs", "reorder_docs"):
                    return self.send(200, {"message": docs.reorder_docs(d.get("ids"), d.get("folder") if "folder" in d else None)})
                if do in ("reorder-folders", "reorder_folders"):
                    return self.send(200, {"message": docs.reorder_folders(d.get("ids"), d.get("parent") if "parent" in d else None)})
                raise Fail("请求无效")
            if self.path == "/api/doc-import":
                return self.send(200, docs.import_docs(d.get("files") or d.get("items"), d.get("folder") or ""))
            if self.path == "/api/dirs":
                return self.send(200, {"dirs": disk.many(d.get("paths"), d.get("hidden") is True)})
            if self.path == "/api/paths":
                return self.send(200, disk.check_paths(d.get("cwd"), d.get("paths")))
            if self.path == "/api/lib":
                if d.get("do") == "add-chat-image":
                    return self.send(200, lib_add_chat_image(d))
                return self.send(200, library.act(d, known_dirs=lib_known_dirs() if d.get("do") == "add" and not d.get("sid") else (), session_info=lib_session_info))
            if self.path == "/api/disk":
                return self.send(200, {"message": disk.do(d.get("do"), d.get("path"), d.get("name"), used_dirs() if d.get("do") in ("rename", "trash") else ())})
            if self.path == "/api/place":
                return self.send(200, {"message": disk.pin(d.get("path"), d.get("on") is True)})
            if self.path == "/api/worktree":
                return self.send(200, gitview.worktree(
                    d.get("dir", ""),
                    d.get("action", ""),
                    branch=d.get("branch", ""),
                    path=d.get("path", ""),
                    force=d.get("force") is True,
                    running_dirs_fn=running_dirs,
                ))
            if self.path == "/api/new" and "cwd" in d:
                with autodoc.manual_send(d.get("manual")):
                    result = {"message": new_term(d["cwd"], d.get("skip") is True, d.get("model") or "", d.get("kind") or "claude", d.get("text"), d.get("files"), d.get("effort") or "")}
                return self.send(200, result)
            if self.path == "/api/origin":
                return self.send(200, {"files": origin(d)})
            if self.path in web:
                return self.send(200, {"message": web[self.path]()})
            if self.path in jobs:
                with trash_lock:
                    return self.send(200, {"message": jobs[self.path]()})
            msg = act(d.get("id"), self.path[5:], d.get("skip") is True, d.get("model") or "", d.get("effort") or "")
            if self.path == "/api/open":
                drop_lost(d.get("id"))
            self.send(200, {"message": msg})
        except (Fail, autodoc.Problem, branch.Problem, docs.Missing, disk.Problem, naming.Problem, rules.Problem, agents.Problem, library.Problem, gitview.Problem, nap.Problem, prefs.Problem, unread.Problem, phone.Problem, preview.Problem) as e:
            self.send(400, {"error": str(e)})
        except OSError as e:
            self.send(400, {"error": f"操作失败：{e.strerror or e}"})
        except (ValueError, AttributeError, TypeError):
            self.send(400, {"error": "请求无效"})


phone.configure(Handler, PORT)


if __name__ == "__main__":
    if any(a in ("-V", "--version") for a in sys.argv[1:]):
        print(f"CCDesk v{APP_VERSION}")
        sys.exit(0)
    clean_env()
    try:
        saved = json.loads(CACHE.read_text(encoding="utf-8") if WIN else CACHE.read_text())
        if saved.get("version") in (3, CACHE_VERSION):
            cache.update(saved["files"])
            agy_cache.update(saved["agy"])
            pi_cache.update(saved.get("pi") or {})
            dsh_cache.update(saved.get("dsh") or {})
            for s in (*cache.values(), *agy_cache.values(), *pi_cache.values(), *dsh_cache.values()):
                docs.backfill(s)
    except (OSError, ValueError, KeyError):
        pass
    try:
        server = osapi.make_http_server(("127.0.0.1", PORT), Handler) if WIN else ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as e:
        sys.exit(f"端口 {PORT} 无法使用：{e}")
    term.tools.update(codex=codex, agy=agy, pi=pi, dsh=dsh)
    term.restore()
    load_lost()  # 接回来的不算中断，所以要放在后面
    nap.start(nap_once)
    unread.start(unread_once)
    autodoc.start({
        "has_agent": lambda k: bool(agents.get(k)),
        "resolve_sid": _autodoc_resolve_sid,
        "is_busy": _autodoc_is_busy,
        "dispatch": _autodoc_dispatch,
    })
    phone.auto_start(Handler, PORT)
    term.serve_guests()
    def _on_term(*a):
        def stop_all():
            phone.stop()
            server.shutdown()
        threading.Thread(target=stop_all, daemon=True).start()
    signal.signal(signal.SIGTERM, _on_term)
    try:
        server.serve_forever()
    finally:
        phone.stop()
