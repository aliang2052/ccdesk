"""手机访问的可选 TCP 转发。配置和启停由 phone 的状态锁串行管理。"""
import base64
import hmac
import ipaddress
import json
import os
import random
import re
import ssl
import hashlib
from collections import deque
import select
import socket
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import osapi

WIN = sys.platform == "win32"

MAX_PAIRS = 32
PING = 25
_client = None


class Problem(Exception):
    pass


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode(text, n):
    if isinstance(text, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,43}", text):
        raw = base64.urlsafe_b64decode(text + "===") if len(text) % 4 != 1 else b""
        if len(raw) == n and hmac.compare_digest(encode(raw), text):
            return raw
    raise Problem("密钥或连接信息不正确")


def _address(addr):
    if isinstance(addr, str) and len(addr) <= 261:
        host, _, port = addr.rpartition(":")
        if re.fullmatch(r"[1-9][0-9]{0,4}", port) and int(port) <= 65535:
            if host.startswith("[") and host.endswith("]"):
                try:
                    return str(ipaddress.IPv6Address(host[1:-1])), int(port)
                except ValueError:
                    pass
            elif len(host) <= 253 and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", p)
                                          for p in host.split(".")):
                return host, int(port)
    raise Problem("请填写服务器地址和端口，例如 relay.example.com:8443")


def _config(d):
    _address(d["addr"])
    if d["addr"].split(":")[0].endswith(".invalid"):
        raise Problem("请把连接串里的示例地址换成服务器地址")
    _decode(d["rk"], 32)
    _decode(d["room"], 16)
    _decode(d["tok"], 32)
    if type(d["on"]) is not bool:
        raise Problem("开关设置无效")
    return d


def read(folder):
    folder = Path(folder)
    path = folder / "relay.json"
    if WIN:
        if not path.exists():
            return {}
        try:
            import phone
            if not phone._check_private_dir(folder, ("relay.json",)):
                return {}
            return _config(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError, KeyError, Problem, RecursionError):
            return {}
    try:
        if not path.stat().st_mode & 0o177:
            return _config(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError, KeyError, Problem, RecursionError):
        pass
    return {}


def atomic(path, data):
    if WIN:
        p = Path(path)
        if not osapi.win_plain(p, fixed=True):
            raise Problem("文件路径无效")
        fd, tmp = tempfile.mkstemp(prefix=".new.", dir=p.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            osapi.replace_retry(tmp, p)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return
    fd, tmp = tempfile.mkstemp(prefix=".new.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(fd, 0o600)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _unique(items):
    if len(dict(items)) != len(items):
        raise ValueError
    return dict(items)


def save(folder, body):
    path = folder / "relay.json"
    if body["do"] == "relayclear":
        path.unlink(missing_ok=True)
        return {}
    if "line" in body:
        try:
            if not isinstance(body["line"], str) or len(body["line"]) > 1024:
                raise ValueError
            p = json.loads(body["line"], object_pairs_hook=_unique)
            if set(p) != {"r", "rk", "m", "t"}:
                raise ValueError
            d = dict(addr=p["r"], rk=p["rk"], room=p["m"], tok=p["t"], on=False)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise Problem("连接串不完整，请重新粘贴") from None
    else:
        d = read(folder)
        if not d:
            raise Problem("请先设置转发服务器")
    d["on"] = body.get("on", d["on"])
    if WIN:
        import phone
        try:
            phone._private_dir(folder)
            atomic(path, json.dumps(_config(d)).encode())
            phone._private_dir(folder)
        except phone.Problem as e:
            raise Problem(str(e)) from None
        return d
    atomic(path, json.dumps(_config(d)).encode())
    return d


def public(d):
    state, error = _client.status if _client else ("off", "")
    return dict(set=bool(d), addr=d.get("addr", ""), on=d.get("on", False), state=state, error=error)


def settings(d):
    if d.get("on"):
        return dict(r=d["addr"], rk=d["rk"], m=d["room"])


def _close(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except (OSError, ValueError):
        pass
    sock.close()


def _bridge(peer, local):
    # 同一 TLS 对象只由一个线程使用，每个方向最多积压一块。
    peer.setblocking(False)
    local.setblocking(False)
    buf = {peer: b"", local: b""}
    while True:
        reads = [s for s, dst in ((peer, local), (local, peer)) if not buf[dst]]
        writes = [s for s in buf if buf[s]]
        pending = peer in reads and peer.pending()
        ready, writable, _ = select.select(reads, writes, [], 0 if pending else (1.0 if WIN else None))
        if pending and peer not in ready:
            ready.append(peer)
        for s in writable:
            try:
                buf[s] = buf[s][s.send(buf[s]):]
            except (BlockingIOError, ssl.SSLWantWriteError):
                pass
        for s in ready:
            try:
                data = s.recv(16384)
            except (BlockingIOError, ssl.SSLWantReadError):
                continue
            if not data:
                return
            buf[local if s is peer else peer] = data


def _line(sock, deadline):
    buf = bytearray()
    while len(buf) < 512:
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        sock.settimeout(left)
        b = sock.recv(1)
        if not b:
            raise ConnectionError
        if b == b"\n":
            msg = json.loads(buf.decode(), object_pairs_hook=_unique)
            if isinstance(msg, dict):
                return msg
            break
        buf.extend(b)
    raise Problem("服务器响应不正确")


def _send(sock, msg):
    sock.settimeout(3)
    sock.sendall(json.dumps(msg, separators=(",", ":")).encode() + b"\n")


class Client:
    def __init__(self, cfg, gate, hashes):
        self.cfg = cfg
        self.addr = _address(cfg["addr"])
        self.pin = _decode(cfg["rk"], 32)
        self.gate = gate
        self.hashes = hashes
        self.stop = threading.Event()
        self.cleared = threading.Event()
        self.lock = threading.Lock()
        self.sockets = set()
        self.slots = threading.BoundedSemaphore(MAX_PAIRS)
        self.status = ("connecting", "")
        self.wake, self.notify = socket.socketpair()
        self.notify.setblocking(False)

    def update(self, hashes):
        self.hashes = hashes
        try:
            self.notify.send(b"x")
        except OSError:
            pass

    def disconnect(self):
        with self.lock:
            sockets = tuple(self.sockets)
            self.sockets = set()
        for sock in sockets:
            _close(sock)
        if WIN:
            try:
                self.notify.send(b"x")
            except OSError:
                pass

    @contextmanager
    def connect(self, group, cid=None):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        raw = socket.create_connection(self.addr, timeout=5)
        with raw, ctx.wrap_socket(raw, do_handshake_on_connect=False) as sock:
            try:
                self.track(group, sock)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                if WIN:
                    try:
                        sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 20000, 5000))
                    except (AttributeError, OSError):
                        pass
                else:
                    for name, value in (("TCP_KEEPALIVE", 20), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
                        if hasattr(socket, name):
                            sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
                sock.do_handshake()
                if not hmac.compare_digest(hashlib.sha256(sock.getpeercert(True)).digest(), self.pin):
                    raise Problem("服务器证书与连接串不符")
                msg = dict(role="data" if cid else "host", room=self.cfg["room"], tok=self.cfg["tok"])
                if cid:
                    msg["cid"] = cid
                _send(sock, msg)
                ack = _line(sock, time.monotonic() + 5)
                if set(ack) != {"ok"} or ack["ok"] is not True:
                    raise Problem("服务器未确认连接")
                yield sock
            finally:
                with self.lock:
                    group.discard(sock)

    def track(self, group, sock):
        with self.lock:
            if self.stop.is_set() or group is not self.sockets:
                raise ConnectionError
            group.add(sock)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def data(self, group, cid, ip):
        try:
            with self.connect(group, cid) as peer, socket.socket() as local:
                local.bind(("127.0.0.1", 0))
                port = local.getsockname()[1]
                self.track(group, local)
                try:
                    # 目标只取当前 App 监听器，来源仅供记录。
                    self.gate.sources[port] = ip
                    local.settimeout(3)
                    local.connect(("127.0.0.1", self.gate.server_address[1]))
                    _bridge(peer, local)
                finally:
                    self.gate.sources.pop(port, None)
                    with self.lock:
                        group.discard(local)
        except Exception:
            pass
        finally:
            self.slots.release()

    def control(self, group, sock):
        last = sent = time.time()
        recent = deque()
        ids = deque(maxlen=256)
        _send(sock, dict(allow=self.hashes))
        self.status = ("online", "")
        while not self.stop.is_set():
            now = time.time()
            if now - last >= 3 * PING or now < sent - 1:
                raise TimeoutError
            if now - sent >= PING:
                _send(sock, {"ping": 1})
                sent = now
            ready = select.select([sock, self.wake], [], [], 0 if sock.pending() else min(5, sent + PING - now))[0]
            if self.wake in ready:
                self.wake.recv(4096)
                current = self.hashes
                _send(sock, dict(allow=current))
                if not current:
                    self.cleared.set()
                    return
            if sock not in ready and not sock.pending():
                continue
            msg = _line(sock, time.monotonic() + 3)
            last = time.time()
            while recent and recent[0] < last - 1:
                recent.popleft()
            recent.append(last)
            if len(recent) > 64:
                raise Problem("服务器请求过多")
            if msg == {"ping": 1} and type(msg["ping"]) is int:
                continue
            if set(msg) != {"open", "ip"} or not isinstance(msg["ip"], str) or "%" in msg["ip"]:
                raise Problem("服务器响应不正确")
            ip = str(ipaddress.ip_address(msg["ip"]))
            cid = msg["open"]
            _decode(cid, 16)
            if cid in ids or not self.slots.acquire(False):
                raise Problem("服务器请求过多")
            ids.append(cid)
            try:
                threading.Thread(target=self.data, args=(group, cid, ip), daemon=True).start()
            except RuntimeError:
                self.slots.release()
                raise

    def run(self):
        delay = 1
        with self.wake, self.notify:
            while not self.stop.is_set():
                self.status = ("connecting", "")
                online = None
                try:
                    group = self.sockets
                    with self.connect(group) as sock:
                        online = time.monotonic()
                        self.control(group, sock)
                except Problem as e:
                    self.status = ("error", str(e))
                except Exception:
                    self.status = ("error", "请检查连接串和网络")
                finally:
                    self.disconnect()
                if online is not None and time.monotonic() - online >= PING:
                    delay = 1
                self.stop.wait(delay * random.uniform(.85, 1.15))
                delay = min(10, delay * 2)


def restart(cfg=None, gate=None, hashes=None):
    global _client
    if _client:
        if hashes and gate is _client.gate and cfg == _client.cfg:
            _client.update(hashes)
            return
        # 最后一台也要撤销。控制线程独占 TLS 写，失联时不长时间等待。
        if _client.status[0] == "online":
            _client.update([])
            _client.cleared.wait(.1)
        _client.stop.set()
        _client.disconnect()
        _client = None
    if gate and hashes and cfg and cfg.get("on"):
        _client = Client(cfg, gate, hashes)
        try:
            threading.Thread(target=_client.run, name="phone-relay", daemon=True).start()
        except RuntimeError:
            _client.status = ("error", "无法启动连接")
