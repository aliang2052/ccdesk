"""剪辑工作台兼容性与对抗验收：老工程原地导入渲染、4K 画布、core/v1 回归、越界读取拦截、导出队列。
全部用独立临时目录、随机端口和临时数据库；老工程只读，测试前后逐个文件核对 mtime_ns。"""
import http.client
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio

JIMENG = Path(os.environ.get("CCDESK_TEST_JIMENG") or str(Path(__file__).parent / "fixtures" / "jimeng"))
PROMO = Path(os.environ.get("CCDESK_TEST_PROMO") or str(Path(__file__).parent / "fixtures" / "promo"))
TOKEN = "compat-test-token"
ENV_KEYS = ("CS_STUDIO_DB", "CS_STUDIO_SRV_META", "CS_STUDIO_PORT", "CS_STUDIO_TOKEN")

# 渲染一帧，返回逻辑尺寸、实际底层像素尺寸（VideoFrame 不受 hd.js 改写影响）和 RGB 均值
RENDER_JS = """async t => {
  await window.renderAt(t);
  const c = document.getElementById('c'), f = new VideoFrame(c, {timestamp: 0}), phys = [f.codedWidth, f.codedHeight]; f.close();
  const d = c.getContext('2d').getImageData(0, 0, 1920, 1080).data; let s = 0;
  for (let i = 0; i < d.length; i += 4) s += d[i] + d[i + 1] + d[i + 2];
  const w = document.getElementById('warn');
  return {logical: [c.width, c.height], phys, mean: s / (d.length / 4 * 3), warn: w && w.style.display === 'block' ? w.textContent : ''};
}"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fingerprint(root: Path) -> dict:
    """整个目录（含子目录本身）的清单、大小和 mtime_ns。"""
    out = {}
    for base, dirs, files in os.walk(root):
        for n in (".", *dirs, *files):
            p = Path(base) / n
            st = p.lstat()
            out[os.path.relpath(p, root)] = (st.st_mtime_ns, st.st_size)
    return out


class CompatTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env_backup = {k: os.environ.get(k) for k in ENV_KEYS}
        cls.addClassCleanup(cls._restore_env)
        cls.tmp = Path(tempfile.mkdtemp(prefix="ccdesk_studio_compat_")).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.tmp, ignore_errors=True)
        cls.port = free_port()
        os.environ.update({
            "CS_STUDIO_DB": str(cls.tmp / "studio.json"),
            "CS_STUDIO_SRV_META": str(cls.tmp / "studio_srv.json"),
            "CS_STUDIO_PORT": str(cls.port),
            "CS_STUDIO_TOKEN": TOKEN,
        })
        cls.log = (cls.tmp / "srv.log").open("w+", encoding="utf-8")
        cls.addClassCleanup(cls.log.close)
        cls.srv = subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "studio_srv.py")],
            cwd=str(ROOT), env=os.environ.copy(), stdout=cls.log, stderr=cls.log,
        )
        cls.addClassCleanup(cls._stop_srv)
        for _ in range(100):
            try:
                if cls.raw("GET", "/_health", {"X-Studio-Token": TOKEN})[0] == 200:
                    return
            except OSError:
                pass
            if cls.srv.poll() is not None:
                break
            time.sleep(0.1)
        raise RuntimeError("studio_srv 启动失败：" + (cls.tmp / "srv.log").read_text(encoding="utf-8")[-2000:])

    @classmethod
    def _restore_env(cls):
        for k, v in cls.env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    @classmethod
    def _stop_srv(cls):
        cls.srv.terminate()
        try:
            cls.srv.wait(timeout=8)
        except subprocess.TimeoutExpired:
            cls.srv.kill()
            cls.srv.wait()

    # ───────── 请求工具 ─────────

    @classmethod
    def raw(cls, method: str, path: str, headers: dict, body: bytes | None = None) -> tuple[int, bytes]:
        """原样发出路径和请求头：http.client 不会替我们归一化 ../，也不走系统代理。"""
        c = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=30)
        try:
            c.request(method, path, body, headers)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def host(self, pid: str) -> str:
        return f"{pid}.localhost:{self.port}"

    def get(self, pid: str, path: str, **headers) -> tuple[int, bytes]:
        return self.raw("GET", path, {"Host": self.host(pid), **headers})

    def post(self, pid: str, path: str, body: dict, origin: str | None = "same") -> tuple[int, dict]:
        h = {"Host": self.host(pid), "Content-Type": "application/json"}
        if origin is not None:
            h["Origin"] = f"http://{self.host(pid)}" if origin == "same" else origin
        code, raw = self.raw("POST", path, h, json.dumps(body, ensure_ascii=False).encode("utf-8"))
        return code, json.loads(raw)

    def sample_project(self, name: str) -> tuple[str, Path]:
        try:
            p = studio.create_project(str(self.tmp / name), name, from_sample=True)
        except studio.Problem as e:
            self.skipTest(f"本机没有样表：{e}")
        return p["id"], Path(p["engineDir"])

    def browser(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("没有安装 playwright")
        pw = sync_playwright().start()
        self.addCleanup(pw.stop)
        b = pw.chromium.launch(channel=os.environ.get("JIANJI_BROWSER", "chrome"))
        self.addCleanup(b.close)
        return b

    def open_page(self, b, pid: str, query: str):
        page = b.new_page(viewport={"width": 1280, "height": 720})
        page.errs = []
        page.reqs = []
        page.on("pageerror", lambda e: page.errs.append(str(e)))
        page.on("request", lambda r: page.reqs.append(r.url))
        page.goto(f"http://{self.host(pid)}/studio/index.html?{query}")
        page.wait_for_function("window.READY || window.LOAD_ERROR", timeout=120_000)
        return page

    def assert_renders(self, page, t: float, phys: list[int]) -> dict:
        self.assertIsNone(page.evaluate("window.LOAD_ERROR || null"))
        self.assertTrue(page.evaluate("window.READY === true"))
        r = page.evaluate(RENDER_JS, t)
        self.assertEqual(page.errs, [])
        self.assertEqual(r["warn"], "")
        self.assertEqual(r["logical"], [1920, 1080])
        self.assertEqual(r["phys"], phys)
        self.assertGreater(r["mean"], 2, "画面是全黑的")
        return r

    # ───────── 用例 1：老工程 ─────────

    def _legacy(self, src: Path):
        if not src.is_dir():
            self.skipTest(f"本机没有这个老工程：{src}")
        before = fingerprint(src)
        p = studio.import_project(str(src))
        # 根目录可能是工程的上一级，那里也不能多出或改动文件
        root = Path(p["root"])
        top = {f.name: f.lstat().st_mtime_ns for f in root.iterdir()}
        try:
            self.assertTrue(p["legacy"])
            self.assertEqual(Path(p["engineDir"]), src.resolve())
            page = self.open_page(self.browser(), p["id"], "export=1")
            self.assert_renders(page, 1.0, [1920, 1080])
            time.sleep(2)  # 等后台扫描线程至少跑过一轮
        finally:
            studio.remove_project(p["id"])
        after = fingerprint(src)
        changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
        self.assertEqual(changed, [], "老工程目录被改动了")
        self.assertEqual({f.name: f.lstat().st_mtime_ns for f in root.iterdir()}, top, "老工程的上级目录被改动了")

    def test_01_legacy_jimeng_renders_and_untouched(self):
        self._legacy(JIMENG)

    def test_02_legacy_promo_renders_and_untouched(self):
        self._legacy(PROMO)

    # ───────── 用例 2：4K 画布 ─────────

    def test_03_hd_canvas_is_real_4k(self):
        pid, _ = self.sample_project("四K样")
        b = self.browser()
        lo = self.assert_renders(self.open_page(b, pid, "export=1"), 1.0, [1920, 1080])
        page = self.open_page(b, pid, "export=1&hd=1")
        hi = self.assert_renders(page, 1.0, [3840, 2160])
        # 4K 只是更细，构图和亮度要和 1080p 一致（没放大对的话会只画满左上角四分之一）
        self.assertLess(abs(hi["mean"] - lo["mean"]), 3)
        size = page.evaluate("""async () => { const i = new Image(); i.src = document.getElementById('c').toDataURL('image/png'); await i.decode(); return [i.naturalWidth, i.naturalHeight]; }""")
        self.assertEqual(size, [3840, 2160])

    # ───────── core/v1 审计修复的回归 ─────────

    def test_04_core_quotes_snapshot_pre_and_fonts(self):
        pid, eng = self.sample_project("核心回归")
        sf = eng / "scenes.js"
        live = sf.read_text(encoding="utf-8")
        sf.write_text(live + '\n// TX("双引号花字", 1, 2) TX(\'单引号花字\', 3)\n', encoding="utf-8")
        # data.js 没写 PRE 时不能算出 NaN（整片只剩底色）
        df = eng / "data.js"
        data = df.read_text(encoding="utf-8")
        self.assertIn('"PRE": 0, ', data)
        df.write_text(data.replace('"PRE": 0, ', ""), encoding="utf-8")
        # 手工造一份导出快照：里面的 scenes.js 和现在的不同
        snap = "20260101-000000"
        job = eng / ".export" / snap
        job.mkdir(parents=True)
        (job / "edits.json").write_text("{}", encoding="utf-8")
        (job / "scenes.js").write_text(live + "\n// TX('快照里的字', 1)\n", encoding="utf-8")

        b = self.browser()
        page = self.open_page(b, pid, "export=1")
        self.assert_renders(page, 1.0, [1920, 1080])
        self.assertTrue(page.evaluate("Number.isFinite(PRE) && !!shotAt(1)"))
        texts = {x["text"]: x["shots"] for x in page.evaluate("ED.list")}
        self.assertEqual(texts.get("双引号花字"), [1, 2])
        self.assertEqual(texts.get("单引号花字"), [3])
        self.assertIn("双引号花字|1,2", page.evaluate("FONTS.items().map(q => q.key)"))

        page = self.open_page(b, pid, f"export=1&snap={snap}")
        texts = {x["text"] for x in page.evaluate("ED.list")}
        self.assertIn("快照里的字", texts)
        self.assertNotIn("双引号花字", texts)

        # 声明了的字体读坏：导出必须报错，不能悄悄换成系统字体
        page = b.new_page()
        page.route("**/fonts/SmileySans.woff2", lambda r: r.fulfill(status=200, body=b"broken"))
        page.goto(f"http://{self.host(pid)}/studio/index.html?export=1")
        page.wait_for_function("window.READY || window.LOAD_ERROR", timeout=60_000)
        self.assertTrue(page.evaluate("!!window.LOAD_ERROR"))

    # ───────── 用例 3：越界与跨源 ─────────

    def test_05_media_map_cannot_escape_project(self):
        pid, eng = self.sample_project("越界映射")
        secret = self.tmp / "项目外机密.txt"
        secret.write_text("TOP-SECRET-OUTSIDE", encoding="utf-8")
        (eng / "media" / "正常.txt").write_text("INSIDE-OK", encoding="utf-8")
        link = eng / "media" / "软链.txt"
        link.symlink_to(secret)
        bad = {
            "media/a.mp4": "/etc/hosts",
            "media/b.mp4": str(ROOT / "server.py"),
            "media/c.mp4": str(secret),
            "media/d.mp4": "../../项目外机密.txt",
            "media/e.mp4": str(link),
            "media/f.mp4": str(eng / ".." / ".." / "项目外机密.txt"),
        }
        (eng / ".local").mkdir()
        (eng / ".local" / "media.json").write_text(json.dumps({**bad, "media/ok.mp4": "media/正常.txt"}), encoding="utf-8")
        # 对照：映射机制确实在工作，下面的拒绝才有意义
        code, body = self.get(pid, "/studio/media/ok.mp4")
        self.assertEqual((code, body), (200, b"INSIDE-OK"))
        for rel, target in bad.items():
            for extra in ({}, {"Range": "bytes=0-20"}):
                with self.subTest(target=target, **extra):
                    code, body = self.get(pid, "/studio/" + rel, **extra)
                    self.assertIn(code, (403, 404))
                    self.assertNotIn(b"SECRET", body)
        code, body = self.get(pid, "/studio/" + urllib.parse.quote("media/软链.txt"))
        self.assertIn(code, (400, 403, 404))
        self.assertNotIn(b"SECRET", body)

    def test_06_path_traversal_blocked(self):
        pid, eng = self.sample_project("路径穿越")
        (self.tmp / "server.py").write_text("LEAKED", encoding="utf-8")
        up = "../" * len(eng.parts)
        for path in (
            "/studio/../../server.py",
            "/studio/%2e%2e/%2e%2e/server.py",
            "/studio/..%2f..%2fserver.py",
            "/studio/media/../../../server.py",
            "/studio/lib/../../../../../server.py",
            "/studio/fonts/../../../server.py",
            "/studio/..%5c..%5cserver.py",
            "/studio//etc/hosts",
            "/studio/%2fetc/hosts",
            f"/studio/{up}etc/hosts",
            "/studio/index.html/../../../server.py",
            "/board/../../server.py",
            "/studio/.local/media.json",
            "/studio/.export/x/edits.json",
            "/studio/data.js?snap=../../..",
        ):
            with self.subTest(path=path):
                code, body = self.get(pid, path)
                if path.startswith("/studio/data.js"):
                    self.assertEqual((code, body), (200, (eng / "data.js").read_bytes()))
                    continue
                self.assertIn(code, (400, 403, 404))
                self.assertNotIn(b"LEAKED", body)
                self.assertNotIn(b"import ", body)
                self.assertNotIn(b"localhost\n", body)

    def test_07_host_and_origin_isolation(self):
        a, _ = self.sample_project("隔离甲")
        b, _ = self.sample_project("隔离乙")
        self.assertEqual(self.get(a, "/studio/api/state")[0], 200)
        for h in (
            "evil.com", f"127.0.0.1:{self.port}", f"localhost:{self.port}", f"{a}.localhost.evil.com",
            f"evil.{a}.localhost:{self.port}", f"{a}.evil.com:{self.port}", f"{a}.localhost:{self.port}@evil.com", "",
        ):
            with self.subTest(host=h):
                self.assertEqual(self.raw("GET", "/studio/api/state", {"Host": h})[0], 403)
        # 格式合法但没登记的项目
        self.assertEqual(self.get("p" + "0" * 10, "/studio/api/state")[0], 404)
        for o in (
            f"http://{self.host(b)}", "http://evil.com", "null", f"https://{self.host(a)}",
            f"http://{a}.localhost:{self.port + 1}", f"http://{self.host(a)}.evil.com",
        ):
            with self.subTest(origin=o):
                self.assertEqual(self.get(a, "/studio/api/state", Origin=o)[0], 403)
                self.assertEqual(self.post(a, "/studio/api/checkpoint", {"name": "x"}, origin=o)[0], 403)
        self.assertEqual(self.post(a, "/studio/api/checkpoint", {"name": "x"}, origin=None)[0], 403)
        self.assertEqual(self.post(a, "/studio/api/checkpoint", {"name": "x"})[0], 200)
        for tok in ("", "wrong"):
            self.assertEqual(self.raw("GET", "/_internal/status", {"X-Studio-Token": tok, "Host": self.host(a)})[0], 403)

    # ───────── 用例 4：导出队列 ─────────

    def _cancel_until_idle(self, pid: str) -> dict:
        end = time.time() + 40
        while time.time() < end:
            ex = json.loads(self.get(pid, "/studio/api/export")[1])
            if not ex["running"] and not ex["queued"]:
                return ex
            code, r = self.post(pid, "/studio/api/export/cancel", {})
            self.assertEqual((code, r.get("ok")), (200, True))
            time.sleep(0.3)
        self.fail("取消后 40 秒还没停下来")

    def test_08_export_validation_queue_and_cancel(self):
        a, eng = self.sample_project("队列甲")
        b, _ = self.sample_project("队列乙")
        self.addCleanup(self._cancel_until_idle, a)
        self.addCleanup(self._cancel_until_idle, b)
        for bad in (
            {"width": 9999}, {"width": "1920"}, {"width": None}, {"format": "exe"}, {"quality": "max"},
            {"start": 5, "end": 2}, {"start": -1, "end": 2}, {"start": 1}, {"format": "gif"},
            {"format": "gif", "start": 0, "end": 31}, {"format": "zip", "start": 0, "end": 61}, {"format": "png"}, {"name": "///"},
        ):
            with self.subTest(bad=bad):
                code, r = self.post(a, "/studio/api/export", bad)
                self.assertEqual(code, 400)
                self.assertTrue(r["error"])
        self.assertFalse((eng / ".export").exists(), "参数不对时不该留下导出任务目录")

        # 同一项目同时提交两次：恰好一个成功、一个 409
        got = []
        go = threading.Barrier(2)

        def submit():
            go.wait()
            got.append(self.post(a, "/studio/api/export", {"width": 1920, "format": "mp4"}))

        ts = [threading.Thread(target=submit) for _ in range(2)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(sorted(c for c, _ in got), [200, 409])
        ok = next(r for c, r in got if c == 200)
        for k in ("running", "queued", "queuePos", "stage", "pct", "error", "out"):
            self.assertIn(k, ok)
        self.assertTrue(ok["queued"] or ok["running"])
        self.assertEqual(ok["error"], "")

        # 等甲真正占住唯一的槽，乙只能排队，取消乙不影响甲
        end = time.time() + 15
        while not json.loads(self.get(a, "/studio/api/export")[1])["running"]:
            self.assertLess(time.time(), end, "导出一直没有开始")
            time.sleep(0.05)
        code, r = self.post(b, "/studio/api/export", {"width": 1280, "format": "mp4", "start": 0, "end": 1})
        self.assertEqual(code, 200)
        ex = json.loads(self.get(b, "/studio/api/export")[1])
        self.assertEqual((ex["running"], ex["queued"], ex["queuePos"]), (False, True, 1))
        self.assertEqual(self.post(b, "/studio/api/export", {})[0], 409)
        self.assertEqual(self.post(b, "/studio/api/export/cancel", {})[0], 200)
        ex = json.loads(self.get(b, "/studio/api/export")[1])
        self.assertEqual((ex["running"], ex["queued"], ex["error"]), (False, False, "已取消"))
        self.assertTrue(json.loads(self.get(a, "/studio/api/export")[1])["running"])

        ex = self._cancel_until_idle(a)
        self.assertEqual((ex["error"], ex["out"]), ("已取消", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
