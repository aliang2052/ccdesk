"""技能和命令清单：名字以 Claude Code 自己报的为准，说明从各个 SKILL.md 里读。"""
import json, re, sys, threading, time
from pathlib import Path

import agents
import usage

WIN = sys.platform == "win32"

HOME = Path.home()
CLAUDE = HOME / ".claude"
BUILTIN = {
    "compact": "压缩前面的对话，腾出上下文；后面可以写要重点保留什么", "clear": "清空，重新开始一个对话", "context": "看上下文都被什么占用了",
    "model": "切换模型", "effort": "调整思考力度", "fast": "开关快速模式", "usage": "看用量", "init": "分析项目，生成 CLAUDE.md",
    "code-review": "检查当前改动里的问题", "simplify": "精简刚改过的代码", "security-review": "检查当前改动的安全问题", "loop": "按间隔反复执行一件事",
    "schedule": "安排云端定时任务", "goal": "设定目标，让 Claude 一直做到完成", "rename": "给对话改名", "recap": "回顾这个对话做了什么", "config": "打开设置",
    "mcp": "管理 MCP 服务", "agents": "管理子代理", "output-style": "切换回答风格", "color": "设置对话颜色", "autocompact": "设置自动压缩的时机", "focus": "切换专注显示",
    "reload-skills": "重新加载技能", "reload-plugins": "重新加载插件", "doctor": "检查 Claude Code 是否正常", "debug": "排查 Claude Code 的问题", "verify": "实际运行，确认改动有效",
    "run": "把项目跑起来看效果", "batch": "把大改动拆开并行做", "insights": "分析你的使用习惯", "dataviz": "做图表时的设计规范", "claude-api": "Claude API 参考资料",
    "update-config": "修改 Claude Code 的设置", "fewer-permission-prompts": "减少权限确认弹窗", "plugin-authoring": "制作插件"}
DSH_BUILTIN = {
    "model": "查看或切换模型",
    "effort": "查看或调整思考强度",
    "exit": "退出对话",
    "help": "查看帮助",
}
_files = {}   # 文件 -> (修改时间, 说明, 是否可用)
_plugins = {"at": 0, "map": {}}
_lock = threading.Lock()


def front(path):
    """读开头的 description；写法有单行、引号、折叠多行几种。"""
    try:
        m = path.stat().st_mtime
        if _files.get(path, (0,))[0] == m:
            return _files[path][1:]
        with path.open(encoding="utf-8", errors="ignore") as f:
            text = f.read(12000)
    except OSError:
        return "", False
    head = re.match(r"---\s*\n(.*?)\n---", text, re.S)
    head = head[1] if head else ""
    d = re.search(r"^description:[ \t]*(.*(?:\n[ \t]+.*)*)", head, re.M)
    desc = re.sub(r"^[>|][+-]?\s*", "", d[1].strip()) if d else ""
    desc = re.sub(r"\s+", " ", desc).strip().strip("\"'")
    _files[path] = (m, desc[:300], not re.search(r"^user-invocable:\s*false", head, re.M))
    return _files[path][1:]


def folder(base):
    """一个 .claude 目录下的技能和命令：名字 -> 文件。"""
    out = {}
    for p in sorted((base / "commands").rglob("*.md")):
        out[p.stem] = p
    for p in sorted((base / "skills").glob("*/SKILL.md")):
        out[p.parent.name] = p
    return out


def plugins():
    if time.time() - _plugins["at"] > 600:
        found = {}
        for top in ("cache", "synced", "store"):
            for p in (CLAUDE / "plugins" / top).rglob("*.md"):
                kind = p.parent.parent.name if p.name == "SKILL.md" else p.parent.name
                if kind not in ("skills", "commands"):
                    continue
                root = p.parent.parent.parent if p.name == "SKILL.md" else p.parent.parent
                try:
                    if WIN:
                        name = json.loads((root / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))["name"]
                    else:
                        name = json.loads((root / ".claude-plugin/plugin.json").read_text())["name"]
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                found[f"{name}:{p.parent.name if p.name == 'SKILL.md' else p.stem}"] = p
        for p in (CLAUDE / "skills/synced").glob("*/*/SKILL.md"):
            found["anthropic-skills:" + p.parent.name] = p
        _plugins.update(at=time.time(), map=found)
    return _plugins["map"]


def used():
    try:
        if WIN:
            d = json.loads((HOME / ".claude.json").read_text(encoding="utf-8")).get("skillUsage") or {}
        else:
            d = json.loads((HOME / ".claude.json").read_text()).get("skillUsage") or {}
        return {k: (v.get("usageCount") or 0, v.get("lastUsedAt") or 0) for k, v in d.items()}
    except (OSError, ValueError, AttributeError):
        return {}


def listing(cwd, kind="claude"):
    with _lock:
        a = agents.get(kind) if kind else None
        is_official = not a or a["id"] == "claude"
        is_dsh = bool(a and a["id"] == "dsh")
        base = CLAUDE if is_official else Path(a["dir"])
        mine = folder(base)
        extra = plugins() if is_official else {}
        known = set(usage.commands()) if is_official else set()
        proj_sub = ".dsh" if is_dsh else ".claude"
        here = {} if not cwd or Path(cwd) == HOME else folder(Path(cwd) / proj_sub)
        count, out = used() if is_official else {}, []
        builtin_map = DSH_BUILTIN if is_dsh else BUILTIN
        names = known or set(mine) | set(builtin_map)
        for name in sorted(names | set(here), key=str.lower):
            if name.startswith("_"):
                continue
            file = here.get(name) or mine.get(name) or extra.get(name)
            desc, ok = front(file) if file else (builtin_map.get(name, ""), True)
            if ok:
                out.append({"name": name, "desc": desc, "from": "项目" if name in here else "我的" if name in mine else "插件" if ":" in name else "内置",
                            "used": count.get(name, (0, 0))[0], "last": count.get(name, (0, 0))[1]})
        return out
