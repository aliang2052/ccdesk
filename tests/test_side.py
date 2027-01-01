"""各家的侧聊启动参数、开场说明，以及 Codex 排队的话怎么撤回。不启动任何真实工具。"""
import sys, unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agy, codex, dsh, pi, server, side

SID = "11111111-1111-4111-8111-111111111111"
NEW = "22222222-2222-4222-8222-222222222222"
ASIDE = {"parent": SID, "at": None, "title": ""}


class ReadOnly(unittest.TestCase):
    def test_never_skips_confirmation(self):
        self.assertIn("read-only", codex.args(SID, True, "问", look=True))
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", codex.args(SID, True, "问", look=True))
        self.assertNotIn("--dangerously-skip-permissions", agy.args(None, True, "问", look="/a/b/c.md"))
        self.assertIn("/a/b", agy.args(None, True, "问", look="/a/b/c.md"))
        d = dsh.args(None, True, "问", new=True, look=True)
        self.assertIn("--read-only", d)
        self.assertNotIn("--skip", d)
        self.assertNotIn("--approve", pi.args(SID, True, "问", look=True))
        self.assertIn("--dangerously-bypass-approvals-and-sandbox", codex.args(SID, True, "问"))  # 平时不受影响

    def test_note_hidden(self):
        for rec in ("", "/a/记录.md"):
            self.assertEqual(side.clean(side.note(rec) + "问题\n第二行"), "问题\n第二行")
        self.assertEqual(side.clean("普通的话"), "普通的话")


class Begin(unittest.TestCase):
    def run_side(self, kind):
        p = mock.patch.multiple
        with p(server, chat_meta=mock.Mock(return_value={"cwd": "/tmp"}), recorded=mock.Mock(return_value=("", "")), now_using=mock.Mock(return_value=("", "")),
               export_chat=mock.Mock(return_value={"name": "记录.md", "text": "x"}), _save_branch_file=mock.Mock(return_value={"path": "/r/记录.md"}), begin_other=mock.DEFAULT) as m, \
             p(side, begin=mock.DEFAULT, moved=mock.DEFAULT, drop=mock.DEFAULT) as s, \
             mock.patch.object(codex, "last_done_turn", return_value="t9"), mock.patch.object(server.branch, "codex_app_server_fork", return_value=NEW) as fork:
            return server.side_begin(NEW[:-1] + "3", ASIDE, kind, "问", True, []), m["begin_other"].call_args, s, fork

    def test_codex_uses_official_fork(self):
        sid, call, s, fork = self.run_side("codex")
        fork.assert_called_once_with(SID, "t9")
        self.assertEqual((sid, call[0][0], call[0][8]), (NEW, NEW, True))
        s["moved"].assert_called_once()

    def test_others_carry_record(self):
        for kind in ("agy", "dsh", "pi"):
            sid, call, _, fork = self.run_side(kind)
            fork.assert_not_called()
            self.assertIn("/r/记录.md", call[0][4])
            self.assertEqual((call[0][8], call[1]["record"]), (False, "/r/记录.md"))


class Queue(unittest.TestCase):
    def daemon(self, rows):
        def ask(method, params, limit=5):
            self.calls.append((method, params))
            if method.endswith("list"):
                return {"data": rows[1:], "nextCursor": None} if params.get("cursor") else {"data": rows[:1], "nextCursor": "c"}
            return {"deleted": True}
        self.calls = []
        return mock.patch.object(codex, "ask_daemon", ask)

    def test_drop_exact_one(self):
        t = lambda i, x, *pics: {"id": i, "input": [*({"type": "localImage", "path": p} for p in pics), {"type": "text", "text": x}]}
        with self.daemon([t("a", "好"), t("b", "好"), t("c", "好", "/p.png")]):
            self.assertTrue(codex.queue_drop(SID, "好"))
            self.assertEqual(self.calls[-1][1]["queuedSubmissionId"], "b")
            self.assertTrue(codex.queue_drop(SID, "好", ["/p.png"]))
            self.assertEqual(self.calls[-1][1]["queuedSubmissionId"], "c")
            self.assertFalse(codex.queue_drop(SID, "没有这句"))
            self.assertTrue(self.calls[-1][0].endswith("list"))

    def say(self, status, now=False, ok=True):
        t = mock.Mock(sid=SID, kind="codex", opening=False)
        t.info.return_value = {"status": status}
        with mock.patch.object(codex, "shared_status", return_value=None), mock.patch.object(server.term, "of", return_value=t), mock.patch.object(server, "pending", return_value=False), \
             mock.patch.object(codex, "queue_add", return_value=ok) as add, mock.patch.object(server, "drop_lost"), mock.patch.object(server.unread, "clear"):
            server.queued_now.clear()
            server.say_other(SID, "codex", "话", True, [], now)
            return add.called, t.say.called, SID in server.queued_now

    def test_busy_goes_to_queue(self):
        self.assertEqual(self.say("busy"), (True, False, True))
        self.assertEqual(self.say("idle"), (False, True, False))
        self.assertEqual(self.say("busy", now=True), (False, True, False))
        self.assertEqual(self.say("busy", ok=False), (True, True, False))  # 放不进排队就照旧打进去


class Delete(unittest.TestCase):
    def end(self, web, run):
        server._let_go.clear()
        with mock.patch.object(server.term, "of", return_value=mock.Mock() if web else None), mock.patch.object(server, "is_codex_id", return_value=True), \
             mock.patch.object(codex, "running", return_value={SID: run}), mock.patch.object(server.os, "kill") as kill:
            try:
                server.force_end(SID)
            except server.Fail:
                return "拒绝", kill.called
            return "好", kill.called

    def test_own_window_closed_but_daemon_still_holds(self):
        run = {"tty": "??", "near": ["ttys001"], "app": False, "pid": 4242, "status": "idle"}
        self.assertEqual(self.end(True, run), ("好", False))
        self.assertEqual(self.end(False, run), ("拒绝", False))  # 不是我们开的，照旧不猜
        self.assertEqual(self.end(True, dict(run, app=True)), ("拒绝", False))


if __name__ == "__main__":
    unittest.main()
