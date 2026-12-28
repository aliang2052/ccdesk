"""每个对话实际占用的磁盘空间。文件很多，放后台线程统计，只重算有变化的。"""
import os, re, sys, threading, time
from pathlib import Path

import agents
import agy
import codex
import dsh
import pi

UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
CLAUDE = Path.home() / ".claude/projects"
_known = {}   # 编号 -> (特征, 字节)；特征没变就不重算
_state = {"at": 0, "busy": False}
_lock = threading.Lock()


WIN = sys.platform == "win32"


def used(p):
    if WIN:
        try:
            return os.lstat(p).st_size
        except OSError:
            return 0
    try:
        return os.lstat(p).st_blocks * 512
    except OSError:
        return 0


def tree(p):
    return sum(used(os.path.join(d, f)) for d, _, fs in os.walk(p) for f in fs)


def stamp(*paths):
    out = []
    for p in paths:
        try:
            s = os.stat(p)
            out.append((s.st_mtime_ns, s.st_size))
        except OSError:
            out.append(None)
    return tuple(out)


def put(alive, sid, sig, measure):
    alive.add(sid)
    if (_known.get(sid) or (None,))[0] != sig:
        _known[sid] = (sig, measure())


def measure_all(trash):
    alive = set()
    for _, root in agents.claude_roots():
        for p in (root / "projects").glob("*/*.jsonl"):
            side = p.with_suffix("")
            put(alive, p.stem, stamp(p, side, side / "tool-results", side / "subagents"), lambda p=p, side=side: used(p) + tree(side))
    for sid, p in pi.session_files():
        put(alive, sid, stamp(p), lambda p=p: used(p))
    for sid, d in dsh.source_dirs():
        try:
            parts = [d, *d.iterdir()]
        except OSError:
            parts = [d]
        put(alive, sid, stamp(*parts), lambda d=d: tree(d))
    rollouts = {}
    for name in ("sessions", "archived_sessions"):
        for d, _, fs in os.walk(codex.ROOT / name):
            for f in fs:
                m = UUID.search(f)
                if m:
                    rollouts[m[0]] = rollouts.get(m[0], 0) + used(os.path.join(d, f))
    for sid, n in rollouts.items():
        pics = codex.ROOT / "generated_images" / sid
        put(alive, sid, (n, stamp(pics)), lambda: n + tree(pics))
    for p in (agy.ROOT / "conversations").glob("*.db"):
        parts = [src for src, _ in agy.files(p.stem)]
        put(alive, p.stem, stamp(*parts, agy.transcript(p.stem)), lambda: sum(tree(x) if x.is_dir() else used(x) for x in parts))
    for box in trash.glob("*"):
        if (box / (box.name + ".jsonl")).exists() or (box / (box.name + ".db")).exists() or (box / "session").is_dir():
            put(alive, box.name, ("trash", stamp(box)), lambda: tree(box))
    for sid in set(_known) - alive:
        del _known[sid]


def refresh(trash):
    """最多每 10 秒在后台统计一次，不拖慢列表。"""
    with _lock:
        if _state["busy"] or time.time() - _state["at"] < 10:
            return
        _state["busy"] = True

    def work():
        try:
            measure_all(trash)
        except (OSError, RuntimeError):
            pass
        finally:
            _state.update(at=time.time(), busy=False)

    threading.Thread(target=work, daemon=True).start()


def get(sid):
    return (_known.get(sid) or (None, None))[1]
