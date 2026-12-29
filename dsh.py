"""DeepSeek Harness (dsh) 对话适配：zstd 分帧增量镜像、解析聊天块、读取模型与上下文上限、检测运行状态。"""
import base64, ctypes, ctypes.util, json, os, re, secrets, struct, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path

import docs
import osapi

WIN = sys.platform == "win32"
if not WIN:
    import fcntl

HERE = Path(__file__).resolve().parent
HOME = Path.home()
_INIT_ROOT = Path(os.environ.get("DSH_HOME") or (HOME / ".dsh"))
ROOT = _INIT_ROOT
MIRROR_DIR = HERE / "dshlog"
_INIT_RUN_DIR = Path(os.environ["CCDESK_DSH_RUN"]) if os.environ.get("CCDESK_DSH_RUN") else MIRROR_DIR / "run"
RUN_DIR = _INIT_RUN_DIR

MIRROR_VERSION = 2
MAX_FRAME_OUT = 256 * 1024 * 1024  # 单帧解压上限 256MB，防止内存撑爆
MAX_TOOL_RESULT_BYTES = 200 * 1024  # tool/result 单段文字超过 200KB 截断

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
DIR_RE = re.compile(r"\A(?:session-)?([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\Z", re.I)
SESS_FILE_RE = re.compile(r"\Asession\.v(\d+)\.jsonl(\.zstd)?\Z")
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif", "image/webp"}
EXT_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}

TOOLS = {
    "read": "读取", "write": "写入", "edit": "修改", "apply_patch": "应用补丁",
    "bash": "运行命令", "read_image": "查看图片", "skill": "使用技能",
    "ask_user_question": "提问", "todo_write": "更新待办",
    "web_search": "搜索网页", "web_fetch": "打开网页", "present": "展示结果",
    "job_output": "查看后台任务", "job_kill": "停止后台任务", "job_list": "列后台任务",
    "create_goal": "创建目标", "update_goal": "更新目标", "get_goal": "查看目标",
    "send_message": "发送消息", "grep": "搜索", "find": "搜索", "ls": "列目录",
}

DEFAULT_MODELS = [
    {"id": '["deepseek-official","deepseek-v4-flash"]', "name": "DeepSeek-V4-Flash"},
    {"id": '["deepseek-official","deepseek-flash"]', "name": "DeepSeek-V4.1-Flash"},
    {"id": '["deepseek-official","deepseek-v4-pro"]', "name": "DeepSeek-V4-Pro"},
]

DROP_TYPES = {
    "system/message",
    "request/header",
    "session/title-llm-request",
    "agent/inbox/spliced",
}

_ZSTD_PATHS = ("libzstd.dll", "zstd.dll") if WIN else ("/opt/homebrew/lib/libzstd.1.dylib", "/usr/local/lib/libzstd.1.dylib")
_zstd_lock = threading.Lock()
_zstd_loaded = False
_zstd_lib = None

_sid_locks_guard = threading.Lock()
_sid_locks = {}
_stat_cache = {}       # sid -> (str(src), ino, size, mtime_ns, mirror_ver, subagent)
_parents = {}          # 子 Agent -> 派它的对话
_source_map = {}       # sid -> (real_id, dir_path, file_path)
_models_cache = {"stamp": None, "models": [], "default": "", "windows": {}, "names": {}, "efforts": []}


class _ZstdInBuffer(ctypes.Structure):
    _fields_ = [("src", ctypes.c_void_p), ("size", ctypes.c_size_t), ("pos", ctypes.c_size_t)]


class _ZstdOutBuffer(ctypes.Structure):
    _fields_ = [("dst", ctypes.c_void_p), ("size", ctypes.c_size_t), ("pos", ctypes.c_size_t)]


def _root():
    if ROOT != _INIT_ROOT:
        return Path(ROOT)
    env = os.environ.get("DSH_HOME")
    return Path(os.path.expanduser(env)) if env else Path(ROOT)


def _sessions_dir():
    return _root() / "sessions"


def _mirror_dir():
    return Path(MIRROR_DIR)


def _run_dir():
    if RUN_DIR != _INIT_RUN_DIR:
        return Path(RUN_DIR)
    env = os.environ.get("CCDESK_DSH_RUN")
    return Path(env) if env else _mirror_dir() / "run"


def _models_file():
    return _mirror_dir() / "models.json"


def _sid_lock(sid):
    with _sid_locks_guard:
        lk = _sid_locks.get(sid)
        if lk is None:
            lk = _sid_locks[sid] = threading.Lock()
        return lk


def _load_zstd():
    global _zstd_loaded, _zstd_lib
    with _zstd_lock:
        if _zstd_loaded:
            return _zstd_lib
        cands = list(_ZSTD_PATHS)
        found = ctypes.util.find_library("zstd")
        if found and found not in cands:
            cands.append(found)
        lib = None
        for path in cands:
            try:
                lib = ctypes.CDLL(path)
                break
            except OSError:
                continue
        if lib is not None:
            try:
                lib.ZSTD_isError.argtypes = [ctypes.c_size_t]
                lib.ZSTD_isError.restype = ctypes.c_uint
                lib.ZSTD_getErrorName.argtypes = [ctypes.c_size_t]
                lib.ZSTD_getErrorName.restype = ctypes.c_char_p
                lib.ZSTD_findFrameCompressedSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
                lib.ZSTD_findFrameCompressedSize.restype = ctypes.c_size_t
                lib.ZSTD_createDStream.argtypes = []
                lib.ZSTD_createDStream.restype = ctypes.c_void_p
                lib.ZSTD_freeDStream.argtypes = [ctypes.c_void_p]
                lib.ZSTD_freeDStream.restype = ctypes.c_size_t
                lib.ZSTD_initDStream.argtypes = [ctypes.c_void_p]
                lib.ZSTD_initDStream.restype = ctypes.c_size_t
                lib.ZSTD_decompressStream.argtypes = [
                    ctypes.c_void_p,
                    ctypes.POINTER(_ZstdOutBuffer),
                    ctypes.POINTER(_ZstdInBuffer),
                ]
                lib.ZSTD_decompressStream.restype = ctypes.c_size_t
                lib.ZSTD_DStreamOutSize.argtypes = []
                lib.ZSTD_DStreamOutSize.restype = ctypes.c_size_t
            except AttributeError:
                lib = None
        _zstd_lib = lib
        _zstd_loaded = True
        return _zstd_lib


def reset_zstd_cache():
    """测试用：重置 libzstd 加载缓存。"""
    global _zstd_loaded, _zstd_lib
    with _zstd_lock:
        _zstd_loaded = False
        _zstd_lib = None


def zstd_available():
    return _load_zstd() is not None


def _ms_to_iso(ms):
    if isinstance(ms, str):
        return ms
    if not isinstance(ms, (int, float)) or ms <= 0:
        return ""
    try:
        dt = datetime.fromtimestamp(ms / 1000.0, timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"
    except (OSError, OverflowError, ValueError):
        return ""


def _trim_utf8_bytes(text, limit):
    raw = text.encode("utf-8", "replace")
    if len(raw) <= limit:
        return text
    keep = limit
    while keep > 0 and (raw[keep] & 0xC0) == 0x80:
        keep -= 1
    return raw[:keep].decode("utf-8", "replace") + "\n…（已截断）"


def _is_subagent_header(d):
    if not isinstance(d, dict) or d.get("type") != "session":
        return False
    depth = d.get("delegationDepth")
    if isinstance(depth, (int, float)) and depth > 0:
        return True
    origin = d.get("origin")
    origin_kind = origin.get("kind") if isinstance(origin, dict) else (str(origin) if isinstance(origin, str) else "")
    if origin_kind == "subagent":
        return True
    if (d.get("parentSession") or d.get("parentSessionId")) and "subagent" in origin_kind.lower():
        return True
    return False


def _slim_record(d):
    """精简单条记录；返回精简后的 dict 或 None（丢弃）。"""
    if not isinstance(d, dict):
        return None
    kind = d.get("type")
    if not isinstance(kind, str):
        return None
    if kind in DROP_TYPES or kind.startswith("session-log-deepseek/"):
        return None
    if kind == "session":
        out = {k: v for k, v in d.items() if k != "replayState"}
        return out

    data = d.get("data")
    if isinstance(data, dict):
        if kind == "user/message":
            src = data.get("source")
            src_kind = src.get("kind") if isinstance(src, dict) else ""
            if src_kind != "user":
                slim_data = {"source": {"kind": src_kind}}
            else:
                slim_data = {k: v for k, v in data.items() if k != "replayState"}
        elif kind == "assistant/message":
            slim_data = {k: v for k, v in data.items() if k not in ("stream", "replayState")}
            msg = slim_data.get("message")
            if isinstance(msg, dict) and "replayState" in msg:
                slim_data["message"] = {k: v for k, v in msg.items() if k != "replayState"}
        elif kind == "tool/result":
            slim_data = {k: v for k, v in data.items() if k != "replayState"}
            msg = slim_data.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), list):
                new_content = []
                for blk in msg["content"]:
                    if isinstance(blk, dict) and isinstance(blk.get("text"), str) and len(blk["text"]) > MAX_TOOL_RESULT_BYTES // 3:
                        if len(blk["text"].encode("utf-8", "replace")) > MAX_TOOL_RESULT_BYTES:
                            blk = dict(blk, text=_trim_utf8_bytes(blk["text"], MAX_TOOL_RESULT_BYTES))
                    new_content.append(blk)
                slim_data["message"] = dict(msg, content=new_content)
        elif kind == "request/context":
            slim_data = {k: v for k, v in data.items() if k not in ("tools", "messages", "replayState")}
        else:
            slim_data = {k: v for k, v in data.items() if k != "replayState"}
    else:
        slim_data = data

    out = {"type": kind}
    if "seq" in d:
        out["seq"] = d["seq"]
    if "time" in d:
        out["time"] = d["time"]
    if slim_data is not None:
        out["data"] = slim_data
    return out


def _decompress_frame_lines(lib, frame_bytes, max_out=MAX_FRAME_OUT):
    """流式解压单个完整 zstd 帧并逐行精简；返回 (ok, lines_bytes_list, is_subagent_or_None)。"""
    dstream = lib.ZSTD_createDStream()
    if not dstream:
        return False, [], None
    try:
        ret = lib.ZSTD_initDStream(dstream)
        if lib.ZSTD_isError(ret):
            return False, [], None
        out_cap = max(65536, int(lib.ZSTD_DStreamOutSize() or 131072))
        out_buf_raw = ctypes.create_string_buffer(out_cap)
        src_buf = (ctypes.c_char * len(frame_bytes)).from_buffer_copy(frame_bytes)
        in_buf = _ZstdInBuffer(ctypes.cast(src_buf, ctypes.c_void_p), len(frame_bytes), 0)

        total_out = 0
        carry = bytearray()
        lines_out = []
        subagent = None

        while in_buf.pos < in_buf.size:
            out_buf = _ZstdOutBuffer(ctypes.cast(out_buf_raw, ctypes.c_void_p), out_cap, 0)
            ret = lib.ZSTD_decompressStream(dstream, ctypes.byref(out_buf), ctypes.byref(in_buf))
            if lib.ZSTD_isError(ret):
                return False, [], subagent
            if out_buf.pos > 0:
                total_out += out_buf.pos
                if total_out > max_out:
                    return False, [], subagent
                chunk = out_buf_raw.raw[:out_buf.pos]
                carry.extend(chunk)
                start = 0
                while True:
                    nl = carry.find(b"\n", start)
                    if nl < 0:
                        break
                    raw_line = bytes(carry[start:nl])
                    start = nl + 1
                    if not raw_line.strip():
                        continue
                    try:
                        obj = json.loads(raw_line)
                    except ValueError:
                        continue
                    if subagent is None and isinstance(obj, dict) and obj.get("type") == "session":
                        subagent = _is_subagent_header(obj)
                    slim = _slim_record(obj)
                    if slim is not None:
                        lines_out.append((json.dumps(slim, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
                if start > 0:
                    del carry[:start]
            if ret == 0:
                break
        if carry.strip():
            try:
                obj = json.loads(bytes(carry))
                if subagent is None and isinstance(obj, dict) and obj.get("type") == "session":
                    subagent = _is_subagent_header(obj)
                slim = _slim_record(obj)
                if slim is not None:
                    lines_out.append((json.dumps(slim, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
            except ValueError:
                pass
        return True, lines_out, subagent
    finally:
        lib.ZSTD_freeDStream(dstream)


def _process_zstd_chunk(lib, data, max_out=MAX_FRAME_OUT, whole=False):
    """处理从 off 开始的字节流，按完整帧切片解压。
    返回 (consumed_bytes, lines_out, subagent_flag, broken_flag)。
    """
    n = len(data)
    if n == 0:
        return 0, [], None, False
    raw_buf = (ctypes.c_char * n).from_buffer_copy(data)
    base_addr = ctypes.addressof(raw_buf)
    pos = 0
    all_lines = []
    subagent = None
    broken = False

    while pos < n:
        rem = n - pos
        fsize = lib.ZSTD_findFrameCompressedSize(ctypes.c_void_p(base_addr + pos), rem)
        if lib.ZSTD_isError(fsize):
            err_name = (lib.ZSTD_getErrorName(fsize) or b"").decode("ascii", "replace")
            if "Src size is incorrect" in err_name or rem < 4:
                # 残缺尾帧，等下次继续
                break
            # 损坏的帧头
            broken = True
            break
        if fsize == 0 or pos + fsize > n:
            break
        frame_bytes = data[pos:pos + fsize]
        ok, flines, fsub = _decompress_frame_lines(lib, frame_bytes, max_out=max_out)
        if not ok:
            broken = True
            break
        if subagent is None and fsub is not None:
            subagent = fsub
        all_lines.extend(flines)
        pos += fsize
        if subagent is True and not whole:
            # 子 Agent 平时只要开头，看内容时才全部解开
            break
    return pos, all_lines, subagent, broken


def _process_plain_chunk(data, whole=False):
    """处理未压缩 session.vN.jsonl 的新增字节。返回 (consumed_bytes, lines_out, subagent_flag, broken_flag)。"""
    consumed = 0
    lines_out = []
    subagent = None
    start = 0
    while True:
        nl = data.find(b"\n", start)
        if nl < 0:
            break
        raw_line = data[start:nl]
        consumed = nl + 1
        start = nl + 1
        if not raw_line.strip():
            continue
        try:
            obj = json.loads(raw_line)
        except ValueError:
            continue
        if subagent is None and isinstance(obj, dict) and obj.get("type") == "session":
            subagent = _is_subagent_header(obj)
        slim = _slim_record(obj)
        if slim is not None:
            lines_out.append((json.dumps(slim, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        if subagent is True and not whole:
            break
    return consumed, lines_out, subagent, False


def _ensure_mirror_dir():
    d = _mirror_dir()
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(d, 0o700)
    except OSError:
        pass
    return d


def _atomic_write_json(path, obj):
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        if WIN:
            osapi.replace_retry(tmp, path)
        else:
            os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _pick_session_file(sdir):
    """从编号目录里选版本最大的 session.v<N>.jsonl[.zstd]。"""
    best = None  # (version, is_zstd, mtime_ns, Path)
    try:
        for entry in os.scandir(sdir):
            if not entry.is_file():
                continue
            m = SESS_FILE_RE.match(entry.name)
            if not m:
                continue
            ver = int(m.group(1))
            is_zstd = 1 if m.group(2) else 0
            try:
                mt = entry.stat().st_mtime_ns
            except OSError:
                continue
            cand = (ver, is_zstd, mt, Path(entry.path))
            if best is None or cand[:3] > best[:3]:
                best = cand
    except OSError:
        return None
    return best[3] if best else None


def _discover_sources():
    """扫描 $DSH_HOME/sessions/--*--/<编号>/，返回 {sid: (real_id, dir_path, file_path)}。"""
    base = _sessions_dir()
    if not base.is_dir():
        return {}
    found = {}
    try:
        for proj_entry in os.scandir(base):
            if not proj_entry.is_dir():
                continue
            try:
                for sess_entry in os.scandir(proj_entry.path):
                    if not sess_entry.is_dir():
                        continue
                    m = DIR_RE.match(sess_entry.name)
                    if not m:
                        continue
                    sid = m.group(1).lower()
                    fp = _pick_session_file(sess_entry.path)
                    if fp is None:
                        continue
                    # 同一 sid 罕见重复时取修改时间更新的
                    if sid in found:
                        try:
                            if fp.stat().st_mtime_ns <= found[sid][2].stat().st_mtime_ns:
                                continue
                        except OSError:
                            continue
                    found[sid] = (sess_entry.name, Path(sess_entry.path), fp)
            except OSError:
                continue
    except OSError:
        return {}
    return found


def _sync_one(sid, real_id_str, src_file, max_out=MAX_FRAME_OUT):
    """同步单个对话的明文镜像。返回镜像 Path，子 Agent 或失败返回 None。"""
    is_zstd = src_file.name.endswith(".zstd")
    lib = _load_zstd() if is_zstd else None
    if is_zstd and lib is None:
        return None

    with _sid_lock(sid):
        try:
            st = src_file.stat()
        except OSError:
            return None
        key = (str(src_file), st.st_ino, st.st_size, st.st_mtime_ns, MIRROR_VERSION)
        mdir = _mirror_dir()
        mirror_p = mdir / f"{sid}.jsonl"
        state_p = mdir / f"{sid}.json"

        cached = _stat_cache.get(sid)
        if cached and cached[:5] == key:
            if cached[5]:
                return None
            if mirror_p.is_file():
                return mirror_p

        state = None
        if state_p.is_file():
            try:
                raw = json.loads(state_p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    state = raw
            except (OSError, ValueError):
                state = None

        need_rebuild = (
            state is None
            or state.get("src") != str(src_file)
            or state.get("ino") != st.st_ino
            or st.st_size < int(state.get("off") or 0)
            or state.get("v") != MIRROR_VERSION
            or (not state.get("subagent") and not mirror_p.is_file())
        )

        if not need_rebuild and state.get("subagent"):
            _stat_cache[sid] = (*key, True)
            return None

        if not need_rebuild:
            if state.get("broken") and st.st_size == int(state.get("size") or -1):
                _stat_cache[sid] = (*key, False)
                return mirror_p if mirror_p.is_file() and mirror_p.stat().st_size > 0 else None
            out_expected = int(state.get("out") or 0)
            try:
                cur_out = mirror_p.stat().st_size
            except OSError:
                need_rebuild = True
            else:
                if cur_out > out_expected:
                    # 崩溃恢复：截回上次已提交的镜像长度，防重复行
                    try:
                        with open(mirror_p, "r+b") as mf:
                            mf.truncate(out_expected)
                    except OSError:
                        need_rebuild = True
                elif cur_out < out_expected:
                    need_rebuild = True

        try:
            _ensure_mirror_dir()
            if need_rebuild:
                off = 0
                out_len = 0
                subagent = False
                broken = False
                with open(src_file, "rb") as sf:
                    chunk = sf.read()
                if is_zstd:
                    consumed, lines_out, fsub, broken = _process_zstd_chunk(lib, chunk, max_out=max_out)
                else:
                    consumed, lines_out, fsub, broken = _process_plain_chunk(chunk)
                subagent = bool(fsub)
                off = consumed
                if subagent:
                    try:
                        mirror_p.unlink()
                    except FileNotFoundError:
                        pass
                    _atomic_write_json(state_p, {
                        "src": str(src_file), "ino": st.st_ino, "off": off, "out": 0,
                        "v": MIRROR_VERSION, "size": st.st_size, "realId": real_id_str,
                        "subagent": True, "broken": False, "parent": _parent_in(lines_out),
                    })
                    _parents[sid] = _parent_in(lines_out)
                    _stat_cache[sid] = (*key, True)
                    return None
                tmp_m = mdir / f".{sid}.{os.getpid()}.{threading.get_ident()}.jsonl.tmp"
                fd = os.open(tmp_m, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
                try:
                    with os.fdopen(fd, "wb") as mf:
                        for ln in lines_out:
                            mf.write(ln)
                        mf.flush()
                        out_len = mf.tell()
                    if WIN:
                        osapi.replace_retry(tmp_m, mirror_p)
                    else:
                        os.replace(tmp_m, mirror_p)
                except BaseException:
                    try:
                        tmp_m.unlink()
                    except OSError:
                        pass
                    raise
                _atomic_write_json(state_p, {
                    "src": str(src_file), "ino": st.st_ino, "off": off, "out": out_len,
                    "v": MIRROR_VERSION, "size": st.st_size, "realId": real_id_str,
                    "subagent": False, "broken": broken,
                })
                _stat_cache[sid] = (*key, False)
                return mirror_p if (out_len > 0 or not broken) else None
            else:
                off = int(state.get("off") or 0)
                out_len = int(state.get("out") or 0)
                if st.st_size == off:
                    _stat_cache[sid] = (*key, False)
                    return mirror_p
                with open(src_file, "rb") as sf:
                    sf.seek(off)
                    chunk = sf.read()
                if is_zstd:
                    consumed, lines_out, fsub, broken = _process_zstd_chunk(lib, chunk, max_out=max_out)
                else:
                    consumed, lines_out, fsub, broken = _process_plain_chunk(chunk)
                new_off = off + consumed
                if lines_out:
                    with open(mirror_p, "ab") as mf:
                        for ln in lines_out:
                            mf.write(ln)
                        mf.flush()
                        out_len = mf.tell()
                _atomic_write_json(state_p, {
                    "src": str(src_file), "ino": st.st_ino, "off": new_off, "out": out_len,
                    "v": MIRROR_VERSION, "size": st.st_size, "realId": real_id_str,
                    "subagent": False, "broken": broken,
                })
                _stat_cache[sid] = (*key, False)
                return mirror_p
        except OSError:
            return mirror_p if mirror_p.is_file() else None


def _parent_in(lines):
    """子 Agent 开头那一条里写着是谁派的。"""
    for ln in lines[:20]:
        d = json.loads(ln)
        if d.get("type") == "session":
            m = UUID_RE.search(str(d.get("parentSession") or d.get("parentSessionId") or ""))
            return m[0].lower() if m else ""
    return ""


def subagent_counts_cached():
    """{父对话: [它自己派出的子 Agent 编号]}，从镜像状态里读，不碰原文件。"""
    out = {}
    for sid, hit in list(_stat_cache.items()):
        if not hit[5]:
            continue
        if sid not in _parents:
            try:
                _parents[sid] = str(json.loads((_mirror_dir() / f"{sid}.json").read_text(encoding="utf-8")).get("parent") or "")
            except (OSError, ValueError, AttributeError):
                continue
        if _parents[sid] and _parents[sid] != sid:
            out.setdefault(_parents[sid], []).append(sid)
    return out


def subagent_path(sid):
    """子 Agent 的完整内容，要看的时候才解开；不是子 Agent 返回 None。"""
    hit = _source_map.get(sid)
    if not hit or not (_stat_cache.get(sid) or (None,) * 6)[5]:
        return None
    out = _mirror_dir() / f"{sid}.sub.jsonl"
    with _sid_lock(sid):
        try:
            st = hit[2].stat()
            if out.is_file() and out.stat().st_mtime_ns == st.st_mtime_ns:
                return out
            data, zst = hit[2].read_bytes(), hit[2].name.endswith(".zstd")
            lib = _load_zstd() if zst else None
            if zst and lib is None:
                return None
            lines = (_process_zstd_chunk(lib, data, whole=True) if zst else _process_plain_chunk(data, whole=True))[1]
            tmp = out.with_suffix(".tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.writelines(lines)
            os.utime(tmp, ns=(st.st_atime_ns, st.st_mtime_ns))
            osapi.replace_retry(tmp, out) if WIN else os.replace(tmp, out)
            return out
        except OSError:
            return None


def _cleanup_orphans(alive_sids):
    """源对话没了，镜像和状态一起删。"""
    mdir = _mirror_dir()
    if not mdir.is_dir():
        return
    try:
        for entry in os.scandir(mdir):
            if not entry.is_file():
                continue
            name = entry.name
            if name.endswith(".sub.jsonl"):
                stem = name[:-10]
            elif name.endswith(".jsonl"):
                stem = name[:-6]
            elif name.endswith(".json") and name != "models.json":
                stem = name[:-5]
            else:
                continue
            if UUID_RE.fullmatch(stem) and stem.lower() not in alive_sids:
                with _sid_lock(stem.lower()):
                    try:
                        os.unlink(entry.path)
                    except OSError:
                        pass
                    _stat_cache.pop(stem.lower(), None)
    except OSError:
        pass


def remove_mirror(sid):
    """删除单个对话的镜像与状态文件。"""
    sid = (sid or "").lower()
    if not UUID_RE.fullmatch(sid):
        return
    mdir = _mirror_dir()
    with _sid_lock(sid):
        for suf in (".jsonl", ".json"):
            try:
                (mdir / f"{sid}{suf}").unlink()
            except OSError:
                pass
        _stat_cache.pop(sid, None)
        _source_map.pop(sid, None)


def session_files():
    """先同步镜像，再返回 [(uuid, 镜像 Path)]。缺少 zstd 库时返回 []。"""
    if not zstd_available():
        return []
    sources = _discover_sources()
    _source_map.clear()
    _source_map.update(sources)
    _cleanup_orphans(set(sources))
    out = []
    for sid, (rid, _, fp) in sources.items():
        mp = _sync_one(sid, rid, fp)
        if mp is not None and mp.is_file():
            out.append((sid, mp))
    return out


def source_dirs():
    """返回 [(uuid, 真实编号目录 Path)]，供占用空间统计。"""
    sources = _discover_sources()
    return [(sid, dpath) for sid, (_, dpath, _) in sources.items()]


def sync_sid(sid):
    """单独同步某个对话的镜像，返回镜像 Path 或 None。"""
    if not isinstance(sid, str) or not UUID_RE.fullmatch(sid):
        return None
    sid = sid.lower()
    hit = _source_map.get(sid)
    if not hit or not hit[2].is_file():
        sources = _discover_sources()
        _source_map.update(sources)
        hit = sources.get(sid)
    if not hit:
        return None
    return _sync_one(sid, hit[0], hit[2])


def path_of(sid):
    """查找 sid 对应的明文镜像文件；没有返回 None。"""
    if not isinstance(sid, str) or not UUID_RE.fullmatch(sid):
        return None
    sid = sid.lower()
    mp = sync_sid(sid)
    if mp and mp.is_file():
        return mp
    cand = _mirror_dir() / f"{sid}.jsonl"
    return cand if cand.is_file() else subagent_path(sid)


def source_of(sid):
    """查找 sid 对应的真实编号目录（$DSH_HOME/sessions/--...--/<编号>）。"""
    if not isinstance(sid, str) or not UUID_RE.fullmatch(sid):
        return None
    sid = sid.lower()
    hit = _source_map.get(sid)
    if hit and hit[1].is_dir():
        return hit[1]
    sources = _discover_sources()
    _source_map.update(sources)
    hit = sources.get(sid)
    return hit[1] if hit and hit[1].is_dir() else None


def real_id(sid):
    """返回真实编号目录名（裸 UUID 或 session-<UUID>）；找不到时原样返回 sid。"""
    if not isinstance(sid, str) or not sid:
        return ""
    low = sid.lower()
    hit = _source_map.get(low)
    if hit:
        return hit[0]
    src = source_of(low)
    if src:
        return src.name
    st_p = _mirror_dir() / f"{low}.json"
    if st_p.is_file():
        try:
            rid = json.loads(st_p.read_text(encoding="utf-8")).get("realId")
            if isinstance(rid, str) and rid:
                return rid
        except (OSError, ValueError):
            pass
    return low


def is_session_path(path):
    """判断路径是否属于 dsh 镜像目录或真实 sessions 目录。"""
    try:
        if WIN:
            rp = os.path.realpath(path)
            if osapi.win_eq(os.path.dirname(rp), os.path.realpath(_mirror_dir())) and rp.lower().endswith(".jsonl"):
                return True
            return osapi.win_inside(rp, os.path.realpath(_sessions_dir()))
        p = Path(os.path.realpath(path))
        mdir = Path(os.path.realpath(_mirror_dir()))
        if p.parent == mdir and p.suffix == ".jsonl":
            return True
        sdir = Path(os.path.realpath(_sessions_dir()))
        try:
            p.relative_to(sdir)
            return True
        except ValueError:
            return False
    except OSError:
        return False


def is_source_dir_path(path):
    """判断路径是否指向 $DSH_HOME/sessions/<proj>/<real_id> 目录（允许尚未恢复存在）。"""
    try:
        p = Path(path)
        if WIN:
            return osapi.win_eq(os.path.realpath(p.parent.parent), os.path.realpath(_sessions_dir())) and bool(DIR_RE.match(p.name))
        sdir = Path(os.path.realpath(_sessions_dir()))
        pp = Path(os.path.realpath(p.parent.parent))
        return pp == sdir and bool(DIR_RE.match(p.name))
    except OSError:
        return False


def _text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _parse_args(raw):
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def tool_line(name, arguments):
    name = str(name or "")
    if name.startswith("mcp__"):
        label = " · ".join(name.split("__")[1:])
    else:
        label = TOOLS.get(name, name or "工具")
    args = _parse_args(arguments)
    detail = ""
    if isinstance(args, dict):
        detail = next(
            (str(args[k]) for k in ("file_path", "path", "command", "pattern", "query", "url", "skill", "description", "title", "goal")
             if isinstance(args.get(k), str) and args[k]),
            "",
        )
    return label, detail.replace(str(HOME), "~")[:300]


def feed(s, d):
    """累积列表摘要，字段与 Claude/pi 的摘要一致。"""
    if not isinstance(d, dict):
        return
    kind = d.get("type")
    if kind == "session":
        ts = _ms_to_iso(d.get("createdAt"))
        if ts:
            s["start"] = s["start"] or ts
            s["ts"] = max(s["ts"], ts)
        cwd = d.get("cwd")
        if isinstance(cwd, str) and cwd and cwd not in s["cwds"]:
            s["cwds"].append(cwd)
        return
    ts = _ms_to_iso(d.get("time"))
    if ts:
        s["start"] = s["start"] or ts
        s["ts"] = max(s["ts"], ts)
    data = d.get("data")
    if not isinstance(data, dict):
        return
    if kind == "session/title":
        title = data.get("title")
        if isinstance(title, str) and title.strip():
            s["title"] = title.strip()
    elif kind == "request/context":
        mod = data.get("model")
        if isinstance(mod, str) and mod.strip():
            s["model"] = mod.strip()
        cw = data.get("contextWindow")
        if isinstance(cw, (int, float)) and cw > 0:
            s["max"] = int(cw)
    elif kind == "user/message":
        src = data.get("source")
        if not isinstance(src, dict) or src.get("kind") != "user":
            return
        content = data.get("content")
        has_img = isinstance(content, list) and any(isinstance(b, dict) and b.get("type") == "image" for b in content)
        t = _text_of(content).strip() or ("[图]" if has_img else "")
        if t:
            s["turns"] += 1
            s["first"] = s["first"] or t[:600]
            s["prompt"] = t[:600]
            s["search"] = (s["search"] + "\n" + t[:2000].lower())[-40000:]
            docs.note(s, t)
    elif kind == "assistant/message":
        msg = data.get("message")
        if isinstance(msg, dict):
            src = msg.get("source")
            if isinstance(src, dict) and src.get("model"):
                s["model"] = str(src["model"])
            t = _text_of(msg.get("content")).strip()
            if t:
                s["reply"] = t[:3000]
        u = data.get("usage")
        if isinstance(u, dict):
            n = sum(int(u.get(k) or 0) for k in ("inputTokens", "cacheReadTokens", "cacheWriteTokens", "outputTokens"))
            if n <= 0:
                n = int(u.get("totalTokens") or 0)
            if n > 0:
                s["ctx"] = n


def _find_attachment(blk):
    """尝试从 $DSH_HOME/attachments 找到图片文件或内嵌 base64；返回 (mime, bytes) 或 None。"""
    if not isinstance(blk, dict):
        return None
    # 1. 内嵌 base64
    raw_b64 = blk.get("data")
    mime = blk.get("mimeType") or blk.get("mediaType") or ""
    if isinstance(raw_b64, str) and raw_b64 and mime in IMAGE_TYPES:
        try:
            return mime, base64.b64decode(raw_b64)
        except ValueError:
            pass
    # 2. $DSH_HOME/attachments 下的文件
    att_root = _root() / "attachments"
    if not att_root.is_dir():
        return None
    att_real = Path(os.path.realpath(att_root))
    cands = []
    for k in ("attachmentId", "id", "fileName", "filename", "path", "file", "uri"):
        v = blk.get(k)
        if isinstance(v, str) and v.strip():
            cands.append(v.strip())
    for cand in cands:
        p = Path(cand)
        search_paths = []
        if p.is_absolute():
            search_paths.append(p)
        else:
            search_paths.append(att_root / cand)
            if "/" not in cand and "\\" not in cand:
                for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ""):
                    search_paths.append(att_root / f"{cand}{ext}")
        for sp in search_paths:
            try:
                real = Path(os.path.realpath(sp))
                real.relative_to(att_real)
                if real.is_file():
                    m = mime if mime in IMAGE_TYPES else EXT_MIME.get(real.suffix.lower(), "")
                    if m in IMAGE_TYPES:
                        return m, real.read_bytes()
            except (OSError, ValueError):
                continue
    return None


class DshChat:
    """增量读取 dsh 明文镜像 JSONL，消息结构与 PiChat 完全一致。"""

    def __init__(self, path, ino=None):
        self.path, self.ino, self.offset, self.rev = str(path), ino, 0, 0
        self.epoch = secrets.token_hex(6)
        self.blocks = []
        self.open, self.out, self.last = {}, {}, ""
        self._turn_in = self._turn_out = self._turn_cache = 0
        self._last_text_idx = None
        self._seq_counter = 0

    def _add(self, **b):
        self.rev += 1
        self.blocks.append(dict(b, i=len(self.blocks), rev=self.rev))

    def _step(self, kind, text, detail, ts):
        if not self.blocks or self.blocks[-1]["k"] != "steps":
            self._add(k="steps", items=[], start=self.last or ts, end=ts)
        b = self.blocks[-1]
        b["items"].append([kind, text, detail])
        if ts and ts > (b.get("end") or ""):
            b["end"] = ts
        self.rev += 1
        b["rev"] = self.rev

    def _reset_turn(self):
        self.open.clear()
        self.out.clear()
        self._turn_in = self._turn_out = self._turn_cache = 0
        self._last_text_idx = None

    def _sync_usage(self):
        if self._last_text_idx is None:
            return
        if self._turn_in + self._turn_out + self._turn_cache <= 0:
            return
        u = {"in": self._turn_in, "out": self._turn_out, "cache": self._turn_cache}
        b = self.blocks[self._last_text_idx]
        if b.get("usage") != u:
            b["usage"] = u
            self.rev += 1
            b["rev"] = self.rev

    def update(self):
        with open(self.path, "rb") as f:
            f.seek(self.offset)
            for line in f:
                if not line.endswith(b"\n"):
                    break
                at = self.offset
                self.offset += len(line)
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(d, dict):
                    continue
                self._take(d, at)

    def _take(self, d, at):
        kind = d.get("type")
        if kind == "session":
            ts = _ms_to_iso(d.get("createdAt"))
            if ts:
                self.last = ts
            return
        ts = _ms_to_iso(d.get("time"))
        data = d.get("data")
        if not isinstance(data, dict):
            if ts:
                self.last = ts
            return
        seq = d.get("seq")

        if kind == "user/message":
            src = data.get("source")
            if not isinstance(src, dict) or src.get("kind") != "user":
                return
            self._reset_turn()
            content = data.get("content")
            text_parts = []
            images = []
            img_idx = 0
            if isinstance(content, str):
                if content.strip():
                    text_parts.append(content.strip())
            elif isinstance(content, list):
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "text":
                        tx = str(b.get("text") or "").strip()
                        if tx:
                            text_parts.append(tx)
                    elif bt == "image":
                        if _find_attachment(b) is not None:
                            images.append([at, img_idx])
                        else:
                            text_parts.append("[图片]")
                        img_idx += 1
            text = "\n".join(text_parts).strip()
            if text or images:
                self._seq_counter += 1
                anchor = f"seq-{seq}" if seq is not None else f"u-{self._seq_counter}"
                self._add(k="user", text=text, images=images, ts=ts, at=anchor)

        elif kind == "assistant/message":
            msg = data.get("message")
            if not isinstance(msg, dict):
                return
            content = msg.get("content")
            u = data.get("usage")
            if isinstance(u, dict):
                in_tok = max(0, int(u.get("inputTokens") or 0)) + max(0, int(u.get("cacheWriteTokens") or 0))
                out_tok = max(0, int(u.get("outputTokens") or 0))
                cache_tok = max(0, int(u.get("cacheReadTokens") or 0))
                self._turn_in += in_tok
                self._turn_out += out_tok
                self._turn_cache += cache_tok
                if out_tok > 0:
                    self.out[seq if seq is not None else at] = out_tok
            has_tool_call = isinstance(content, list) and any(
                isinstance(b, dict) and b.get("type") == "tool-call" for b in content
            )
            if isinstance(content, list):
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "reasoning":
                        th = re.sub(r"\s+", " ", str(b.get("text") or "")).strip()[:600]
                        if th:
                            self._step("think", th, "", ts)
                    elif bt == "text":
                        tx = str(b.get("text") or "")
                        if tx.strip():
                            if has_tool_call:
                                self._step("text", tx, "", ts)
                            else:
                                if self._last_text_idx is not None:
                                    prev = self.blocks[self._last_text_idx]
                                    if "usage" in prev:
                                        prev.pop("usage", None)
                                        self.rev += 1
                                        prev["rev"] = self.rev
                                self._add(k="text", text=tx, ts=ts)
                                self._last_text_idx = len(self.blocks) - 1
                    elif bt == "tool-call":
                        cid = str(b.get("id") or "")
                        label, detail = tool_line(b.get("name"), b.get("arguments"))
                        self._step("tool", label, detail, ts)
                        if cid:
                            self.open[cid] = [label, detail, ts]
            elif isinstance(content, str) and content.strip():
                if self._last_text_idx is not None:
                    prev = self.blocks[self._last_text_idx]
                    if "usage" in prev:
                        prev.pop("usage", None)
                        self.rev += 1
                        prev["rev"] = self.rev
                self._add(k="text", text=content, ts=ts)
                self._last_text_idx = len(self.blocks) - 1
            self._sync_usage()

        elif kind == "tool/result":
            msg = data.get("message") or {}
            cid = str(msg.get("toolCallId") or "")
            if cid:
                self.open.pop(cid, None)
            if self.blocks and self.blocks[-1]["k"] == "steps" and ts and ts > (self.blocks[-1].get("end") or ""):
                self.blocks[-1]["end"] = ts
                self.rev += 1
                self.blocks[-1]["rev"] = self.rev

        elif kind == "turn/end":
            self.open.clear()
            reason = data.get("reason")
            rkind = reason.get("kind") if isinstance(reason, dict) else str(reason or "")
            if rkind == "aborted":
                self._add(k="note", text="你中断了这次执行")
            elif rkind == "error":
                err = (reason.get("message") or reason.get("error") or "请求失败") if isinstance(reason, dict) else "请求失败"
                self._add(k="note", text="没有成功：" + str(err)[:200])

        if ts:
            self.last = ts

    def doing(self):
        tools = list(self.open.values())
        return {"tool": tools[-1] if tools else None, "tools": len(tools), "out": sum(self.out.values()), "last": self.last}


def image(sid, at, n, path=None):
    """按镜像偏移读取用户消息里的第 n 张图片（若从 attachments 找到则返回，否则抛 ValueError）。"""
    p = Path(path) if path else path_of(sid)
    if not p or not p.is_file():
        raise ValueError("找不到图片")
    with open(p, "rb") as f:
        f.seek(at)
        d = json.loads(f.readline())
    content = (d.get("data") or {}).get("content") or []
    imgs = [b for b in content if isinstance(b, dict) and b.get("type") == "image"]
    found = _find_attachment(imgs[n])
    if found is None:
        raise ValueError("找不到图片附件")
    return found


def status(sid):
    """根据镜像末尾事件判断：未决 approval/asked -> waiting；turn/start 在最后 turn/end 之后 -> busy；否则 idle。"""
    p = path_of(sid)
    if not p or not p.is_file():
        return "busy"
    try:
        size = p.stat().st_size
    except OSError:
        return "busy"
    if size == 0:
        return "busy"

    for want in (262144, 4_194_304, size):
        try:
            with open(p, "rb") as f:
                start = max(0, size - want)
                f.seek(start)
                chunk = f.read()
        except OSError:
            return "idle"
        if not chunk.endswith(b"\n"):
            cut = chunk.rfind(b"\n")
            chunk = chunk[:cut + 1] if cut >= 0 else b""
        lines = chunk.splitlines()
        if start > 0 and lines:
            lines = lines[1:]

        in_turn = None
        pending_approvals = set()
        saw_turn = False
        for line in lines:
            if not line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            kind = d.get("type")
            data = d.get("data") if isinstance(d.get("data"), dict) else {}
            if kind == "turn/start":
                in_turn = True
                saw_turn = True
                pending_approvals.clear()
            elif kind == "turn/end":
                in_turn = False
                saw_turn = True
                pending_approvals.clear()
            elif kind == "approval/asked":
                aid = data.get("id")
                if aid:
                    pending_approvals.add(str(aid))
            elif kind == "approval/decided":
                aid = data.get("id")
                if aid:
                    pending_approvals.discard(str(aid))
        if pending_approvals and in_turn is not False:
            return "waiting"
        if saw_turn:
            return "busy" if in_turn else "idle"
        if start == 0:
            break
    return "idle"


def _load_models():
    mf = _models_file()
    st = (mf.stat().st_mtime_ns, mf.stat().st_size) if mf.is_file() else None
    stamp = (str(mf), st)
    if _models_cache["stamp"] == stamp:
        return _models_cache
    models_out = []
    default_val = ""
    windows = {}
    names = {}
    efforts = []
    if st is not None:
        try:
            parsed = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            parsed = {}
        if isinstance(parsed, dict):
            default_val = str(parsed.get("default") or "")
            for m in parsed.get("models") or ():
                if isinstance(m, dict) and m.get("id"):
                    mid = str(m["id"])
                    mname = str(m.get("name") or mid)
                    entry = {"id": mid, "name": mname}
                    if m.get("group"):
                        entry["group"] = str(m["group"])
                    models_out.append(entry)
                    names[mid] = mname
                    short = _short_model_id(mid)
                    if short:
                        names.setdefault(short, mname)
                    cw = int(m.get("contextWindow") or 0)
                    if cw > 0:
                        windows[mid] = cw
                        if short:
                            windows.setdefault(short, cw)
            for ef in parsed.get("efforts") or ():
                if isinstance(ef, dict) and ef.get("id"):
                    efforts.append({"id": str(ef["id"]), "name": str(ef.get("name") or ef["id"])})
    if not models_out:
        models_out = [dict(m) for m in DEFAULT_MODELS]
        for m in models_out:
            names[m["id"]] = m["name"]
            short = _short_model_id(m["id"])
            if short:
                names.setdefault(short, m["name"])
    _models_cache.update(stamp=stamp, models=models_out, default=default_val, windows=windows, names=names, efforts=efforts)
    return _models_cache


def _short_model_id(val):
    if not isinstance(val, str):
        return ""
    if val.startswith("["):
        try:
            arr = json.loads(val)
            if isinstance(arr, list) and len(arr) >= 2:
                return str(arr[1])
        except ValueError:
            pass
    return val


def models():
    return [dict(m) for m in _load_models()["models"]]


def efforts():
    """DeepSeek Harness 自己报的等级；还没在这里开过对话时是空的。"""
    return [dict(e) for e in _load_models()["efforts"]]


def default_model():
    return _load_models()["default"]


def context_window(model_spec, recorded_max=0):
    if isinstance(recorded_max, (int, float)) and recorded_max > 0:
        return int(recorded_max)
    if not model_spec:
        return 0
    w = _load_models()["windows"]
    if model_spec in w:
        return w[model_spec]
    short = _short_model_id(model_spec)
    return w.get(short, 0)


def args(sid, skip, text="", model="", new=False, effort="", look=False):
    """返回用 python3 -I 启动 dshcli.py 的参数列表。"""
    cmd = [sys.executable, "-X", "utf8", "-I", str(HERE / "dshcli.py")] if WIN else [sys.executable, "-I", str(HERE / "dshcli.py")]
    if look:
        cmd.append("--read-only")
        skip = False
    if sid and not new:
        cmd += ["--resume", real_id(sid)]
    if model:
        cmd += ["--model", model]
    if effort:
        cmd += ["--effort", effort]
    if skip:
        cmd.append("--skip")
    if text:
        cmd += ["--", text]
    return cmd


_libc = None


def _pid_argv_macos(pid):
    """通过 macOS sysctl(KERN_PROCARGS2) 读取进程 argv（只读前 argc 个参数，绝不读环境变量）。"""
    global _libc
    try:
        if _libc is None:
            lib = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
            lib.sysctl.argtypes = [
                ctypes.POINTER(ctypes.c_int), ctypes.c_uint,
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_size_t),
                ctypes.c_void_p, ctypes.c_size_t,
            ]
            lib.sysctl.restype = ctypes.c_int
            _libc = lib
        mib = (ctypes.c_int * 3)(1, 49, int(pid))  # CTL_KERN=1, KERN_PROCARGS2=49
        size = ctypes.c_size_t(0)
        if _libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or size.value < 8:
            return None
        buf = ctypes.create_string_buffer(size.value)
        if _libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
            return None
        raw = buf.raw[:size.value]
        argc = struct.unpack_from("i", raw, 0)[0]
        if argc <= 0 or argc > 1024:
            return []
        pos = 4
        nul = raw.find(b"\x00", pos)
        if nul < 0:
            return []
        pos = nul
        while pos < len(raw) and raw[pos] == 0:
            pos += 1
        argv = []
        for _ in range(argc):
            if pos >= len(raw):
                break
            end = raw.find(b"\x00", pos)
            if end < 0:
                end = len(raw)
            argv.append(raw[pos:end].decode("utf-8", "replace"))
            pos = end + 1
        return argv
    except (OSError, ValueError, struct.error):
        return None


def _pid_is_dshcli(pid):
    if WIN:
        try:
            p = int(pid)
        except (TypeError, ValueError):
            return False
        if not osapi.alive(p):
            return False
        for info in osapi.procs():
            if info["pid"] == p:
                return "dshcli.py" in (info.get("cmdline") or "")
        return False
    try:
        os.kill(int(pid), 0)
    except OSError:
        return False
    argv = _pid_argv_macos(pid)
    if argv is not None:
        return any("dshcli.py" in a for a in argv)
    try:
        r = subprocess.run(["ps", "-ww", "-o", "command=", "-p", str(int(pid))], capture_output=True, text=True, timeout=5)
        cmd = (r.stdout or "").strip()
        return "dshcli.py" in cmd
    except (OSError, subprocess.TimeoutExpired):
        return False


def run_info(pid):
    """读取单个 dshcli 进程的登记文件（供 term.Term.other() 使用），核对进程存活且确为 dshcli。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return None
    p = _run_dir() / f"{pid}.json"
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict) or int(d.get("pid") or 0) != pid:
            return None
    except (OSError, ValueError, TypeError):
        return None
    if not _pid_is_dshcli(pid):
        return None
    return d


def is_locked(sid):
    """检查 session.lock 是否正被其他进程占用（防止硬接 dsh web/桌面版打开的对话）。"""
    src = source_of(sid)
    if not src:
        return False
    lock_p = src / "session.lock"
    if not lock_p.exists():
        return False
    if WIN:
        try:
            return bool(osapi.holders([str(lock_p)], strict=True).get(str(lock_p)))
        except OSError:
            return True
    try:
        r = subprocess.run(["/usr/sbin/lsof", "-w", "-F", "p", "--", str(lock_p)],
                           capture_output=True, text=True, timeout=5)
        pids = [line[1:] for line in (r.stdout or "").splitlines() if line.startswith("p") and line[1:].isdigit()]
        if pids:
            return True
        if r.returncode == 0 or (r.returncode == 1 and not (r.stderr or "").strip()):
            return False
    except (OSError, subprocess.TimeoutExpired):
        pass
    # lsof 不可用时退回尝试非阻塞 flock
    try:
        fd = os.open(str(lock_p), os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fd, fcntl.LOCK_UN)
            return False
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
    except OSError:
        return False


def _check_proc(r, allow_empty=True):
    rc = r.returncode if isinstance(r.returncode, int) else 0
    err = r.stderr.strip() if isinstance(r.stderr, str) else ""
    if rc == 0 or (allow_empty and rc == 1 and not err):
        return
    raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")


def running(strict=False):
    """查找外部终端里运行的 dshcli（读登记文件并核对 pid），以及一次性的 dsh headless 任务。"""
    result = {}
    term_mod = sys.modules.get("term")
    web_pids = {int(t.proc.pid) for t in term_mod.alive() if getattr(t, "proc", None)} if term_mod and hasattr(term_mod, "alive") else set()

    rdir = _run_dir()
    found = {}
    if rdir.is_dir():
        try:
            for p in rdir.glob("*.json"):
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                    pid = int(d.get("pid") or 0)
                    sid = str(d.get("sessionId") or "").lower()
                    if pid > 0 and pid not in web_pids and UUID_RE.fullmatch(sid):
                        found[pid] = d
                except (OSError, ValueError, TypeError):
                    continue
        except OSError:
            if strict:
                raise RuntimeError("暂时确认不了它是不是还在运行，稍后再试")

    if WIN:
        try:
            plist = osapi.procs()
            pmap = {x["pid"]: x for x in plist}
            for pid, d in found.items():
                info = pmap.get(pid)
                if info and "dshcli.py" in (info.get("cmdline") or ""):
                    sid = str(d["sessionId"]).lower()
                    st = str(d.get("status") or "idle")
                    if st == "starting":
                        st = "busy"
                    result[sid] = {
                        "tty": "??", "status": st, "name": "", "pid": pid,
                        "since": int((d.get("at") or 0) * 1000) if d.get("at") else 0,
                    }
            if _root().exists():
                headless = {}
                for info in plist:
                    pid = info["pid"]
                    if pid in web_pids or pid in found:
                        continue
                    cmd = info.get("cmdline") or ""
                    if re.search(r'(?:^|[\s"])(?:\S*[\\/])?dsh(?:\.exe|\.cmd)?(?:"|\s)+(?:\s*--?\S+)*\s*(?:headless|--profile(?:=|\s+)headless)(?:\s|$)', cmd, re.I):
                        headless[pid] = info.get("start") or 0.0
                if headless:
                    by_cwd = {}
                    for pid in headless:
                        c = osapi.cwd(pid)
                        if c:
                            key = (osapi.win_norm(os.path.realpath(c)) or c).casefold()
                            by_cwd.setdefault(key, []).append(pid)
                    unique = {c: ps[0] for c, ps in by_cwd.items() if len(ps) == 1}
                    if unique:
                        by_dir_files = {}
                        for sid, mp in session_files():
                            if sid in result:
                                continue
                            hc = _header_cwd(mp)
                            if not hc:
                                continue
                            rc = (osapi.win_norm(os.path.realpath(hc)) or hc).casefold()
                            if rc in unique:
                                try:
                                    by_dir_files.setdefault(rc, []).append((mp.stat().st_mtime, sid))
                                except OSError:
                                    continue
                        for rc, pid in unique.items():
                            start_ts = headless[pid]
                            cands = [(mt, sid) for mt, sid in by_dir_files.get(rc, ()) if start_ts <= 0 or mt >= start_ts - 2]
                            if cands:
                                _, sid = max(cands)
                                result[sid] = {"tty": "??", "status": "busy", "name": "", "pid": pid, "since": int(start_ts * 1000)}
        except (OSError, RuntimeError):
            if strict:
                raise
        return result

    if found:
        try:
            pr = subprocess.run(
                ["ps", "-ww", "-o", "pid=,tty=,command=", "-p", ",".join(map(str, found))],
                capture_output=True, text=True, timeout=10,
            )
            if strict:
                _check_proc(pr, allow_empty=True)
            for line in (pr.stdout or "").splitlines():
                parts = line.split(None, 2)
                if len(parts) < 3:
                    continue
                try:
                    pid = int(parts[0])
                except ValueError:
                    continue
                if pid in found and "dshcli.py" in parts[2]:
                    d = found[pid]
                    sid = str(d["sessionId"]).lower()
                    st = str(d.get("status") or "idle")
                    if st == "starting":
                        st = "busy"
                    result[sid] = {
                        "tty": parts[1],
                        "status": st,
                        "name": "",
                        "pid": pid,
                        "since": int((d.get("at") or 0) * 1000) if d.get("at") else 0,
                    }
        except (OSError, subprocess.TimeoutExpired, RuntimeError):
            if strict:
                raise
            return result

    # 额外检查一次性的 dsh headless / dsh --profile headless（供子任务识别）
    if _root().exists():
        try:
            pr = subprocess.run(["ps", "-ww", "-axo", "pid=,tty=,etime=,command="], capture_output=True, text=True, errors="replace", timeout=10)
            if strict:
                _check_proc(pr, allow_empty=False)
            headless = {}
            now = time.time()
            for line in (pr.stdout or "").splitlines():
                parts = line.split(None, 3)
                if len(parts) < 4:
                    continue
                pid_s, tty_s, etime_s, cmd = parts
                if not pid_s.isdigit() or int(pid_s) in web_pids or int(pid_s) in found:
                    continue
                if re.search(r"(?:^|\s)(?:\S*/)?dsh(?:\s+--?\S+)*\s+(?:headless|--profile(?:=|\s+)headless)(?:\s|$)", cmd):
                    try:
                        start_ts = now - _parse_etime(etime_s)
                    except ValueError:
                        continue
                    headless[pid_s] = (tty_s, start_ts)
            if headless:
                lr = subprocess.run(
                    ["/usr/sbin/lsof", "-w", "-a", "-d", "cwd", "-Fpn", "-p", ",".join(headless)],
                    capture_output=True, text=True, timeout=10,
                )
                if strict:
                    _check_proc(lr, allow_empty=True)
                cwds = {}
                cur_p = ""
                for line in (lr.stdout or "").splitlines():
                    if line[:1] == "p":
                        cur_p = line[1:]
                    elif line[:1] == "n" and cur_p:
                        cwds[cur_p] = os.path.realpath(line[1:])
                by_cwd = {}
                for p_s, cwd_s in cwds.items():
                    by_cwd.setdefault(cwd_s, []).append(p_s)
                unique = {c: ps[0] for c, ps in by_cwd.items() if len(ps) == 1}
                if unique:
                    by_dir_files = {}
                    for sid, mp in session_files():
                        if sid in result:
                            continue
                        hc = _header_cwd(mp)
                        if not hc:
                            continue
                        rc = os.path.realpath(hc)
                        if rc in unique:
                            try:
                                mt = mp.stat().st_mtime
                            except OSError:
                                continue
                            by_dir_files.setdefault(rc, []).append((mt, sid))
                    for rc, p_s in unique.items():
                        tty_s, start_ts = headless[p_s]
                        cands = [(mt, sid) for mt, sid in by_dir_files.get(rc, ()) if mt >= start_ts - 2]
                        if cands:
                            _, sid = max(cands)
                            result[sid] = {"tty": tty_s, "status": "busy", "name": "", "pid": int(p_s), "since": int(start_ts * 1000)}
        except (OSError, subprocess.TimeoutExpired, RuntimeError):
            if strict:
                raise
    return result


def _parse_etime(s):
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
