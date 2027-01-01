"""沉淀：把一期视频里提过的意见、改过的地方整理给 AI 出提议；用户勾选的才写进剪辑规则文档，写前备份，写完能撤回。"""
import json
import os
import re
import threading
import time
from pathlib import Path

from studio_kit.tools import sysutil

FILE = "沉淀.json"
KINDS = ("反复调整", "教训", "动效方案", "效果优化")
HEAD = re.compile(r"(#{1,6}) (.*)")
NUM = re.compile(r"([一二三四五六七八九十]+)、\s*(.+)|(\d+(?:\.\d+)+)\s+(.+)")
ITEM = re.compile(r"\s*(?:[-*]|\d+\.) ")
_LOCK = threading.RLock()      # 几个项目共用一份规则文档，写的时候排队


class Bad(ValueError):
    pass


def ok(v, msg: str) -> None:
    if not v:
        raise Bad(msg)


def load(eng: Path) -> dict:
    d = dict(st="idle", at=0, readyAt=0, note="", items=[])
    f = eng / FILE
    if f.is_file():
        d.update(json.loads(sysutil.patient(f.read_text, "utf-8")))
    return d


def heads(lines: list[str]) -> list[dict]:
    """文档里能写进去的章节。代码块里的 # 不算；下面还分小节的大章不直接写。"""
    out, fence = [], False
    for i, s in enumerate(lines):
        if s.lstrip().startswith("```"):
            fence = not fence
        m = None if fence else HEAD.match(s)
        if m:
            out.append(dict(i=i, lv=len(m[1]), m=NUM.match(m[2].strip())))
    for k, h in enumerate(out):
        h["end"] = out[k + 1]["i"] if k + 1 < len(out) else len(lines)
        h["parent"] = k + 1 < len(out) and out[k + 1]["lv"] > h["lv"]
    return out


def sections(text: str) -> list[dict]:
    r = []
    for h in heads(text.splitlines()):
        m = h["m"]
        if m and not (m[1] and h["parent"]):
            r.append(dict(no=m[1] or m[3], name=re.sub(r"[（(].*", "", m[2] or m[4]).strip()))
    return r


def line_of(it: dict, prefix: str = "- ") -> str:
    return f"{prefix}**{it['title']}**：{it['rule']}（用户 {time.strftime('%Y-%m-%d')} 从成片沉淀）"


def flat(v, name: str, top: int, low: int = 1) -> str:
    ok(isinstance(v, str), f"{name}要写成文字")
    s = re.sub(r"\s+", " ", v).strip()
    ok(low <= len(s) <= top, f"{name}要在 {low}–{top} 个字")
    return s


def _old_line(text: str, old: str) -> int:
    lines = text.splitlines()
    at = [i for i, s in enumerate(lines) if s.strip() == old.strip()]
    ok(len(at) == 1, "要替换的旧规则在文档里" + ("找不到" if not at else "有好几处") + "，照抄那一整行，或者不写 replaces")
    ok(ITEM.match(lines[at[0]]), "只能替换列表里的一条（- 或数字开头的整行）")
    nx = lines[at[0] + 1] if at[0] + 1 < len(lines) else ""
    ok(not (nx[:1] in (" ", "\t") and nx.strip()), "这条旧规则下面还带着小条，不能整行替换，不写 replaces，另加一条")
    return at[0]


def check(raw, text: str, marks: list[dict]) -> list[dict]:
    """AI 交回来的提议：不合格就说清哪一条哪里不对，让它改了再交。"""
    ok(isinstance(raw, list) and len(raw) <= 20, "items 要是一个列表，最多 20 条")
    nos, out, seen = {s["no"] for s in sections(text)}, [], set()
    for n, r in enumerate(raw, 1):
        try:
            ok(isinstance(r, dict), "格式不对")
            ok(r.get("kind") in KINDS, "kind 只能是：" + "、".join(KINDS))
            it = dict(id=f"L{time.time_ns() // 1_000_000:x}{n}", kind=r["kind"], title=flat(r.get("title"), "title", 40).replace("*", "").rstrip("：:。"), rule=flat(r.get("rule"), "rule", 500, 6), why=flat(r.get("why"), "why", 300))
            no = str(r.get("section") or "")
            ok(no in nos, f"规则文档里没有“{no}”这一节，section 只写章节号")
            fr = r.get("from") or []
            ok(isinstance(fr, list) and all(type(x) is int and 1 <= x <= len(marks) for x in fr), f"from 写意见编号，1–{len(marks)}")
            it.update(section=no, **{"from": [dict(n=x, text=(marks[x - 1].get("text") or "")[:120]) for x in dict.fromkeys(fr)]})
            if r.get("replaces"):
                ok(isinstance(r["replaces"], str) and "\n" not in r["replaces"].strip(), "replaces 只能是一整行")
                it["replaces"] = text.splitlines()[_old_line(text, r["replaces"])]
            ok(it["rule"] not in text, "规则文档里已经有这句了")
            ok(it["rule"] not in seen, "和前面的一条重复")
            seen.add(it["rule"])
        except Bad as e:
            raise Bad(f"第 {n} 条：{e}")
        out.append(it)
    return out


def put(text: str, it: dict, swap: bool) -> tuple[str, dict]:
    """写进一条，返回新全文和撤回要用的记录。"""
    ok(it["rule"] not in text, "规则文档里已经有这句了")
    lines = text.splitlines(keepends=True)
    if swap:
        i = _old_line(text, it["replaces"])
        old = lines[i].rstrip("\r\n")
        new = line_of(it, ITEM.match(old)[0])
        lines[i] = new + lines[i][len(old):]
        return "".join(lines), dict(line=new, old=old)
    h = next((h for h in heads(text.splitlines()) if h["m"] and (h["m"][1] or h["m"][3]) == it["section"]), None)
    ok(h, f"规则文档里没有“{it['section']}”这一节了，换一节")
    e = h["end"]
    while e - 1 > h["i"] and not lines[e - 1].strip():
        e -= 1
    nl = "\r\n" if lines[h["i"]].endswith("\r\n") else "\n"
    if not lines[e - 1].endswith("\n"):
        lines[e - 1] += nl
    pad = e - 1 > h["i"] and not (ITEM.match(lines[e - 1]) or lines[e - 1][:1] in (" ", "\t"))
    new = line_of(it)
    lines.insert(e, (nl if pad else "") + new + nl)
    return "".join(lines), dict(line=new, pad=pad)


def cut(text: str, w: dict) -> str:
    lines = text.splitlines(keepends=True)
    at = [i for i, s in enumerate(lines) if s.rstrip("\r\n") == w["line"]]
    ok(len(at) == 1, "规则文档里这一条后来又改过，请直接到文档里改")
    i = at[0]
    if "old" in w:
        lines[i] = w["old"] + lines[i][len(w["line"]):]
    else:
        del lines[i]
        if w.get("pad") and i and not lines[i - 1].strip() and (i == len(lines) or not lines[i].strip()):
            del lines[i - 1]
    return "".join(lines)


def edit_doc(doc: Path, bak: Path, fn):
    """读、改、写一气做完：先备份；写之前发现别处刚改过就重来，不会盖掉别人的改动。"""
    ok(doc.is_file(), "找不到剪辑规则文档")
    real = doc.resolve()
    with _LOCK:
        for _ in range(5):
            raw = real.read_bytes()
            text, out = fn(raw.decode("utf-8"))
            new = text.encode("utf-8")
            if new == raw:
                return out
            bak.mkdir(parents=True, exist_ok=True)
            (bak / f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 1_000_000:06d}.md").write_bytes(raw)
            for f in sorted(bak.glob("*.md"))[:-30]:
                f.unlink(missing_ok=True)
            tmp = real.with_name(f".{real.name}.{os.getpid()}.tmp")
            try:
                tmp.write_bytes(new)
                os.chmod(tmp, real.stat().st_mode & 0o777)
                if real.read_bytes() == raw:
                    sysutil.atomic_replace(tmp, real)
                    return out
            finally:
                tmp.unlink(missing_ok=True)
            time.sleep(0.2)
    raise Bad("规则文档正在被别处修改，稍等再试")


def adjusted(d: dict) -> list[str]:
    """修改层里的调整，写成一行一条。"""
    j = lambda v: json.dumps(v, ensure_ascii=False)[:300]
    r = [f"画面文字：“{a}” 改成 “{b}”" for a, b in d["texts"].items()]
    r += [f"字幕“{k.split('|', 1)[-1]}”：{j(v)}" for k, v in d["subs"].items()]
    r += [f"第 {k} 镜动效：{j(v)}" for k, v in d["fx"].items()]
    r += [f"音轨 {k}：{j(v)}" for k, v in d["audio"].items()]
    r += [f"{n}：{j(d[k])}" for k, n in (("theme", "整套配色"), ("paper", "纸张效果"), ("skin", "图表和卡片质感"), ("base", "深浅底色"), ("colors", "单独调的颜色"), ("colorsLight", "浅底单独调的颜色"), ("subStyle", "字幕样式"), ("fonts", "字体"), ("glows", "画面文字的发光")) if d.get(k)]
    return r


def material(d: dict, board: dict) -> dict:
    marks = [dict(n=i, shot=m.get("shot"), t=m.get("t"), text=m.get("text") or "（只有图形标注）", reply=m.get("reply") or "", done=bool(m.get("done"))) for i, m in enumerate(d["markers"], 1)]
    by: dict = {}
    for m in marks:
        if m["shot"]:
            by.setdefault(m["shot"], []).append(m["n"])
    return dict(marks=marks, again=[dict(shot=k, ns=v) for k, v in by.items() if len(v) > 1], adjusted=adjusted(d),
                board=[dict(no=no, text=e.get("t") or "", fx=e.get("x") or "", reply=(board["ai"].get(no) or {}).get("msg") or "") for no, e in board["edits"].items() if e.get("t") or e.get("fx")])
