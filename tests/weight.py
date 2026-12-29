"""离线测 App 收到的响应正文。按前台轮询次数请求，不计 HTTP 头、TLS 和转发开销。"""
import gzip
import http.client
import json
import os
import random
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from pathlib import Path


def fixture():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import phone
    import server

    class App(phone.make_handler(server.Handler)):
        is_app = True
        protocol_version = "HTTP/1.1"

        def _host_ok(self):
            return True

        def do_GET(self):
            if self.path.split("?")[0] in ("/", "/vendor/xterm.js", "/api/list", "/api/usage", "/api/lib",
                                          "/api/chat", "/api/tasks", "/api/git"):
                return super().do_GET()
            self.send(403, {})

        def do_POST(self):
            self.send(403, {})

        def allowed(self, need_token=True):
            self._device_id = "weight"
            return True

    # 固定语料和时间，保留真实的序列化、压缩、缓存及增量逻辑。
    phone._TOKEN_KEY = bytes(range(32))
    rng = random.Random(17)
    def words(n):
        return "".join(chr(0x4e00 + rng.randrange(1800)) for _ in range(n))

    rows = []
    for i in range(1000):
        ts = datetime(2026, 6, 1) - timedelta(seconds=i * 823)
        rows.append(dict(id=str(uuid.UUID(int=rng.getrandbits(128))), kind="claude", title=words(14),
                         named=False, cwd=f"~/work/p{i%25}", project=f"p{i%25}", intro=words(45),
                         prompt=words(38), reply=words(130), ts=ts.isoformat(), start=(ts-timedelta(seconds=i)).isoformat(),
                         turns=i%50, auto=False, running=False, since=0, bg=False, status="", model="opus",
                         missing=False, web=False, want="", ctx=[i*31, 200000], pin=0, star=0, arch=False,
                         side="", by="", size=i*1327))
    server.listing = lambda *a: dict(rows=rows, trash=[], live=[], lost=[], web=0, unread={}, docs=[], places=[],
                                     sides=[], models=[], latest={}, tasks={}, repos={}, prefs=dict(v=1, set={}))
    c = server.Chat("")
    c.epoch = "test"
    for i in range(800):
        c.add(k="text" if i%2 else "user", text=words(286), ts=rows[i]["ts"], **({} if i%2 else {"images": []}))
    server.tasks_api = lambda sid: {"tasks": [], "run": 0}
    server.gitview.status = lambda *a, **kw: {"repo": False}
    server.ask_card = lambda *a: None
    server.get_chat = lambda *a: c
    server.path_of = lambda *a: "fake"
    server.term.state = lambda sid: {"on": False}
    server.side.of = server.branch.of = lambda sid: None
    server.usage.current = lambda force: {"tools": []}
    server.lib_titles = lambda: {}
    server.library.query = lambda **kw: {"counts": {"all": 0}}

    return App, rows[0]["id"]


def measure():
    App, sid = fixture()
    with ThreadingHTTPServer(("127.0.0.1", 0), App) as srv:
        srv.sources = {}
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        conn = http.client.HTTPConnection(*srv.server_address, timeout=10)
        tags, total = {}, 0
        def get(path, poll="-"):
            nonlocal total
            headers = {"Accept-Encoding": "gzip"}
            if path.split("?")[0] in ("/api/usage", "/api/tasks", "/api/git", "/api/lib"):
                headers["X-Poll"] = poll
            if path in tags:
                headers["If-None-Match"] = tags[path]
            conn.request("GET", path, headers=headers)
            r = conn.getresponse()
            raw = r.read()
            total += len(raw)
            if r.status == 304:
                assert not raw
                return
            assert r.status == 200, (path, raw[:100])
            if r.getheader("ETag"):
                tags[path] = r.getheader("ETag")
            if path.startswith("/api/"):
                return json.loads(gzip.decompress(raw) if r.getheader("Content-Encoding") else raw)

        def report(name):
            nonlocal total
            print(f"{name}  {total:,} B")
            total = 0

        path = "/api/list?q=&d=1"
        v = ""
        for first in (True, False):
            get("/")
            d = get(path + ("&first=1" if first else "&v=" + v))
            usage = get("/api/usage").get("stamp", "")
            get("/api/lib?n=0&noscan=1")
            if first:
                screen = total
                report("首次首屏")
                if "tail" in d:
                    tail = get(path + "&more=" + d["v"])
                    assert len(tail["more"]) == len(d["tail"])
                print(f"首次合计  {screen+total:,} B")
                report("首屏后补齐")
            else:
                report("再次打开")
            dlist = d.get("v", v)
            v = dlist if "tail" in d else ""  # 旧页面重开时没有本地底稿
        chat = "/api/chat?id=" + sid
        d = get(chat + "&epoch=&since=0")
        get("/api/tasks?id=" + sid)
        get("/api/git?dir=~%2Fwork%2Fp0")
        report("打开长对话")
        for _ in range(12):
            get(path + "&v=" + dlist)
        get("/api/usage", usage)
        report("列表静置一分钟")
        for _ in range(20):
            get(chat + f'&epoch={d["epoch"]}&since={d["rev"]}&stamp={d.get("stamp", "")}')
        report("停在对话时每分钟另加")
        get("/vendor/xterm.js")
        report("另开终端的 xterm.js")
        conn.close()
        srv.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        os.environ.update(HOME=home, CS_RULES_HOME=home, CS_PORT="0", CS_PHONE_PORT="0", CS_APP_PORT="0")
        measure()
