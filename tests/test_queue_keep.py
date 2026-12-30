"""排队消息重启不丢：每次变动都存盘；对话还开着就接着发，关了就留着等用户处理。"""
import json, sys, tempfile, time, unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server as s

A = "11111111-2222-3333-4444-555555555555"
B = "66666666-2222-3333-4444-555555555555"


class Keep(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.f = Path(d.name) / "queue.json"
        self.t = Mock(alive=True, opening=False, typed=False, kind="claude", sid=A, old=set())
        self.busy()
        self.open = [self.t]
        for m in (patch.object(s.term, "of", side_effect=lambda i: next((t for t in self.open if t.sid == i), None)), patch.object(s.term, "terms", self.open),
                  patch.object(s, "drop_lost"), patch.object(s.unread, "clear"), patch.object(s, "_msg_queue", {}), patch.object(s, "_q_workers", set()), patch.object(s, "_q_file", None)):
            m.start()
            self.addCleanup(m.stop)
        self.addCleanup(self.finish)

    def finish(self):
        s._queue_clear(A), s._queue_clear(B)
        self.wait(lambda: not s._q_workers)

    def busy(self): self.t.info.return_value = {"status": "busy"}
    def idle(self): self.t.info.return_value = {"status": "idle"}
    def disk(self): return {k: [x["text"] for x in v] for k, v in json.loads(self.f.read_text(encoding="utf-8")).items()}

    def wait(self, ok, n=6):
        end = time.time() + n
        while not ok() and time.time() < end:
            time.sleep(.03)
        self.assertTrue(ok())

    def restart(self):
        s._msg_queue.clear()
        self.wait(lambda: not s._q_workers)
        s.load_queue(self.f)

    def add(self, *texts):
        for x in texts:
            self.assertTrue(s.say(A, x, False, meta={"raw_text": x, "files_meta": [{"name": "图"}]})["queued"])

    def test_restart_while_open(self):
        s.load_queue(self.f)
        self.add("一", "二")
        self.assertEqual(self.disk(), {A: ["一", "二"]})
        self.restart()
        self.assertEqual([x["text"] for x in s._queue_public(A)], ["一", "二"])
        self.t.say.assert_not_called()
        self.idle()
        self.wait(lambda: not s._msg_queue)
        self.assertEqual([c.args[0] for c in self.t.say.call_args_list], ["一", "二"], "按原顺序各发一次")
        self.assertEqual(self.disk(), {})

    def test_restart_after_closed(self):
        s.load_queue(self.f)
        self.add("一", "二")
        self.open.clear()
        self.restart()
        q = s._queue_public(A)
        self.assertEqual([(x["text"], x["held"]) for x in q], [("一", True), ("二", True)])
        self.assertEqual(s.unqueue(A, q[0]["qid"])["text"], "一")
        with patch.object(s, "say", return_value=A) as say:
            s.send_queued_now(A, q[1]["qid"])
        say.assert_called_once_with(A, "二", False, files=[])
        self.assertEqual(self.disk(), {})

    def test_new_id_after_restart(self):
        s.load_queue(self.f)
        self.add("一")
        self.t.sid, self.t.old = B, {A}
        self.restart()
        self.assertEqual(self.disk(), {B: ["一"]})

    def test_fail_or_stop_keeps(self):
        s.load_queue(self.f)
        self.add("一", "二")
        self.t.say.side_effect = OSError()
        self.idle()
        self.wait(lambda: all(x.get("held") for x in s._queue_public(A)) and not s._q_workers)
        self.assertEqual((self.t.say.call_count, self.disk()), (1, {A: ["一", "二"]}), "失败后不反复重发，也不丢")
        self.t.say.side_effect = None
        self.busy()
        self.add("三")
        self.idle()
        self.wait(lambda: len(s._queue_public(A)) == 2)
        self.assertEqual(self.t.say.call_args.args[0], "三", "留着的不挡后面的")
        self.busy()
        self.wait(lambda: not s._q_workers)
        self.add("四")
        self.open.clear()
        self.wait(lambda: not s._q_workers)
        self.assertEqual(self.disk(), {A: ["一", "二", "四"]})

    def test_user_stop_clears_and_bad_file(self):
        s.load_queue(self.f)
        self.add("一")
        s._queue_clear(A)
        self.assertEqual(self.disk(), {})
        self.f.write_text("{坏了", encoding="utf-8")
        self.restart()
        self.assertEqual(len(list(self.f.parent.glob("queue.broken-*"))), 1)
        self.f.write_text(json.dumps({A: [{"qid": 1}, "x"], B: 3}), encoding="utf-8")
        self.restart()
        self.assertEqual(s._msg_queue, {})


if __name__ == "__main__":
    unittest.main()
