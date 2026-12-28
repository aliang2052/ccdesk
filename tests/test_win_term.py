"""python3 tests/test_win_term.py，真实 ConPTY 用例仅在 Windows 运行。"""
import ctypes as ct
import json, os, socket, struct, subprocess, sys, tempfile, threading, time, unittest
from contextlib import suppress
from pathlib import Path
from unittest import mock

if sys.platform == "win32" and __name__ == "__main__":
    # 模块导入时就会记住家目录、读配置和计算 keeper 地址。
    _tmp = tempfile.TemporaryDirectory()
    _home = str(Path(_tmp.name).resolve())
    os.environ.update(HOME=_home, USERPROFILE=_home, LOCALAPPDATA=_home, APPDATA=_home,
                      CS_RULES_HOME=_home, DSH_HOME=_home, CS_PORT="49287")
    os.environ.pop("CCDESK_DSH_RUN", None)

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import conpty, ipc, keeper, plat, term, dshcli, queue, osapi


class Isolated(unittest.TestCase):
    def setUp(self):
        (ROOT / ".tmp").mkdir(exist_ok=True)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT / ".tmp")))
        self.enterContext(mock.patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                                          LOCALAPPDATA=str(self.home), CS_RULES_HOME=str(self.home)))
        self.path = ipc.path(self.home, "keep")

    def until(self, check, timeout=10):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check(): return
            time.sleep(0.03)
        self.fail("等待超时")


class Resolve(Isolated):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(plat, "WIN", True))
        self.enterContext(mock.patch.object(plat, "_registry", return_value=[]))
        self.dir = self.home / "路径 with space"
        self.dir.mkdir()
        self.env = {"Path": str(self.dir), "PATHEXT": ".EXE;.CMD;.BAT"}

    def test_path(self):
        exe = self.dir / "claude.exe"
        exe.touch()
        env = {"Path": str(self.home)}
        with mock.patch.object(plat, "_registry", return_value=[
            ("PATH", "%NewTools%"), ("NEWTOOLS", str(self.dir)), ("PATH", str(self.home))]):
            self.assertEqual(plat.resolve(["claude", "a&b"], env), [str(exe), "a&b"])
        self.assertEqual(env["PATH"].split(";"), [str(self.home), str(self.dir)])

    def test_npm(self):
        cmd = self.dir / "codex.cmd"
        js = self.dir / "node_modules/@openai/codex/bin/codex.js"
        js.parent.mkdir(parents=True)
        js.touch()
        node = self.dir / "node.exe"
        node.touch()
        prompt = '" & echo oops | %PATH% ^ !\r\n下一行\\'
        for script in (r'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%" "%dp0%\node_modules\@openai\codex\bin\codex.js" %*',
                       r'  @node "%~dp0\node_modules\@openai\codex\bin\codex.js" %*'):
            cmd.write_bytes(("@echo off\r\n" + script + "\r\n").encode())
            self.assertEqual(plat.resolve(["codex", "--", prompt], self.env), [str(node), str(js), "--", prompt])

    def test_batch(self):
        for ext in ("cmd", "bat"):
            cmd = self.dir / ("custom." + ext)
            cmd.write_bytes(b"@echo %*\r\n")
            argv = plat.resolve([str(cmd), "--", "two words", ""], self.env)
            self.assertEqual(argv[1:], ["/d", "/v:off", "/c", "call", str(cmd), "--", "two words", ""])
            self.assertIn('"two words"', subprocess.list2cmdline(argv))
            args = plat.resolve([str(cmd), "--model=a,b", "标点，。！？：“中文”"], self.env)
            self.assertTrue(plat.command_line(args).endswith('"--model=a,b" "标点，。！？：“中文”"'))
            for arg in ('"&calc', "&", "|", "%foo%", "!", "^", "\r", "\n", "\0", ">", "<", "a b\\", "x"*8192):
                with self.subTest(arg=arg[:20]), self.assertRaises(OSError):
                    plat.resolve([str(cmd), arg], self.env)

    def test_block(self):
        self.assertEqual(conpty.env_block({"xx": "1", "Path": "x", "A": "中", "PATH": "y"}),
                         "A=中\0PATH=y\0xx=1\0\0")
        self.assertEqual(conpty.env_block({}), "\0\0")
        with self.assertRaises(OSError): conpty.env_block({"x": "y\0foo=1"})


class Channel(Isolated):
    def test_publish_retry(self):
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(osapi.os, "replace", side_effect=[PermissionError(), None]) as replace:
            ipc.publish(self.path, 11111, bytes(32))
            self.assertEqual(replace.call_count, 2)

    def test_unpublish_busy(self):
        key = bytes(32)
        ipc.publish(self.path, 12345, key)
        ipc.unpublish(self.path, 12345, b"x" * 32)
        self.assertTrue(self.path.exists())
        unlink = self.path.unlink
        with mock.patch.object(Path, "unlink", side_effect=[PermissionError(), None]) as remove:
            ipc.unpublish(self.path, 12345, key)
            self.assertEqual(remove.call_count, 2)
        unlink()

    def test_keeper_retry(self):
        client = term._KeeperClient()
        with mock.patch.object(term, "WIN", True), mock.patch.object(client, "_spawn_daemon") as spawn, \
             mock.patch.object(client, "_connect", side_effect=[OSError(), TimeoutError(), mock.Mock()]) as connect:
            self.assertTrue(client.ensure())
            self.assertLess(connect.call_args.args[0], 1)
            spawn.assert_called_once()
            client.close()

    def test_paste_failure(self):
        t = object.__new__(term.Term)
        t.alive, t.kid, t._wsock, t._in_paste = True, "id", mock.Mock(), True
        with mock.patch.object(term, "WIN", True), mock.patch.object(term._keeper, "open_writer", return_value=mock.MagicMock()), \
             mock.patch.object(term, "_recv_frame", side_effect=[(term.T_JSON, b'{"ok":true}'), TimeoutError()]), \
             mock.patch.object(term, "_send_frame") as send:
            with self.assertRaisesRegex(term.InputError, "超时"): t.put(b"a"*65536)
            self.assertFalse(t._in_paste)
            self.assertTrue(send.call_args.args[-1].endswith(b"\x1b[201~"))
            self.assertIsNone(t._wsock)
        t._wsock = mock.Mock()
        with mock.patch.object(term, "_recv_frame", return_value=(term.T_JSON, '{"err":"输入过多"}'.encode())):
            with self.assertRaisesRegex(term.InputError, "输入过多"): t._put_win(b"hello")

    def test_door_repair(self):
        with mock.patch.multiple(term, WIN=True, DOOR=self.path, ipc=ipc, create=True):
            srv = term.serve_guests()
            try:
                old = ipc.address(self.path)
                self.path.unlink()
                self.until(self.path.exists, 4)
                self.assertEqual(ipc.address(self.path), old)
            finally:
                srv.close()

    def test_guest(self):
        self.enterContext(mock.patch.object(ipc, "TIMEOUT", 0.25))
        srv, key = ipc.listen(self.path)
        self.addCleanup(srv.close)
        self.assertEqual(srv.getsockname()[0], "127.0.0.1")
        self.assertEqual(ipc.address(self.path), (srv.getsockname()[1], key))
        for bad in (b"x" * 32, b"", b"x" * 16, None):
            result = []
            def accept():
                c, _ = srv.accept()
                with c:
                    result.append(ipc.authenticate(c, key))
                    if result[0]: result.append(c.recv(2))
            t = threading.Thread(target=accept, daemon=True)
            t.start()
            if bad is None:
                with ipc.connect(self.path) as c: c.sendall(b"OK")
            else:
                with socket.create_connection(srv.getsockname(), 2) as c:
                    self.assertEqual(len(term._recv_exact(c, 32)), 32)
                    c.sendall(bad)
                    self.assertEqual(c.recv(1), b"")
            t.join(2)
            self.assertEqual(result, [False] if bad is not None else [True, b"OK"])

    def test_replay_before_exit(self):
        # 模拟进程已退出，管道里的尾部数据还没送到 keeper。
        child, master = socket.socketpair()
        self.addCleanup(child.close)
        self.addCleanup(master.close)
        master.setblocking(False)
        proc = mock.Mock(sock=master, pid=123)
        proc.poll.return_value = 7
        proc.bridge.close.side_effect = master.close
        self.enterContext(mock.patch.multiple(keeper, WIN=True, ipc=ipc, conpty=conpty, create=True))
        self.enterContext(mock.patch.object(conpty, "Process", return_value=proc))
        self.enterContext(mock.patch.object(ipc, "lock", lambda p: os.open(os.devnull, os.O_RDONLY)))
        self.enterContext(mock.patch.multiple(term, WIN=True, ipc=ipc, KEEP_SOCK=self.path, create=True))
        k = keeper.Keeper(self.path)
        thread = threading.Thread(target=k.run, daemon=True)
        thread.start()
        client = term._KeeperClient()
        try:
            self.until(self.path.exists)
            self.assertTrue(client.connect_existing())
            r = client.call(dict(op="spawn", cmd=["fake"], cwd=str(self.home), env={}))
            kid = r["id"]
            with client.open_writer() as s:
                data = struct.pack(">H", len(kid)) + kid.encode() + b"hello"
                term._send_frame(s, term.T_WRITE, data)
                self.assertTrue(json.loads(term._recv_frame(s)[1])["ok"])
                child.settimeout(4)
                self.assertEqual(child.recv(5), b"hello")
            child.sendall(b"history")
            with client.open_stream(kid)[0] as s:
                self.assertEqual(term._recv_frame(s)[1][8:], b"history")
            client.close()
            data = b"history" + b"x"*500000 + b"last"
            child.sendall(data[7:])
            child.shutdown(socket.SHUT_WR)
            with client.open_stream(kid)[0] as s:
                got = bytearray()
                while True:
                    kind, payload = term._recv_frame(s)
                    if kind == term.T_EXIT:
                        self.assertEqual(json.loads(payload), {"code": 7, "end": len(data)})
                        break
                    self.assertEqual(kind, term.T_OUT)
                    self.assertEqual(struct.unpack_from(">Q", payload)[0], len(got))
                    got.extend(payload[8:])
                self.assertEqual(got, data)
            self.assertTrue(client.call({"op": "quit"})["ok"])
        finally:
            client.close()
            k.running = False
            thread.join(3)
        self.assertFalse(thread.is_alive())

    def test_keeper(self):
        self.enterContext(mock.patch.multiple(keeper, WIN=True, ipc=ipc, create=True))
        self.enterContext(mock.patch.object(ipc, "TIMEOUT", 0.3))
        self.enterContext(mock.patch.object(ipc, "lock", lambda p: os.open(os.devnull, os.O_RDONLY)))
        k = keeper.Keeper(self.path)
        thread = threading.Thread(target=k.run, daemon=True)
        thread.start()
        try:
            self.until(self.path.exists)
            port, key = ipc.address(self.path)
            for bad in (b"", b"half", b"x"*32 + keeper.jframe({"op": "quit"})):
                with socket.create_connection(("127.0.0.1", port), 2) as c:
                    term._recv_exact(c, 32)
                    c.sendall(bad)
                    with ipc.connect(self.path, 2) as other:
                        self.assertTrue(term._rpc_on(other, {"op": "hello"})["ok"])
                    self.assertEqual(c.recv(1), b"")
            self.path.write_text("{", encoding="utf-8")
            self.until(lambda: keeper.quiet(ipc.address, self.path) == (port, key))
            with ipc.connect(self.path, 2) as c:
                self.assertTrue(term._rpc_on(c, {"op": "quit"})["ok"])
        finally:
            k.running = False
            thread.join(3)
        self.assertFalse(thread.is_alive())


class Pipes(Isolated):
    def setUp(self):
        super().setUp()
        reader, self.output = os.pipe()
        self.input, writer = os.pipe()
        self.b = conpty.Bridge(reader, writer)
        self.b.sock.settimeout(10)

    def tearDown(self):
        self.b.close()
        for fd in (self.output, self.input):
            if fd >= 0: os.close(fd)
        for t in (self.b.read_thread, self.b.write_thread):
            t.join(3)
            self.assertFalse(t.is_alive())

    def test_duplex(self):
        data = b"12345678" * 131072
        got = bytearray()
        def send():
            with os.fdopen(self.output, "wb") as f:
                self.output = -1
                f.write(data + b"LAST\n")
        def receive():
            while len(got) < len(data):
                x = os.read(self.input, 8192)
                if not x: break
                got.extend(x)
        threads = [threading.Thread(target=fn, daemon=True) for fn in (send, receive)]
        for t in threads: t.start()
        self.b.sock.sendall(data)
        self.assertEqual(term._recv_exact(self.b.sock, len(data)+5), data + b"LAST\n")
        self.assertEqual(self.b.sock.recv(1), b"")
        for t in threads: t.join(3)
        self.assertEqual(got, data)

    def test_queries(self):
        os.write(self.output, b"abc\x1b[")
        self.assertEqual(term._recv_exact(self.b.sock, 3), b"abc")
        os.write(self.output, b"6n\x1b[5nOK")
        self.assertEqual(term._recv_exact(self.b.sock, 2), b"OK")
        got = bytearray()
        def receive():
            while len(got) < 10:
                part = os.read(self.input, 64)
                if not part: break
                got.extend(part)
        t = threading.Thread(target=receive, daemon=True)
        t.start()
        t.join(2)
        self.assertEqual(got, b"\x1b[1;4R\x1b[0n")

    def test_query_wakeup(self):
        self.b.reply(b"x"*4096)
        self.b.reply(b"\x03")
        self.assertEqual(self.b.queries.feed(b"\x1b[=0c", lambda data: self.assertEqual(data, b"\x1bP!|00000000\x1b\\")), b"")
        data = bytearray()
        def receive():
            while len(data) < 4097:
                part = os.read(self.input, 8192)
                if not part: break
                data.extend(part)
        t = threading.Thread(target=receive, daemon=True)
        t.start()
        t.join(2)
        self.assertEqual(data.count(3), 1)
        self.assertEqual(data.count(120), 4096)

    def test_close_full(self):
        self.b.sock.sendall(b"x" * 65536)
        self.b.close()
        os.close(self.input)
        self.input = -1
        self.b.write_thread.join(3)
        self.assertFalse(self.b.write_thread.is_alive())


class FakeKernel(Isolated):
    def test_layout(self):
        wide = ct.sizeof(plat.H) == 8
        self.assertEqual(ct.sizeof(conpty.Coord), 4)
        self.assertEqual(conpty.Startup.flags.offset, 60 if wide else 44)
        self.assertEqual(conpty.StartupEx.attrs.offset, 104 if wide else 68)
        self.assertEqual(ct.sizeof(conpty.StartupEx), 112 if wide else 72)
        self.assertEqual(ct.sizeof(conpty.ProcessInfo), 24 if wide else 16)
        self.assertEqual(ct.sizeof(plat.Limits), 144 if wide else 112)
        self.assertEqual(plat.Accounting.active.offset, 40)
        self.assertEqual(ct.sizeof(plat.Entry), 568 if wide else 556)

    def test_vt(self):
        k, sent, got = mock.Mock(), bytearray(), []
        modes = {10: 0x47, 11: 0}
        data = "\x03中文📗".encode("utf-16-le")
        def read(h, buf, size, n, ctrl):
            if got: return False
            ct.memmove(buf, data, len(data))
            n._obj.value = len(data)//2
            return True
        def write(h, buf, size, n, ctrl):
            sent.extend(buf[:size*2])
            n._obj.value = size
            return True
        def get(h, p):
            p._obj.value = modes[h]
            return True
        k.GetConsoleMode.side_effect = get
        k.SetConsoleMode.side_effect = lambda h, m: modes.update({h: m}) or True
        k.ReadConsoleW.side_effect = read
        k.WriteConsoleW.side_effect = write
        with mock.patch.object(plat, "kernel", k), mock.patch.dict(sys.modules, msvcrt=mock.Mock(get_osfhandle=lambda n: 10+n)):
            with conpty.Console() as c:
                self.assertEqual(modes, {10: 0x280, 11: 13})
                c.listen(got.append)
                self.until(lambda: len(got) == 2)
                self.assertEqual(got, ["\x03中文📗".encode(), b""])
                c.write(got[0][:2])
                c.write(got[0][2:])
                self.assertEqual(sent, data)
            self.assertEqual(modes, {10: 0x47, 11: 0})

    def test_suspended(self):
        k, job, calls = mock.Mock(), mock.Mock(), []
        def create(app, line, pa, ta, inherit, flags, block, cwd, si, pi):
            self.assertFalse(inherit)
            self.assertEqual(si._obj.flags, 0x100)
            self.assertEqual((si._obj.stdin, si._obj.stdout, si._obj.stderr), (None, None, None))
            self.assertEqual(flags, 0x80404)
            self.assertEqual(si._obj.cb, ct.sizeof(conpty.StartupEx))
            self.assertEqual(line.value, subprocess.list2cmdline(["a.exe", 'x y"z']))
            pi._obj.process, pi._obj.thread, pi._obj.pid = 11, 12, 13
            calls.append("create")
            return True
        k.CreateProcessW.side_effect = create
        job.assign.side_effect = lambda p, h: calls.append(("job", p, h))
        k.ResumeThread.side_effect = lambda h: calls.append(("resume", h)) or 1
        conpty._start(k, 123, ["a.exe", 'x y"z'], str(self.home), {}, job)
        self.assertEqual(calls, ["create", ("job", 13, 11), ("resume", 12)])
        self.assertEqual(k.UpdateProcThreadAttribute.call_args.args[2:5], (0x20016, 123, ct.sizeof(plat.H)))
        k.CloseHandle.assert_called_once_with(12)
        job.assign.side_effect = OSError("Job")
        with self.assertRaises(OSError): conpty._start(k, 123, ["a.exe", 'x y"z'], ".", {}, job)
        k.TerminateProcess.assert_called_once_with(11, 1)
        self.assertEqual(k.ResumeThread.call_count, 1)

    def test_disconnect_order(self):
        p = object.__new__(conpty.Process)
        p.k, p.job, p.pi, p.bridge = mock.Mock(), mock.Mock(), mock.Mock(), mock.Mock()
        p.done, p.disconnected = threading.Event(), threading.Event()
        p.lock, p.pc = threading.Lock(), 12
        p.job.pids.side_effect = [[101], []]
        p.k.WaitForSingleObject.return_value = 0
        p.k.ClosePseudoConsole.side_effect = lambda pc: self.assertFalse(p.done.is_set())
        p._wait()
        self.assertTrue(p.done.is_set())
        self.assertEqual(p.job.pids.call_count, 2)
        p.close()
        p.k.ClosePseudoConsole.assert_called_once_with(12)

    def test_resume_owner(self):
        k, job = mock.Mock(), mock.Mock()
        k.ResumeThread.return_value = 1
        with mock.patch.object(plat, "kernel", k):
            plat._resume(job, 5, 6, 7)
            job.assign.assert_called_once_with(5, 6)
            k.ResumeThread.assert_called_once_with(7)
            k.CloseHandle.assert_called_once_with(7)
            job.assign.side_effect = OSError("job")
            with self.assertRaises(OSError): plat._resume(job, 8, 9, 10)
            k.TerminateProcess.assert_called_once_with(9, 1)
            k.CloseHandle.assert_called_with(10)

    def test_job_registration(self):
        k = mock.Mock()
        def query(h, info, buf, size, out):
            self.assertEqual(info, 3)
            (plat.D * 2).from_buffer(buf)[:] = (18 if size < 8 + 18 * ct.sizeof(plat.SIZE) else 3, 3)
            (plat.SIZE * 3).from_buffer(buf, 8)[:] = [10, 20, 30]
            return True
        k.QueryInformationJobObject.side_effect = query
        t = object.__new__(term.Term)
        t.kid, t.kind, t.sid, t.known, t.ready = None, "claude", "abc", True, False
        t.proc = mock.Mock()
        t.proc.job = object.__new__(plat.Job)
        t.proc.job.handle = 1
        with mock.patch.object(plat, "kernel", k):
            self.assertEqual(t._job_pids(), [10, 20, 30])
            self.assertEqual(k.QueryInformationJobObject.call_count, 2)
            reg = {20: dict(pid=20, sessionId="abc"), 30: dict(pid=30, sessionId="other")}
            self.assertEqual(t._registration(reg.get)["pid"], 20)
            reg[20]["sessionId"] = "new"
            self.assertEqual(t._registration(reg.get)["sessionId"], "new")
            t._owner = None
            self.assertEqual(t._registration(reg.get), {})
        t.kid = "k"
        with mock.patch.object(term._keeper, "call", return_value={"ok": True, "pids":[10,20]}):
            self.assertEqual(t._job_pids(), [10,20])

    def test_dsh_tail(self):
        d = dshcli.DshClient()
        self.addCleanup(d.sel.close)
        d.proc, d.events, d._err_done = mock.Mock(), queue.Queue(), False
        p = d.proc
        p.wait.return_value = 7
        for chunk in ("失败".encode(), b""):
            d.events.put((p, p.stderr, chunk))
        with mock.patch.multiple(dshcli, WIN=True, queue=queue, create=True), mock.patch.object(d, "_print_line") as log:
            d._on_proc_exit()
            p.kill.assert_not_called()
            self.assertIn("退出码 7", str(log.call_args_list))
            self.assertIn("失败", str(log.call_args_list))
        d.running = True
        handler = conpty.CloseHandler(d)
        handler.finished.set()
        self.assertFalse(handler.handle(0))
        self.assertTrue(handler.handle(2))
        self.assertFalse(d.running)

    def test_pid_reuse(self):
        k, killed = mock.Mock(), []
        k.OpenProcess.side_effect = lambda mask, inherit, pid: pid
        k.WaitForSingleObject.return_value = 258
        k.GetSystemTimePreciseAsFileTime.side_effect = lambda t: setattr(t._obj, "dwLowDateTime", 100)
        k.TerminateProcess.side_effect = lambda h, code: killed.append(h) or True
        k.GetCurrentProcess.return_value = -1
        times = {-1: 1, 101: 10, 102: 9, 103: 20, 104: 30, 105: 101, 106: None}
        parents = {101: os.getpid(), 102: 101, 103: 101, 104: 103, 105: 101, 106: 101}
        with mock.patch.multiple(plat, kernel=k, WIN=True, _born=times.get, _parents=lambda: parents):
            self.assertTrue(plat.kill_tree(101, hard=True))
            self.assertEqual(killed, [104, 103, 101])
            self.assertEqual(k.CloseHandle.call_count, len(parents))
            parents[101] = 0
            self.assertFalse(plat.kill_tree(101))
            parents[101] = os.getpid()
            times[101] = None
            self.assertFalse(plat.kill_tree(101))
            self.assertEqual(len(killed), 3)


@unittest.skipUnless(sys.platform == "win32", "需要 Windows ConPTY")
class Windows(Isolated):
    def setUp(self):
        super().setUp()
        self.client = term._KeeperClient()
        self.enterContext(mock.patch.multiple(term, KEEP_SOCK=self.path, _keeper=self.client, terms=[], shells=[]))
        self.addCleanup(self.cleanup_keeper)

    def cleanup_keeper(self):
        try:
            if self.path.exists():
                self.assertTrue(term.stop_keeper(), "托管进程未退出")
                self.assertFalse(self.path.exists(), "托管地址未删除")
        finally:
            self.client.close()

    def python(self, code):
        return [sys.executable, "-I", "-X", "utf8", "-u", "-c", code]

    def start(self, args):
        p = conpty.Process(args, str(self.home), term.environment(), 100, 30)
        self.addCleanup(p.close)
        p.sock.settimeout(15)
        return p

    def drain(self, p, needle=None):
        buf = bytearray()
        end = time.monotonic() + 25
        while time.monotonic() < end:
            part = p.sock.recv(65536)
            if not part:
                self.assertIsNone(needle, bytes(buf[-1024:]))
                self.assertTrue(p.done.wait(5))
                return bytes(buf)
            buf.extend(part)
            if needle and needle in buf: return bytes(buf)
        self.fail("终端输出超时")

    def test_cmd_chinese(self):
        p = self.start([os.environ["COMSPEC"], "/d", "/q", "/c", "echo", "中文回显"])
        self.assertIn("中文回显".encode(), self.drain(p))
        self.assertEqual(p.poll(), 0)

    def test_resize(self):
        p = self.start(self.python("import os;print('READY');input();print('SIZE=%dx%d'%os.get_terminal_size(1))"))
        self.drain(p, b"READY")
        p.resize(87, 27)
        self.until(lambda: p.bridge.queries.size == (87, 27))
        p.sock.sendall(b"\r")
        self.assertIn(b"SIZE=87x27", self.drain(p))

    def test_large_input(self):
        p = self.start(self.python("import sys;print('READY');print('COUNT=%d'%sum(len(input()) for _ in range(256)))"))
        self.drain(p, b"READY")
        sender = threading.Thread(target=p.sock.sendall, args=((b"x"*512 + b"\r")*256,), daemon=True)
        sender.start()
        self.assertIn(b"COUNT=131072", self.drain(p))
        sender.join(3)
        self.assertFalse(sender.is_alive())

    def test_local_tail(self):
        with mock.patch.object(self.client, "ensure", return_value=False):
            t = term.Term("test", str(self.home), self.python("print('z'*90000);print('END_A');print('END_B');print('END_C')"), "shell")
        self.addCleanup(t.proc.close)
        self.until(lambda: not t.alive, 15)
        self.assertEqual(t.code, 0)
        for marker in (b"END_A", b"END_B", b"END_C"): self.assertIn(marker, t.buf)

    def child_cmd(self):
        return self.python("import subprocess,sys,time;from pathlib import Path;"
                           "p=subprocess.Popen([sys.executable,'-I','-X','utf8','-c','import time; time.sleep(120)']);"
                           "Path('child').write_text(str(p.pid),encoding='utf-8');time.sleep(120)")

    def child_handle(self):
        file = self.home / "child"
        self.until(lambda: file.exists() and file.stat().st_size)
        child = int(file.read_text(encoding="utf-8"))
        handle = plat.kernel.OpenProcess(0x100000, False, child)
        self.assertTrue(handle)
        self.addCleanup(plat.kernel.CloseHandle, handle)
        self.assertEqual(plat.kernel.WaitForSingleObject(handle, 0), 258)
        return handle

    def test_batch_argv(self):
        cmd = self.home / "路径 (test).cmd"
        cmd.write_bytes(b'@echo off\r\n"%PYTEST_EXE%" -I -X utf8 -c "import sys;print(repr(sys.argv[1:]))" %*\r\n')
        args = ["--key=x,y", "你好，世界！", "a b", ""]
        env = dict(term.environment(), PYTEST_EXE=sys.executable)
        p = plat.PipeProcess([str(cmd), *args], env, self.home)
        try:
            out, _ = p.communicate("", timeout=10)
            self.assertEqual(out.strip(), repr(args))
            self.assertIsNone(p.job.handle)
        finally:
            p.kill()
            p.wait(timeout=5)

    def test_wrapper_tail(self):
        child = "import time;open('ready','wb').close();time.sleep(.05);print(123456789)"
        p = self.start(self.python("import os,subprocess,sys,time;"
                                   f"subprocess.Popen([sys.executable,'-I','-X','utf8','-c',{child!r}])\n"
                                   "while not os.path.exists('ready'):time.sleep(.005)"))
        self.assertIn(b"123456789", self.drain(p))

    def test_pipe_process(self):
        p = plat.PipeProcess(self.python("print(input()[::-1])"), term.environment(), self.home)
        try:
            out, _ = p.communicate("甲乙\n", timeout=10)
            self.assertEqual(out.strip(), "乙甲")
        finally:
            p.kill()
            p.wait(timeout=5)

    def test_tree(self):
        p = self.start(self.child_cmd())
        h = self.child_handle()
        self.assertTrue(p.job.busy())
        self.assertIn(int((self.home / "child").read_bytes()), p.job.pids())
        p.signal(15)
        self.assertTrue(p.done.wait(7))
        self.assertEqual(plat.kernel.WaitForSingleObject(h, 5000), 0)

    def test_reconnect(self):
        self.assertTrue(self.client.ensure())
        cmd = self.python("print('KEEP_ME');input();print('BEFORE_EXIT');print('FINAL_LINE')")
        r = self.client.call(dict(op="spawn", cmd=cmd, cwd=str(self.home), env=term.environment(),
                                  meta=json.dumps(dict(sid="abc", kind="shell", cwd=str(self.home)))))
        self.assertTrue(r["ok"], r)
        kid = r["id"]
        self.assertIn(r["pid"], self.client.call(dict(op="pids", id=kid))["pids"])
        with self.client.open_stream(kid)[0] as s:
            s.settimeout(15)
            data = bytearray()
            while b"KEEP_ME" not in data:
                k, payload = term._recv_frame(s)
                self.assertEqual(k, term.T_OUT)
                data.extend(payload[8:])
        self.client.close()
        self.assertEqual(term.restore(), 1)
        t = term.shells[0]
        self.assertEqual(t.kid, kid)
        self.assertIn(b"KEEP_ME", t.buf)
        t.write(b"\r")
        self.until(lambda: not t.alive)
        self.assertIn(b"BEFORE_EXIT", t.buf)
        self.assertIn(b"FINAL_LINE", t.buf)
        self.assertEqual(t.code, 0)

    def test_keeper_crash_and_stale_file(self):
        p = subprocess.Popen([sys.executable, "-I", "-X", "utf8", str(term.KEEPER_SCRIPT), str(self.path)],
                             creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            self.until(self.client.connect_existing)
            self.assertEqual(self.client.pid, p.pid)
            old = ipc.address(self.path)
            r = self.client.call(dict(op="spawn", cmd=self.child_cmd(), cwd=str(self.home), env=term.environment()))
            self.assertTrue(r["ok"], r)
            h = self.child_handle()
        finally:
            p.kill()
            p.wait(timeout=5)
            self.client.close()
        self.assertEqual(plat.kernel.WaitForSingleObject(h, 5000), 0)
        self.assertEqual(ipc.address(self.path), old)
        self.assertTrue(self.client.ensure())
        self.assertNotEqual(ipc.address(self.path)[1], old[1])
        self.assertEqual(self.client.call({"op": "list"})["terms"], [])


if __name__ == "__main__":
    unittest.main()
