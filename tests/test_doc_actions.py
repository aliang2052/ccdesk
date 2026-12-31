"""文档关联、保存冲突与派发去重。所有文件、配置、Agent 均使用隔离测试数据。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import autodoc
import docs


class DocActions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        root = self.home / "docs"
        self.enterContext(patch.multiple(docs, ROOT=root, META=root/"folders.json", IMAGES=root/"images",
                                         _seen={}, _meta_cache={"stamp": None, "data": None}))
        self.out = []
        hooks = dict(has_agent=lambda _: True, resolve_sid=lambda x: x, is_busy=lambda *_: False,
                     dispatch=lambda *a: self.out.append(a[-1]) or "session")
        self.enterContext(patch.multiple(autodoc, CONFIG=root/"auto.json", _configs={}, _rt={},
                                         _loaded=False, _hooks=hooks))
        self.file = self.home / "计划.md"
        self.file.write_bytes("标题\r\n甲\r\n乙".encode())
        self.id = docs.link(str(self.file))
        self.base = docs.read(self.id)

    def test_link_and_unlink(self):
        self.assertEqual(docs.link(str(self.file)), self.id)
        self.assertTrue(docs.listing("甲")[0]["linked"])
        self.assertEqual(docs.used([("c", {"search": str(self.file)})])[self.id], ["c"])
        docs.reorder_docs([self.id])
        docs.pin(self.id, True)
        docs.delete(self.id)
        self.assertEqual(docs.listing(""), [])
        self.assertTrue(self.file.exists())

    def test_save_backup_merge(self):
        self.file.write_bytes("标题\r\n外部修改\r\n乙".encode())
        raw = self.file.read_bytes()
        r = docs.save(self.id, "标题\n甲\n网页修改", self.base["base"], base_text=self.base["text"])
        self.assertTrue(r["merged"])
        self.assertEqual(self.file.read_bytes(), "标题\r\n外部修改\r\n网页修改".encode())
        self.assertEqual((docs.ROOT/"backups"/(self.id+".bak")).read_bytes(), raw)

    def test_conflict_saves_copy(self):
        self.file.write_text("标题\n外部修改\n乙", encoding="utf-8")
        r = docs.save(self.id, "标题\n网页修改\n乙", self.base["base"], base_text=self.base["text"])
        self.assertTrue(r["conflict"])
        self.assertNotEqual(r["id"], self.id)
        self.assertIn("网页修改", docs.read(r["id"])["text"])
        self.assertIn("外部修改", docs.read(self.id)["text"])

    def test_images(self):
        img, ref = docs.new_image("图.png", self.id)
        img.write_bytes(b"png")
        self.assertEqual(docs.rel_image(self.id, ref), ("image/png", b"png"))
        self.assertIn(str(img), autodoc.build_prompt("标题", str(self.file), [f"![截图]({ref})"]))
        for bad in ["../outside.png", str(img), "assets/../"+ref, "assets/%2E%2E/"+ref]:
            with self.assertRaises(docs.Missing):
                docs.rel_image(self.id, bad)
        docs.delete(self.id)
        self.assertTrue(img.exists())

    def test_done_and_notes(self):
        self.assertFalse(autodoc.extract_changes("标题\n任务", "标题\n- [x] 任务\n> 🤖 完成"))
        self.assertEqual(autodoc.extract_changes("标题\n甲", "标题\n- [x] 甲\n> 🤖 完成\n乙"), ["乙"])

    def prepare(self):
        autodoc.configure(dict(id=self.id, enabled=True, cwd=str(self.home), agent="test", diff_mode=False))
        self.file.write_text("标题\n甲\n乙\n手动任务\n自动任务", encoding="utf-8")
        return [dict(id=self.id, base=docs.read(self.id)["base"], lines=[3])]

    def run_pending(self):
        autodoc._step_one(self.id)
        autodoc._rt[self.id]["last_change_at"] = 0
        autodoc._step_one(self.id)

    def test_manual_only_once_and_edit_again(self):
        with autodoc.manual_send(self.prepare()):
            self.run_pending()
            self.assertFalse(self.out)
        autodoc._loaded = False
        self.run_pending()
        self.assertEqual(len(self.out), 1)
        self.assertIn("自动任务", self.out[0])
        self.assertNotIn("手动任务", self.out[0])
        autodoc._configs[self.id]["diff_mode"] = True
        self.file.write_text("标题\n甲\n乙\n手动任务改了\n自动任务", encoding="utf-8")
        self.run_pending()
        self.assertIn("手动任务改了", self.out[1])
        self.assertNotIn("自动任务", self.out[1])

    def test_manual_failure_keeps_work(self):
        with self.assertRaises(RuntimeError):
            with autodoc.manual_send(self.prepare()):
                raise RuntimeError
        autodoc._configs[self.id]["diff_mode"] = True
        self.run_pending()
        self.assertIn("手动任务", self.out[0])
        self.assertIn("自动任务", self.out[0])

    def test_stale_selection(self):
        g = self.prepare()
        g[0]["base"] = "expired"
        with self.assertRaises(autodoc.Problem):
            with autodoc.manual_send(g):
                self.fail("不应发送旧选区")


if __name__ == "__main__":
    unittest.main()
