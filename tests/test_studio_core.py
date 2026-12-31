"""剪辑引擎按版本锁定：新项目用 v2（整镜、真材质、本期用纸），老项目留在 v1，换动效面板两边都不丢东西。"""
import json
import os
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import studio
import test_studio as base

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None

WEB = studio.rules_dir() / "02_代码工程模板" / "web"
SCENES_V2 = """
FXE.define({'1/bg': ['细网格', {}], '1/text': ['放大落定', {rate: 1}, {raw: '新引擎'}]});
VIS[1] = (c, t) => { FXE.bg('1/bg', c, t); FXE.text('1/text', c, TX('新引擎', 1), {x: 960, y: 300}, t, .2); if (t > 1) fxReal('撕纸人名条', c, {text: '林默', name: '林默', x: 500, y: 700}, t - 1); if (t > 60) fxScr('几台屏依次亮', c, t - 60, {画: [c => FX.bg.细网格(c)]}); };
window.OWNFX = [];
"""
SCENES_V1 = """
FXE.define({'1/bg': ['细网格', {}], '1/hl': ['划线', {}]});
VIS[1] = (c, t) => { FXE.bg('1/bg', c, t); fxT(c, TX('老引擎', 1), 960, 500, 120, PG().fg); };
window.OWNFX = [];
"""

# 底图质感：每种底图配三种质感都画得出来，和原来的不一样；强弱调到 0 也不报错
MATS = """() => { const x = document.createElement('canvas'), c = x.getContext('2d', {willReadFrequently: true}), bad = [], keep = ED.doc.fx; x.width = 192; x.height = 108;
  const draw = (n, bgp) => { ED.doc.fx = {1: [{k: 'bg', n, o: {bgp}, id: '1/bg'}]}; c.reset(); c.setTransform(.1, 0, 0, .1, 0, 0); FXE.bg('1/bg', c, 1); return c.getImageData(0, 0, 192, 108).data.join(); };
  for (const n in FXE.BGK) { const a = draw(n, {deep: 1.01}); for (const mat of ['哑光', '金属', '玻璃']) try { if (draw(n, {deep: 1.01, mat}) === a) bad.push(n + mat + '没变化'); draw(n, {mat, matk: 0}); } catch (e) { bad.push(n + mat + e.message); } }
  ED.doc.fx = keep; return bad; }"""

# 老电视：镜头里写到 fxScr 就自己读好机器图；每一种都画得出东西，换镜和每种色块质感也不报错
SCREENS = """() => { const x = document.createElement('canvas'), c = x.getContext('2d', {willReadFrequently: true}), bad = []; x.width = 480; x.height = 270;
  const A = c => { c.fillStyle = '#C04030'; c.fillRect(0, 0, 1920, 1080); }, B = c => { c.fillStyle = '#3060C0'; c.fillRect(0, 0, 1920, 1080); };
  const run = (n, f) => { try { c.reset(); c.setTransform(.25, 0, 0, .25, 0, 0); f(); const d = c.getImageData(0, 0, 480, 270).data; if (new Set(Array.from({length: 400}, (_, i) => d.slice(i * 1296, i * 1296 + 3).join())).size < 5) bad.push(n + '是空的'); } catch (e) { bad.push(n + e.message); } };
  if (!SCR_ROOM.监视器) bad.push('机器图没有自动读');
  for (const n in FXSCR) run(n, () => fxScr(n, c, 1.4, {画: [A, B, A], 字: ['5.75倍']}));
  run('笔记本', () => fxScr('推进屏幕', c, 1.4, {机器: '笔记本', 画: [A, B]})); run('花屏换镜', () => scrCut(c, .5, A, B));
  for (const k in SKINS) try { setSkin(k); fxSk(c, PG().ac, [100, 100, 400, 300, 20]); } catch (e) { bad.push(k + e.message); } setSkin(SKIN0); return bad; }"""


class CoreTest(unittest.TestCase):
    setUpClass = classmethod(base.StudioTest.setUpClass.__func__)
    tearDownClass = classmethod(base.StudioTest.tearDownClass.__func__)

    def make(self, name, scenes, core=None):
        root = self.tmp / name
        pid = studio.create_project(str(root), name, from_sample=False, bind_sid="")["id"]
        if core:
            db = json.loads(self.db.read_text(encoding="utf-8"))
            db["projects"][pid]["coreVersion"] = core
            self.db.write_text(json.dumps(db, ensure_ascii=False), encoding="utf-8")
            for f in (root / "视频项目.json", root / "工程" / "project.json"):
                d = json.loads(f.read_text(encoding="utf-8"))
                d["coreVersion"] = core
                f.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        (root / "工程" / "scenes.js").write_text(scenes, encoding="utf-8")
        return pid, root, f"{pid}.localhost:{self.port}"

    def libs(self, host):
        code, _, raw = base.http_req(self.port, "/studio/", host=host)
        self.assertEqual(code, 200)
        html = raw.decode("utf-8")
        return html, re.findall(r'src="lib/(\w+)\.js"', html)

    def test_01_version_lock(self):
        pid, root, host = self.make("新项目", SCENES_V2)
        self.assertEqual(json.loads((root / "视频项目.json").read_text(encoding="utf-8"))["coreVersion"], "v2")
        html, libs = self.libs(host)
        self.assertEqual(libs[-1], "materials")
        self.assertIn("TitleS", html)
        for n in [*libs, "screen"]:
            self.assertEqual(base.http_req(self.port, f"/studio/lib/{n}.js", host=host)[0], 200, n)
        _, _, old = self.make("老项目", SCENES_V1, "v1")
        html, libs = self.libs(old)
        self.assertEqual(libs, ["base", "palettes", "highlight", "easing", "motion", "library"])
        self.assertNotIn("TitleS", html)
        self.assertEqual(base.http_req(self.port, "/studio/lib/looks.js", host=old)[0], 404)
        self.assertNotEqual(base.http_req(self.port, "/studio/lib/material/%2e%2e/%2e%2e/README.md", host=host)[0], 200)

    def test_02_missing_version_stays_v1(self):
        rec = {"id": "x", "title": "x", "root": "/x", "engineDir": "/x", "phase": "edit"}
        import studio_srv
        self.assertNotIn("materials", studio_srv._core_manifest(rec)["libs"])

    @unittest.skipUnless(sync_playwright and (WEB / "material").is_dir(), "没有浏览器组件或规则素材")
    def test_03_browser(self):
        new, new_root, new_host = self.make("新画面", SCENES_V2)
        old, old_root, old_host = self.make("老画面", SCENES_V1, "v1")
        with sync_playwright() as p:
            b = p.chromium.launch(channel="chrome")
            errs = []

            def page(host):
                g = b.new_page(viewport={"width": 1500, "height": 950})
                g.on("pageerror", lambda e: errs.append(str(e)[:300]))
                g.goto(f"http://{host}/studio/")
                g.wait_for_function("window.READY || window.LOAD_ERROR", timeout=40000)
                self.assertIsNone(g.evaluate("window.LOAD_ERROR || null"))
                return g

            g = page(new_host)
            g.evaluate("gndLoad()")
            bad = g.evaluate("""() => { const x = document.createElement('canvas'), c = x.getContext('2d'), bad = []; x.width = 480; x.height = 270;
              for (const n in FX.bg) try { c.reset(); c.setTransform(.25, 0, 0, .25, 0, 0); FX.bg[n](c, 2, {}); } catch (e) { bad.push(n + e.message); }
              for (const n in MIX) try { c.reset(); c.setTransform(.25, 0, 0, .25, 0, 0); fxMix(n, c, 3, {im: {}}); } catch (e) { bad.push(n + e.message); } return bad; }""")
            self.assertEqual(bad, [])
            self.assertEqual(g.evaluate(SCREENS), [])
            self.assertEqual(g.evaluate(MATS), [])
            paper = g.evaluate("Object.keys(PAPERS).find(k => k !== PAPER0)")
            g.evaluate("k => EDITOR.change(d => { d.paper = k; })", paper)
            g.wait_for_timeout(1500)
            self.assertEqual(json.loads((new_root / "工程" / "edits.json").read_text(encoding="utf-8")).get("paper"), paper)
            self.assertEqual(g.evaluate("PAPER"), paper)
            g.evaluate("EDITOR.change(d => { d.skin = '软浮雕'; })")
            g.wait_for_timeout(1500)
            self.assertEqual(json.loads((new_root / "工程" / "edits.json").read_text(encoding="utf-8")).get("skin"), "软浮雕")
            g.reload()
            g.wait_for_function("window.READY || window.LOAD_ERROR", timeout=40000)
            self.assertEqual(g.evaluate("[SKIN, PAPER]"), ["软浮雕", paper])
            g.evaluate("renderAt(2.5)")
            if os.environ.get("SHOT"):
                g.screenshot(path=os.environ["SHOT"])

            g = page(old_host)
            self.assertEqual(g.evaluate("typeof PAPERS"), "undefined")
            self.assertEqual(g.evaluate(MATS), [])
            g.evaluate("FXP.open(1)")
            fr = g.locator("#fxdlg iframe").element_handle().content_frame()
            fr.wait_for_function("typeof FX_USE !== 'undefined'", timeout=30000)
            g.wait_for_function("!document.querySelector('#fxdlg').classList.contains('busy')", timeout=30000)
            shown = fr.evaluate("document.body.innerText")
            gone = g.evaluate("n => !(n in FX_USE.text)", "大字退成标注")
            self.assertTrue(gone)
            self.assertNotIn("大字退成标注", shown)
            # 面板不认识“划线”：只加一个花字再保存，“划线”还在
            fr.evaluate("""parent.postMessage({type: 'fx-save', fx: [{k: 'bg', n: '细网格', o: {}, id: '1/bg'}, {k: 'text', n: '放大落定', o: {s: '新加的'}}]}, location.origin)""")
            g.wait_for_timeout(1500)
            fx = json.loads((old_root / "工程" / "edits.json").read_text(encoding="utf-8"))["fx"]["1"]
            self.assertEqual(sorted(e["n"] for e in fx), sorted(["细网格", "放大落定", "划线"]))
            b.close()
            self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
