"""Windows 兼容测试：假数据/假 DLL 逻辑测试（Mac/Windows 都跑）+ 真 Windows 系统接口测试。"""
import ctypes
import hashlib
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import threading
import io
import unittest
from pathlib import Path
from unittest import mock
from urllib.request import Request, build_opener, ProxyHandler

if sys.platform == "win32" and __name__ == "__main__":
    # 模块导入时就会记住家目录、读配置和计算 keeper 地址。
    _tmp = tempfile.TemporaryDirectory()
    _home = str(Path(_tmp.name).resolve())
    os.environ.update(HOME=_home, USERPROFILE=_home, LOCALAPPDATA=_home, APPDATA=_home,
                      CS_RULES_HOME=_home, DSH_HOME=_home, CS_PORT="49287")
    os.environ.pop("CCDESK_DSH_RUN", None)

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import agents
import agy
import appgate
import codex
import disk
import dsh
import gitview
import look
import nap
import osapi
import pi
import plat
import prefs
import remote
import rules
import term
import unread
import usage
import branch
import library
import server
import phone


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
             mock.patch.object(osapi, "win_long", side_effect=lambda p, fixed=False: osapi.win_norm(p)), \
             mock.patch.object(osapi, "win_below", side_effect=osapi.win_inside), \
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
        with mock.patch("os.path.lexists", return_value=True), mock.patch.object(osapi, "win_long", side_effect=osapi.win_norm):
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
        self.enterContext(mock.patch.object(ctypes, "get_last_error", return_value=87, create=True))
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
            self.assertFalse(osapi.end(42, 1700000100.5, hard=True))
            self.assertFalse(osapi.end(42, 1700000100.0))
            self.assertFalse(osapi.end(99, 1700000100.0, hard=True))
            self.assertFalse(osapi.end(2**32 + 42, 1700000100.0, hard=True))
            self.assertEqual(terminated, [])
            self.assertTrue(osapi.end(42, 1700000100.0, hard=True))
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


class ReviewTests(unittest.TestCase):
    def test_layout(self):
        wide = ctypes.sizeof(ctypes.c_void_p) == 8
        for cls, size, align in (
            (osapi._FILETIME, 8, 4), (osapi._GUID, 16, 4),
            (osapi._PROCESSENTRY32W, 568 if wide else 556, 8 if wide else 4),
            (osapi._PROCESS_MEMORY_COUNTERS, 72 if wide else 40, 8 if wide else 4),
            (osapi._PROCESS_BASIC_INFORMATION, 48 if wide else 24, 8 if wide else 4),
            (osapi._UNICODE_STRING, 16 if wide else 8, 8 if wide else 4),
            (osapi._RM_UNIQUE_PROCESS, 12, 4), (osapi._RM_PROCESS_INFO, 668, 4),
            (osapi._SHQUERYRBINFO, 24 if wide else 20, 8 if wide else 1),
        ):
            self.assertEqual((ctypes.sizeof(cls), ctypes.alignment(cls)), (size, align), cls.__name__)
        self.assertEqual(osapi._RM_PROCESS_INFO.ApplicationType.offset, 652)
        self.assertEqual(osapi._PROCESSENTRY32W.szExeFile.offset, 44 if wide else 36)

    def test_com_veto(self):
        sink = osapi._RecycleSink()
        self.assertEqual(len(sink.methods), 19)
        self.assertLess(sink.methods[11](sink.ptr, 0, 42), 0)
        self.assertTrue(sink.failed)
        sink = osapi._RecycleSink()
        self.assertEqual(sink.methods[11](sink.ptr, 0x80, 42), 0)
        self.assertLess(sink.methods[12](sink.ptr, 0x80, 42, 0, None), 0)
        self.assertEqual(sink.after, 0)

    def test_recycle_status(self):
        ole, shell = mock.Mock(), mock.Mock()
        def make(*args):
            args[-1]._obj.value = 123
            return 0
        ole.CoInitializeEx.return_value = 0
        ole.CoCreateInstance.side_effect = shell.SHCreateItemFromParsingName.side_effect = make
        sink = osapi._RecycleSink()
        def perform(_):
            pre = sink.methods[11](sink.ptr, flags, 42)
            return pre or sink.methods[12](sink.ptr, flags, 42, 0x270008, 99)
        def slot(_, i, *args):
            return perform if i == 21 else lambda *_: 0
        with mock.patch.object(osapi, "_com_vtable", side_effect=slot), mock.patch.object(osapi, "_RecycleSink", return_value=sink):
            flags = 0x82
            osapi._trash_sta(dict(ole32=ole, sh32=shell), ["x"])
            self.assertEqual(sink.after, 1)
            flags = 2
            with self.assertRaisesRegex(OSError, r"pre.dwFlags=0x00000002.*Perform=0x80004004"):
                osapi._trash_sta(dict(ole32=ole, sh32=shell), ["x"])

    def test_trash_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td) / "中文"
            folder.mkdir()
            src = folder / "x"
            src.write_bytes(b"data")
            with mock.patch.object(osapi, "_trash_sta", side_effect=OSError("cancel")):
                with self.assertRaisesRegex(OSError, "cancel"):
                    osapi._protected_trash({}, [str(src)])
            self.assertEqual(list(Path(td).iterdir()), [folder])
            self.assertEqual(src.read_bytes(), b"data")
            with mock.patch.object(osapi, "_trash_sta", side_effect=lambda *_: src.unlink()):
                with self.assertRaisesRegex(OSError, "已保留副本"):
                    osapi._protected_trash({}, [str(src)])
            self.assertEqual(next(folder.glob(".ccdesk-save-*")).read_bytes(), b"data")

    def test_trash_folder_no_walk(self):
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.object(osapi, "_trash_sta") as trash, mock.patch("os.listdir") as walk, mock.patch("os.link") as link:
                osapi._protected_trash({}, [td])
                trash.assert_called_once()
                walk.assert_not_called()
                link.assert_not_called()

    def test_adapters(self):
        self.assertEqual(osapi._Adapter.status.offset, 104 if ctypes.sizeof(ctypes.c_void_p) == 8 else 68)
        addr = ctypes.create_string_buffer(b"\x02\0\0\0\xc0\xa8\x01\x04" + bytes(8))
        u = osapi._Unicast(0, None, ctypes.addressof(addr), 16)
        a = osapi._Adapter()
        a.length, a.kind, a.status, a.first = ctypes.sizeof(a), 71, 1, ctypes.addressof(u)
        def query(family, flags, reserved, buf, n):
            ctypes.memmove(buf, ctypes.byref(a), a.length)
            return 0
        self.assertEqual(osapi._adapter_ips(query), ["192.168.1.4"])
        a.status = 2
        self.assertEqual(osapi._adapter_ips(query), [])
        with mock.patch.object(phone, "WIN", True), mock.patch.object(osapi, "adapter_ips", return_value=["1.1.1.1","192.168.1.4"]):
            self.assertEqual(phone.addrs(True)[:2], (["192.168.1.4"], ""))
            self.assertEqual(phone.allowed_hosts(123), {"192.168.1.4:123"})
            phone.invalidate_addrs()

    def test_short_cloud_and_removable(self):
        k = mock.Mock()
        k.GetDriveTypeW.return_value = 2
        def expand(path, buf, n):
            buf.value = path.replace("RUNNER~1", "Runner User")
            return len(buf.value)
        k.GetLongPathNameW.side_effect = expand
        with mock.patch.object(osapi, "_load_dlls", return_value={"k32": k}), mock.patch("os.lstat") as stat, mock.patch.object(os, "name", "nt"):
            stat.return_value.st_reparse_tag = 0x9000101a
            self.assertEqual(osapi.win_long(r"C:\RUNNER~1\Desktop"), r"C:\Runner User\Desktop")
            self.assertFalse(osapi.win_plain(r"C:\RUNNER~1", fixed=True))
            stat.return_value.st_reparse_tag = 0xa0000003
            self.assertFalse(osapi.win_plain(r"C:\link"))

    def test_phone_acl_failure(self):
        error = subprocess.CalledProcessError(1, ["powershell", "secret"], stderr=(
            b"secret\r\nACL key.pem owner RuntimeException 80131501\r\npassword=secret"))
        with tempfile.TemporaryDirectory() as td, mock.patch.object(phone, "DIR", Path(td)), \
             mock.patch.object(osapi, "win_plain", return_value=True), \
             mock.patch.dict(os.environ, SystemRoot=td, PsModulePath="ps7"), \
             mock.patch.object(sys, "stderr", new_callable=io.StringIO) as log, \
             mock.patch.object(subprocess, "run", side_effect=error) as run:
            phone._key_file().write_bytes(b"secret")
            with self.assertRaisesRegex(phone.Problem, "^无法保护手机访问密钥$"):
                phone._private_dir(phone.DIR)
            env = run.call_args.kwargs["env"]
            self.assertNotIn("PSMODULEPATH", {k.upper() for k in env})
            self.assertEqual(os.environ["PsModulePath"], "ps7")
            self.assertEqual(env["CCDESK_CERT_FILES"], "key.pem")
            self.assertIn("key.pem owner RuntimeException 80131501", log.getvalue())
            run.side_effect = None
            run.return_value.stdout = b"secret"
            with self.assertRaises(phone.Problem):
                phone._private_dir(phone.DIR)
            self.assertNotIn("secret", log.getvalue())
            run.return_value.stdout = b"ACL OK\r\n"
            phone._private_dir(phone.DIR)

    def test_windows_shell_modules(self):
        with mock.patch.object(plat, "WIN", True), mock.patch.object(plat, "_registry", return_value=[]), \
             mock.patch.object(plat, "_find", side_effect=lambda name, env: Path(name)):
            for name in ("PowerShell.EXE", "pwsh.exe", "agent.exe"):
                env = {"PSModulePath": "ps7"}
                plat.resolve([name], env)
                self.assertEqual(env.get("PSMODULEPATH"), None if name == "PowerShell.EXE" else "ps7")

    def test_phone_no_downgrade(self):
        with mock.patch.object(phone, "WIN", True), mock.patch.object(plat, "resolve", side_effect=FileNotFoundError()), \
             mock.patch.object(Path, "is_file", return_value=False), mock.patch.object(phone, "PhoneServer") as listener, \
             mock.patch.object(phone, "addrs", return_value=([], "", "test")), mock.patch.object(phone, "_last_error", ""):
            self.assertFalse(phone._start_listener(server.Handler))
            self.assertEqual(phone._last_error, "需要安装 Git for Windows")
            listener.assert_not_called()

    def test_no_external_peek(self):
        with mock.patch.object(server, "WIN", True), mock.patch.object(server, "osa") as osa, \
             mock.patch.object(term, "of", return_value=None):
            self.assertIsNone(server.ask_card("missing", {"on":False}))
            with self.assertRaises(server.Fail):
                server.answer({"id":"missing", "n":0}, True)
            osa.assert_not_called()

    def test_batch_first(self):
        t = mock.Mock()
        prompt = '中文， "abc" %PATH%\n下一行'
        with mock.patch.object(server, "WIN", True), mock.patch.object(term, "plat", plat, create=True), \
             mock.patch.object(term, "agent_env", return_value={}), mock.patch.object(plat, "resolve", return_value=plat.Batch()), \
             mock.patch.object(server, "web_start", return_value=t) as start, mock.patch.object(server.tasks, "mark_web"):
            server.web_begin("sid", "dir", ["cli", "--settings", "{}"], prompt, [], "alt")
            args = start.call_args.args[2]
            self.assertNotIn(prompt, args)
            self.assertEqual(Path(args[2]).read_bytes(), b"{}")
            t.later.assert_called_once_with(prompt, [])
            t._settings.cleanup()

    def test_batch_usage(self):
        def run(args, env, home):
            self.assertEqual(Path(args[args.index("--settings")+1]).read_bytes(), b'{"disableAllHooks":true}')
            self.assertEqual(Path(args[args.index("--system-prompt-file")+1]).read_bytes(), b"a\nb")
            proc = mock.Mock()
            proc.stdin, proc.stdout = io.StringIO(), io.StringIO("done")
            return proc
        with mock.patch.multiple(term, WIN=True, plat=plat, create=True), mock.patch.object(term, "agent_env", return_value={}), \
             mock.patch.object(plat, "resolve", return_value=plat.Batch()), mock.patch.object(plat, "PipeProcess", side_effect=run):
            self.assertEqual(usage.shell(["cli", "--system-prompt", "a\nb", *usage.AS_USER], aid="test"), "done")

    def test_win_temp_writes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with mock.patch.multiple(nap, WIN=True, FILE=root/"nap.json"), \
                 mock.patch.multiple(server, WIN=True, WEBOPEN=root/"webopen.json"), \
                 mock.patch.multiple(phone, WIN=True, DIR=root, _ensure_dir=lambda: root, _data_cache={}), \
                 mock.patch.object(os, "chmod", side_effect=TypeError("fd")):
                for write in (nap._write, server._write_webopen, phone._write):
                    write({"on": True})
                    with mock.patch.object(json, "dump", side_effect=OSError("写入失败")), self.assertRaisesRegex(OSError, "写入失败"):
                        write({})
                self.assertEqual(sorted(p.name for p in root.iterdir()), ["nap.json", "phone.json", "webopen.json"])

    def test_post_drain(self):
        h = object.__new__(server.Handler)
        h.headers = {"Content-Length": "6"}
        h.connection = mock.Mock()
        h.rfile = io.BytesIO(b"data")
        h._read_bytes = 2
        h._drain_post()
        self.assertEqual(h.rfile.tell(), 4)

    def test_trash_move(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "x"
            src.write_bytes(b"data")
            dest = Path(td) / "recycled"
            with mock.patch.object(osapi, "_trash_sta", side_effect=lambda *_: src.rename(dest)):
                osapi._protected_trash({}, [str(src)])
            self.assertEqual(list(Path(td).iterdir()), [dest])
            self.assertEqual(dest.stat().st_nlink, 1)

    def test_library_sources(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        sess = root / "sessions"
        for sub in ("2026", "junction"):
            (sess / sub).mkdir(parents=True)
            (sess / sub / "test.jsonl").touch()
        self.enterContext(mock.patch.multiple(library, WIN=True, CODEX_DIR=root, CLAUDE_DIR=root / "claude",
                                              PI_DIR=root / "pi", AGY_DIR=root / "agy"))
        self.enterContext(mock.patch.object(agents, "claude_roots", return_value=[]))
        self.enterContext(mock.patch.object(dsh, "session_files", return_value=[]))
        with mock.patch.object(osapi, "win_plain", side_effect=lambda p: "junction" not in Path(p).parts):
            self.assertEqual([p for _, _, p in library.sources()], [sess / "2026/test.jsonl"])

    def test_rm_batches(self):
        paths = [f"{i}.lock" for i in range(1024)]
        def probe(rm, batch):
            return [42] if paths[300] in batch else []
        with mock.patch.object(osapi, "_load_dlls", return_value={"rm": object()}), \
             mock.patch.object(osapi, "_rm_query_one", side_effect=probe) as call:
            got = osapi.holders(paths)
            self.assertEqual([p for p in got if got[p]], [paths[300]])
            self.assertEqual(call.call_count, 20)
            call.side_effect = OSError("busy")
            with self.assertRaises(OSError):
                osapi.holders(paths, strict=True)

    def test_rm_cache(self):
        sid = "1" * 36
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            p = folder / (sid + ".lock")
            p.touch()
            with mock.patch.object(osapi, "_rm_cache", {}), \
                 mock.patch.object(osapi, "holders", return_value={str(p): []}) as probe, \
                 mock.patch.object(threading, "Thread") as worker:
                for _ in range(20):
                    self.assertEqual(osapi.lock_holders(folder, cached=True), {})
                worker.assert_called_once()
                probe.assert_not_called()
                worker.call_args.kwargs["target"]()
                self.assertEqual(osapi.lock_holders(folder, cached=True), {})
                worker.assert_called_once()
                probe.return_value = {str(p): [42]}
                self.assertEqual(osapi.lock_holders(folder, True, sid)[str(p)], [42])
                self.assertEqual(probe.call_count, 2)

    def test_external_pid_not_ours(self):
        sid = "1" * 36
        with mock.patch.object(server, "WIN", True), mock.patch.object(term, "of", return_value=None), \
             mock.patch.object(server, "is_codex_id", return_value=True), \
             mock.patch.object(codex, "running", return_value={sid: dict(pid=123, start=100, tty="??", near=[])}), \
             mock.patch.object(osapi, "end") as end:
            with self.assertRaises(server.Fail):
                server.force_end(sid)
            end.assert_not_called()

    def test_job_reuse(self):
        run = dict(job="abc", start=12, pid=72, agent="custom", written=14)
        with mock.patch.object(server, "_running_strict") as fresh, mock.patch.object(usage, "shell") as shell:
            for changed in (dict(start=13), dict(written=11), dict(agent="other"), dict(pid=71)):
                fresh.return_value = {"a": dict(run, **changed)}
                with self.assertRaises(server.Fail):
                    server._stop_job("a", "custom", run)
            shell.assert_not_called()
            fresh.return_value = {"a": run}
            with mock.patch.object(agents, "argv", side_effect=lambda aid, cmd: cmd):
                server._stop_job("a", "custom", run)
            shell.assert_called_once_with(["claude", "stop", "abc"], 30, aid="custom")

    def test_agent_children(self):
        fake = mock.Mock()
        fake.stdin = io.StringIO()
        fake.stdout = io.StringIO("hello\n")
        proc = mock.Mock(return_value=fake)
        self.enterContext(mock.patch.multiple(term, WIN=True, plat=plat, create=True))
        self.enterContext(mock.patch.object(plat, "PipeProcess", proc))
        self.enterContext(mock.patch.object(term, "environment", return_value={"PATH": "test"}))
        self.enterContext(mock.patch.object(agents, "WIN", True))
        self.enterContext(mock.patch.object(agents, "get", side_effect=lambda aid: dict(command=aid, proxy="http://" + aid)))
        self.assertEqual(usage.shell(["claude", "-p"]), "hello\n")
        self.assertEqual(proc.call_args.args[1]["HTTP_PROXY"], "http://claude")
        self.assertEqual(term.agent_env("alt")["HTTP_PROXY"], "http://alt")
        sid = "11111111-1111-1111-1111-111111111111"
        fake.stdin = io.StringIO()
        fake.stdout = io.StringIO(json.dumps({"id": 1, "result": {"thread": {"id": sid}}}))
        self.assertEqual(branch.codex_app_server_fork("old", "turn"), sid)
        self.assertEqual(proc.call_args.args[1]["HTTPS_PROXY"], "http://codex")
        with mock.patch.object(codex, "WIN", True), mock.patch.object(osapi, "_resolve_argv", side_effect=lambda a, env: a), \
             mock.patch.object(subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertEqual(codex.official("archive", sid), "")
            self.assertEqual(run.call_args.kwargs["env"]["HTTP_PROXY"], "http://codex")

    def test_path_forms(self):
        for bad in ("C:x", r"\\?/C:/x", r"//.\C:/x", r"C:/x:N", r"C:\x\COM¹.md", r"C:\a.\x", r"C:\CONOUT$"):
            self.assertFalse(osapi.win_isabs(bad), bad)
        self.assertFalse(osapi.win_inside(r"C:\strasse\a", r"C:\straße"))
        self.assertFalse(osapi.win_plain(r"C:\root\GIT~1\config"))
        self.assertFalse(osapi.win_expand(r"~\D:\else", r"C:\home"))
        with mock.patch.object(look, "WIN", True), mock.patch.object(gitview, "WIN", True):
            for rel in ("GIT~1/config", "a/.GiT/config", "a/b. /f", "C:x", r"..\x", "f:ads"):
                with self.assertRaises(gitview.Problem):
                    gitview._validate_rel_path(r"C:\repo", rel)
            for rel in ("GIT~1/config", ".secret", "a/../x", "f:ads", "/abs", r"\\?\C:\x", "CON.txt"):
                with self.assertRaises(disk.Problem):
                    look.web_file(r"C:\repo", rel)
        with mock.patch.object(agents, "WIN", True), mock.patch.object(agents, "HOME", Path(r"C:\home")):
            cfg = dict(id="test", name="工具", color="#234567", mark="T", command="test", dir=r"C:\home\cfg")
            for k, v in (("dir", r"~\D:\root"), ("dir", r"~\..\etc"), ("command", "C:test"), ("command", "app.exe:stream")):
                with self.assertRaises(agents.Problem):
                    agents._validate_custom(dict(cfg, **{k: v}), set(), set(), False)

    @unittest.skipUnless(shutil.which("node"), "未安装 Node")
    def test_frontend_separators(self):
        html = (ROOT / "index.html").read_text(encoding="utf-8")
        decls = "\n".join(line for line in html.splitlines() if line.startswith(("const pathBase=", "const isRelPath=", "const baseName=")))
        decls += "\n" + html.split("/* GIT_RULES_START */")[1].split("/* GIT_RULES_END */")[0]
        js = r"""
const assert=require("assert");
let isWin=false;
""" + decls + r"""
assert.strictEqual(pathBase("/tmp/foo\\bar"),"foo\\bar");
assert.strictEqual(baseName("/tmp/foo\\bar"),"foo\\bar");
assert(isRelPath("C:\\tmp"));
assert.deepStrictEqual(gitSplitPath("/a/b\\c"),{dir:"/a",name:"b\\c"});
assert.strictEqual(gitJoinPath("/a/b\\c","d"),"/a/b\\c/d");
isWin=true;
assert.strictEqual(pathBase("C:\\tmp\\文件"),"文件");
assert.strictEqual(baseName("C:\\tmp\\文件"),"文件");
assert(!isRelPath("C:\\tmp"));
assert.strictEqual(gitJoinPath("C:\\tmp","a/b"),"C:\\tmp\\a\\b");
"""
        subprocess.run(["node", "-e", js], timeout=10, check=True, **osapi.nowindow_kw())


class MergeWindowsFeatureTests(unittest.TestCase):
    def test_agents_win_login_path_public_and_builtin_cmd(self):
        with tempfile.TemporaryDirectory() as td:
            bindir = Path(td) / "bin"
            bindir.mkdir()
            fake_exe = bindir / ("myclaude.exe" if sys.platform == "win32" else "myclaude")
            fake_exe.write_bytes(b"#!/bin/sh\n")
            fake_exe.chmod(0o755)
            with mock.patch.object(agents, "WIN", True), \
                 mock.patch.object(agents, "HOME", Path(td)), \
                 mock.patch.object(agents, "FILE", Path(td) / "agents.json"), \
                 mock.patch.object(plat, "environment", return_value={"PATH": str(bindir)}), \
                 mock.patch.object(subprocess, "run", side_effect=AssertionError("WIN 不应调 /bin/zsh")), \
                 mock.patch.object(osapi, "win_plain", return_value=True):
                agents.invalidate()
                self.assertEqual(agents._login_path(), str(bindir))
                pub = agents.public()
                by_id = {x["id"]: x for x in pub}
                for aid in ("claude", "codex", "agy", "pi", "dsh"):
                    self.assertIn("has", by_id[aid])
                    self.assertIn("cmdset", by_id[aid])
                    self.assertIn("ok", by_id[aid])
                self.assertTrue(by_id["claude"]["cmdset"])
                self.assertFalse(by_id["dsh"]["cmdset"])
                # 内置工具命令校验在 Windows 上同样走 _validate_command 的 WIN 规则
                self.assertEqual(agents._validate_command("myclaude.exe"), "myclaude.exe")
                for bad in ("", "  ", "-v", "C:rel", "bad.exe:ads", r"..\bad.exe", "bad arg"):
                    with self.assertRaises(agents.Problem, msg=bad):
                        agents._validate_command(bad)
                agents.invalidate()

    def test_agy_args_and_usage_no_agyp(self):
        self.assertFalse(hasattr(agy, "AGYP"))
        self.assertEqual(agy.args("s1", True, "hi"),
                         ["agy", "--dangerously-skip-permissions", "--resume", "s1", "--prompt-interactive=hi"])
        self.assertEqual(agy.args("s1", False), ["agy", "--resume", "s1"])
        fake = mock.Mock()
        fake.stdin = io.StringIO()
        fake.stdout = io.StringIO('{"ok":1}\n')
        with mock.patch.multiple(term, WIN=True, plat=plat, create=True), \
             mock.patch.object(term, "agent_env", return_value={"PATH": "x"}), \
             mock.patch.object(agents, "WIN", True), \
             mock.patch.object(agents, "get", return_value={"command": "agy", "proxy": ""}), \
             mock.patch.object(plat, "PipeProcess", return_value=fake):
            self.assertEqual(usage.shell(["agy", "usage", "--json"]), '{"ok":1}\n')

    def test_remote_win_atomic_read_save_and_keepalive(self):
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            line = json.dumps({
                "r": "relay.example.com:8443",
                "rk": remote.encode(b"\x11" * 32),
                "m": remote.encode(b"\x22" * 16),
                "t": remote.encode(b"\x33" * 32),
            })
            with mock.patch.object(remote, "WIN", True), \
                 mock.patch.object(osapi, "win_plain", return_value=True), \
                 mock.patch.object(osapi, "replace_retry", side_effect=os.replace) as rep, \
                 mock.patch.object(os, "fchmod", side_effect=AttributeError("no fchmod"), create=True), \
                 mock.patch.object(phone, "_private_dir") as priv, \
                 mock.patch.object(phone, "_check_private_dir", return_value=True) as chk:
                saved = remote.save(folder, {"do": "relay", "line": line, "on": True})
                self.assertTrue(saved["on"])
                self.assertEqual(saved["addr"], "relay.example.com:8443")
                self.assertGreaterEqual(priv.call_count, 2)
                rep.assert_called_once()
                got = remote.read(folder)
                self.assertEqual(got["addr"], "relay.example.com:8443")
                self.assertTrue(got["on"])
                chk.assert_called_once_with(folder, ("relay.json",))
                # ACL 无法确认时必须当没有配置（fail-closed）
                chk.return_value = False
                self.assertEqual(remote.read(folder), {})

    def test_appgate_win_verify_exact_and_msys_env(self):
        with mock.patch.object(appgate, "WIN", True), \
             mock.patch.object(phone, "_win_openssl", return_value=r"C:\Program Files\Git\usr\bin\openssl.exe"), \
             mock.patch.object(subprocess, "run") as run:
            for ok_err in (b"verify OK\n", b"Certificate request self-signature verify OK\r\n"):
                run.return_value = mock.Mock(returncode=0, stdout=b"OUT", stderr=ok_err)
                self.assertEqual(appgate._run("req", "-verify", verify=True), b"OUT")
                kw = run.call_args.kwargs
                self.assertEqual(kw["env"]["MSYS_NO_PATHCONV"], "1")
                self.assertEqual(kw["env"]["MSYS2_ARG_CONV_EXCL"], "*")
            # 不出声的版本：必须证明它会拒绝改坏的请求才算数
            csr = b"-----BEGIN CERTIFICATE REQUEST-----\nAAEC\n-----END CERTIFICATE REQUEST-----\n"
            quiet = mock.Mock(returncode=0, stdout=b"OUT", stderr=b"")
            run.side_effect = [quiet, mock.Mock(returncode=1, stdout=b"", stderr=b"failure")]
            self.assertEqual(appgate._run("req", "-verify", data=csr, verify=True), b"OUT")
            self.assertIn(b"AAED", run.call_args.kwargs["input"])
            run.side_effect = [quiet, quiet]
            with self.assertRaises(ValueError):
                appgate._run("req", "-verify", data=csr, verify=True)
            run.side_effect = None
            for bad_err in (b"", b"something verify OK\n", b"error OK\n", b"verify OK extra\n"):
                run.return_value = mock.Mock(returncode=0, stdout=b"OUT", stderr=bad_err)
                with self.assertRaises(ValueError, msg=bad_err):
                    appgate._run("req", "-verify", verify=True)
            run.return_value = mock.Mock(returncode=1, stdout=b"", stderr=b"verify OK\n")
            with self.assertRaises(ValueError):
                appgate._run("req", "-verify", verify=True)

    def test_phone_win_record_log_without_nofollow_fchmod(self):
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td)
            with mock.patch.object(phone, "WIN", True), \
                 mock.patch.object(phone, "DIR", pdir), \
                 mock.patch.object(phone, "_log_size", {}), \
                 mock.patch.object(osapi, "win_plain", return_value=True), \
                 mock.patch.object(os, "fchmod", side_effect=AttributeError("no fchmod"), create=True):
                phone.record("连上", "Pixel", "192.168.1.9")
                recs = phone.recent()
                self.assertEqual(len(recs), 1)
                self.assertEqual(recs[0]["device"], "Pixel")
                self.assertEqual(recs[0]["event"], "连上")

    def test_phone_win_protected_blocks_variants(self):
        with mock.patch.object(phone, "WIN", True), \
             mock.patch.object(phone, "DIR", Path(r"C:\app\phone")), \
             mock.patch.object(phone, "HERE", Path(r"C:\app")), \
             mock.patch.object(Path, "home", return_value=Path(r"C:\Users\Alice")):
            for blocked in (
                r"C:\app\phone\key.pem",
                r"c:/APP/Phone/KEY.PEM",
                r"C:\app\phone\ca.key",
                r"C:\app\phone\relay.json",
                r"C:\app\phone\sub\x",
                r"C:\app\phone",
                r"C:\app\phone\\",
                r"C:\app\agents.json",
                r"c:\APP\AGENTS.JSON",
                r"\\?\C:\app\phone\key.pem",
                r"\\.\C:\app\phone\key.pem",
                r"\??\C:\app\phone\key.pem",
                "//?/C:/app/phone/key.pem",
                r"C:\app\phone\key.pem::$DATA",
                r"C:\app\agents.json:stream",
                r"C:phone\key.pem",
                r"phone\key.pem",
                r"C:\app\PHONE~1\KEY~1.PEM",
                r"C:\app\AGENTS~1.JSO",
                r"C:\app\phone\..\phone\key.pem",
                r"C:\app\phone\key.pem.",
                r"C:\app\phone\key.pem ",
                r"\\localhost\C$\app\phone\key.pem",
                "",
                "C:\\Users\\Alice\\a\x00b",
            ):
                self.assertTrue(phone.protected(blocked), f"必须拦截：{blocked!r}")
            for allowed in (
                r"C:\Users\Alice\Desktop\readme.md",
                r"~\Desktop\readme.md",
                "~/Desktop/readme.md",
                r"D:\work\proj\main.py",
                "/",
            ):
                self.assertFalse(phone.protected(allowed), f"不应误拦：{allowed!r}")

    def test_drain_post_with_phone_body(self):
        h = object.__new__(server.Handler)
        h.headers = {"Content-Length": "4"}
        h.connection = mock.Mock()
        h._may_keep = True
        h.rfile = phone._Body(io.BytesIO(b"abcd"), 4)
        h._drain_post()
        self.assertEqual(h.rfile.left, 0)
        self.assertFalse(h._may_keep)

        h._may_keep = True
        h.rfile = phone._Body(io.BytesIO(b""), 0)
        h._drain_post()
        self.assertTrue(h._may_keep)

    def test_prefs_and_unread_win(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            with mock.patch.multiple(prefs, WIN=True, FILE=root / "prefs.json"), \
                 mock.patch.multiple(unread, WIN=True, FILE=root / "unread.json"), \
                 mock.patch.object(os, "chmod", side_effect=TypeError("fd")), \
                 mock.patch.object(osapi, "replace_retry", side_effect=os.replace) as rep:
                res = prefs.update({"newDir": r"C:\Users\Alice\work", "auto": "1"})
                self.assertEqual(res["set"]["newDir"], r"C:\Users\Alice\work")
                self.assertEqual(prefs.update({"newDir": "d:/proj/app"})["set"]["newDir"], "d:/proj/app")
                self.assertEqual(prefs.update({"newDir": r"~\work"})["set"]["newDir"], r"~\work")
                for bad in ("C:rel", r"\\?\C:\work", r"C:\work:ads", "/unix/path", "rel/path", r"~\D:\x"):
                    with self.assertRaises(prefs.Problem, msg=bad):
                        prefs.update({"newDir": bad})
                unread.reset()
                sid = "11111111-1111-1111-1111-111111111111"
                unread.observe({sid: {"status": "busy", "web": True, "source": "web"}})
                unread.observe({sid: {"status": "idle", "web": True, "source": "web"}})
                self.assertEqual(unread.counts().get(sid), 1)
                unread.seen([sid])
                self.assertEqual(unread.counts(), {})
                self.assertGreaterEqual(rep.call_count, 5)
                unread.reset()

    def test_probe_run_win_returns_tuple(self):
        with mock.patch.object(server, "WIN", True), \
             mock.patch.object(agy, "running", return_value={"a": {"pid": 1}}) as ar, \
             mock.patch.object(codex, "running", return_value={"c": {"pid": 2}}) as cr:
            self.assertEqual(server._probe_run(agy.running), ({"a": {"pid": 1}}, True))
            ar.assert_called_once_with(cached=True)
            self.assertEqual(server._probe_run(codex.running), ({"c": {"pid": 2}}, True))
            cr.assert_called_once_with(cached=True)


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

    def test_real_phone_cert(self):
        with tempfile.TemporaryDirectory() as td, mock.patch.object(phone, "DIR", Path(td) / "证书 test"), \
             mock.patch.dict(os.environ, PSModulePath=str(Path(td) / "ps7")):
            phone.DIR.mkdir(mode=0o700)
            phone._data_file().write_bytes(b"{}")
            ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
            env["TEST_PHONE_DIR"] = str(phone.DIR.resolve())
            def run(script):
                return subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", script],
                                      cwd=phone.DIR, env=env, check=True, timeout=10, capture_output=True,
                                      **osapi.nowindow_kw()).stdout.strip()
            # 只在临时目录模拟提升后的组所有权，记录机器实际采用的默认值。
            owner = run("""
$ErrorActionPreference='Stop'
$id=[Security.Principal.WindowsIdentity]::GetCurrent()
$dir=[IO.DirectoryInfo]::new($env:TEST_PHONE_DIR)
$acl=$dir.GetAccessControl()
$admins=[Security.Principal.SecurityIdentifier]::new('S-1-5-32-544')
if ($acl.GetOwner([Security.Principal.SecurityIdentifier]).Equals($admins)) { 'admins' }
elseif ([Security.Principal.WindowsPrincipal]::new($id).IsInRole($admins)) {
    $acl.SetOwner($admins)
    $dir.SetAccessControl($acl)
    'forced'
} else { 'user' }
""")
            print("手机目录所有者", owner.decode("ascii"))
            paths = phone.ensure_cert(["192.168.1.3"], "")
            phone._build_ssl_context(*paths[:2])
            self.assertEqual(phone._read_cert_sans(paths[0]), paths[2])
            self.assertEqual(run("""
$ErrorActionPreference='Stop'
$sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
foreach ($name in '.', 'key.pem', 'cert.pem', 'phone.json') {
    $acl=Get-Acl -LiteralPath ([IO.Path]::Combine($env:TEST_PHONE_DIR,$name))
    $rules=$acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
    if (!$acl.AreAccessRulesProtected -or $rules.Count -ne 1 -or
        $rules[0].IdentityReference.Value -ne $sid.Value -or $rules[0].AccessControlType -ne 'Allow' -or
        $rules[0].FileSystemRights -ne 'FullControl') { exit 1 }
}
'ok'
"""), b"ok")
            self.assertIsInstance(osapi.adapter_ips(), list)

    def test_real_drives(self):
        drvs = osapi.drives()
        self.assertTrue(len(drvs) >= 1)
        sys_drv = (os.environ.get("SystemDrive") or "C:").upper() + "\\"
        self.assertIn(sys_drv, [d.upper() for d in drvs])

    def test_real_holders_tempfile(self):
        with tempfile.TemporaryDirectory() as td:
            path = str(Path(td) / "locktest.txt")
            code = "import sys,time; f=open(sys.argv[1],'w+b'); print('ready',flush=True); time.sleep(30)"
            with subprocess.Popen([sys.executable, "-I", "-X", "utf8", "-c", code, path],
                                  stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as child:
                try:
                    self.assertEqual(child.stdout.readline().strip(), b"ready")
                    self.assertIn(child.pid, osapi.holders([path], strict=True)[path])
                finally:
                    child.kill()
                    child.wait(timeout=5)
            self.assertNotIn(child.pid, osapi.holders([path], strict=True)[path])

    def test_independent_bindings(self):
        k = osapi._load_dlls()["k32"]
        self.assertIsNot(k, plat.kernel)
        self.assertIsNot(k.Process32FirstW, plat.kernel.Process32FirstW)
        self.assertIs(k.Process32FirstW.argtypes[1]._type_, osapi._PROCESSENTRY32W)
        self.assertIs(plat.kernel.Process32FirstW.argtypes[1]._type_, plat.Entry)

    def test_junction(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve() / "root"
            root.mkdir()
            outside = root.parent / "outside"
            outside.mkdir()
            (outside / "index.html").write_bytes(b"secret")
            subprocess.run([os.environ["COMSPEC"], "/d", "/c", "mklink", "/J", "link", str(outside)],
                           cwd=root, check=True, timeout=5, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                self.assertFalse(osapi.win_plain(root / "link"))
                with self.assertRaises(disk.Problem):
                    look.web_file(str(root), "link/")
                with self.assertRaises(gitview.Problem):
                    gitview._validate_rel_path(str(root), "link/index.html")
                with self.assertRaises(rules.Problem):
                    rules.read(root / "link" / "index.html")
            finally:
                (root / "link").rmdir()

    def test_real_trash_tempfile(self):
        with tempfile.TemporaryDirectory() as td:
            p = str(Path(td) / "trash_me.txt")
            Path(p).write_text("trash test", encoding="utf-8")
            self.assertTrue(os.path.exists(p))
            osapi.trash([p])
            self.assertFalse(os.path.exists(p))
            self.assertFalse(list(Path(td).glob(".ccdesk-save-*")))
            folder = Path(td) / "中文 文件夹"
            folder.mkdir()
            (folder / "x").write_bytes(b"test")
            osapi.trash(folder)
            self.assertFalse(folder.exists())
        with self.assertRaises(OSError):
            osapi.trash([r"\\nonexistent-server\share\file.txt"])

    def test_real_server_smoke(self):
        # 步骤超时来不及进 finally 时，也让 Actions 能拿到现场日志。
        with tempfile.TemporaryDirectory(dir=os.environ.get("CCDESK_TEST_LOGS")) as td:
            home = Path(td).resolve()
            td = str(home)
            app = home / "中文 install"
            app.mkdir()
            for src in [*ROOT.glob("*.py"), ROOT / "start.cmd", ROOT / "start.ps1"]:
                shutil.copyfile(src, app / src.name)
            marker = os.urandom(16).hex()
            (app / "index.html").write_bytes((ROOT / "index.html").read_bytes() + marker.encode())
            # 空 HOME 也会刷新模型。预填时间，测试无需启动任何 Agent。
            (app / "usage.json").write_text(json.dumps({"models_at": time.time()}), encoding="utf-8")
            env = dict(os.environ, CCDESK_NO_BROWSER="1", CS_RULES_HOME=td, DSH_HOME=str(home / ".dsh"),
                       USERPROFILE=td, HOME=td, LOCALAPPDATA=td, APPDATA=td, CS_SPEND_DB=str(home / "spend.db"),
                       CS_LIB_DB=str(home / "lib.db"))
            env.pop("CCDESK_DSH_RUN", None)
            request = build_opener(ProxyHandler({})).open
            def launch():
                p = plat.PipeProcess([env["COMSPEC"], "/d", "/c", "start.cmd"], env.copy(), app, binary=True, keep_job=True)
                jobs.append(p)
                p.stdin.close()
                return p.wait(timeout=35)

            jobs = []
            try:
                with socket.socket() as occupied:
                    occupied.bind(("127.0.0.1", 0))
                    port = occupied.getsockname()[1]
                    self.assertNotEqual(port, 47821)
                    env["CS_PORT"] = str(port)
                    occupied.listen()
                    self.assertNotEqual(launch(), 0)
                    self.assertFalse((app / "server.log").exists())
                    with socket.socket() as free:
                        free.bind(("127.0.0.1", 0))
                        port = free.getsockname()[1]
                        self.assertNotEqual(port, 47821)
                        env["CS_PORT"] = str(port)
                base = f"http://127.0.0.1:{port}"
                self.assertEqual(launch(), 0)
                with request(base + "/ping", timeout=3) as r:
                    self.assertEqual(r.read(), b"claude-sessions")
                with socket.socket() as second:
                    second.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    with self.assertRaises(OSError):
                        second.bind(("127.0.0.1", port))
                with request(base + "/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                self.assertTrue(html.endswith(marker))
                token = re.search(r'TOKEN="([^"]+)"', html).group(1)
                headers = {"X-Token": token, "Content-Type": "application/json"}
                self.assertEqual(launch(), 0)
                with request(Request(base + "/api/list", headers=headers), timeout=15) as r:
                    data = json.load(r)
                self.assertEqual(data["os"], "win")
                self.assertEqual(data["rows"], [])
                from urllib.error import HTTPError
                for h, status in (({}, 403), (headers, 404)):
                    with self.assertRaises(HTTPError) as err:
                        request(Request(base + "/api/missing", data=b"x"*65536, headers=h), timeout=5)
                    with err.exception as r:
                        self.assertEqual(r.code, status)
                        self.assertIn("error", json.load(r))
                with request(Request(base + "/api/quit", data=b"{}", headers=headers), timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    self.assertEqual(json.load(r)["message"], "已停止")
                for _ in range(100):
                    info = plat.Accounting()
                    self.assertTrue(plat.kernel.QueryInformationJobObject(
                        jobs[1].job.handle, 1, ctypes.byref(info), ctypes.sizeof(info), None))
                    if info.active == 0:
                        break
                    time.sleep(.05)
                self.assertEqual(info.active, 0)
            finally:
                for p in jobs:
                    p.kill()
                for p in jobs:
                    p.wait(timeout=5)
                    for f in (p.stdout, p.stderr):
                        f.close()
                for name in ("server.log", "server.err.log"):
                    log = app / name
                    if log.exists():
                        print(log.read_text(encoding="utf-8", errors="replace")[-2000:])
                        if os.environ.get("CCDESK_TEST_LOGS"):
                            shutil.copyfile(log, Path(os.environ["CCDESK_TEST_LOGS"]) / name)

    def test_real_appgate_end_to_end_mtls(self):
        # CI 上找不到 openssl 时必须失败而不是跳过
        exe = phone._win_openssl()
        self.assertTrue(Path(exe).is_file(), f"openssl 不可用：{exe}")
        env = dict(os.environ, MSYS_NO_PATHCONV="1", MSYS2_ARG_CONV_EXCL="*")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            pdir = root / "中文 app 入口"
            pdir.mkdir(mode=0o700)
            client_dir = root / "phone client"
            client_dir.mkdir()
            rogue_dir = root / "rogue ca"
            rogue_dir.mkdir()
            # 1. 生成手机端 EC 密钥和 CSR
            dev_key = client_dir / "dev.key"
            dev_csr = client_dir / "dev.csr"
            subprocess.run([exe, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", dev_key.name],
                           cwd=client_dir, env=env, check=True, capture_output=True, timeout=10, **osapi.nowindow_kw())
            subprocess.run([exe, "req", "-new", "-key", dev_key.name, "-subj", "/CN=Phone", "-out", dev_csr.name],
                           cwd=client_dir, env=env, check=True, capture_output=True, timeout=10, **osapi.nowindow_kw())
            csr_pem = dev_csr.read_text(encoding="utf-8")
            # 2. 生成另一个独立 CA 签发的客户端证书
            subprocess.run([exe, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", "ca.key"],
                           cwd=rogue_dir, env=env, check=True, capture_output=True, timeout=10, **osapi.nowindow_kw())
            subprocess.run([exe, "req", "-new", "-x509", "-sha256", "-days", "10", "-key", "ca.key",
                            "-subj", "/CN=Rogue CA", "-out", "ca.crt"],
                           cwd=rogue_dir, env=env, check=True, capture_output=True, timeout=10, **osapi.nowindow_kw())
            subprocess.run([exe, "x509", "-req", "-in", str(dev_csr), "-CA", "ca.crt", "-CAkey", "ca.key",
                            "-CAcreateserial", "-days", "10", "-out", "rogue.crt"],
                           cwd=rogue_dir, env=env, check=True, capture_output=True, timeout=10, **osapi.nowindow_kw())
            rogue_crt = rogue_dir / "rogue.crt"

            gate = None
            with mock.patch.object(phone, "DIR", pdir), \
                 mock.patch.object(phone, "_data_cache", {"path": "", "sig": None, "data": None}), \
                 mock.patch.object(phone, "_online", {}), \
                 mock.patch.object(phone, "_visits", {}), \
                 mock.patch.object(phone, "_log_size", {}):
                phone._private_dir(pdir)
                # 3. 校验 CSR + 生成 CA/App 证书 + 签发手机证书
                pin = appgate.csr_pin(csr_pem)
                self.assertTrue(len(pin) > 20)
                with self.assertRaises(ValueError):  # 改坏一位签名必须拒绝
                    appgate.csr_pin(appgate._tampered(csr_pem.encode()).decode())
                appgate.identity(pdir)
                dev_cert_pem = appgate.issue(pdir, csr_pem)
                dev_crt = client_dir / "dev.crt"
                dev_crt.write_text(dev_cert_pem, encoding="utf-8", newline="\n")
                cert_hash = hashlib.sha256(ssl.PEM_cert_to_DER_cert(dev_cert_pem)).hexdigest()
                did, secret = "dev1", "s" * 32
                now = int(time.time())
                phone._write({"on": True, "devices": [{
                    "id": did, "name": "TestPhone", "level": "full", "added": now, "seen": now,
                    "source": "局域网", "ip": "127.0.0.1", "cert": cert_hash,
                    "hash": hashlib.sha256(secret.encode()).hexdigest(),
                }]})
                gate = appgate.start(server.Handler, 0)
                try:
                    port = gate.server_address[1]
                    # 端口独占校验
                    with socket.socket() as probe:
                        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                        with self.assertRaises(OSError):
                            probe.bind(("127.0.0.1", port))

                    def req_once(certfile=None, keyfile=None, count=1):
                        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                        ctx.check_hostname = False
                        ctx.verify_mode = ssl.CERT_NONE
                        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
                        if certfile:
                            ctx.load_cert_chain(str(certfile), str(keyfile))
                        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
                            with ctx.wrap_socket(raw) as tls:
                                self.assertEqual(tls.version(), "TLSv1.3")
                                resps = []
                                for _ in range(count):
                                    tls.sendall(
                                        f"GET /api/app/relay HTTP/1.1\r\n"
                                        f"Host: 127.0.0.1:{port}\r\n"
                                        f"Cookie: {phone.COOKIE_NAME}={did}.{secret}\r\n"
                                        f"Connection: keep-alive\r\n\r\n".encode("ascii")
                                    )
                                    tls.settimeout(5)
                                    # 响应头和正文可能分两次到达，按长度读完整，免得算到下一次头上
                                    got = b""
                                    while True:
                                        head, sep, rest = got.partition(b"\r\n\r\n")
                                        size = re.search(rb"(?i)content-length: (\d+)", head)
                                        if sep and len(rest) >= (int(size[1]) if size else 0):
                                            break
                                        chunk = tls.recv(4096)
                                        if not chunk:
                                            break
                                        got += chunk
                                    resps.append(got)
                                return resps

                    # 4. 合法证书 TLS1.3 双向握手成功 + keep-alive 连续两次请求成功
                    resps = req_once(dev_crt, dev_key, count=2)
                    self.assertTrue(resps[0].startswith(b"HTTP/1.1 200 "), resps[0][:80])
                    self.assertTrue(resps[1].startswith(b"HTTP/1.1 200 "), resps[1][:80])

                    # 5. 没证书连不上
                    with self.assertRaises((ssl.SSLError, OSError)):
                        res = req_once(None, None)
                        if not res[0]:
                            raise OSError("closed")

                    # 6. 别的 CA 签的证书连不上
                    with self.assertRaises((ssl.SSLError, OSError)):
                        res = req_once(rogue_crt, dev_key)
                        if not res[0]:
                            raise OSError("closed")

                    # 7. 已取消的证书连不上（返回 403）
                    phone._write({"on": True, "devices": []})
                    gate.disconnect_device(did)
                    res_revoked = req_once(dev_crt, dev_key)
                    self.assertTrue(res_revoked[0].startswith(b"HTTP/1.1 403 "), res_revoked[0][:80])
                finally:
                    if gate is not None:
                        gate.disconnect_all()
                        gate.shutdown()
                        gate.server_close()

    def test_real_remote_relay_save_read_and_acl(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            priv_dir = root / "中文 relay"
            priv_dir.mkdir(mode=0o700)
            open_dir = root / "unprotected"
            open_dir.mkdir()
            line = json.dumps({
                "r": "relay.example.com:8443",
                "rk": remote.encode(b"\x11" * 32),
                "m": remote.encode(b"\x22" * 16),
                "t": remote.encode(b"\x33" * 32),
            })
            saved = remote.save(priv_dir, {"do": "relay", "line": line, "on": True})
            got = remote.read(priv_dir)
            self.assertEqual(got, saved)
            # 未做 ACL 保护的目录必须拒绝读回
            (open_dir / "relay.json").write_text(json.dumps(saved), encoding="utf-8")
            self.assertEqual(remote.read(open_dir), {})

    def test_real_phone_protected_windows_forms(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            app = root / "my app dir"
            pdir = app / "phone"
            pdir.mkdir(parents=True)
            key = pdir / "key.pem"
            key.write_text("SECRET", encoding="utf-8")
            ag = app / "agents.json"
            ag.write_text("{}", encoding="utf-8")
            normal = root / "normal.txt"
            normal.write_text("ok", encoding="utf-8")
            hard = root / "hardlink.pem"
            os.link(key, hard)
            junc = root / "junc_phone"
            subprocess.run([os.environ["COMSPEC"], "/d", "/c", "mklink", "/J", str(junc), str(pdir)],
                           check=True, timeout=5, capture_output=True, **osapi.nowindow_kw())
            try:
                with mock.patch.object(phone, "DIR", pdir), mock.patch.object(phone, "HERE", app):
                    cases = [
                        str(key),
                        str(key).upper(),
                        str(key).replace("\\", "/").lower(),
                        str(ag),
                        str(ag).upper(),
                        "\\\\?\\" + str(key),
                        str(key) + "::$DATA",
                        str(hard),
                        str(junc / "key.pem"),
                        f"\\\\localhost\\{str(key)[0]}$\\{str(key)[3:]}",
                    ]
                    # 若卷启用了 8.3 短名，一并测试真实短名路径
                    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                    k32.GetShortPathNameW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
                    k32.GetShortPathNameW.restype = ctypes.c_uint32
                    buf = ctypes.create_unicode_buffer(1024)
                    if k32.GetShortPathNameW(str(key), buf, len(buf)):
                        cases.append(buf.value)
                    for p in cases:
                        self.assertTrue(phone.protected(p), f"真 Windows 下必须拦截：{p!r}")
                    self.assertFalse(phone.protected(str(normal)))
            finally:
                if junc.exists():
                    junc.rmdir()


if __name__ == "__main__":
    unittest.main()
