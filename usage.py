"""三家的账号用量，和 Claude 各模型的上下文上限。都用官方命令查询，不消耗额度，也不碰登录凭据。"""
import json, os, re, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path

import agents
import agy
import term

HERE = Path(__file__).resolve().parent
HOME = Path.home()
SAVED = HERE / "usage.json"
EVERY = 300
data = {"tools": {}, "windows": {}, "commands": [], "commands_at": 0, "models": {}, "models_at": 0}
MODELS = ("opus", "sonnet", "haiku", "fable")
busy = set()
lock = threading.Lock()
QUIET = ["--no-session-persistence", "--strict-mcp-config"]
# 上下文上限受用户设置里的环境变量影响，必须带上用户设置才和真实对话一致；钩子不用跑
AS_USER = ["--setting-sources", "user", "--settings", '{"disableAllHooks":true}', *QUIET]


def load():
    try:
        if term.WIN:
            data.update(json.loads(SAVED.read_text(encoding="utf-8")))
        else:
            data.update(json.loads(SAVED.read_text()))
    except (OSError, ValueError):
        pass


def save():
    with lock:
        tmp = SAVED.with_suffix(".tmp")
        if term.WIN:
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            import osapi
            osapi.replace_retry(tmp, SAVED)
        else:
            tmp.write_text(json.dumps(data, ensure_ascii=False))
            tmp.replace(SAVED)


def shell(args, timeout=60, feed=None, until=None, aid=None):
    """在登录 shell 里跑，代理等设置和平时一样。until 返回真就提前结束。"""
    if term.WIN:
        if aid is None:
            aid = args[0]
            args = term.agents.argv(aid, args)
        env = term.agent_env(aid)
        inline = "--settings" in args and args[args.index("--settings")+1].startswith("{")
        if (inline or "--system-prompt" in args) and isinstance(term.plat.resolve(args[:1], env), term.plat.Batch):
            # 自定义批处理不能无损转发 JSON 引号和多行提示。临时文件只放固定参数。
            import tempfile
            with tempfile.TemporaryDirectory() as tmp:
                args = list(args)
                for flag in ("--settings", "--system-prompt"):
                    if flag in args and (flag != "--settings" or inline):
                        i = args.index(flag)
                        path = Path(tmp) / (flag[2:] + ".json")
                        path.write_text(args[i+1], encoding="utf-8", newline="")
                        args[i+1] = str(path)
                        if flag == "--system-prompt":
                            args[i] += "-file"
                return shell(args, timeout, feed, until, aid=aid)
        p = term.plat.PipeProcess(args, env, HOME)
        stdin = p.stdin
    else:
        r, w = os.pipe()  # 输入另走一条管道：shell 启动脚本会读掉标准输入里的内容
        stdin = os.fdopen(w, "w")
        try:
            p = subprocess.Popen(["/bin/zsh", "-lic", f'exec "$@" <&{r}', "zsh", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, errors="replace", env=term.environment(), cwd=HOME, start_new_session=True, pass_fds=[r])
        except OSError:
            stdin.close()
            raise
        finally:
            os.close(r)
    clock = threading.Timer(timeout, p.kill)
    clock.start()
    out = []
    try:
        if feed:
            stdin.write(feed)
            stdin.flush()
            if not until:  # 不用来回对话，写完就关，对方才知道输入结束了
                stdin.close()
        else:
            stdin.close()
        for line in p.stdout:
            out.append(line)
            if until and until(line, stdin):
                break
    except OSError:
        pass
    finally:
        clock.cancel()
        p.kill()
        p.wait()
        p.stdout.close()
        try:
            stdin.close()
        except OSError:
            pass
    return "".join(out)


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else ""


def span(minutes):
    return {300: "5 小时", 1440: "今天", 10080: "本周", 43200: "本月"}.get(minutes) or (f"{minutes // 60} 小时" if minutes else "用量")


def claude_cached():
    if term.WIN:
        d = json.loads((HOME / ".claude.json").read_text(encoding="utf-8")).get("cachedUsageUtilization") or {}
    else:
        d = json.loads((HOME / ".claude.json").read_text()).get("cachedUsageUtilization") or {}
    limits = []
    for x in (d.get("utilization") or {}).get("limits") or []:
        if x.get("percent") is None:
            continue
        name = {"session": "5 小时", "weekly_all": "本周"}.get(x.get("kind"))
        if not name:
            scope = x.get("scope")
            model = scope.get("model") if isinstance(scope, dict) else None
            name = "本周 " + str((model.get("display_name") if isinstance(model, dict) else model) or x.get("kind") or "")
        limits.append({"name": name, "used": x["percent"], "reset": x.get("resets_at") or ""})
    return [{"name": "", "limits": limits}], (d.get("fetchedAtMs") or 0) / 1000


def claude():
    groups, at = claude_cached()
    if time.time() - at > EVERY - 30:
        shell(agents.argv("claude", ["claude", "-p", "/usage", "--output-format", "json", "--setting-sources", "", *QUIET]), aid="claude")
        groups, at = claude_cached()
    if time.time() - at > EVERY + 60:
        raise ValueError
    return groups


def codex():
    ask = [{"id": 0, "method": "initialize", "params": {"clientInfo": {"name": "ccdesk", "version": "1"}}}, {"method": "initialized"},
           {"id": 1, "method": "account/rateLimits/read"}]
    got = {}

    def until(line, stdin):
        try:
            d = json.loads(line[line.find("{"):])  # 第一行前面可能粘着终端标题控制符
        except ValueError:
            return False
        if d.get("id") == 0:
            stdin.write("".join(json.dumps(x) + "\n" for x in ask[1:]))
            stdin.flush()
        if d.get("id") == 1:
            got.update(d.get("result") or {})
            return True
        return False
    shell(agents.argv("codex", ["codex", "app-server"]), 40, json.dumps(ask[0]) + "\n", until, aid="codex")
    all_limits = got.get("rateLimitsByLimitId") or {"codex": got["rateLimits"]}
    groups = []
    for key, g in all_limits.items():
        limits = [{"name": span(w.get("windowDurationMins")), "used": w.get("usedPercent") or 0, "reset": iso(w.get("resetsAt"))}
                  for w in (g.get("primary"), g.get("secondary")) if w]
        if limits:
            groups.append({"name": "" if key == "codex" else g.get("limitName") or key, "limits": limits})
    return groups


def antigravity():
    out = shell(agents.argv("agy", ["agy", "usage", "--json"]), 45, aid="agy")
    d = json.loads(out[out.index('{"conversation_id"'):])["command"]["data"]
    order = {"5h": ("5 小时", 0), "weekly": ("本周", 1)}
    groups = []
    for g in d.get("groups") or []:
        rows = sorted((b for b in g.get("buckets") or [] if b.get("remaining_fraction") is not None), key=lambda b: order.get(b.get("window"), ("", 9))[1])
        limits = [{"name": order.get(b.get("window"), (b.get("name") or "用量",))[0], "used": round(100 * (1 - b["remaining_fraction"]), 1), "reset": b.get("reset_time") or ""} for b in rows]
        if limits:
            groups.append({"name": g.get("name") or "", "limits": limits})
    return groups


def once(key, job):
    """同一件事同时只跑一个，放到后台。"""
    with lock:
        if key in busy:
            return
        busy.add(key)

    def run():
        try:
            job()
        finally:
            busy.discard(key)
    threading.Thread(target=run, daemon=True).start()


def refresh(kind, job):
    old = data["tools"].get(kind) or {}
    try:
        groups = job()
        if not any(g["limits"] for g in groups):
            raise ValueError
        data["tools"][kind] = {"groups": groups, "at": time.time(), "tried": time.time(), "error": ""}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        data["tools"][kind] = {"groups": old.get("groups") or [], "at": old.get("at") or 0, "tried": time.time(), "error": "没查到，可能是网络或登录问题"}
    save()


JOBS = {"claude": claude, "codex": codex, "agy": antigravity}


def current(force=False):
    # macOS 隔离测试没有登录钥匙串。启动 Codex 查询用量会触发后台 Git 同步和系统弹窗。
    isolated = False
    if sys.platform == "darwin" and os.environ.get("CS_RULES_HOME"):
        import pwd
        isolated = HOME.resolve() != Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    for kind, job in JOBS.items():
        if isolated and kind == "codex":
            continue
        last = data["tools"].get(kind) or {}
        if time.time() - last.get("tried", 0) > (20 if force else 60 if last.get("error") else EVERY):
            once(kind, lambda kind=kind, job=job: refresh(kind, job))
    return {"tools": [dict(data["tools"].get(k) or {"groups": [], "at": 0, "error": ""}, kind=k, busy=k in busy) for k in JOBS]}


def windows(models):
    """Claude 各模型的上下文上限（到这个量会自动压缩）。没查过的在后台逐个查，每周更新一次。"""
    now = time.time()
    todo = [m for m in models if re.fullmatch(r"claude-[\w.\[\]-]+", m or "") and now - (data["windows"].get(m) or [0, 0])[1] > 7 * 86400]

    def run():
        for m in todo:
            out = shell(agents.argv("claude", ["claude", "-p", "/context", "--model", m, *AS_USER]), 40, aid="claude")
            hit = re.search(r"Tokens:\*\*\s*[\d.,]+[kKmM]?\s*/\s*([\d.,]+)([kKmM]?)", out)
            n = int(float(hit[1].replace(",", "")) * {"k": 1e3, "m": 1e6, "": 1}[hit[2].lower()]) if hit else 0
            # 没查到就先记下，一天后再试，保留旧值
            data["windows"][m] = [n, time.time()] if n else [(data["windows"].get(m) or [0])[0], time.time() - 6 * 86400]
            save()
    if todo:
        once("windows", run)
    return {m: v[0] for m, v in data["windows"].items()}


def models():
    """opus 这类简称现在各指哪个版本，每天更新一次；还没查到的为空。"""
    def run():
        for m in MODELS:
            hit = re.search(r"Model:\*\*\s*(claude-[\w.-]+)", shell(agents.argv("claude", ["claude", "-p", "/context", "--model", m, *AS_USER]), 40, aid="claude"))
            data["models"][m] = hit[1] if hit else data["models"].get(m, "")
        data["models_at"] = time.time() if all(data["models"].values()) else time.time() - 82800
        save()
    if time.time() - data["models_at"] > 86400:
        once("models", run)
    return [[m, data["models"].get(m, "")] for m in MODELS]


def commands():
    """Claude Code 自己报的命令和技能名，每天更新一次。"""
    def run():
        out = shell(agents.argv("claude", ["claude", "-p", "/context", "--output-format", "stream-json", "--verbose", *QUIET]), 60, aid="claude")
        for line in out.splitlines():
            if '"subtype":"init"' in line:
                data["commands"] = json.loads(line[line.index("{"):]).get("slash_commands") or data["commands"]
        data["commands_at"] = time.time() if data["commands"] else time.time() - 82800
        save()
    if time.time() - data["commands_at"] > 86400:
        once("commands", run)
    return data["commands"]


load()
