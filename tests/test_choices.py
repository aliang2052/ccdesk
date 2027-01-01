"""输入框里的模型和推理等级：清单解析、按工具拼参数、忙时先记下。"""
import json, os, sys, tempfile, unittest, uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agy, choices, codex, dshcli, server, skills, term, usage

AGY = "Fetching available models...\ngemini-4-neon-high\tGemini Neon (High)\ngemini-4-neon-low\tGemini Neon (Low)\ngemini-pro-orchestrator-neon\tOrchestrator (Neon)\nclaude-opus-5-5-low\tClaude Opus 5.5 (Low)\nclaude-opus-5-5-medium\tClaude Opus 5.5 (Medium)\n"
CLAUDE = [{"id": "default", "name": "Default", "real": "claude-opus-5-6", "efforts": ["low", "medium", "high"], "effort": ""},
          {"id": "opus", "name": "Opus", "real": "claude-opus-5-6", "efforts": ["low", "medium", "high"], "effort": ""},
          {"id": "haiku", "name": "Haiku", "real": "claude-haiku-5-5", "efforts": [], "effort": ""}]
CODEX = [{"id": "gpt-6-sol", "name": "GPT-6-Sol", "real": "gpt-6-sol", "efforts": ["low", "high", "ultra"], "effort": "low", "hide": False},
         {"id": "gpt-6-luna", "name": "GPT-6-Luna", "real": "gpt-6-luna", "efforts": ["low", "high"], "effort": "low", "hide": False}]


class TestChoices(unittest.TestCase):
    def setUp(self):
        self.sid, self.dir = str(uuid.uuid4()), tempfile.mkdtemp()
        rows = {"claude": CLAUDE, "codex": CODEX, "agy": choices.agy_rows(AGY)}
        self.rec = {"claude": ("claude-opus-5-6", "medium"), "codex": ("gpt-6-sol", "high"), "agy": ("gemini-4-neon", "high")}
        self.kind = "claude"
        self.t = None
        for p in (mock.patch.object(choices, "models", lambda k, wait=False: rows.get(k, [])),
                  mock.patch.object(choices, "newer_codex", return_value=[]),
                  mock.patch.object(codex, "wake_daemon", return_value=""),
                  mock.patch.object(codex, "daemon", return_value=""),
                  mock.patch.object(server, "recorded", lambda sid, kind: self.rec[kind]),
                  mock.patch.object(server, "kind_of", lambda sid: self.kind),
                  mock.patch.object(usage, "models", return_value=[["opus", "claude-opus-5-6"], ["haiku", "claude-haiku-5-5"]]),
                  mock.patch.object(term, "of", lambda sid: self.t)):
            p.start()
            self.addCleanup(p.stop)
        for box in (server.wanted, server.wanted_effort, server.swapped, server.swapped_effort):
            box.clear()
            self.addCleanup(box.clear)

    def live(self, status, **more):
        self.t = mock.Mock(sid=self.sid, kind=self.kind, known=True, opening=False, skip=False, cwd=self.dir, info=lambda: {"status": status}, **more)
        return self.t

    def test_agy_list_groups_levels(self):
        rows = {m["id"]: m for m in choices.agy_rows(AGY)}
        self.assertEqual(list(rows), ["gemini-4-neon", "gemini-pro-orchestrator-neon", "claude-opus-5-5"])
        self.assertEqual((rows["gemini-4-neon"]["name"], rows["gemini-4-neon"]["efforts"]), ("Gemini Neon", ["low", "high"]))
        self.assertEqual((rows["gemini-pro-orchestrator-neon"]["name"], rows["gemini-pro-orchestrator-neon"]["efforts"]), ("Orchestrator (Neon)", []))
        self.assertEqual(server.agy_model("gemini-4-neon", "low"), "gemini-4-neon-low")
        self.assertEqual(server.agy_model("gemini-4-neon", ""), "gemini-4-neon-high")
        self.assertEqual(server.agy_model("claude-opus-5-5", ""), "claude-opus-5-5-medium")
        self.assertEqual(server.agy_model("gemini-pro-orchestrator-neon", "high"), "gemini-pro-orchestrator-neon")

    def test_levels_follow_tool(self):
        with self.assertRaises(server.Fail):
            server.check_choice("claude", "haiku", "high")
        with self.assertRaises(server.Fail):
            server.check_choice("codex", "gpt-6-luna", "ultra")
        with self.assertRaises(server.Fail):
            server.check_choice("codex", "没有这个")
        with self.assertRaises(server.Fail):
            server.check_choice("claude", "", 'high" x')
        server.check_choice("codex", "gpt-6-sol", "ultra")
        self.assertEqual(choices.levels("codex", "gpt-新的"), ["low", "high"])  # 认不出的只给都支持的

    def test_busy_only_remembers(self):
        t = self.live("busy")
        self.assertEqual(server.set_model(self.sid, "", "high"), "这一轮不受影响，做完后下一句起生效")
        self.assertFalse(server.pending(t))
        t.stop.assert_not_called()
        t.info = lambda: {"status": "shell"}  # 后台命令还在跑，也不重开
        self.assertFalse(server.pending(t))
        t.info = lambda: {"status": "idle"}
        self.assertTrue(server.pending(t))
        self.assertEqual(server.take_choice(self.sid, "claude"), ("", "high"))
        self.assertEqual(server.now_using(self.sid, "claude", "claude-opus-5-6", "medium"), ("claude-opus-5-6", "high"))
        self.assertEqual(server.now_using(self.sid, "claude", "claude-opus-5-6", "low"), ("claude-opus-5-6", "low"))

    def test_model_change_keeps_or_drops_effort(self):
        self.kind = "codex"
        server.set_model(self.sid, "", "ultra")
        server.set_model(self.sid, "gpt-6-luna")
        self.assertEqual((server.wanted[self.sid], self.sid in server.wanted_effort), ("gpt-6-luna", False))
        self.assertEqual(server.take_choice(self.sid, "codex"), ("gpt-6-luna", "high"))
        server.set_model(self.sid, "", "low")
        self.assertEqual(server.set_model(self.sid, "", ""), "不换了，继续用现在的")
        self.assertNotIn(self.sid, server.wanted_effort)

    def test_resume_keeps_recorded(self):
        self.assertEqual(server.take_choice(self.sid, "codex"), ("gpt-6-sol", "high"))
        self.assertEqual(server.take_choice(self.sid, "claude"), ("", "medium"))
        self.assertEqual(server.agy_model(*server.take_choice(self.sid, "agy")), "gemini-4-neon-high")

    def test_args(self):
        self.assertEqual(codex.args("x", True, "hi", (), "gpt-6-sol", "high"), ["codex", "resume", "x", "--dangerously-bypass-approvals-and-sandbox", "-m", "gpt-6-sol", "-c", 'model_reasoning_effort="high"', "--", "hi"])
        self.assertEqual(agy.args("x", False, "hi", "gemini-4-neon-low"), ["agy", "--model", "gemini-4-neon-low", "--resume", "x", "--prompt-interactive=hi"])
        self.assertEqual(server.model_args("opus", "max"), ["--model", "opus", "--effort", "max"])
        self.assertEqual(server.web_args("codex", ["codex", "--", "-c"]), ["codex", "--", "-c"])  # 单为它加 -c 会脱离后台服务
        self.assertEqual(server.web_args("codex", ["codex", "-c", "x", "--", "hi"]), ["codex", "-c", "x", "-c", "check_for_update_on_startup=false", "--", "hi"])
        with mock.patch.object(codex, "wake_daemon", return_value="/x/codex"):
            self.assertEqual(codex.keep_daemon(["codex", "-c", "x", "--", "hi"]), ["codex", "-c", "x", "--remote", "unix://", "--", "hi"])
            self.assertEqual(codex.keep_daemon(["codex", "-m", "x", "--", "-c"]), ["codex", "-m", "x", "--", "-c"])
        with mock.patch.object(codex, "wake_daemon", return_value=""):
            self.assertEqual(codex.keep_daemon(["codex", "-c", "x"]), ["codex", "-c", "x"])
        self.assertEqual(dshcli.parse_args(["--model", "m", "--effort", "high", "--", "a", "b"]), ("", "m", False, "a b", "high"))

    def test_say_restarts_when_idle_types_when_busy(self):
        self.kind = "codex"
        t = self.live("busy")
        server.set_model(self.sid, "gpt-6-luna", "low")
        with mock.patch.object(server, "web_start") as start, mock.patch.object(codex, "exists", return_value=(0, self.dir)):
            server.say(self.sid, "排队的话", False)
            t.say.assert_called_once()
            start.assert_not_called()
            t.info = lambda: {"status": "idle"}
            server.say(self.sid, "下一句", False)
            t.stop.assert_called_once()
            args = start.call_args[0][2]
            self.assertIn("gpt-6-luna", args)
            self.assertIn('model_reasoning_effort="low"', args)
            self.assertEqual(args[-2:], ["--", "下一句"])
            self.assertFalse(server.wanted or server.wanted_effort)
            # 命令不能写在启动参数里，要等就绪后打进去
            self.t = None
            with mock.patch.object(codex, "running", return_value={}):
                server.say(self.sid, "/compact", False)
            self.assertNotIn("/compact", start.call_args[0][2])
            start.return_value.later.assert_called_once_with("/compact", [])

    def test_codex_daemon_changes_in_place(self):
        """后台服务在管的对话：直接改，不重开；之后显示新的，记录跟上后以记录为准。"""
        self.kind = "codex"
        t = self.live("busy")
        with mock.patch.object(codex, "set_live", return_value=True) as live:
            self.assertEqual(server.set_model(self.sid, "gpt-6-luna", "low"), "这一轮不受影响，做完后下一句起生效")
            live.assert_called_once_with(self.sid, "gpt-6-luna", "low")
        self.assertFalse(server.wanted or server.wanted_effort)
        self.assertEqual(server.now_using(self.sid, "codex", "gpt-6-sol", "high"), ("gpt-6-luna", "low"))
        t.info = lambda: {"status": "idle"}
        self.assertFalse(server.pending(t))
        self.assertEqual(server.now_using(self.sid, "codex", "gpt-6-luna", "low"), ("gpt-6-luna", "low"))
        self.assertFalse(server.swapped or server.swapped_effort)

    @unittest.skipIf(sys.platform == "win32", "Windows 没有这个后台服务")
    def test_ask_daemon_talks_websocket(self):
        import base64, socket, threading
        root = Path(tempfile.mkdtemp(dir="/tmp"))
        (root / "app-server-control").mkdir()
        door = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        door.bind(str(root / "app-server-control/app-server-control.sock"))
        door.listen(2)
        seen = []

        def serve(reply):
            c, _ = door.accept()
            with c, c.makefile("rb") as f:
                while f.readline() not in (b"\r\n", b""):
                    pass
                c.sendall(b"HTTP/1.1 101 Switching Protocols\r\n\r\n")

                def push(d):
                    b = json.dumps(d).encode()
                    c.sendall(b"\x81" + (bytes([len(b)]) if len(b) < 126 else b"\x7e" + len(b).to_bytes(2, "big")) + b)
                for _ in range(3):
                    n = f.read(2)[1] & 127
                    n = int.from_bytes(f.read(2), "big") if n == 126 else n
                    m = f.read(4)
                    d = json.loads(bytes(x ^ m[i % 4] for i, x in enumerate(f.read(n))))
                    seen.append(d)
                    if d.get("id") == 0:
                        push({"id": 0, "result": {"x": "长" * 90}})
                push({"method": "别的通知", "params": {}})
                push(reply)
        try:
            with mock.patch.object(codex, "ROOT", root), mock.patch.object(codex, "daemon", return_value="x"):
                for reply, ok in (({"id": 1, "result": {}}, True), ({"id": 1, "error": {"message": "thread not found"}}, False)):
                    th = threading.Thread(target=serve, args=(reply,))
                    th.start()
                    self.assertIs(codex.set_live(self.sid, "", "high"), ok)
                    th.join(5)
            self.assertEqual(seen[2]["params"], {"threadId": self.sid, "effort": "high"})
        finally:
            door.close()

    def test_skills_of_codex_and_agy(self):
        home = Path(self.dir)
        for p in (".codex/skills/画图", ".agents/skills/共用", ".gemini/config/plugins/包/skills/采集"):
            (home / p).mkdir(parents=True)
            (home / p / "SKILL.md").write_text("---\ndescription: 说明\n---\n", encoding="utf-8")
        with mock.patch.object(skills, "HOME", home):
            cx = {s["sign"] + s["name"] for s in skills.others("", "codex")}
            ag = {s["sign"] + s["name"] for s in skills.others("", "agy")}
        self.assertTrue({"$画图", "$共用", "/compact"} <= cx)
        self.assertTrue({"/共用", "/包:采集", "/compact"} <= ag)
        self.assertNotIn("/画图", ag)


if __name__ == "__main__":
    unittest.main()
