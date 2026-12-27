"""Windows 本机通道。地址和密钥只在用户自己的 LocalAppData 中发布。"""
import hmac, json, os, secrets, socket, tempfile, time, zlib
from pathlib import Path

TIMEOUT = 2.0


def path(root, ext):
    base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local"
    return Path(base) / "CCDesk" / f"ccdesk-{zlib.crc32(str(root).encode()):08x}.{ext}"


def lock(path):
    import msvcrt
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return fd
    except OSError:
        os.close(fd)
        return -1


def publish(path, port, key):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"port": port, "token": key.hex()}, f)
        import osapi
        osapi.replace_retry(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def unpublish(path, port, key):
    # 持有 keeper 锁时调用。Windows 上正在读地址的客户端可能暂时阻止删除。
    for delay in (.02, .04, .08, .16, .32, 0):
        try:
            if address(path) == (port, key):
                path.unlink()
            return
        except FileNotFoundError:
            return
        except OSError as e:
            if not delay or not (isinstance(e, PermissionError) or getattr(e, "winerror", 0) in (5, 32, 33)):
                raise
            time.sleep(delay)


def address(path):
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        port, key = d["port"], bytes.fromhex(d["token"])
        if type(port) is int and 0 < port <= 65535 and len(key) == 32:
            return port, key
    except (KeyError, TypeError, ValueError):
        pass
    raise OSError("本机通道已失效")


def listen(path):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "nt":
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        s.bind(("127.0.0.1", 0))
        s.listen(64)
        key = secrets.token_bytes(32)
        publish(path, s.getsockname()[1], key)
        return s, key
    except BaseException:
        s.close()
        raise


def verify(key, challenge, response):
    return hmac.compare_digest(hmac.digest(key, b"C" + challenge, "sha256"), response)


def _read(s, end):
    buf = b""
    while len(buf) < 32:
        s.settimeout(max(0, end - time.monotonic()))
        part = s.recv(32 - len(buf))
        if not part: raise OSError("本机通道已关闭")
        buf += part
    return buf


def proof(key, challenge):
    return hmac.digest(key, b"S" + challenge, "sha256")


def authenticate(s, key):
    challenge = secrets.token_bytes(32)
    try:
        s.settimeout(TIMEOUT)
        s.sendall(challenge)
        if verify(key, challenge, _read(s, time.monotonic() + TIMEOUT)):
            s.sendall(proof(key, challenge))
            s.settimeout(None)
            return True
    except OSError:
        pass
    s.close()
    return False


def connect(path, timeout=None):
    port, key = address(path)
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        limit = TIMEOUT if timeout is None else min(timeout, TIMEOUT)
        end = time.monotonic() + limit
        s.settimeout(limit)
        s.connect(("127.0.0.1", port))
        challenge = _read(s, end)
        s.sendall(hmac.digest(key, b"C" + challenge, "sha256"))
        # 旧端口可能已被别的进程占用，发环境变量前也要验证服务端。
        if not hmac.compare_digest(proof(key, challenge), _read(s, end)):
            raise OSError("本机通道验证失败")
        s.settimeout(timeout)
        return s
    except BaseException:
        s.close()
        raise
