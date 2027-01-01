#!/usr/bin/env python3
"""DeepSeek Harness (dsh) 终端客户端：通过 ACP (stdio JSON-RPC) 对话，单线程 selectors 主循环，仅用标准库。"""
import codecs, collections, errno, json, os, re, selectors, shlex, shutil, signal, subprocess, sys, time, unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIN = sys.platform == "win32"
if WIN:
    if __name__ == "__main__": sys.path.insert(0, str(HERE))
    import conpty, plat, queue, threading
else:
    import termios, tty
HOME = Path.home()

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
ANSI_RE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b\[[0-9;?<>!=]*[ -/]*[@-~]"
    r"|\x1b[P_^X][^\x1b]*\x1b\\"
    r"|\x1b[@-Z\\-_]"
)
CTRL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
SECRET_SK_RE = re.compile(r"sk-[A-Za-z0-9_-]{6,}")
SECRET_ENV_RE = re.compile(r"(DEEPSEEK_API_KEY\s*=\s*)\S+")

TOOLS = {
    "read": "读取", "write": "写入", "edit": "修改", "apply_patch": "应用补丁",
    "bash": "运行命令", "read_image": "查看图片", "skill": "使用技能",
    "ask_user_question": "提问", "todo_write": "更新待办",
    "web_search": "搜索网页", "web_fetch": "打开网页", "present": "展示结果",
    "job_output": "查看后台任务", "job_kill": "停止后台任务", "job_list": "列后台任务",
    "create_goal": "创建目标", "update_goal": "更新目标", "get_goal": "查看目标",
    "send_message": "发送消息", "grep": "搜索", "find": "搜索", "ls": "列目录",
}
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
GRAY = "\x1b[90m"
RED = "\x1b[31m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
RESET = "\x1b[0m"


def sanitize(text, single_line=False):
    """滤掉所有控制字符与终端转义序列，防止模型输出或文件名破坏终端画面。"""
    if not isinstance(text, str):
        text = str(text or "")
    s = ANSI_RE.sub("", text)
    s = s.replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    s = CTRL_RE.sub("", s)
    if single_line:
        s = re.sub(r"\s+", " ", s).strip()
    return s


def redact(text):
    s = sanitize(text)
    s = SECRET_SK_RE.sub("sk-***", s)
    s = SECRET_ENV_RE.sub(r"\1***", s)
    return s


def char_width(ch):
    if not ch or ch == "\n":
        return 0
    if ord(ch) < 32 or ord(ch) == 127:
        return 0
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def display_width(text):
    return sum(char_width(c) for c in text)


def clip(text, width):
    """按显示宽度截断，保证只占一行。"""
    if display_width(text) <= width:
        return text
    out, w = [], 0
    for ch in text:
        w += char_width(ch)
        if w > width - 1:
            break
        out.append(ch)
    return "".join(out) + "…"


def short_path(p):
    s, h = str(p), str(HOME)
    if s == h:
        return "~"
    if s.startswith(h + "/"):
        return "~" + s[len(h):]
    return s


def bare_uuid(sid):
    if not sid:
        return ""
    m = UUID_RE.search(str(sid))
    return m.group(0).lower() if m else str(sid)


def short_model_name(val, models=()):
    for m in models:
        if m.get("id") == val:
            return m.get("name") or val
    if isinstance(val, str) and val.startswith("["):
        try:
            arr = json.loads(val)
            if isinstance(arr, list) and len(arr) >= 2:
                return str(arr[1])
        except ValueError:
            pass
    return str(val or "")


def tool_display(name, raw_input):
    name = str(name or "")
    if name.startswith("mcp__"):
        label = " · ".join(name.split("__")[1:])
    else:
        label = TOOLS.get(name, name or "工具")
    args = raw_input
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except ValueError:
            args = {}
    detail = ""
    if isinstance(args, dict):
        for k in ("command", "file_path", "path", "pattern", "query", "url", "skill", "description", "title"):
            v = args.get(k)
            if isinstance(v, str) and v.strip():
                detail = v.strip()
                break
    return sanitize(label, single_line=True), sanitize(detail.replace(str(HOME), "~"), single_line=True)[:160]


def atomic_write_json(path, data):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def find_dsh_cmd():
    override = os.environ.get("CCDESK_DSH_CMD")
    if override:
        override = override.strip()
        if override.startswith("["):
            try:
                parsed = json.loads(override)
                if isinstance(parsed, list) and parsed:
                    return [str(x) for x in parsed]
            except ValueError:
                pass
        return shlex.split(override)
    if WIN: return ["dsh", "--profile", "acp"]
    dirs = [str(HOME / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]
    for p in os.environ.get("PATH", "").split(":"):
        if p and p not in dirs:
            dirs.append(p)
    found = shutil.which("dsh", path=":".join(dirs))
    if not found:
        return None
    return [found, "--profile", "acp"]


def parse_args(argv):
    resume = ""
    model = ""
    effort = ""
    skip = False
    first = ""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            first = " ".join(argv[i + 1:]).strip()
            break
        elif a == "--resume" and i + 1 < len(argv):
            resume = argv[i + 1]
            i += 2
        elif a.startswith("--resume="):
            resume = a.split("=", 1)[1]
            i += 1
        elif a == "--model" and i + 1 < len(argv):
            model = argv[i + 1]
            i += 2
        elif a.startswith("--model="):
            model = a.split("=", 1)[1]
            i += 1
        elif a == "--effort" and i + 1 < len(argv):
            effort = argv[i + 1]
            i += 2
        elif a.startswith("--effort="):
            effort = a.split("=", 1)[1]
            i += 1
        elif a == "--skip":
            skip = True
            i += 1
        elif a in ("-h", "--help"):
            print("用法：dshcli.py [--resume <编号>] [--model <模型>] [--effort <等级>] [--skip] [-- 第一句话]")
            sys.exit(0)
        else:
            # 未带 -- 的剩余参数视为第一句话
            first = " ".join(argv[i:]).strip()
            break
    return resume, model, skip, first, effort


class DshClient:
    def __init__(self, resume="", model="", skip=False, first="", effort=""):
        self.cwd = os.getcwd()
        self.resume_target = resume
        self.want_model = model
        self.want_effort = effort
        self.skip = skip
        self.look = False
        self.first_prompt = first

        self.pid = os.getpid()
        run_env = os.environ.get("CCDESK_DSH_RUN")
        self.run_dir = Path(run_env) if run_env else HERE / "dshlog" / "run"
        self.run_file = self.run_dir / f"{self.pid}.json"
        mod_env = os.environ.get("CCDESK_DSH_MODELS")
        self.models_file = Path(mod_env) if mod_env else HERE / "dshlog" / "models.json"

        self.sel = selectors.DefaultSelector()
        self.proc = None
        self.stdout_buf = bytearray()
        self.stderr_buf = bytearray()
        self.stderr_tail = collections.deque(maxlen=40)

        self.req_id = 0
        self.pending = {}  # id -> method_tag
        self.session_id = bare_uuid(resume) if resume else ""
        self.real_id = resume
        self.status = "starting"  # starting | idle | busy | waiting | disconnected
        self.model = ""
        self.effort = ""
        self.models = []
        self.efforts = []
        self.used = 0
        self.size = 0
        self.now = "正在启动"
        self.ask = None
        self.ask_req = None  # {"id": rpc_id, "allow": opt, "reject": opt}
        self.ask_more = collections.deque()  # 正在确认一个时又来的，一个个问
        self.tool_calls = {}  # toolCallId -> {"title": ..., "rawInput": ...}
        self.started_at = time.time()

        self.queue = collections.deque()
        self.took = None  # 最近一次按“上”取回的排队消息：[时间, [正文…]]，网页撤回时核对用
        self.busy_since = 0.0
        self.spin_idx = 0
        self.last_spin_draw = 0.0
        self.thought_lines = 0
        self.thought_truncated = False
        self.in_thought = False
        self.in_message = False
        self.header_shown = False

        # 终端与输入编辑状态
        self.is_tty = os.isatty(0) and os.isatty(1)
        self.orig_termios = None
        self.cols = 80
        self.buf = []          # 字符列表
        self.cursor = 0
        self.history = []
        self.hist_idx = 0
        self.hist_draft = ""
        self.in_paste = False
        self.esc_buf = b""
        self.esc_time = 0.0
        self.utf8 = codecs.getincrementaldecoder("utf-8")("replace")
        self.last_ctrl_c = 0.0
        self.prompt_drawn = False
        self.prompt_rows = 1
        self.prompt_cursor_row = 0
        self.status_drawn = False

        self.running = True
        self.sig_stop = 0
        self.sig_r = -1
        self.sig_w = -1

    # ---------- 登记文件与 models.json ----------

    def _write_reg(self):
        data = {
            "pid": self.pid,
            "sessionId": self.session_id,
            "realId": self.real_id,
            "cwd": self.cwd,
            "status": "idle" if self.status == "disconnected" else self.status,
            "model": self.model,
            "effort": self.effort,
            "used": self.used,
            "size": self.size,
            "now": self.now,
            "ask": self.ask,
            "at": self.started_at,
            "queue": list(self.queue),
            "took": self.took,
        }
        try:
            atomic_write_json(self.run_file, data)
        except OSError:
            pass

    def _remove_reg(self):
        try:
            self.run_file.unlink()
        except OSError:
            pass

    def _apply_config_options(self, options, fresh=False):
        if not isinstance(options, list):
            return
        changed = False
        for opt in options:
            if not isinstance(opt, dict):
                continue
            cid = opt.get("id")
            if cid == "model":
                if opt.get("currentValue") is not None:
                    self.model = str(opt["currentValue"])
                parsed = []
                for entry in opt.get("options") or ():
                    if not isinstance(entry, dict):
                        continue
                    if isinstance(entry.get("options"), list):
                        gname = str(entry.get("name") or entry.get("group") or "")
                        for sub in entry["options"]:
                            if isinstance(sub, dict) and sub.get("value"):
                                parsed.append({
                                    "id": str(sub["value"]),
                                    "name": str(sub.get("name") or sub["value"]),
                                    "group": gname,
                                    "description": str(sub.get("description") or ""),
                                })
                    elif entry.get("value"):
                        parsed.append({
                            "id": str(entry["value"]),
                            "name": str(entry.get("name") or entry["value"]),
                            "group": "",
                            "description": str(entry.get("description") or ""),
                        })
                if parsed:
                    self.models = parsed
                    changed = True
            elif cid == "reasoning_effort":
                if opt.get("currentValue") is not None:
                    self.effort = str(opt["currentValue"])
                parsed = []
                for entry in opt.get("options") or ():
                    if isinstance(entry, dict) and entry.get("value"):
                        parsed.append({
                            "id": str(entry["value"]),
                            "name": str(entry.get("name") or entry["value"]),
                        })
                if parsed:
                    self.efforts = parsed
                    changed = True
        if changed:
            try:
                old = json.loads(self.models_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                old = {}
            old = old if isinstance(old, dict) else {}
            try:
                atomic_write_json(self.models_file, {
                    "models": self.models or old.get("models") or [],
                    "default": self.model if fresh else old.get("default") or "",
                    "efforts": self.efforts or old.get("efforts") or [],
                    "defaultEffort": self.effort if fresh else old.get("defaultEffort") or "",
                })
            except OSError:
                pass
        self._write_reg()

    # ---------- 终端输出 ----------

    def _raw_write(self, s):
        data = s.encode("utf-8", "replace")
        if WIN: return self.console.write(data)
        while data:
            try:
                n = os.write(1, data)
                if n <= 0:
                    break
                data = data[n:]
            except BlockingIOError:
                time.sleep(0.005)
            except OSError:
                break

    def _update_cols(self):
        try:
            self.cols = max(20, shutil.get_terminal_size((80, 24)).columns)
        except OSError:
            self.cols = 80

    def _clear_bottom(self):
        if self.prompt_drawn:
            # 回到输入块首行并清屏至底部
            if self.prompt_cursor_row > 0:
                self._raw_write(f"\x1b[{self.prompt_cursor_row}A")
            self._raw_write("\r\x1b[J")
            self.prompt_drawn = False
            self.prompt_rows = 1
            self.prompt_cursor_row = 0
        elif self.status_drawn:
            self._raw_write("\r\x1b[2K")
            self.status_drawn = False

    def _finish_stream_block(self):
        if self.in_thought or self.in_message:
            self._raw_write(RESET + "\r\n")
            self.in_thought = False
            self.in_message = False
            self.thought_lines = 0
            self.thought_truncated = False

    def _print_line(self, text):
        self._clear_bottom()
        self._finish_stream_block()
        self._raw_write(text.replace("\n", "\r\n") + "\r\n")

    def _draw_header(self):
        mname = sanitize(short_model_name(self.model, self.models) or "默认模型", single_line=True)
        cwd_s = sanitize(short_path(self.cwd), single_line=True)
        self._print_line(f"{BOLD}DeepSeek Harness{RESET} {GRAY}· {mname} · {cwd_s}{RESET}")
        self.header_shown = True

    def _draw_status(self):
        if self.status not in ("busy", "starting"):
            return
        self._clear_bottom()
        ch = SPINNER[self.spin_idx % len(SPINNER)]
        self.spin_idx += 1
        secs = max(0, int(time.monotonic() - self.busy_since)) if self.busy_since else 0
        label = sanitize(self.now or "正在思考", single_line=True)
        q_hint = f" · 排队 {len(self.queue)}" if self.queue else ""
        if self.status == "starting":
            line = GRAY + clip(f"{ch} {label}…", self.cols - 1) + RESET
        else:
            tail = f" {secs} 秒 · Esc 中断{q_hint}"
            line = GRAY + clip(f"{ch} {label}", max(4, self.cols - 1 - display_width(tail))) + clip(tail, self.cols - 6) + RESET
        self._raw_write("\r\x1b[2K" + line)
        self.status_drawn = True
        self.last_spin_draw = time.monotonic()

    def _draw_prompt(self):
        if self.status == "waiting" or self.status == "disconnected" and not self.buf or not self.running:
            return
        if self.status in ("busy", "starting") and not self.buf:
            self._draw_status()
            return
        self._clear_bottom()
        prefix = "› "
        text = "".join(self.buf)
        # 计算换行后的总行数与光标所在行列
        cols = max(20, self.cols)
        lines = text.split("\n")
        # 构造渲染字符串
        rendered_parts = []
        total_rows = 0
        cursor_row = 0
        cursor_col = 0
        pos = 0
        cursor_set = False
        for li, ln in enumerate(lines):
            p = prefix if li == 0 else "  "
            rendered_parts.append(p + ln)
            col = display_width(p)
            row_start = total_rows
            for ch in ln:
                if not cursor_set and pos == self.cursor:
                    cursor_row = row_start
                    cursor_col = col
                    cursor_set = True
                w = char_width(ch)
                if col + w > cols:
                    row_start += 1
                    col = w
                else:
                    col += w
                pos += 1
            if not cursor_set and pos == self.cursor:
                cursor_row = row_start
                cursor_col = col
                cursor_set = True
            total_rows = row_start + 1
            pos += 1  # 换行符
        out = "\r\n".join(rendered_parts)
        self._raw_write("\r" + out + "\x1b[J")
        # 移动光标到 (cursor_row, cursor_col)
        end_row = total_rows - 1
        up = end_row - cursor_row
        if up > 0:
            self._raw_write(f"\x1b[{up}A")
        self._raw_write(f"\r\x1b[{cursor_col}C" if cursor_col > 0 else "\r")
        self.prompt_drawn = True
        self.prompt_rows = total_rows
        self.prompt_cursor_row = cursor_row

    # ---------- ACP 进程管理与 JSON-RPC ----------

    def _spawn(self):
        cmd = find_dsh_cmd()
        if not cmd:
            self._print_line(f"{RED}找不到命令 dsh，请确认已安装 DeepSeek Harness{RESET}")
            self.running = False
            return False
        env = dict(os.environ)
        if self.look:
            env["DSH_PERMISSION_MODE"] = "read-only"
        elif self.skip:
            env["DSH_PERMISSION_MODE"] = "danger-full-access"
        try:
            if WIN:
                self.proc = plat.PipeProcess(cmd, env, self.cwd, binary=True)
            else:
                self.proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    cwd=self.cwd,
                    env=env,
                    start_new_session=True,
                    close_fds=True,
                )
        except OSError as e:
            self._print_line(f"{RED}启动 dsh 失败：{redact(str(e))}{RESET}")
            self.running = False
            return False
        if WIN:
            self._err_done = False
            def pump(proc, stream):
                try:
                    while chunk := os.read(stream.fileno(), 16384):
                        self.events.put((proc, stream, chunk))
                except OSError:
                    pass
                finally:
                    self.events.put((proc, stream, b""))
            for stream in (self.proc.stdout, self.proc.stderr):
                threading.Thread(target=pump, args=(self.proc, stream), daemon=True).start()
        else:
            os.set_blocking(self.proc.stdout.fileno(), False)
            os.set_blocking(self.proc.stderr.fileno(), False)
            self.sel.register(self.proc.stdout, selectors.EVENT_READ, "acp_out")
            self.sel.register(self.proc.stderr, selectors.EVENT_READ, "acp_err")
        self.stdout_buf.clear()
        self.stderr_buf.clear()
        self.stderr_tail.clear()
        self.pending.clear()
        self.status = "starting"
        self.now = "正在连接"
        self.busy_since = time.monotonic()
        self._write_reg()
        self._send_req("initialize", {"protocolVersion": 1, "clientCapabilities": {}}, tag="init")
        return True

    def _close_proc_pipes(self):
        if not self.proc:
            return
        for stream in (self.proc.stdout, self.proc.stderr):
            if stream:
                try:
                    self.sel.unregister(stream)
                except (KeyError, ValueError):
                    pass
                try:
                    stream.close()
                except OSError:
                    pass

    def _kill_proc(self, graceful=True):
        proc = self.proc
        if not proc:
            return
        if graceful and proc.poll() is None:
            if self.ask_req is not None:
                self._send_resp(self.ask_req["id"], {"outcome": {"outcome": "cancelled"}})
                self.ask_req = None
                self.ask = None
            if self.status == "busy" and self.real_id:
                self._send_notif("session/cancel", {"sessionId": self.real_id})
            if self.real_id:
                self._send_req("session/close", {"sessionId": self.real_id}, tag="close")
            if proc.stdin:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                time.sleep(0.05)
        if WIN:
            proc.kill()
        elif proc.poll() is None:
            for sig, wait in ((signal.SIGTERM, 1.0), (signal.SIGKILL, 1.0)):
                try:
                    os.killpg(proc.pid, sig)
                except OSError:
                    try:
                        proc.send_signal(sig)
                    except OSError:
                        pass
                deadline = time.monotonic() + wait
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        break
                    time.sleep(0.04)
                if proc.poll() is not None:
                    break
        self._close_proc_pipes()
        if proc.stdin:
            try:
                proc.stdin.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=0.5)
        except (OSError, subprocess.TimeoutExpired):
            pass
        self.proc = None

    def _send_json(self, obj):
        if not self.proc or not self.proc.stdin or self.proc.poll() is not None:
            return False
        raw = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            self.proc.stdin.write(raw)
            self.proc.stdin.flush()
            return True
        except OSError:
            return False

    def _send_req(self, method, params, tag=None):
        self.req_id += 1
        rid = self.req_id
        self.pending[rid] = tag or method
        self._send_json({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        return rid

    def _send_notif(self, method, params):
        self._send_json({"jsonrpc": "2.0", "method": method, "params": params})

    def _send_resp(self, rpc_id, result):
        self._send_json({"jsonrpc": "2.0", "id": rpc_id, "result": result})

    def _read_acp_stderr(self):
        if not self.proc or not self.proc.stderr:
            return
        if WIN:
            chunk = self.chunk
        else:
            try:
                chunk = os.read(self.proc.stderr.fileno(), 16384)
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return
                chunk = b""
        if not chunk:
            if WIN: self._err_done = True
            try:
                self.sel.unregister(self.proc.stderr)
            except (KeyError, ValueError):
                pass
            return
        self.stderr_buf.extend(chunk)
        while True:
            nl = self.stderr_buf.find(b"\n")
            if nl < 0:
                break
            line = bytes(self.stderr_buf[:nl]).decode("utf-8", "replace").strip()
            del self.stderr_buf[:nl + 1]
            if line:
                self.stderr_tail.append(line)

    def _read_acp_stdout(self):
        if not self.proc or not self.proc.stdout:
            return
        if WIN:
            chunk = self.chunk
        else:
            try:
                chunk = os.read(self.proc.stdout.fileno(), 65536)
            except OSError as e:
                if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    return
                chunk = b""
        if not chunk:
            self._on_proc_exit()
            return
        self.stdout_buf.extend(chunk)
        while True:
            nl = self.stdout_buf.find(b"\n")
            if nl < 0:
                break
            line = bytes(self.stdout_buf[:nl]).decode("utf-8", "replace").strip()
            del self.stdout_buf[:nl + 1]
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                self._handle_acp_msg(msg)

    def _finish_win(self):
        # stdout EOF 不代表进程已退出，stderr 读线程也可能还在排队。
        try: self.proc.stdin.close()
        except OSError: pass
        end = time.monotonic() + .5
        while not self._err_done and time.monotonic() < end:
            try: proc, stream, chunk = self.events.get(timeout=.05)
            except queue.Empty: continue
            if proc is self.proc and stream is proc.stderr:
                self.chunk = chunk
                self._read_acp_stderr()
            elif proc is None and not chunk:
                self.running = False
        try: self.proc.wait(timeout=.5)
        except subprocess.TimeoutExpired: self.proc.kill()

    def _on_proc_exit(self):
        code = None
        if self.proc:
            if WIN:
                self._finish_win()
            elif self.proc.stderr:
                for _ in range(32):
                    try:
                        chunk = os.read(self.proc.stderr.fileno(), 16384)
                    except OSError:
                        break
                    if not chunk:
                        break
                    self.stderr_buf.extend(chunk)
                while True:
                    nl = self.stderr_buf.find(b"\n")
                    if nl < 0:
                        break
                    line = bytes(self.stderr_buf[:nl]).decode("utf-8", "replace").strip()
                    del self.stderr_buf[:nl + 1]
                    if line:
                        self.stderr_tail.append(line)
            if self.stderr_buf.strip():
                self.stderr_tail.append(self.stderr_buf.decode("utf-8", "replace").strip())
                self.stderr_buf.clear()
            self._close_proc_pipes()
            try:
                code = self.proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                code = self.proc.poll()
            self.proc = None
        if not self.running:
            return
        self.ask = None
        self.ask_req = None
        self.ask_more.clear()
        self.queue.clear()
        self._print_line(f"{RED}DeepSeek Harness 意外退出（退出码 {code}）{RESET}")
        for ln in list(self.stderr_tail)[-6:]:
            self._print_line(f"{GRAY}  {redact(ln)}{RESET}")
        if self.real_id:
            self.status = "disconnected"
            self.now = "已断开"
            self._write_reg()
            self._print_line(f"{DIM}按回车重连，或按 Ctrl+C 退出{RESET}")
        else:
            self.running = False

    def _handle_acp_msg(self, msg):
        # 1. 服务端发来的请求（如 session/request_permission）
        if "method" in msg and "id" in msg:
            method = msg.get("method")
            if method == "session/request_permission":
                self._handle_permission_req(msg["id"], msg.get("params") or {})
            else:
                self._send_json({"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32601, "message": "Method not found"}})
            return

        # 2. 服务端通知（如 session/update）
        if "method" in msg and "id" not in msg:
            if msg.get("method") == "session/update":
                self._handle_session_update(msg.get("params") or {})
            return

        # 3. 响应我们之前的请求
        rid = msg.get("id")
        tag = self.pending.pop(rid, None)
        if tag is None:
            return
        if "error" in msg and msg["error"]:
            err = msg["error"]
            emsg = err.get("message") if isinstance(err, dict) else str(err)
            self._print_line(f"{RED}错误：{redact(str(emsg))}{RESET}")
            if tag in ("init", "new", "resume"):
                if tag == "resume" and self.real_id:
                    self.status = "disconnected"
                    self._write_reg()
                    self._print_line(f"{DIM}按回车重试，或按 Ctrl+C 退出{RESET}")
                else:
                    self.running = False
            elif tag == "prompt":
                self._finish_prompt(cancelled=False)
            elif tag == "init_model":
                self._init_effort()
            elif tag == "init_effort":
                self._on_session_ready()
            else:
                self._draw_prompt()
            return

        res = msg.get("result") or {}
        if tag == "init":
            if self.resume_target:
                self._send_req("session/resume", {"sessionId": self.resume_target, "cwd": self.cwd, "mcpServers": []}, tag="resume")
            else:
                self._send_req("session/new", {"cwd": self.cwd, "mcpServers": []}, tag="new")
        elif tag in ("new", "resume"):
            if tag == "new":
                sid = str(res.get("sessionId") or "")
                if sid:
                    self.real_id = sid
                    self.session_id = bare_uuid(sid)
                    self.resume_target = sid
            else:
                self.real_id = self.resume_target
                self.session_id = bare_uuid(self.resume_target)
            self._apply_config_options(res.get("configOptions"), fresh=tag == "new")
            target_model = self._resolve_option(self.want_model, self.models) or self.want_model if self.want_model else ""
            if target_model and target_model != self.model:
                self.want_model = target_model
                self._send_req("session/set_config_option", {
                    "sessionId": self.real_id, "configId": "model", "value": target_model
                }, tag="init_model")
                return
            self._init_effort()
        elif tag == "init_model":
            self.model = self.want_model
            self._apply_config_options(res.get("configOptions"))
            self._init_effort()
        elif tag == "init_effort":
            self.effort = self.want_effort
            self._apply_config_options(res.get("configOptions"))
            self._on_session_ready()
        elif tag == "set_model":
            self._apply_config_options(res.get("configOptions"))
            mname = sanitize(short_model_name(self.model, self.models), single_line=True)
            self._print_line(f"{GRAY}已切换模型：{mname}{RESET}")
            self._draw_prompt()
        elif tag == "set_effort":
            self._apply_config_options(res.get("configOptions"))
            self._print_line(f"{GRAY}已切换思考强度：{sanitize(self.effort, single_line=True)}{RESET}")
            self._draw_prompt()
        elif tag == "prompt":
            stop_reason = str(res.get("stopReason") or "")
            self._finish_prompt(cancelled=(stop_reason == "cancelled"))

    def _init_effort(self):
        """启动时指定了思考强度就先设好，再开始第一句。"""
        want = self._resolve_option(self.want_effort, self.efforts) if self.want_effort else ""
        if want and want != self.effort:
            self.want_effort = want
            self._send_req("session/set_config_option", {
                "sessionId": self.real_id, "configId": "reasoning_effort", "value": want
            }, tag="init_effort")
            return
        self._on_session_ready()

    def _on_session_ready(self):
        self.status = "idle"
        self.now = ""
        self._write_reg()
        if not self.header_shown:
            self._draw_header()
        else:
            self._print_line(f"{GRAY}已重新连接{RESET}")
        if self.first_prompt:
            txt = self.first_prompt
            self.first_prompt = ""
            self._submit_text(txt)
        elif self.queue:
            nxt = self.queue.popleft()
            self._start_prompt(nxt)
        else:
            self._draw_prompt()

    def _finish_prompt(self, cancelled=False):
        self._clear_bottom()
        self._finish_stream_block()
        self.ask = None
        self.ask_req = None
        self._drop_asks()
        if cancelled:
            self.queue.clear()
            self._print_line(f"{GRAY}（已中断）{RESET}")
        if self.queue:
            nxt = self.queue.popleft()
            self._start_prompt(nxt)
        else:
            self.status = "idle"
            self.now = ""
            self.busy_since = 0.0
            self._write_reg()
            self._draw_prompt()

    def _handle_session_update(self, params):
        upd = params.get("update") if isinstance(params.get("update"), dict) else params
        kind = upd.get("sessionUpdate") or upd.get("type") or ""
        if "configOptions" in upd:
            self._apply_config_options(upd["configOptions"])
        if kind == "agent_thought_chunk":
            content = upd.get("content")
            txt = content.get("text", "") if isinstance(content, dict) else str(upd.get("text") or "")
            txt = sanitize(txt)
            if not txt:
                return
            self.now = "正在思考"
            self._write_reg()
            if self.thought_truncated:
                return
            self._clear_bottom()
            if self.in_message:
                self._finish_stream_block()
            if not self.in_thought:
                self.in_thought = True
                self.thought_lines = 0
                self.thought_truncated = False
            out_lines = []
            for seg in txt.splitlines(keepends=True):
                if self.thought_lines >= 3:
                    self.thought_truncated = True
                    out_lines.append("…")
                    break
                out_lines.append(seg)
                if seg.endswith("\n"):
                    self.thought_lines += 1
            if out_lines:
                self._raw_write(GRAY + "".join(out_lines).replace("\n", "\r\n") + RESET)
            self._finish_stream_block()
            self._draw_prompt()
        elif kind == "agent_message_chunk":
            content = upd.get("content")
            txt = content.get("text", "") if isinstance(content, dict) else str(upd.get("text") or "")
            txt = sanitize(txt)
            if not txt:
                return
            self.now = "正在回复"
            self._write_reg()
            self._clear_bottom()
            if self.in_thought:
                self._finish_stream_block()
            self.in_message = True
            self._raw_write(txt.rstrip("\n").replace("\n", "\r\n"))
            self._finish_stream_block()
            self._draw_prompt()
        elif kind == "tool_call":
            cid = str(upd.get("toolCallId") or "")
            title = str(upd.get("title") or upd.get("name") or "")
            raw_in = upd.get("rawInput")
            if cid:
                self.tool_calls[cid] = {"title": title, "rawInput": raw_in}
            label, detail = tool_display(title, raw_in)
            self.now = f"正在{label}" + (f"：{detail[:40]}" if detail else "")
            self._write_reg()
            line = f"• {label}" + (f" {detail}" if detail else "")
            self._print_line(f"{GRAY}{line}{RESET}")
            self._draw_prompt()
        elif kind == "tool_call_update":
            cid = str(upd.get("toolCallId") or "")
            st = str(upd.get("status") or "").lower()
            info = self.tool_calls.get(cid) or {}
            label, detail = tool_display(info.get("title") or upd.get("title") or "", info.get("rawInput"))
            if st in ("failed", "error", "rejected"):
                self._print_line(f"{RED}• {label} 失败{(' ' + detail) if detail else ''}{RESET}")
                self.now = "正在思考"
                self._write_reg()
                self._draw_prompt()
            elif st in ("completed", "done", "success"):
                self.now = "正在思考"
                self._write_reg()
                self._draw_prompt()
        elif kind == "usage_update":
            if isinstance(upd.get("used"), (int, float)):
                self.used = int(upd["used"])
            if isinstance(upd.get("size"), (int, float)):
                self.size = int(upd["size"])
            self._write_reg()

    def _handle_permission_req(self, rpc_id, params):
        if self.ask_req is not None and not self.skip and not self.look:
            self.ask_more.append((rpc_id, params))
            return
        tc = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
        cid = str(tc.get("toolCallId") or "")
        saved = self.tool_calls.get(cid) or {}
        title = str(tc.get("title") or saved.get("title") or "操作")
        raw_in = tc.get("rawInput") if tc.get("rawInput") is not None else saved.get("rawInput")
        if isinstance(raw_in, str):
            try:
                raw_in = json.loads(raw_in)
            except ValueError:
                raw_in = {}
        if not isinstance(raw_in, dict):
            raw_in = {}

        options = params.get("options") if isinstance(params.get("options"), list) else []
        allow_opt = next((o.get("optionId") for o in options if isinstance(o, dict) and o.get("kind") == "allow_once"), None)
        if not allow_opt:
            allow_opt = next((o.get("optionId") for o in options if isinstance(o, dict) and o.get("optionId") == "allow-once"), None)
        if not allow_opt and options and isinstance(options[0], dict):
            allow_opt = options[0].get("optionId") or "allow-once"
        allow_opt = str(allow_opt or "allow-once")

        reject_opt = next((o.get("optionId") for o in options if isinstance(o, dict) and o.get("kind") == "reject_once"), None)
        if not reject_opt:
            reject_opt = next((o.get("optionId") for o in options if isinstance(o, dict) and o.get("optionId") == "reject-once"), None)
        reject_opt = str(reject_opt or "reject-once")

        if self.look or self.skip:  # 侧聊只看不改，要放宽权限的一律不同意
            self._send_resp(rpc_id, {"outcome": {"outcome": "selected", "optionId": reject_opt if self.look else allow_opt}})
            return

        label, detail = tool_display(title, raw_in)
        cmd_s = sanitize(str(raw_in.get("command") or raw_in.get("file_path") or raw_in.get("path") or detail), single_line=True)
        just_s = sanitize(str(raw_in.get("justification") or raw_in.get("reason") or ""), single_line=True)

        self.status = "waiting"
        self.now = f"等待确认：{label}"
        self.ask = {"title": f"{label}：{cmd_s}" if cmd_s else label, "detail": just_s}
        self.ask_req = {"id": rpc_id, "allow": allow_opt, "reject": reject_opt}
        self._write_reg()

        self._print_line(f"\n{BOLD}需要确认：{label}{RESET}")
        if cmd_s:
            self._print_line(f"  内容：{cmd_s}")
        if just_s:
            self._print_line(f"  理由：{just_s}")
        self._raw_write(f"  {BOLD}[y]{RESET} 允许一次   {BOLD}[n / Esc]{RESET} 拒绝 ：")

    def _answer_permission(self, mode):
        req = self.ask_req
        if not req:
            return
        self.ask_req = None
        self.ask = None
        if mode == "allow":
            self._send_resp(req["id"], {"outcome": {"outcome": "selected", "optionId": req["allow"]}})
            self._raw_write(" 已允许\r\n")
        elif mode == "reject":
            self._send_resp(req["id"], {"outcome": {"outcome": "selected", "optionId": req["reject"]}})
            self._raw_write(" 已拒绝\r\n")
        else:
            self._send_resp(req["id"], {"outcome": {"outcome": "cancelled"}})
            self._raw_write(" 已取消\r\n")
        self.status = "busy"
        self.now = "正在继续"
        if self.ask_more and mode != "cancel":
            self._handle_permission_req(*self.ask_more.popleft())
            return
        self._drop_asks()
        self._write_reg()
        self._draw_prompt()

    def _drop_asks(self):
        while self.ask_more:
            self._send_resp(self.ask_more.popleft()[0], {"outcome": {"outcome": "cancelled"}})

    # ---------- 用户输入与命令 ----------

    def _start_prompt(self, text):
        self.status = "busy"
        self.now = "正在思考"
        self.busy_since = time.monotonic()
        self._write_reg()
        self._print_line(f"{BOLD}›{RESET} {sanitize(text)}")
        self._send_req("session/prompt", {
            "sessionId": self.real_id,
            "prompt": [{"type": "text", "text": text}],
        }, tag="prompt")
        self._draw_prompt()

    def _cancel_active(self):
        self.queue.clear()
        if self.ask_req is not None:
            self._answer_permission("cancel")
        if self.status == "busy" and self.real_id:
            self._send_notif("session/cancel", {"sessionId": self.real_id})
            self.now = "正在中断"
            self._write_reg()
            self._draw_status()

    def _handle_slash(self, text):
        parts = text.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        if cmd == "/exit":
            self.running = False
            return True
        if cmd == "/help":
            self._print_line(
                "可用命令：\n"
                "  /model [名称或编号]  查看或切换模型\n"
                "  /effort [名称]       查看或切换思考强度\n"
                "  /exit                退出对话\n"
                "  /help                显示帮助\n"
                "快捷键：Enter 发送 · Ctrl+J 换行 · Esc 中断 · Ctrl+C 清空/退出"
            )
            self._draw_prompt()
            return True
        if cmd == "/model":
            if not arg:
                if not self.models:
                    self._print_line(f"当前模型：{sanitize(self.model or '默认', single_line=True)}")
                else:
                    lines = ["可选模型："]
                    for idx, m in enumerate(self.models, 1):
                        mark = "*" if m["id"] == self.model else " "
                        lines.append(f"  {mark} {idx}. {sanitize(m['name'], single_line=True)}  {GRAY}{sanitize(m['id'], single_line=True)}{RESET}")
                    self._print_line("\n".join(lines))
                self._draw_prompt()
                return True
            target = self._resolve_option(arg, self.models)
            if not target:
                self._print_line(f"{RED}找不到模型：{sanitize(arg, single_line=True)}{RESET}")
                self._draw_prompt()
                return True
            self._send_req("session/set_config_option", {
                "sessionId": self.real_id, "configId": "model", "value": target
            }, tag="set_model")
            self._write_reg()
            return True
        if cmd == "/effort":
            if not arg:
                if not self.efforts:
                    self._print_line(f"当前思考强度：{sanitize(self.effort or '默认', single_line=True)}")
                else:
                    lines = ["可选思考强度："]
                    for idx, ef in enumerate(self.efforts, 1):
                        mark = "*" if ef["id"] == self.effort else " "
                        lines.append(f"  {mark} {idx}. {sanitize(ef['name'], single_line=True)} ({sanitize(ef['id'], single_line=True)})")
                    self._print_line("\n".join(lines))
                self._draw_prompt()
                return True
            target = self._resolve_option(arg, self.efforts)
            if not target:
                self._print_line(f"{RED}找不到思考强度：{sanitize(arg, single_line=True)}{RESET}")
                self._draw_prompt()
                return True
            self._send_req("session/set_config_option", {
                "sessionId": self.real_id, "configId": "reasoning_effort", "value": target
            }, tag="set_effort")
            self._write_reg()
            return True
        return False

    def _resolve_option(self, arg, opts):
        if arg.isdigit():
            idx = int(arg) - 1
            if 0 <= idx < len(opts):
                return opts[idx]["id"]
        low = arg.lower()
        for o in opts:
            if o["id"] == arg or o["id"].lower() == low or o["name"].lower() == low:
                return o["id"]
            if o["id"].startswith("["):
                try:
                    arr = json.loads(o["id"])
                    if isinstance(arr, list) and any(str(x).lower() == low for x in arr):
                        return o["id"]
                except ValueError:
                    pass
        # 即使不在缓存列表里，如果像 JSON value 则原样放行
        if arg.startswith("[") and arg.endswith("]"):
            return arg
        return ""

    def _submit_text(self, text):
        text = text.strip()
        if not text:
            self._draw_prompt()
            return
        if not self.history or self.history[-1] != text:
            self.history.append(text)
        self.hist_idx = len(self.history)
        self.hist_draft = ""
        if text.startswith("/") and self._handle_slash(text):
            return
        if self.status == "busy":
            self.queue.append(text)
            self._write_reg()
            self._print_line(f"{GRAY}排队 ({len(self.queue)}): {sanitize(text, single_line=True)[:120]}{RESET}")
            self._draw_prompt()
        elif self.status == "starting":
            self.queue.append(text)
            self._print_line(f"{GRAY}排队 ({len(self.queue)}): {sanitize(text, single_line=True)[:120]}{RESET}")
            self._draw_status()
        elif self.status == "idle":
            self._start_prompt(text)

    # ---------- 按键解码与编辑 ----------

    def _read_stdin(self):
        try:
            data = os.read(0, 4096)
        except OSError as e:
            if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                return
            data = b""
        if not data:
            self.running = False
            return
        self._feed_input(data)

    def _feed_input(self, data):
        buf = self.esc_buf + data
        self.esc_buf = b""
        i = 0
        n = len(buf)
        while i < n and self.running:
            b = buf[i]
            if b == 0x1B:  # ESC
                if i + 1 >= n:
                    self.esc_buf = b"\x1b"
                    self.esc_time = time.monotonic()
                    return
                nxt = buf[i + 1]
                if nxt == ord("["):
                    # 解析 CSI 序列，包括粘贴模式 200~ / 201~
                    j = i + 2
                    while j < n and not (0x40 <= buf[j] <= 0x7E):
                        j += 1
                    if j >= n:
                        # 未收完
                        self.esc_buf = buf[i:]
                        self.esc_time = time.monotonic()
                        return
                    seq = buf[i:j + 1]
                    i = j + 1
                    self._handle_csi(seq)
                    continue
                elif nxt == ord("O"):
                    if i + 2 >= n:
                        self.esc_buf = buf[i:]
                        self.esc_time = time.monotonic()
                        return
                    seq = buf[i:i + 3]
                    i += 3
                    self._handle_ss3(seq)
                    continue
                else:
                    # 独立的 Esc 后紧跟其他字节
                    i += 1
                    self._handle_bare_esc()
                    continue

            if self.in_paste:
                # 粘贴模式下把字符批量交给文本处理，直到遇到 ESC
                j = i
                while j < n and buf[j] != 0x1B:
                    j += 1
                txt = self.utf8.decode(buf[i:j])
                i = j
                self._handle_paste_text(txt)
                continue

            if b < 0x20 or b == 0x7F:
                i += 1
                self._handle_ctrl(b)
            else:
                # 收集连续的 UTF-8 字节
                j = i
                while j < n and buf[j] >= 0x20 and buf[j] != 0x7F:
                    j += 1
                txt = self.utf8.decode(buf[i:j])
                i = j
                for ch in txt:
                    self._handle_char(ch)
        self._draw_prompt()

    def _flush_esc_timeout(self):
        if self.esc_buf and time.monotonic() - self.esc_time >= 0.05:
            raw = self.esc_buf
            self.esc_buf = b""
            if raw == b"\x1b":
                self._handle_bare_esc()
            self._draw_prompt()

    def _handle_bare_esc(self):
        if self.in_paste:
            return
        if self.status == "waiting":
            self._answer_permission("reject")
        elif self.status == "busy":
            self._cancel_active()

    def _handle_csi(self, seq):
        if seq == b"\x1b[200~":
            self.in_paste = True
            return
        if seq == b"\x1b[201~":
            self.in_paste = False
            return
        if self.in_paste or self.status == "waiting":
            return
        if seq == b"\x1b[D":  # Left
            if self.cursor > 0:
                self.cursor -= 1
        elif seq == b"\x1b[C":  # Right
            if self.cursor < len(self.buf):
                self.cursor += 1
        elif seq in (b"\x1b[H", b"\x1b[1~", b"\x1b[7~"):  # Home
            self.cursor = 0
        elif seq in (b"\x1b[F", b"\x1b[4~", b"\x1b[8~"):  # End
            self.cursor = len(self.buf)
        elif seq == b"\x1b[3~":  # Delete
            if self.cursor < len(self.buf):
                del self.buf[self.cursor]
        elif seq == b"\x1b[A" and self.queue and not self.buf and self.status == "busy":  # 有排队的，先取回来改
            self.took = [time.time(), list(self.queue)]
            self.queue.clear()
            self.buf = list("\n".join(self.took[1]))
            self.cursor = len(self.buf)
            self._write_reg()
        elif seq == b"\x1b[A":  # Up
            if self.history and self.hist_idx > 0:
                if self.hist_idx == len(self.history):
                    self.hist_draft = "".join(self.buf)
                self.hist_idx -= 1
                self.buf = list(self.history[self.hist_idx])
                self.cursor = len(self.buf)
        elif seq == b"\x1b[B":  # Down
            if self.hist_idx < len(self.history):
                self.hist_idx += 1
                text = self.hist_draft if self.hist_idx == len(self.history) else self.history[self.hist_idx]
                self.buf = list(text)
                self.cursor = len(self.buf)

    def _handle_ss3(self, seq):
        if self.in_paste or self.status == "waiting":
            return
        if seq == b"\x1bOH":
            self.cursor = 0
        elif seq == b"\x1bOF":
            self.cursor = len(self.buf)

    def _handle_paste_text(self, text):
        # 权限确认期间粘贴进来的文字绝不能当成 y
        if self.status == "waiting":
            return
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        clean = [c for c in text if c == "\n" or (ord(c) >= 32 and ord(c) != 127)]
        if clean:
            self.buf[self.cursor:self.cursor] = clean
            self.cursor += len(clean)

    def _handle_ctrl(self, b):
        if self.status == "disconnected":
            if b == 0x0D:
                text = "".join(self.buf).strip()
                self.buf.clear()
                self.cursor = 0
                if text:
                    self.queue.append(text)
                self._spawn()
                return
            if b in (0x03, 0x04):
                self.running = False
                return
        if self.status == "waiting":
            if b == 0x03:  # Ctrl+C 取消确认并中断
                self._cancel_active()
            return
        if b == 0x03:  # Ctrl+C
            if self.status == "busy":
                self._cancel_active()
                return
            if self.buf:
                self.buf.clear()
                self.cursor = 0
                return
            now = time.monotonic()
            if now - self.last_ctrl_c <= 2.0:
                self.running = False
            else:
                self.last_ctrl_c = now
                self._print_line(f"{GRAY}再按一次 Ctrl+C 退出{RESET}")
            return
        if b == 0x04:  # Ctrl+D
            if self.status == "idle" and not self.buf:
                self.running = False
            return
        if b == 0x0D:  # Enter
            text = "".join(self.buf)
            self.buf.clear()
            self.cursor = 0
            self._clear_bottom()
            self._submit_text(text)
            return
        if b == 0x0A:  # Ctrl+J 换行
            self.buf.insert(self.cursor, "\n")
            self.cursor += 1
            return
        if b in (0x7F, 0x08):  # Backspace
            if self.cursor > 0:
                del self.buf[self.cursor - 1]
                self.cursor -= 1
            return
        if b == 0x01:  # Ctrl+A
            self.cursor = 0
            return
        if b == 0x05:  # Ctrl+E
            self.cursor = len(self.buf)
            return
        if b == 0x15:  # Ctrl+U
            if self.cursor > 0:
                del self.buf[:self.cursor]
                self.cursor = 0
            return
        if b == 0x17:  # Ctrl+W 删前一个词
            c = self.cursor
            while c > 0 and self.buf[c - 1].isspace():
                c -= 1
            while c > 0 and not self.buf[c - 1].isspace():
                c -= 1
            del self.buf[c:self.cursor]
            self.cursor = c
            return

    def _handle_char(self, ch):
        if self.status == "waiting":
            if ch in ("y", "Y"):
                self._answer_permission("allow")
            elif ch in ("n", "N"):
                self._answer_permission("reject")
            return
        if ord(ch) < 32 or ord(ch) == 127:
            return
        self.buf.insert(self.cursor, ch)
        self.cursor += 1

    # ---------- 主循环与信号 ----------

    def _setup_signals(self):
        self.sig_r, self.sig_w = os.pipe()
        os.set_blocking(self.sig_r, False)
        os.set_blocking(self.sig_w, False)
        signal.set_wakeup_fd(self.sig_w, warn_on_full_buffer=False)
        self.sel.register(self.sig_r, selectors.EVENT_READ, "sig")

        def on_term(signum, frame):
            self.sig_stop = signum

        signal.signal(signal.SIGTERM, on_term)
        signal.signal(signal.SIGHUP, on_term)
        signal.signal(signal.SIGWINCH, lambda *a: None)
        signal.signal(signal.SIGPIPE, signal.SIG_IGN)

    def _drain_signals(self):
        try:
            data = os.read(self.sig_r, 256)
        except OSError:
            data = b""
        if self.sig_stop:
            self.running = False
            return
        if data:
            self._update_cols()
            self._draw_prompt()

    def _run_win(self):
        self.events = queue.Queue(256)
        with conpty.Console() as self.console, conpty.CloseHandler(self):
            self._update_cols()
            self.console.listen(lambda data: self.events.put((None, None, data)))
            try:
                if not self._spawn(): return 1
                self._raw_write("\x1b[?2004h")
                self._draw_status()
                while self.running:
                    try:
                        proc, stream, self.chunk = self.events.get(timeout=0.05)
                        if proc is None:
                            if not self.chunk: break
                            self._feed_input(self.chunk)
                        elif proc is self.proc:  # 重连后跳过旧进程还在排队的输出
                            if stream is proc.stdout: self._read_acp_stdout()
                            else: self._read_acp_stderr()
                    except queue.Empty:
                        pass
                    old = self.cols
                    self._update_cols()
                    if old != self.cols: self._draw_prompt()
                    self._flush_esc_timeout()
                    if self.status in ("busy", "starting") and not self.buf and time.monotonic() - self.last_spin_draw >= 0.25:
                        self._draw_status()
                return 0
            finally:
                try:
                    self._kill_proc(graceful=True)
                finally:
                    self._remove_reg()
                self.sel.close()
                self._clear_bottom()
                self._finish_stream_block()
                self._raw_write("\x1b[?2004l\x1b[0m")

    def run(self):
        if WIN:
            try: return self._run_win()
            except OSError: sys.exit("无法启动 dsh，请检查安装和终端设置。")
        self._update_cols()
        self._setup_signals()
        if self.is_tty:
            self.orig_termios = termios.tcgetattr(0)
            tty.setraw(0)
            self._raw_write("\x1b[?2004h")
        os.set_blocking(0, False)
        self.sel.register(0, selectors.EVENT_READ, "stdin")

        try:
            if not self._spawn():
                return 1
            self._draw_status()
            while self.running:
                timeout = 0.05 if self.esc_buf else 0.12
                try:
                    events = self.sel.select(timeout)
                except InterruptedError:
                    events = []
                for key, _ in events:
                    tag = key.data
                    if tag == "sig":
                        self._drain_signals()
                    elif tag == "stdin":
                        self._read_stdin()
                    elif tag == "acp_out":
                        self._read_acp_stdout()
                    elif tag == "acp_err":
                        self._read_acp_stderr()
                if not self.running:
                    break
                self._flush_esc_timeout()
                if self.status in ("busy", "starting") and not self.buf and time.monotonic() - self.last_spin_draw >= 0.25:
                    self._draw_status()
            return 0
        finally:
            self._clear_bottom()
            self._finish_stream_block()
            self._kill_proc(graceful=True)
            self._remove_reg()
            if self.is_tty and self.orig_termios is not None:
                self._raw_write("\x1b[?2004l\x1b[0m")
                try:
                    termios.tcsetattr(0, termios.TCSANOW, self.orig_termios)
                except OSError:
                    pass
            try:
                signal.set_wakeup_fd(-1)
            except ValueError:
                pass
            for fd in (self.sig_r, self.sig_w):
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            try:
                self.sel.close()
            except OSError:
                pass


def main():
    argv = sys.argv[1:]
    look = argv[:1] == ["--read-only"]  # 侧聊：只看不改
    resume, model, skip, first, effort = parse_args(argv[1:] if look else argv)
    client = DshClient(resume=resume, model=model, skip=skip, first=first, effort=effort)
    client.look = look
    sys.exit(client.run())


if __name__ == "__main__":
    main()
