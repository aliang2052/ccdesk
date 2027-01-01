"""各工具输入框里能选的模型和推理等级。清单都问工具自己要，不写死；换了版本、换了账号会跟着变。

统一成 {"id", "name", "real", "efforts": [等级], "effort": 默认等级, "hide": 不列出来但认得}。
"""
import json, re, time
from pathlib import Path

import agents
import codex
import dsh
import pi
import usage

LEVELS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")
EVERY = {"claude": 3600, "codex": 600, "agy": 3600}
RETRY = 60
CODEX_CACHE = Path.home() / ".codex/models_cache.json"
_tried = {}
_newer = {"stamp": None, "models": []}


def _claude(kind="claude"):
    """Claude Code 启动时会报出每个模型支持的等级；只打招呼，不发消息，不耗额度。"""
    ask = json.dumps({"type": "control_request", "request_id": "1", "request": {"subtype": "initialize"}}) + "\n"
    out = usage.shell(agents.argv(kind, ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", *usage.AS_USER]),
                      40, ask, lambda line, _: '"control_response"' in line, aid=kind)
    for line in out.splitlines():
        if '"control_response"' in line:
            found = json.loads(line[line.index("{"):])["response"]["response"]["models"]
            return [{"id": m["value"], "name": m.get("displayName") or m["value"], "real": m.get("resolvedModel") or "",
                     "efforts": [e for e in m.get("supportedEffortLevels") or [] if isinstance(e, str)] if m.get("supportsEffort") else [], "effort": ""}
                    for m in found]
    return []


def _codex_rows(found):
    return [{"id": m["slug"], "name": m.get("display_name") or m["slug"], "real": m["slug"],
             "efforts": [e["effort"] for e in m.get("supported_reasoning_levels") or []], "effort": m.get("default_reasoning_level") or "",
             "hide": m.get("visibility") != "list"} for m in found]


def _codex(kind="codex"):
    args = agents.argv(kind, ["codex", "debug", "models"])
    args[-3] = codex.daemon() or args[-3]  # 平时是接在后台服务上跑的，能用什么以后台那个版本为准
    out = usage.shell(args, 40, aid=kind)
    return _codex_rows(json.loads(out[out.index('{"models"'):])["models"])


def split(full):
    """agy 把等级写在编号末尾：gemini-4-neon-high -> (gemini-4-neon, high)。"""
    base, _, last = (full or "").rpartition("-")
    return (base, last) if base and last in LEVELS else (full or "", "")


def agy_rows(out):
    """agy models 每行一个“编号 + 名称”，同一个模型的几档合成一项；排在最前的那档就是默认的。"""
    rows = {}
    for line in out.splitlines():
        m = re.fullmatch(r"((?:[a-z0-9]+[-.])+[a-z0-9]+)\t(.+?)\s*", line)
        if not m:
            continue
        base, level = split(m[1])
        row = rows.setdefault(base, {"id": base, "name": re.sub(r"\s*\((?:%s)\)$" % "|".join(LEVELS), "", m[2], flags=re.I) if level else m[2],
                                     "real": base, "efforts": [], "effort": level})
        if level and level not in row["efforts"]:
            row["efforts"].append(level)
    for row in rows.values():
        row["efforts"].sort(key=LEVELS.index)
    return list(rows.values())


def _agy(kind="agy"):
    return agy_rows(usage.shell(agents.argv(kind, ["agy", "models"]), 60, aid=kind))


JOBS = {"claude": _claude, "codex": _codex, "agy": _agy}


def _refresh(kind):
    _tried[kind] = time.time()
    try:
        found = JOBS[agents.family(kind)](kind)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        found = []
    if found:  # 没查到就沿用上次的
        usage.data.setdefault("choices", {})[kind] = {"at": time.time(), "models": found}
        usage.save()


def models(kind, wait=False):
    """这个工具能选的模型。过期了在后台更新；wait 时如果还没有清单就当场查一次。"""
    if kind == "pi":
        return [{"id": m["id"], "name": m["name"], "real": m["id"], "efforts": [], "effort": ""} for m in pi.models()]
    if kind == "dsh":
        levels = [e["id"] for e in dsh.efforts()]
        return [{"id": m["id"], "name": m["name"], "real": m["id"], "efforts": levels, "effort": ""} for m in dsh.models()]
    fam = agents.family(kind)
    if fam not in JOBS:
        return []
    got = (usage.data.get("choices") or {}).get(kind) or {}
    if time.time() - (got.get("at") or 0) > EVERY[fam] and time.time() - _tried.get(kind, 0) > RETRY:
        if wait and not got.get("models"):
            _refresh(kind)
            got = (usage.data.get("choices") or {}).get(kind) or {}
        else:
            usage.once("choices:" + kind, lambda: _refresh(kind))
    return got.get("models") or []


def newer_codex():
    """ChatGPT App 自带的 Codex 往往更新，它记下的清单里有命令行版还没有的模型。只用来认出老对话用的是什么。"""
    try:
        stamp = CODEX_CACHE.stat().st_mtime_ns
        if _newer["stamp"] != stamp:
            _newer.update(stamp=stamp, models=_codex_rows(json.loads(CODEX_CACHE.read_text(encoding="utf-8"))["models"]))
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return _newer["models"]


def find(kind, model, wait=False):
    """按编号或真实型号找到那一项；找不到返回 None。"""
    short = dsh._short_model_id(model) if kind == "dsh" and model else ""
    for m in models(kind, wait):
        if model and (model in (m["id"], m["real"]) or short and dsh._short_model_id(m["id"]) == short):
            return m
    return None


def shared(rows):
    """所有模型都支持的等级：认不出的老模型用这几档最稳妥。"""
    return [e for e in LEVELS if rows and all(e in m["efforts"] for m in rows)]


def levels(kind, model, wait=False):
    """某个模型能选的等级；模型没指明或不在清单里时，用这个工具默认模型的。"""
    m = find(kind, model, wait)
    if m:
        return m["efforts"]
    if agents.family(kind) == "claude":
        return next((m["efforts"] for m in models(kind, wait) if m["id"] == "default"), [])
    if kind == "dsh":
        return [e["id"] for e in dsh.efforts()]
    if kind == "codex" and model:
        known = next((m["efforts"] for m in newer_codex() if m["id"] == model), None)
        return known if known is not None else shared(models(kind))
    return []


def usual(m):
    """没选等级时用哪一档：清单给了默认就用它，排在最前的只是最低档时取中间。"""
    if m["effort"] in m["efforts"] and m["effort"] != m["efforts"][0]:
        return m["effort"]
    return "medium" if "medium" in m["efforts"] else m["efforts"][-1] if m["efforts"] else ""


def agy_default(saved, recent=""):
    """agy 新对话会用的模型，写成完整编号。设置里可能存的是名称，如 Gemini Neon (High)；什么都没存时它用清单里的第一个。"""
    m = re.fullmatch(r"(.+?)(?: \((\w+)\))?", saved or "")
    rows = models("agy")
    if m:
        row = next((r for r in rows if r["name"].lower() == m[1].lower()), None)
        if row:
            level = (m[2] or "").lower()
            return f"{row['id']}-{level}" if level in row["efforts"] else row["id"]
        return saved
    if recent or not rows:
        return recent
    return f"{rows[0]['id']}-{usual(rows[0])}" if rows[0]["efforts"] else rows[0]["id"]


def public():
    """给网页的清单。Claude 的 default 只是“不指定”，不单独列出来，但套壳工具要靠它知道有哪些等级。"""
    out = {}
    for a in agents.public():
        kind = a["id"]
        out[kind] = [{k: m.get(k) for k in ("id", "name", "real", "efforts", "effort", "hide")} for m in models(kind)]
        if kind == "codex":
            known = {m["id"] for m in out[kind]}
            if known:
                out[kind] += [dict(m, hide=True, old=True) for m in newer_codex() if m["id"] not in known]
    return out
