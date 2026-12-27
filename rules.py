"""公共规则：所有工具都要遵守的，加上单独给某一个的，写进它们各自的全局规则文件。

只动两个标记之间的那一段，文件里其他内容原样保留；每次改之前先留一份备份。
"""
import json, os, re, shutil, sys, threading, time
from pathlib import Path

import agents
import osapi

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
_INIT_HOME = Path(os.environ.get("CS_RULES_HOME") or Path.home())
HOME = _INIT_HOME
SAVED, OLD = HERE / "rules.json", HERE / "rules-backup"
BUILTIN_FILES = {
    "claude": ".claude/CLAUDE.md",
    "codex": ".codex/AGENTS.md",
    "agy": ".gemini/GEMINI.md",
    "pi": ".pi/agent/AGENTS.md",
    "dsh": ".dsh/AGENTS.md",
}
HEAD, TAIL = "<!-- 对话管理·规则 开始：请在网页的设置里改，直接改这一段会被覆盖 -->", "<!-- 对话管理·规则 结束 -->"
BLOCK = re.compile(r"\n*" + re.escape(HEAD) + r"\n(.*?)\n" + re.escape(TAIL) + r"\n*", re.S)
MOST = 8000
lock = threading.Lock()


class Problem(Exception):
    pass


def _rules_home():
    if HOME != _INIT_HOME:
        return Path(HOME)
    env = os.environ.get("CS_RULES_HOME")
    return Path(env) if env else Path(HOME)


def _remap(d, rh):
    """套壳目录在家目录里时，按 CS_RULES_HOME 换算到假目录下。"""
    p = Path(d)
    for base in (Path(agents.HOME), Path.home()):
        try:
            return rh / p.relative_to(base)
        except ValueError:
            pass
        try:
            return rh / Path(os.path.realpath(p)).relative_to(Path(os.path.realpath(base)))
        except ValueError:
            pass
    return p


def _path_for(a, rh):
    if a["id"] == "dsh" and os.environ.get("DSH_HOME"):
        return _remap(a["dir"], rh) / "AGENTS.md"
    rel = BUILTIN_FILES.get(a["id"])
    if rel:
        return rh / rel
    return _remap(a["dir"], rh) / "CLAUDE.md"


def _targets():
    """按 agents.all() 列出所有规则目标：[(id, path, ok, why)]。只读，绝不写文件。"""
    rh = _rules_home()
    pub = {a["id"]: a for a in agents.public()}
    out = []
    for a in agents.all():
        info = pub.get(a["id"]) or {}
        out.append((a["id"], _path_for(a, rh), bool(info.get("ok")), info.get("why") or ""))
    return out


def _short(p):
    if WIN:
        for base in (str(Path.home()), str(Path(agents.HOME))):
            got = osapi.win_short(str(p), base)
            if got.startswith("~"):
                return got
        return str(p)
    s = str(p)
    for base in (str(Path.home()), str(Path(agents.HOME))):
        if s == base:
            return "~"
        if s.startswith(base + "/"):
            return "~" + s[len(base):]
    return s


def _load_saved():
    try:
        d = json.loads(SAVED.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise Problem("规则的记录读取失败：" + str(SAVED))
    return d if isinstance(d, dict) else {}


def saved(ids=None):
    d = _load_saved()
    keys = ("all", *(ids if ids is not None else [a["id"] for a in agents.all()]))
    return {k: d.get(k) if isinstance(d.get(k), str) else "" for k in keys}


def read(p):
    if WIN and not osapi.win_plain(p):
        raise Problem("规则文件路径无效")
    try:
        with open(p, encoding="utf-8", newline="") as f:  # 不改动原来的换行方式
            return f.read()
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError):
        raise Problem("读不了 " + _short(p) + "，没有改动")


def split(text, p):
    """(标记之外的内容, 标记之内的内容)。标记缺了一半就不碰，免得误删别的内容。"""
    if text.count(HEAD) != text.count(TAIL) or text.count(HEAD) > 1:
        raise Problem(f"{p.name} 里的规则标记被改坏了，请打开文件，把标记那几行删掉后再保存")
    m = BLOCK.search(text)
    if not m:
        if HEAD in text:
            raise Problem(f"{p.name} 里的规则标记被改坏了，请打开文件，把标记那几行删掉后再保存")
        return text, ""
    before, after = text[:m.start()], text[m.end():]
    return before + ("\n\n" if before and after else "\n" if before else "") + after, m[1]


def listing():
    targets = _targets()
    d, out = saved([k for k, _, _, _ in targets]), {}
    for k, p, ok, why in targets:
        if not ok:
            out[k] = {"path": _short(p), "exists": p.exists(), "others": 0, "ok": False, "why": why}
            continue
        try:
            rest, _ = split(read(p), p)
            out[k] = {"path": _short(p), "exists": p.exists(), "others": sum(1 for x in rest.splitlines() if x.strip()), "ok": True}
        except Problem as e:
            out[k] = {"path": _short(p), "exists": p.exists(), "others": 0, "ok": True, "error": str(e)}
    return {"rules": d, "files": out}


def _write_win(p, text):
    import tempfile
    if not osapi.win_plain(p, fixed=True):
        raise Problem("规则文件路径无效")
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        osapi.replace_retry(tmp, p)
    finally:
        Path(tmp).unlink(missing_ok=True)


def save(d):
    if not isinstance(d, dict) or not isinstance(d.get("all"), str):
        raise Problem("请求无效")
    targets = _targets()
    ids = [k for k, _, _, _ in targets]
    for k in ids:
        if k in d and not isinstance(d[k], str):
            raise Problem("请求无效")
    with lock:
        prev = _load_saved()
        new = {"all": d["all"].replace("\r\n", "\n").replace("\0", "").strip()}
        for k in ids:
            val = d[k] if k in d else (prev.get(k) if isinstance(prev.get(k), str) else "")
            new[k] = val.replace("\r\n", "\n").replace("\0", "").strip()
        if any(len(v) > MOST for v in new.values()):
            raise Problem(f"规则太长了，每一栏最多 {MOST} 字")
        if any(HEAD in v or TAIL in v for v in new.values()):
            raise Problem("规则里不能包含标记那一行")
        jobs = []
        for k, p, ok, _ in targets:  # 先把所有可用文件都算好，有一个不行就都不动
            if not ok:
                continue
            old = read(p)
            rest, _ = split(old, p)
            body = "\n\n".join(x for x in (new["all"], new[k]) if x)
            text = rest
            if body:
                text = (rest.rstrip("\n") + "\n\n" if rest.strip() else "") + f"{HEAD}\n{body}\n{TAIL}\n"
            if text != old:
                jobs.append((k, p, old, text))
        if WIN:
            if not osapi.win_plain(SAVED) or not osapi.win_plain(OLD):
                raise Problem("规则保存路径无效")
        for k, p, old, text in jobs:
            if WIN:
                if old:
                    _write_win(OLD / f"{k}-{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns()}-{p.name}", old)
                _write_win(p, text)
                continue
            real = Path(os.path.realpath(p))  # 是链接的话，改它指向的文件，不把链接换掉
            real.parent.mkdir(parents=True, exist_ok=True)
            if old:
                OLD.mkdir(parents=True, exist_ok=True)
                shutil.copy2(real, OLD / f"{k}-{time.strftime('%Y%m%d-%H%M%S')}-{p.name}")
            tmp = real.with_name(real.name + ".tmp")
            with open(tmp, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            if real.exists():
                shutil.copymode(real, tmp)
            tmp.replace(real)
        merged = {k: v for k, v in prev.items() if isinstance(v, str)}
        merged.update(new)
        if WIN:
            _write_win(SAVED, json.dumps(merged, ensure_ascii=False))
        else:
            SAVED.parent.mkdir(parents=True, exist_ok=True)
            tmp = SAVED.with_suffix(".tmp")
            tmp.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
            tmp.replace(SAVED)
    return "已保存，新开的对话都会照着做" if any(new.values()) else "已清空"
