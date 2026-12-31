"""剪辑引擎按版本锁定：新项目用 v2（整镜、实物花字、本期用纸），老项目留在 v1，换动效面板两边都不丢东西。"""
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
VIS[1] = (c, t) => { FXE.bg('1/bg', c, t); fxT(c, TX('直写字', 1), 960, 860, 120, PG().fg); FXE.text('1/text', c, TX('新引擎', 1), {x: 960, y: 300}, t, .2); if (t > 1) fxReal('撕纸人名条', c, {text: '林默', name: '林默', x: 500, y: 700}, t - 1); if (t > 60) fxScr('几台屏依次亮', c, t - 60, {画: [c => FX.bg.细网格(c)]}); };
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

    def pick_kit(self, g, root):
        """面板里点实物花字、成套花字：能选、能改字、存得下，画面真的变，导出页面也画得出来。"""
        saved = lambda: json.loads((root / "工程" / "edits.json").read_text(encoding="utf-8"))["fx"].get("1", [])
        g.evaluate("renderAt(2)")
        shot = "() => { const d = document.getElementById('c').getContext('2d').getImageData(0, 0, 1920, 1080).data; let h = 0; for (let i = 0; i < d.length; i += 404) h = (h * 31 + d[i]) | 0; return h; }"
        before = g.evaluate(shot)
        for k, n, label, text, key in (("real", "吊牌", "正面", "三块五", "text"), ("set", "扫光·天边刻宋", "文字", "天亮了", "s")):
            g.evaluate("k => FXP.open(1, k)", k)
            fr = g.locator("#fxdlg iframe").element_handle().content_frame()
            fr.wait_for_function("typeof PICK !== 'undefined'", timeout=30000)
            g.wait_for_function("!document.querySelector('#fxdlg').classList.contains('busy')", timeout=30000)
            fr.locator(f'[data-id="{k}/{n}"] .pic').click()
            fr.locator("#params label.f", has=fr.get_by_text(label, exact=True)).locator("input").first.fill(text)
            fr.locator("#ok").click()
            g.wait_for_timeout(1200)
            e = [x for x in saved() if x["k"] == k]
            self.assertEqual([(x["n"], x["o"][key]) for x in e], [(n, text)])
        g.wait_for_function("KIT.ready()", timeout=30000)
        g.evaluate("renderAt(2)")
        self.assertNotEqual(g.evaluate(shot), before)
        self.assertEqual(g.evaluate("FXT.list().filter(q => ['real', 'set'].includes(q.kind)).length"), 2)
        x = g.context.browser.new_page()
        x.goto(g.url.split("?")[0] + "?export=1")
        x.wait_for_function("window.READY || window.LOAD_ERROR", timeout=40000)
        self.assertIsNone(x.evaluate("window.LOAD_ERROR || null"))
        self.assertTrue(x.evaluate("KIT.ready()"))
        x.evaluate("renderAt(2)")
        self.assertEqual(x.evaluate(shot), g.evaluate(shot))
        x.close()
        g.evaluate("EDITOR.change(d => { delete d.fx[1]; })")

    def timeline(self, g):
        """时间轴按镜头记着：只调长相不重扫，改时间的重扫；结果和从头全算一遍一样"""
        r = g.evaluate("""() => {
          const keep = JSON.stringify(ED.doc), norm = () => JSON.stringify(FXT.list()), V = VIS[1]; let n = 0; VIS[1] = (...a) => { n++; return V(...a); };
          const put = o => { ED.doc.fx = {1: [{k: 'text', n: '放大落定', o: {s: '新加的', ...o}}]}; n = 0; const l = norm(), c = n; FXT.reset(); return [c, l === norm()]; };
          put({}); FXT.list(); const look = [put({x: 500, size: 90, glow: {way: '灯箱', k: .6}}), put({x: 700, size: 120})].map(x => x[1]);
          FXT.list(); ED.doc.fx[1][0].o.x = 300; n = 0; FXT.list(); const still = n; ED.doc.fx[1][0].o.rate = 2; n = 0; FXT.list(); const again = n;
          VIS[1] = V; const d = JSON.parse(keep); for (const k in ED.doc) delete ED.doc[k]; Object.assign(ED.doc, d); ED.apply(ED.doc); FXT.reset(); return {look, still, again}; }""")
        self.assertEqual(r["look"], [True, True])
        self.assertEqual(r["still"], 0, "只挪位置不该重扫")
        self.assertGreater(r["again"], 0, "改了快慢要重扫")

    def glow(self, g, root):
        """花字发光：有动效的、直接写的、配好的花字都能亮；调整面板能改；存得住；乱写的存不进"""
        shot = "document.getElementById('c').getContext('2d').getImageData(0, 0, 1920, 1080).data.reduce((a, v, i) => (a + v * (i % 97)) % 1e9, 0)"
        one = lambda js: (g.evaluate("f => EDITOR.change(new Function('d', f))", js), g.evaluate("renderAt(1.9)"), g.evaluate(shot))[2]
        was = one("d.glows = {}")
        seen = {was}
        for way in ("柔光", "灯箱", "背光"):
            seen.add(one(f"FXE.setGlow(d, '直写字', 1, {{way: '{way}'}})"))
        seen.add(one("FXE.setGlow(d, '直写字', 1, {k: .2, r: .6, col: '#FF8800'})"))
        self.assertEqual(len(seen), 5)
        self.assertEqual(one("FXE.setGlow(d, '直写字', 1, {way: ''})"), was)
        self.assertEqual(g.evaluate("Object.keys(ED.doc.glows).length"), 0)
        # 调整面板：点到这句字，选一种光，拉强弱
        g.evaluate("EDITOR.one({type: 'text', id: '直写字', shot: 1})")
        g.get_by_label("发光", exact=True).select_option("灯箱")
        g.get_by_label("多亮 %", exact=True).fill("150")
        g.get_by_label("怎么亮", exact=True).select_option("慢慢亮")
        g.evaluate("EDITOR.one({type: 'text', id: '新引擎', shot: 1})")
        g.get_by_label("发光", exact=True).select_option("柔光")
        g.wait_for_timeout(1500)
        d = json.loads((root / "工程" / "edits.json").read_text(encoding="utf-8"))
        self.assertEqual(d["glows"], {"直写字|1": {"way": "灯箱", "k": 0.6, "move": "慢慢亮"}})
        self.assertEqual([e["o"]["glow"] for e in d["fx"]["1"] if e.get("id") == "1/text"], [{"way": "柔光"}])
        # 换动效面板里新加的花字、成套花字也认；老引擎的项目不出这一项
        base_ = one("d.fx[1] = [{k: 'set', n: '扫光·天边刻宋', o: {s: '天亮了'}}]")
        self.assertNotEqual(one("d.fx[1][0].o.glow = {way: '背光'}"), base_)
        base_ = one("d.fx[1] = [{k: 'text', n: '放大落定', o: {s: '新加的', x: 960, y: 480, size: 150}}]")
        self.assertNotEqual(one("d.fx[1][0].o.glow = {way: '灯箱'}"), base_)
        ok = g.evaluate("EDITOR.api('save', {base: ED.doc.rev, doc: {...ED.doc, glows: {'a|1': {way: '柔光', col: 'red'}}}}).then(() => '存进去了', e => e.message)")
        self.assertIn("发光", ok)
        one("delete d.fx[1]; d.glows = {}")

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
            self.pick_kit(g, new_root)
            self.glow(g, new_root)
            self.timeline(g)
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
            self.assertNotIn("实物花字", shown)
            self.assertNotIn("发光", shown)
            # 面板不认识“划线”：只加一个花字再保存，“划线”还在
            fr.evaluate("""parent.postMessage({type: 'fx-save', fx: [{k: 'bg', n: '细网格', o: {}, id: '1/bg'}, {k: 'text', n: '放大落定', o: {s: '新加的'}}]}, location.origin)""")
            g.wait_for_timeout(1500)
            fx = json.loads((old_root / "工程" / "edits.json").read_text(encoding="utf-8"))["fx"]["1"]
            self.assertEqual(sorted(e["n"] for e in fx), sorted(["细网格", "放大落定", "划线"]))
            b.close()
            self.assertEqual(errs, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
