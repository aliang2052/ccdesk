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
CODEX_BUILTIN = {
    "compact": "压缩前面的对话，腾出上下文",
    "model": "切换模型与推理强度",
    "review": "审查当前代码改动",
    "new": "开始一个新的对话",
    "init": "分析项目，生成 AGENTS.md",
    "status": "查看当前会话状态与用量",
    "diff": "查看当前工作区改动",
    "approvals": "查看或调整执行审批策略",
    "mcp": "管理 MCP 服务",
    "mention": "引用文件到上下文",
    "quit": "退出当前会话",
}
AGY_BUILTIN = {
    "compact": "压缩前面的对话，腾出上下文",
    "plan": "进入规划模式，先制定方案再执行",
    "model": "切换模型",
    "effort": "调整思考力度",
    "goal": "设定目标，持续执行直到完成",
    "schedule": "定时或周期执行指令",
    "tasks": "查看后台任务",
    "clear": "清空当前上下文",
    "mcp": "管理 MCP 服务",
    "agents": "查看子代理",
    "usage": "查看额度与用量",
    "help": "查看帮助与命令列表",
}
PI_BUILTIN = {
    "compact": "压缩前面的对话，腾出上下文",
    "model": "切换模型",
    "tree": "浏览对话分支树",
    "fork": "从当前节点分出新分支",
    "share": "分享或导出对话",
    "clear": "清空，重新开始对话",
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
    """一个工具目录下的技能和命令：名字 -> 文件。"""
    out = {}
    if not base or not base.exists():
        return out
    cmd_dir = base / "commands"
    if cmd_dir.is_dir():
        for p in sorted(cmd_dir.rglob("*.md")):
            out[p.stem] = p
    skill_dir = base / "skills"
    if skill_dir.is_dir():
        for p in sorted(skill_dir.glob("*/[Ss][Kk][Ii][Ll][Ll].md")):
            out[p.parent.name] = p
    return out


def _merge_folders(*bases):
    out = {}
    for base in bases:
        for k, v in folder(base).items():
            out.setdefault(k, v)
    return out


def packs(top, pattern):
    """插件带的技能，写作 插件名:技能名。pattern 里第一段是插件目录。"""
    out = {}
    if not top or not top.exists():
        return out
    for p in sorted(top.glob(pattern)):
        out[f"{p.relative_to(top).parts[0]}:{p.parent.name}"] = p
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


def others(cwd, kind):
    """Codex 和 agy 的命令、技能。Codex 的技能要写成 $名字，其余都是 /名字。"""
    shared, here = HOME / ".agents/skills", Path(cwd) if cwd and Path(cwd) != HOME else None
    if kind == "codex":
        root, builtin, sign = HOME / ".codex", CODEX_BUILTIN, "$"
        mine, extra, local = [root / "skills/.system", root / "skills", shared], {}, (".codex/skills", ".agents/skills")
    else:
        root, builtin, sign = HOME / ".gemini", AGY_BUILTIN, "/"
        mine, local = [shared, root / "skills", root / "config/skills"], (".agents/skills", ".gemini/skills")
        extra = packs(root / "config/plugins", "*/skills/*/SKILL.md")
    found = {}
    for source, dirs in (("我的", mine), ("项目", [here / x for x in local] if here else [])):
        for d in dirs:
            for p in d.glob("*/SKILL.md"):
                found[p.parent.name] = (source, p)
    found.update({k: ("插件", p) for k, p in extra.items()})
    out = [{"name": k, "desc": v, "from": "内置", "sign": "/", "used": 0, "last": 0} for k, v in builtin.items()]
    for name, (source, p) in found.items():
        desc, ok = front(p)
        if ok and (sign == "$" or name not in builtin):
            out.append({"name": name, "desc": desc, "from": source, "sign": sign, "used": 0, "last": 0})
    return sorted(out, key=lambda x: x["name"].lower())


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
        aid = a["id"] if a else (kind or "claude")
        fam = agents.family(aid)
        is_official = aid == "claude"
        shared_agents = HOME / ".agents"
        if fam == "claude":
            mine = folder(CLAUDE if is_official else Path(a["dir"]))
            extra = plugins() if is_official else {}
            known = set(usage.commands()) if is_official else set()
            proj_dirs = (".claude",)
            builtin_map = BUILTIN
        elif aid == "codex":
            codex_root = Path(a["dir"]) if a else HOME / ".codex"
            mine = _merge_folders(codex_root, shared_agents)
            sys_skills = codex_root / "skills" / ".system"
            if sys_skills.is_dir():
                for p in sorted(sys_skills.glob("*/[Ss][Kk][Ii][Ll][Ll].md")):
                    mine.setdefault(p.parent.name, p)
            extra, known = {}, set()
            proj_dirs = (".codex", ".agents")
            builtin_map = CODEX_BUILTIN
        elif aid == "agy":
            agy_dir = Path(a["dir"]) if a else HOME / ".gemini/antigravity-cli"
            mine = _merge_folders(agy_dir, agy_dir / "builtin", HOME / ".gemini/config", HOME / ".gemini", shared_agents)
            extra = packs(HOME / ".gemini/config/plugins", "*/skills/*/SKILL.md")
            known = set()
            proj_dirs = (".agents", ".gemini")
            builtin_map = AGY_BUILTIN
        elif aid == "pi":
            mine = _merge_folders(Path(a["dir"]) if a else HOME / ".pi/agent", shared_agents)
            extra, known = {}, set()
            proj_dirs = (".pi", ".agents")
            builtin_map = PI_BUILTIN
        elif aid == "dsh":
            mine = folder(Path(a["dir"]) if a else HOME / ".dsh")
            extra, known = {}, set()
            proj_dirs = (".dsh",)
            builtin_map = DSH_BUILTIN
        else:
            mine = _merge_folders(Path(a["dir"]) if a else CLAUDE, shared_agents)
            extra, known = {}, set()
            proj_dirs = (".agents", ".claude")
            builtin_map = BUILTIN
        here = {} if not cwd or Path(cwd) == HOME else _merge_folders(*(Path(cwd) / d for d in proj_dirs))
        count, out = used() if is_official else {}, []
        names = (known | set(mine) | set(extra) | set(builtin_map)) if known else (set(mine) | set(extra) | set(builtin_map))
        for name in sorted(names | set(here), key=str.lower):
            if name.startswith("_"):
                continue
            file = here.get(name) or mine.get(name) or extra.get(name)
            desc, ok = front(file) if file else (builtin_map.get(name, ""), True)
            if ok:
                src_from = "项目" if name in here else "我的" if name in mine else "插件" if ":" in name else "内置"
                sign = "$" if (aid == "codex" and src_from != "内置") else "/"
                out.append({"name": name, "desc": desc, "from": src_from, "sign": sign,
                            "used": count.get(name, (0, 0))[0], "last": count.get(name, (0, 0))[1]})
        return out
