"""网页里的各个 Agent 终端：每个对话在后台开一个真正的终端（pty），网页负责打字和显示；“终端”App 也可以同时接进来。"""
import codecs, json, os, re, select, signal, socket, struct, subprocess, sys, threading, time, types, zlib
from pathlib import Path

WIN = sys.platform == "win32"
if WIN:
    if __name__ == "__main__": sys.path.insert(0, str(Path(__file__).resolve().parent))
    import conpty, ipc, plat, queue
else:
    import fcntl, termios, tty

if __name__ != "__main__":
    import agents
    import screen

RUNNING = Path.home() / ".claude/sessions"
KEEP_BYTES = 2_000_000  # 每个终端最多留这么多画面，供重新打开时回放
terms = []
shells = []  # 网页里开的普通终端，和对话无关；单独放，免得被当成对话
MOST_SHELLS = 12
lock = threading.Lock()
_claim_lock = threading.Lock()

HERE = Path(__file__).resolve().parent
KEEPER_SCRIPT = HERE / "keeper.py"


def _sock_path(ext):
    if WIN: return ipc.path(HERE, ext)
    base = Path(os.confstr(65537) or "/tmp")
    name = f"ccdesk-{zlib.crc32(str(HERE).encode()):08x}.{ext}"
    p = base / name
    return p if len(str(p).encode()) <= 103 else Path("/tmp") / name


DOOR = _sock_path("sock")  # 系统给每个用户的私有临时目录；路径不能超过 104 字节
KEEP_SOCK = _sock_path("keep")
T_JSON, T_WRITE, T_OUT, T_EXIT = ord("J"), ord("W"), ord("O"), ord("E")
MAX_FRAME = 2_097_152


def size_bytes(cols, rows):
    return struct.pack("HHHH", max(5, min(int(rows), 300)), max(20, min(int(cols), 500)), 0, 0)


def environment():
    # 服务若是从某个 Claude 对话里启动的，不能把那个对话的标记带给新进程
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTIGRAVITY_")) and k not in ("CODEX_THREAD_ID", "DSH_SESSION_ID", "NO_COLOR", "TMUX", "STY")}
    env.update(TERM="xterm-256color", COLORTERM="truecolor", DISABLE_AUTO_UPDATE="true")
    env.setdefault("LANG", "zh_CN.UTF-8")
    if WIN: return plat.environment(env)
    import pwd
    if os.path.realpath(env.get("HOME") or "/") != os.path.realpath(pwd.getpwuid(os.getuid()).pw_dir):
        # 测试用的假 HOME 里没有钥匙串，codex 存代理密码时 macOS 会反复弹“找不到钥匙串”；这时不把带账号的代理传下去
        env = {k: v for k, v in env.items() if not (k.lower().endswith("_proxy") and "@" in v)}
    return env


def agent_env(kind):
    env = environment()
    if kind != "shell":
        env.update(agents.proxy_env(kind))
    return env


def _trim_buf(buf):
    if len(buf) <= KEEP_BYTES:
        return 0
    target = len(buf) - KEEP_BYTES // 2
    nl = buf.find(b"\n", target)
    if nl != -1:
        cut = nl + 1
    else:
        cr = buf.find(b"\r", target)
        cut = cr + 1 if cr != -1 else target
        esc = buf.rfind(b"\x1b", max(0, cut - 64), cut)
        if esc != -1 and not any(0x40 <= b <= 0x7E or b == 0x07 for b in buf[esc + 2:cut]):
            cut = esc
    while cut < len(buf) and (buf[cut] & 0xC0) == 0x80:
        cut += 1
    del buf[:cut]
    return cut


def _recv_exact(sock, n):
    out = bytearray()
    while len(out) < n:
        chunk = sock.recv(n - len(out))
        if not chunk:
            raise OSError("eof")
        out += chunk
    return bytes(out)


def _recv_frame(sock):
    size, kind = struct.unpack(">IB", _recv_exact(sock, 5))
    if size > MAX_FRAME:
        raise OSError("frame too large")
    return kind, _recv_exact(sock, size) if size else b""


def _send_frame(sock, kind, payload):
    sock.sendall(struct.pack(">IB", len(payload), kind) + payload)


def _rpc_on(sock, obj):
    _send_frame(sock, T_JSON, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())
    kind, payload = _recv_frame(sock)
    if kind != T_JSON:
        raise OSError("bad reply")
    return json.loads(payload.decode("utf-8"))


class _KeeperClient:
    def __init__(self):
        self._lock = threading.Lock()
        self._sock = None
        self.proto = 0
        self.pid = 0

    def _connect(self, timeout=5.0):
        if WIN:
            s = ipc.connect(KEEP_SOCK, timeout)
        else:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(timeout)
        try:
            if not WIN:
                s.connect(str(KEEP_SOCK))
            r = _rpc_on(s, {"op": "hello"})
            if not isinstance(r, dict) or not r.get("ok"):
                raise OSError("bad hello")
            self.proto, self.pid = int(r.get("proto") or 0), int(r.get("pid") or 0)
            return s
        except BaseException:
            s.close()
            raise

    def _drop_sock(self):
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def _spawn_daemon(self):
        if not Path(KEEPER_SCRIPT).is_file():
            raise OSError(f"找不到 {KEEPER_SCRIPT}")
        if WIN:
            flags = 8 | subprocess.CREATE_NEW_PROCESS_GROUP  # DETACHED_PROCESS 本身就没有窗口
            cmd = [sys.executable, "-I", "-X", "utf8", str(KEEPER_SCRIPT), str(KEEP_SOCK)]
            for extra in (subprocess.CREATE_BREAKAWAY_FROM_JOB, 0):
                try:
                    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                     creationflags=flags | extra, close_fds=True)
                    return
                except OSError:
                    if not extra: raise
        subprocess.Popen(
            [sys.executable, "-I", str(KEEPER_SCRIPT), str(KEEP_SOCK)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, close_fds=True,
        )

    def connect_existing(self):
        with self._lock:
            if self._sock is not None:
                try:
                    r = _rpc_on(self._sock, {"op": "hello"})
                    if r.get("ok"):
                        return True
                except (OSError, ValueError):
                    self._drop_sock()
            try:
                self._sock = self._connect(2.0)
                return True
            except (OSError, ValueError):
                return False

    def ensure(self):
        with self._lock:
            if self._sock is not None:
                return True
            try:
                self._sock = self._connect(2.0)
                return True
            except (OSError, ValueError):
                pass
            err = None
            for attempt in range(2):
                try:
                    self._spawn_daemon()
                except OSError as e:
                    err = e
                    break
                deadline = time.monotonic() + (5 if WIN else 1.5)
                while time.monotonic() < deadline:
                    time.sleep(0.04)
                    try:
                        self._sock = self._connect(.3 if WIN else 2.0)
                        if WIN: self._sock.settimeout(5)
                        return True
                    except (OSError, ValueError) as e:
                        err = e
            print(f"[term] keeper 不可用，退回本地 pty：{err}", file=sys.stderr)
            return False

    def call(self, obj, retry=False):
        with self._lock:
            if self._sock is None:
                try:
                    self._sock = self._connect(5.0)
                except (OSError, ValueError):
                    self._sock = None
            if self._sock is not None:
                try:
                    return _rpc_on(self._sock, obj)
                except (OSError, ValueError):
                    self._drop_sock()
        if retry and self.ensure():
            return self.call(obj, retry=False)
        raise OSError("keeper unavailable")

    def open_stream(self, kid, from_pos=0):
        if WIN:
            s = ipc.connect(KEEP_SOCK, 5.0)
        else:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(5.0)
        try:
            if not WIN:
                s.connect(str(KEEP_SOCK))
            r = _rpc_on(s, {"op": "attach", "id": kid, "from": int(from_pos)})
            if not r.get("ok"):
                raise OSError(r.get("err") or "attach failed")
            return s, r
        except BaseException:
            s.close()
            raise

    def open_writer(self):
        if WIN:
            s = ipc.connect(KEEP_SOCK, 60.0)
        else:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(15.0)
        try:
            if not WIN:
                s.connect(str(KEEP_SOCK))
            return s
        except BaseException:
            s.close()
            raise

    def close(self):
        with self._lock:
            self._drop_sock()


_keeper = _KeeperClient()


def stop_keeper():
    """让 keeper 退出，并短暂等待 socket 关闭。"""
    if not _keeper.connect_existing():
        return
    if WIN:
        # 等已认证的进程退出，避免反复打开即将删除的地址文件。
        k = plat.kernel
        h = k.OpenProcess(0x100000, False, _keeper.pid)
        try:
            try:
                _keeper.call({"op": "quit"})
            except OSError:
                pass
            _keeper.close()
            return bool(h and k.WaitForSingleObject(h, 4000) == 0)
        finally:
            if h: k.CloseHandle(h)
    try:
        _keeper.call({"op": "quit"})
    except OSError:
        pass
    _keeper.close()
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        try:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(0.2)
            s.connect(str(KEEP_SOCK))
            s.close()
            time.sleep(0.04)
        except OSError:
            break


class InputError(OSError):
    pass


class UnsayError(Exception):
    pass


def squash(t):
    return "".join(re.sub(r"\[Image #\d+\]", "", t).split())


def same_start(shown, text):
    """agy 的排队列表每条只显示开头，太长或有多行时以 ... 结尾。"""
    cut = shown.endswith("...")
    a, b = squash(shown[:-3] if cut else shown), squash(text)
    return bool(a) and (b.startswith(a) if cut else a == b)


def agy_queue(screen_text):
    """agy 画面上正在排队的话：输入框上方紧挨着的“▸ ”那几行。"""
    rows = [r.rstrip() for r in screen_text.splitlines()]
    rule = lambda r: len(r) > 9 and not r.strip("─")
    at = next((i for i in range(len(rows) - 1, 0, -1) if rows[i].startswith(">") and rule(rows[i - 1])), 0) - 2
    while at >= 0 and not rows[at]:
        at -= 1
    out = []
    while at >= 0 and rows[at].startswith("▸ "):
        out.insert(0, re.sub(r"\s*\(\S+ to send immediately\)$", "", rows[at][2:]))
        at -= 1
    return out


def popped(log, start):
    """Claude 记录里 start 之后“取回排队”的那几条。"""
    with open(log, "rb") as f:
        f.seek(start)
        data = f.read()
    out = []
    for line in data.split(b"\n"):
        if b'"popAll"' in line:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "queue-operation" and isinstance(d.get("content"), str):
                out.append(d["content"])
    return out


class Term:
    def __init__(self, sid, cwd, args, kind="claude", known=True, first="", _restore=None):
        self.sid, self.cwd, self.old = sid, cwd, set()
        self.kind, self.known, self.seen = kind, known, (0, {})  # known：编号是真的，不是新开时先占位的
        self.skip = "--approve" in args or "--skip" in args or "--dangerously-skip-permissions" in args or "--dangerously-bypass-approvals-and-sandbox" in args
        self.had = set() if known else set(tools[kind].index()) if kind == "agy" and kind in tools else set()  # 启动前就有的对话，不能认成新开的
        self.first = first or ""
        self.heard, self.guests = time.time(), []  # 最近一次有输出的时间；接进来的终端窗口
        self.typed, self.keyed, self._in_paste = False, 0.0, False  # 终端画面里有没有未发出去的字；最近按键时间
        self.buf, self.base, self.alive = bytearray(), 0, True
        self.stopped, self.code, self.at, self.ready = False, None, time.time(), False
        self.opening, self._pending = False, None  # 第一句话还在等 Claude 启动完才能送进去
        self.more, self.typing = threading.Condition(), threading.Lock()
        self.size = (110, 32)
        self.view, self.shown, self.eye = screen.Screen(*self.size), 0, threading.Lock()
        self.half = codecs.getincrementaldecoder("utf-8")("replace")
        self.fd, self.kid, self._ssock, self._wsock = -1, None, None, None

        if _restore is not None:
            self._init_restored(*_restore)
            return

        if WIN:
            cmd = list(args)
            if cmd[0] == sys.executable and "-I" in cmd and "-X" not in cmd: cmd[1:1] = ["-X", "utf8"]
        else:
            # 走登录 shell，和平时开终端一样加载 PATH、代理等设置；exec 之后进程号就是 claude 的
            run = args if kind == "shell" else ["/bin/zsh", "-lic", 'cd -- "$1" && shift && exec "$@"', "zsh", cwd, *args]
            cmd = [sys.executable, "-I", str(Path(__file__).resolve()), *run]
        if _keeper.ensure():
            try:
                res = _keeper.call({
                    "op": "spawn", "cmd": cmd, "cwd": cwd, "env": agent_env(kind) if WIN else environment(),
                    "cols": self.size[0], "rows": self.size[1], "meta": self._meta_json(), "shell": kind == "shell",
                }, retry=True)
            except OSError as e:
                print(f"[term] keeper 通信失败，退回本地 pty：{e}", file=sys.stderr)
                res = None
            if res is not None:
                if not res.get("ok"):
                    raise OSError(res.get("err") or "启动失败")
                self.kid = res["id"]
                self.proc = types.SimpleNamespace(pid=int(res["pid"]))
                self.at = float(res.get("at") or self.at)
                try:
                    self._ssock, info = _keeper.open_stream(self.kid, 0)
                    self.base = int(info.get("base") or 0)
                    self._ssock.settimeout(None)
                except OSError:
                    self.alive = False
                    self.code = -1
                    return
                threading.Thread(target=self._read_keeper, daemon=True).start()
                return

        if WIN:
            self.proc = conpty.Process(cmd, cwd, agent_env(kind), *self.size)
            self.proc.sock.settimeout(60)
            self.fd = self.proc.sock.fileno()
            threading.Thread(target=self._read_win, daemon=True).start()
            return
        self.fd, slave = os.openpty()
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, size_bytes(*self.size))
            self.proc = subprocess.Popen(
                cmd, stdin=slave, stdout=slave, stderr=slave, start_new_session=True, env=environment(), cwd=cwd)
        except BaseException:
            os.close(self.fd)
            self.fd = -1
            raise
        finally:
            os.close(slave)
        threading.Thread(target=self.read, daemon=True).start()

    def _init_restored(self, item, meta):
        if WIN: self._owner = meta.get("owner")
        self.sid = str(meta.get("sid") or self.sid)
        self.cwd = str(meta.get("cwd") or self.cwd)
        self.kind = str(meta.get("kind") or self.kind)
        self.known = bool(meta.get("known", True))
        self.old = set(meta.get("old") or ())
        self.had = set(meta.get("had") or ())
        self.skip = bool(meta.get("skip"))
        self.at = float(meta.get("at") or item.get("at") or time.time())
        self.first = str(meta.get("first") or "")
        self.ready = bool(meta.get("ready"))
        self.stopped = bool(meta.get("stopped"))
        self.typed = bool(meta.get("typed", False))
        try:
            self.keyed = float(meta.get("keyed") or 0.0)
        except (TypeError, ValueError):
            self.keyed = 0.0
        self._in_paste = False
        self._pending = meta.get("pending") if isinstance(meta.get("pending"), dict) else None
        self.heard = float(item.get("heard") or time.time())
        self.size = (int(item.get("cols") or 110), int(item.get("rows") or 32))
        self.view = screen.Screen(*self.size)
        self.kid = item["id"]
        self.proc = types.SimpleNamespace(pid=int(item["pid"]))
        self.alive = bool(item.get("alive"))
        self.code = item.get("code")
        self._ssock, info = _keeper.open_stream(self.kid, 0)
        self.base = int(info.get("base") or 0)
        target_end = int(info.get("end") or 0)
        exited = False
        while self.base + len(self.buf) < target_end or not info.get("alive"):
            try:
                kind, payload = _recv_frame(self._ssock)
            except OSError:
                exited = True
                if self.code is None:
                    self.code = -1
                break
            if kind == T_OUT and len(payload) >= 8:
                self._append_at(struct.unpack_from(">Q", payload)[0], payload[8:])
            elif kind == T_EXIT:
                try:
                    self.code = json.loads(payload.decode("utf-8")).get("code")
                except ValueError:
                    pass
                exited = True
                break
        if exited:
            self.alive = False
            self._close_sockets()
            self._drop_in_keeper()
        else:
            self._ssock.settimeout(None)
            threading.Thread(target=self._read_keeper, daemon=True).start()
            if self._pending:
                self.opening = True
                self._start_later()

    def _meta_json(self):
        return json.dumps({
            **({"owner": getattr(self, "_owner", None)} if WIN else {}),
            "sid": self.sid, "cwd": self.cwd, "kind": self.kind, "known": self.known,
            "old": sorted(self.old), "had": sorted(self.had), "skip": self.skip,
            "at": self.at, "first": self.first, "ready": self.ready,
            "stopped": self.stopped, "typed": self.typed, "keyed": self.keyed, "pending": self._pending,
        }, ensure_ascii=False, separators=(",", ":"))

    def _save_meta(self):
        if self.kid:
            try:
                _keeper.call({"op": "meta", "id": self.kid, "meta": self._meta_json()})
            except OSError:
                pass

    def _drop_in_keeper(self):
        if self.kid:
            try:
                _keeper.call({"op": "drop", "id": self.kid})
            except OSError:
                pass

    def _close_sockets(self):
        if self._ssock is not None:
            try:
                self._ssock.close()
            except OSError:
                pass
            self._ssock = None
        with self.typing:
            if self._wsock is not None:
                try:
                    self._wsock.close()
                except OSError:
                    pass
                self._wsock = None

    def _append(self, data):
        with self.more:
            self.heard = time.time()
            self.buf += data
            self.base += _trim_buf(self.buf)
            self.more.notify_all()

    def _append_at(self, offset, data):
        with self.more:
            self.heard = time.time()
            end = self.base + len(self.buf)
            if not self.buf and self.base == 0:
                self.base = offset
            elif offset > end:
                self.buf.clear()
                self.base = offset
            elif offset < end:
                data = data[end - offset:]
            if data:
                self.buf += data
                self.base += _trim_buf(self.buf)
            self.more.notify_all()

    def _read_keeper(self):
        got_exit = False
        try:
            while True:
                kind, payload = _recv_frame(self._ssock)
                if kind == T_OUT and len(payload) >= 8:
                    self._append_at(struct.unpack_from(">Q", payload)[0], payload[8:])
                elif kind == T_EXIT:
                    try:
                        self.code = json.loads(payload.decode("utf-8")).get("code")
                    except ValueError:
                        pass
                    got_exit = True
                    break
        except OSError:
            if self.code is None:
                self.code = -1
            _keeper.close()
        with self.more:
            self.alive = False
            self.more.notify_all()
        self._close_sockets()
        if got_exit:
            self._drop_in_keeper()

    def _read_win(self):
        while True:
            try: data = self.proc.sock.recv(65536)
            except TimeoutError: continue
            except OSError: break
            if not data: break
            self._append(data)
        self.code = self.proc.wait()
        self.proc.close()
        self.fd = -1
        with self.more:
            self.alive = False
            self.more.notify_all()

    def read(self):
        while True:
            try:
                data = os.read(self.fd, 65536)
            except OSError:
                data = b""
            if not data:
                break
            self._append(data)
        self.code = self.proc.wait()
        with self.more:
            self.alive = False
            self.more.notify_all()
        with self.typing:
            if self.fd >= 0:
                os.close(self.fd)
                self.fd = -1

    def look(self):
        """现在屏幕上的文字。平时不算，要看时才把新来的输出补上。"""
        with self.eye:
            with self.more:
                end = self.base + len(self.buf)
                at = max(self.shown, self.base, end - 300_000)  # 攒得太多就只看后面的，画面很快会重画完整
                data, self.shown = bytes(self.buf[at - self.base:]), end
            self.view.feed(self.half.decode(data))
            return self.view.text()

    def _job_pids(self):
        if not self.kid:
            return self.proc.job.pids()
        try:
            r = _keeper.call({"op": "pids", "id": self.kid})
            return r.get("pids", []) if r and r.get("ok") else []
        except OSError:
            return []

    def _registration(self, read):
        # 包装器可能启动多个 Agent。认过的进程可切换会话，其他候选不能抢走它。
        pids = self._job_pids()
        owner = getattr(self, "_owner", None)
        hits = {}
        for pid in ([owner] if owner in pids else pids):
            try:
                d = read(pid)
            except (OSError, ValueError):
                continue
            if isinstance(d, dict) and d.get("pid") == pid and (d.get("sessionId") or self.kind == "dsh"):
                hits[pid] = d
        match = [p for p, d in hits.items() if d.get("sessionId") == self.sid]
        if len(match) == 1:
            owner = match[0]
        elif len(hits) == 1 and (not self.known or owner in hits):
            owner = next(iter(hits))
        else:
            return {}
        self._owner = owner
        return hits[owner]

    def info(self):
        """Claude（含套壳）自己登记的状态：当前对话编号（/clear 之后会变）、空闲还是忙。"""
        if self.kind == "shell":
            return {}
        if agents.family(self.kind) != "claude":
            return self.other()
        a = agents.get(self.kind)
        run_dir = (Path(a["dir"]) / "sessions") if a else RUNNING
        try:
            if WIN:
                def read(pid):
                    p = run_dir / f"{pid}.json"
                    if p.stat().st_mtime < self.at - 1:
                        return {}
                    return json.loads(p.read_text(encoding="utf-8"))
                d = self._registration(read)
                if not d:
                    return {}
            else:
                d = json.loads((run_dir / f"{self.proc.pid}.json").read_text())
        except (OSError, ValueError):
            return {}
        changed = not self.ready
        self.ready = True
        now = d.get("sessionId")
        if now and now != self.sid:
            self.old.add(self.sid)
            self.old.discard(now)
            self.sid = now
            changed = True
        if changed:
            self._save_meta()
        return d

    def other(self):
        """Codex、agy、pi 没有登记文件，从它们自己的记录里看；dsh 从登记文件拿；半秒内不重复查。"""
        if time.time() - self.seen[0] < 0.5:
            return self.seen[1]
        self.seen = (time.time(), self.seen[1])
        tool, d = tools[self.kind], {}
        if self.kind == "dsh":
            reg = self._registration(tool.run_info) if WIN else tool.run_info(self.proc.pid)
            if reg:
                now = str(reg.get("sessionId") or "").lower()
                if not self.known and now:
                    with _claim_lock:
                        if not self.known:
                            self.old.add(self.sid)
                            self.sid, self.known = now, True
                            self._save_meta()
                st = str(reg.get("status") or "")
                if st == "starting":
                    st = ""
                d = {
                    "sessionId": self.sid,
                    "status": st,
                    "now": str(reg.get("now") or ""),
                    "ask": reg.get("ask"),
                    "model": str(reg.get("model") or ""),
                    "effort": str(reg.get("effort") or ""),
                }
                if self.known and st in ("idle", "busy", "waiting") and not self.ready:
                    self.ready = True
                    self._save_meta()
            elif self.known:
                d = {"sessionId": self.sid, "status": tool.status(self.sid)}
                if not self.ready:
                    self.ready = True
                    self._save_meta()
            self.seen = (time.time(), d)
            return d
        if not self.known:
            with _claim_lock:
                if not self.known:
                    if self.kind == "codex":
                        pending = sorted((t for t in alive() if t.kind == "codex" and not t.known), key=lambda x: x.at)
                        for t in pending:
                            now = tool.born(t.cwd, t.at - 1, {x.sid for x in terms}, t.first, t.at)
                            if now and now not in t.had:
                                t.old.add(t.sid)
                                t.sid, t.known = now, True
                                t._save_meta()
                    else:
                        if WIN and self.kind == "agy":
                            now = tool.opened_by(self._job_pids())
                        else:
                            now = tool.opened_by(self.proc.pid) if self.kind == "agy" else tool.born(self.cwd, self.at - 1, {t.sid for t in terms})
                        if now and now not in self.had:
                            self.old.add(self.sid)
                            self.sid, self.known = now, True
                            self._save_meta()
        if self.known:
            d = {"sessionId": self.sid, "status": tool.status(self.sid)}
            if not self.ready:
                self.ready = True
                self._save_meta()
            if self.kind == "agy":
                seen = self.look()
                quiet_for = time.time() - self.heard
                bg = tool.bg_tasks(seen)
                if bg:
                    d["bg"] = bg
                if d.get("status") == "idle":
                    if bg:
                        d["status"] = "shell"
                    elif quiet_for <= 6 and tool.activity(seen):
                        d["status"] = "busy"
                elif d.get("status") == "busy" and quiet_for > 8 and not bg and getattr(tool, "at_idle_prompt", None) and tool.at_idle_prompt(seen):
                    d["status"] = "idle"
        if time.time() - self.heard > 2 and d.get("status") in (None, "busy") and ASKING.search("\n".join(self.look().rstrip().splitlines()[-18:])):
            d["status"] = "waiting"  # 忙的时候画面一直在动；停住不动又有这些字，就是在等人确认
        self.seen = (time.time(), d)
        return d

    def write(self, data):
        with self.typing:
            self.put(data)

    def _split_paste(self, data):
        out, pastes, i, n = bytearray(), [], 0, len(data)
        while i < n:
            if self._in_paste:
                j = data.find(b"\x1b[201~", i)
                if j == -1:
                    pastes.append(data[i:])
                    break
                pastes.append(data[i:j])
                self._in_paste = False
                i = j + 6
            else:
                j = data.find(b"\x1b[200~", i)
                if j == -1:
                    out += data[i:]
                    break
                out += data[i:j]
                self._in_paste = True
                i = j + 6
        return bytes(out), pastes

    def key(self, data):
        """用户在终端画面里按键：更新 keyed/typed 标记后再写入。忽略终端自动应答。"""
        if isinstance(data, str):
            data = data.encode()
        if data:
            outside, pastes = self._split_paste(data)
            outside_user = AUTO_REPLIES.sub(b"", outside)
            if pastes or outside_user:
                self.keyed = time.time()
                old_typed = self.typed
                if any(b in outside_user for b in (b"\r", b"\x03", b"\x15")):
                    self.typed = False
                elif any(p for p in pastes) or any(b >= 0x20 and b != 0x7F for b in ESC_SEQ.sub(b"", outside_user)):
                    # 它在问要不要执行时按的 1、y 之类是回答，不是没发出去的字
                    self.typed = self.typed or self.info().get("status") != "waiting"
                if self.typed != old_typed:
                    self._save_meta()
        return self.write(data)

    def _put_win(self, data):
        if not self.alive:
            raise OSError("已结束")
        if not data:
            return
        if self.kid:
            kid = self.kid.encode()
            head = struct.pack(">H", len(kid)) + kid
        try:
            if self.kid is None:
                for i in range(0, len(data), 16384):
                    self.proc.sock.sendall(data[i:i+16384])
                return
            if self._wsock is None:
                self._wsock = _keeper.open_writer()
            s = self._wsock
            for i in range(0, len(data), 16384):
                _send_frame(s, T_WRITE, head + data[i:i+16384])
                kind, payload = _recv_frame(s)
                r = json.loads(payload) if kind == T_JSON else {}
                if not r.get("ok"):
                    raise InputError("输入过多" if r.get("err") == "输入过多" else "终端输入已关闭")
        except (OSError, ValueError) as e:
            if self._wsock:
                self._wsock.close()
                self._wsock = None
            # 不重发已写入的正文，避免重复执行命令。
            if self._in_paste or b"\x1b[200~" in data or b"\x1b[201~" in data:
                self._in_paste = False
                try:
                    if self.kid is None:
                        self.proc.sock.send(b"\x1b[201~")
                    else:
                        with _keeper.open_writer() as reset:
                            _send_frame(reset, T_WRITE, head + b"\x1b[201~")
                except OSError:
                    pass
            if isinstance(e, InputError): raise
            if isinstance(e, TimeoutError): raise InputError("输入超时，请检查终端画面") from None
            raise InputError("终端连接已断开") from None

    def put(self, data):
        if WIN: return self._put_win(data)
        if self.kid is not None:
            if not self.alive:
                raise OSError("已结束")
            if not data:
                return
            if self._wsock is None:
                self._wsock = _keeper.open_writer()
            kbytes = self.kid.encode("utf-8")
            head = struct.pack(">H", len(kbytes)) + kbytes
            try:
                for i in range(0, len(data), 65536):
                    _send_frame(self._wsock, T_WRITE, head + data[i:i + 65536])
                    kind, payload = _recv_frame(self._wsock)
                    if kind != T_JSON or not json.loads(payload.decode("utf-8")).get("ok"):
                        raise OSError("已结束")
            except (OSError, ValueError):
                if self._wsock is not None:
                    try:
                        self._wsock.close()
                    except OSError:
                        pass
                    self._wsock = None
                raise OSError("已结束")
            return
        while data:
            if self.fd < 0:
                raise OSError("已结束")
            data = data[os.write(self.fd, data):]

    def later(self, text, images):
        """带图片的第一句话或恢复会话后的斜杠命令，等终端就绪后再打进去。"""
        self.opening = True
        self._pending = {"text": text, "images": list(images)}
        self._save_meta()
        self._start_later()

    def cancel_pending(self):
        """还在启动排队里、还没送进终端的话，直接取消并返回原始内容。"""
        with self.typing:
            p = self._pending
            if not p:
                return None
            self._pending = None
            self.opening = False
            self._save_meta()
            return dict(p)

    def _start_later(self):
        def run():
            while self.alive and self.info().get("status") != "idle":
                time.sleep(0.1)
            if not self.alive:
                self.opening = False
                return
            time.sleep(0.8)
            if self.kind in ("codex", "agy"):
                # 这两家的“就绪”是从记录里看的，画面可能还没出来；等画面停稳、也没有在问别的，才送进去
                while self.alive and (time.time() - self.at < 3 or time.time() - self.heard < 1 or ASKING.search("\n".join(self.look().rstrip().splitlines()[-18:]))):
                    time.sleep(0.2)
            if not self.alive:
                self.opening = False
                return
            with self.typing:
                p = self._pending
                if not p:
                    self.opening = False
                    return
                self._pending = None
                self._save_meta()
            try:
                self.say(p["text"], p["images"])
            except OSError:
                pass
            time.sleep(0.5)
            self.opening = False
        threading.Thread(target=run, daemon=True).start()

    def attach(self, path):
        """贴入图片路径，Claude 会把它变成 [Image #1]；等它出现再继续。"""
        with self.more:
            at = self.base + len(self.buf)
        self.put(b"\x1b[200~" + path.encode() + b"\x1b[201~")
        with self.more:
            self.more.wait_for(lambda: not self.alive or b"Image" in self.buf[max(0, at - self.base):], 3)
        time.sleep(0.05)
        self.put(b" ")

    def _clean(self, more=0):
        """清空输入框。agy 不要按新消息长度狂发几百个 Delete，避免把 TUI 输入队列堵死吞掉回车。"""
        if self.kind == "pi":
            self.put(b"\x05" + b"\x15\x7f" * 30)
        elif self.kind == "dsh":
            self.put(b"\x05\x15")
        elif agents.family(self.kind) == "claude":
            self.put(b"\x1b[101;5u" + b"\x1b[117;5u" * 300)
        elif self.kind == "agy":
            if self.typed:
                self.put(b"\x05" + b"\x15" * 16 + b"\x1b[3~" * min(max(more, 0), 40))
            else:
                self.put(b"\x05" + b"\x15" * 4)
        else:
            self.put(b"\x05" + b"\x15" * 60 + b"\x1b[3~" * more)

    def say(self, text, images=()):
        """像人一样打字：小段送入，换行用 Ctrl+J。整段贴入会被 Claude 当成“粘贴的外来内容”。"""
        text = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", "", text.replace("\r\n", "\n").replace("\t", "    ")).strip()
        if re.search(r"(^|\s)@\S*$|\\$", text):
            text += " "  # 结尾是 @文件 或反斜杠时，直接回车会变成选补全或换行
        with self.typing:
            before_status = self.info().get("status")
            # 先清掉输入框里的残留：中断后 Claude 会把上一句放回去，不清就会和新的一句连在一起
            # （Ctrl+E 一次、Ctrl+U 多次；要用转义写法，连着的原始控制字符会被当成文字丢掉）
            if self.kind in ("pi", "dsh"):
                self._clean()
                time.sleep(0.1)
                self.put(b"\x1b[200~" + text.encode() + b"\x1b[201~")
                time.sleep(0.15)
                self.put(b"\r")
            else:
                self._clean(40 if self.kind == "agy" else 0)
                time.sleep(0.1)
                command = text.startswith("/")  # 命令必须在最前面，图片放后面
                for path in () if command else images:
                    self.attach(path)
                for i in range(0, len(text), 100):
                    self.put(text[i:i + 100].encode())
                    time.sleep(0.02)
                if command and images:
                    self.put(b" ")
                    for path in images:
                        self.attach(path)
                # Codex 和 agy 收到长段多行文字后需要多等片刻，避免紧跟着的回车被当成粘贴换行吞掉
                wait_enter = 0.45 if self.kind == "agy" and len(text) > 120 else (0.4 if self.kind == "codex" else 0.15)
                time.sleep(wait_enter)
                now = self.turns()
                self.put(b"\r")
                if self.kind in ("codex", "agy") and before_status != "busy":
                    # 窗口大小变化或长文本渲染时 Codex/agy 可能吞掉回车：确认真的开始了，没开始就补回车（agy 必要时补一次重绘）
                    def _started():
                        return self.turns() != now or tools[self.kind].status(self.sid) in ("busy", "waiting")
                    for _ in range(10):
                        time.sleep(0.2)
                        if _started():
                            break
                    else:
                        self.put(b"\r")
                        if self.kind == "agy":
                            for _ in range(8):
                                time.sleep(0.2)
                                if _started():
                                    break
                            else:
                                c, r = self.size
                                self.resize(c, max(5, r - 1))
                                time.sleep(0.08)
                                self.resize(c, r)
                                time.sleep(0.12)
                                self.put(b"\r")
        old_typed = self.typed
        self.typed = False
        self.keyed = time.time()
        if old_typed:
            self._save_meta()

    def unsay(self, text, rest=(), log=None):
        """撤回一条还在排队的话。三家都是按“上”把排队的全部取回输入框，所以取回后清掉，再把其余的按原顺序排回去。
        rest：网页知道的其余几条 [(正文, 图片)]；log：Claude 的对话记录，用来核对到底取回了哪些。撤不了就抛 UnsayError。"""
        gone = "这条已经送到了，撤不回来"
        with self.typing:
            if self.info().get("status") != "busy" or ASKING.search("\n".join(self.look().rstrip().splitlines()[-18:])):
                raise UnsayError("现在撤不了，请看终端画面")  # 在等确认时按“上”会变成选选项
            if self.kind == "agy":
                before = agy_queue(self.look())
                if not any(same_start(x, text) for x in before):
                    raise UnsayError(gone)
                known = [text, *(t for t, _ in rest)]
                if not all(any(same_start(x, t) for t in known) for x in before):
                    raise UnsayError("终端里还排着别的话，请到终端画面里按“上”撤回")
                read = lambda: before if not agy_queue(self.look()) else None
            elif self.kind == "dsh":
                reg = tools["dsh"].run_info(self.proc.pid) or {}
                if "queue" not in reg:
                    raise UnsayError("这个对话是旧版本开的，结束后重新接上才能撤回")
                if not any(squash(x) == squash(text) for x in reg["queue"]):
                    raise UnsayError(gone)
                old = reg.get("took")
                def read():
                    now = (tools["dsh"].run_info(self.proc.pid) or {}).get("took")
                    return now[1] if now and now != old else None
            else:
                if not log:
                    raise UnsayError("找不到这个对话的记录，请到终端画面里撤回")
                start = os.path.getsize(log)
                read = lambda: popped(log, start)
            self._clean()
            time.sleep(0.1)
            self.put(b"\x1b[A")
            took, end = None, time.time() + 2.5
            while not took and time.time() < end:
                time.sleep(0.1)
                took = read()
            if took and self.kind not in ("agy", "dsh"):
                time.sleep(0.15)  # 一条一行，等它写完
                took = read()
            self._clean(sum(map(len, [text, *(t for t, _ in rest)])) + 50 if self.kind == "agy" else 0)
            time.sleep(0.15)
        if not took:
            raise UnsayError(gone)
        same = same_start if self.kind == "agy" else lambda x, t: squash(x) == squash(t)
        left, hit = list(rest), False
        back = []
        for x in took:
            if not hit and same(x, text):
                hit = True
                continue
            i = next((i for i, (t, _) in enumerate(left) if same(x, t)), -1)
            back.append(left.pop(i) if i >= 0 else (x, ()))
        for t, images in back:
            self.say(t, images)
        if not hit:
            raise UnsayError(gone)

    def trust(self):
        """选了“不用逐步确认”时，Claude 启动前问的“信任这个目录吗”替用户答“是”：目录就是他自己选的。
        只认这一种问法；还问到别的（主目录、其他 worktree）或选了“每步都要确认”，仍留给用户自己答。"""
        def run():
            end, last, sent, since = time.time() + 60, None, 0, 0
            while self.alive and time.time() < end and not self.info():  # 有登记就是已经进对话了
                time.sleep(0.15)
                rows = [r.strip(" │") for r in self.look().splitlines()]
                yes = next((i for i, r in enumerate(rows) if TRUST_YES.fullmatch(r)), -1)
                now = next((i for i, r in enumerate(rows) if r.startswith("❯")), -1)
                if yes < 0 or now < 0 or not any(TRUST_ASK.fullmatch(r) for r in rows):
                    continue
                at = now - yes
                if at != last:
                    last, sent, since = at, 0, time.time()
                # 每到一个位置只按一下，等画面真的变了再按下一下：电脑忙时重复按会绕回“No, exit”
                if sent and time.time() - sent < 8 or time.time() - since < 0.3:
                    continue
                try:
                    self.write(b"\r" if at == 0 else b"\x1b[B" if at < 0 else b"\x1b[A")
                except OSError:
                    return
                sent = time.time()
        threading.Thread(target=run, daemon=True).start()

    def turns(self):
        if self.kind == "codex":
            return tools["codex"].turns(self.sid)
        if self.kind == "agy":
            return tools["agy"].turns(self.sid)
        return 0

    def resize(self, cols, rows):
        if self.kid is not None:
            if not self.alive:
                return
            self.look()
            self.size = struct.unpack("HHHH", size_bytes(cols, rows))[1::-1]
            with self.eye:
                self.view.resize(*self.size)
            _keeper.call({"op": "resize", "id": self.kid, "cols": self.size[0], "rows": self.size[1]})
            return
        if self.fd >= 0:
            self.look()
            self.size = struct.unpack("HHHH", size_bytes(cols, rows))[1::-1]
            with self.eye:
                self.view.resize(*self.size)
            if WIN: return self.proc.resize(*self.size)
            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, size_bytes(cols, rows))

    def stop(self):
        self.stopped = True
        self._save_meta()
        if self.kind in ("codex", "pi", "dsh") and self.info().get("status") == "busy":
            try:
                self.write(b"\x1b")  # 先发 Esc 中断正在跑的请求
                time.sleep(0.6 if self.kind == "codex" else 0.3)
            except OSError:
                pass
        if WIN:
            for sig, wait in ((1 if self.kind == "shell" else 15, 2), (9, 2)):
                if not self.alive: return
                try:
                    if self.kid is not None:
                        _keeper.call({"op": "signal", "id": self.kid, "sig": sig})
                    else:
                        self.proc.signal(sig)
                except OSError:
                    pass
                with self.more:
                    self.more.wait_for(lambda: not self.alive, wait)
            return
        # 交互式 shell 不理 SIGTERM，关终端窗口发的是 SIGHUP，它会把里面跑的程序一起带走
        for sig, wait in ((signal.SIGHUP, 2), (signal.SIGKILL, 2)) if self.kind == "shell" else ((signal.SIGTERM, 4), (signal.SIGHUP, 2), (signal.SIGKILL, 2)):
            if not self.alive:
                return
            try:
                if self.kid is not None:
                    _keeper.call({"op": "signal", "id": self.kid, "sig": int(sig)})
                else:
                    os.killpg(self.proc.pid, sig)
            except OSError:
                pass
            with self.more:
                self.more.wait_for(lambda: not self.alive, wait)

    def busy(self):
        """普通终端里有没有程序正在跑：前台的不是 shell 自己。"""
        if self.kid is not None:
            if not self.alive:
                return False
            try:
                r = _keeper.call({"op": "fg", "id": self.kid})
                return bool(r and r.get("ok") and r.get("pgrp") not in (0, self.proc.pid))
            except OSError:
                return False
        if WIN: return self.alive and self.proc.job.busy()
        with self.typing:
            try:
                return self.fd >= 0 and os.tcgetpgrp(self.fd) not in (0, self.proc.pid)
            except OSError:
                return False

    def tail(self, n=6, most=600):
        """没能正常启动或中途退出时，取最后几行文字给网页看原因。"""
        t = bytes(self.buf[-6000:]).decode("utf-8", "replace")
        t = re.sub(r"\x1b\[\d*C", " ", t)
        t = re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[\[(][0-9;?<>=]*[ -/]*[@-~]|\x1b.", "", t)
        lines = [x.strip() for x in re.split(r"[\r\n]+", t) if x.strip()]
        return "\n".join(lines[-n:])[-most:]


tools = {}  # 由 server.py 填入 codex、agy、pi、dsh 模块
ASKING = re.compile(r"Do you trust|Would you like to|Do you want to|Press enter to (confirm|continue)|enter Confirm|Yes, (I trust|proceed|continue|and )|Project trust|Trust \(this session only\)|Trust parent folder", re.I)


TRUST_ASK = re.compile(r"Trust this (folder|repository)\?")
TRUST_YES = re.compile(r"(❯ *)?Yes, I trust this (folder|repository)")


def alive():
    return [t for t in terms if t.alive]


def sids():
    for t in alive():
        t.info()
    return {t.sid for t in alive()}


def of(sid):
    """这个对话在网页里开着的终端；没有则为 None。"""
    for t in alive():
        t.info()
        if t.sid == sid:
            return t
    return None


def start(sid, cwd, args, kind="claude", known=True, first=""):
    with lock:
        terms[:] = [t for t in terms if t.alive or time.time() - t.at < 3600 and t.sid != sid]
        t = Term(sid, cwd, args, kind, known, first=first)
        terms.append(t)
        if t.skip and agents.family(kind) == "claude":
            t.trust()
        return t


def open_shells():
    return [t for t in shells if t.alive]


def shell_of(sid):
    return next((t for t in open_shells() if t.sid == sid), None)


def start_shell(sid, cwd):
    """开一个普通终端；太多了返回 None。"""
    with lock:
        shells[:] = open_shells()
        if len(shells) >= MOST_SHELLS:
            return None
        if WIN:
            for name in ("pwsh.exe", "powershell.exe", os.environ.get("COMSPEC") or "cmd.exe"):
                try: args = plat.resolve([name])
                except FileNotFoundError: continue
                t = Term(sid, cwd, args, "shell")
                break
            else: raise OSError("找不到可用的终端")
        else:
            t = Term(sid, cwd, [os.environ.get("SHELL") or "/bin/zsh", "-il"], "shell")
        shells.append(t)
        return t


def restore():
    """启动时从 keeper 接回还在运行的终端和普通终端；出错只写日志，不影响服务启动。"""
    count = 0
    try:
        if not _keeper.connect_existing():
            return 0
        res = _keeper.call({"op": "list"})
        if not res or not res.get("ok"):
            return 0
        with lock:
            have = {t.kid for t in terms + shells if t.kid}
            for item in res.get("terms") or ():
                kid = item.get("id")
                if not kid or kid in have:
                    continue
                try:
                    meta = json.loads(item.get("meta") or "{}")
                    if not isinstance(meta, dict) or not meta.get("sid"):
                        continue
                except ValueError:
                    continue
                if meta.get("kind") == "shell":
                    if not item.get("alive"):
                        try:
                            _keeper.call({"op": "drop", "id": kid})
                        except OSError:
                            pass
                        continue
                    t = Term(meta["sid"], meta.get("cwd") or "/", [], "shell", True, _restore=(item, meta))
                    if t.alive:
                        shells.append(t)
                        count += 1
                else:
                    t = Term(meta["sid"], meta.get("cwd") or "/", [], meta.get("kind") or "claude",
                             bool(meta.get("known", True)), meta.get("first") or "", _restore=(item, meta))
                    terms.append(t)
                    count += 1
                have.add(kid)
    except Exception as e:
        print(f"[term] restore 失败：{e}", file=sys.stderr)
    return count


def state(sid):
    """给网页的状态：on 是否在网页里开着，moved 对话换了新编号，failed 刚才意外退出的原因。"""
    t = of(sid)
    if t:
        d = t.info()
        return {"on": True, "status": "busy" if t.opening and d.get("status") == "idle" else d.get("status") or "", "age": round(time.time() - t.at, 1), "cwd": t.cwd, "kind": t.kind, "guests": len(t.guests), "quiet": round(time.time() - t.heard)}
    for t in reversed(terms):
        if t.alive and sid in t.old:
            return {"on": False, "moved": t.sid, "kind": t.kind}
        if not t.alive and t.sid == sid:
            return {"on": False, "failed": "" if t.ready else t.tail() or "没有留下原因"} if t.code and not t.stopped else {"on": False}
    return {"on": False}


def stop_all(quit_keeper=False):
    jobs = [threading.Thread(target=t.stop) for t in alive() + open_shells()]
    for j in jobs:
        j.start()
    for j in jobs:
        j.join()
    if quit_keeper:
        stop_keeper()


# ---------- “终端”App 接进来：同一个画面，两边都能打字，关掉窗口不影响对话 ----------
# 回放旧画面时去掉里面的终端查询，否则终端会再回答一遍，变成乱输入
ASKS = re.compile(rb"\x1b\[[>=?]?[0-9;]*c|\x1b\[\??[56]n|\x1b\[\?u|\x1b\[>[0-9]*q|\x1b\[\?[0-9]+\$p|\x1b\][0-9]+;(?:[0-9]+;)?\?(?:\x07|\x1b\\)|\x1b[P_][^\x1b]*\x1b\\")
# 网页终端对终端查询的自动应答和焦点通知：不算用户按键，也不更新 keyed
AUTO_REPLIES = re.compile(
    rb"\x1b\[[?>=][0-9;]*c|\x1b\[\??[0-9]+;[0-9]+R|\x1b\[\??[0-9]+n|\x1b\[\?[0-9]+u|\x1b\[\??[0-9;]+\$y"
    rb"|\x1b\[[IO]|\x1b\][0-9]+;[^\x07\x1b]*(?:\x07|\x1b\\)|\x1bP[^\x1b]*\x1b\\"
)
ESC_SEQ = re.compile(rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[P_^X][^\x1b]*\x1b\\|\x1b\[[0-?]*[ -/]*[@-~]|\x1bO[@-~]|\x1b.|\x1b")
GUEST_RETRY = 60.0


def serve_guests():
    if WIN:
        try: s, key = ipc.listen(DOOR)
        except OSError: return None

        s.settimeout(1)
        pending = threading.BoundedSemaphore(32)
        def accept(c):
            try: ok = ipc.authenticate(c, key)
            finally: pending.release()
            if ok: guest(c)

    else:
        try:
            DOOR.unlink()
        except FileNotFoundError:
            pass
        s = socket.socket(socket.AF_UNIX)
        old = os.umask(0o177)
        try:
            s.bind(str(DOOR))
        finally:
            os.umask(old)
        s.listen(8)

    def loop():
        if WIN: check = time.monotonic() + 1
        while True:
            try:
                if WIN:
                    if time.monotonic() >= check:
                        check = time.monotonic() + 1
                        port = s.getsockname()[1]
                        try: addr = ipc.address(DOOR)
                        except OSError: addr = None
                        if addr != (port, key):
                            try: ipc.publish(DOOR, port, key)
                            except OSError: pass
                    try: c, _ = s.accept()
                    except TimeoutError: continue
                else:
                    c, _ = s.accept()
            except OSError:
                break
            if WIN:
                if not pending.acquire(False):
                    c.close()
                    continue
                threading.Thread(target=accept, args=(c,), daemon=True).start()
                continue
            threading.Thread(target=guest, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return s


def guest(c):
    """一行 JSON 打招呼，之后每一段是 1 字节类型 + 4 字节长度 + 内容；k 是按键，s 是窗口大小；v>=2 时服务端也按同格式回传 d/e/n。"""
    f, me, t = c.makefile("rb"), None, None
    try:
        d = json.loads(f.readline(4000))
        v2 = int(d.get("v") or 0) >= 2
        put_out = (lambda k, b: c.sendall(k + struct.pack(">I", len(b)) + b)) if v2 else (lambda k, b: c.sendall(b) if b else None)
        t = of(d["id"]) or next((x for x in alive() if d["id"] in x.old), None)
        if not t:
            msg = "这个对话已经不在网页里运行了。".encode()
            return put_out(b"n", msg) if v2 else c.sendall(msg + b"\r\n")
        me = {"tty": str(d.get("tty") or "")}
        t.guests.append(me)

        def show():
            try:
                with t.more:
                    old, at = ASKS.sub(b"", bytes(t.buf)), t.base + len(t.buf)
                if old:
                    put_out(b"d", old)
                t.resize(d["cols"], d["rows"] - 1)  # 差一行，保证大小一定有变化，让它重画一遍
                time.sleep(0.1)
                t.resize(d["cols"], d["rows"])
                while True:
                    with t.more:
                        t.more.wait_for(lambda: not t.alive or t.base + len(t.buf) > at, 30)
                        new, at, on = bytes(t.buf[max(0, at - t.base):]), t.base + len(t.buf), t.alive
                    if new:
                        put_out(b"d", new)
                    if not on:
                        if v2:
                            put_out(b"e", b"")
                        break
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        threading.Thread(target=show, daemon=True).start()
        while True:
            h = f.read(5)
            if len(h) < 5:
                break
            data = f.read(struct.unpack(">I", h[1:])[0])
            if h[:1] == b"s":
                t.resize(*struct.unpack(">HH", data))
            else:
                t.key(data)
    except (OSError, ValueError, KeyError, TypeError, struct.error):
        pass
    finally:
        if me and me in t.guests:
            t.guests.remove(me)
        c.close()


def _guest_connect(door, sid, tty_name, cols, rows):
    if WIN:
        c = ipc.connect(door)
    else:
        c = socket.socket(socket.AF_UNIX)
    try:
        if not WIN:
            c.connect(str(door))
        c.sendall(json.dumps({"id": sid, "tty": tty_name, "cols": cols, "rows": rows, "v": 2}).encode() + b"\n")
        return c
    except OSError:
        c.close()
        raise


def _visit_win(console, sid, door, retry):
    keys = queue.Queue(128)
    size = os.get_terminal_size(1)
    try: c = _guest_connect(door, sid, "Windows", *size)
    except OSError: return "对话管理没有在运行，接不上。"
    console.listen(keys.put)
    try:
        while True:
            buf = bytearray()
            try:
                with c:
                    while True:
                        now = os.get_terminal_size(1)
                        if size != now:
                            size = now
                            c.sendall(b"s" + struct.pack(">IHH", 4, *size))
                        if not keys.empty():
                            data = keys.get()
                            if not data: return "已断开。"
                            c.sendall(b"k" + struct.pack(">I", len(data)) + data)
                        if not select.select([c], [], [], 0 if not keys.empty() else 0.04)[0]: continue
                        chunk = c.recv(65536)
                        if not chunk: break
                        buf += chunk
                        while len(buf) >= 5:
                            k, n = struct.unpack_from(">cI", buf)
                            if n > MAX_FRAME: raise OSError("终端消息过长")
                            if len(buf) < n + 5: break
                            body = bytes(buf[5:n+5])
                            del buf[:n+5]
                            if k == b"d": console.write(body)
                            elif k == b"e": return "\n对话已结束，记录都在。"
                            elif k == b"n": return "\n" + body.decode("utf-8", "replace")
            except OSError:
                pass
            console.write("\r\n对话管理在重启，正在重新接上…\r\n".encode())
            deadline = time.monotonic() + retry
            while time.monotonic() < deadline:
                try:
                    ch = keys.get(timeout=0.3)
                    if not ch or b"\x03" in ch: return "\n已断开。"
                except queue.Empty:
                    pass
                try: c = _guest_connect(door, sid, "Windows", *size)
                except OSError: continue
                console.write(b"\x1b[2J\x1b[H")
                break
            else: return "\n对话管理没有恢复，已断开。"
    finally:
        c.close()
        console.write(b"\x1b[?1049l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?2004l\x1b[?2026l\x1b[<u\x1b[>4;0m\x1b[?25h\x1b[0m")


def visit(sid, door=None, retry_seconds=None):
    """在“终端”App 里运行的这一头；server 重启断开后最多重试 60 秒自动接回。"""
    door = door or DOOR
    retry_seconds = GUEST_RETRY if retry_seconds is None else retry_seconds
    if WIN:
        try:
            with conpty.Console() as console:
                bye = _visit_win(console, sid, door, retry_seconds)
            print(bye)
        except OSError:
            sys.exit("无法接入，请在 Windows 终端里重试。")
        return
    size = lambda: os.get_terminal_size(0)
    tty_name = os.ttyname(0)
    try:
        c = _guest_connect(door, sid, tty_name, size().columns, size().lines)
    except OSError:
        sys.exit("对话管理没有在运行，接不上。")
    r, w = os.pipe()
    os.set_blocking(w, False)
    signal.set_wakeup_fd(w)
    signal.signal(signal.SIGWINCH, lambda *a: None)
    was = termios.tcgetattr(0)
    bye = "\n对话已结束，记录都在。"

    def write_all(b):
        while b:
            b = b[os.write(1, b):]

    try:
        tty.setraw(0)
        need_clear = False
        while True:
            send = lambda k, b: c.sendall(k + struct.pack(">I", len(b)) + b)
            inbuf, state_flag, plain = bytearray(), "drop", None  # plain：后台还是没重启的旧版，发来的是原始画面，没有分段
            try:
                while True:
                    ready = select.select([0, c, r], [], [])[0]
                    if r in ready:
                        os.read(r, 100)
                        send(b"s", struct.pack(">HH", size().columns, size().lines))
                    if c in ready:
                        chunk = c.recv(65536)
                        if not chunk:
                            if plain:
                                state_flag = "ended"
                            break
                        inbuf += chunk
                        if plain is None and len(inbuf) >= 2:
                            plain = inbuf[:1] not in (b"d", b"e", b"n") or inbuf[1] != 0  # 分段长度不会到 16 MB，第二个字节必是 0
                        if plain:
                            write_all(bytes(inbuf))
                            inbuf.clear()
                        while not plain and len(inbuf) >= 5:
                            k, n = inbuf[:1], struct.unpack_from(">I", inbuf, 1)[0]
                            if len(inbuf) < 5 + n:
                                break
                            body = bytes(inbuf[5:5 + n])
                            del inbuf[:5 + n]
                            if k == b"d":
                                if need_clear:
                                    write_all(b"\x1b[2J\x1b[H")
                                    need_clear = False
                                write_all(body)
                            elif k == b"e":
                                state_flag = "ended"
                                break
                            elif k == b"n":
                                state_flag = "gone"
                                bye = "\n" + body.decode("utf-8", "replace")
                                break
                        if state_flag != "drop":
                            break
                    if 0 in ready:
                        data = os.read(0, 65536)
                        if not data:
                            state_flag = "eof"
                            break
                        send(b"k", data)
            except OSError:
                pass
            finally:
                c.close()
            if state_flag != "drop":
                break
            write_all("\r\n对话管理在重启，正在重新接上…\r\n".encode())
            deadline, reconnected = time.monotonic() + retry_seconds, None
            while time.monotonic() < deadline:
                if select.select([0], [], [], 0.3)[0]:
                    ch = os.read(0, 64)
                    if not ch or b"\x03" in ch:
                        break
                try:
                    reconnected = _guest_connect(door, sid, tty_name, size().columns, size().lines)
                    break
                except OSError:
                    continue
            if not reconnected:
                bye = "\n对话管理没有恢复，已断开。"
                break
            need_clear = True
            c = reconnected
    finally:
        signal.set_wakeup_fd(-1)
        os.close(r)
        os.close(w)
        # 对话里的程序可能改过光标、鼠标、键盘模式，离开时都还原
        write_all(b"\x1b[?1049l\x1b[?1000l\x1b[?1002l\x1b[?1003l\x1b[?1006l\x1b[?1004l\x1b[?2004l\x1b[?2026l\x1b[<u\x1b[>4;0m\x1b[?25h\x1b[0m")
        termios.tcsetattr(0, termios.TCSADRAIN, was)
        print(bye)


if __name__ == "__main__" and sys.argv[1] == "attach":
    visit(sys.argv[2])
elif __name__ == "__main__" and WIN:
    sys.exit("请从网页打开终端。")
elif __name__ == "__main__":
    # 子进程入口：恢复被 nohup 屏蔽的信号，把这个 pty 设成控制终端，再换成真正要跑的程序
    for s in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT, signal.SIGTERM):
        signal.signal(s, signal.SIG_DFL)
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    os.execv(sys.argv[1], sys.argv[1:])
