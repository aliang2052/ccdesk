"""侧聊：从一个对话分出来的旁支。知道前面聊过什么，但自成一个对话，不影响原来的。

Claude 用自己的 --fork-session，Codex 用官方的 thread/fork；agy、dsh、pi 没有现成的分叉，
新开一个对话并附上主对话的记录。这里只记住谁是从谁分出来的：
{侧聊编号: {"parent": 主对话编号, "at": 第一次发话的时间（之前的内容都是从主对话带来的）, "title": 第一句话}}
"""
import json
import re
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

import osapi

WIN = sys.platform == "win32"

FILE = Path(__file__).resolve().parent / "sides.json"
lock = threading.Lock()

# 只在动手改文件的那一刻拦下，不去掉工具：工具表一变，主对话那份缓存就全部作废，侧聊会贵很多
NO_EDIT = "echo '这是侧聊，只回答问题，不能改文件。需要改的话，把建议告诉用户，让用户回主对话里做。' >&2; exit 2"
ABOUT = ("echo '从这里开始是侧聊：用户想在旁边单独问点事。上面的内容是主对话，只作背景，不是现在的任务。"
         "只回答用户接下来的问题，不要接着做主对话里没做完的事，也不要用任何方式修改文件或执行会改变现状的命令。'")


# Claude 以外的没有开场钩子，说明写在第一句话前面；网页上显示时去掉
NOTE_RE = re.compile(r"\s*【侧聊说明】.*?【说明完】\s*", re.S)


def note(record=""):
    about = "上面的内容是主对话" if not record else "主对话的记录在下面这个文件里，先读它再回答"
    return ("【侧聊说明】从这里开始是侧聊：用户想在旁边单独问点事。" + about + "，只作背景，不是现在的任务。"
            "只回答用户接下来的问题，不要接着做主对话里没做完的事，也不要用任何方式修改文件或执行会改变现状的命令。"
            + (f"\n{record}\n" if record else "") + "【说明完】\n")


def clean(text):
    return NOTE_RE.sub("", text, count=1) if isinstance(text, str) and "【侧聊说明】" in text else text


def args():
    hook = lambda match, cmd: [{"matcher": match, "hooks": [{"type": "command", "command": cmd}]}]
    return ["--settings", json.dumps({"hooks": {"PreToolUse": hook("Edit|Write|NotebookEdit", NO_EDIT),
                                               "SessionStart": hook("fork", ABOUT)}}, ensure_ascii=False)]


def load():
    try:
        if WIN:
            d = json.loads(FILE.read_text(encoding="utf-8"))
        else:
            d = json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("parent")} if isinstance(d, dict) else {}


def _change(run):
    with lock:
        if FILE.exists():
            try:
                if WIN:
                    json.loads(FILE.read_text(encoding="utf-8"))
                else:
                    json.loads(FILE.read_text())
            except ValueError:
                if WIN:
                    osapi.replace_retry(FILE, FILE.with_suffix(".broken"))
                else:
                    FILE.replace(FILE.with_suffix(".broken"))  # 坏了就留一份，不直接覆盖
        d = load()
        out = run(d)
        tmp = FILE.with_suffix(".tmp")
        if WIN:
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            osapi.replace_retry(tmp, FILE)
        else:
            tmp.write_text(json.dumps(d, ensure_ascii=False))
            tmp.replace(FILE)
    return out


def of(sid):
    return load().get(sid)


def new(parent, kind="", cwd="", force_new=False):
    """开一个还没说话的侧聊；除非明确新开，否则已有空着的就用那个。"""
    def run(d):
        sid = None if force_new else next((k for k, v in d.items() if v["parent"] == parent and not v.get("at")), None)
        if sid:
            if kind:
                d[sid]["kind"] = kind
            if cwd:
                d[sid]["cwd"] = cwd
            return sid
        sid = str(uuid.uuid4())
        d[sid] = {"parent": parent, "at": None, "title": "", "kind": kind or "", "cwd": cwd or ""}
        return sid
    return _change(run)


def set_kind(sid, kind):
    """还没开始说话的侧聊可以切换使用的 Agent。"""
    def run(d):
        v = d.get(sid)
        if not v:
            return False
        if v.get("at"):
            return False
        v["kind"] = kind or ""
        return True
    return _change(run)


def begin(sid, text):
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    title = " ".join(text.split())[:40]
    _change(lambda d: sid in d and d[sid].update(at=at, title=title))


def retarget(parent, cwd):
    """主对话移动目录后，同步更新尚未开聊的侧聊记录目录。"""
    if not parent or not cwd:
        return
    def run(d):
        for v in d.values():
            if v.get("parent") == parent and not v.get("at"):
                v["cwd"] = cwd
    _change(run)


def moved(old, sid, replace=False):
    """侧聊换了编号（比如用了 /clear，或 codex/agy 分配了真实编号），新的那份仍然算侧聊。"""
    cur = load()
    if old in cur and (sid not in cur or replace):
        def run(d):
            if old not in d:
                return
            info = dict(d[old])
            d.setdefault(sid, info)
            if replace and old != sid:
                d.pop(old, None)
        _change(run)


def drop(sid):
    if sid in load():
        _change(lambda d: d.pop(sid, None))
