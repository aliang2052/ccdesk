"""ConPTY 的同步管道各占一个线程，调用方只收发 socket。"""
import codecs, ctypes as ct, os, re, select, socket, threading, time
from contextlib import ExitStack, suppress
from ctypes import wintypes as wt

import plat, screen
from plat import B, D, H, P, REF, SIZE, checked


class Coord(ct.Structure):
    _fields_ = [("x", wt.SHORT), ("y", wt.SHORT)]


class Startup(ct.Structure):
    _fields_ = [("cb", D), ("reserved", wt.LPWSTR), ("desktop", wt.LPWSTR), ("title", wt.LPWSTR),
                ("x", D), ("y", D), ("width", D), ("height", D), ("cols", D), ("rows", D),
                ("fill", D), ("flags", D), ("show", wt.WORD), ("reserved2", wt.WORD), ("extra", P),
                ("stdin", H), ("stdout", H), ("stderr", H)]


class StartupEx(ct.Structure):
    _fields_ = [("info", Startup), ("attrs", P)]


class ProcessInfo(ct.Structure):
    _fields_ = [("process", H), ("thread", H), ("pid", D), ("tid", D)]


def _api():
    try:
        return plat.bind(plat.kernel, [
            ("CreatePseudoConsole", wt.LONG, Coord, H, H, D, ct.POINTER(H)),
            ("ResizePseudoConsole", wt.LONG, H, Coord), ("ClosePseudoConsole", None, H),
            ("InitializeProcThreadAttributeList", B, P, D, D, ct.POINTER(SIZE)),
            ("UpdateProcThreadAttribute", B, P, D, SIZE, P, SIZE, P, ct.POINTER(SIZE)),
            ("DeleteProcThreadAttributeList", None, P),
            ("CreateProcessW", B, wt.LPCWSTR, wt.LPWSTR, P, P, B, D, P, wt.LPCWSTR,
             ct.POINTER(Startup), ct.POINTER(ProcessInfo)),
            ("GetExitCodeProcess", B, H, ct.POINTER(D)),
        ])
    except AttributeError:
        raise OSError("需要 Windows 10 1809 或更新版本") from None


def env_block(env):
    items = {}
    for k, v in env.items():
        if not k or "=" in k or "\0" in k + v: raise OSError("环境变量无效")
        items[k.upper()] = f"{k}={v}"
    return "\0".join(items[k] for k in sorted(items)) + "\0\0"


def _hr(code):
    if code < 0: raise OSError(f"伪控制台错误 0x{code & 0xffffffff:08x}")


def _start(k, pc, cmd, cwd, env, job):
    size, si, pi = SIZE(), StartupEx(), ProcessInfo()
    si.info.cb = ct.sizeof(si)
    # 和 Windows Terminal 一样显式留空三个句柄，避免继承 keeper 的 DEVNULL。
    si.info.flags = 0x100  # STARTF_USESTDHANDLES
    k.InitializeProcThreadAttributeList(None, 1, 0, REF(size))
    storage = ct.create_string_buffer(size.value)
    si.attrs = ct.addressof(storage)
    checked(k.InitializeProcThreadAttributeList(si.attrs, 1, 0, REF(size)))
    try:
        # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE 接收 HPCON 本身。
        checked(k.UpdateProcThreadAttribute(si.attrs, 0, 0x20016, pc, ct.sizeof(H), None, None))
        line = ct.create_unicode_buffer(plat.command_line(cmd))
        block = ct.create_unicode_buffer(env_block(env)[:-1])
        flags = 0x80000 | 0x400 | 4  # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED
        checked(k.CreateProcessW(cmd[0], line, None, None, False, flags, block, cwd, REF(si.info), REF(pi)))
        try:
            job.assign(pi.pid, pi.process)
            checked(k.ResumeThread(pi.thread) != 0xffffffff)
        except BaseException:
            k.TerminateProcess(pi.process, 1)
            k.CloseHandle(pi.process)
            raise
        finally:
            k.CloseHandle(pi.thread)
        return pi
    finally:
        k.DeleteProcThreadAttributeList(si.attrs)


_QUERY = re.compile(rb"\x1b\[(?:\??[56]n|[>=]?0?c)")
_PART = re.compile(rb"\x1b(?:\[[?>=]?[056]?)?\Z")


class Queries:
    """网页可能不在线。已答的查询从输出中拿掉，回放时也不会再答一次。"""
    def __init__(self, cols, rows):
        self.view, self.rest = screen.Screen(cols, rows), b""
        self.decode = codecs.getincrementaldecoder("utf-8")("replace")
        self.size = cols, rows

    def _track(self, data):
        try: self.view.feed(self.decode.decode(data))
        except (ValueError, IndexError, OverflowError):
            self.view = screen.Screen(*self.size)

    def feed(self, data, reply):
        data = self.rest + data
        part = _PART.search(data)
        self.rest = part[0] if part else b""
        if part: data = data[:part.start()]
        if self.size != (self.view.cols, self.view.rows): self.view.resize(*self.size)
        start, buf = 0, bytearray()
        for m in _QUERY.finditer(data):
            buf += data[start:m.start()]
            self._track(data[start:m.start()])
            start = m.end()
            q = m[0]
            if q.endswith(b"6n"):
                pos = f"{self.view.y + 1};{min(self.view.cols, self.view.x + 1)}R".encode()
                reply(q[:-2] + pos)
            elif q.endswith(b"5n"): reply(q[:-2] + b"0n")
            elif q.startswith(b"\x1b[>"): reply(b"\x1b[>0;0;0c")
            elif q.startswith(b"\x1b[="): reply(b"\x1bP!|00000000\x1b\\")
            else: reply(b"\x1b[?1;2c")
        self._track(data[start:])
        return bytes(buf) + data[start:]


class Bridge:
    def __init__(self, reader, writer, cols=110, rows=32):
        self.reader, self.writer = reader, writer
        self.queries = Queries(cols, rows)
        self.sock, self.peer = socket.socketpair()
        self.sock.setblocking(False)
        self.pending, self.lock = bytearray(), threading.Lock()
        self.peer.settimeout(0.1)
        self.wake, self.notify = socket.socketpair()
        self.notify.setblocking(False)
        self.workers = 2
        self.read_thread = threading.Thread(target=self._read, daemon=True)
        self.write_thread = threading.Thread(target=self._write, daemon=True)
        self.write_thread.start()
        self.read_thread.start()

    def reply(self, data):
        with self.lock:
            if data == b"\x03":
                self.pending[:0] = data
            elif len(self.pending) + len(data) <= 4096:
                self.pending += data
            else:
                return
            with suppress(OSError): self.notify.send(b"!")

    def _finished(self):
        # 两个方向都不再使用句柄后才能 closesocket。
        with self.lock:
            self.workers -= 1
            if not self.workers:
                self.peer.close()
                self.notify.close()
                self.wake.close()

    def _read(self):
        try:
            while True:
                data = os.read(self.reader, 65536)
                buf = self.queries.feed(data, self.reply) if data else self.queries.rest
                while buf:
                    try: n = self.peer.send(buf)
                    except TimeoutError: continue
                    if not n: return
                    buf = buf[n:]
                if not data: break
        except OSError:
            pass
        finally:
            os.close(self.reader)
            with suppress(OSError): self.peer.shutdown(socket.SHUT_WR)
            self._finished()

    def _write(self):
        try:
            while True:
                with self.lock:
                    buf, self.pending = self.pending, bytearray()
                if not buf:
                    ready = select.select([self.peer, self.wake], [], [])[0]
                    if self.wake in ready:
                        self.wake.recv(4096)
                        continue
                    try: buf = self.peer.recv(65536)
                    except TimeoutError: continue
                    if not buf: break
                while buf:
                    n = os.write(self.writer, buf)
                    if not n: return
                    buf = buf[n:]
        except OSError:
            pass
        finally:
            os.close(self.writer)
            with suppress(OSError): self.peer.shutdown(socket.SHUT_RD)
            self._finished()

    def abort(self):
        # selector 仍然登记着这个 socket，后台超时线程只能唤醒它。
        with suppress(OSError): self.sock.shutdown(socket.SHUT_RDWR)

    def close(self):
        self.abort()
        self.sock.close()


class Process:
    def __init__(self, cmd, cwd, env, cols, rows):
        import msvcrt
        k = self.k = _api()
        env = dict(os.environ if env is None else env)
        cmd = plat.resolve(cmd, env)
        self.pc, self.lock, self.code = H(), threading.Lock(), None
        self.rlock, self.pending, self.resizing = threading.Lock(), None, False
        self.done, self.disconnected = threading.Event(), threading.Event()
        self.job = plat.Job()
        self.job.stop = self.signal
        try:
            with ExitStack() as pipes, ExitStack() as ends:
                inp, writer = os.pipe()
                pipes.callback(os.close, inp)
                ends.callback(os.close, writer)
                reader, out = os.pipe()
                pipes.callback(os.close, out)
                ends.callback(os.close, reader)
                _hr(k.CreatePseudoConsole(Coord(cols, rows), msvcrt.get_osfhandle(inp),
                                          msvcrt.get_osfhandle(out), 0, REF(self.pc)))
                self.bridge = Bridge(reader, writer, cols, rows)
                ends.pop_all()
                self.sock = self.bridge.sock
                self.pi = _start(k, self.pc, cmd, os.fspath(cwd), env, self.job)
                self.pid = self.pi.pid
            threading.Thread(target=self._wait, daemon=True).start()
        except BaseException:
            self.job.close()
            if hasattr(self, "pi"): k.CloseHandle(self.pi.process)
            if hasattr(self, "bridge"): self.bridge.close()
            if self.pc: k.ClosePseudoConsole(self.pc)
            raise

    def _disconnect(self):
        with self.lock:
            pc, self.pc = self.pc, None
        if pc:
            try: self.k.ClosePseudoConsole(pc)
            finally: self.disconnected.set()
        else:
            self.disconnected.wait()

    def _wait(self):
        code = D()
        try:
            if self.k.WaitForSingleObject(self.pi.process, 0xffffffff) == 0 and self.k.GetExitCodeProcess(self.pi.process, REF(code)):
                self.code = code.value
            else:
                self.code = -1
        finally:
            # 包装器先退出时，给仍在收尾的子进程短暂的排空机会。
            end = time.monotonic() + .4
            while time.monotonic() < end and self.job.pids():
                time.sleep(.02)
            self.job.close()
            self.k.CloseHandle(self.pi.process)
            # Resize 和 Close 必须串行。无人再读 socket 时解除反压，避免 conhost 永久堵住。
            timer = threading.Timer(3, self.bridge.abort)
            timer.start()
            try:
                self._disconnect()
            finally:
                timer.cancel()
                self.done.set()

    def resize(self, cols, rows):
        # conhost 输出拥塞时 resize 也可能等待。selector 必须能继续读。
        with self.rlock:
            self.pending = cols, rows
            if self.resizing: return
            self.resizing = True
        threading.Thread(target=self._resize, daemon=True).start()

    def _resize(self):
        while True:
            with self.rlock:
                size, self.pending = self.pending, None
                if not size:
                    self.resizing = False
                    return
            with self.lock:
                if self.pc and self.k.ResizePseudoConsole(self.pc, Coord(*size)) >= 0:
                    self.bridge.queries.size = size

    def signal(self, sig):
        if sig == 9: return self.job.kill()
        if sig == 2: return self.bridge.reply(b"\x03")
        if sig not in (1, 15): raise ValueError
        # 关闭控制台先给客户端 CTRL_CLOSE_EVENT，超时再结束整个 Job。
        def stop():
            if not self.done.wait(2):
                self.job.kill()
                if not self.done.wait(2): self.bridge.abort()
        with self.rlock:
            if not self.pc or getattr(self, "stopping", False): return
            self.stopping = True
        threading.Thread(target=stop, daemon=True).start()
        threading.Thread(target=self._disconnect, daemon=True).start()

    def poll(self):
        return self.code if self.done.is_set() else None

    def wait(self):
        self.done.wait()
        return self.code

    def close(self):
        self.job.close()
        self.bridge.close()
        if not self.disconnected.is_set():
            threading.Thread(target=self._disconnect, daemon=True).start()


class CloseHandler:
    def __init__(self, client):
        self.client, self.finished = client, threading.Event()

    def handle(self, event):
        if event not in (2, 5, 6):
            return False
        self.client.running = False
        self.finished.wait(1.8)
        return True

    def __enter__(self):
        self.callback = ct.WINFUNCTYPE(B, D)(self.handle)
        self.set_handler = plat.bind(plat.kernel, [("SetConsoleCtrlHandler", B, P, B)]).SetConsoleCtrlHandler
        checked(self.set_handler(self.callback, True))

    def __exit__(self, *args):
        self.finished.set()
        self.set_handler(self.callback, False)


class Console:
    """系统终端用宽字符接口，避免改动宿主控制台的代码页。"""
    def __enter__(self):
        import msvcrt
        self.k = plat.bind(plat.kernel, [
            ("GetConsoleMode", B, H, ct.POINTER(D)), ("SetConsoleMode", B, H, D),
            ("ReadConsoleW", B, H, P, D, ct.POINTER(D), P), ("WriteConsoleW", B, H, P, D, ct.POINTER(D), P),
        ])
        self.input, self.output = msvcrt.get_osfhandle(0), msvcrt.get_osfhandle(1)
        self.modes = ExitStack()
        try:
            for h, clear, add in ((self.input, 0x47, 0x280), (self.output, 0, 0x0d)):
                # 清掉 PROCESSED_INPUT、行输入、回显和快速编辑，Ctrl+C 才会变成按键。
                mode = D()
                checked(self.k.GetConsoleMode(h, REF(mode)))
                checked(self.k.SetConsoleMode(h, (mode.value & ~clear) | add))
                self.modes.callback(self.k.SetConsoleMode, h, mode.value)
        except BaseException:
            self.modes.close()
            raise
        self.decode = codecs.getincrementaldecoder("utf-8")("replace")
        return self

    def __exit__(self, *args):
        self.modes.close()

    def listen(self, receive):
        def run():
            buf, n = ct.create_string_buffer(8192), D()
            decode = codecs.getincrementaldecoder("utf-16-le")("replace")
            try:
                while self.k.ReadConsoleW(self.input, buf, 4096, REF(n), None) and n.value:
                    s = decode.decode(buf.raw[:2*n.value])
                    if s: receive(s.encode())
            finally:
                receive(b"")
        threading.Thread(target=run, daemon=True).start()

    def write(self, data):
        raw = self.decode.decode(data).encode("utf-16-le")
        n, start = D(), 0
        while start < len(raw):
            end = min(start + 16384, len(raw))
            if 0xd8 <= raw[end-1] <= 0xdb: end -= 2
            checked(self.k.WriteConsoleW(self.output, raw[start:end], (end-start)//2, REF(n), None))
            if not n.value: raise OSError("终端写入失败")
            start += 2*n.value
