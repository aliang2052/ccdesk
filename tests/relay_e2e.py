"""仅用回环地址跑独立 server.py、Go relay 和无身份的手机转接器。"""
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import signal
import shutil
import socket
import ssl
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack

IP = "127.0.0.1"
ROOT = Path(__file__).resolve().parents[1]
CHILD = """
import phone, runpy, term, usage, time, threading, types
import signal
signal.signal(signal.SIGUSR1,lambda *_:print('cpu',time.process_time(),flush=True))
phone.BIND = '127.0.0.1'
phone._lan_source = lambda ip: ip == '127.0.0.1'
phone.addrs = lambda **kw: (['192.168.10.1'], '', 'Mac')
usage.data.update(models_at=time.time(),commands_at=time.time())
# 终端只放固定回放数据，不运行任何命令。
orig = term.of
term.of = lambda sid: types.SimpleNamespace(more=threading.Condition(),base=0,buf=b'ready',size=(80,24),alive=True) if sid=='fixture' else orig(sid)
term.serve_guests = lambda: None
runpy.run_path('server.py',run_name='__main__')
"""


def free():
    with socket.socket() as s:
        s.bind((IP, 0))
        return s.getsockname()[1]


def digest(raw):
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def openssl(*args, data=b""):
    return subprocess.run(["/usr/bin/openssl", *args], input=data, capture_output=True, check=True).stdout


def spki(pem):
    return digest(openssl("pkey", "-pubin", "-outform", "DER", data=pem))


def pin(sock):
    return spki(openssl("x509", "-inform", "DER", "-pubkey", "-noout", data=sock.getpeercert(True)))


def call(port, path, body=None, token="", ctx=None, host=None, expected=None, cookie="", stream=False):
    if ctx:
        c = http.client.HTTPSConnection(IP, port, context=ctx, timeout=6)
        c.connect()
        assert pin(c.sock) == expected
    else:
        c = http.client.HTTPConnection(IP, port, timeout=6)
    headers = {"X-Token": token, "Cookie": cookie}
    if host:
        headers["Host"] = host
    c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
    r = c.getresponse()
    if stream:
        assert r.status == 200 and r.read(5) == b"ready"
        return r
    raw = r.read()
    c.close()
    assert r.status == 200, (path, r.status, raw[:80])
    if path == "/":
        return re.search(rb'const TOKEN="([^"]+)"', raw)[1].decode()
    return json.loads(raw)


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        proc.wait(timeout=8)


def cpu(proc):
    proc.send_signal(signal.SIGUSR1)
    while line := proc.stdout.readline():
        if line.startswith(b"cpu "):
            return float(line.split()[1])
    raise RuntimeError("server stopped")


def exercise(go, measure=False):
    with tempfile.TemporaryDirectory(dir=ROOT / ".tmp") as tmp, ExitStack() as cleanup:
        w = Path(tmp)
        for f in ROOT.glob("*.py"):
            shutil.copy(f, w)
        shutil.copy(ROOT / "index.html", w)
        env = dict(os.environ, HOME=tmp, CS_RULES_HOME=tmp, CS_PORT=str(free()), CS_APP_PORT="0",
                   CS_PHONE_PORT="0", GOPROXY="off", GOTOOLCHAIN="local", GOCACHE=str(ROOT / ".tmp/go-cache"),
                   TMPDIR=tmp, GOTELEMETRY="off", CGO_ENABLED="0")
        binary = w / "relay"
        subprocess.run([go, "build", "-o", binary, "."], cwd=ROOT / "relay", env=env, check=True)
        addr = (IP, free())
        line = subprocess.check_output([binary, "init", "-c", "config", "-listen", "%s:%d" % addr], cwd=w, text=True)
        relay = subprocess.Popen([binary, "-c", "config"], cwd=w, stderr=subprocess.PIPE)
        cleanup.callback(stop, relay)
        server = subprocess.Popen([sys.executable, "-c", CHILD], cwd=w, env=env, stdout=subprocess.PIPE)
        cleanup.callback(stop, server)
        local = int(env["CS_PORT"])
        for _ in range(100):
            try:
                token = call(local, "/")
                break
            except ConnectionError:
                time.sleep(.05)
        else:
            raise RuntimeError("server not ready")

        def admin(action=None, **fields):
            return call(local, "/api/phone", dict(do=action, **fields) if action else None, token)

        port = admin("on")["port"]
        admin("relay", line=line, on=True, notify=False)
        state = admin("code")
        code, info = state["link"].split("#")[1].split(".")
        qr = json.loads(base64.urlsafe_b64decode(info + "==="))
        assert qr["v"] == 2 and set(qr) == {"v", "a", "n", "k"}
        key = openssl("ecparam", "-genkey", "-name", "prime256v1", "-noout")
        csr = openssl("req", "-new", "-key", "/dev/stdin", "-subj", "/CN=fake", data=key).decode()
        k = spki(openssl("pkey", "-pubout", data=key))
        sas = hashlib.sha256(f"ccdesk-sas|{code}|{qr['k']}|{k}".encode()).digest()

        def pair(path, data):
            return call(port, "/pair/app" + path, data, ctx=ssl._create_unverified_context(),
                        host=qr["a"][0], expected=qr["k"])

        req = pair("", dict(code=code, name="测试机", csr=csr))
        assert admin()["pending"][0]["sas"] == "%06d" % (int.from_bytes(sas[:4], "big") % 1000000)
        assert pair("/wait", req)["state"] == "waiting"
        admin("allow", level="full", id=req["id"])
        device = pair("/wait", req)
        assert pair("/wait", req)["state"] == "expired"
        cfg = device["relay"]
        assert cfg["t"] != json.loads(line)["t"]
        for _ in range(100):
            if admin()["relay"]["state"] == "online":
                break
            time.sleep(.05)
        else:
            raise RuntimeError(admin()["relay"]["error"])
        (w / "client.key").write_bytes(key)
        (w / "client.crt").write_text(device["cert"])
        ctx = ssl._create_unverified_context()
        ctx.load_cert_chain(w / "client.crt", w / "client.key")
        listen = cleanup.enter_context(socket.socket())
        listen.bind((IP, 0))
        listen.listen()
        listen.settimeout(6)
        mobile = listen.getsockname()[1]

        def forward():
            import remote
            with listen.accept()[0] as incoming, socket.create_connection(addr, timeout=6) as raw:
                outer = ssl._create_unverified_context()
                outer.minimum_version = ssl.TLSVersion.TLSv1_3
                with outer.wrap_socket(raw) as s:
                    assert digest(s.getpeercert(True)) == cfg["rk"]
                    s.sendall(json.dumps(dict(role="phone", room=cfg["m"], tok=cfg["t"])).encode() + b"\n")
                    assert s.makefile("rb", buffering=0).readline(512) == b'{"ok":true}\n'
                    try:
                        remote._bridge(s, incoming)
                    except OSError:
                        pass

        def get(path, tok="", via=True, stream=False):
            if via:
                threading.Thread(target=forward, daemon=True).start()
            return call(mobile if via else device["app"], path, token=tok, ctx=ctx,
                        host=f"{IP}:{mobile}", expected=device["ak"], cookie=device["cookie"], stream=stream)

        tok = get("/")
        assert "rows" in get("/api/list", tok)
        assert admin()["devices"][0]["source"] == "外网"
        assert "t" not in get("/api/app/relay", tok)["relay"]
        if measure:
            elapsed = {False: [], True: []}
            for _ in range(12):
                for via in elapsed:
                    start = time.perf_counter()
                    get("/api/list", tok, via)
                    elapsed[via].append(1000 * (time.perf_counter() - start))
            direct, tunnel = map(statistics.median, elapsed.values())
            print(f"list n=12 direct={direct:.2f} ms relay={tunnel:.2f} ms delta={tunnel-direct:.2f} ms", flush=True)
            start = cpu(server)
            time.sleep(60)
            diff = cpu(server) - start
            print(f"idle 60 s cpu={diff:.2f} s ({diff/60:.3%} of one core)", flush=True)
        response = get("/api/term?id=fixture", tok, stream=True)
        then = time.monotonic()
        admin("drop", id=admin()["devices"][0]["id"])
        assert not response.read()
        delay = time.monotonic() - then
        print(f"revoke={delay*1000:.1f} ms", flush=True)
        assert delay < 1
        assert admin()["relay"]["state"] == "off"
        stop(relay)
        logs = relay.stderr.read().decode() + (w / "config").read_text() + (w / "phone/access.jsonl").read_text()
        for secret in (json.loads(line)["t"], cfg["t"], code, device["cookie"], tok):
            assert secret not in logs
        assert relay.returncode == 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    exercise(os.environ["CCD_GO"], True)
