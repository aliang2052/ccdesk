"""剪辑引擎按版本锁定：新项目用 v2（整镜、实物花字、纸张效果），老项目留在 v1，换动效面板两边都不丢东西。"""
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

# 找出跑出边框、被切掉的按钮、输入框和文字（用户 2027-01-01：按钮被挤出右边栏，以后不许再有）
FITS = r"""(sel) => { const out = [], seen = new Set(), vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e); return r.width > 2 && r.height > 2 && s.visibility !== 'hidden' && e.checkVisibility(); };
  for (const root of document.querySelectorAll(sel)) { if (!vis(root)) continue;
    for (const e of root.querySelectorAll('button, input, select, textarea, canvas, label, span, b, p, h3, small, i')) { if (!vis(e) || e.closest('.sr')) continue; const r = e.getBoundingClientRect(), ctl = /BUTTON|INPUT|SELECT|TEXTAREA|CANVAS/.test(e.tagName);
      if (ctl && e.tagName === 'BUTTON' && e.scrollWidth > e.clientWidth + 2 && getComputedStyle(e).textOverflow !== 'ellipsis') out.push(['按钮里的字被切', e]);
      for (let p = e.parentElement; p; p = p.parentElement) { const s = getComputedStyle(p), q = p.getBoundingClientRect(), clip = s.overflowX !== 'visible'; if ((clip || p === root) && (r.right > q.right + 1.5 || r.left < q.left - 1.5)) { const scr = /auto|scroll/.test(s.overflowX) && p !== root && p.id !== 'panel' && !ctl; if (!scr && !(s.textOverflow === 'ellipsis' && !ctl)) out.push(['跑出 ' + (p.id || p.className || p.tagName) + ' ' + Math.round(Math.max(r.right - q.right, q.left - r.left)) + 'px', e]); break; } if (p === root) break; } }
    if (root.scrollWidth > root.clientWidth + 1 && getComputedStyle(root).overflowX !== 'visible') out.push(['能左右滚 ' + (root.scrollWidth - root.clientWidth) + 'px', root]); }
  return out.map(([w, e]) => `${w}：${e.tagName.toLowerCase()}${e.id ? '#' + e.id : ''}.${e.className} “${(e.getAttribute('aria-label') || e.textContent || e.value || '').trim().slice(0, 20)}”`).filter(x => !seen.has(x) && seen.add(x)); }"""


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
        # 质感：默认纯色，四种各不一样，能和发光一起用，关掉就回到原样
        faces = {was}
        for mat in ("渐变", "哑光", "金属", "玻璃"):
            faces.add(one(f"FXE.setGlow(d, '直写字', 1, {{mat: '{mat}'}})"))
        faces.add(one("FXE.setGlow(d, '直写字', 1, {matk: 2})"))
        faces.add(one("FXE.setGlow(d, '直写字', 1, {way: '柔光'})"))
        self.assertEqual(len(faces), 7)
        self.assertEqual(g.evaluate("FXE.glow('直写字', 1)"), {"way": "柔光", "mat": "玻璃", "matk": 2})
        one("FXE.setGlow(d, '直写字', 1, {way: ''})")
        self.assertEqual(one("FXE.setGlow(d, '直写字', 1, {mat: ''})"), was)
        self.assertEqual(g.evaluate("Object.keys(ED.doc.glows).length"), 0)
        # 调整面板：点到这句字，选一种光，拉强弱
        g.evaluate("EDITOR.one({type: 'text', id: '直写字', shot: 1})")
        g.get_by_label("发光", exact=True).select_option("灯箱")
        g.get_by_label("多亮 %", exact=True).fill("150")
        g.get_by_label("怎么亮", exact=True).select_option("慢慢亮")
        g.get_by_label("质感", exact=True).select_option("金属")
        g.get_by_label("质感强弱 %", exact=True).fill("150")
        g.evaluate("EDITOR.one({type: 'text', id: '新引擎', shot: 1})")
        g.get_by_label("发光", exact=True).select_option("柔光")
        g.wait_for_timeout(1500)
        d = json.loads((root / "工程" / "edits.json").read_text(encoding="utf-8"))
        self.assertEqual(d["glows"], {"直写字|1": {"way": "灯箱", "k": 0.6, "move": "慢慢亮", "mat": "金属", "matk": 1.5}})
        self.assertEqual([e["o"]["glow"] for e in d["fx"]["1"] if e.get("id") == "1/text"], [{"way": "柔光"}])
        # 改花字窗口：试的时候不动正式的，取消什么都不留，保存才写进去，撤销一次全退回
        one("d.glows = {}")
        body = "JSON.stringify({...ED.doc, rev: 0})"
        keep = g.evaluate(body)
        for save in (False, True):
            g.evaluate("void FONTP.item('直写字', 1)")
            w = g.locator("#fontdlg")
            w.get_by_label("颜色", exact=True).fill("#ff5544")
            w.get_by_label("大小 %", exact=True).fill("150")
            w.get_by_label("左右", exact=True).fill("40")
            w.get_by_label("质感", exact=True).select_option("渐变")
            self.assertEqual(g.evaluate(body), keep)
            w.get_by_text("保存" if save else "取消", exact=True).click()
            w.wait_for(state="detached")
            if not save:
                self.assertEqual(g.evaluate(body), keep)
        self.assertEqual(g.evaluate("FXE.glow('直写字', 1)"), {"ink": "#ff5544", "z": 1.5, "dx": 40, "mat": "渐变"})
        g.evaluate("EDITOR.flush()")
        g.locator("#undo").click()
        self.assertEqual(g.evaluate("JSON.stringify(ED.doc.glows)"), "{}")
        # 换动效面板里新加的花字、成套花字也认；老引擎的项目不出这一项
        base_ = one("d.fx[1] = [{k: 'set', n: '扫光·天边刻宋', o: {s: '天亮了'}}]")
        self.assertNotEqual(one("d.fx[1][0].o.glow = {way: '背光'}"), base_)
        self.assertEqual(one("d.fx[1][0].o.glow = {mat: '金属'}"), base_)      # 扫光自己带光，不吃质感
        self.assertEqual(g.evaluate("[fxFaceOk('set', '扫光·天边刻宋'), fxFaceOk('text', '盖章'), fxFaceOk('text', '放大落定')]"), [False, False, True])
        sets = "Object.keys(MAT_SET).find(n => fxFaceOk('set', n) && !/故障/.test(n))"
        base_ = one(f"d.fx[1] = [{{k: 'set', n: {sets}, o: {{s: '天亮了'}}}}]")
        self.assertNotEqual(one("d.fx[1][0].o.glow = {mat: '金属'}"), base_)
        # 先带质感画过一次，关掉以后不能留在存好的图里
        first = one("d.fx[1] = [{k: 'text', n: '盖章', o: {s: '带过', x: 960, y: 480, size: 150, glow: {mat: '玻璃'}}}]")
        self.assertEqual(one("delete d.fx[1][0].o.glow"), first)
        base_ = one("d.fx[1] = [{k: 'text', n: '放大落定', o: {s: '新加的', x: 960, y: 480, size: 150}}]")
        self.assertNotEqual(one("d.fx[1][0].o.glow = {way: '灯箱'}"), base_)
        self.assertNotEqual(one("d.fx[1][0].o.glow = {mat: '哑光'}"), base_)
        # 加材质：勾上就换成纸的选项，质感和发光让开；取消勾选回到原样
        plain = one("delete d.fx[1]; d.glows = {}")
        glass = one("FXE.setGlow(d, '直写字', 1, {mat: '玻璃', way: '柔光'})")
        g.evaluate("void FONTP.item('直写字', 1)")
        w = g.locator("#fontdlg")
        w.get_by_label("加材质").check()
        self.assertEqual(w.get_by_label("质感", exact=True).count() + w.get_by_label("发光", exact=True).count(), 0)
        w.get_by_role("button", name="牛皮包装纸").click()
        w.get_by_label("纸边", exact=True).select_option("裁齐")
        w.get_by_text("保存", exact=True).click()
        w.wait_for(state="detached")
        self.assertEqual(g.evaluate("FXE.glow('直写字', 1)"), {"way": "柔光", "mat": "玻璃", "pap": "牛皮包装纸", "cut": "裁齐"})
        self.assertNotIn(one("0"), (plain, glass))
        g.wait_for_timeout(1500)
        d = json.loads((root / "工程" / "edits.json").read_text(encoding="utf-8"))
        self.assertEqual(d["glows"]["直写字|1"].get("pap"), "牛皮包装纸")
        self.assertEqual(one("FXE.setGlow(d, '直写字', 1, {pap: ''})"), glass)
        one("d.glows = {}")
        # 在小画面上点哪里，字的正中就到哪里（直接写的字、动效花字都行）
        for raw, got in (("直写字", "(r => [r.dx, r.dy])(FXE.glow('直写字', 1) || {})"), ("新引擎", "(r => [r.x, r.y])(FXE.list(1).find(x => x.raw === '新引擎').o)")):
            g.evaluate("t => void FONTP.item(t, 1)", raw)
            w.get_by_role("slider", name="左右", exact=True).wait_for()
            g.wait_for_timeout(1000)
            cv = w.locator(".fview canvas")
            r = cv.bounding_box()
            spots = []
            for fx, fy in ((0.3, 0.3), (0.6, 0.5)):
                cv.click(position={"x": r["width"] * fx, "y": r["height"] * fy})
                spots.append([float(w.get_by_role("slider", name=n, exact=True).input_value()) for n in ("左右", "上下")])
            self.assertAlmostEqual(spots[1][0] - spots[0][0], 576, delta=12, msg=raw)
            self.assertAlmostEqual(spots[1][1] - spots[0][1], 216, delta=12, msg=raw)
            w.get_by_text("保存", exact=True).click()
            w.wait_for(state="detached")
            self.assertTrue(all(isinstance(v, (int, float)) for v in g.evaluate(got)), raw)
            g.evaluate("EDITOR.flush()")
            g.locator("#undo").click()
        for n in g.evaluate("FX_COL_NO"):
            base_ = one(f"d.fx[1] = [{{k: 'text', n: '{n}', o: {{s: '天亮|了', x: 960, y: 480, size: 150}}}}]")
            self.assertNotEqual(one("d.fx[1][0].o.glow = {pap: '旧书页'}"), base_, n)
            self.assertEqual(one("delete d.fx[1][0].o.glow"), base_, n)
        ok = g.evaluate("EDITOR.api('save', {base: ED.doc.rev, doc: {...ED.doc, glows: {'a|1': {way: '柔光', col: 'red'}}}}).then(() => '存进去了', e => e.message)")
        self.assertIn("发光", ok)
        one("delete d.fx[1]; d.glows = {}")

    def fits(self, g):
        """每一页、每个窗口，换成特别长的文字，宽窄两种窗口，都不能有东西跑出边框"""
        keep = g.evaluate("JSON.stringify([ED.doc.texts, D.shots.map(s => s.text), FONTS.NAMES])")
        g.evaluate("""() => { const L = '这是一句特别特别长的文字用来撑宽面板看按钮会不会被挤出去ABCDEFGHIJKLMNOPQRSTUVWXYZ'; D.shots.forEach(s => s.text = L + L);
          ED.list.forEach(q => { ED.doc.texts[q.text] = L.slice(0, 60); }); for (const k in FONTS.NAMES) FONTS.NAMES[k] = '名字特别长的字体' + k.repeat(4); }""")
        size, bad = g.viewport_size, []
        for w in (1500, 820):
            g.set_viewport_size({"width": w, "height": 900})
            for js in ["EDITOR.show('marks')", "EDITOR.show('ver')", "EDITOR.show('learn')", "EDITOR.show('bgm')", *(f"EDITOR.par('{k}')" for k in ("one", "fx", "subs", "texts", "colors", "audio"))]:
                g.evaluate(f"() => {{ {js}; }}")
                g.wait_for_timeout(100)
                bad += [f"{w} {js} {x}" for x in g.evaluate(FITS, "#top, #side, #panel, #meta, #tl")]
            g.evaluate("void FONTP.item('直写字', 1)")
            g.locator("#fontdlg").get_by_label("加材质").check()
            bad += [f"{w} 改花字 {x}" for x in g.evaluate(FITS, "#fontdlg, .fside, .fbody")]
            g.locator("#fontdlg").get_by_text("取消", exact=True).click()
            g.locator("#fontdlg").wait_for(state="detached")
        g.set_viewport_size(size)
        g.evaluate("k => { const [t, s, n] = JSON.parse(k); ED.doc.texts = t; D.shots.forEach((q, i) => q.text = s[i]); Object.assign(FONTS.NAMES, n); ED.apply(ED.doc); EDITOR.render(); }", keep)
        self.assertEqual(bad, [])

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
            self.fits(g)
            self.timeline(g)
            self.assertEqual(g.evaluate(MATS), [])
            paper = g.evaluate("Object.keys(PAPERS).find(k => k !== PAPER0)")
            # 某一处单独用一种纸，画完（哪怕中途出错）换回本期的
            self.assertEqual(g.evaluate("k => { const a = PAPER, b = fxOnPap(k, () => [PAPER, fxLab().col === PAPERS[k].色]); try { fxOnPap(k, () => { throw 1; }); } catch (e) {} return [...b, PAPER === a]; }", paper), [paper, True, True])
            # 纸张效果选“纯色”：整块一个颜色，没有纸纹；花字加材质里不列它
            self.assertEqual(g.evaluate("""() => { const n = k => fxOnPap(k, () => { const v = document.createElement('canvas'); v.width = 400; v.height = 300; const c = v.getContext('2d'), p = fxLab(); fxCut2(c, {x: 0, y: 0, w: 400, h: 300}, q => q.rect(0, 0, 400, 300), p.col, {料: p.料, 细: p.细, 皱: p.皱});
              const d = c.getImageData(20, 20, 360, 260).data, S = new Set(); for (let i = 0; i < d.length; i += 4) S.add(d[i] << 16 | d[i + 1] << 8 | d[i + 2]); return S.size; }); return [n('纯色'), n('白细纹') > 20, FX_PAPS.includes('纯色'), FX_PAPS.length]; }"""), [1, True, False, 7])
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
