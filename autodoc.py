"""文档自动执行：监听开启了自动执行的文档，防抖 + 增量 Diff + 复用会话，稳定且省 token。"""
import difflib, hashlib, json, os, re, threading, time, traceback
from pathlib import Path
import docs

CONFIG = docs.ROOT / "auto.json"
DEBOUNCE_CHOICES = (10, 30, 60, 300, 600)
DEFAULT_DEBOUNCE = 10
MIN_DEBOUNCE = 3
MAX_DEBOUNCE = 86400
MAX_FAILS = 3
MAX_PROMPT_LEN = 4000

DONE_RE = re.compile(r"^\s*[-*+]\s+\[[xX]\]")
EMPTY_TASK_RE = re.compile(r"^\s*[-*+]\s+\[\s*\]\s*$")
TASK_PREFIX_RE = re.compile(r"^\s*[-*+]\s+\[\s*[xX ]?\s*\]\s*")
AI_NOTE_RE = re.compile(r"^\s*>\s*(?:🤖|(?:\*\*)?AI(?:\*\*)?[：:]|\[AI\])")
DECOR_RE = re.compile(r"^\s*(?:[-*_]{3,}|#{1,6})\s*$")
IMG_REF_RE = re.compile(r"!\[[^\]\n]*\]\((images/[\w-]+\.(?:png|jpe?g|gif|webp))\)")
INLINE_HTML_RE = re.compile(r"</?(?:span|u)\b[^>]*>|\*\*|~~|`")

_lock = threading.Lock()
_configs = {}  # doc_id -> dict
_rt = {}       # doc_id -> runtime dict
_loaded = False
_started = False
_hooks = None
_wake = threading.Event()


class Problem(Exception):
    pass


def _sha(text):
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _norm_lines(text):
    return [(x.rstrip()) for x in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]


def _is_ignorable_line(line):
    s = (line or "").strip()
    if not s:
        return True
    if DONE_RE.match(line):
        return True
    if AI_NOTE_RE.match(line):
        return True
    if EMPTY_TASK_RE.match(line):
        return True
    if DECOR_RE.match(line):
        return True
    return False


def _core(line):
    return re.sub(r"\s+", "", TASK_PREFIX_RE.sub("", line or ""))


def extract_changes(old_text, new_text):
    """提取新增或修改的未完成内容，自动过滤仅勾选 [x]、空行、空任务和纯删除，防止自触发与浪费 token。"""
    old_lines = _norm_lines(old_text)
    new_lines = _norm_lines(new_text)
    if old_lines == new_lines:
        return []
    old_nonempty = [l for l in old_lines if l.strip()]
    sm = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    items = []
    seen = set()
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag not in ("insert", "replace"):
            continue
        old_chunk = old_lines[i1:i2]
        old_chunk_cores = {re.sub(r"\s+", "", l) for l in old_chunk if l.strip()}
        for idx in range(j1, j2):
            line = new_lines[idx]
            if _is_ignorable_line(line):
                continue
            # 文档原本已有内容时，仅微调第 1 行纯标题不触发执行
            if idx == 0 and len(old_nonempty) >= 2 and not TASK_PREFIX_RE.match(line) and not IMG_REF_RE.search(line):
                if j2 - j1 == 1 and i1 == 0 and i2 >= 1:
                    continue
            compact = re.sub(r"\s+", "", line)
            if compact in old_chunk_cores:
                continue
            key = (idx, line.strip())
            if key not in seen:
                seen.add(key)
                items.append(line.strip())
    return items


def extract_uncompleted(text):
    """全量提取文档里尚未完成的实质行（跳过首行纯标题、空行与已勾掉的 [x] 项）。"""
    lines = _norm_lines(text)
    items = []
    for idx, line in enumerate(lines):
        if _is_ignorable_line(line):
            continue
        if idx == 0 and not TASK_PREFIX_RE.match(line) and not IMG_REF_RE.search(line) and len(lines) > 1:
            continue
        items.append(line.strip())
    return items


def _resolve_images(items):
    paths = []
    seen = set()
    for line in items:
        for rel in IMG_REF_RE.findall(line):
            p = str((docs.ROOT / rel).resolve())
            if p not in seen and os.path.isfile(p):
                seen.add(p)
                paths.append(p)
    return paths


def _tick_rule(title, doc_path):
    name = os.path.basename(doc_path)
    return (
        f"《{title}》（{name}）里的事，每做完一条就回文档里勾掉："
        "把那一条的“- [ ]”改成“- [x]”，没写成任务的，在那一行开头加上“- [x] ”。"
        "每勾掉一条后，在它紧接着的下一行补一条简短记录（必须用“> 🤖 ”开头，与我写的内容区分开）："
        "如果是 bug 简写原因和改法；如果是新增功能，不需要写原因，只简写怎么改的。没做完的不要勾，其他内容不要动。"
    )


def _clean_prompt(val):
    return str(val or "").strip()[:MAX_PROMPT_LEN]


def build_prompt(title, doc_path, items, diff_mode=True, full_recheck=False, tick=True, custom_prompt=""):
    """构造紧凑提示词：增量模式只发变动行与绝对路径，减少重复读文档的 token 消耗。"""
    parts = []
    use_diff = diff_mode and not full_recheck and bool(items) and len(items) <= 40
    if use_diff:
        body = "\n".join(items)
        parts.append(
            f"《{title}》（{doc_path}）新增/修改了以下内容，请直接完成（如缺少上下文再读取原文档）：\n\n{body}"
        )
        imgs = _resolve_images(items)
        if imgs:
            parts.append("相关图片：\n" + "\n".join(imgs))
    else:
        parts.append(f"《{title}》（{doc_path}）更新了，请阅读文档并完成新增的和还没做完的内容。")
    extra = _clean_prompt(custom_prompt)
    if extra:
        parts.append(f"额外要求：\n{extra}")
    if tick:
        parts.append(_tick_rule(title, doc_path))
    return "\n\n".join(parts)


def _doc_title(text):
    for line in (text or "").split("\n"):
        cleaned = INLINE_HTML_RE.sub("", docs.REF.sub("", line))
        cleaned = re.sub(r"^\s*(#+|[-*+>]|\d+\.)\s+(\[[ xX]\]\s+)?", "", cleaned).strip()
        if cleaned:
            return cleaned[:60]
    return "无标题"


def _clean_entry(raw):
    if not isinstance(raw, dict):
        return None
    agent = str(raw.get("agent") or "").strip()
    if not agent:
        return None
    debounce = raw.get("debounce", DEFAULT_DEBOUNCE)
    try:
        debounce = int(debounce)
    except (TypeError, ValueError):
        debounce = DEFAULT_DEBOUNCE
    debounce = max(MIN_DEBOUNCE, min(MAX_DEBOUNCE, debounce))
    return {
        "enabled": bool(raw.get("enabled")),
        "agent": agent,
        "cwd": str(raw.get("cwd") or "").strip(),
        "sid": str(raw.get("sid") or "").strip(),
        "model": str(raw.get("model") or "").strip(),
        "effort": str(raw.get("effort") or "").strip(),
        "debounce": debounce,
        "tick": raw.get("tick", True) is not False,
        "diff_mode": raw.get("diff_mode", True) is not False,
        "skip": raw.get("skip", True) is not False,
        "prompt": _clean_prompt(raw.get("prompt")),
        "baseline_text": str(raw.get("baseline_text") or ""),
        "baseline_hash": str(raw.get("baseline_hash") or ""),
        "baseline_mtime_ns": int(raw.get("baseline_mtime_ns") or 0),
        "last_run_at": float(raw.get("last_run_at") or 0.0),
        "last_error": str(raw.get("last_error") or ""),
        "fail_count": int(raw.get("fail_count") or 0),
        "runs": int(raw.get("runs") or 0),
    }


def _load_locked():
    global _loaded
    if _loaded:
        return
    _loaded = True
    _configs.clear()
    if CONFIG.exists():
        try:
            raw = json.loads(CONFIG.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for doc_id, val in raw.items():
                    if isinstance(doc_id, str) and docs.ID.fullmatch(doc_id):
                        clean = _clean_entry(val)
                        if clean:
                            _configs[doc_id] = clean
        except (OSError, ValueError):
            pass


def _save_locked():
    docs.ROOT.mkdir(mode=0o700, exist_ok=True)
    docs.write(CONFIG, json.dumps(_configs, ensure_ascii=False))


def _stat_read(doc_id):
    p = docs.file(doc_id)
    st = p.stat()
    text = p.read_text(encoding="utf-8", errors="replace")
    return p, st.st_mtime_ns, text


def _runtime(doc_id):
    return _rt.setdefault(doc_id, {
        "pending_hash": "",
        "pending_items": [],
        "last_change_at": 0.0,
        "waiting_idle": False,
        "was_busy": False,
        "dispatching": False,
        "force_now": False,
        "force_full": False,
        "session_busy": False,
    })


def _clear_pending(rt):
    rt["pending_hash"] = ""
    rt["pending_items"] = []
    rt["last_change_at"] = 0.0
    rt["waiting_idle"] = False
    rt["force_now"] = False
    rt["force_full"] = False


def summaries():
    """给 /api/list 返回每篇文档的自动执行状态摘要（不含大块 baseline_text）。"""
    now = time.time()
    out = {}
    with _lock:
        _load_locked()
        for doc_id, cfg in _configs.items():
            rt = _rt.get(doc_id) or {}
            state = "off"
            wait_left = 0
            pending_count = len(rt.get("pending_items") or ())
            if cfg["enabled"]:
                if rt.get("dispatching") or rt.get("session_busy"):
                    state = "waiting" if pending_count else "running"
                elif cfg.get("last_error"):
                    state = "error"
                elif pending_count:
                    left = cfg["debounce"] - (now - float(rt.get("last_change_at") or now))
                    wait_left = max(0, int(round(left)))
                    state = "countdown"
                else:
                    state = "idle"
            elif cfg.get("last_error"):
                state = "error"
            out[doc_id] = {
                "enabled": cfg["enabled"],
                "agent": cfg["agent"],
                "cwd": cfg["cwd"],
                "sid": cfg["sid"],
                "model": cfg["model"],
                "effort": cfg["effort"],
                "debounce": cfg["debounce"],
                "tick": cfg["tick"],
                "diff_mode": cfg["diff_mode"],
                "skip": cfg["skip"],
                "prompt": cfg.get("prompt") or "",
                "state": state,
                "wait_left": wait_left,
                "pending_count": pending_count,
                "runs": cfg["runs"],
                "last_run_at": cfg["last_run_at"],
                "last_error": cfg["last_error"],
            }
    return out


def notify_user_save(doc_id):
    """用户在网页保存文档时立即唤醒监听线程，及时重置防抖倒计时。"""
    if not doc_id:
        return
    with _lock:
        _load_locked()
        cfg = _configs.get(doc_id)
        if not cfg or not cfg.get("enabled"):
            return
        rt = _runtime(doc_id)
        rt["last_change_at"] = time.time()
        if cfg.get("last_error"):
            cfg["last_error"] = ""
            cfg["fail_count"] = 0
    _wake.set()


def remove(doc_id):
    with _lock:
        _load_locked()
        removed = _configs.pop(doc_id, None)
        _rt.pop(doc_id, None)
        if removed is not None:
            _save_locked()


def configure(d):
    """POST /api/doc-auto 处理入口。"""
    doc_id = str(d.get("id") or "").strip()
    if not docs.ID.fullmatch(doc_id):
        raise Problem("文档编号无效")
    try:
        p, mtime_ns, cur_text = _stat_read(doc_id)
    except (docs.Missing, OSError):
        raise Problem("找不到这篇文档，可能已被删除")

    do = str(d.get("do") or "set").strip()
    if do == "stop":
        with _lock:
            _load_locked()
            cfg = _configs.get(doc_id)
            if cfg:
                cfg["enabled"] = False
                cfg["last_error"] = ""
                cfg["fail_count"] = 0
                _clear_pending(_runtime(doc_id))
                _save_locked()
        return {"message": "已关闭自动执行", "auto": summaries().get(doc_id)}

    if do == "skip":
        with _lock:
            _load_locked()
            cfg = _configs.get(doc_id)
            if not cfg:
                raise Problem("这篇文档还没配置自动执行")
            cfg["baseline_text"] = cur_text
            cfg["baseline_hash"] = _sha(cur_text)
            cfg["baseline_mtime_ns"] = mtime_ns
            cfg["last_error"] = ""
            cfg["fail_count"] = 0
            _clear_pending(_runtime(doc_id))
            _save_locked()
        return {"message": "已跳过本次变更", "auto": summaries().get(doc_id)}

    if do == "run":
        with _lock:
            _load_locked()
            cfg = _configs.get(doc_id)
            if not cfg:
                raise Problem("请先配置并开启自动执行")
            if d.get("full") is True and not extract_changes(cfg.get("baseline_text", ""), cur_text) and not extract_uncompleted(cur_text):
                raise Problem("这篇文档里目前没有未完成的内容")
            if not cfg["enabled"]:
                cfg["enabled"] = True
            cfg["last_error"] = ""
            cfg["fail_count"] = 0
            rt = _runtime(doc_id)
            rt["force_now"] = True
            rt["force_full"] = d.get("full") is True
            _save_locked()
        _wake.set()
        return {"message": "已触发立即执行", "auto": summaries().get(doc_id)}

    if do != "set":
        raise Problem("请求无效")

    enabled = d.get("enabled") is True
    agent = str(d.get("agent") or "").strip()
    cwd = os.path.expanduser(str(d.get("cwd") or "").strip())
    sid = str(d.get("sid") or "").strip()
    if enabled:
        if not agent or (_hooks and not _hooks["has_agent"](agent)):
            raise Problem("请选择一个可用的 Agent")
        if not cwd or not os.path.isdir(cwd):
            raise Problem("工作目录不存在：" + (cwd or "未选择"))

    debounce = d.get("debounce", DEFAULT_DEBOUNCE)
    try:
        debounce = max(MIN_DEBOUNCE, min(MAX_DEBOUNCE, int(debounce)))
    except (TypeError, ValueError):
        debounce = DEFAULT_DEBOUNCE

    run_now = d.get("run_now") is True
    with _lock:
        _load_locked()
        prev = _configs.get(doc_id)
        was_enabled = bool(prev and prev.get("enabled"))
        prev_agent = prev.get("agent") if prev else ""
        # 切换了 Agent 且没显式指定 sid 时，清除旧会话绑定以新 Agent 开新对话
        if prev and prev_agent != agent and sid == (prev.get("sid") or ""):
            sid = ""
        cfg = {
            "enabled": enabled,
            "agent": agent or (prev_agent if prev else "claude"),
            "cwd": cwd or (prev.get("cwd") if prev else ""),
            "sid": sid,
            "model": str(d.get("model") or "").strip(),
            "effort": str(d.get("effort") or "").strip(),
            "debounce": debounce,
            "tick": d.get("tick", True) is not False,
            "diff_mode": d.get("diff_mode", True) is not False,
            "skip": d.get("skip", True) is not False,
            "prompt": _clean_prompt(d.get("prompt")) if "prompt" in d else (prev.get("prompt", "") if prev else ""),
            "baseline_text": prev.get("baseline_text", "") if (prev and was_enabled and not run_now) else cur_text,
            "baseline_hash": prev.get("baseline_hash", "") if (prev and was_enabled and not run_now) else _sha(cur_text),
            "baseline_mtime_ns": prev.get("baseline_mtime_ns", 0) if (prev and was_enabled and not run_now) else mtime_ns,
            "last_run_at": prev.get("last_run_at", 0.0) if prev else 0.0,
            "last_error": "",
            "fail_count": 0,
            "runs": prev.get("runs", 0) if prev else 0,
        }
        _configs[doc_id] = cfg
        rt = _runtime(doc_id)
        _clear_pending(rt)
        if enabled and run_now:
            rt["force_now"] = True
            rt["force_full"] = True
        _save_locked()
    if enabled:
        _wake.set()
    msg = ("已开启自动执行并立即开始" if run_now else "已开启自动执行") if enabled else "已关闭自动执行"
    return {"message": msg, "auto": summaries().get(doc_id)}


def _step_one(doc_id):
    with _lock:
        _load_locked()
        cfg = dict(_configs.get(doc_id) or {})
        if not cfg or not cfg.get("enabled"):
            return
        rt = _runtime(doc_id)
        if rt["dispatching"]:
            return
        sid = cfg.get("sid") or ""
        agent = cfg.get("agent") or "claude"

    # 1. 文档是否仍存在
    try:
        p, mtime_ns, cur_text = _stat_read(doc_id)
    except (docs.Missing, OSError):
        remove(doc_id)
        return

    # 2. 解析占位 sid -> 真实 sid（Codex / Agy / DSH 新对话会换真实编号）
    if sid and _hooks:
        real_sid = _hooks["resolve_sid"](sid)
        if real_sid and real_sid != sid:
            with _lock:
                if doc_id in _configs and _configs[doc_id].get("sid") == sid:
                    _configs[doc_id]["sid"] = real_sid
                    _save_locked()
            sid = real_sid

    # 3. 检查绑定会话是否正忙
    busy = bool(sid and _hooks and _hooks["is_busy"](sid, agent))
    now = time.time()
    cur_hash = _sha(cur_text)

    dispatch_args = None
    with _lock:
        live_cfg = _configs.get(doc_id)
        if not live_cfg or not live_cfg.get("enabled"):
            return
        rt = _runtime(doc_id)
        rt["session_busy"] = busy

        if busy:
            rt["was_busy"] = True
            if cur_hash != live_cfg["baseline_hash"]:
                items = extract_changes(live_cfg["baseline_text"], cur_text)
                if items:
                    if cur_hash != rt["pending_hash"]:
                        rt["pending_hash"] = cur_hash
                        rt["pending_items"] = items
                        rt["last_change_at"] = now
                    rt["waiting_idle"] = True
                else:
                    # 只有勾选/删除，等空闲后刷新基线
                    rt["pending_items"] = []
                    rt["waiting_idle"] = False
            return

        # 刚刚从 busy -> idle：先把 AI 自己勾掉 [x] 产生的变动吸收进基线，防止自触发循环
        if rt["was_busy"]:
            rt["was_busy"] = False
            if cur_hash != live_cfg["baseline_hash"]:
                items_after = extract_changes(live_cfg["baseline_text"], cur_text)
                if not items_after:
                    live_cfg["baseline_text"] = cur_text
                    live_cfg["baseline_hash"] = cur_hash
                    live_cfg["baseline_mtime_ns"] = mtime_ns
                    _clear_pending(rt)
                    _save_locked()
                    return

        force_now = rt["force_now"]
        force_full = rt["force_full"]

        if not force_now:
            if mtime_ns == live_cfg["baseline_mtime_ns"] and cur_hash == live_cfg["baseline_hash"]:
                if rt["pending_items"]:
                    _clear_pending(rt)
                return
            if cur_hash == live_cfg["baseline_hash"]:
                live_cfg["baseline_mtime_ns"] = mtime_ns
                if rt["pending_items"]:
                    _clear_pending(rt)
                _save_locked()
                return
            items = extract_changes(live_cfg["baseline_text"], cur_text)
            if not items:
                # 仅勾掉 [x]、空行或删减，不消耗任何 token，静默推进基线
                live_cfg["baseline_text"] = cur_text
                live_cfg["baseline_hash"] = cur_hash
                live_cfg["baseline_mtime_ns"] = mtime_ns
                _clear_pending(rt)
                _save_locked()
                return
            if cur_hash != rt["pending_hash"]:
                rt["pending_hash"] = cur_hash
                rt["pending_items"] = items
                rt["last_change_at"] = now
                rt["waiting_idle"] = False
                if live_cfg.get("last_error"):
                    live_cfg["last_error"] = ""
                    live_cfg["fail_count"] = 0
                return
            if now - rt["last_change_at"] < live_cfg["debounce"]:
                return
            full_recheck = False
        else:
            items = extract_changes(live_cfg["baseline_text"], cur_text)
            full_recheck = force_full or not items
            if full_recheck and not items:
                items = extract_uncompleted(cur_text)
                if not items:
                    live_cfg["baseline_text"] = cur_text
                    live_cfg["baseline_hash"] = cur_hash
                    live_cfg["baseline_mtime_ns"] = mtime_ns
                    _clear_pending(rt)
                    _save_locked()
                    return

        # 锁定派发，避免重复进入
        rt["dispatching"] = True
        rt["force_now"] = False
        rt["force_full"] = False
        title = _doc_title(cur_text)
        prompt = build_prompt(
            title,
            str(p),
            items,
            diff_mode=live_cfg["diff_mode"],
            full_recheck=full_recheck,
            tick=live_cfg["tick"],
            custom_prompt=live_cfg.get("prompt") or "",
        )
        dispatch_args = (dict(live_cfg), str(p), title, prompt, cur_text, cur_hash, mtime_ns)

    # 4. 锁外执行派发
    if not dispatch_args or not _hooks:
        return
    cfg_snap, doc_path, title, prompt, snap_text, snap_hash, snap_mtime = dispatch_args
    try:
        new_sid = _hooks["dispatch"](cfg_snap, doc_id, doc_path, title, prompt)
    except Exception as e:
        err = str(e) or "自动执行失败"
        with _lock:
            live_cfg = _configs.get(doc_id)
            rt = _runtime(doc_id)
            rt["dispatching"] = False
            _clear_pending(rt)
            if live_cfg:
                live_cfg["last_error"] = err
                live_cfg["fail_count"] = int(live_cfg.get("fail_count") or 0) + 1
                # 推进基线防止无限重试同一改动；下次编辑或点“重试”再触发
                live_cfg["baseline_text"] = snap_text
                live_cfg["baseline_hash"] = snap_hash
                live_cfg["baseline_mtime_ns"] = snap_mtime
                if live_cfg["fail_count"] >= MAX_FAILS:
                    live_cfg["enabled"] = False
                    live_cfg["last_error"] = f"{err}（连续失败 {MAX_FAILS} 次，已自动暂停）"
                _save_locked()
        return

    with _lock:
        live_cfg = _configs.get(doc_id)
        rt = _runtime(doc_id)
        rt["dispatching"] = False
        _clear_pending(rt)
        if live_cfg:
            if new_sid:
                live_cfg["sid"] = new_sid
            live_cfg["baseline_text"] = snap_text
            live_cfg["baseline_hash"] = snap_hash
            live_cfg["baseline_mtime_ns"] = snap_mtime
            live_cfg["last_run_at"] = time.time()
            live_cfg["runs"] = int(live_cfg.get("runs") or 0) + 1
            live_cfg["last_error"] = ""
            live_cfg["fail_count"] = 0
            rt["was_busy"] = True
            rt["session_busy"] = True
            _save_locked()


def start(hooks):
    """启动后台监听线程（仅在 server.py 启动时调用一次）。"""
    global _started, _hooks
    _hooks = hooks
    if _started:
        return
    _started = True

    def loop():
        while True:
            _wake.wait(1.0)
            _wake.clear()
            with _lock:
                _load_locked()
                active_ids = [k for k, v in _configs.items() if v.get("enabled")]
            for doc_id in active_ids:
                try:
                    _step_one(doc_id)
                except Exception:
                    traceback.print_exc()

    threading.Thread(target=loop, name="autodoc", daemon=True).start()
