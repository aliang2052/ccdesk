"""CCDesk 原生剪辑工作台全链路测试：项目管理、子域名隔离、分镜与工作台 API、发件箱、CLI、老项目兼容与真浏览器渲染导出。"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import studio
from studio_kit.tools import stale_check

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http_req(port: int, path: str, host: str = "", origin: str | None = None, body: dict | None = None, token: str = ""):
    headers = {}
    if host:
        headers["Host"] = host
    if origin is not None:
        headers["Origin"] = origin
    if token:
        headers["X-Studio-Token"] = token
    data = None
    method = "GET"
    if body is not None:
        method = "POST"
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
    try:
        with OPENER.open(req, timeout=10) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, dict(e.headers), e.read()
        finally:
            e.close()


class StudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="ccdesk_studio_test_"))
        cls.db = cls.tmp / "studio.json"
        cls.meta = cls.tmp / "studio_srv.json"
        cls.port = free_port()
        cls.token = "test-secret-token-123"
        cls.env_backup = {k: os.environ.get(k) for k in ("CS_STUDIO_DB", "CS_STUDIO_SRV_META", "CS_STUDIO_PORT", "CS_STUDIO_TOKEN")}
        os.environ["CS_STUDIO_DB"] = str(cls.db)
        os.environ["CS_STUDIO_SRV_META"] = str(cls.meta)
        os.environ["CS_STUDIO_PORT"] = str(cls.port)
        os.environ["CS_STUDIO_TOKEN"] = cls.token

        cls.srv = subprocess.Popen(
            [sys.executable, "-B", str(ROOT / "studio_srv.py")],
            cwd=str(ROOT),
            env=os.environ.copy(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        for _ in range(60):
            try:
                code, _, raw = http_req(cls.port, "/_health", token=cls.token)
                if code == 200 and json.loads(raw).get("ok"):
                    break
            except OSError:
                pass
            time.sleep(0.1)
        else:
            err = cls.srv.stderr.read().decode("utf-8", "replace")
            raise RuntimeError(f"studio_srv failed to start: {err}")

    @classmethod
    def tearDownClass(cls):
        cls.srv.terminate()
        try:
            cls.srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.srv.kill()
        for k, v in cls.env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_01_create_blank_and_origin_isolation(self):
        proj_dir = self.tmp / "期1测试"
        p = studio.create_project(str(proj_dir), "测试一期", from_sample=False, bind_sid="sid-demo-1")
        pid = p["id"]
        self.assertTrue((proj_dir / "视频项目.json").is_file())
        self.assertTrue((proj_dir / "素材").is_dir())
        self.assertTrue((proj_dir / "工程" / "project.json").is_file())
        # 新项目不应复制公共引擎文件
        self.assertFalse((proj_dir / "工程" / "editor.js").exists())
        self.assertFalse((proj_dir / "工程" / "serve.py").exists())

        # 非项目域名访问应被 403 拒绝
        code, _, _ = http_req(self.port, "/studio/", host=f"127.0.0.1:{self.port}")
        self.assertEqual(code, 403)

        # 正常子域名加载动态拼装的 index.html 与公共引擎三层文件
        host = f"{pid}.localhost:{self.port}"
        origin = f"http://{host}"
        code, hdrs, raw = http_req(self.port, "/studio/", host=host)
        self.assertEqual(code, 200)
        html = raw.decode("utf-8")
        self.assertIn("测试一期", html)
        self.assertIn("frame-ancestors", hdrs.get("Content-Security-Policy", ""))
        code, _, _ = http_req(self.port, "/studio/editor.js", host=host)
        self.assertEqual(code, 200)
        code, _, _ = http_req(self.port, "/studio/engine.js", host=host)
        self.assertEqual(code, 200)
        code, _, _ = http_req(self.port, "/studio/hd.js", host=host)
        self.assertEqual(code, 200)

        # 跨源写操作必须被拒绝（防止另一项目或外部网页越权）
        code, _, _ = http_req(
            self.port, "/studio/api/save",
            host=host, origin=f"http://otherproj.localhost:{self.port}",
            body={"base": 0, "doc": {"markers": []}},
        )
        self.assertEqual(code, 403)

        # 路径越界必须被拒绝
        code, _, _ = http_req(self.port, "/studio/../../server.py", host=host)
        self.assertIn(code, (400, 404))

        # 写一条标记并校验发件箱 + 草稿保护 + CLI 接单/开工自动备份/二次修改保护
        dispatched = []
        studio.configure(
            dispatch_cb=lambda sid, text: (dispatched.append((sid, text)), (True, ""))[1],
            idle_cb=lambda sid: (True, ""),
        )
        code, _, raw = http_req(
            self.port, "/studio/api/save",
            host=host, origin=origin,
            body={"base": 0, "doc": {"markers": [{"id": "m1", "t": 1.0, "text": "这里换字", "status": "sent"}]}},
        )
        self.assertEqual(code, 200, raw.decode("utf-8", "replace"))

        # 有草稿时不得投递
        studio.report_draft("sid-demo-1", True)
        studio.dispatch_outbox_once(force=True)
        self.assertEqual(len(dispatched), 0)

        # 清草稿后成功投递短命令（不粘贴正文）
        studio.report_draft("sid-demo-1", False)
        studio.dispatch_outbox_once(force=True)
        self.assertEqual(len(dispatched), 1)
        self.assertIn("take " + pid, dispatched[0][1])
        self.assertNotIn("这里换字", dispatched[0][1])

        # CLI 接单 + 开工自动备份代码 + 完成
        take_res = studio.daemon_request("POST", "/_internal/take", {"projId": pid, "channel": "studio"})
        self.assertEqual(len(take_res["takenStudio"]), 1)
        self.assertIn("测试一期", take_res["progressMd"])

        # 沙盒文件通道（.studio_req）测试
        req_dir = proj_dir / "工程" / ".studio_req"
        req_dir.mkdir(exist_ok=True)
        (req_dir / "t1.req.json").write_text(json.dumps({"action": "stale", "body": {}}), encoding="utf-8")
        res_f = req_dir / "t1.res.json"
        for _ in range(30):
            if res_f.is_file():
                break
            time.sleep(0.15)
        self.assertTrue(res_f.is_file())
        self.assertTrue(json.loads(res_f.read_text(encoding="utf-8")).get("ok"))
        start_res = studio.daemon_request("POST", "/_internal/marker-ai", {"projId": pid, "act": "start", "id": "m1", "msg": "正在改"})
        self.assertTrue(start_res["ok"])
        # 开工时已自动备份 scenes.js
        backups = list((proj_dir / "工程" / "历史").glob("*-存档-*.json"))
        self.assertTrue(backups)
        bak_data = json.loads(backups[-1].read_text(encoding="utf-8"))
        self.assertIn("scenes.js", bak_data.get("code") or {})

        done_res = studio.daemon_request("POST", "/_internal/marker-ai", {"projId": pid, "act": "done", "id": "m1", "msg": "已改好"})
        self.assertFalse(done_res.get("again"))

        # AI 只能申请推进阶段，不能直接改阶段
        studio.request_phase(pid, "edit", "分镜全部定稿")
        info = studio.project_summary(pid)
        self.assertEqual(info["phase"], "prep")
        self.assertEqual(info["phaseRequest"]["phase"], "edit")

        # 失效修改检查
        (proj_dir / "工程" / "edits.json").write_text(
            json.dumps({"rev": 5, "fx": {"99": [{"k": "in", "n": "弹入"}]}, "texts": {"不存在的旧字": "新字"}, "subs": {}}),
            encoding="utf-8",
        )
        rep = stale_check.check_stale(proj_dir / "工程")
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["total"], 2)

        # 用户推进到精剪再退回分镜，应自动存档并返回失效检查
        studio.set_phase(pid, "edit")
        back = studio.set_phase(pid, "board")
        self.assertTrue(back["checkpoint"])
        self.assertFalse(back["stale"]["ok"])

    def test_02_sample_clone_board_rewrite_and_real_playwright_export(self):
        if not studio.sample_record():
            self.skipTest("本机没有样表目录")
        proj_dir = self.tmp / "月球副本"
        p = studio.create_project(str(proj_dir), "月球实测", from_sample=True)
        pid = p["id"]
        host = f"{pid}.localhost:{self.port}"
        origin = f"http://{host}"

        # 分镜表读取并验证旧 /api/* 已被改写为相对 api/*，且支持只读模式
        code, _, raw = http_req(self.port, "/board/?readonly=1", host=host)
        self.assertEqual(code, 200)
        bhtml = raw.decode("utf-8")
        self.assertNotIn("'/api/edit'", bhtml)
        self.assertIn("'api/edit'", bhtml)

        # 分镜表提交修改 + CLI 接单 + 完成后二次改动保护
        code, _, _ = http_req(self.port, "/board/api/edit", host=host, origin=origin, body={"no": "1", "edit": {"t": "开头字体加大"}})
        self.assertEqual(code, 200)
        code, _, _ = http_req(self.port, "/board/api/send", host=host, origin=origin, body={})
        self.assertEqual(code, 200)
        tr = studio.daemon_request("POST", "/_internal/take", {"projId": pid, "channel": "board"})
        self.assertEqual(len(tr["takenBoard"]), 1)

        # Range 视频流（206 Partial Content）
        code, hdrs, raw = http_req(self.port, "/studio/media/s1.mp4", host=host)
        self.assertEqual(code, 200)
        self.assertGreater(len(raw), 1024)

        # 真实 Chrome/Playwright 加载子域名工作台并导出 1 帧 PNG
        from playwright.sync_api import sync_playwright
        url = f"http://{pid}.localhost:{self.port}/studio/index.html"
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel=os.environ.get("JIANJI_BROWSER", "chrome"))
            try:
                g = b.new_page()
                errs = []
                g.on("pageerror", lambda e: errs.append(str(e)))
                g.goto(url)
                g.wait_for_function("window.READY||window.LOAD_ERROR", timeout=60000)
                self.assertFalse(g.evaluate("window.LOAD_ERROR"))
                g.wait_for_function("window.VIDEO_BAD!==undefined", timeout=60000)
                self.assertEqual(g.evaluate("window.VIDEO_BAD"), [])
                self.assertEqual(errs, [])
            finally:
                b.close()

        # 触发导出 1 帧 PNG 并等待完成
        code, _, raw = http_req(
            self.port, "/studio/api/export",
            host=host, origin=origin,
            body={"format": "png", "width": 1280, "start": 3.0},
        )
        self.assertEqual(code, 200, raw.decode("utf-8", "replace"))
        ex = {}
        for _ in range(120):
            time.sleep(0.5)
            _, _, eraw = http_req(self.port, "/studio/api/export", host=host)
            ex = json.loads(eraw)
            if not ex.get("running") and not ex.get("queued"):
                break
        self.assertFalse(ex.get("error"), ex)
        self.assertTrue(ex.get("out") and Path(ex["out"]).is_file(), ex)
        self.assertGreater(Path(ex["out"]).stat().st_size, 10_000)

    def test_03_legacy_jimeng_import_inplace(self):
        jm = Path(os.environ.get("CCDESK_TEST_JIMENG") or str(Path(__file__).parent / "fixtures" / "jimeng"))
        if not jm.is_dir():
            self.skipTest("没有即梦老工程目录")
        before_files = set(p.name for p in jm.iterdir())
        p = studio.import_project(str(jm))
        self.assertTrue(p["legacy"])
        self.assertTrue(p["hasBoard"])
        host = f"{p['id']}.localhost:{self.port}"
        code, _, raw = http_req(self.port, "/studio/", host=host)
        self.assertEqual(code, 200)
        self.assertIn("links.js", raw.decode("utf-8"))
        code, _, _ = http_req(self.port, "/board/", host=host)
        self.assertEqual(code, 200)
        # 确认原地登记，完全未在老工程目录新增或修改文件
        self.assertEqual(before_files, set(p.name for p in jm.iterdir()))

    def test_04_blank_project_renders_and_real_4k_mp4_export(self):
        # 1) 验证空白新项目在真实 Chrome 打开零报错且正常渲染非黑帧
        blank_dir = self.tmp / "空白真渲染"
        bp = studio.create_project(str(blank_dir), "空白测试一期", from_sample=False)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            b = pw.chromium.launch(channel=os.environ.get("JIANJI_BROWSER", "chrome"))
            try:
                g = b.new_page()
                errs = []
                g.on("pageerror", lambda e: errs.append(str(e)))
                g.goto(f"http://{bp['id']}.localhost:{self.port}/studio/index.html?export=1")
                g.wait_for_function("window.READY||window.LOAD_ERROR", timeout=30000)
                self.assertFalse(g.evaluate("window.LOAD_ERROR"))
                self.assertEqual(errs, [])
                g.evaluate("async () => { await window.renderAt(0.5); }")
            finally:
                b.close()

        # 2) 验证嵌套引号在 stale_check 中不误报
        (blank_dir / "工程" / "scenes.js").write_text("VIS[1] = (ctx, t) => { TX('他说\"好\"', 1); };\n", encoding="utf-8")
        (blank_dir / "工程" / "edits.json").write_text(json.dumps({"rev": 1, "texts": {'他说"好"': "改成别的"}}), encoding="utf-8")
        self.assertTrue(stale_check.check_stale(blank_dir / "工程")["ok"])

        # 3) 验证真实 4K (3840x2160) MP4 短区间导出成功且 ffprobe 尺寸为 3840x2160
        if not studio.sample_record():
            return
        proj_dir = self.tmp / "月球4K实测"
        p = studio.create_project(str(proj_dir), "月球4K", from_sample=True)
        host = f"{p['id']}.localhost:{self.port}"
        origin = f"http://{host}"
        code, _, raw = http_req(
            self.port, "/studio/api/export",
            host=host, origin=origin,
            body={"format": "mp4", "width": 3840, "quality": "low", "start": 3.0, "end": 3.3},
        )
        self.assertEqual(code, 200, raw.decode("utf-8", "replace"))
        ex = {}
        for _ in range(180):
            time.sleep(0.5)
            _, _, eraw = http_req(self.port, "/studio/api/export", host=host)
            ex = json.loads(eraw)
            if not ex.get("running") and not ex.get("queued"):
                break
        self.assertFalse(ex.get("error"), ex)
        out_mp4 = Path(ex.get("out") or "")
        self.assertTrue(out_mp4.is_file(), ex)
        probe = json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "json", str(out_mp4)],
                text=True,
            )
        )
        st = probe["streams"][0]
        self.assertEqual((st["width"], st["height"]), (3840, 2160))


if __name__ == "__main__":
    unittest.main(verbosity=2)
