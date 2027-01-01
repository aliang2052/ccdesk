import sys, unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server as s


class Immediate(unittest.TestCase):
    def setUp(self):
        self.t = Mock(alive=True, opening=False, typed=False, kind="claude", sid="test")
        self.t.info.return_value = {"status":"busy"}
        self.items = [dict(qid=k, send_text=k+"正文", images=["图.png"]) for k in "abc"]
        for mock in (patch.object(s.term, "of", return_value=self.t),
                     patch.object(s, "drop_lost"), patch.object(s.unread, "clear"),
                     patch.object(s, "_msg_queue", {"test":self.items})):
            mock.start()
            self.addCleanup(mock.stop)

    def send(self):
        s.send_queued_now("test","b")

    def test_order_and_duplicate(self):
        def check(*args):
            with self.assertRaises(s.Fail):
                s.unqueue("test","b")
        self.t.say.side_effect = check
        self.send()
        with self.assertRaises(s.Fail):
            self.send()
        self.t.say.assert_called_once_with("b正文", ["图.png"])
        self.assertEqual([x["qid"] for x in self.items],list("ac"))

    def test_failed_retry(self):
        self.t.say.side_effect = OSError()
        with self.assertRaises(s.Fail):
            self.send()
        self.assertEqual([x["qid"] for x in self.items],list("abc"))
        self.assertNotIn("sending",self.items[1])
        self.t.say.side_effect = None
        self.t.kind = "pi"
        self.send()
        self.t.say.assert_called_with("b正文\n图.png")

    def test_busy_composer_queues_before_explicit_send(self):
        with patch.object(s, "_ensure_queue_worker") as worker, patch.object(s, "_queue_save"):
            for kind in ("claude", "agy", "pi", "dsh"):
                with self.subTest(kind=kind):
                    self.t.kind = kind
                    self.t.say.reset_mock()
                    worker.reset_mock()
                    result = s.say("test", "追加要求", False, [], meta={"files_meta": []})
                    self.assertTrue(result["queued"])
                    worker.assert_called_once_with("test")
                    self.t.say.assert_not_called()
                    s.send_queued_now("test", result["qid"])
                    self.t.say.assert_called_once()
                    self.assertEqual(self.t.say.call_args.args[0], "追加要求")
                    self.assertEqual([x["qid"] for x in self.items], list("abc"))

    def test_waiting(self):
        self.t.info.return_value = {"status":"waiting"}
        with self.assertRaises(s.Fail):
            self.send()
        self.t.say.assert_not_called()
        self.assertEqual(len(self.items),3)
