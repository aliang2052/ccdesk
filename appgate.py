"""独立的 App 入口。只有这里接受回环 Host，转发端没有 HTTP 身份。"""
import base64
import hashlib
import os
import re
import secrets
import ssl
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import osapi
import remote

WIN = sys.platform == "win32"
_WIN_VERIFY_OK = (b"verify OK", b"Certificate request self-signature verify OK")


def _run(*args, data=b"", cwd=None, verify=False):
    if WIN:
        import phone
        try:
            exe = phone._win_openssl()
        except phone.Problem:
            raise ValueError("证书操作失败") from None
        env = dict(os.environ, MSYS_NO_PATHCONV="1", MSYS2_ARG_CONV_EXCL="*")
        work = cwd if cwd is not None else (phone.DIR if phone.DIR.is_dir() else Path(__file__).resolve().parent)

        def go(sent):
            return subprocess.run([exe, *map(str, args)], input=sent, env=env,
                                  capture_output=True, timeout=8, cwd=work, **osapi.nowindow_kw())
        r = go(data)
        said = r.stderr.strip()
        if r.returncode or (verify and said and said not in _WIN_VERIFY_OK):
            raise ValueError("证书操作失败")
        # Git 自带的 OpenSSL 4 验签通过时不出声，旧版验签失败却可能返回 0：没出声就拿改坏的再验一次，确认它真会拒绝。
        if verify and not said and not go(_tampered(data)).returncode:
            raise ValueError("证书操作失败")
        return r.stdout
    r = subprocess.run(["/usr/bin/openssl", *map(str, args)], input=data,
                       capture_output=True, timeout=8, cwd=cwd)
    # LibreSSL 验签失败时也可能返回 0。
    if r.returncode or (verify and r.stderr.strip() != b"verify OK"):
        raise ValueError("证书操作失败")
    return r.stdout


def _tampered(pem):
    """把请求末尾（签名的最后一字节）改一位。"""
    body = pem.split(b"REQUEST-----")[1].split(b"-----END")[0] if pem.count(b"REQUEST-----") == 2 else b""
    raw = bytearray(base64.b64decode(b"".join(body.split()), validate=True))
    if not raw:
        raise ValueError("证书操作失败")
    raw[-1] ^= 1
    return b"-----BEGIN CERTIFICATE REQUEST-----\n" + base64.encodebytes(raw) + b"-----END CERTIFICATE REQUEST-----\n"


def csr_pin(csr):
    if not isinstance(csr, str) or len(csr) > 2048 or not re.fullmatch(
            r"-----BEGIN CERTIFICATE REQUEST-----\r?\n[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE REQUEST-----\s*", csr, re.ASCII):
        raise ValueError
    pub = _run("req", "-verify", "-pubkey", "-noout", data=csr.encode(), verify=True)
    der = _p256(_run("pkey", "-pubin", "-outform", "DER", data=pub))
    return remote.encode(hashlib.sha256(der).digest())


def _p256(der):
    # id-ecPublicKey + prime256v1，未压缩的 65 字节点。
    if len(der) != 91 or not der.startswith(bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004")):
        raise ValueError
    return der


def _decode(text):
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,122}", text):
        raise ValueError
    raw = base64.urlsafe_b64decode(text + "===")
    if remote.encode(raw) != text:
        raise ValueError
    return raw


def verify(key, sig, message):
    der, signature = _p256(_decode(key)), _decode(sig)
    if not 8 <= len(signature) <= 72:
        raise ValueError
    if WIN:
        # Windows 上打开着的临时文件别的程序读不了，写完关掉再交给 openssl。
        with tempfile.TemporaryDirectory() as work:
            for name, data in (("pub", der), ("sig", signature)):
                (Path(work) / name).write_bytes(data)
            out = _run("dgst", "-sha256", "-keyform", "DER", "-verify", "pub", "-signature", "sig",
                       data=message.encode(), cwd=work)
        if out.strip() != b"Verified OK":
            raise ValueError
        return
    with tempfile.NamedTemporaryFile() as pub, tempfile.NamedTemporaryFile() as proof:
        for f, data in ((pub, der), (proof, signature)):
            os.fchmod(f.fileno(), 0o600)
            f.write(data)
            f.flush()
        out = _run("dgst", "-sha256", "-keyform", "DER", "-verify", pub.name,
                   "-signature", proof.name, data=message.encode())
        if out.strip() != b"Verified OK":
            raise ValueError


def sas(code, *pins):
    digest = hashlib.sha256("|".join(("ccdesk-sas", code, *pins)).encode()).digest()
    return f"{int.from_bytes(digest[:4], 'big') % 1000000:06d}"


def _identity(folder, name, extensions, days):
    folder = Path(folder)
    cert, key = folder / (name + ".crt"), folder / (name + ".key")
    if cert.exists() and not key.exists():
        raise ValueError("密钥缺失")
    if WIN:
        import phone
        if not osapi.win_plain(folder, fixed=True):
            raise ValueError("证书目录无效")
        changed = False
        if not key.exists() or not cert.exists():
            try:
                phone._private_dir(folder)
            except phone.Problem:
                raise ValueError("无法保护证书目录") from None
        if not key.exists():
            remote.atomic(key, _run("ecparam", "-name", "prime256v1", "-genkey", "-noout", cwd=folder))
            changed = True
        if not cert.exists():
            with tempfile.TemporaryDirectory(dir=folder) as work:
                cfg = Path(work) / "req.cnf"
                cfg.write_text("[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=v3\n"
                               f"[dn]\nCN=CCDesk {name}\n[v3]\n{extensions}\n", encoding="utf-8", newline="\n")
                remote.atomic(cert, _run("req", "-new", "-x509", "-sha256", "-days", days,
                                         "-key", "../" + key.name, "-config", "req.cnf", cwd=work))
            changed = True
        if changed:
            try:
                phone._private_dir(folder)
            except phone.Problem:
                raise ValueError("无法保护证书目录") from None
        return cert, key
    if not key.exists():
        remote.atomic(key, _run("ecparam", "-name", "prime256v1", "-genkey", "-noout"))
    os.chmod(key, 0o600)
    if not cert.exists():
        with tempfile.TemporaryDirectory(dir=folder) as work:
            cfg = Path(work) / "req.cnf"
            cfg.write_text("[req]\nprompt=no\ndistinguished_name=dn\nx509_extensions=v3\n"
                           f"[dn]\nCN=CCDesk {name}\n[v3]\n{extensions}\n")
            remote.atomic(cert, _run("req", "-new", "-x509", "-sha256", "-days", days,
                                     "-key", key, "-config", cfg))
    os.chmod(cert, 0o600)
    return cert, key


def identity(folder):
    ca, _ = _identity(folder, "ca", "basicConstraints=critical,CA:TRUE,pathlen:0\n"
                      "keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash", 7300)
    cert, key = _identity(folder, "app", "basicConstraints=critical,CA:FALSE\n"
                          "keyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n"
                          "subjectAltName=IP:127.0.0.1", 3650)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_3
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.num_tickets = 0
    ctx.options |= ssl.OP_NO_TICKET
    ctx.load_cert_chain(cert, key)
    ctx.load_verify_locations(cafile=ca)
    return ctx, cert


def issue(folder, csr):
    # ca -subj 覆盖请求者给的名字，不复制任何扩展；临时签发库每次独立。
    if WIN and not osapi.win_plain(Path(folder), fixed=True):
        raise ValueError("证书目录无效")
    with tempfile.TemporaryDirectory(dir=folder) as work:
        tmp = Path(work)
        kw = {"encoding": "utf-8", "newline": "\n"} if WIN else {}
        (tmp / "serial").write_text("01" + secrets.token_hex(18) + "\n", **kw)
        (tmp / "index").touch()
        (tmp / "ca.cnf").write_text("""[ca]
default_ca=local
[local]
database=index
serial=serial
new_certs_dir=.
certificate=../ca.crt
private_key=../ca.key
default_md=sha256
default_days=1825
policy=subject
x509_extensions=client
copy_extensions=none
[subject]
commonName=supplied
[client]
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=clientAuth
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid
""", **kw)
        (tmp / "device.csr").write_text(csr.replace("\r\n", "\n") if WIN else csr, **kw)
        out = _run("ca", "-in", "device.csr", "-batch", "-notext", "-config", "ca.cnf", "-subj", "/CN=CCDesk Device",
                   cwd=work).decode()
        return out.replace("\r\n", "\n") if WIN else out


def start(handler, port):
    import phone
    ctx, cert = identity(phone._ensure_dir())
    st = cert.stat()
    pin = phone._fingerprint(cert, st.st_ino, st.st_mtime_ns)

    class AppHandler(phone.make_handler(handler)):
        is_app = True
        protocol_version = "HTTP/1.1"

        def _host_ok(self):
            m = re.fullmatch(r"127\.0\.0\.1:([1-9][0-9]{0,4})", self.headers.get("Host", ""))
            return bool(m and int(m[1]) <= 65535 and len(self.headers.get_all("Host")) == 1)

        def _origin_ok(self, required=False):
            origins = self.headers.get_all("Origin", [])
            return (not required and not origins) or origins == ["https://" + self.headers.get("Host", "")]

        def cert_hash(self):
            return hashlib.sha256(self.connection.getpeercert(binary_form=True)).hexdigest()

    class AppServer(phone.PhoneServer):
        is_app = True

        def sync_cert(self, force=False):
            return False

    srv = AppServer((phone.BIND, port), AppHandler, ctx, None)
    srv.pin = pin
    try:
        threading.Thread(target=srv.serve_forever, args=(.1,), name="phone-app", daemon=True).start()
    except RuntimeError:
        srv.server_close()
        raise
    return srv
