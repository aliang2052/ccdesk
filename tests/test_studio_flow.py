"""剪辑工作台优化（2026-12）：原地建项目、BGM 登记、先攒着不交给 AI、退回改之前、分镜表联动。"""
import array
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
import studio
import test_studio as base
from studio_kit.tools import audio_mix, media


def tone(path, hz, sec):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"sine=f={hz}:d={sec}", str(path)], check=True)
    return path


class FlowTest(unittest.TestCase):
    setUpClass = classmethod(base.StudioTest.setUpClass.__func__)
    tearDownClass = classmethod(base.StudioTest.tearDownClass.__func__)

    def make(self, name, bgm=()):
        d = self.tmp / name
        (d / "录屏").mkdir(parents=True)
        (d / "口播_正式.mp4").write_bytes(b"v")
        (d / "录屏" / "a.mov").write_bytes(b"s")
        return d, studio.create_inplace(str(d), name, [str(x) for x in bgm], "claude")

    def web(self, pid, path, body=None):
        host = f"{pid}.localhost:{self.port}"
        code, _, raw = base.http_req(self.port, path, host=host, origin=f"http://{host}", body=body)
        return code, json.loads(raw) if raw[:1] in b"{[" else raw.decode("utf-8", "replace")

    def ai(self, pid, act, mid):
        return studio.daemon_request("POST", "/_internal/marker-ai", {"projId": pid, "act": act, "id": mid, "msg": "改"})

    def test_01_inplace(self):
        d, p = self.make("第1期")
        self.assertEqual(Path(p["root"]), d.resolve())
        self.assertEqual((d / "口播_正式.mp4").read_bytes(), b"v")
        self.assertEqual({x.name for x in d.iterdir()}, {"口播_正式.mp4", "录屏", "工程", "视频项目.json"})
        found = studio.materials(p["id"])["found"]
        self.assertEqual((found["voice"], found["video"]), (["口播_正式.mp4"], ["录屏/a.mov"]))
        with self.assertRaises(studio.Problem):
            studio.create_inplace(str(d), "再来一次")
        e = self.tmp / "已有工程"
        (e / "工程").mkdir(parents=True)
        (e / "工程" / "别动.txt").write_text("x")
        with self.assertRaises(studio.Problem):
            studio.create_inplace(str(e), "不覆盖")
        self.assertEqual([x.name for x in (e / "工程").iterdir()], ["别动.txt"])
        for bad in (str(Path.home()), "/", str(studio.HERE)):
            with self.assertRaises(studio.Problem):
                studio.create_inplace(bad, "太大")

    def test_02_bgm(self):
        a, b = tone(self.tmp / "曲库" / "远航.wav", 300, 3), tone(self.tmp / "曲库" / "星辰.wav", 500, 3)
        d, p = self.make("第2期", [b, a])
        eng, L = d / "工程", studio.materials(p["id"])["bgm"]
        self.assertEqual([x["name"] for x in L], ["星辰", "远航"])
        self.assertFalse(list(d.rglob("*.wav")), "音乐不应该被复制")
        code, r = self.web(p["id"], "/studio/api/bgm", {"do": "set", "order": [L[1]["id"], L[0]["id"]]})
        self.assertEqual((code, [x["name"] for x in r["list"]]), (200, ["远航", "星辰"]))
        code, r = self.web(p["id"], "/studio/api/bgm", {"do": "set", "order": [L[0]["id"]]})
        self.assertEqual([x["name"] for x in r["list"]], ["星辰"])
        code, r = self.web(p["id"], "/studio/api/bgm", {"do": "set", "order": [L[1]["id"], L[0]["id"]]})
        self.assertEqual(len(r["list"]), 2, "移除后要能撤销回来")
        # 混音直接引用原文件；没登记过的不认
        P = json.loads((eng / "project.json").read_text(encoding="utf-8"))
        P.update(audio="mix.m4a", duration=2)
        (eng / "project.json").write_text(json.dumps(P, ensure_ascii=False), encoding="utf-8")
        t = dict(id="bgm", kind="bgm", name="远航", src="bgm:" + L[1]["id"], start=0, offset=0, dur=2, volume=-10, fadeIn=0, fadeOut=0)
        (eng / "audio.json").write_text(json.dumps({"tracks": [t]}), encoding="utf-8")
        self.assertGreater(audio_mix.rebuild(eng).stat().st_size, 1000)
        for src in ("bgm:ffffff", "bgm:../../x", "../曲库/远航.wav", str(a)):
            (eng / "audio.json").write_text(json.dumps({"tracks": [{**t, "src": src}]}), encoding="utf-8")
            with self.assertRaises(Exception):
                audio_mix.rebuild(eng)
        (self.tmp / "曲库" / "远航.wav").unlink()
        self.assertTrue(next(x for x in media.bgm_list(eng) if x["name"] == "远航")["missing"])

    def test_02b_split_bgm(self):
        d, p = self.make("分割")
        eng, pid = d / "工程", p["id"]
        tone(eng / "audio" / "曲.wav", 300, 3)
        P = json.loads((eng / "project.json").read_text(encoding="utf-8"))
        P.update(audio="mix.m4a", duration=3, shots=[])
        (eng / "project.json").write_text(json.dumps(P, ensure_ascii=False), encoding="utf-8")
        t = dict(id="bgm1", name="曲", lane=1, src="audio/曲.wav", len=3, start=0, offset=0, dur=3, volume=-6, fadeIn=0, fadeOut=0)
        (eng / "audio.json").write_text(json.dumps({"tracks": [t]}), encoding="utf-8")
        whole, cut = {"bgm1": {"volume": -6}}, {"bgm1": {"dur": 1.2}, "bgm1~1": {"start": 1.2, "offset": 1.2, "dur": 1.8}}
        self.assertEqual([(x["id"], x["start"], x["dur"]) for x in audio_mix.tracks(eng, cut)], [("bgm1", 0, 1.2), ("bgm1~1", 1.2, 1.8)])
        self.assertEqual([x["id"] for x in audio_mix.tracks(eng, {**cut, "bgm1": {"cut": True}})], ["bgm1~1"])
        self.assertEqual([x["id"] for x in audio_mix.tracks(eng)], ["bgm1"], "底稿不能变")

        def pcm(e):
            raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(eng / audio_mix.build(eng, e)), "-ac", "1", "-f", "f32le", "-"], capture_output=True, check=True).stdout
            return array.array("f", raw)

        a, b = pcm(whole), pcm(cut)
        self.assertLess(max(abs(x - y) for x, y in zip(a, b)), 0.01, "只分割不改动，听起来要和原来一样")
        gone = pcm({**cut, "bgm1": {"cut": True}})
        self.assertLess(max(abs(x) for x in gone[: 48000]), 0.001, "删掉的那段要没声音")
        self.assertGreater(max(abs(x) for x in gone[72000:]), 0.05)
        save = lambda audio, base: self.web(pid, "/studio/api/save", {"base": base, "doc": {"audio": audio}})
        code, r = save(cut, 0)
        self.assertEqual(code, 200, r)
        for bad in ({"bgm1~1": {"dur": 1}}, {"别的~1": {"start": 0, "offset": 0, "dur": 1}}, {"bgm1~1": {"start": 0, "offset": 2.5, "dur": 1}}, {"bgm1": {"cut": 1}}):
            self.assertGreaterEqual(save(bad, r["rev"])[0], 400, bad)

    def test_03_hold_and_revert(self):
        d, p = self.make("第3期")
        pid, eng = p["id"], d / "工程"
        sc, mix = eng / "scenes.js", eng / "mix.m4a"
        P = json.loads((eng / "project.json").read_text(encoding="utf-8"))
        P["audio"] = "mix.m4a"
        (eng / "project.json").write_text(json.dumps(P, ensure_ascii=False), encoding="utf-8")
        mix.write_bytes(b"old-sound")
        first = sc.read_text(encoding="utf-8")
        mk = lambda i, **k: {"id": i, "t": 1.0, "text": i, **k}
        code, r = self.web(pid, "/studio/api/save", {"base": 0, "doc": {"markers": [mk("m1", status="sent"), mk("m2", status="sent"), mk("m3")], "subs": {}}})
        self.assertEqual(code, 200, r)
        r = studio.daemon_request("POST", "/_internal/take", {"projId": pid, "channel": "studio"})
        self.assertEqual(([m["id"] for m in r["openStudio"]], r["heldStudio"]), (["m1", "m2"], 1))
        self.ai(pid, "start", "m1")
        sc.write_text(first + "\n// 一", encoding="utf-8")
        mix.write_bytes(b"new-sound")
        self.ai(pid, "done", "m1")
        code, r = self.web(pid, "/studio/api/revert", {"id": "m1", "dry": True})
        self.assertGreaterEqual(code, 400, "AI 还有接了没改完的，不能退")
        self.ai(pid, "start", "m2")
        sc.write_text(first + "\n// 一\n// 二", encoding="utf-8")
        self.ai(pid, "done", "m2")
        code, r = self.web(pid, "/studio/api/revert", {"id": "m1", "dry": True, "mode": "all"})
        self.assertEqual((code, r["changed"], [x["id"] for x in r["also"]]), (200, True, ["m2"]), r)
        code, r = self.web(pid, "/studio/api/revert", {"id": "m1", "dry": True})
        self.assertEqual((code, r["changed"], r["clash"], r["rough"]), (200, True, "", False), r)
        self.assertIn("// 一", sc.read_text(encoding="utf-8"), "只是预览，不能真的退")
        old_sig = r["sig"]
        sc.write_text(first + "\n// 一\n// 二\n// 三", encoding="utf-8")
        code, _ = self.web(pid, "/studio/api/revert", {"id": "m1", "sig": old_sig})
        self.assertEqual(code, 409, "预览之后又变了，要重新确认")
        code, r = self.web(pid, "/studio/api/revert", {"id": "m1"})
        self.assertEqual((code, sc.read_text(encoding="utf-8"), mix.read_bytes()), (200, first + "\n// 二\n// 三", b"old-sound"), "只去掉第一条")
        doc = json.loads((eng / "edits.json").read_text(encoding="utf-8"))
        self.assertEqual([m["done"] for m in doc["markers"][:2]], [False, True])
        names = [json.loads(f.read_text(encoding="utf-8")).get("name") for f in (eng / "历史").glob("*-存档-*.json")]
        self.assertIn("退回前自动备份", names)
        self.assertEqual(list((eng / "历史").glob("was-*.json")), [])
        self.assertFalse([h for h in self.web(pid, "/studio/api/history")[1] if h["name"].endswith("后自动备份")])
        code, r = self.web(pid, "/studio/api/revert", {"id": "m2"})
        self.assertEqual((code, sc.read_text(encoding="utf-8")), (200, first + "\n// 三"))

    def test_03b_revert_one_layer_and_clash(self):
        """AI 写在修改层里的也能单独退；处理期间用户自己调的不算 AI 的；同一处后来又改过就不硬退。"""
        d, p = self.make("第3b期")
        pid, eng = p["id"], d / "工程"
        sc, ef = eng / "scenes.js", eng / "edits.json"
        read = lambda: json.loads(ef.read_text(encoding="utf-8"))
        first = sc.read_text(encoding="utf-8") + "\nconst AA = 4.5;\n"
        sc.write_text(first, encoding="utf-8")
        mk = lambda i: {"id": i, "t": 1.0, "text": i, "status": "sent"}
        self.web(pid, "/studio/api/save", {"base": 0, "doc": {"markers": [mk("a1"), mk("a2"), mk("a3")], "texts": {"甲": "2.7倍"}}})

        def user(**k):
            c = read()
            code, r = self.web(pid, "/studio/api/save", {"base": c["rev"], "doc": {**c, **k}})
            self.assertEqual(code, 200, r)

        self.ai(pid, "start", "a1")
        user(texts={"甲": "2.7倍", "乙": "我调的"}, fx={"3": [{"k": "in", "n": "上滑", "o": {}, "id": "3/in"}]})
        c = read()
        c["texts"]["甲"] = "3.7倍"
        ef.write_text(json.dumps(c, ensure_ascii=False), encoding="utf-8")
        self.ai(pid, "done", "a1")
        user(subStyle={"size": 70})
        code, r = self.web(pid, "/studio/api/revert", {"id": "a1", "dry": True})
        self.assertEqual((code, [(x["path"], x["old"]) for x in r["layer"]], r["kept"]), (200, [(["texts", "甲"], "2.7倍")], []), r)
        code, r = self.web(pid, "/studio/api/revert", {"id": "a1"})
        c = read()
        self.assertEqual((c["texts"], c["subStyle"], len(c["fx"]["3"])), ({"甲": "2.7倍", "乙": "我调的"}, {"size": 70}, 1))
        # 两条先后改同一处
        self.ai(pid, "start", "a2")
        sc.write_text(first.replace("4.5", "4.6"), encoding="utf-8")
        self.ai(pid, "done", "a2")
        self.ai(pid, "start", "a3")
        sc.write_text(first.replace("4.5", "4.8"), encoding="utf-8")
        self.ai(pid, "done", "a3")
        code, r = self.web(pid, "/studio/api/revert", {"id": "a2", "dry": True})
        self.assertTrue(r["clash"], r)
        self.assertEqual([x["id"] for x in r["why"]], ["a3"])
        code, _ = self.web(pid, "/studio/api/revert", {"id": "a2"})
        self.assertEqual((code, "4.8" in sc.read_text(encoding="utf-8")), (409, True), "碰到同一处不能硬退")
        self.web(pid, "/studio/api/revert", {"id": "a3"})
        self.web(pid, "/studio/api/revert", {"id": "a2"})
        self.assertEqual(sc.read_text(encoding="utf-8"), first)

    def test_03c_undo_one_text(self):
        from studio_kit.tools.undo_one import Clash, lost_names, text
        self.assertEqual(text("a\nb\nc\n", "a\nB\nc\n", "a\nB\nc2\nd\n"), "a\nb\nc2\nd\n")
        self.assertEqual(text("f(1, 2)", "f(9, 2)", "f(9, 7)"), "f(1, 7)", "同一行不同位置互不影响")
        self.assertEqual(text("x=1", "x=2", "x=1"), "x=1")
        self.assertEqual(text("a", "a\nb", "a\nb\nc"), "a\nc", "紧挨着的下一行")
        self.assertEqual(text("a\n", "a\n\nb\n", "a\n\nb\nc\n"), "a\nc\n", "接连在文件末尾加东西")
        self.assertEqual(text("a\nb", "a\nb\nc", "a\nc"), "a", "上一行已经抽掉了")
        for a in (("a\nd", "a\nb\nc\nd", "a\nb\nX\nc\nd"), ("f(x)", "await f(x)", "await g(x)"), ("4.5", "4.6", "4.7"), ("a\nc", "a\nb\nc", "a\nbb\nc")):
            self.assertRaises(Clash, text, *a)
        self.assertEqual(lost_names("const A = 1, B = [2, 3];\n", "\n", "f(B)"), ["B"])
        self.assertEqual(lost_names("const A = (x, y = 2) => x;\n", "\n", "x + y"), [])

    def test_04_board_link_and_outbox_count(self):
        d, p = self.make("第4期")
        (d / "分镜表-v1.html").write_text("<html><head></head><body><article class='row' id='s1'><div class='fb'></div></article></body></html>", encoding="utf-8")
        studio.open_project(p["id"], "board")
        code, html = self.web(p["id"], "/board/")
        self.assertEqual(code, 200)
        self.assertIn("去工作台看这镜", html)
        self.assertNotIn("去工作台看这镜", (d / "分镜表-v1.html").read_text(encoding="utf-8"), "不能改分镜表原文件")

    def test_05_output(self):
        """成片：只播放登记过的那个文件；用户点了才进资料空间；项目里的东西不自动收。"""
        import library
        import os
        song = tone(self.tmp / "曲库" / "归途.wav", 300, 2)
        d, p = self.make("第5期", [song])
        self.assertEqual(self.web(p["id"], "/studio/api/outfile")[0], 404)
        with self.assertRaises(studio.Problem):
            studio.last_output(p["id"])
        out = self.tmp / "别处" / "成片.mp4"
        out.parent.mkdir()
        out.write_bytes(b"mp4")
        eng = Path(p["engineDir"])
        (eng / "导出位置.json").write_text(json.dumps({"files": [str(out), str(self.tmp / "已删.mp4")]}), encoding="utf-8")
        self.assertEqual(studio.last_output(p["id"]), (str(out), p["root"]))
        s = studio.project_summary(p["id"])      # 主页“播放成片”：跳过已经不在的文件
        self.assertEqual(s["lastVideo"], 0 if out.resolve() == out else -1)
        for f in (d / "口播_正式.mp4", d / "录屏" / "a.mov", eng / "index.html", song):
            self.assertTrue(studio.is_project_file(str(f)), f)
        for f in (out, self.tmp / "曲库" / "别的歌.wav"):
            self.assertFalse(studio.is_project_file(str(f)), f)
        conn = library._connect(self.tmp / "lib.db")
        old, library.skip_auto = library.skip_auto, studio.is_project_file
        try:
            for f in (d / "口播_正式.mp4", song, out):
                library._record_auto_file(conn, os.path.realpath(f), f.stat(), "s", "claude", str(d), None, 1)
            conn.commit()
            self.assertEqual([r[0] for r in conn.execute("SELECT name FROM files")], ["成片.mp4"])
            library.add_files([str(d / "口播_正式.mp4")], db_path=self.tmp / "lib.db")
            self.assertEqual(conn.execute("SELECT count(*) FROM files").fetchone()[0], 2)
        finally:
            library.skip_auto = old
            conn.close()

    def test_08_cover(self):
        """项目墙：封面取自工程视频；没有画面就返回空；时间和时长来自工程文件。"""
        d, p = self.make("第8期")
        old, studio.COVER_DIR = studio.COVER_DIR, self.tmp / "封面"
        try:
            self.assertIsNone(studio.cover(p["id"]))      # 素材是坏文件，不能报错
            self.assertEqual(studio.project_summary(p["id"])["duration"], 0)
            eng = Path(p["engineDir"])
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=320x180:d=1", str(eng / "media" / "a.mp4")], check=True)
            (eng / "project.json").write_text(json.dumps({"sources": {"a": "media/a.mp4", "x": "../../../etc/hosts"}}), encoding="utf-8")
            (eng / "data.js").write_text('window.D = {"W": 1920, "DUR": 61.5};', encoding="utf-8")
            s = studio.project_summary(p["id"])
            self.assertEqual(s["duration"], 61.5)
            self.assertGreater(s["updatedAt"], 0)
            pic = studio.cover(p["id"])
            self.assertEqual(pic[:3], b"\xff\xd8\xff")
            self.assertEqual([x.name for x in studio.COVER_DIR.iterdir()], [f"studio-{s['cover']}.jpg"])
            self.assertEqual(studio._engine_sources(eng), [(eng / "media" / "a.mp4").resolve()])
        finally:
            studio.COVER_DIR = old

    def test_07_running_counts(self):
        """侧栏进度：先攒着的不算在 AI 手里。"""
        d, p = self.make("第7期")
        f = Path(p["engineDir"]) / "edits.json"
        ed = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
        ed["markers"] = [{"id": "a"}, {"id": "b", "status": "sent"}, {"id": "c", "status": "ask"}, {"id": "d", "status": "doing", "done": True}]
        f.write_text(json.dumps(ed), encoding="utf-8")
        s = studio.project_summary(p["id"])
        self.assertEqual((s["markersOpen"], s["markersAi"], s["markersAsk"]), (3, 2, 1))

    def test_09_two_engines_one_folder(self):
        """一个文件夹里有空项目和剪好的老工程：导入老工程后，打开的是老工程，不是空项目。"""
        d, p = self.make("第9期")
        old = Path(p["root"]) / "剪辑工程_重做版"
        shutil.copytree(p["engineDir"], old)
        for n in ("index.html", "engine.js"):
            (old / n).write_text("", encoding="utf-8")
        (Path(p["root"]) / "分镜表_V1.html").write_text("<html></html>", encoding="utf-8")
        q = studio.import_project(str(old), "重做版")
        self.assertNotEqual(q["id"], p["id"])
        r = studio.resolve_project(q["id"])
        self.assertEqual((r["title"], Path(r["engineDir"]).name, r["phase"], r["legacy"]), ("重做版", "剪辑工程_重做版", "edit", True))
        self.assertEqual(Path(studio.resolve_project(p["id"])["engineDir"]).name, "工程")

    def test_06_picker_script(self):
        self.assertIn('src="pick.js"', self.web(self.make("第6期")[1]["id"], "/studio/")[1])

    def test_06_picker_category(self):
        """从某一类点进动效窗，要停在那一类；原文变了这里会提醒。"""
        import studio_srv
        rules = studio.rules_dir()
        generator = rules / "02_代码工程模板" / "tools" / "storyboard" / "make_storyboard.py"
        sample = rules / "样表_分镜表和播放器" / "播放器" / "fxlib.html"
        if not generator.exists() and not sample.exists():
            self.skipTest("未安装外部动效库面板，跳过分类定位检查")
        html = studio_srv._get_fxlib_html().decode("utf-8")
        self.assertIn("sel.filter((s) => s.k === m.cat)[m.nth || 0]", html)

    def test_10_exported_is_delivered(self):
        """导出过视频就是已交付；重新精剪后先回到精剪，再导出又变已交付。只截图不算。"""
        d, p = self.make("第10期")
        pid, f = p["id"], d / "工程" / "导出位置.json"
        phase = lambda: {studio.project_summary(pid)["phase"], next(x["phase"] for x in studio.list_all()["projects"] if x["id"] == pid)}
        put = lambda *v: f.write_text(json.dumps({"dir": "", "files": list(v)}), encoding="utf-8")
        studio.set_phase(pid, "edit")
        put("/x/a.png", "/x/a.wav")
        self.assertEqual(phase(), {"edit"})
        put("/x/a.png", "/x/a.mp4")
        self.assertEqual(phase(), {"done"}, "成片后来移走了也算")
        self.assertEqual(studio.set_phase(pid, "edit")["project"]["phase"], "edit")
        self.assertEqual(phase(), {"edit"})
        put("/x/a.png", "/x/a.mp4", "/x/b.mov")
        self.assertEqual(phase(), {"done"})

    def test_11_default_board(self):
        """分镜表默认用样表版式：命令一步出表并显示；随手写的 HTML 不收。"""
        import studio_cli
        d, p = self.make("第11期")
        pid, eng = p["id"], d / "工程"
        cmd = f"storyboard {pid}"
        self.assertIn(cmd, studio.kickoff_text(pid))
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=orange:s=640x360", "-frames:v", "1", str(d / "图.png")], check=True)
        J = {"shots": [{"no": 1, "dur": 3, "kind": "still", "type": "素材", "line": "你好", "desc": "橙色", "need": "长什么样", "give": "放原图", "media": {"src": "../图.png"}},
                       {"no": 2, "dur": 2, "kind": "clip", "type": "素材", "line": "再见", "desc": "成片截图", "need": "长什么样", "give": "放原图", "media": {"film": 1.0}}]}
        (eng / "分镜.json").write_text(json.dumps(J, ensure_ascii=False), encoding="utf-8")
        for n in (1, 2):
            f = studio_cli.make_board(pid, eng / "分镜.json")
            self.assertEqual((f.name, studio.is_std_board(f)), (f"分镜表-第11期_V{n}.html", True))
            self.assertEqual(studio.project_summary(pid)["board"]["current"], f.name)
        page = f.read_text(encoding="utf-8")
        head = lambda s: s[s.index("<style"):s.index('<script id="data"')]
        tpl = Path(studio.__file__).parent / "studio_kit" / "tools" / "template.html"
        self.assertEqual(head(page), head(tpl.read_text(encoding="utf-8")))
        self.assertIn('id="j-1"', page)
        self.assertIn('id="j-2"', page)
        self.assertEqual(json.loads((eng / "分镜.json").read_text(encoding="utf-8")), J, "原 json 不动")
        (d / "分镜表-随手.html").write_text("<table></table>", encoding="utf-8")
        call = lambda **k: studio.daemon_request("POST", "/_internal/board-set", {"projId": pid, "board": "分镜表-随手.html", **k})
        self.assertRaises(studio.Problem, call)
        call(any=True)
        self.assertEqual(studio.project_summary(pid)["board"]["current"], "分镜表-随手.html")

    RULES = "# 剪辑规则\n\n# 五、动效\n\n## 5.3 基本原则\n- 旧规则一\n- **旧规则二**：慢一点\n\n### 5.3.1 细则\n一段话。\n\n```\n# 代码里的井号\n## 9.9 假章节\n```\n\n# 九、按内容选手法\n| a | b |\n|---|---|\n| 1 | 2 |\n"

    def test_12_learn(self):
        rules = self.tmp / "规则"
        rules.mkdir()
        doc = rules / "00_剪辑规则与经验沉淀.md"
        doc.write_text(self.RULES, encoding="utf-8")
        studio.set_rules_dir(str(rules))
        self.assertIn(self.tmp.resolve(), studio.rules_dir().parents, "绝不能写到真的规则文档")
        d, p = self.make("沉淀")
        pid, eng = p["id"], d / "工程"
        web = lambda **b: self.web(pid, "/studio/api/learn", b)
        mark = lambda i, text, **k: dict(id=i, t=None, end=None, x=None, y=None, w=None, h=None, text=text, color="#ff5a36", files=[], shot=None, shot_img=None, done=False, created="2026-12-30T00:00:00Z", **k)
        doc0 = self.web(pid, "/studio/api/state")[1]
        self.assertEqual(self.web(pid, "/studio/api/save", {"base": doc0["rev"], "doc": {**doc0, "markers": [mark("m1", "字太大"), mark("m2", "字还是太大")]}})[0], 200)
        L = self.web(pid, "/studio/api/learn")[1]
        self.assertEqual((L["st"], L["count"], [s["no"] for s in L["sections"]]), ("idle", 2, ["5.3", "5.3.1", "九"]))
        cli = lambda *a: subprocess.run([sys.executable, "-B", str(studio.HERE / "studio_cli.py"), *a], capture_output=True, text=True)
        self.assertEqual(web(do="ask")[0], 200)
        self.assertEqual(studio.project_outbox(pid)["channel"], "learn")
        self.assertNotIn("条新的修改要求", studio.wake_text(pid))
        self.assertIn(f"learn {pid}", cli("take", pid).stdout)
        r = cli("learn", pid)
        self.assertIn("#2 全片（还没改完）：字还是太大", r.stdout, r.stderr)
        self.assertEqual(self.web(pid, "/studio/api/claude")[1]["learn"]["st"], "doing")
        self.assertIsNone(studio.project_outbox(pid))
        one = dict(kind="教训", title="大字先量宽", rule="上大字之前先量宽度再定字号", why="改了两次", section="5.3", **{"from": [1, 2]})
        items = [one, {**one, "title": "写进表格后", "rule": "表格后面另起一条写", "section": "九"}, {**one, "title": "换旧的", "rule": "停够两秒再走", "replaces": "- **旧规则二**：慢一点"}]
        f = eng / "沉淀提议.json"
        for bad, why in (({"section": "9.9"}, "没有"), ({"from": [3]}, "from"), ({"kind": "别的"}, "kind"), ({"rule": "旧规则一呀旧规则一呀", "replaces": "不存在"}, "找不到"), ({"replaces": "一段话。"}, "列表")):
            f.write_text(json.dumps({"items": [{**one, **bad}]}), encoding="utf-8")
            r = cli("learn", pid, "--submit", str(f))
            self.assertTrue(r.returncode and why in r.stderr, r.stderr)
        f.write_text(json.dumps({"items": items}), encoding="utf-8")
        self.assertEqual(cli("learn", pid, "--submit", str(f)).returncode, 0)
        self.assertEqual(doc.read_text(encoding="utf-8"), self.RULES, "用户没勾选之前，规则文档一个字都不能动")
        L = self.web(pid, "/studio/api/learn")[1]["items"]
        pick = lambda x, **k: {**{q: x[q] for q in ("id", "title", "rule", "section")}, "swap": bool(x.get("replaces")), **k}
        code, r = web(do="save", items=[pick(L[0], rule="上大字前先量宽度"), pick(L[1]), pick(L[2])])
        self.assertEqual((code, r["done"], r["fails"]), (200, 3, {}))
        t = doc.read_text(encoding="utf-8")
        self.assertRegex(t, r"（用户 [\d-]+ 从成片沉淀）\n- \*\*大字先量宽\*\*：上大字前先量宽度（用户 [\d-]+ 从成片沉淀）\n\n### 5.3.1")
        self.assertRegex(t, r"- 旧规则一\n- \*\*换旧的\*\*：停够两秒再走")
        self.assertRegex(t, r"\| 1 \| 2 \|\n\n- \*\*写进表格后")
        self.assertNotIn("慢一点", t)
        self.assertEqual(web(do="save", items=[pick(L[0])])[1]["done"], 0, "写过的不能再写一遍")
        self.assertEqual(len(list((self.tmp / ".studio_rules_bak").glob("*.md"))), 1)
        # 重新整理：没写进去的换新，写进去的留着
        f.write_text(json.dumps({"items": [], "note": "没有新的"}), encoding="utf-8")
        cli("learn", pid, "--submit", str(f))
        self.assertEqual(len(self.web(pid, "/studio/api/learn")[1]["items"]), 3)
        # 后来手改过的不硬撤；其余撤回后和原来一字不差
        doc.write_text(t.replace("上大字前先量宽度", "手改过"), encoding="utf-8")
        self.assertEqual(web(do="undo", id=L[0]["id"])[0], 400)
        doc.write_text(t, encoding="utf-8")
        for x in L:
            self.assertEqual(web(do="undo", id=x["id"])[0], 200)
        self.assertEqual(doc.read_text(encoding="utf-8"), self.RULES)
        # 取消
        web(do="ask")
        web(do="cancel")
        self.assertEqual((self.web(pid, "/studio/api/learn")[1]["st"], studio.project_outbox(pid)), ("ready", None))


if __name__ == "__main__":
    unittest.main(verbosity=2)
