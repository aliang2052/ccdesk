"""闲置对话自动休眠 + 进程树内存统计。仅用标准库。"""
import json, os, subprocess, sys, tempfile, threading, time
from datetime import datetime
from pathlib import Path

import agents
import osapi

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
FILE = HERE / "nap.json"
CHOICES = (15, 30, 60, 120, 240, 0)
DEFAULT = 30
MAX_SLEPT = 200
SLEPT_TTL = 7 * 86400
PS_TTL = 20.0
PS_TIMEOUT = 5
STEP = 10 * 1024 * 1024  # 内存按 10 MB 取整，避免列表哈希抖动

WATCH_TOOLS = ("CronCreate", "CronDelete", "ScheduleWakeup", "Monitor", "TaskStop")

_lock = threading.RLock()
_ps_lock = threading.Lock()
_ps_cache = {"at": 0.0, "procs": None}
_seen = {}  # 对话记录路径 -> ((大小, 修改时间), 里面的定时操作)；没变就不重读，记录可能有几百 MB
CRON_LIFE = 7 * 86400  # 循环的定时任务最多活 7 天，接回对话时还会恢复，所以不能只看这次启动之后的


class Problem(Exception):
    pass


def _read():
    try:
        raw = json.loads(Path(FILE).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {"after": DEFAULT, "slept": {}}
    except (OSError, ValueError):
        return {"after": DEFAULT, "slept": {}}
    n = raw.get("after", DEFAULT)
    if isinstance(n, bool) or not isinstance(n, int) or n not in CHOICES:
        n = DEFAULT
    sl = {}
    raw_sl = raw.get("slept")
    if isinstance(raw_sl, dict):
        for k, v in raw_sl.items():
            if isinstance(k, str) and k and isinstance(v, (int, float)) and not isinstance(v, bool):
                sl[k] = float(v)
    return {"after": n, "slept": sl}


def _prune(sl, now=None):
    now = time.time() if now is None else float(now)
    cut = now - SLEPT_TTL
    items = [(k, v) for k, v in sl.items() if v >= cut]
    if len(items) > MAX_SLEPT:
        items.sort(key=lambda x: x[1], reverse=True)
        items = items[:MAX_SLEPT]
    return dict(items)


def _write(data):
    p = Path(FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".nap.", dir=str(p.parent))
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


def after():
    with _lock:
        return _read()["after"]


def set_after(n):
    if isinstance(n, bool) or not isinstance(n, int) or n not in CHOICES:
        raise Problem("没有这个选项")
    with _lock:
        d = _read()
        d["after"] = n
        d["slept"] = _prune(d["slept"])
        _write(d)
        return n


def slept(now=None):
    with _lock:
        return _prune(_read()["slept"], now)


def mark(sid, now=None):
    if not isinstance(sid, str) or not sid:
        return
    ts = time.time() if now is None else float(now)
    with _lock:
        d = _read()
        d["slept"][sid] = ts
        d["slept"] = _prune(d["slept"], ts)
        _write(d)


def wake(*sids):
    keys = [s for s in sids if isinstance(s, str) and s]
    if not keys:
        return False
    with _lock:
        d = _read()
        sl = d["slept"]
        hit = False
        for s in keys:
            if s in sl:
                del sl[s]
                hit = True
        if not hit:
            return False
        d["slept"] = _prune(sl)
        _write(d)
        return True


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
        raise ValueError(f"bad etime: {s}")
    return days * 86400 + h * 3600 + m * 60 + sec


def parse_ps(text):
    """解析 ps -axo pid=,ppid=,rss=,etime=,args= 输出为 {pid: {ppid, rss, etime, args}}。"""
    procs = {}
    for line in (text or "").splitlines():
        parts = line.split(None, 4)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            rss = int(parts[2]) * 1024
            etime = _parse_etime(parts[3])
        except ValueError:
            continue
        args = parts[4] if len(parts) > 4 else ""
        procs[pid] = {"ppid": ppid, "rss": rss, "etime": etime, "args": args}
    return procs


def table(fresh=False):
    """跑一次 ps 并解析，缓存 20 秒，超时 5 秒，失败返回 None；加锁避免并发跑多个 ps。"""
    with _ps_lock:
        now = time.monotonic()
        if not fresh and _ps_cache["procs"] is not None and now - _ps_cache["at"] < PS_TTL:
            return _ps_cache["procs"]
        if WIN:
            now_wall = time.time()
            raw = osapi.procs(fresh=fresh)
            if not raw:
                _ps_cache.update(at=0.0, procs=None)
                return None
            procs = {}
            for item in raw:
                st = item.get("start") or 0.0
                procs[item["pid"]] = {
                    "ppid": item["ppid"],
                    "rss": item.get("rss") or 0,
                    "etime": max(0, int(now_wall - st)) if st > 0 else None,
                    "args": item.get("cmdline") or item.get("exe") or item.get("name") or "",
                }
            _ps_cache.update(at=time.monotonic(), procs=procs)
            return procs
        try:
            r = subprocess.run(
                ["ps", "-ww", "-axo", "pid=,ppid=,rss=,etime=,args="],
                capture_output=True, text=True, timeout=PS_TIMEOUT,
            )
        except (OSError, subprocess.TimeoutExpired):
            _ps_cache.update(at=0.0, procs=None)
            return None
        if r.returncode != 0:
            _ps_cache.update(at=0.0, procs=None)
            return None
        procs = parse_ps(r.stdout)
        if not procs:
            _ps_cache.update(at=0.0, procs=None)
            return None
        _ps_cache.update(at=time.monotonic(), procs=procs)
        return procs


def _tree(pid, procs):
    """返回 [pid, 全部后代 pid...]；防环。"""
    if not procs or isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid not in procs:
        return []
    kids = {}
    for p, info in procs.items():
        if not isinstance(info, dict):
            continue
        pp = info.get("ppid")
        if isinstance(pp, int) and not isinstance(pp, bool) and pp > 0:
            kids.setdefault(pp, []).append(p)
    seen = {pid}
    order = [pid]
    stack = [pid]
    while stack:
        cur = stack.pop()
        for ch in kids.get(cur, ()):
            if ch not in seen:
                seen.add(ch)
                order.append(ch)
                stack.append(ch)
    return order


def usage(pid, procs):
    """进程和全部后代的 rss 之和（字节），四舍五入到 10 MB；防环。找不到或 procs 为空返回 None。"""
    nodes = _tree(pid, procs)
    if not nodes:
        return None
    total = 0
    for p in nodes:
        rss = procs[p].get("rss")
        if isinstance(rss, (int, float)) and not isinstance(rss, bool) and rss > 0:
            total += int(rss)
    return ((total + STEP // 2) // STEP) * STEP


def _parse_ts(val):
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return float(val) / 1000.0 if val > 1e12 else float(val)
    if isinstance(val, str) and val:
        return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
    return None


def _marks(path):
    """对话记录里 Claude 自己做过的定时操作：[(时间, 工具名, 参数)]，按先后。"""
    st = os.stat(path)
    key, hit = (st.st_size, st.st_mtime_ns), _seen.get(str(path))
    if hit and hit[0] == key:
        return hit[1]
    out = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if not any(k in line for k in WATCH_TOOLS):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if not isinstance(obj, dict) or obj.get("type") != "assistant":
                continue
            msg = obj.get("message")
            content = msg.get("content") if isinstance(msg, dict) and msg.get("role") in (None, "assistant") else None
            for b in content if isinstance(content, list) else ():
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") in WATCH_TOOLS:
                    out.append((_parse_ts(obj.get("timestamp")), b["name"], b.get("input") if isinstance(b.get("input"), dict) else {}))
    if len(_seen) > 50:
        _seen.clear()
    _seen[str(path)] = key, out
    return out


def _has_schedule(path, since_at, now):
    """还有没有没结束的定时、监控任务；没有返回空串。"""
    if not Path(path).exists():
        return ""
    crons, wakeup, monitor = 0, None, False
    for ts, name, inp in _marks(path):
        if name == "CronCreate":
            crons += ts is None or ts > now - CRON_LIFE
        elif name == "CronDelete":
            crons = max(0, crons - 1)
        elif ts is not None and ts <= since_at:
            continue  # 唤醒和监控跟着进程走，上次启动时的已经没了
        elif name == "ScheduleWakeup":
            wakeup = ts, inp
        else:
            monitor = name == "Monitor"
    if crons:
        return "有定时任务"
    if wakeup and wakeup[1].get("stop") is not True:
        ts, delay = wakeup[0], wakeup[1].get("delaySeconds")
        if ts is None or isinstance(delay, bool) or not isinstance(delay, (int, float)) or ts + delay + 600 > now:
            return "有定时唤醒任务"
    return "有监控任务" if monitor else ""


def why_not(t, now, minutes, procs, path_fn=None):
    """不能休眠返回原因字符串，可以休眠返回空串。拿不准或异常一律不休眠。"""
    try:
        # 1. 基本条件
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
            return "已关闭自动休眠"
        if t.kind == "shell":
            return "普通终端"
        if not t.alive:
            return "已结束"
        if t.stopped:
            return "已停止"
        if t.opening:
            return "正在启动"
        if t._pending:
            return "有待发送消息"
        if not t.known:
            return "尚未确认对话编号"
        if t.guests:
            return "终端已接入"

        # 2. 对话状态
        d = t.info()
        if not isinstance(d, dict) or d.get("status") != "idle":
            return f"状态为 {(d.get('status') if isinstance(d, dict) else '') or '未知'}"
        if d.get("parkedJobId"):
            return "有后台任务"

        # 3. 终端输入框有未发送内容
        if getattr(t, "typed", False):
            return "输入框有未发送内容"

        # 4. 闲置时间不够
        is_claude = agents.family(t.kind) == "claude"
        pts = [float(t.at or 0), float(getattr(t, "keyed", 0) or 0)]
        upd = d.get("statusUpdatedAt")
        has_upd = isinstance(upd, (int, float)) and not isinstance(upd, bool) and upd > 0
        if has_upd:
            pts.append(float(upd) / 1000.0)
        else:  # 没登记从什么时候开始闲的（其他工具、旧的套壳），就看画面最近一次有动静
            pts.append(float(getattr(t, "heard", 0) or 0))
        since = max(pts)
        if since <= 0 or float(now) - since < float(minutes) * 60:
            return "闲置时间不够"

        # 5. 有真正在干活的子进程
        if procs is None:
            return "无法检查子进程"
        pid = getattr(getattr(t, "proc", None), "pid", None)
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or pid not in procs:
            return "找不到进程"
        desc = _tree(pid, procs)[1:]
        if is_claude:
            for p in desc:
                if WIN:
                    a = procs[p].get("args") or ""
                    if "shell-snapshots/" in a or "shell-snapshots\\" in a:
                        return "有后台命令在运行"
                elif "shell-snapshots/" in (procs[p].get("args") or ""):
                    return "有后台命令在运行"
        else:
            main_etime = procs[pid].get("etime")
            if isinstance(main_etime, bool) or not isinstance(main_etime, (int, float)):
                return "进程时间未知"
            for p in desc:
                ch_etime = procs[p].get("etime")
                if isinstance(ch_etime, bool) or not isinstance(ch_etime, (int, float)):
                    return "子进程时间未知"
                if main_etime - ch_etime >= 60:
                    return "有运行中的子进程"

        # 6. Claude 系定时/监控任务（前 5 条都通过后才读文件）
        if is_claude and path_fn is not None:
            path = path_fn(t.sid)
            if path:
                reason = _has_schedule(path, float(t.at or 0), float(now))
                if reason:
                    return reason
        return ""
    except Exception as e:
        return f"检查异常：{e}"


def start(step_fn, interval=30):
    """启动后台休眠巡检线程（daemon，名字 nap）。"""
    def loop():
        while True:
            time.sleep(interval)
            try:
                step_fn()
            except Exception as e:
                print(f"[nap] 巡检失败：{e}", file=sys.stderr)

    th = threading.Thread(target=loop, name="nap", daemon=True)
    th.start()
    return th
