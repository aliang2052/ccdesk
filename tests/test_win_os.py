"""Windows 兼容测试：假数据/假 DLL 逻辑测试（Mac/Windows 都跑）+ 真 Windows 系统接口测试。"""
import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agents
import agy
import codex
import disk
import dsh
import gitview
import look
import nap
import osapi
import pi
import server


class WinPathAndSafetyTests(unittest.TestCase):
    def test_win_norm_and_isabs(self):
        self.assertTrue(osapi.win_isabs(r"C:\Users\alice\proj"))
        self.assertTrue(osapi.win_isabs("c:/Users/alice/proj"))
        self.assertTrue(osapi.win_isabs(r"\\server\share\dir"))
        self.assertEqual(osapi.win_norm("c:/Users/alice/../bob/proj/"), r"C:\Users\bob\proj")
        self.assertEqual(osapi.win_norm(r"d:\a\.\b"), r"D:\a\b")
        self.assertEqual(osapi.win_norm(r"\\srv\shr\a\..\b"), r"\\srv\shr\b")
        # 拒绝盘符相对路径、扩展前缀、备用数据流
        for bad in (
            "C:foo",
            "c:sub\\file.txt",
            r"\\?\C:\Users\alice",
            r"\\.\C:\Users\alice",
            r"\??\C:\Users\alice",
            r"C:\Users\alice\a.txt:stream",
            r"C:\Users\alice\a.txt::$DATA",
            "relative\\path",
            "/unix/path",
            "",
        ):
            self.assertFalse(osapi.win_isabs(bad), f"应拒绝 {bad!r}")
            self.assertEqual(osapi.win_norm(bad), "", f"应返回空串 {bad!r}")

    def test_win_inside_and_eq(self):
        self.assertTrue(osapi.win_eq(r"C:\Users\Alice\Proj", r"c:/users/alice/proj/"))
        self.assertTrue(osapi.win_inside(r"c:\users\alice\proj\a.txt", r"C:\Users\Alice\Proj"))
        self.assertTrue(osapi.win_inside(r"C:\Users\Alice\Proj", r"c:\users\alice\proj"))
        self.assertFalse(osapi.win_inside(r"C:\Users\Alice\Proj2\a.txt", r"C:\Users\Alice\Proj"))
        self.assertFalse(osapi.win_inside(r"D:\Users\Alice\Proj", r"C:\Users\Alice\Proj"))
        self.assertFalse(osapi.win_inside(r"C:\Users\Alice\Proj\..\other", r"C:\Users\Alice\Proj"))
        self.assertFalse(osapi.win_inside(r"C:\Users\Alice\Proj\a.txt:ads", r"C:\Users\Alice\Proj"))
        self.assertFalse(osapi.win_inside(r"\\?\C:\Users\Alice\Proj\a.txt", r"C:\Users\Alice\Proj"))
        self.assertFalse(osapi.win_inside("C:Proj\\a.txt", r"C:\Users\Alice\Proj"))
        self.assertTrue(osapi.win_inside(r"C:\foo", r"C:\\"))
        self.assertFalse(osapi.win_inside(r"D:\foo", r"C:\\"))

    def test_win_valid_name(self):
        for ok in ("readme.md", "我的文档 1.txt", ".gitignore", "a_b-c"):
            self.assertEqual(osapi.win_valid_name(ok), "", f"应合法: {ok!r}")
        for bad in (
            "", "   ", ".", "..",
            "CON", "con", "NUL.txt", "prn.md", "AUX", "COM1", "com9.log", "LPT1", "lpt9.json",
            "a<b", "a>b", "a:b", 'a"b', "a/b", r"a\b", "a|b", "a?b", "a*b", "a\x01b",
            "trail.", "trail ", "a.txt.", "a.txt ",
            "x" * 256,
        ):
            self.assertTrue(bool(osapi.win_valid_name(bad)), f"应拒绝: {bad!r}")

    def test_win_short_expand_and_uri(self):
        home = r"C:\Users\Alice"
        self.assertEqual(osapi.win_short(r"c:\users\alice\work\app", home), r"~\work\app")
        self.assertEqual(osapi.win_short(r"C:\Users\Alice", home), "~")
        self.assertEqual(osapi.win_short(r"C:\Users\Alice2\work", home), r"C:\Users\Alice2\work")
        self.assertEqual(osapi.win_expand(r"~\work\app", home), r"C:\Users\Alice\work\app")
        self.assertEqual(osapi.win_expand("~/work/app", home), r"C:\Users\Alice\work\app")
        self.assertEqual(osapi.win_file_uri_to_path("/C:/Users/Alice/a.txt"), r"C:\Users\Alice\a.txt")

    def test_claude_project_folder_and_project_dir(self):
        self.assertEqual(osapi.claude_project_folder(r"C:\Users\alice\my app"), "C--Users-alice-my-app")
        with mock.patch.object(server, "WIN", True):
            s = {"cwds": [r"c:\Users\Alice\work\demo", r"D:\other"]}
            got = server.project_dir(r"C:\Users\Alice\.claude\projects\C--Users-Alice-work-demo\abc.jsonl", s)
            self.assertEqual(got, r"c:\Users\Alice\work\demo")

    def test_gitview_win_rel_path_blocks_bad(self):
        with mock.patch.object(gitview, "WIN", True):
            for bad in (r"a\b.txt", "a.txt:stream", ".git/config", ".GIT/config", "CON.txt", "a./b.txt", "a /b.txt", "../x"):
                with self.assertRaises(gitview.Problem, msg=f"应拒绝 {bad!r}"):
                    gitview._validate_rel_path(r"C:\Users\alice\repo", bad)

    def test_disk_win_drives_and_movable_rules(self):
        with mock.patch.object(disk, "WIN", True), mock.patch.object(osapi, "drives", return_value=["C:\\", "D:\\"]):
            res = disk.one("/", False)
            self.assertEqual(res["abs"], "/")
            self.assertEqual([x["name"] for x in res["items"]], ["C:", "D:"])
            self.assertTrue(all(x["dir"] for x in res["items"]))

        with mock.patch.object(disk, "WIN", True), \
             mock.patch.object(disk, "HOME", r"C:\Users\Alice"), \
             mock.patch.object(disk, "APPS", {r"C:\Users\Alice\work\claude-sessions"}), \
             mock.patch("os.path.realpath", side_effect=lambda p: p):
            for blocked in (
                r"\\server\share\dir\file.txt",
                r"C:\Users\Alice\Desktop",
                r"C:\Users\Alice\AppData\Local\x",
                r"C:\Users\Alice\.claude\x",
                r"C:\Windows\System32\cmd.exe",
                r"D:\\",
                r"C:\Users\Alice\work\claude-sessions\server.py",
                r"C:\Users\Alice\work\proj\sub\file.txt:ads",
            ):
                with self.assertRaises(disk.Problem, msg=f"应禁止移动 {blocked!r}"):
                    disk.movable(blocked, used=(r"C:\Users\Alice\work\proj",))
            # 项目父目录被对话用过，不允许删/改名
            with self.assertRaises(disk.Problem):
                disk.movable(r"C:\Users\Alice\work", used=(r"C:\Users\Alice\work\proj",))
            # 合法子文件允许
            ok_p = disk.movable(r"C:\Users\Alice\Desktop\notes\todo.txt", used=(r"C:\Users\Alice\work\proj",))
            self.assertEqual(ok_p, r"C:\Users\Alice\Desktop\notes\todo.txt")

    def test_preflight_trash_never_nukes(self):
        with mock.patch("os.path.lexists", return_value=True):
            # UNC 拒绝
            with self.assertRaises(OSError):
                osapi._preflight_trash([r"\\server\share\a.txt"])
            # 超长路径拒绝
            with self.assertRaises(OSError):
                osapi._preflight_trash([r"C:\a" + "\\x" * 140])
            # 移动盘/网络映射盘拒绝
            fake_k32 = mock.Mock()
            fake_k32.GetDriveTypeW.return_value = 4  # DRIVE_REMOTE
            with self.assertRaises(OSError):
                osapi._preflight_trash([r"Z:\work\a.txt"], k32=fake_k32)
            # NukeOnDelete=1 拒绝
            fake_k32.GetDriveTypeW.return_value = osapi.DRIVE_FIXED
            with mock.patch.object(osapi, "_nuke_on_delete_enabled", return_value=True):
                with self.assertRaises(OSError):
                    osapi._preflight_trash([r"C:\work\a.txt"], k32=fake_k32)
            # SHQueryRecycleBinW 失败拒绝
            fake_sh32 = mock.Mock()
            fake_sh32.SHQueryRecycleBinW.return_value = -1
            with mock.patch.object(osapi, "_nuke_on_delete_enabled", return_value=False):
                with self.assertRaises(OSError):
                    osapi._preflight_trash([r"C:\work\a.txt"], k32=fake_k32, sh32=fake_sh32)

    def test_replace_retry_recovers_from_permission_error(self):
        calls = [0]
        def flaky(a, b):
            calls[0] += 1
            if calls[0] < 3:
                raise PermissionError("busy")
        with mock.patch.object(sys, "platform", "win32"), \
             mock.patch("os.replace", side_effect=flaky), \
             mock.patch("time.sleep"):
            osapi.replace_retry("a", "b")
        self.assertEqual(calls[0], 3)

    def test_agents_win_argv_and_proxy_env(self):
        fake = {"id": "claude", "name": "Claude", "family": "claude", "builtin": True,
                "command": "claude", "dir": r"C:\Users\Alice\.claude", "color": "#d97757", "mark": "C",
                "proxy": "http://127.0.0.1:7890"}
        with mock.patch.object(agents, "WIN", True), mock.patch.object(agents, "get", return_value=fake):
            out = agents.argv("claude", ["claude", "--resume", "abc"])
            self.assertEqual(out, ["claude", "--resume", "abc"])  # 不再加 /usr/bin/env
            env = agents.proxy_env("claude")
            self.assertEqual(env["HTTP_PROXY"], "http://127.0.0.1:7890")
            self.assertEqual(env["NO_PROXY"], agents.NO_PROXY)


class FakeWin32ProcessLogicTests(unittest.TestCase):
    def test_alive_and_end_verify_start_time(self):
        closed = []
        terminated = []

        class FakeK32:
            def OpenProcess(self, access, inherit, pid):
                return 100 + pid if pid in (42, 99) else 0
            def CloseHandle(self, h):
                closed.append(h)
                return 1
            def WaitForSingleObject(self, h, ms):
                return osapi.WAIT_TIMEOUT if h == 142 else 0
            def TerminateProcess(self, h, code):
                terminated.append((h, code))
                return 1

        fake_dlls = {"k32": FakeK32(), "u32": mock.Mock()}
        with mock.patch.object(osapi, "_load_dlls", return_value=fake_dlls), \
             mock.patch.object(osapi, "_query_start", return_value=1700000100.0):
            self.assertTrue(osapi.alive(42))
            self.assertFalse(osapi.alive(99))
            self.assertFalse(osapi.alive(999))
            # 启动时间对不上（疑似 PID 复用）-> 绝不结束
            self.assertFalse(osapi.end(42, 1700000000.0, hard=True))
            self.assertEqual(terminated, [])
            # 启动时间为空 -> 绝不结束
            self.assertFalse(osapi.end(42, None, hard=True))
            self.assertEqual(terminated, [])
            # 启动时间吻合 -> 结束
            self.assertTrue(osapi.end(42, 1700000100.5, hard=True))
            self.assertEqual(terminated, [(142, 1)])
            self.assertIn(142, closed)

    def test_holders_always_closes_rm_session(self):
        ended = []

        class FakeRM:
            def RmStartSession(self, p_sess, flags, key):
                p_sess._obj.value = 77
                return 0
            def RmRegisterResources(self, sess, n, arr, a, b, c, d):
                return 0
            def RmGetList(self, sess, p_need, p_cnt, buf, p_reason):
                if buf is None:
                    p_need._obj.value = 1
                    return osapi.ERROR_MORE_DATA
                buf[0].Process.dwProcessId = 1234
                p_cnt._obj.value = 1
                return 0
            def RmEndSession(self, sess):
                ended.append(sess)
                return 0

        with tempfile.NamedTemporaryFile() as f:
            with mock.patch.object(osapi, "_load_dlls", return_value={"rm": FakeRM()}):
                res = osapi.holders([f.name])
            self.assertEqual(res, {f.name: [1234]})
            self.assertEqual(ended, [77])

    def test_nap_and_running_matchers_on_fake_win_procs(self):
        fake_procs = [
            {"pid": 500, "ppid": 1, "name": "claude.exe", "exe": r"C:\bin\claude.exe",
             "cmdline": r'"C:\bin\claude.exe" --resume 11111111-1111-1111-1111-111111111111',
             "start": time.time() - 120, "rss": 50 * 1024 * 1024},
            {"pid": 501, "ppid": 500, "name": "cmd.exe", "exe": r"C:\Windows\System32\cmd.exe",
             "cmdline": r"cmd.exe /c C:\Users\a\.claude\shell-snapshots\s.sh",
             "start": time.time() - 30, "rss": 10 * 1024 * 1024},
            {"pid": 600, "ppid": 1, "name": "python.exe", "exe": r"C:\Python313\python.exe",
             "cmdline": r"C:\Python313\python.exe -X utf8 -I C:\app\dshcli.py --resume abc",
             "start": time.time() - 60, "rss": 20 * 1024 * 1024},
        ]
        with mock.patch.object(nap, "WIN", True), mock.patch.object(osapi, "procs", return_value=fake_procs):
            tbl = nap.table(fresh=True)
            self.assertIn(500, tbl)
            self.assertEqual(tbl[500]["rss"], 50 * 1024 * 1024)
            self.assertEqual(nap.usage(500, tbl), 60 * 1024 * 1024)

        with mock.patch.object(dsh, "WIN", True), \
             mock.patch.object(osapi, "alive", return_value=True), \
             mock.patch.object(osapi, "procs", return_value=fake_procs):
            self.assertTrue(dsh._pid_is_dshcli(600))
            self.assertFalse(dsh._pid_is_dshcli(500))

        with tempfile.TemporaryDirectory() as td:
            sess = Path(td) / "sessions"
            sess.mkdir()
            (sess / "500.json").write_text(json.dumps({
                "pid": 500, "sessionId": "11111111-1111-1111-1111-111111111111", "status": "idle"
            }), encoding="utf-8")
            with mock.patch.object(server, "WIN", True), \
                 mock.patch.object(server, "RUNNING", sess), \
                 mock.patch.object(agents, "claude_roots", return_value=[("claude", Path(td))]), \
                 mock.patch.object(osapi, "procs", return_value=fake_procs):
                got = server.running()
            self.assertIn("11111111-1111-1111-1111-111111111111", got)
            self.assertEqual(got["11111111-1111-1111-1111-111111111111"]["pid"], 500)

    def test_startup_scripts_encoding_and_format(self):
        cmd_raw = (ROOT / "start.cmd").read_bytes()
        self.assertTrue(all(b < 128 for b in cmd_raw), "start.cmd 必须纯 ASCII")
        self.assertIn(b"\r\n", cmd_raw)
        self.assertNotIn(b"\n", cmd_raw.replace(b"\r\n", b""), "start.cmd 必须 CRLF")

        ps_raw = (ROOT / "start.ps1").read_bytes()
        self.assertTrue(ps_raw.startswith(b"\xef\xbb\xbf"), "start.ps1 必须带 UTF-8 BOM")
        self.assertIn(b"\r\n", ps_raw)
        ps_text = ps_raw.decode("utf-8-sig")
        self.assertIn("-X", ps_text)
        self.assertIn("utf8", ps_text)
        self.assertIn("WindowsApps", ps_text)
        self.assertIn("/ping", ps_text.replace("${Url}ping", "/ping"))


@unittest.skipUnless(sys.platform == "win32", "仅在真 Windows 上运行")
class RealWindowsAPITests(unittest.TestCase):
    def test_real_procs_and_alive_self(self):
        me = os.getpid()
        self.assertTrue(osapi.alive(me))
        plist = osapi.procs(fresh=True)
        hit = next((p for p in plist if p["pid"] == me), None)
        self.assertIsNotNone(hit)
        self.assertTrue(hit["exe"].lower().endswith(".exe"))
        self.assertTrue(bool(hit["cmdline"]))
        self.assertGreater(hit["start"], 1_000_000_000)
        self.assertGreater(hit["rss"], 0)

    def test_real_cwd_self(self):
        got = osapi.cwd(os.getpid())
        self.assertTrue(osapi.win_eq(got, os.getcwd()), f"{got!r} != {os.getcwd()!r}")

    def test_real_drives(self):
        drvs = osapi.drives()
        self.assertTrue(len(drvs) >= 1)
        sys_drv = (os.environ.get("SystemDrive") or "C:").upper() + "\\"
        self.assertIn(sys_drv, [d.upper() for d in drvs])

    def test_real_holders_tempfile(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "locktest.txt")
            with open(p, "w+b") as f:
                f.write(b"hello")
                f.flush()
                got = osapi.holders([p])
                self.assertIn(os.getpid(), got[p])
            self.assertEqual(osapi.holders([p])[p], [])

    def test_real_trash_tempfile(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "trash_me.txt")
            Path(p).write_text("trash test", encoding="utf-8")
            self.assertTrue(os.path.exists(p))
            osapi.trash([p])
            self.assertFalse(os.path.exists(p))
        with self.assertRaises(OSError):
            osapi.trash([r"\\nonexistent-server\share\file.txt"])

    def test_real_server_smoke(self):
        # 找一个临时空闲端口，避免碰 47821
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with tempfile.TemporaryDirectory() as fake_home:
            env = dict(os.environ)
            env["USERPROFILE"] = fake_home
            env["HOME"] = fake_home
            env["CS_PORT"] = str(port)
            env["CS_RULES_HOME"] = fake_home
            env["CS_SPEND_DB"] = os.path.join(fake_home, "spend.db")
            env["CS_LIB_DB"] = os.path.join(fake_home, "lib.db")
            proc = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(ROOT / "server.py")],
                cwd=str(ROOT),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            try:
                base = f"http://127.0.0.1:{port}"
                up = False
                for _ in range(80):
                    if proc.poll() is not None:
                        break
                    try:
                        with urlopen(f"{base}/ping", timeout=1) as r:
                            if r.read().decode("utf-8").strip() == "claude-sessions":
                                up = True
                                break
                    except OSError:
                        time.sleep(0.1)
                self.assertTrue(up, f"server 未启动: {proc.stderr.read().decode('utf-8', 'replace') if proc.poll() is not None else 'timeout'}")

                # SO_EXCLUSIVEADDRUSE 应阻止另一个 socket 绑定同一端口
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s2:
                    s2.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    with self.assertRaises(OSError):
                        s2.bind(("127.0.0.1", port))

                with urlopen(f"{base}/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                m = re.search(r'TOKEN="([^"]+)"', html)
                self.assertIsNotNone(m)
                req = Request(f"{base}/api/list", headers={"X-Token": m.group(1)})
                with urlopen(req, timeout=10) as r:
                    data = json.loads(r.read().decode("utf-8"))
                self.assertEqual(data.get("os"), "win")
                self.assertIn("rows", data)

                qreq = Request(f"{base}/api/quit", data=b"{}", headers={"X-Token": m.group(1), "Content-Type": "application/json"}, method="POST")
                with urlopen(qreq, timeout=5) as r:
                    self.assertEqual(r.status, 200)
                proc.wait(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
