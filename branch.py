"""对话分支：从指定用户消息分出独立新对话（edit / new），记录血缘关系到 branches.json。"""
import base64
import json
import os
import re
import signal
import sqlite3
import stat
import subprocess
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

import agents
import codex
import pi
import share
import term

HERE = Path(__file__).resolve().parent
FILE = HERE / "branches.json"
UUID_RE = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z", re.I)
CLAUDE_KEEP_TYPES = ("user", "assistant", "system", "attachment")
CLAUDE_KEEP_PREFIXES = tuple(f'{{"type":"{t}"'.encode() for t in CLAUDE_KEEP_TYPES)
IMAGE_EXT = {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}

CODEX_CMD = None  # 测试可覆写为假脚本命令列表，绝不启动真实 codex
CODEX_TIMEOUT = 40

lock = threading.Lock()
_cache = {"stamp": None, "data": {}}
_inflight_lock = threading.Lock()
_inflight = {}  # parent_sid -> {"key": (at, mode), "event": Event, "result": None, "error": None}


class Problem(Exception):
    pass


def _now_iso():
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def _file_stamp():
    p = Path(FILE)
    try:
        st = p.stat()
        return (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return (str(p), 0, -1)


def load():
    """读取 branches.json，按文件时间戳缓存；不存在或损坏时当空处理。"""
    stamp = _file_stamp()
    if _cache["stamp"] == stamp:
        return dict(_cache["data"])
    data = {}
    if stamp[2] >= 0:
        try:
            raw = json.loads(Path(FILE).read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                data = {
                    k: dict(v)
                    for k, v in raw.items()
                    if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("parent"), str) and v["parent"]
                }
        except (OSError, ValueError):
            data = {}
    _cache["stamp"] = stamp
    _cache["data"] = data
    return dict(data)


def of(sid):
    return load().get(sid)


def _write_all(data):
    p = Path(FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, p)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    _cache["stamp"] = None


def record(new_sid, parent, at, mode, n):
    entry = {"parent": parent, "at": str(at), "mode": mode, "n": int(n), "time": _now_iso()}
    with lock:
        data = load()
        data[new_sid] = entry
        _write_all(data)
    return dict(entry)


def drop(sid):
    with lock:
        data = load()
        if sid in data:
            data.pop(sid, None)
            _write_all(data)


def next_title(base_title, used_titles):
    """生成“原标题 · 分支”，同名时加数字，总长不超过 100 字。"""
    clean = re.sub(r"[\x00-\x1f\x7f-\x9f]", "", str(base_title or "")).strip() or "（无标题）"
    used = set(used_titles or ())
    suffix = " · 分支"
    head = clean[: max(1, 100 - len(suffix))].rstrip()
    cand = head + suffix
    if cand not in used:
        return cand
    i = 2
    while True:
        suf = f" · 分支 {i}"
        head = clean[: max(1, 100 - len(suf))].rstrip()
        cand = head + suf
        if cand not in used:
            return cand
        i += 1


def _place_no_clobber(tmp_path, dst_path, mode):
    os.chmod(tmp_path, mode)
    try:
        os.link(tmp_path, dst_path)
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


def _extract_claude_images(content, save_file_fn):
    out = []
    if not isinstance(content, list):
        return out
    idx = 0
    for b in content:
        if not isinstance(b, dict) or b.get("type") != "image":
            continue
        src = b.get("source") or {}
        mt = src.get("media_type") or ""
        if src.get("type") == "base64" and mt in IMAGE_EXT and isinstance(src.get("data"), str):
            idx += 1
            try:
                raw = base64.b64decode(src["data"])
            except ValueError:
                continue
            out.append(save_file_fn(f"图片-{idx}{IMAGE_EXT[mt]}", raw, True))
    return out


def _extract_pi_images(content, save_file_fn):
    out = []
    if not isinstance(content, list):
        return out
    idx = 0
    for b in content:
        if not isinstance(b, dict) or b.get("type") != "image":
            continue
        mt = b.get("mimeType") or ""
        if mt in IMAGE_EXT and isinstance(b.get("data"), str):
            idx += 1
            try:
                raw = base64.b64decode(b["data"])
            except ValueError:
                continue
            out.append(save_file_fn(f"图片-{idx}{IMAGE_EXT[mt]}", raw, True))
    return out


def fork_claude(src_path, at, mode, *, is_human_fn, save_file_fn, is_busy_fn, kind, cwd):
    """流式复制 Claude 家族（含套壳）JSONL 到截断点，原文件只读不改。"""
    src = Path(src_path)
    if not src.is_file():
        raise Problem("找不到这个对话，可能已被清理")
    src_st = os.stat(src)
    src_mode = stat.S_IMODE(src_st.st_mode)
    new_sid = str(uuid.uuid4())
    dst = src.parent / f"{new_sid}.jsonl"

    tmp_fd, tmp_name = tempfile.mkstemp(prefix=f".{new_sid}.", suffix=".tmp", dir=str(src.parent))
    tmp_path = Path(tmp_name)
    placed = False
    try:
        seen_uids = set()
        pending_tools = {}  # tool_use_id -> assistant msg start byte offset in tmp file
        msg_start = {}      # msg_id -> first byte offset in tmp file
        human_n = 0
        target_found = False
        target_n = 0
        target_text = ""
        target_content = None
        saw_next_cut = False
        written_bytes = 0

        with os.fdopen(tmp_fd, "wb") as out_f, open(src, "rb") as in_f:
            tmp_fd = -1
            for line in in_f:
                if not line.endswith(b"\n"):
                    break  # 正在写入的半行不复制
                if line.startswith(b'{"type":"') and not line.startswith(CLAUDE_KEEP_PREFIXES):
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                ltype = d.get("type")
                if ltype not in CLAUDE_KEEP_TYPES or d.get("isSidechain"):
                    continue

                hu = is_human_fn(d)
                eff_uid = (hu[0] if hu else "") or (d.get("uuid") if ltype in ("user", "assistant") else "")
                if eff_uid and eff_uid in seen_uids:
                    continue
                if eff_uid:
                    seen_uids.add(eff_uid)

                if hu is not None:
                    human_n += 1
                    if not target_found:
                        if hu[0] and hu[0] == at:
                            target_found = True
                            target_n = human_n
                            target_text = hu[1]
                            target_content = hu[2]
                            if mode == "edit":
                                break
                    elif mode == "new":
                        saw_next_cut = True
                        break
                elif target_found and mode == "new":
                    if d.get("subtype") == "compact_boundary" or d.get("isCompactSummary"):
                        saw_next_cut = True
                        break

                pos = out_f.tell()
                if hu is not None:  # 更早几轮没结果的调用（当时被强行关掉）CLI 自己会处理，不能从那里截断
                    pending_tools.clear()
                    msg_start.clear()
                if d.get("subtype") == "compact_boundary":
                    pending_tools.clear()
                    msg_start.clear()
                elif ltype == "assistant":
                    msg = d.get("message") or {}
                    mid = msg.get("id")
                    start_pos = msg_start.setdefault(mid, pos) if mid else pos
                    content = msg.get("content")
                    if isinstance(content, list):
                        for b in content:
                            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id"):
                                pending_tools[b["id"]] = start_pos
                elif ltype == "user":
                    content = (d.get("message") or {}).get("content")
                    if isinstance(content, list):
                        for b in content:
                            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id"):
                                pending_tools.pop(b["tool_use_id"], None)

                d["sessionId"] = new_sid
                if "session_id" in d:
                    d["session_id"] = new_sid
                out_f.write((json.dumps(d, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))

            if not target_found:
                raise Problem("找不到这条消息，请刷新后重试")

            if mode == "edit" and target_n == 1:
                files = _extract_claude_images(target_content, save_file_fn)
                return {"id": "", "blank": True, "kind": kind, "cwd": cwd, "text": target_text, "files": files, "n": 1}

            if mode == "new" and not saw_next_cut and is_busy_fn():
                raise Problem("这一轮做完才能从这里分出去")

            if pending_tools:
                cut_pos = min(pending_tools.values())
                out_f.truncate(cut_pos)
                out_f.seek(cut_pos)
            written_bytes = out_f.tell()
            if written_bytes <= 0:
                raise Problem("截断后没有可保留的对话内容")
            out_f.flush()

        _place_no_clobber(tmp_path, dst, src_mode)
        placed = True
        files = _extract_claude_images(target_content, save_file_fn) if mode == "edit" else []
        return {"id": new_sid, "text": target_text if mode == "edit" else "", "files": files, "n": target_n}
    finally:
        if tmp_fd >= 0:
            try:
                os.close(tmp_fd)
            except OSError:
                pass
        if not placed:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def fork_pi(src_path, at, mode, *, save_file_fn, is_busy_fn, cwd):
    """沿 pi 树状记录的祖先链截断并写新文件（头换新 id + parentSession），原文件只读不改。"""
    src = Path(src_path)
    if not src.is_file():
        raise Problem("找不到这个对话，可能已被清理")
    src_st = os.stat(src)
    src_mode = stat.S_IMODE(src_st.st_mode)

    orig_header = None
    entries = {}      # eid -> (raw_line_bytes, parsed_dict)
    parent_map = {}   # eid -> parent_id
    leaf = None
    seq = 0

    with open(src, "rb") as f:
        for line in f:
            if not line.endswith(b"\n"):
                break
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            kind = d.get("type")
            if kind == "session":
                if orig_header is None:
                    orig_header = d
                continue
            raw_id = d.get("id")
            if isinstance(raw_id, str) and raw_id:
                eid = raw_id
                pid = d.get("parentId")
            else:
                seq += 1
                eid = f"_seq_{seq}"
                pid = leaf
            if kind == "custom" and pid is None:
                continue
            parent_map[eid] = pid
            entries[eid] = (line, d)
            leaf = eid

    branch = []
    seen = set()
    cur = leaf
    while cur and cur in entries and cur not in seen:
        seen.add(cur)
        branch.append(cur)
        cur = parent_map.get(cur)
    branch.reverse()

    user_positions = []  # [(pos_in_branch, eid, text, content)]
    for pos, eid in enumerate(branch):
        d = entries[eid][1]
        if d.get("type") != "message":
            continue
        msg = d.get("message")
        if not isinstance(msg, dict) or msg.get("role") != "user":
            continue
        content = msg.get("content")
        text = pi._text_of(content).strip()
        has_img = isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content)
        if text or has_img:
            user_positions.append((pos, eid, text, content))

    target_idx = next((i for i, x in enumerate(user_positions) if x[1] == at), None)
    if target_idx is None:
        raise Problem("找不到这条消息，请刷新后重试")

    target_pos, _, target_text, target_content = user_positions[target_idx]
    target_n = target_idx + 1

    if mode == "edit" and target_n == 1:
        files = _extract_pi_images(target_content, save_file_fn)
        return {"id": "", "blank": True, "kind": "pi", "cwd": cwd, "text": target_text, "files": files, "n": 1}

    if mode == "edit":
        kept = branch[:target_pos]
    else:
        next_user_pos = user_positions[target_idx + 1][0] if target_idx + 1 < len(user_positions) else None
        # 若目标轮后面紧跟 compaction，截断在 compaction 之前
        comp_pos = next((p for p in range(target_pos + 1, next_user_pos if next_user_pos is not None else len(branch))
                         if entries[branch[p]][1].get("type") == "compaction"), None)
        cut_pos = comp_pos if comp_pos is not None else next_user_pos
        if cut_pos is None:
            if is_busy_fn():
                raise Problem("这一轮做完才能从这里分出去")
            kept = branch[:]
        else:
            kept = branch[:cut_pos]

    # 不能留下没有 toolResult 的 toolCall
    open_calls = {}  # call_id -> pos in kept
    for idx_k, eid in enumerate(kept):
        d = entries[eid][1]
        if d.get("type") == "compaction":
            open_calls.clear()
            continue
        if d.get("type") != "message":
            continue
        msg = d.get("message") or {}
        role = msg.get("role")
        if role == "assistant":
            content = msg.get("content")
            if isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "toolCall" and b.get("id"):
                        open_calls[b["id"]] = idx_k
        elif role == "user":
            open_calls.clear()
        elif role == "toolResult":
            cid = msg.get("toolCallId")
            if cid:
                open_calls.pop(cid, None)
    if open_calls:
        kept = kept[: min(open_calls.values())]

    if not kept:
        raise Problem("截断后没有可保留的对话内容")

    new_sid = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    now_iso = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
    fname = now.strftime("%Y-%m-%dT%H-%M-%S-") + f"{now.microsecond // 1000:03d}Z_{new_sid}.jsonl"
    dst = src.parent / fname

    header = dict(orig_header) if isinstance(orig_header, dict) else {"type": "session", "version": 3, "cwd": cwd}
    header["type"] = "session"
    header["id"] = new_sid
    header["timestamp"] = now_iso
    header["parentSession"] = str(src)

    tmp_fd, tmp_name = tempfile.mkstemp(prefix=f".{new_sid}.", suffix=".tmp", dir=str(src.parent))
    tmp_path = Path(tmp_name)
    placed = False
    try:
        with os.fdopen(tmp_fd, "wb") as out_f:
            tmp_fd = -1
            out_f.write((json.dumps(header, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
            for eid in kept:
                out_f.write(entries[eid][0])
            out_f.flush()
        _place_no_clobber(tmp_path, dst, src_mode)
        placed = True
    finally:
        if tmp_fd >= 0:
            try:
                os.close(tmp_fd)
            except OSError:
                pass
        if not placed:
            try:
                tmp_path.unlink()
            except OSError:
                pass

    files = _extract_pi_images(target_content, save_file_fn) if mode == "edit" else []
    return {"id": new_sid, "text": target_text if mode == "edit" else "", "files": files, "n": target_n}


def _kill_proc_group(proc):
    if term.WIN:
        proc.kill()
        try: proc.wait(timeout=3)
        except subprocess.TimeoutExpired: pass
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            pass


def codex_app_server_fork(thread_id, last_turn_id, timeout=None):
    """通过 codex app-server 的 initialize -> thread/fork 分出新线程；超时或结束保证收干净进程。"""
    timeout = CODEX_TIMEOUT if timeout is None else timeout
    cmd = list(CODEX_CMD) if CODEX_CMD else agents.argv("codex", ["codex", "app-server"])
    direct = bool(CODEX_CMD) or (bool(cmd) and os.path.isabs(cmd[0]))

    init_req = {"id": 0, "method": "initialize", "params": {"clientInfo": {"name": "ccdesk", "version": "1"}}}
    initialized = {"method": "initialized"}
    fork_req = {"id": 1, "method": "thread/fork", "params": {"threadId": thread_id, "lastTurnId": last_turn_id}}

    timed_out = threading.Event()
    stdin_f = None
    proc = None

    run_cwd = str(Path.home()) if Path.home().is_dir() else str(HERE)
    if term.WIN:
        proc = term.plat.PipeProcess(cmd, term.agent_env("codex"), run_cwd)
        stdin_f = proc.stdin
    elif direct:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            errors="replace",
            env=term.environment(),
            cwd=run_cwd,
            start_new_session=True,
        )
        stdin_f = proc.stdin
    else:
        r_fd, w_fd = os.pipe()
        stdin_f = os.fdopen(w_fd, "w")
        try:
            proc = subprocess.Popen(
                ["/bin/zsh", "-lic", f'exec "$@" <&{r_fd}', "zsh", *cmd],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                errors="replace",
                env=term.environment(),
                cwd=run_cwd,
                start_new_session=True,
                pass_fds=[r_fd],
            )
        except OSError:
            stdin_f.close()
            raise
        finally:
            os.close(r_fd)

    def on_timeout():
        timed_out.set()
        _kill_proc_group(proc)

    clock = threading.Timer(timeout, on_timeout)
    clock.start()
    result = None
    rpc_err = None
    try:
        stdin_f.write(json.dumps(init_req) + "\n")
        stdin_f.flush()
        for line in proc.stdout:
            brace = line.find("{")
            if brace < 0:
                continue
            try:
                d = json.loads(line[brace:])
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            if d.get("id") == 0:
                if d.get("error"):
                    rpc_err = d["error"]
                    break
                stdin_f.write(json.dumps(initialized) + "\n" + json.dumps(fork_req) + "\n")
                stdin_f.flush()
            elif d.get("id") == 1:
                if d.get("error"):
                    rpc_err = d["error"]
                else:
                    result = d.get("result") or {}
                break
    except OSError as e:
        if not timed_out.is_set():
            raise Problem(f"Codex 创建分支失败：{e}")
    finally:
        clock.cancel()
        try:
            stdin_f.close()
        except OSError:
            pass
        _kill_proc_group(proc)
        try:
            proc.stdout.close()
        except OSError:
            pass

    if timed_out.is_set():
        raise Problem("Codex 创建分支超时，请稍后重试")
    if rpc_err:
        msg = rpc_err.get("message") if isinstance(rpc_err, dict) else str(rpc_err)
        raise Problem(f"Codex 创建分支失败：{msg}")
    if not isinstance(result, dict):
        raise Problem("Codex 没有返回新对话编号")
    new_id = ((result.get("thread") or {}).get("id")) if isinstance(result.get("thread"), dict) else ""
    if not isinstance(new_id, str) or not UUID_RE.fullmatch(new_id):
        raise Problem("Codex 返回的对话编号无效")
    return new_id


def fork_codex(sid, at, mode, *, save_file_fn, is_busy_fn):
    """Codex 通过 app-server 的 thread/fork 分出新对话。"""
    ex = codex.exists(sid)
    if not ex:
        raise Problem("找不到这个 Codex 对话")
    if ex[0]:
        raise Problem("这个对话已归档，请先恢复")
    cwd = ex[1] or ""

    try:
        rows = codex.user_items(sid)
    except sqlite3.Error as e:
        raise Problem(f"读取 Codex 对话失败：{e}")

    user_turns = []
    for ordinal, turn_id, item_json in rows:
        try:
            content = json.loads(item_json).get("content")
        except (ValueError, TypeError, AttributeError):
            continue
        text = codex.user_text(content)
        pics = codex.pictures(content)
        if text or pics:
            user_turns.append((str(turn_id or ""), text, len(pics), ordinal))

    target_idx = next((i for i, x in enumerate(user_turns) if x[0] == at), None)
    if target_idx is None:
        raise Problem("找不到这条消息，请刷新后重试")

    _, target_text, pic_count, target_ordinal = user_turns[target_idx]
    target_n = target_idx + 1

    def extract_imgs():
        out = []
        for idx in range(pic_count):
            try:
                mt, raw = codex.image(sid, target_ordinal, idx)
                ext = IMAGE_EXT.get(mt, ".png")
                out.append(save_file_fn(f"图片-{idx + 1}{ext}", raw, True))
            except (OSError, ValueError, KeyError, IndexError, sqlite3.Error):
                continue
        return out

    if mode == "edit" and target_n == 1:
        return {"id": "", "blank": True, "kind": "codex", "cwd": cwd, "text": target_text, "files": extract_imgs(), "n": 1}

    if mode == "edit":
        last_turn_id = user_turns[target_idx - 1][0]
    else:
        try:
            st_rows = codex.query(
                "thread_history",
                "select status from thread_turns where thread_id=? and turn_id=?",
                (sid, at),
            )
        except sqlite3.Error:
            st_rows = []
        if (st_rows and st_rows[0][0] == "inProgress") or (target_idx == len(user_turns) - 1 and is_busy_fn()):
            raise Problem("这一轮做完才能从这里分出去")
        last_turn_id = at

    if not last_turn_id:
        raise Problem("找不到对应的截断轮次")

    new_sid = codex_app_server_fork(sid, last_turn_id)
    files = extract_imgs() if mode == "edit" else []
    return {"id": new_sid, "text": target_text if mode == "edit" else "", "files": files, "n": target_n}


def fork_agy(sid, at, mode, *, whole_chat_fn, image_fn, save_file_fn, is_busy_fn, kind="agy"):
    """无法原地截断的工具（agy / dsh）：把截止到该位置的内容导出成 Markdown 附到新对话输入框。"""
    meta, blocks = whole_chat_fn(sid)
    user_blocks = [(i, b) for i, b in enumerate(blocks) if b.get("k") == "user"]
    hit = next(((u_idx, bi, b) for u_idx, (bi, b) in enumerate(user_blocks) if b.get("at") == at), None)
    if hit is None:
        raise Problem("找不到这条消息，请刷新后重试")
    u_idx, target_bi, target_b = hit
    target_n = u_idx + 1
    target_text = target_b.get("text") or ""
    cwd = meta.get("cwd") or ""

    def extract_imgs():
        out = []
        for idx, pair in enumerate(target_b.get("images") or ()):
            try:
                mt, raw = image_fn(sid, pair[0], pair[1])
                ext = IMAGE_EXT.get(mt, ".png")
                out.append(save_file_fn(f"图片-{idx + 1}{ext}", raw, True))
            except Exception:
                continue
        return out

    if mode == "edit" and target_n == 1:
        return {"id": "", "blank": True, "kind": kind, "cwd": cwd, "text": target_text, "files": extract_imgs(), "n": 1}

    if mode == "edit":
        sliced = blocks[:target_bi]
    else:
        is_last = u_idx == len(user_blocks) - 1
        if is_last and is_busy_fn():
            raise Problem("这一轮做完才能从这里分出去")
        next_bi = user_blocks[u_idx + 1][0] if not is_last else len(blocks)
        sliced = blocks[:next_bi]

    exp = share.export(meta, sliced)
    md_bytes = exp["text"].encode("utf-8")
    saved = save_file_fn(exp["name"], md_bytes, False)
    files = extract_imgs() if mode == "edit" else []
    return {
        "carry": {"name": exp["name"], "path": saved["path"], "size": saved["size"], "cwd": cwd, "kind": kind},
        "text": target_text if mode == "edit" else "",
        "files": files,
        "n": target_n,
    }


def run_exclusive(sid, at, mode, fn):
    """同一对话并发两次点击只建一个：同参数合并等待同一结果，不同参数拒绝并发。"""
    key = (str(at), str(mode))
    with _inflight_lock:
        existing = _inflight.get(sid)
        if existing is not None:
            same = existing["key"] == key
            slot = existing
        else:
            slot = {"key": key, "event": threading.Event(), "result": None, "error": None}
            _inflight[sid] = slot
            same = None

    if same is not None:
        if not same:
            raise Problem("这个对话正在创建分支，请稍候")
        slot["event"].wait(timeout=CODEX_TIMEOUT + 5)
        if slot["error"] is not None:
            raise slot["error"]
        if slot["result"] is None:
            raise Problem("创建分支失败，请重试")
        return dict(slot["result"])

    try:
        res = fn()
        slot["result"] = res
        return dict(res)
    except BaseException as e:
        slot["error"] = e
        raise
    finally:
        slot["event"].set()
        with _inflight_lock:
            if _inflight.get(sid) is slot:
                _inflight.pop(sid, None)
