"""Agent 登记表：统一管理内置（claude/codex/agy/pi/dsh）和自定义的套壳 Claude。"""
import json, os, re, shutil, subprocess, sys, threading
from pathlib import Path

import osapi

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
HOME = Path.home()
FILE = HERE / "agents.json"
BIN_DIRS = None  # 为 None 时按当前 HOME 计算默认扫描目录

ID_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,30}\Z")
CMD_RE = re.compile(r"\A[A-Za-z0-9._/~+-]+\Z")
COLOR_RE = re.compile(r"\A#[0-9a-fA-F]{6}\Z")
PROXY_RE = re.compile(r"\A(?:http|https|socks5h?)://[A-Za-z0-9_.:-]+\Z")

BUILTIN_IDS = ("claude", "codex", "agy", "pi", "dsh")
CMD_SETTABLE = ("claude", "codex", "agy", "pi")  # 内置里可以换启动命令的
SUGGEST = (
    (re.compile(r"deepseek", re.I), ("DeepSeek", "#4d6bfe", "D")),
    (re.compile(r"qwen", re.I), ("千问", "#615ced", "千")),
    (re.compile(r"minimax|mmclaude", re.I), ("MiniMax", "#e8385d", "M")),
    (re.compile(r"iquest|quclaude", re.I), ("IQuest", "#ff6900", "IQ")),
    (re.compile(r"glm|bigmodel|z\.ai", re.I), ("智谱", "#2f5bea", "智")),
    (re.compile(r"kimi|moonshot", re.I), ("Kimi", "#16181d", "K")),
    (re.compile(r"mimo", re.I), ("MiMo", "#ff6900", "米")),
)
PALETTE = ("#4d6bfe", "#615ced", "#e8385d", "#0f766e", "#2f5bea", "#16181d", "#ff6900")
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
NO_PROXY = "localhost,127.0.0.1,::1"

_lock = threading.RLock()
_cache = {"key": None, "agents": [], "problems": []}


class Problem(Exception):
    pass


def _home():
    return Path(HOME)


def _expand(p):
    s = str(p or "").strip()
    if WIN:
        if s == "~":
            return str(_home())
        if s.startswith(("~/", "~\\")):
            return str(_home() / s[2:])
        return s
    if s == "~":
        return str(_home())
    if s.startswith("~/"):
        return str(_home() / s[2:])
    return s


def _short(p):
    if WIN:
        return osapi.win_short(str(p), str(_home()))
    s, h = str(p), str(_home())
    if s == h:
        return "~"
    if s.startswith(h + "/"):
        return "~" + s[len(h):]
    return s


def _builtins(bmap):
    h = _home()
    dsh_env = os.environ.get("DSH_HOME")
    dsh_dir = Path(os.path.expanduser(dsh_env)) if dsh_env else h / ".dsh"
    defs = (
        ("claude", "Claude", "claude", "claude", h / ".claude", "#d97757", "C"),
        ("codex", "Codex", "codex", "codex", h / ".codex", "#0d8a72", "X"),
        ("agy", "agy", "agy", "agy", h / ".gemini/antigravity-cli", "#2563eb", "A"),
        ("pi", "pi", "pi", "pi", h / ".pi/agent", "#16181d", "π"),
        ("dsh", "DS Harness", "dsh", "dsh", dsh_dir, "#1d4ed8", "H"),
    )
    out = {}
    for aid, name, fam, cmd, root, color, mark in defs:
        cfg = bmap.get(aid) if isinstance(bmap.get(aid), dict) else {}
        proxy = cfg.get("proxy") if isinstance(cfg.get("proxy"), str) else ""
        if proxy and not PROXY_RE.fullmatch(proxy):
            proxy = ""
        if aid in CMD_SETTABLE and cfg.get("command"):
            try:
                cmd = _validate_command(cfg["command"])
            except Problem:
                pass  # 写错了就用标准命令，_load 会提示
        out[aid] = {
            "id": aid, "name": name, "family": fam, "builtin": True,
            "command": cmd, "dir": str(root), "color": color, "mark": mark, "proxy": proxy,
        }
    return out


def _validate_proxy(proxy):
    if proxy is None or proxy == "":
        return ""
    if not isinstance(proxy, str):
        raise Problem("代理格式不对")
    proxy = proxy.strip()
    if proxy and not PROXY_RE.fullmatch(proxy):
        raise Problem("代理格式不对，只支持 http/https/socks5://主机:端口，不能带账号密码")
    return proxy


def _validate_command(cmd):
    if WIN:
        if not isinstance(cmd, str) or cmd != cmd.strip() or not cmd:
            raise Problem("命令无效")
        if cmd.startswith("-"):
            raise Problem("命令不能以 - 开头")
        if "/" in cmd or "\\" in cmd:
            if not osapi.win_plain(osapi.win_expand(cmd, str(_home()))) or ".." in re.split(r"[/\\]", cmd):
                raise Problem("命令路径无效")
        elif osapi.win_valid_name(cmd) or re.search(r"\s", cmd) or cmd.startswith("~"):
            raise Problem("命令只能是一个程序名或路径")
        return cmd
    if not isinstance(cmd, str) or not CMD_RE.fullmatch(cmd.strip()) or cmd.strip() in (".", "..") or "/../" in cmd or cmd.endswith("/.."):
        raise Problem("命令只能是一个程序名或路径，不能带空格和参数")
    cmd = cmd.strip()
    if cmd.startswith("-"):
        raise Problem("命令不能以 - 开头")
    return cmd


def _validate_custom(item, used_ids, used_dirs, require_dir=True):
    if not isinstance(item, dict):
        raise Problem("配置项必须是对象")
    aid = item.get("id")
    if not isinstance(aid, str) or not ID_RE.fullmatch(aid):
        raise Problem("编号只支持小写字母、数字、- 和 _，长度 1–31")
    if aid in BUILTIN_IDS:
        raise Problem(f"编号 {aid} 与内置工具重名")
    if aid in used_ids:
        raise Problem(f"编号 {aid} 重复")
    typ = item.get("type", "claude")
    if typ != "claude":
        raise Problem(f"{aid} 的类型不支持（只支持 claude）")
    name = item.get("name")
    if not isinstance(name, str) or not (1 <= len(name.strip()) <= 20):
        raise Problem("名字需要 1–20 个字")
    name = name.strip()
    cmd = _validate_command(item.get("command"))
    raw_dir = item.get("dir")
    if WIN:
        if (not isinstance(raw_dir, str) or raw_dir != raw_dir.strip() or ".." in re.split(r"[/\\]", raw_dir)
                or not osapi.win_plain(osapi.win_expand(raw_dir, str(_home())))):
            raise Problem("对话目录无效")
        exp_dir = osapi.win_expand(raw_dir, str(_home()))
    else:
        if not isinstance(raw_dir, str) or not (raw_dir.strip().startswith("/") or raw_dir.strip() == "~" or raw_dir.strip().startswith("~/")):
            raise Problem("对话目录必须是绝对路径或以 ~ 开头")
        exp_dir = _expand(raw_dir.strip())
    if require_dir and not os.path.isdir(exp_dir):
        raise Problem(f"对话目录不存在：{raw_dir.strip()}")
    real_dir = os.path.realpath(exp_dir)
    if WIN:
        real_dir = (osapi.win_norm(real_dir) or real_dir).casefold()
    if real_dir in used_dirs:
        raise Problem(f"对话目录已被占用：{raw_dir.strip()}")
    color = item.get("color")
    if not isinstance(color, str) or not COLOR_RE.fullmatch(color.strip()):
        raise Problem("颜色格式不对（需要 #rrggbb）")
    color = color.strip().lower()
    mark = item.get("mark")
    if not isinstance(mark, str) or not (1 <= len(mark.strip()) <= 2):
        raise Problem("图标字需要 1–2 个字")
    mark = mark.strip()
    proxy = _validate_proxy(item.get("proxy"))
    return {
        "id": aid, "name": name, "family": "claude", "builtin": False,
        "command": cmd, "dir": exp_dir, "color": color, "mark": mark, "proxy": proxy,
    }, real_dir


def _stamp():
    dsh_env = os.environ.get("DSH_HOME") or ""
    try:
        st = Path(FILE).stat()
        return (True, st.st_mtime_ns, st.st_size, str(FILE), str(_home()), dsh_env)
    except OSError:
        return (False, 0, 0, str(FILE), str(_home()), dsh_env)


def _load():
    key = _stamp()
    with _lock:
        if _cache["key"] == key:
            return _cache["agents"], _cache["problems"]
    probs = []
    raw = {}
    if key[0]:
        try:
            parsed = json.loads(Path(FILE).read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                raise ValueError("顶层必须是对象")
            raw = parsed
        except (OSError, ValueError) as e:
            probs.append(f"agents.json 读取失败，已跳过自定义配置：{e}")
            raw = {}
    bmap = raw.get("builtin") if isinstance(raw.get("builtin"), dict) else {}
    for bid, bcfg in bmap.items():
        if bid in BUILTIN_IDS and isinstance(bcfg, dict):
            p = bcfg.get("proxy")
            if p not in (None, "") and (not isinstance(p, str) or not PROXY_RE.fullmatch(p.strip())):
                probs.append(f"内置 {bid} 的代理格式不对，已忽略")
            if bid in CMD_SETTABLE and bcfg.get("command"):
                try:
                    _validate_command(bcfg["command"])
                except Problem:
                    probs.append(f"内置 {bid} 的命令格式不对，已改用标准命令")
    bi = _builtins(bmap)
    used_ids = set(BUILTIN_IDS)
    used_dirs = {(osapi.win_norm(os.path.realpath(bi["claude"]["dir"])) or os.path.realpath(bi["claude"]["dir"])).casefold()} if WIN else {os.path.realpath(bi["claude"]["dir"])}
    customs = []
    raw_list = raw.get("agents")
    if raw_list is not None and not isinstance(raw_list, list):
        probs.append("agents.json 里的 agents 不是列表，已跳过")
        raw_list = []
    for idx, item in enumerate(raw_list or []):
        try:
            a, rdir = _validate_custom(item, used_ids, used_dirs, require_dir=True)
            used_ids.add(a["id"])
            used_dirs.add(rdir)
            customs.append(a)
        except Problem as e:
            label = item.get("id") or item.get("name") or f"第 {idx + 1} 项" if isinstance(item, dict) else f"第 {idx + 1} 项"
            probs.append(f"跳过 {label}：{e}")
    ordered = [bi["claude"], *customs, bi["codex"], bi["agy"], bi["pi"], bi["dsh"]]
    with _lock:
        _cache.update(key=key, agents=ordered, problems=probs)
    return ordered, probs


def invalidate():
    with _lock:
        _cache["key"] = None


def all():
    return [dict(a) for a in _load()[0]]


def problems():
    return list(_load()[1])


def get(aid):
    if not isinstance(aid, str):
        return None
    for a in _load()[0]:
        if a["id"] == aid:
            return dict(a)
    return None


def family(aid):
    a = get(aid)
    return a["family"] if a else ""


def claude_roots():
    """[(id, Path(dir))]，内置 claude 永远第一个。"""
    return [(a["id"], Path(a["dir"])) for a in _load()[0] if a["family"] == "claude"]


def of_path(path):
    """一个 Claude 记录文件属于哪个 agent，按根目录判断。"""
    if not path:
        return None
    if WIN:
        exp = osapi.win_expand(str(path), str(_home()))
        if not osapi.win_plain(exp):
            return None
        rp = os.path.realpath(exp)
        for aid, root in claude_roots():
            if osapi.win_below(rp, os.path.realpath(root)):
                return aid
        return None
    p = Path(os.path.realpath(_expand(path)))
    for aid, root in claude_roots():
        r = Path(os.path.realpath(root))
        try:
            p.relative_to(r)
            return aid
        except ValueError:
            continue
    return None


def proxy_env(aid, base=None):
    """返回该 agent 的代理环境变量字典；无代理时返回 base 的副本或空字典。"""
    out = dict(base) if base is not None else {}
    a = get(aid)
    proxy = (a.get("proxy") or "") if a else ""
    if proxy:
        for k in PROXY_KEYS:
            out[k] = proxy
        out["NO_PROXY"] = NO_PROXY
        out["no_proxy"] = NO_PROXY
    return out


def argv(aid, args):
    """把命令名换成该 agent 的 command；有 proxy 时在前面加上 /usr/bin/env 代理设置。"""
    a = get(aid)
    out = list(args)
    if not a or not out:
        return out
    cmd = _expand(a["command"]) if a["command"].startswith("~") else a["command"]
    # dsh 用 python3 -I dshcli.py 启动，不替换 out[0]
    if aid != "dsh":
        out[0] = cmd
    if WIN:
        return out  # Windows 无 /usr/bin/env，代理改由调用方通过 proxy_env() 传给 env 字典
    proxy = a.get("proxy") or ""
    if proxy:
        env = ["/usr/bin/env", *(f"{k}={proxy}" for k in PROXY_KEYS), f"NO_PROXY={NO_PROXY}", f"no_proxy={NO_PROXY}"]
        out = env + out
    return out


_login = {"path": "", "state": ""}


def _login_path():
    """用户自己终端里的 PATH：工具可能装在 npm、bun、volta 等各种目录。后台查一次，没查完返回 None。"""
    if WIN:
        try:
            import plat
            return plat.environment().get("PATH", "")
        except OSError:
            return os.environ.get("PATH", "")
    with _lock:
        if _login["state"]:
            return _login["path"] if _login["state"] == "done" else None
        _login["state"] = "busy"

    def look():
        path = ""
        try:
            out = subprocess.run(["/bin/zsh", "-lic", 'printf "\\n<ccdesk-path>%s</ccdesk-path>\\n" "$PATH"'], stdin=subprocess.DEVNULL,
                                 capture_output=True, text=True, errors="replace", timeout=20, start_new_session=True).stdout
            m = re.search(r"<ccdesk-path>(.*?)</ccdesk-path>", out)
            path = m[1] if m else ""
        except (OSError, subprocess.SubprocessError):
            pass
        with _lock:
            _login.update(path=path, state="done")
    threading.Thread(target=look, daemon=True).start()
    return None


def _search_path():
    h = _home()
    if WIN:
        dirs = [str(h / ".local" / "bin"), str(h / ".pi" / "agent" / "bin"), str(h / "bin")]
        for env_k, sub in (("APPDATA", "npm"), ("LOCALAPPDATA", "Programs")):
            v = os.environ.get(env_k)
            if v:
                dirs.append(os.path.join(v, sub))
        for raw in ((_login_path() or "").split(";"), os.environ.get("PATH", "").split(os.pathsep)):
            for p in raw:
                if p and p not in dirs:
                    dirs.append(p)
        return os.pathsep.join(dirs)
    dirs = [str(h / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", str(h / ".pi/agent/bin"), str(h / "bin"), "/usr/bin", "/bin"]
    nvm = h / ".nvm/versions/node"
    if nvm.is_dir():
        try:
            for p in sorted(nvm.glob("v*/bin"), reverse=True):
                dirs.append(str(p))
        except OSError:
            pass
    for p in ((_login_path() or "") + ":" + os.environ.get("PATH", "")).split(":"):
        if p and p not in dirs:
            dirs.append(p)
    return ":".join(dirs)


def _find_cmd(cmd, sp):
    if WIN:
        if "/" in cmd or "\\" in cmd or cmd.startswith("~"):
            p = _expand(cmd)
            return os.path.isfile(p)
        return bool(shutil.which(cmd, path=sp))
    if "/" in cmd or cmd.startswith("~"):
        p = _expand(cmd)
        return os.path.isfile(p) and os.access(p, os.X_OK)
    return bool(shutil.which(cmd, path=sp))


def public():
    """给网页的 agent 列表。"""
    import dsh as _dsh
    sp = _search_path()
    known = _login_path() is not None  # 还没查完用户的 PATH 时，不能断定没装
    out = []
    for a in _load()[0]:
        cmd_ok = _find_cmd(a["command"], sp)
        dir_ok = os.path.isdir(a["dir"])
        reasons = []
        if not cmd_ok:
            reasons.append(f"找不到命令 {a['command']}")
        if not dir_ok:
            reasons.append("目录不存在")
        zstd_ok = True
        if a["id"] == "dsh" and not _dsh.zstd_available():
            zstd_ok = False
            reasons.append("缺少 zstd（未找到 libzstd.dll）" if WIN else "缺少 zstd，运行 brew install zstd")
        out.append({
            "id": a["id"], "name": a["name"], "family": a["family"], "builtin": a["builtin"],
            "color": a["color"], "mark": a["mark"], "command": a["command"],
            "dir": _short(a["dir"]), "proxy": a["proxy"], "cmdset": a["id"] in CMD_SETTABLE, "has": cmd_ok or not known, "ok": cmd_ok and dir_ok and zstd_ok, "why": "；".join(reasons),
        })
    return out


def _suggest(cmd, raw_dir, model_val):
    hay = f"{raw_dir} {cmd} {model_val}"
    for rx, val in SUGGEST:
        if rx.search(hay):
            return val
    base = Path(cmd).name
    return base[:20], "#6b7280", (base[:1].upper() or "C")


def _make_id(base, used):
    clean = re.sub(r"[^a-z0-9_-]+", "-", base.lower()).strip("-_")[:26]
    if not clean or not clean[0].isalnum():
        clean = "c" + clean
    cand = clean
    n = 2
    while cand in used or not ID_RE.fullmatch(cand):
        cand = f"{clean[:26]}-{n}"
        n += 1
    return cand


def _expand_script_dir(val):
    """只展开 $HOME、${HOME} 和 ~；含其它未展开变量或命令替换则放弃。"""
    h = str(_home())
    if WIN:
        val = val.replace("%USERPROFILE%", h).replace("${HOME}", h).replace("$HOME", h)
        if val == "~":
            val = h
        elif val.startswith(("~/", "~\\")):
            val = h + "\\" + val[2:]
        if "$" in val or "`" in val or "%" in val:
            return ""
        return osapi.win_norm(val) if osapi.win_isabs(val) else ""
    val = val.replace("${HOME}", h).replace("$HOME", h)
    if val == "~":
        val = h
    elif val.startswith("~/"):
        val = h + val[1:]
    if "$" in val or "`" in val:
        return ""
    return val if os.path.isabs(val) else ""


def detect():
    """扫描常见 bin 目录里的套壳 Claude 启动脚本；只返回命令、目录与建议外观，绝不返回脚本内容或密钥。"""
    h = _home()
    if WIN:
        win_roots = [h / ".local/bin", h / "bin"]
        if os.environ.get("APPDATA"):
            win_roots.append(Path(os.environ["APPDATA"]) / "npm")
        roots = BIN_DIRS if BIN_DIRS is not None else tuple(win_roots)
        cur = _load()[0]
        used_ids = {a["id"] for a in cur}
        used_dirs = {(osapi.win_norm(os.path.realpath(a["dir"])) or os.path.realpath(a["dir"])).casefold() for a in cur}
        found, seen_cmd = [], set()
        for folder in roots:
            folder = Path(folder)
            if not osapi.win_plain(folder) or not folder.is_dir():
                continue
            try:
                entries = sorted(folder.iterdir(), key=lambda x: x.name)
            except OSError:
                continue
            for p in entries:
                low = p.name.lower()
                if "backup" in low or ".bak" in low or low in seen_cmd or p.suffix.lower() not in (".cmd", ".bat", ".ps1", ""):
                    continue
                try:
                    if not p.is_file() or p.stat().st_size >= 20480:
                        continue
                    text = p.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if "CLAUDE_CONFIG_DIR" not in text or not re.search(r"\bclaude\b", text, re.I):
                    continue
                m_dir = re.search(r'CLAUDE_CONFIG_DIR\s*=\s*(?:"([^"\r\n]+)"|\'([^\'\r\n]+)\'|([^\s;\r\n#&]+))', text)
                if not m_dir:
                    continue
                raw_dir = m_dir.group(1) or m_dir.group(2) or m_dir.group(3)
                exp_dir = _expand_script_dir(raw_dir)
                if not osapi.win_plain(exp_dir) or not os.path.isdir(exp_dir):
                    continue
                real_dir = (osapi.win_norm(os.path.realpath(exp_dir)) or os.path.realpath(exp_dir)).casefold()
                if real_dir in used_dirs:
                    continue
                m_mod = re.search(r'ANTHROPIC_MODEL\s*=\s*(?:"([^"\r\n]+)"|\'([^\'\r\n]+)\'|([^\s;\r\n#&]+))', text)
                model_val = (m_mod.group(1) or m_mod.group(2) or m_mod.group(3)) if m_mod else ""
                name, color, mark = _suggest(p.stem, exp_dir, model_val)
                aid = _make_id(p.stem, used_ids)
                used_ids.add(aid)
                used_dirs.add(real_dir)
                seen_cmd.add(low)
                found.append({"id": aid, "command": p.name, "dir": _short(exp_dir), "name": name, "color": color, "mark": mark})
        return found
    roots = BIN_DIRS if BIN_DIRS is not None else (h / ".local/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin"))
    cur = _load()[0]
    used_ids = {a["id"] for a in cur}
    used_dirs = {os.path.realpath(a["dir"]) for a in cur}
    found = []
    seen_cmd = set()
    for folder in roots:
        folder = Path(folder)
        if not folder.is_dir():
            continue
        try:
            entries = sorted(folder.iterdir(), key=lambda x: x.name)
        except OSError:
            continue
        for p in entries:
            low = p.name.lower()
            if "backup" in low or ".bak" in low or p.name in seen_cmd:
                continue
            try:
                if not p.is_file() or p.stat().st_size >= 20480:
                    continue
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            if "CLAUDE_CONFIG_DIR=" not in text:
                continue
            if not re.search(r"(?m)(?:^|[;&|]\s*|\s)exec\s+[^\n]*\bclaude\b", text):
                continue
            m_dir = re.search(r'CLAUDE_CONFIG_DIR=(?:"([^"\n]+)"|\'([^\'\n]+)\'|([^\s;\n#]+))', text)
            if not m_dir:
                continue
            raw_dir = m_dir.group(1) or m_dir.group(2) or m_dir.group(3)
            exp_dir = _expand_script_dir(raw_dir)
            if not exp_dir or not os.path.isdir(exp_dir):
                continue
            real_dir = os.path.realpath(exp_dir)
            if real_dir in used_dirs:
                continue
            m_mod = re.search(r'ANTHROPIC_MODEL=(?:"([^"\n]+)"|\'([^\'\n]+)\'|([^\s;\n#]+))', text)
            model_val = (m_mod.group(1) or m_mod.group(2) or m_mod.group(3)) if m_mod else ""
            name, color, mark = _suggest(p.name, exp_dir, model_val)
            aid = _make_id(p.name, used_ids)
            used_ids.add(aid)
            used_dirs.add(real_dir)
            seen_cmd.add(p.name)
            found.append({
                "id": aid, "command": p.name, "dir": _short(exp_dir),
                "name": name, "color": color, "mark": mark,
            })
    return found


def _read_raw_for_write():
    p = Path(FILE)
    if not p.exists():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise Problem(f"agents.json 已损坏，未作修改，请先修复：{e}")
    if not isinstance(d, dict):
        raise Problem("agents.json 格式不对，未作修改，请先修复")
    return d


def _write_raw(raw):
    p = Path(FILE)
    if WIN and not osapi.win_plain(p, fixed=True):
        raise Problem("配置文件路径无效")
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    if WIN:
        import tempfile
        fd, name = tempfile.mkstemp(dir=p.parent)
        tmp = Path(name)
    else:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False, indent=2)
            f.write("\n")
        if WIN:
            osapi.replace_retry(tmp, p)
        else:
            os.replace(tmp, p)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    invalidate()


def _existing_used(raw, skip_id=None):
    used_ids = set(BUILTIN_IDS)
    if WIN:
        used_dirs = {os.path.realpath(_home() / ".claude").casefold()}
    else:
        used_dirs = {os.path.realpath(_home() / ".claude")}
    for item in raw.get("agents") or []:
        if not isinstance(item, dict):
            continue
        aid = item.get("id")
        if aid == skip_id:
            continue
        if isinstance(aid, str):
            used_ids.add(aid)
        d = item.get("dir")
        if isinstance(d, str) and d.strip():
            if WIN:
                used_dirs.add(os.path.realpath(_expand(d.strip())).casefold())
            else:
                used_dirs.add(os.path.realpath(_expand(d.strip())))
    return used_ids, used_dirs


def save(item):
    """新增一条自定义套壳 Claude。"""
    if not isinstance(item, dict):
        raise Problem("请求无效")
    with _lock:
        raw = _read_raw_for_write()
        used_ids, used_dirs = _existing_used(raw)
        data = dict(item)
        data.setdefault("type", "claude")
        if not data.get("id"):
            seed = str(data.get("command") or data.get("name") or "claude-custom")
            data["id"] = _make_id(Path(seed).name, used_ids)
        if not data.get("mark") and isinstance(data.get("name"), str) and data["name"].strip():
            data["mark"] = data["name"].strip()[:1]
        a, _ = _validate_custom(data, used_ids, used_dirs, require_dir=True)
        entry = {
            "id": a["id"], "name": a["name"], "type": "claude",
            "command": a["command"], "dir": _short(a["dir"]),
            "color": a["color"], "mark": a["mark"],
        }
        if a["proxy"]:
            entry["proxy"] = a["proxy"]
        lst = list(raw.get("agents") or [])
        lst.append(entry)
        raw["agents"] = lst
        _write_raw(raw)
    return get(a["id"])


def edit(item):
    """编辑已登记的 agent；内置的只能改代理和命令，保留其它未知字段。"""
    if not isinstance(item, dict) or not isinstance(item.get("id"), str):
        raise Problem("请求无效")
    aid = item["id"]
    with _lock:
        raw = _read_raw_for_write()
        if aid in BUILTIN_IDS:
            proxy = _validate_proxy(item.get("proxy"))
            bmap = dict(raw.get("builtin") or {}) if isinstance(raw.get("builtin"), dict) else {}
            cur = dict(bmap.get(aid) or {}) if isinstance(bmap.get(aid), dict) else {}
            if proxy:
                cur["proxy"] = proxy
            else:
                cur.pop("proxy", None)
            if aid in CMD_SETTABLE and "command" in item:
                cmd = _validate_command(item["command"]) if item["command"] else ""
                if cmd and cmd != aid:
                    cur["command"] = cmd
                else:
                    cur.pop("command", None)  # 留空或填标准名都算标准命令
            if cur:
                bmap[aid] = cur
            else:
                bmap.pop(aid, None)
            if bmap:
                raw["builtin"] = bmap
            else:
                raw.pop("builtin", None)
            _write_raw(raw)
            return get(aid)
        lst = list(raw.get("agents") or [])
        idx = next((i for i, x in enumerate(lst) if isinstance(x, dict) and x.get("id") == aid), None)
        if idx is None:
            raise Problem("找不到这个 Agent")
        used_ids, used_dirs = _existing_used(raw, skip_id=aid)
        merged = dict(lst[idx])
        for k in ("name", "command", "dir", "color", "mark", "proxy"):
            if k in item:
                merged[k] = item[k]
        merged["id"] = aid
        merged["type"] = "claude"
        a, _ = _validate_custom(merged, used_ids, used_dirs, require_dir=True)
        merged.update(name=a["name"], command=a["command"], dir=_short(a["dir"]), color=a["color"], mark=a["mark"])
        if a["proxy"]:
            merged["proxy"] = a["proxy"]
        else:
            merged.pop("proxy", None)
        lst[idx] = merged
        raw["agents"] = lst
        _write_raw(raw)
    return get(aid)


def remove(aid):
    """从配置里移除自定义 agent（不删磁盘上的对话文件）。"""
    if not isinstance(aid, str):
        raise Problem("请求无效")
    if aid in BUILTIN_IDS:
        raise Problem("内置工具不能移除")
    with _lock:
        raw = _read_raw_for_write()
        lst = list(raw.get("agents") or [])
        kept = [x for x in lst if not (isinstance(x, dict) and x.get("id") == aid)]
        if len(kept) == len(lst):
            raise Problem("找不到这个 Agent")
        raw["agents"] = kept
        _write_raw(raw)
    return True
