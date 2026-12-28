"""对话未读完成次数记录 + 轻量后台巡检。仅用标准库。"""
import json, os, re, sys, tempfile, threading, time
from pathlib import Path

import osapi

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
FILE = HERE / "unread.json"
MAX_ENTRIES = 500
TTL = 30 * 86400
MAX_SEEN_IDS = 500
LISTING_SKIP_SEC = 3.5
UUID = re.compile(r"[0-9a-f-]{36}")

_lock = threading.RLock()
_booted = False
_prev = {}  # sid -> {"status": str, "web": bool, "source": str, "miss": int}
_last_listing_at = 0.0
_disk_cache = {"key": None, "data": {}}


class Problem(Exception):
    pass


def _valid_id(sid):
    return isinstance(sid, str) and bool(UUID.fullmatch(sid))


def _sanitize(raw):
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in raw.items():
        if not _valid_id(k) or not isinstance(v, dict):
            continue
        n = v.get("n")
        at = v.get("at")
        turns = v.get("turns", 0)
        if isinstance(n, bool) or not isinstance(n, int) or n <= 0:
            continue
        if isinstance(at, bool) or not isinstance(at, (int, float)):
            continue
        if isinstance(turns, bool) or not isinstance(turns, int) or turns < 0:
            turns = 0
        out[k] = {"n": n, "at": float(at), "turns": turns}
    return out


def _copy_map(data):
    return {k: dict(v) for k, v in data.items()}


def _read():
    p = Path(FILE)
    try:
        st = os.stat(p)
        key = (str(p), st.st_ino, st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        _disk_cache["key"] = (str(p), None)
        _disk_cache["data"] = {}
        return {}
    except OSError:
        return {}
    if _disk_cache["key"] == key:
        return _copy_map(_disk_cache["data"])
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        data = _sanitize(raw)
    except (OSError, ValueError):
        data = {}
    _disk_cache["key"] = key
    _disk_cache["data"] = _copy_map(data)
    return data


def _prune(data, now=None):
    now = time.time() if now is None else float(now)
    cut = now - TTL
    items = [(k, v) for k, v in data.items() if v["n"] > 0 and v["at"] >= cut]
    if len(items) > MAX_ENTRIES:
        items.sort(key=lambda x: x[1]["at"], reverse=True)
        items = items[:MAX_ENTRIES]
    return {k: dict(v) for k, v in items}


def _write(data):
    p = Path(FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".unread.", dir=str(p.parent))
    try:
        if not WIN:
            os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        if WIN:
            osapi.replace_retry(tmp, p)
        else:
            os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        st = os.stat(p)
        _disk_cache["key"] = (str(p), st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        _disk_cache["key"] = None
    _disk_cache["data"] = _copy_map(data)


def reset():
    """重置内存态（供测试或重启模拟使用）。"""
    global _booted, _last_listing_at
    with _lock:
        _booted = False
        _prev.clear()
        _last_listing_at = 0.0
        _disk_cache["key"] = None
        _disk_cache["data"] = {}


def recently_listed(window=LISTING_SKIP_SEC):
    with _lock:
        return _last_listing_at > 0 and (time.monotonic() - _last_listing_at) < float(window)


def counts(now=None):
    """返回 {sid: n}（仅含未过期且 n > 0 的），不含时间戳，避免破坏 same 判断。"""
    with _lock:
        pruned = _prune(_read(), now)
        return {k: v["n"] for k, v in pruned.items() if v["n"] > 0}


def records(now=None):
    """返回完整记录 {sid: {n, at, turns}}（供检查和测试）。"""
    with _lock:
        return _prune(_read(), now)


def clear(*sids, now=None):
    """清除指定对话的未读记录；只有确实删掉内容时才写盘。"""
    keys = [s for s in sids if _valid_id(s)]
    if not keys:
        return False
    with _lock:
        data = _read()
        hit = False
        for s in keys:
            if s in data:
                del data[s]
                hit = True
        if not hit:
            return False
        _write(_prune(data, now))
        return True


def seen(ids, now=None):
    """校验 POST /api/seen 的 ids 列表（最多 500 个，UUID 格式）并清除未读。"""
    if not isinstance(ids, list) or len(ids) > MAX_SEEN_IDS:
        raise Problem("请求无效")
    clean = []
    for x in ids:
        if not _valid_id(x):
            raise Problem("请求无效")
        clean.append(x)
    clear(*clean, now=now)
    return {"message": "已标为已看"}


def observe(snapshot, ok_sources=None, turns_fn=None, slept_ids=None, is_slept=None, now=None, from_listing=False):
    """根据最新运行快照推进状态机。

    snapshot: {sid: {"status": str, "web": bool, "source": str, "opening"?: bool, "turns"?: int}}
    ok_sources: 这次进程探测成功的来源集合；None 表示全部可信。某来源失败时，不把该来源里消失的对话当完成或退出。
    """
    global _booted, _last_listing_at
    with _lock:
        ts = time.time() if now is None else float(now)
        if from_listing:
            _last_listing_at = time.monotonic()

        cur = {}
        for sid, info in (snapshot or {}).items():
            if not _valid_id(sid) or not isinstance(info, dict):
                continue
            st = "opening" if info.get("opening") else str(info.get("status") or "")
            is_web = bool(info.get("web"))
            if sid in _prev and _prev[sid]["web"]:
                # 网页里停掉/休眠的瞬间，live_all() 短缓存里可能还剩它的外部进程记录，保持 web=True 防误清
                is_web = True
            src = "web" if is_web else str(info.get("source") or "claude")
            t_val = info.get("turns")
            if isinstance(t_val, bool) or not isinstance(t_val, int) or t_val < 0:
                t_val = None
            cur[sid] = {"status": st, "web": is_web, "source": src, "turns": t_val}

        if not _booted:
            _booted = True
            _prev.clear()
            for sid, c in cur.items():
                _prev[sid] = {"status": c["status"], "web": c["web"], "source": c["source"], "miss": 0}
            return False

        data = _read()
        completed = []  # [(sid, known_turns)]
        cleared = []

        for sid, p in list(_prev.items()):
            if sid in cur:
                c = cur[sid]
                p_st, c_st = p["status"], c["status"]
                if p_st == "busy" and c_st not in ("busy", "waiting", "opening"):
                    completed.append((sid, c["turns"]))
                _prev[sid] = {"status": c_st, "web": c["web"], "source": c["source"], "miss": 0}
            else:
                if ok_sources is not None and p["source"] not in ok_sources:
                    continue  # 该来源 ps/lsof 失败或超时，跳过消失判定
                miss = p["miss"] + 1
                if miss < 2:
                    p["miss"] = miss
                    continue
                del _prev[sid]
                if p["status"] == "busy":
                    completed.append((sid, None))
                elif not p["web"] and sid in data:
                    slept = (slept_ids is not None and sid in slept_ids) or (is_slept is not None and bool(is_slept(sid)))
                    if not slept:
                        cleared.append(sid)

        for sid, c in cur.items():
            if sid not in _prev:
                _prev[sid] = {"status": c["status"], "web": c["web"], "source": c["source"], "miss": 0}

        # 对话正在 busy 且 turns 比记录的多：用户在终端里又回了话，直接清掉
        for sid, c in cur.items():
            if c["status"] == "busy" and sid in data:
                cur_turns = c["turns"]
                if cur_turns is None and turns_fn is not None:
                    cur_turns = turns_fn(sid)
                if isinstance(cur_turns, int) and not isinstance(cur_turns, bool) and cur_turns > data[sid]["turns"]:
                    cleared.append(sid)

        dirty = False
        for sid in cleared:
            if sid in data:
                del data[sid]
                dirty = True

        for sid, known_turns in completed:
            cur_turns = known_turns
            if cur_turns is None and turns_fn is not None:
                cur_turns = turns_fn(sid)
            has_turns = isinstance(cur_turns, int) and not isinstance(cur_turns, bool) and cur_turns >= 0
            old = data.get(sid)
            if old:
                if has_turns and cur_turns > old["turns"]:
                    data[sid] = {"n": 1, "at": ts, "turns": cur_turns}
                else:
                    data[sid] = {"n": old["n"] + 1, "at": ts, "turns": cur_turns if has_turns else old["turns"]}
            else:
                data[sid] = {"n": 1, "at": ts, "turns": cur_turns if has_turns else 0}
            dirty = True

        if dirty:
            _write(_prune(data, ts))
        return dirty


def start(step_fn, interval=3):
    """启动后台未读巡检线程（daemon，名字 unread）。"""
    def loop():
        while True:
            time.sleep(interval)
            try:
                step_fn()
            except Exception as e:
                print(f"[unread] 巡检失败：{e}", file=sys.stderr)

    th = threading.Thread(target=loop, name="unread", daemon=True)
    th.start()
    return th
