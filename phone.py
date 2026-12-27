"""手机局域网加密访问：私有地址发现、自签名证书管理、HTTPS 监听、扫码配对与设备权限控制。仅用标准库 + /usr/bin/openssl。"""
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import sys
import subprocess
import tempfile
import threading
import time
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

import look
import qr
import osapi

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
DIR = HERE / "phone"
OPENSSL = "/usr/bin/openssl"
PAIR_TTL = 300
MAX_FAILS = 10
COOKIE_NAME = "__Host-ccphone"
COOKIE_AGE = 400 * 86400
ADDR_TTL = 15.0
CERT_DAYS = 800
CERT_RENEW = 30 * 86400
HANDSHAKE_TIMEOUT = 10.0
UNAUTH_TIMEOUT = 10.0
UNAUTH_TOTAL_TIMEOUT = 15.0
MAX_UNAUTH = 64
MAX_UNAUTH_PER_IP = 16
ONLINE_WINDOW = 60.0

_PRIVATE_NETS = (
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.168.0.0/16"),
)

_TOKEN_KEY = secrets.token_bytes(32)
_state_lock = threading.RLock()
_cert_lock = threading.Lock()
_addr_lock = threading.Lock()
_addr_cache = {"at": 0.0, "ips": [], "local": "", "name": ""}
_data_cache = {"path": "", "sig": None, "data": None}
_pair = {"code": "", "exp": 0.0, "fails": 0}
_online = {}  # dev_id -> monotonic timestamp

_server = None
_thread = None
_handler_base = None
_base_port = 47821
_last_error = ""


class Problem(Exception):
    pass


def _data_file():
    return Path(DIR) / "phone.json"


def _key_file():
    return Path(DIR) / "key.pem"


def _cert_file():
    return Path(DIR) / "cert.pem"


def _win_openssl():
    import plat
    roots = []
    try:
        roots.append(Path(plat.resolve(["git.exe"])[0]).parent.parent)
    except OSError:
        pass
    roots.extend(Path(os.environ[k]) / "Git" for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)") if k in os.environ)
    if os.environ.get("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "Programs/Git")
    for root in roots:
        for sub in ("usr/bin/openssl.exe", "mingw64/bin/openssl.exe"):
            if (root / sub).is_file():
                return str(root / sub)
    try:
        return plat.resolve(["openssl.exe"])[0]
    except OSError:
        raise Problem("需要安装 Git for Windows") from None


def _win_ssl(args, timeout=5):
    # 只传相对文件名，避免部分 Git 版本用本地代码页解析中文路径。
    cmd = [_win_openssl(), *[Path(a).name if os.path.isabs(a) else a for a in args]]
    return subprocess.run(cmd, cwd=DIR, stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8",
                          errors="replace", timeout=timeout, **osapi.nowindow_kw())


def _private_dir(p):
    # 提升后新建对象可能归 Administrators，所有者和允许读取密钥的账户要分开检查。
    script = """
$ErrorActionPreference='Stop'
$name='.'
$stage='identity'
try {
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
    $admins='S-1-5-32-544'
    $type=[Security.Principal.SecurityIdentifier]
    $items=@([IO.DirectoryInfo]::new($env:CCDESK_CERT_DIR))
    foreach ($name in $env:CCDESK_CERT_FILES -split ',') {
        if ($name) { $items+=[IO.FileInfo]::new([IO.Path]::Combine($env:CCDESK_CERT_DIR,$name)) }
    }
    foreach ($f in $items) {
        $name=if ($f -is [IO.DirectoryInfo]) { '.' } else { $f.Name }
        $stage='read'
        $owner=$f.GetAccessControl().GetOwner($type).Value
        $stage='owner'
        if ($owner -notin $sid.Value,$admins) { throw 'owner' }
    }
    foreach ($f in $items) {
        $dir=$f -is [IO.DirectoryInfo]
        $name=if ($dir) { '.' } else { $f.Name }
        $flags=if ($dir) { 'OICI' } else { '' }
        $stage='acl'
        $acl=$f.GetAccessControl()
        $owner=$acl.GetOwner($type).Value
        if ($owner -notin $sid.Value,$admins) { $stage='owner'; throw 'owner' }
        $acl.SetSecurityDescriptorSddlForm(('D:P(A;'+$flags+';FA;;;'+$sid.Value+')'),[Security.AccessControl.AccessControlSections]::Access)
        $f.SetAccessControl($acl)
        if ($owner -eq $admins) {
            $stage='set-owner'
            $acl=$f.GetAccessControl()
            $acl.SetOwner($sid)
            try { $f.SetAccessControl($acl) }
            catch [UnauthorizedAccessException] {}
        }
        $stage='verify-owner'
        $check=$f.GetAccessControl()
        if ($check.GetOwner($type).Value -notin $sid.Value,$admins) { throw 'owner' }
        $stage='verify-acl'
        $rules=$check.GetAccessRules($true,$true,$type)
        if (!$check.AreAccessRulesProtected -or $rules.Count -ne 1) { throw 'acl' }
        $stage='verify-rule'
        $rule=$rules[0]
        if ($rule.IdentityReference.Value -ne $sid.Value -or $rule.IsInherited -or
            $rule.AccessControlType -ne 'Allow' -or $rule.FileSystemRights -ne 'FullControl' -or
            $rule.PropagationFlags -ne 'None' -or [int]$rule.InheritanceFlags -ne (3 * [int]$dir)) { throw 'rule' }
    }
    [Console]::Out.WriteLine('ACL OK')
} catch {
    $e=$_.Exception.GetBaseException()
    [Console]::Error.WriteLine(('ACL {0} {1} {2} {3:X8}' -f $name,$stage,$e.GetType().Name,$e.HResult))
    exit 1
}
"""
    try:
        files = []
        for f in (_key_file(), _cert_file(), _data_file()):
            exists = os.path.lexists(f)
            if not osapi.win_plain(f) or exists and (not f.is_file() or f.stat().st_nlink != 1):
                print(f"[phone] 路径或链接无效 {f.name}", file=sys.stderr)
                raise Problem("手机访问文件路径无效")
            if exists:
                files.append(f.name)
        ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        env.update(CCDESK_CERT_DIR=str(p), CCDESK_CERT_FILES=",".join(files))
        r = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", script], cwd=p,
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=10,
                           **osapi.nowindow_kw())
        if r.stdout.strip() != b"ACL OK":
            print("[phone] PowerShell 未确认密钥权限", file=sys.stderr)
            raise Problem("无法保护手机访问密钥")
    except (KeyError, OSError, subprocess.SubprocessError) as e:
        # 只接受脚本约定的诊断字段，不能把命令、环境和原始输出写进日志。
        if isinstance(e, subprocess.CalledProcessError):
            detail = f"PowerShell 退出码 {e.returncode}"
            for line in (e.stderr or b"").splitlines():
                if re.fullmatch(rb"ACL (?:\.|key\.pem|cert\.pem|phone\.json) "
                                rb"(?:identity|read|owner|acl|set-owner|verify-owner|verify-acl|verify-rule) "
                                rb"[A-Za-z]+Exception [0-9A-F]{8}", line):
                    detail += " " + line.decode("ascii")
                    break
        elif isinstance(e, subprocess.TimeoutExpired):
            detail = "PowerShell 超时"
        elif isinstance(e, KeyError):
            detail = "缺少 SystemRoot"
        else:
            detail = f"{type(e).__name__} 错误 {getattr(e, 'winerror', e.errno)}"
        print(f"[phone] 密钥保护失败 {detail}", file=sys.stderr, flush=True)
        raise Problem("无法保护手机访问密钥") from None


def _ensure_dir():
    p = Path(DIR)
    if WIN and not osapi.win_plain(p, fixed=True):
        raise Problem("手机访问目录无效")
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    if WIN:
        _private_dir(p)
        return p
    try:
        os.chmod(p, 0o700)
    except OSError:
        pass
    return p


def _same_text(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    try:
        return secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
    except UnicodeEncodeError:
        return False


def _copy_data(data):
    return {
        "on": bool(data["on"]),
        "devices": [dict(d) for d in data["devices"]],
    }


def _normalize_data(raw):
    if not isinstance(raw, dict):
        return {"on": False, "devices": []}
    on = raw.get("on") is True
    devs = []
    raw_devs = raw.get("devices")
    if isinstance(raw_devs, list):
        seen_ids = set()
        for d in raw_devs:
            if not isinstance(d, dict):
                continue
            did = d.get("id")
            h = d.get("hash")
            name = d.get("name")
            added = d.get("added")
            seen = d.get("seen")
            if (
                isinstance(did, str) and did and "." not in did and did not in seen_ids
                and isinstance(h, str) and len(h) == 64
                and isinstance(name, str)
                and isinstance(added, (int, float)) and not isinstance(added, bool)
                and isinstance(seen, (int, float)) and not isinstance(seen, bool)
            ):
                seen_ids.add(did)
                devs.append({
                    "id": did,
                    "name": _clean_name(name),
                    "hash": h,
                    "added": int(added),
                    "seen": int(seen),
                })
    return {"on": on, "devices": devs}


def _clear_data_cache():
    with _state_lock:
        _data_cache["path"] = ""
        _data_cache["sig"] = None
        _data_cache["data"] = None


def _read():
    target = _data_file()
    path_str = str(target)
    try:
        st = os.stat(target)
    except OSError:
        _clear_data_cache()
        return {"on": False, "devices": []}
    sig = (st.st_mtime_ns, st.st_size, st.st_ino)
    with _state_lock:
        if _data_cache["path"] == path_str and _data_cache["sig"] == sig and _data_cache["data"] is not None:
            return _copy_data(_data_cache["data"])
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        parsed = {"on": False, "devices": []}
    else:
        parsed = _normalize_data(raw)
    with _state_lock:
        try:
            st2 = os.stat(target)
            sig2 = (st2.st_mtime_ns, st2.st_size, st2.st_ino)
        except OSError:
            sig2 = None
        if sig2 == sig:
            _data_cache["path"] = path_str
            _data_cache["sig"] = sig
            _data_cache["data"] = parsed
        return _copy_data(parsed)


def _write(data):
    p = _ensure_dir()
    target = _data_file()
    clean = _normalize_data(data)
    fd, tmp = tempfile.mkstemp(prefix=".phone.", dir=str(p))
    try:
        if not WIN:
            os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        if WIN:
            osapi.replace_retry(tmp, target)
        else:
            os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        st = os.stat(target)
        sig = (st.st_mtime_ns, st.st_size, st.st_ino)
    except OSError:
        sig = None
    with _state_lock:
        if sig is not None:
            _data_cache["path"] = str(target)
            _data_cache["sig"] = sig
            _data_cache["data"] = _copy_data(clean)
        else:
            _data_cache["path"] = ""
            _data_cache["sig"] = None
            _data_cache["data"] = None


def _clean_name(name):
    s = re.sub(r"[\x00-\x1f\x7f]+", " ", str(name or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:40] if s else "手机"


def guess_device_name(ua):
    """从 User-Agent 猜设备名：iPhone、iPad、安卓机型（取得到就用），否则“手机”。"""
    s = str(ua or "")
    if "iPad" in s:
        return "iPad"
    if "iPhone" in s:
        return "iPhone"
    if "Android" in s:
        m = re.search(r"\(([^)]*Android[^)]*)\)", s)
        if m:
            parts = [p.strip() for p in m.group(1).split(";")]
            seen_android = False
            for part in parts:
                if not seen_android:
                    if "Android" in part:
                        seen_android = True
                    continue
                cand = re.sub(r"\s+Build/.*$", "", part).strip()
                if not cand or cand.lower() in ("k", "wv", "mobile", "linux", "u", "android"):
                    continue
                if re.fullmatch(r"[a-z]{2}(?:[-_][a-zA-Z]{2,4})?", cand):
                    continue
                return _clean_name(cand)
    return "手机"


def _is_private_v4(ip_str):
    try:
        ip = ipaddress.IPv4Address(ip_str)
    except ValueError:
        return False
    return any(ip in net for net in _PRIVATE_NETS)


def _ifconfig():
    try:
        r = subprocess.run(["/sbin/ifconfig"], capture_output=True, text=True, timeout=3)
        return r.stdout if r.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _default_iface():
    try:
        r = subprocess.run(["/sbin/route", "-n", "get", "default"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0:
            m = re.search(r"^\s*interface:\s*(\S+)", r.stdout, re.M)
            if m:
                return m.group(1)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def _local_hostname():
    try:
        r = subprocess.run(["/usr/sbin/scutil", "--get", "LocalHostName"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0:
            host = r.stdout.strip()
            if re.fullmatch(r"[A-Za-z0-9-]+", host):
                return f"{host}.local"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return ""


def _computer_name():
    for key in ("ComputerName", "LocalHostName"):
        try:
            r = subprocess.run(["/usr/sbin/scutil", "--get", key], capture_output=True, text=True, timeout=3)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        h = socket.gethostname().strip()
        if h:
            return h
    except OSError:
        pass
    return "这台电脑"


def parse_ifconfig(text, default_iface=""):
    """解析 ifconfig 输出，返回 en* 网卡上的私有 IPv4 列表，默认路由网卡优先。"""
    ifaces = {}
    order = []
    cur = None
    cur_flags = set()
    cur_inactive = False
    cur_ips = []

    def finish():
        if cur and re.fullmatch(r"en\d+", cur) and "UP" in cur_flags and "LOOPBACK" not in cur_flags and not cur_inactive:
            valid = [ip for ip in cur_ips if _is_private_v4(ip)]
            if valid:
                if cur not in ifaces:
                    order.append(cur)
                ifaces[cur] = valid

    for line in (text or "").splitlines():
        m = re.match(r"^([A-Za-z0-9_.-]+):\s+flags=\w+<([^>]*)>", line)
        if m:
            finish()
            cur = m.group(1)
            cur_flags = set(m.group(2).split(","))
            cur_inactive = False
            cur_ips = []
            continue
        if cur is None:
            continue
        if re.match(r"^\s+status:\s*inactive\b", line):
            cur_inactive = True
        m_ip = re.match(r"^\s+inet\s+(\d+\.\d+\.\d+\.\d+)\b", line)
        if m_ip:
            cur_ips.append(m_ip.group(1))
    finish()

    ordered = []
    if default_iface in ifaces:
        ordered.append(default_iface)
    for name in order:
        if name not in ordered:
            ordered.append(name)

    ips = []
    for name in ordered:
        for ip in ifaces[name]:
            if ip not in ips:
                ips.append(ip)
    return ips


def invalidate_addrs():
    with _addr_lock:
        _addr_cache["at"] = 0.0


def addrs(fresh=False):
    """返回 (私有 IPv4 列表, '<LocalHostName>.local', 电脑名)，缓存 15 秒。"""
    now = time.monotonic()
    with _addr_lock:
        if not fresh and _addr_cache["at"] > 0 and now - _addr_cache["at"] < ADDR_TTL:
            return list(_addr_cache["ips"]), _addr_cache["local"], _addr_cache["name"]
    if WIN:
        ips = [ip for ip in osapi.adapter_ips() if _is_private_v4(ip)]
        local = ""
        name = os.environ.get("COMPUTERNAME") or "这台电脑"
    else:
        ips = parse_ifconfig(_ifconfig(), _default_iface())
        local = _local_hostname()
        name = _computer_name()
    with _addr_lock:
        _addr_cache.update(at=time.monotonic(), ips=ips, local=local, name=name)
    return list(ips), local, name


def allowed_hosts(port_num):
    ips, local, _ = addrs()
    hosts = {f"{ip}:{port_num}" for ip in ips}
    if local:
        hosts.add(f"{local}:{port_num}")
    return hosts


def _desired_sans(ips, local):
    ip_set = frozenset(ip for ip in ips if _is_private_v4(ip))
    dns_set = frozenset({local}) if (local and re.fullmatch(r"[A-Za-z0-9-]+\.local", local)) else frozenset()
    if not ip_set and not dns_set:
        dns_set = frozenset({"localhost"})
    return ip_set, dns_set


def _read_cert_sans(cert_path):
    try:
        if WIN:
            r = _win_ssl(["x509", "-in", str(cert_path), "-noout", "-text"], 5)
        else:
            r = subprocess.run([OPENSSL, "x509", "-in", str(cert_path), "-noout", "-text"], capture_output=True, text=True, timeout=5)
        if r.returncode != 0:
            return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = r.stdout.splitlines()
    for i, line in enumerate(lines):
        if "Subject Alternative Name:" in line and i + 1 < len(lines):
            san_line = lines[i + 1].strip()
            ips = set()
            dns = set()
            for item in san_line.split(","):
                item = item.strip()
                if item.startswith("IP Address:"):
                    ips.add(item[len("IP Address:"):].strip())
                elif item.startswith("DNS:"):
                    dns.add(item[len("DNS:"):].strip())
            return frozenset(ips), frozenset(dns)
    return None


def _cert_valid_for_renew(cert_path):
    try:
        if WIN:
            r = _win_ssl(["x509", "-in", str(cert_path), "-noout", "-checkend", str(CERT_RENEW)], 5)
        else:
            r = subprocess.run([OPENSSL, "x509", "-in", str(cert_path), "-noout", "-checkend", str(CERT_RENEW)], capture_output=True, timeout=5)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _key_usable(key_path):
    if not key_path.exists() or key_path.stat().st_size == 0:
        return False
    try:
        if WIN:
            r = _win_ssl(["ec", "-in", str(key_path), "-noout"], 5)
        else:
            r = subprocess.run([OPENSSL, "ec", "-in", str(key_path), "-noout"], capture_output=True, timeout=5)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def ensure_cert(ips=None, local=None):
    """确保私钥与自签名证书可用；私钥只生成一次，SAN 变化或 30 天内到期时用原私钥重签。"""
    if ips is None or local is None:
        cur_ips, cur_local, _ = addrs()
        if ips is None:
            ips = cur_ips
        if local is None:
            local = cur_local
    desired = _desired_sans(ips, local)
    with _cert_lock:
        if WIN:
            _win_openssl()
        p = _ensure_dir()
        key_path = _key_file()
        cert_path = _cert_file()
        if (
            key_path.exists() and key_path.stat().st_size > 0
            and cert_path.exists()
            and _read_cert_sans(cert_path) == desired
            and _cert_valid_for_renew(cert_path)
        ):
            for f in (key_path, cert_path):
                try:
                    if not WIN:
                        os.chmod(f, 0o600)
                except OSError:
                    pass
            return cert_path, key_path, desired

        if not _key_usable(key_path):
            fd, tmp_key = tempfile.mkstemp(prefix=".key.", dir=str(p))
            os.close(fd)
            try:
                if not WIN:
                    os.chmod(tmp_key, 0o600)
                if WIN:
                    r = _win_ssl(["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", tmp_key], 15)
                else:
                    r = subprocess.run(
                        [OPENSSL, "ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", tmp_key],
                        capture_output=True, text=True, timeout=15,
                    )
                if r.returncode != 0:
                    raise Problem("无法生成加密证书，请检查系统环境")
                if not WIN:
                    os.chmod(tmp_key, 0o600)
                os.replace(tmp_key, key_path)
            except Problem:
                try:
                    os.unlink(tmp_key)
                except OSError:
                    pass
                raise
            except (OSError, subprocess.TimeoutExpired):
                try:
                    os.unlink(tmp_key)
                except OSError:
                    pass
                raise Problem("无法生成加密证书，请检查系统环境")

        ip_set, dns_set = desired
        alt_lines = []
        for idx, ip in enumerate(sorted(ip_set), 1):
            alt_lines.append(f"IP.{idx} = {ip}")
        for idx, host in enumerate(sorted(dns_set), 1):
            alt_lines.append(f"DNS.{idx} = {host}")
        cfg_text = (
            "[req]\n"
            "distinguished_name = dn\n"
            "x509_extensions = v3_ext\n"
            "prompt = no\n\n"
            "[dn]\n"
            "CN = CCDesk\n\n"
            "[v3_ext]\n"
            "basicConstraints = critical, CA:FALSE\n"
            "keyUsage = critical, digitalSignature\n"
            "extendedKeyUsage = serverAuth\n"
            "subjectAltName = @alt_names\n\n"
            "[alt_names]\n"
            + "\n".join(alt_lines) + "\n"
        )
        cnf_fd, tmp_cnf = tempfile.mkstemp(prefix=".cnf.", dir=str(p))
        if WIN:
            try:
                cert_fd, tmp_cert = tempfile.mkstemp(prefix=".cert.", dir=str(p))
            except BaseException:
                os.close(cnf_fd)
                os.unlink(tmp_cnf)
                raise
        else:
            cert_fd, tmp_cert = tempfile.mkstemp(prefix=".cert.", dir=str(p))
        os.close(cert_fd)
        try:
            if not WIN:
                os.chmod(cnf_fd, 0o600)
            with os.fdopen(cnf_fd, "w", encoding="utf-8") as f:
                f.write(cfg_text)
            if not WIN:
                os.chmod(tmp_cert, 0o600)
            if WIN:
                r = _win_ssl(["req", "-new", "-x509", "-key", str(key_path), "-out", tmp_cert, "-days", str(CERT_DAYS), "-sha256", "-config", tmp_cnf], 15)
            else:
                r = subprocess.run(
                    [OPENSSL, "req", "-new", "-x509", "-key", str(key_path), "-out", tmp_cert,
                     "-days", str(CERT_DAYS), "-sha256", "-config", tmp_cnf],
                    capture_output=True, text=True, timeout=15,
                )
            if r.returncode != 0:
                raise Problem("无法生成加密证书，请检查系统环境")
            if not WIN:
                os.chmod(tmp_cert, 0o600)
            os.replace(tmp_cert, cert_path)
        except Problem:
            try:
                os.unlink(tmp_cert)
            except OSError:
                pass
            raise
        except (OSError, subprocess.TimeoutExpired):
            try:
                os.unlink(tmp_cert)
            except OSError:
                pass
            raise Problem("无法生成加密证书，请检查系统环境")
        finally:
            try:
                os.unlink(tmp_cnf)
            except OSError:
                pass
        if WIN:
            # 同目录临时文件继承了私有权限，替换后再核对成品并尝试收回组所有权。
            _private_dir(p)
        return cert_path, key_path, desired


def _build_ssl_context(cert_path, key_path):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert_path), str(key_path))
    return ctx


def device_token(dev_id):
    return hmac.new(_TOKEN_KEY, ("api:" + dev_id).encode("utf-8"), hashlib.sha256).hexdigest()


def device_thumb_token(dev_id):
    return hmac.new(_TOKEN_KEY, ("thumb:" + dev_id).encode("utf-8"), hashlib.sha256).hexdigest()


def is_device_active(dev_id):
    if not dev_id:
        return False
    with _state_lock:
        if _server is None:
            return False
        d = _read()
        return any(x["id"] == dev_id for x in d["devices"])


def authenticate_cookie(cookie_header, now=None):
    """校验配对 cookie；返回 (device_id, refreshed_cookie_str_or_None) 或 (None, None)。"""
    if not cookie_header:
        return None, None
    c = SimpleCookie()
    try:
        c.load(cookie_header)
    except Exception:
        return None, None
    morsel = c.get(COOKIE_NAME)
    if not morsel or "." not in morsel.value:
        return None, None
    dev_id, _, secret = morsel.value.partition(".")
    if not dev_id or not secret or "." in secret:
        return None, None
    digest = hashlib.sha256(secret.encode("utf-8")).hexdigest()
    now_ts = time.time() if now is None else float(now)
    with _state_lock:
        data = _read()
        hit = None
        for dev in data["devices"]:
            if dev["id"] == dev_id:
                hit = dev
                break
        if not hit or not _same_text(hit["hash"], digest):
            return None, None
        _online[dev_id] = time.monotonic()
        refresh = None
        if time.localtime(hit["seen"])[:3] != time.localtime(now_ts)[:3]:
            hit["seen"] = int(now_ts)
            if WIN:
                try:
                    _write(data)
                except (OSError, Problem):
                    pass
            else:
                try:
                    _write(data)
                except OSError:
                    pass
            refresh = _cookie_header(dev_id, secret)
        return dev_id, refresh


def _cookie_header(dev_id, secret):
    return f"{COOKIE_NAME}={dev_id}.{secret}; Path=/; Max-Age={COOKIE_AGE}; Secure; HttpOnly; SameSite=Lax"


def new_pair_code():
    """生成一次性配对码（仅存内存，5 分钟有效，同一时刻只有一个）。"""
    with _state_lock:
        code = secrets.token_urlsafe(24)
        _pair["code"] = code
        _pair["exp"] = time.monotonic() + PAIR_TTL
        _pair["fails"] = 0
        return code


def clear_pair_code():
    with _state_lock:
        _pair["code"] = ""
        _pair["exp"] = 0.0
        _pair["fails"] = 0


def _active_pair_code():
    with _state_lock:
        code = _pair["code"]
        if not code:
            return "", 0
        left = int(_pair["exp"] - time.monotonic())
        if left <= 0:
            _pair["code"] = ""
            _pair["exp"] = 0.0
            _pair["fails"] = 0
            return "", 0
        return code, left


def consume_pair_code(candidate, ua="", now=None):
    """校验并消费配对码；成功返回 (dev_dict, cookie_header)，失败抛出 Problem。"""
    if not isinstance(candidate, str) or not candidate:
        with _state_lock:
            if _pair["code"]:
                _pair["fails"] += 1
                if _pair["fails"] >= MAX_FAILS:
                    clear_pair_code()
        raise Problem("二维码过期了，在电脑上重新打开一个")
    now_ts = int(time.time() if now is None else now)
    with _state_lock:
        cur = _pair["code"]
        exp = _pair["exp"]
        if not cur or time.monotonic() >= exp:
            clear_pair_code()
            raise Problem("二维码过期了，在电脑上重新打开一个")
        if not _same_text(cur, candidate):
            _pair["fails"] += 1
            if _pair["fails"] >= MAX_FAILS:
                clear_pair_code()
            raise Problem("二维码过期了，在电脑上重新打开一个")
        # 验证通过：立刻作废配对码
        clear_pair_code()
        dev_id = secrets.token_urlsafe(12)
        secret = secrets.token_urlsafe(32)
        dev_name = guess_device_name(ua)
        entry = {
            "id": dev_id,
            "name": dev_name,
            "hash": hashlib.sha256(secret.encode("utf-8")).hexdigest(),
            "added": now_ts,
            "seen": now_ts,
        }
        data = _read()
        data["devices"].append(entry)
        _write(data)
        _online[dev_id] = time.monotonic()
        return entry, _cookie_header(dev_id, secret)


def _js_json(val):
    return (
        json.dumps(val, ensure_ascii=False)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _pair_html(computer_name):
    name_json = _js_json(computer_name or "这台电脑")
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>连接电脑</title><style>"
        ":root{--bg:#f5f5f7;--card:#fff;--ink:#1d1d1f;--mid:#6e6e73;--line:rgba(0,0,0,.1);--go:#0071e3;--err:#d93025}"
        "@media(prefers-color-scheme:dark){:root{--bg:#111214;--card:#1c1d21;--ink:#f2f2f7;--mid:#98989f;--line:rgba(255,255,255,.12);--go:#2997ff;--err:#ff6b6b}}"
        "*{box-sizing:border-box}body{margin:0;min-height:100dvh;display:grid;place-items:center;padding:20px;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif}"
        ".card{width:min(360px,100%);background:var(--card);border-radius:18px;padding:28px 24px;box-shadow:0 12px 36px rgba(0,0,0,.12),0 0 0 1px var(--line);text-align:center}"
        "h1{margin:0 0 10px;font-size:21px;font-weight:700}.name{margin:0 0 22px;font-size:17px;color:var(--mid);word-break:break-word}"
        "button{width:100%;height:46px;border:0;border-radius:12px;background:var(--go);color:#fff;font-family:inherit;font-size:16px;font-weight:600;cursor:pointer}"
        "button:disabled{opacity:.55;cursor:default}.msg{margin:14px 0 0;font-size:14px;color:var(--err);min-height:21px}"
        "</style></head><body><div class='card'><h1>连接这台电脑？</h1><p class='name' id='nm'></p>"
        "<button id='go' type='button'>连接</button><p class='msg' id='msg' role='alert'></p></div>"
        "<script>"
        f"const NAME={name_json};"
        "const nm=document.getElementById('nm'),go=document.getElementById('go'),msg=document.getElementById('msg');"
        "nm.textContent=NAME;"
        "const code=(location.hash||'').slice(1);"
        "if(location.hash)try{history.replaceState(null,'','/pair')}catch(e){}"
        "if(!code){go.disabled=true;msg.textContent='二维码过期了，在电脑上重新打开一个'}"
        "go.onclick=async()=>{"
        "go.disabled=true;go.textContent='正在连接…';msg.textContent='';"
        "let r;"
        "try{r=await fetch('/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})});}"
        "catch(e){msg.textContent='没连上电脑，再试一次';go.textContent='连接';go.disabled=false;return;}"
        "const d=await r.json().catch(()=>({}));"
        "if(!r.ok){msg.textContent=d.error||(r.status===400?'二维码过期了，在电脑上重新打开一个':'没连上电脑，再试一次');go.textContent='连接';if(r.status!==400)go.disabled=false;return;}"
        "location.replace('/');"
        "};"
        "</script></body></html>"
    )


def _unpaired_html():
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>请先扫码连接</title><style>"
        ":root{--bg:#f5f5f7;--card:#fff;--ink:#1d1d1f;--mid:#6e6e73;--line:rgba(0,0,0,.1)}"
        "@media(prefers-color-scheme:dark){:root{--bg:#111214;--card:#1c1d21;--ink:#f2f2f7;--mid:#98989f;--line:rgba(255,255,255,.12)}}"
        "*{box-sizing:border-box}body{margin:0;min-height:100dvh;display:grid;place-items:center;padding:20px;background:var(--bg);color:var(--ink);font:16px/1.6 -apple-system,BlinkMacSystemFont,'PingFang SC',sans-serif}"
        ".card{width:min(360px,100%);background:var(--card);border-radius:18px;padding:28px 24px;box-shadow:0 12px 36px rgba(0,0,0,.12),0 0 0 1px var(--line);text-align:center}"
        "h1{margin:0 0 10px;font-size:20px;font-weight:700}p{margin:0;font-size:15px;color:var(--mid)}"
        "</style></head><body><div class='card'><h1>还没有连接这台电脑</h1>"
        "<p>请在电脑上打开「设置 → 手机访问」，用手机扫描屏幕上的二维码。</p></div></body></html>"
    )


def _read_plain_http(sock, port_num):
    """收到明文 HTTP（非 0x16）时读请求头，Host 合法则 301 跳 https，否则直接断开。"""
    sock.settimeout(HANDSHAKE_TIMEOUT)
    buf = b""
    while b"\r\n\r\n" not in buf and len(buf) < 8192:
        chunk = sock.recv(2048)
        if not chunk:
            return
        buf += chunk
    head = buf.split(b"\r\n\r\n", 1)[0].decode("latin-1", "replace")
    lines = head.split("\r\n")
    if not lines:
        return
    parts = lines[0].split(" ")
    if len(parts) < 2:
        return
    target = parts[1]
    host = ""
    for ln in lines[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            if k.strip().lower() == "host":
                host = v.strip()
                break
    if not host or host.lower() not in {h.lower() for h in allowed_hosts(port_num)}:
        return
    if not target.startswith("/") or target.startswith("//") or any(ch in target for ch in ("\r", "\n", "\x00", " ")):
        target = "/"
    loc = f"https://{host}{target}"
    resp = (
        f"HTTP/1.1 301 Moved Permanently\r\n"
        f"Location: {loc}\r\n"
        f"Content-Length: 0\r\n"
        f"Connection: close\r\n"
        f"Referrer-Policy: no-referrer\r\n"
        f"X-Content-Type-Options: nosniff\r\n\r\n"
    ).encode("latin-1")
    sock.sendall(resp)


class PhoneServer(osapi.ExclusiveHTTPServer if WIN else ThreadingHTTPServer):
    allow_reuse_address = False if WIN else True
    daemon_threads = True
    block_on_close = False

    def __init__(self, server_address, handler_cls, ssl_ctx, cert_sans):
        self.ssl_ctx = ssl_ctx
        self.cert_sans = cert_sans
        self._ssl_lock = threading.Lock()
        self._conn_lock = threading.Lock()
        self._reaper_cv = threading.Condition(self._conn_lock)
        self._reaper_stopped = False
        self._unauth_sockets = {}
        self._unauth_by_ip = {}
        self._all_sockets = set()
        self._dev_sockets = {}
        self._sock_dev = {}
        super().__init__(server_address, handler_cls)
        self._reaper_thread = threading.Thread(target=self._reap_loop, name="phone-reaper", daemon=True)
        self._reaper_thread.start()

    def _reap_loop(self):
        while True:
            expired = []
            with self._conn_lock:
                if self._reaper_stopped:
                    return
                if not self._unauth_sockets:
                    self._reaper_cv.wait()
                    continue
                now = time.monotonic()
                next_dl = None
                for sock, (dl, ip) in list(self._unauth_sockets.items()):
                    if now >= dl:
                        expired.append(sock)
                        self._unauth_sockets.pop(sock, None)
                        if ip:
                            s = self._unauth_by_ip.get(ip)
                            if s:
                                s.discard(sock)
                                if not s:
                                    self._unauth_by_ip.pop(ip, None)
                    elif next_dl is None or dl < next_dl:
                        next_dl = dl
                if not expired and next_dl is not None:
                    wait = next_dl - now
                    if wait > 0:
                        self._reaper_cv.wait(wait)
                    continue
            for sock in expired:
                _force_close(sock)

    def stop_reaper(self):
        with self._conn_lock:
            self._reaper_stopped = True
            self._reaper_cv.notify_all()
        th = getattr(self, "_reaper_thread", None)
        if th is not None and th.is_alive() and th is not threading.current_thread():
            th.join(timeout=2.0)

    def server_close(self):
        self.stop_reaper()
        super().server_close()

    def _register_unauth(self, sock, ip):
        deadline = time.monotonic() + UNAUTH_TOTAL_TIMEOUT
        with self._conn_lock:
            if (
                self._reaper_stopped
                or len(self._unauth_sockets) >= MAX_UNAUTH
                or (ip and len(self._unauth_by_ip.get(ip, ())) >= MAX_UNAUTH_PER_IP)
            ):
                return False
            self._unauth_sockets[sock] = (deadline, ip)
            if ip:
                self._unauth_by_ip.setdefault(ip, set()).add(sock)
            self._all_sockets.add(sock)
            self._reaper_cv.notify()
            return True

    def sync_cert(self, force=False):
        ips, local, _ = addrs(fresh=force)
        desired = _desired_sans(ips, local)
        if desired == self.cert_sans:
            return False
        with self._ssl_lock:
            if desired == self.cert_sans:
                return False
            try:
                cert_path, key_path, new_sans = ensure_cert(ips, local)
                self.ssl_ctx.load_cert_chain(str(cert_path), str(key_path))
                self.cert_sans = new_sans
                return True
            except (Problem, ssl.SSLError, OSError):
                return False

    def mark_authed(self, sock, dev_id):
        with self._conn_lock:
            entry = self._unauth_sockets.pop(sock, None)
            if entry is not None:
                ip = entry[1]
                if ip:
                    s = self._unauth_by_ip.get(ip)
                    if s:
                        s.discard(sock)
                        if not s:
                            self._unauth_by_ip.pop(ip, None)
            if sock not in self._all_sockets:
                return
            old_dev = self._sock_dev.get(sock)
            if old_dev and old_dev != dev_id:
                s = self._dev_sockets.get(old_dev)
                if s:
                    s.discard(sock)
            self._sock_dev[sock] = dev_id
            self._dev_sockets.setdefault(dev_id, set()).add(sock)

    def has_live_socket(self, dev_id):
        with self._conn_lock:
            return bool(self._dev_sockets.get(dev_id))

    def disconnect_device(self, dev_id):
        with self._conn_lock:
            socks = list(self._dev_sockets.pop(dev_id, ()))
            for s in socks:
                self._sock_dev.pop(s, None)
        for s in socks:
            _force_close(s)

    def disconnect_all(self):
        with self._conn_lock:
            socks = list(self._all_sockets)
            self._all_sockets.clear()
            self._unauth_sockets.clear()
            self._unauth_by_ip.clear()
            self._dev_sockets.clear()
            self._sock_dev.clear()
        for s in socks:
            _force_close(s)

    def _release_socket(self, sock):
        with self._conn_lock:
            entry = self._unauth_sockets.pop(sock, None)
            if entry is not None:
                ip = entry[1]
                if ip:
                    s = self._unauth_by_ip.get(ip)
                    if s:
                        s.discard(sock)
                        if not s:
                            self._unauth_by_ip.pop(ip, None)
            self._all_sockets.discard(sock)
            dev_id = self._sock_dev.pop(sock, None)
            if dev_id:
                s = self._dev_sockets.get(dev_id)
                if s:
                    s.discard(sock)
                    if not s:
                        self._dev_sockets.pop(dev_id, None)

    def handle_error(self, request, client_address):
        pass

    def process_request(self, request, client_address):
        ip = client_address[0] if client_address else ""
        if not self._register_unauth(request, ip):
            _force_close(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._release_socket(request)
            _force_close(request)
            raise

    def process_request_thread(self, request, client_address):
        ip = client_address[0] if client_address else ""
        active_sock = request
        try:
            with self._conn_lock:
                if request not in self._unauth_sockets:
                    return
            request.settimeout(HANDSHAKE_TIMEOUT)
            first = request.recv(1, socket.MSG_PEEK)
            if not first:
                return
            if first != b"\x16":
                _read_plain_http(request, self.server_address[1])
                return
            self.sync_cert()
            try:
                tls_sock = self.ssl_ctx.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError, ValueError):
                return
            with self._conn_lock:
                entry = self._unauth_sockets.pop(request, None)
                self._all_sockets.discard(request)
                if ip:
                    s = self._unauth_by_ip.get(ip)
                    if s:
                        s.discard(request)
                        if not s:
                            self._unauth_by_ip.pop(ip, None)
                if entry is None or self._reaper_stopped or time.monotonic() >= entry[0]:
                    _force_close(tls_sock)
                    return
                self._unauth_sockets[tls_sock] = entry
                if ip:
                    self._unauth_by_ip.setdefault(ip, set()).add(tls_sock)
                self._all_sockets.add(tls_sock)
            active_sock = tls_sock
            tls_sock.settimeout(UNAUTH_TIMEOUT)
            self.finish_request(tls_sock, client_address)
        except (ssl.SSLError, socket.timeout, TimeoutError, OSError, ValueError):
            pass
        finally:
            self._release_socket(active_sock)
            self._release_socket(request)
            _force_close(active_sock)
            if active_sock is not request:
                _force_close(request)


def _force_close(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except (OSError, ValueError):
        pass
    try:
        sock.close()
    except (OSError, ValueError):
        pass


def make_handler(base_handler):
    """基于 server.Handler 生成手机端 Handler 子类，避免循环 import。"""

    class PhoneHandler(base_handler):
        scheme = "https"
        is_phone = True

        def setup(self):
            super().setup()
            self._device_id = None
            self._auth_checked = False
            self._refresh_cookie = None
            self._sent_hdrs = set()

        def send_response(self, code, message=None):
            self._sent_hdrs = set()
            super().send_response(code, message)

        def send_header(self, keyword, value):
            self._sent_hdrs.add(keyword.lower())
            super().send_header(keyword, value)

        def end_headers(self):
            if "referrer-policy" not in self._sent_hdrs:
                super().send_header("Referrer-Policy", "no-referrer")
            if "x-content-type-options" not in self._sent_hdrs:
                super().send_header("X-Content-Type-Options", "nosniff")
            if self._refresh_cookie:
                super().send_header("Set-Cookie", self._refresh_cookie)
                self._refresh_cookie = None
            super().end_headers()

        def send_error(self, code, message=None, explain=None):
            try:
                self.send(403 if code == 403 else code, "", "text/plain")
            except OSError:
                pass

        def _host_ok(self):
            host = (self.headers.get("Host") or "").lower()
            return bool(host) and host in {h.lower() for h in allowed_hosts(self.server.server_address[1])}

        def _origin_ok(self, required=False):
            origin = self.headers.get("Origin")
            if not origin:
                return not required
            host = (self.headers.get("Host") or "").lower()
            return bool(host) and origin.lower() == f"https://{host}"

        def _ensure_device(self):
            if not self._auth_checked:
                self._auth_checked = True
                dev_id, refresh = authenticate_cookie(self.headers.get("Cookie"))
                self._device_id = dev_id
                self._refresh_cookie = refresh
                if dev_id:
                    self.server.mark_authed(self.connection, dev_id)
            return self._device_id

        def allowed(self, need_token=True):
            if not self._host_ok():
                return False
            if not self._origin_ok(required=False):
                return False
            dev_id = self._ensure_device()
            if not dev_id:
                return False
            if not need_token:
                return True
            tok = self.headers.get("X-Token") or ""
            return _same_text(tok, device_token(dev_id))

        def page_token(self):
            return device_token(self._device_id) if self._device_id else ""

        def thumb_token(self):
            return device_thumb_token(self._device_id) if self._device_id else ""

        def stream_wait(self):
            return 1

        def stream_alive(self):
            return is_device_active(self._device_id)

        def stream(self, q):
            try:
                self.connection.settimeout(None)
            except OSError:
                pass
            return super().stream(q)

        def do_GET(self):
            u = urlparse(self.path)
            if not self._host_ok():
                return self.send(403, "", "text/plain")
            if u.path == "/pair":
                if not self._origin_ok(required=False):
                    return self.send(403, "", "text/plain")
                _, _, name = addrs()
                return self.send(200, _pair_html(name), "text/html")
            if u.path.startswith("/file/"):
                raw_path = unquote(u.path)
                k = raw_path[len("/file/"):].partition("/")[0]
                if look.is_web_ticket(k):
                    try:
                        return look.send(self, raw_path)
                    except Exception:
                        return self.send(404, "not found", "text/plain")
                if not self.allowed(False):
                    return self.send(403, "", "text/plain")
                return super().do_GET()
            if u.path == "/":
                if not self._origin_ok(required=False):
                    return self.send(403, "", "text/plain")
                if not self.allowed(False):
                    return self.send(200, _unpaired_html(), "text/html")
                return super().do_GET()
            if not self.allowed(False):
                return self.send(403, "", "text/plain")
            if u.path == "/api/phone":
                if not self.allowed(True):
                    return self.send(403, {"error": "请刷新页面"})
                return self.send(400, {"error": "这项操作只能在电脑上进行"})
            return super().do_GET()

        def _do_pair_post(self):
            if not self._host_ok() or not self._origin_ok(required=True):
                return self.send(403, "", "text/plain")
            cl = self.headers.get("Content-Length")
            try:
                n = int(cl)
            except (TypeError, ValueError):
                return self.send(400, {"error": "请求无效"})
            if n < 0 or n > 1024:
                return self.send(400, {"error": "请求过大"})
            try:
                body = self.rfile.read(n)
                if WIN:
                    self._read_bytes = len(body)
                d = json.loads(body.decode("utf-8"))
                if not isinstance(d, dict):
                    raise ValueError
            except (OSError, ValueError, UnicodeDecodeError):
                return self.send(400, {"error": "请求无效"})
            try:
                entry, cookie_hdr = consume_pair_code(d.get("code"), self.headers.get("User-Agent") or "")
            except Problem as e:
                return self.send(400, {"error": str(e)})
            self._refresh_cookie = cookie_hdr
            return self.send(200, {"ok": True, "name": entry["name"]})

        def do_POST(self):
            u = urlparse(self.path)
            if u.path == "/pair":
                return self._do_pair_post()
            if not self.allowed(False):
                return self.send(403, "", "text/plain")
            if not self.allowed(True):
                return self.send(403, {"error": "请刷新页面"})
            if u.path in ("/api/quit", "/api/phone"):
                return self.send(400, {"error": "这项操作只能在电脑上进行"})
            if u.path == "/api/upload":
                try:
                    self.connection.settimeout(120.0)
                except OSError:
                    pass
            return super().do_POST()

    return PhoneHandler


def configure(handler_base, base_port):
    global _handler_base, _base_port
    with _state_lock:
        _handler_base = handler_base
        _base_port = int(base_port)


def target_port():
    env_p = os.environ.get("CS_PHONE_PORT")
    if env_p is not None and env_p.strip() != "":
        try:
            p = int(env_p)
            if 0 <= p <= 65535:
                return p
        except ValueError:
            pass
    return _base_port + 1


def _running_port():
    with _state_lock:
        if _server is not None:
            return _server.server_address[1]
    return target_port()


def _start_listener(handler_base=None):
    global _server, _thread, _last_error, _handler_base
    with _state_lock:
        if _server is not None:
            return True
        if handler_base is not None:
            _handler_base = handler_base
        if _handler_base is None:
            raise Problem("服务尚未准备好")
        ips, local, _ = addrs(fresh=True)
        try:
            cert_path, key_path, sans = ensure_cert(ips, local)
            ctx = _build_ssl_context(cert_path, key_path)
        except (Problem, ssl.SSLError, OSError) as e:
            _last_error = str(e) if isinstance(e, Problem) else "加密证书加载失败"
            return False
        p = target_port()
        hcls = make_handler(_handler_base)
        try:
            srv = PhoneServer(("0.0.0.0", p), hcls, ctx, sans)
        except OSError:
            _last_error = f"端口 {p} 已被其他程序占用，手机访问暂时无法启动"
            return False
        th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, name="phone-lan", daemon=True)
        th.start()
        _server = srv
        _thread = th
        _last_error = ""
        return True


def stop():
    """停止手机端监听并立即断开全部手机连接（保留已配对名单）。"""
    global _server, _thread
    with _state_lock:
        srv, th = _server, _thread
        _server = None
        _thread = None
        clear_pair_code()
    if srv is not None:
        srv.stop_reaper()
        srv.disconnect_all()
        try:
            srv.shutdown()
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass
    if th is not None and th.is_alive():
        th.join(timeout=2.0)


def auto_start(handler_base, base_port):
    """后台启动时调用：仅当 phone.json 里 on=True 才启动监听；失败绝不影响本机服务。"""
    configure(handler_base, base_port)
    try:
        d = _read()
        if d["on"]:
            _start_listener(handler_base)
    except Exception as e:
        global _last_error
        _last_error = str(e) if isinstance(e, Problem) else "手机访问启动失败"


def summary():
    """给 /api/list 使用的轻量摘要，避免破坏 same 判断。"""
    with _state_lock:
        d = _read()
        return {"on": _server is not None, "n": len(d["devices"])}


def status():
    """返回给 GET / POST /api/phone 的完整状态。"""
    with _state_lock:
        srv = _server
        is_on = srv is not None
        if is_on:
            srv.sync_cert()
        ips, local, name = addrs()
        p = srv.server_address[1] if is_on else target_port()
        urls = [f"https://{ip}:{p}" for ip in ips]
        if local:
            urls.append(f"https://{local}:{p}")
        primary = f"https://{ips[0]}:{p}" if ips else ""
        err = _last_error
        if is_on and not ips and not err:
            err = "当前没有连上 Wi‑Fi 或局域网，手机暂时连不上"
        data = _read()
        now_m = time.monotonic()
        devices = []
        for dev in data["devices"]:
            did = dev["id"]
            online = bool(
                is_on and (
                    (srv is not None and srv.has_live_socket(did))
                    or (did in _online and now_m - _online[did] < ONLINE_WINDOW)
                )
            )
            devices.append({
                "id": did,
                "name": dev["name"],
                "added": dev["added"],
                "seen": dev["seen"],
                "online": online,
            })
        code, left = _active_pair_code()
        qr_mat = []
        if is_on and code and primary:
            qr_mat = qr.encode(f"{primary}/pair#{code}")
        else:
            code, left = "", 0
        return {
            "on": is_on,
            "url": primary,
            "urls": urls,
            "name": name,
            "port": p,
            "error": err,
            "devices": devices,
            "code": code,
            "qr": qr_mat,
            "left": left,
        }


def action(body):
    """处理 POST /api/phone {do, id?}。"""
    global _last_error
    if not isinstance(body, dict):
        raise Problem("请求无效")
    do = body.get("do")
    if WIN and do in ("on", "off"):
        try:
            with _state_lock:
                _last_error = ""
                if do == "off" or _start_listener():
                    d = _read()
                    d["on"] = do == "on"
                    _write(d)
        except (Problem, OSError):
            stop()
            raise
        if do == "off":
            stop()
        return status()
    if do == "on":
        with _state_lock:
            _last_error = ""
            ok = _start_listener()
            if ok:
                d = _read()
                d["on"] = True
                _write(d)
        return status()
    if do == "off":
        with _state_lock:
            _last_error = ""
            d = _read()
            d["on"] = False
            _write(d)
        stop()
        return status()
    if do == "code":
        with _state_lock:
            if _server is None:
                raise Problem("请先打开手机访问")
            ips, _, _ = addrs(fresh=True)
            _server.sync_cert()
            if not ips:
                raise Problem("当前没有连上 Wi‑Fi 或局域网，暂时无法生成二维码")
            new_pair_code()
        return status()
    if do == "nocode":
        clear_pair_code()
        return status()
    if do == "drop":
        dev_id = body.get("id")
        if not isinstance(dev_id, str) or not dev_id:
            raise Problem("请指定要取消配对的设备")
        with _state_lock:
            d = _read()
            before = len(d["devices"])
            d["devices"] = [x for x in d["devices"] if x["id"] != dev_id]
            if len(d["devices"]) == before:
                raise Problem("这台设备已经不在配对名单里了")
            _write(d)
            _online.pop(dev_id, None)
            srv = _server
        if srv is not None:
            srv.disconnect_device(dev_id)
        return status()
    raise Problem("不支持这项操作")
