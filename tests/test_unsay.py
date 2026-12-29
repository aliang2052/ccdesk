"""撤回排队的话：读 agy 的排队列表、读 Claude 的取回记录、取回后把其余的排回去。"""
import json, sys, tempfile, threading, types, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import term

LINE = "─" * 60


class Queue(unittest.TestCase):
    def test_agy_list(self):
        s = "\n".join(["▸ Thought for 9s", "正在做", "▸ 第一行甲...", "▸ 末条 (alt+m to send immediately)", LINE, ">", LINE, "  Press up"])
        self.assertEqual(term.agy_queue(s), ["第一行甲...", "末条"])
        self.assertEqual(term.agy_queue("\n".join(["没有排队", LINE, "> 草稿", LINE, "● 后台", LINE])), [])
        self.assertEqual(term.agy_queue(""), [])

    def test_same_start(self):
        self.assertTrue(term.same_start("第一行甲...", "第一行甲\n第二行"))
        self.assertFalse(term.same_start("第一", "第一行甲"))
        self.assertFalse(term.same_start("...", "随便"))

    def test_popped(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.jsonl"
            row = lambda op, c: json.dumps({"type": "queue-operation", "operation": op, "content": c}, ensure_ascii=False) + "\n"
            p.write_text(row("popAll", "旧的"), encoding="utf-8")
            at = p.stat().st_size
            with p.open("a", encoding="utf-8") as f:
                f.write(row("enqueue", "甲") + row("popAll", "甲") + row("popAll", "乙") + '{"type":"queue-operation","operation":"popAll","con')
            self.assertEqual(term.popped(p, at), ["甲", "乙"])


class Unsay(unittest.TestCase):
    def make(self, took, status="busy"):
        t = term.Term.__new__(term.Term)
        t.kind, t.typing, t.keys, t.said = "claude", threading.Lock(), [], []
        t.info = lambda: {"status": status}
        t.look = lambda: ""
        t.say = lambda text, images=(): t.said.append((text, list(images)))
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = Path(d.name) / "a.jsonl"
        log.write_text("")

        def put(data):
            t.keys.append(data)
            if data == b"\x1b[A":
                log.write_text("".join(json.dumps({"type": "queue-operation", "operation": "popAll", "content": x}) + "\n" for x in took))
        t.put = put
        return t, log

    def test_others_go_back_in_order(self):
        t, log = self.make(["甲", "乙\n二", "[Image #1] 丙", "终端里打的"])
        t.unsay("乙\n二", [("甲", []), ("丙", ["/p.png"])], log)
        self.assertEqual(t.said, [("甲", []), ("丙", ["/p.png"]), ("终端里打的", [])])

    def test_same_text_only_one_removed(self):
        t, log = self.make(["好", "好"])
        t.unsay("好", [("好", [])], log)
        self.assertEqual(t.said, [("好", [])])

    def test_already_delivered(self):
        t, log = self.make(["甲"])
        with self.assertRaises(term.UnsayError):
            t.unsay("乙", [("甲", [])], log)
        self.assertEqual(t.said, [("甲", [])])  # 其余的不能丢

    def test_never_press_keys_when_waiting(self):
        t, log = self.make(["甲"], "waiting")
        with self.assertRaises(term.UnsayError):
            t.unsay("甲", [], log)
        self.assertEqual(t.keys, [])


if __name__ == "__main__":
    unittest.main()
