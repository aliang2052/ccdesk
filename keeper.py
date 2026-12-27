#!/usr/bin/env python3
"""独立终端托管进程：只负责开 pty、跑子进程、留住最近画面、转发输入输出。仅用标准库。"""
import errno, json, os, secrets, selectors, signal, socket, struct, subprocess, sys, time, zlib
from collections import deque
from pathlib import Path

WIN = sys.platform == "win32"
if WIN:
    if __name__ == "__main__": sys.path.insert(0, str(Path(__file__).resolve().parent))
    import conpty, ipc
else:
    import fcntl, resource, termios

PROTO, KEEP_BYTES, MAX_MSG, CHUNK, WBUF_CAP = 1, 2_000_000, 1_048_576, 131_072, 262_144
DEAD_TTL, IDLE_EXIT = float(os.environ.get("CS_KEEP_DEAD_TTL", "3600")), float(os.environ.get("CS_KEEP_IDLE_EXIT", "60"))
ORPHAN_TTL, ANON_TTL, MAX_LOG = float(os.environ.get("CS_KEEP_ORPHAN_TTL", str(6 * 3600))), 30.0, 1_000_000
LOCAL_PEERCRED, T_JSON, T_WRITE, T_OUT, T_EXIT = getattr(socket, "LOCAL_PEERCRED", 1), ord("J"), ord("W"), ord("O"), ord("E")


def default_sock(root=None):
    if WIN: return ipc.path(Path(root or Path(__file__).resolve().parent).resolve(), "keep")
    name = f"ccdesk-{zlib.crc32(str(Path(root or Path(__file__).resolve().parent).resolve()).encode()):08x}.keep"
    p = Path(os.confstr(65537) or "/tmp") / name
    return p if len(str(p).encode()) <= 103 else Path("/tmp") / name

def quiet(fn, *args, default=None):
    try: return fn(*args)
    except OSError: return default

def pack_size(cols, rows):
    c, r = max(20, min(int(cols), 500)), max(5, min(int(rows), 300))
    return struct.pack("HHHH", r, c, 0, 0), c, r

def frame(kind, payload):
    return struct.pack(">IB", len(payload), kind) + payload

def jframe(obj, kind=T_JSON):
    return frame(kind, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())

def peer_ok(sock):
    try:
        buf = sock.getsockopt(0, LOCAL_PEERCRED, 76)
        return len(buf) >= 8 and struct.unpack_from("II", buf) == (0, os.getuid())
    except (OSError, struct.error):
        return False

def trim_buf(slot):
    if len(slot.buf) <= KEEP_BYTES: return
    target = len(slot.buf) - KEEP_BYTES // 2
    nl = slot.buf.find(b"\n", target)
    if nl != -1:
        cut = nl + 1
    else:
        cr = slot.buf.find(b"\r", target)
        cut = cr + 1 if cr != -1 else target
        esc = slot.buf.rfind(b"\x1b", max(0, cut - 64), cut)
        if esc != -1 and not any(0x40 <= b <= 0x7E or b == 0x07 for b in slot.buf[esc + 2:cut]):
            cut = esc
    while cut < len(slot.buf) and (slot.buf[cut] & 0xC0) == 0x80:
        cut += 1
    del slot.buf[:cut]
    slot.base += cut


class Obj:
    def __init__(self, **kw): self.__dict__.update(kw)


class Keeper:
    def __init__(self, sock_path):
        self.sock_path = Path(os.path.abspath(sock_path))
        self.lock_path, self.log_path = Path(f"{self.sock_path}.lock"), Path(f"{self.sock_path}.log")
        self.sel, self.slots, self.conns = selectors.DefaultSelector(), {}, set()
        self.running, self.quitting, self.quit_at, self.last_server_m = True, False, 0.0, time.monotonic()
        self.lock_fd, self.srv = -1, None

    def log(self, msg):
        try:
            mode = "wb" if self.log_path.exists() and self.log_path.stat().st_size > MAX_LOG else "ab"
            with open(self.log_path, mode, opener=lambda p, fl: os.open(p, fl, 0o600)) as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{os.getpid()}] {msg}\n".encode("utf-8", "replace"))
        except OSError:
            pass

    def _ev(self, fd, events, data):
        try:
            if self.sel.get_key(fd).events != events: self.sel.modify(fd, events, data)
        except KeyError:
            self.sel.register(fd, events, data)

    def _unreg(self, fd):
        try: self.sel.unregister(fd)
        except (KeyError, ValueError): pass

    def _info(self, s):
        return {"id": s.kid, "pid": s.pid, "alive": s.alive, "code": s.code, "cols": s.cols, "rows": s.rows,
                "base": s.base, "end": s.base + len(s.buf), "at": s.at, "heard": s.heard, "meta": s.meta}

    def _send(self, conn, raw):
        if not conn.closed:
            conn.wbuf += raw
            self._ev(conn.sock, selectors.EVENT_READ | selectors.EVENT_WRITE, ("conn", conn))

    def _reply(self, conn, ok=True, **kw):
        self._send(conn, jframe({"ok": ok, **kw}))

    def _close_conn(self, conn):
        if conn.closed: return
        conn.closed = True
        if conn.sub: conn.sub.subs.discard(conn); conn.sub = None
        self.conns.discard(conn)
        self._unreg(conn.sock)
        quiet(conn.sock.close)

    def _pump(self, conn):
        slot = conn.sub
        if not slot or conn.closed: return
        end = slot.base + len(slot.buf)
        while len(conn.wbuf) < WBUF_CAP:
            conn.sent = max(conn.sent, slot.base)
            if conn.sent >= end: break
            chunk = bytes(slot.buf[conn.sent - slot.base:conn.sent - slot.base + CHUNK])
            self._send(conn, frame(T_OUT, struct.pack(">Q", conn.sent) + chunk))
            conn.sent += len(chunk)
        if not slot.alive and not conn.exit_sent and conn.sent >= end:
            conn.exit_sent = True
            self._send(conn, jframe({"code": slot.code, "end": end}, T_EXIT))

    def _close_master(self, slot):
        if slot.master >= 0:
            if WIN:
                self._unreg(slot.master); slot.proc.bridge.close(); slot.master = -1
            else:
                self._unreg(slot.master); quiet(os.close, slot.master); slot.master = -1
        while slot.wq:
            self._reply(slot.wq.popleft()[1], False, err="closed")

    def _reap(self, slot):
        if WIN and not slot.eof: return  # 等管道和 socket 的尾部都读完
        code = slot.proc.poll() if slot.alive else None
        if code is None: return
        while slot.master >= 0:  # 退出前最后写的几行可能还没读到
            data = quiet(os.read, slot.master, 65536, default=b"")
            if not data: break
            slot.buf += data; trim_buf(slot)
        slot.alive, slot.code, slot.ended_m = False, code, time.monotonic()
        slot.killing.clear()
        self._close_master(slot)
        for c in list(slot.subs): self._pump(c)

    def _flush_pty(self, slot):
        while slot.wq and slot.master >= 0:
            buf, conn = slot.wq[0]
            if WIN:
                try: n = slot.proc.sock.send(buf)
                except BlockingIOError: break
                except OSError:
                    while slot.wq: self._reply(slot.wq.popleft()[1], False, err="已结束")
                    break
            else:
                try: n = os.write(slot.master, buf)
                except BlockingIOError: break
                except OSError:
                    slot.eof = True; self._close_master(slot); return self._reap(slot)
            if n <= 0: break
            del buf[:n]
            if not buf: slot.wq.popleft(); self._reply(conn)
        if slot.master >= 0:
            self._ev(slot.master, selectors.EVENT_READ | (selectors.EVENT_WRITE if slot.wq else 0), ("pty", slot))

    def _read_pty(self, slot):
        for _ in range(16):
            if slot.master < 0: return
            if WIN:
                try: data = slot.proc.sock.recv(65536)
                except BlockingIOError: return
                except OSError: data = b""
            else:
                try: data = os.read(slot.master, 65536)
                except OSError as e:
                    if e.errno in (errno.EAGAIN, errno.EWOULDBLOCK): return
                    data = b""
            if not data:
                slot.eof = True; self._close_master(slot); return self._reap(slot)
            slot.heard, slot.heard_m = time.time(), time.monotonic()
            slot.buf += data
            trim_buf(slot)
            for c in list(slot.subs): self._pump(c)

    def _handle_json(self, conn, d):
        if not isinstance(d, dict): return self._close_conn(conn)
        op, conn.is_server, self.last_server_m = d.get("op"), True, time.monotonic()
        try:
            if op == "hello":
                if WIN: return self._reply(conn, proto=PROTO, pid=os.getpid(), rss=0)
                return self._reply(conn, proto=PROTO, pid=os.getpid(), rss=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
            if op == "list":
                return self._reply(conn, terms=[self._info(s) for s in self.slots.values()])
            if op == "quit":
                self._reply(conn); self.quitting, self.quit_at = True, time.monotonic(); return
            if op == "spawn":
                cmd, cwd, env = d.get("cmd"), d.get("cwd"), d.get("env")
                if not (isinstance(cmd, list) and cmd and all(isinstance(x, str) for x in cmd) and isinstance(cwd, str)):
                    return self._reply(conn, False, err="bad spawn")
                if env is not None and not (isinstance(env, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())):
                    return self._reply(conn, False, err="bad env")
                ws, cols, rows = pack_size(d.get("cols", 110), d.get("rows", 32))
                if WIN:
                    try:
                        proc = conpty.Process(cmd, cwd, env, cols, rows)
                        master = proc.sock.fileno()
                    except OSError as e:
                        return self._reply(conn, False, err=str(e))
                else:
                    master, slave = os.openpty()
                    try:
                        fcntl.ioctl(slave, termios.TIOCSWINSZ, ws)
                        proc = subprocess.Popen(cmd, stdin=slave, stdout=slave, stderr=slave, start_new_session=True, env=env, cwd=cwd, close_fds=True)
                    except OSError as e:
                        os.close(master); return self._reply(conn, False, err=str(e))
                    finally:
                        os.close(slave)
                    os.set_blocking(master, False)
                now, mono = time.time(), time.monotonic()
                slot = Obj(kid=secrets.token_hex(8), proc=proc, pid=proc.pid, master=master, cols=cols, rows=rows,
                           meta=str(d.get("meta") or ""), is_shell=bool(d.get("shell")), buf=bytearray(), base=0,
                           alive=True, eof=False, code=None, at=now, heard=now, heard_m=mono, ended_m=0.0,
                           wq=deque(), subs=set(), killing=[])
                self.slots[slot.kid] = slot
                self._ev(master, selectors.EVENT_READ, ("pty", slot))
                return self._reply(conn, id=slot.kid, pid=slot.pid, at=slot.at)
            slot = self.slots.get(d.get("id"))
            if not slot: return self._reply(conn, False, err="not found")
            if WIN and op == "pids":
                return self._reply(conn, pids=slot.proc.job.pids() if slot.alive else [])
            if op == "attach":
                if conn.sub: conn.sub.subs.discard(conn)
                conn.sub, conn.sent, conn.exit_sent = slot, max(max(0, int(d.get("from", 0))), slot.base), False
                slot.subs.add(conn)
                self._reply(conn, **self._info(slot))
                return self._pump(conn)
            if op == "resize":
                ws, slot.cols, slot.rows = pack_size(d.get("cols"), d.get("rows"))
                if WIN:
                    if slot.alive: quiet(slot.proc.resize, slot.cols, slot.rows)
                    return self._reply(conn)
                if slot.master >= 0: quiet(fcntl.ioctl, slot.master, termios.TIOCSWINSZ, ws)
            elif op == "signal":
                sig = d.get("sig")
                if not isinstance(sig, int) or isinstance(sig, bool): return self._reply(conn, False, err="bad sig")
                if WIN:
                    if slot.alive: slot.proc.signal(sig)
                    return self._reply(conn)
                if slot.alive: quiet(os.killpg, slot.pid, sig)
            elif op == "meta":
                slot.meta = str(d.get("meta") or "")
            elif op == "fg":
                if WIN: return self._reply(conn, pgrp=-1 if slot.proc.job.busy() else slot.pid)
                return self._reply(conn, pgrp=quiet(os.tcgetpgrp, slot.master, default=0) if slot.master >= 0 else 0)
            elif op == "drop":
                if slot.alive: return self._reply(conn, False, err="alive")
                del self.slots[slot.kid]
            else:
                return self._reply(conn, False, err="unknown op")
            self._reply(conn)
        except (ValueError, TypeError):
            self._reply(conn, False, err="bad args")

    def _conn_io(self, conn, mask):
        if mask & selectors.EVENT_READ:
            try: chunk = conn.sock.recv(65536)
            except BlockingIOError: chunk = None
            except OSError: return self._close_conn(conn)
            if chunk == b"": return self._close_conn(conn)
            if chunk:
                conn.rbuf += chunk
                if WIN and conn.challenge:
                    if time.monotonic() - conn.born_m >= ipc.TIMEOUT: return self._close_conn(conn)
                    if len(conn.rbuf) < 32: return
                    if not ipc.verify(self.key, conn.challenge, conn.rbuf[:32]): return self._close_conn(conn)
                    self._send(conn, ipc.proof(self.key, conn.challenge))
                    conn.challenge = None
                    del conn.rbuf[:32]
                while len(conn.rbuf) >= 5 and not conn.closed:
                    size, kind = struct.unpack_from(">IB", conn.rbuf)
                    if size > MAX_MSG or kind not in (T_JSON, T_WRITE): return self._close_conn(conn)
                    if len(conn.rbuf) < 5 + size: break
                    payload = bytes(conn.rbuf[5:5 + size])
                    del conn.rbuf[:5 + size]
                    if kind == T_JSON:
                        try: self._handle_json(conn, json.loads(payload.decode("utf-8")))
                        except (ValueError, UnicodeDecodeError): return self._close_conn(conn)
                    elif len(payload) < 2 or len(payload) < 2 + struct.unpack_from(">H", payload)[0]:
                        return self._close_conn(conn)
                    else:
                        klen = struct.unpack_from(">H", payload)[0]
                        kid, data = payload[2:2 + klen].decode("utf-8", "replace"), bytearray(payload[2 + klen:])
                        conn.is_server, self.last_server_m = True, time.monotonic()
                        slot = self.slots.get(kid)
                        if not slot or not slot.alive or slot.master < 0: self._reply(conn, False, err="closed")
                        elif not data: self._reply(conn)
                        elif WIN and sum(len(b) for b, _ in slot.wq) + len(data) > MAX_MSG:
                            self._reply(conn, False, err="输入过多")
                        else: slot.wq.append((data, conn)); self._flush_pty(slot)
        if not conn.closed and (mask & selectors.EVENT_WRITE):
            while conn.wbuf and not conn.closed:
                try: n = conn.sock.send(conn.wbuf)
                except BlockingIOError: break
                except OSError: return self._close_conn(conn)
                if n <= 0: return self._close_conn(conn)
                del conn.wbuf[:n]
            if not conn.closed:
                if conn.sub: self._pump(conn)
                if not conn.wbuf and not conn.closed: self._ev(conn.sock, selectors.EVENT_READ, ("conn", conn))

    def _tick(self):
        now, has_srv = time.monotonic(), any(c.is_server for c in self.conns)
        if WIN:
            for c in list(self.conns):
                if c.challenge and now - c.born_m >= ipc.TIMEOUT: self._close_conn(c)
            if now >= self.check_at:
                self.check_at = now + 1
                port = self.srv.getsockname()[1]
                if quiet(ipc.address, self.sock_path) != (port, self.key):
                    quiet(ipc.publish, self.sock_path, port, self.key)
        if has_srv: self.last_server_m = now
        for c in [c for c in self.conns if not c.is_server and now - c.born_m >= ANON_TTL]: self._close_conn(c)
        for kid, slot in list(self.slots.items()):
            self._reap(slot)
            if slot.alive and slot.killing and now >= slot.killing[0][0]:
                if WIN:
                    slot.proc.signal(slot.killing.pop(0)[1])
                    continue
                quiet(os.killpg, slot.pid, slot.killing.pop(0)[1])
            elif not slot.alive and now - slot.ended_m >= DEAD_TTL:
                del self.slots[kid]
        if self.quitting:
            if not any(c.wbuf for c in self.conns) or now - self.quit_at >= 0.3: self.running = False
            return
        detached = now - self.last_server_m
        if not has_srv and not self.slots and detached >= IDLE_EXIT:
            self.running = False
        elif not has_srv and detached >= ORPHAN_TTL:
            for slot in self.slots.values():
                if WIN:
                    if slot.alive and not slot.killing and now - slot.heard_m >= ORPHAN_TTL and not (slot.is_shell and slot.proc.job.busy()):
                        slot.proc.signal(15)
                        slot.killing = [(now + 4.0, 9)]
                    continue
                fg = quiet(os.tcgetpgrp, slot.master, default=0) if slot.master >= 0 else 0
                if slot.alive and not slot.killing and now - slot.heard_m >= ORPHAN_TTL and not (slot.is_shell and fg not in (0, slot.pid)):
                    quiet(os.killpg, slot.pid, signal.SIGTERM)
                    slot.killing = [(now + 4.0, signal.SIGHUP), (now + 6.0, signal.SIGKILL)]

    def run(self):
        if WIN:
            self.lock_fd = ipc.lock(self.lock_path)
            if self.lock_fd < 0: return
            try:
                self.srv, self.key = ipc.listen(self.sock_path)
                self.check_at = time.monotonic() + 1
            except OSError as e:
                os.close(self.lock_fd)
                return self.log(str(e))
        else:
            # 只在建 socket 前后收紧；一直留着会传给子进程，它们新建的文件夹就进不去了
            old_mask = os.umask(0o177)
            if len(str(self.sock_path).encode()) > 103: return self.log(f"sock path too long: {self.sock_path}")
            self.sock_path.parent.mkdir(parents=True, exist_ok=True)
            self.lock_fd = os.open(str(self.lock_path), os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
            if quiet(fcntl.flock, self.lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB, default=False) is False:
                return os.close(self.lock_fd)
            quiet(os.setsid)
            # 用空函数而不是 SIG_IGN：忽略会被子进程继承，关终端的 SIGHUP 就对它们不起作用了
            for s in (signal.SIGHUP, signal.SIGPIPE): signal.signal(s, lambda *a: None)
            signal.signal(signal.SIGTERM, lambda *a: setattr(self, "running", False))
            null = os.open(os.devnull, os.O_RDWR)
            for fd in (0, 1, 2): os.dup2(null, fd)
            if null > 2: os.close(null)
            os.chdir("/")
            quiet(self.sock_path.unlink)
            self.srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.srv.bind(str(self.sock_path))
            os.chmod(self.sock_path, 0o600)
            os.umask(old_mask)
            self.srv.listen(64)
        self.srv.setblocking(False)
        self._ev(self.srv, selectors.EVENT_READ, ("srv", None))
        try:
            while self.running:
                fast = self.quitting or any((s.eof and s.alive) or s.killing for s in self.slots.values())
                for key, mask in self.sel.select(0.05 if fast else 0.5):
                    kind, obj = key.data
                    try:
                        if kind == "srv":
                            while (c := quiet(self.srv.accept)):
                                # Windows select 的 socket 数量有限，半开连接不能挤掉终端。
                                if WIN and (len(self.sel.get_map()) >= 480 or sum(bool(x.challenge) for x in self.conns) >= 64):
                                    c[0].close()
                                    break
                                if WIN or peer_ok(c[0]):
                                    c[0].setblocking(False)
                                    conn = Obj(sock=c[0], rbuf=bytearray(), wbuf=bytearray(), is_server=False,
                                               born_m=time.monotonic(), closed=False, sub=None, sent=0, exit_sent=False)
                                    self.conns.add(conn)
                                    self._ev(c[0], selectors.EVENT_READ, ("conn", conn))
                                    if WIN:
                                        conn.challenge = secrets.token_bytes(32)
                                        self._send(conn, conn.challenge)
                                else:
                                    c[0].close()
                        elif kind == "conn":
                            self._conn_io(obj, mask)
                        elif kind == "pty":
                            if mask & selectors.EVENT_READ: self._read_pty(obj)
                            if obj.master >= 0 and (mask & selectors.EVENT_WRITE): self._flush_pty(obj)
                    except Exception as e:
                        self.log(f"{kind} error: {e}")
                        if kind == "conn": self._close_conn(obj)
                self._tick()
        except Exception as e:
            self.log(f"fatal: {e}")
        finally:
            for c in list(self.conns): self._close_conn(c)
            if WIN:
                for s in self.slots.values():
                    if s.alive:
                        s.proc.signal(1)
                        self._close_master(s)
                deadline = time.monotonic() + 2
                for s in self.slots.values():
                    s.proc.done.wait(max(0, deadline - time.monotonic()))
                    s.proc.close()
            elif self.quitting:
                for s in list(self.slots.values()):
                    if s.alive: quiet(os.killpg, s.pid, signal.SIGHUP)
                    self._close_master(s)
            self._unreg(self.srv)
            if WIN:
                port = self.srv.getsockname()[1]
                quiet(self.srv.close)
                quiet(self.sel.close)
                try:
                    ipc.unpublish(self.sock_path, port, self.key)
                except OSError as e:
                    self.log(f"清理托管地址失败：{e}")
                finally:
                    os.close(self.lock_fd)
            else:
                for fn in (self.srv.close, self.sock_path.unlink, self.sel.close): quiet(fn)


if __name__ == "__main__":
    Keeper(sys.argv[1] if len(sys.argv) > 1 else default_sock()).run()
