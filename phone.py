"""手机局域网加密访问：私有地址发现、自签名证书管理、HTTPS 监听、扫码配对与设备权限控制。仅用标准库 + /usr/bin/openssl。"""
import functools
import gzip
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from http.cookies import SimpleCookie
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import appgate
import look
import qr
import osapi
import remote

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
DIR = HERE / "phone"
OPENSSL = "/usr/bin/openssl"
PAIR_TTL = 300
MAX_FAILS = 5
BIND = "0.0.0.0"
EXPIRE = 60 * 86400
_pending = {}
_gate = None
_gate_error = ""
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
KEEP_IDLE = 40.0
VISIT_GAP = 120.0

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
_visits = {}  # (dev_id, 来源, ip) -> (设备名, 最近一次请求的单调时间和系统时间)
_refused = {}
_proofs = {}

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


PS_WAIT = 30  # 开机后第一次启动 PowerShell 可能超过 10 秒
_PRIVATE_FILES = ("key.pem", "cert.pem", "phone.json", "relay.json", "ca.key", "ca.crt", "app.key", "app.crt", "access.jsonl")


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
        p = Path(p)
        files = []
        for name in _PRIVATE_FILES:
            f = p / name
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
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=PS_WAIT,
                           **osapi.nowindow_kw())
        if r.stdout.strip() != b"ACL OK":
            print("[phone] PowerShell 未确认密钥权限", file=sys.stderr)
            raise Problem("无法保护手机访问密钥")
    except (KeyError, OSError, subprocess.SubprocessError) as e:
        # 只接受脚本约定的诊断字段，不能把命令、环境和原始输出写进日志。
        if isinstance(e, subprocess.CalledProcessError):
            detail = f"PowerShell 退出码 {e.returncode}"
            for line in (e.stderr or b"").splitlines():
                if re.fullmatch(rb"ACL (?:\.|key\.pem|cert\.pem|phone\.json|relay\.json|ca\.key|ca\.crt|app\.key|app\.crt|access\.jsonl) "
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


def _check_private_dir(p, files=()):
    """只读核对目录和指定文件是否受 _private_dir 同款私有 ACL 保护；无法确认一律返回 False。"""
    p = Path(p)
    if not osapi.win_plain(p, fixed=True) or not p.is_dir() or p.is_symlink():
        return False
    names = []
    for name in files:
        if not name or "/" in name or "\\" in name or osapi.win_valid_name(name):
            return False
        f = p / name
        try:
            if not osapi.win_plain(f, fixed=True) or not f.is_file() or f.stat().st_nlink != 1:
                return False
        except OSError:
            return False
        names.append(name)
    script = """
$ErrorActionPreference='Stop'
try {
    $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User
    $admins='S-1-5-32-544'
    $type=[Security.Principal.SecurityIdentifier]
    $dir=[IO.DirectoryInfo]::new($env:CCDESK_CERT_DIR)
    $dacl=$dir.GetAccessControl()
    if ($dacl.GetOwner($type).Value -notin $sid.Value,$admins) { exit 1 }
    $drules=$dacl.GetAccessRules($true,$true,$type)
    if (!$dacl.AreAccessRulesProtected -or $drules.Count -ne 1) { exit 1 }
    $dr=$drules[0]
    if ($dr.IdentityReference.Value -ne $sid.Value -or $dr.IsInherited -or
        $dr.AccessControlType -ne 'Allow' -or $dr.FileSystemRights -ne 'FullControl' -or
        $dr.PropagationFlags -ne 'None' -or [int]$dr.InheritanceFlags -ne 3) { exit 1 }
    foreach ($name in $env:CCDESK_CERT_FILES -split ',') {
        if (!$name) { continue }
        $f=[IO.FileInfo]::new([IO.Path]::Combine($env:CCDESK_CERT_DIR,$name))
        $facl=$f.GetAccessControl()
        if ($facl.GetOwner($type).Value -notin $sid.Value,$admins) { exit 1 }
        $frules=$facl.GetAccessRules($true,$true,$type)
        if ($frules.Count -ne 1) { exit 1 }
        $fr=$frules[0]
        if ($fr.IdentityReference.Value -ne $sid.Value -or
            $fr.AccessControlType -ne 'Allow' -or $fr.FileSystemRights -ne 'FullControl' -or
            $fr.PropagationFlags -ne 'None' -or [int]$fr.InheritanceFlags -ne 0) { exit 1 }
    }
    [Console]::Out.WriteLine('ACL OK')
} catch {
    exit 1
}
"""
    try:
        ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        env.update(CCDESK_CERT_DIR=str(p), CCDESK_CERT_FILES=",".join(names))
        r = subprocess.run([str(ps), "-NoProfile", "-NonInteractive", "-Command", script], cwd=p,
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=PS_WAIT,
                           **osapi.nowindow_kw())
        return r.returncode == 0 and r.stdout.strip() == b"ACL OK"
    except (KeyError, OSError, subprocess.SubprocessError):
        return False


def _ensure_dir():
    p = Path(DIR)
    if WIN and not osapi.win_plain(p, fixed=True):
        raise Problem("手机访问目录无效")
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    if p.is_symlink():
        raise Problem("连接资料目录无效")
    if WIN:
        _private_dir(p)
        return p
    os.chmod(p, 0o700)
    return p


def _same_text(a, b):
    if not isinstance(a, str) or not isinstance(b, str):
        return False
    try:
        return secrets.compare_digest(a.encode("utf-8"), b.encode("utf-8"))
    except UnicodeEncodeError:
        return False


def _copy_data(data):
    return dict(data, devices=[dict(d) for d in data["devices"]])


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
                level = d.get("level", None if "cert" in d else "full")
                if level not in ("full", "view"):
                    continue
                # 损坏的 App 记录不能退回旧浏览器身份。
                if "cert" in d or "relay_hash" in d:
                    if not isinstance(d.get("cert"), str) or not re.fullmatch("[0-9a-f]{64}", d["cert"]):
                        continue
                seen_ids.add(did)
                devs.append({
                    "id": did,
                    "name": _clean_name(name),
                    "hash": h,
                    "added": int(added),
                    "seen": int(seen),
                    "level": level,
                    **({"notified": d["notified"]} if type(d.get("notified")) is int else {}),
                    **{k: d[k] for k in ("cert", "relay_hash", "source", "ip", "verify_key") if isinstance(d.get(k), str)},
                })
    data = {"on": on, "devices": devs}
    if type(raw.get("notify")) is bool:
        data["notify"] = raw["notify"]
    for k in ("days", "closed_days", "last_remote"):
        if type(raw.get(k)) is int and (k == "last_remote" or raw[k] in (0, 7, 30)):
            data[k] = raw[k]
    return data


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
    s = "".join(" " if unicodedata.category(ch).startswith("C") else ch for ch in s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:40] if s else "手机"


def guess_device_name(ua):
    """从 User-Agent 猜设备名：iPhone、iPad、安卓机型（取得到就用），否则“手机”。"""
    s = str(ua or "")
    app = re.search(r"\bCCDeskApp/[^\s]+ \(([^)]+)\)\s*$", s)
    if app:
        return _clean_name(app.group(1))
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
                if WIN:
                    osapi.replace_retry(tmp_key, key_path)
                else:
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
            if WIN:
                osapi.replace_retry(tmp_cert, cert_path)
            else:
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


@functools.lru_cache(maxsize=1)
def _fingerprint(cert, inode, modified):
    # 取证书中的 SPKI，换网络重签后仍能认出同一把公钥。
    if WIN:
        cert = Path(cert)
        exe = _win_openssl()
        env = dict(os.environ, MSYS_NO_PATHCONV="1", MSYS2_ARG_CONV_EXCL="*")
        pub = subprocess.run([exe, "x509", "-in", cert.name, "-pubkey", "-noout"],
                             cwd=cert.parent, env=env, stdin=subprocess.DEVNULL,
                             capture_output=True, check=True, timeout=5, **osapi.nowindow_kw()).stdout
        der = subprocess.run([exe, "pkey", "-pubin", "-outform", "DER"], input=pub,
                             cwd=cert.parent, env=env, capture_output=True, check=True, timeout=5,
                             **osapi.nowindow_kw()).stdout
        return remote.encode(hashlib.sha256(der).digest())
    pub = subprocess.run([OPENSSL, "x509", "-in", str(cert), "-pubkey", "-noout"],
                         capture_output=True, check=True, timeout=5).stdout
    der = subprocess.run([OPENSSL, "pkey", "-pubin", "-outform", "DER"], input=pub,
                         capture_output=True, check=True, timeout=5).stdout
    return remote.encode(hashlib.sha256(der).digest())


def _pair_link(primary, code, ips, port, name):
    cert = _cert_file()
    st = cert.stat()
    pin = _fingerprint(cert, st.st_ino, st.st_mtime_ns)
    info = dict(v=2, n=_clean_name(name), k=pin, a=[f"{ip}:{port}" for ip in ips[:6]])
    raw = json.dumps(info, ensure_ascii=False, separators=(",", ":")).encode()
    return f"{primary}/pair#{code}.{remote.encode(raw)}"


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
        return any(x["id"] == dev_id and time.time() - x["seen"] < EXPIRE for x in d["devices"])


def authenticate_cookie(cookie_header, now=None, cert="", source=None, ip=""):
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
        if (not hit or now_ts - hit["seen"] >= EXPIRE or not _same_text(hit.get("cert", ""), cert)
                or not _same_text(hit["hash"], digest)):
            return None, None
        _online[dev_id] = time.monotonic()
        refresh = None
        new_day = time.localtime(hit["seen"])[:3] != time.localtime(now_ts)[:3]
        joined = source and _visit(dev_id, hit["name"], source, ip, now_ts)
        if (joined and source == "外网" and sys.platform == "darwin" and data.get("notify", True)
                and now_ts - hit.get("notified", 0) >= 600):
            try:
                threading.Thread(target=_notify, args=(hit["name"], ip), daemon=True).start()
                hit["notified"] = int(now_ts)
            except RuntimeError:
                pass
        # 同一台手机会频繁轮询，外网使用时间每分钟最多单独写一次。
        changed = source and (source, ip) != (hit.get("source"), hit.get("ip"))
        if new_day or changed or (source == "外网" and (joined or now_ts - data.get("last_remote", 0) >= 60)):
            if source:
                hit.update(source=source, ip=ip)
            if source == "外网":
                data["last_remote"] = int(now_ts)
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
            if new_day and not cert:
                refresh = _cookie_header(dev_id, secret)
        return dev_id, refresh


def authenticate_cert(cert):
    """只凭手机证书认设备（私钥出不了那台手机，握手时已验过）；返回 device_id 或 None。"""
    now_ts = time.time()
    with _state_lock:
        for dev in _read()["devices"]:
            if cert and _same_text(dev.get("cert", ""), cert) and now_ts - dev["seen"] < EXPIRE:
                return dev["id"]
    return None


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
        _pair.pop("image", None)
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
            clear_pair_code()
            return "", 0
        return code, left


def _pending_now():
    now = time.monotonic()
    for rid, p in list(_pending.items()):
        if p["expires"] <= now:
            del _pending[rid]
    return [dict(id=k, name=p["name"], sas=p["sas"], left=int(p["expires"] - now) + 1)
            for k, p in _pending.items() if p["state"] == "waiting"]


def _begin_pair(body, app, ua, ip):
    code = body.get("code")
    with _state_lock:
        cur, _ = _active_pair_code()
        if not cur or not _same_text(cur, code):
            _pair["fails"] += 1
            if _pair["fails"] >= MAX_FAILS:
                clear_pair_code()
            raise Problem("二维码过期了，在电脑上重新打开一个")
        clear_pair_code()
        _pending_now()
        if len(_pending) >= 3 or not _server:
            raise Problem("请稍后重新扫码")
        rid = secrets.token_urlsafe(16)
        wait = secrets.token_urlsafe(32)
        if app:
            csr = body.get("csr")
            cert = _cert_file()
            st = cert.stat()
            pin = _fingerprint(cert, st.st_ino, st.st_mtime_ns)
            number = appgate.sas(code, pin, appgate.csr_pin(csr))
            name = _clean_name(body.get("name"))
        else:
            csr = None
            number = appgate.sas(code, rid)
            name = guess_device_name(ua)
        _pending[rid] = dict(name=name, ip=ip, csr=csr, sas=number, wait=wait,
                             expires=time.monotonic() + 120, state="waiting")
        return dict(id=rid, wait=wait)


def _decide(rid, level):
    with _state_lock:
        _pending_now()
        p = _pending.get(rid) if isinstance(rid, str) else None
        if not p or p["state"] != "waiting" or not _server:
            raise Problem("连接请求已失效")
        if level is None:
            p["state"] = "denied"
            record("被拒", p["name"], p["ip"])
            return
        if level not in ("full", "view"):
            raise Problem("请选择权限")
        p.update(level=level, state="approved")


def _wait_pair(body, app):
    with _state_lock:
        _pending_now()
        rid = body.get("id")
        p = _pending.get(rid) if isinstance(rid, str) else None
        if not p or bool(p["csr"]) != app or not _same_text(p["wait"], body.get("wait")):
            return {"state": "expired"}, None
        if p["state"] == "waiting":
            return {"state": "waiting"}, None
        del _pending[rid]
        if p["state"] != "approved" or not _server:
            return {"state": "denied"}, None
        data = _read()
        did, secret = secrets.token_urlsafe(12), secrets.token_urlsafe(32)
        now = int(time.time())
        dev = dict(id=did, name=p["name"], level=p["level"], added=now, seen=now,
                   source="局域网", ip=p["ip"], hash=hashlib.sha256(secret.encode()).hexdigest())
        cookie = _cookie_header(did, secret)
        result = {"state": "ok"}
        cfg = remote.read(DIR)
        if app:
            if sum(bool(d.get("cert")) for d in data["devices"]) >= 32:
                raise Problem("已达到设备数量上限")
            if not _gate:
                appgate.identity(_ensure_dir())
            cert = appgate.issue(DIR, p["csr"])
            gate = _ensure_gate()
            dev["cert"] = hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert)).hexdigest()
            info = remote.settings(cfg)
            if info:
                token = secrets.token_bytes(32)
                dev["relay_hash"] = remote.encode(hashlib.sha256(token).digest())
                info["t"] = remote.encode(token)
            result.update(cert=cert, app=gate.server_address[1], ak=gate.pin,
                          cookie=cookie.split(";")[0], relay=info)
            cookie = None
        data["devices"].append(dev)
        try:
            _write(data)
        except ((OSError, Problem) if WIN else OSError):
            _sync_relay(cfg)
            raise
        _online[did] = time.monotonic()
        _sync_relay(cfg)
        record("配对", dev["name"], p["ip"])
        return result, cookie


_log_lock = threading.Lock()
_log_size = {}


def _notify(name, ip):
    script = """on run argv
    display notification (item 2 of argv) with title (item 1 of argv)
end run"""
    try:
        subprocess.run(["/usr/bin/osascript", "-", _clean_name(name) + " 从外网连上了", "来源 IP：" + ip],
                       input=script, text=True, capture_output=True, timeout=5)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def _visit(dev_id, name, source, ip, now):
    """网页隔几秒就来问一次，只在开始用和不用了的时候各记一条。"""
    key = (dev_id, source, ip)
    joined = key not in _visits
    if joined:
        record("连上", name, ip, source)
    _visits[key] = (name, time.monotonic(), int(now))
    return joined


def _leave(which=lambda dev_id, last: True):
    with _state_lock:
        latest = 0
        for key, (name, last, at) in list(_visits.items()):
            if which(key[0], last):
                del _visits[key]
                record("断开", name, key[2], key[1])
                if key[1] == "外网":
                    latest = max(latest, at)
        # 断开或后台停止时，补记最后一分钟的使用时间。
        if latest:
            data = _read()
            if latest > data.get("last_remote", 0):
                data["last_remote"] = latest
                try:
                    _write(data)
                except ((OSError, Problem) if WIN else OSError):
                    pass


def _live(dev_id):
    return any(srv and srv.has_live_socket(dev_id) for srv in (_server, _gate))


def record(event, device, ip, source="局域网"):
    try:
        with _log_lock:
            if event == "被拒":
                # 同一来源反复被拒，一分钟记一条。
                now, key = time.monotonic(), (device, ip, source)
                if now - _refused.get(key, -60) < 60:
                    return
                if len(_refused) >= 256:
                    _refused.clear()
                _refused[key] = now
            path = DIR / "access.jsonl"
            entry = dict(time=int(time.time()), device=device, source=source, ip=ip, event=event)
            line = json.dumps(entry, ensure_ascii=False).encode() + b"\n"
            if path not in _log_size:
                _log_size.clear()
                _log_size[path] = len(path.read_bytes().splitlines()) if path.exists() else 0
            if _log_size[path] >= 2000:
                remote.atomic(path, b"".join(path.read_bytes().splitlines(True)[-1499:]) + line)
                _log_size[path] = 1500
            else:
                if WIN:
                    if not osapi.win_plain(path, fixed=True) or (os.path.lexists(path) and (not path.is_file() or path.stat().st_nlink != 1)):
                        return
                    with os.fdopen(os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY), "ab") as f:
                        f.write(line)
                else:
                    with os.fdopen(os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "ab") as f:
                        os.fchmod(f.fileno(), 0o600)
                        f.write(line)
                _log_size[path] += 1
    except (OSError, ValueError):
        pass


def recent():
    with _log_lock:
        try:
            return [json.loads(line) for line in reversed((DIR / "access.jsonl").read_bytes().splitlines()[-100:])]
        except (OSError, ValueError):
            return []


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
        "const code=(location.hash||'').slice(1).split('.')[0];"
        "if(location.hash)try{history.replaceState(null,'','/pair')}catch(e){}"
        "if(!code){go.disabled=true;msg.textContent='二维码过期了，在电脑上重新打开一个'}"
        "go.onclick=async()=>{"
        "go.disabled=true;go.textContent='正在连接…';msg.textContent='';"
        "let r;"
        "try{r=await fetch('/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code})});}"
        "catch(e){msg.textContent='没连上电脑，再试一次';go.textContent='连接';go.disabled=false;return;}"
        "const d=await r.json().catch(()=>({}));"
        "if(!r.ok){msg.textContent=d.error||(r.status===400?'二维码过期了，在电脑上重新打开一个':'没连上电脑，再试一次');go.textContent='连接';if(r.status!==400)go.disabled=false;return;}"
        "try{const hash=await crypto.subtle.digest('SHA-256',new TextEncoder().encode('ccdesk-sas|'+code+'|'+d.id));"
        "go.textContent=String(new DataView(hash).getUint32(0)%1000000).padStart(6,'0');"
        "go.style.cssText='font-size:30px;letter-spacing:5px;opacity:1';msg.style.color='var(--mid)';"
        "msg.textContent='请在电脑上核对数字，再点允许';"
        "for(;;){await new Promise(done=>setTimeout(done,1000));"
        "const w=await fetch('/pair/wait',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});"
        "const a=await w.json();if(a.state==='waiting')continue;"
        "if(a.state==='ok'){location.replace('/');return}"
        "msg.textContent=a.state==='denied'?'电脑已拒绝连接':'请求已过期，请重新扫码';return}}"
        "catch(e){msg.textContent='连接中断，请重新扫码'}"
        "};"
        "</script></body></html>"
    )


def _unpaired_html():
    return (
        "<!doctype html><html lang='zh-CN'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<script>try{localStorage.removeItem('ccdeskList')}catch{}</script>"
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


class _Body:
    """只让处理函数读到这一个请求的正文，没读完的也数得清。"""

    def __init__(self, raw, left):
        self.raw, self.left = raw, left

    def read(self, n=-1):
        data = self.raw.read(self.left if n is None or n < 0 else min(n, self.left))
        self.left -= len(data)
        return data


class PhoneServer(osapi.ExclusiveHTTPServer if WIN else ThreadingHTTPServer):
    allow_reuse_address = False if WIN else True
    request_queue_size = 64
    is_app = False
    daemon_threads = True
    block_on_close = False

    def __init__(self, server_address, handler_cls, ssl_ctx, cert_sans):
        self.sources = {}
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
        # 经转发的手机共用回环地址，仍给局域网保留名额。
        limit = remote.MAX_PAIRS + 8 if self.is_app and ip == "127.0.0.1" else MAX_UNAUTH_PER_IP
        with self._conn_lock:
            if (
                self._reaper_stopped
                or len(self._all_sockets) >= 192
                or len(self._unauth_sockets) >= MAX_UNAUTH
                or (ip and len(self._unauth_by_ip.get(ip, ())) >= limit)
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
                if not self.is_app:
                    _read_plain_http(request, self.server_address[1])
                return
            self.sync_cert()
            try:
                tls_sock = self.ssl_ctx.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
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
            addr = self.sources.get(client_address[1]) if ip == "127.0.0.1" else None
            try:
                tls_sock.do_handshake()
            except OSError as e:
                # 安卓网页组件先断开一次去核对自签证书，这不是被拒。
                if not isinstance(e, ssl.SSLError) or isinstance(e, ssl.SSLEOFError) or "ALERT" in (e.reason or ""):
                    return
                record("被拒", "", addr or ip, "外网" if addr else "局域网")
                return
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


# 枚举可只读的页面和接口。新增路径默认不开放。
VIEW = frozenset(("/", "/vendor/xterm.js", "/vendor/xterm.css", "/vendor/addon-fit.js",
                  "/vendor/addon-unicode11.js", "/api/list", "/api/chat", "/api/tasks",
                  "/api/term", "/api/search", "/api/agents", "/api/doc", "/api/doc-image",
                  "/api/studio", "/api/image", "/api/version", "/api/changelog", "/api/app/relay", "/api/app/update", "/api/app/apk"))


def _lan_source(ip):
    return _is_private_v4(ip)


def stamp(data):
    return hashlib.md5(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


class _Proof:
    def __init__(self):
        self.checking = None
        self.nonce = ""
        self.expires = self.until = self.limit = 0
        self.attempts = {}

    def valid(self, touch=False):
        now = time.monotonic()
        if now >= min(self.until, self.limit):
            return False
        if touch:
            self.until = min(now + 3600, self.limit)
        return True


def _verify(did, source, body):
    with _state_lock:
        dev = next((d for d in _read()["devices"] if d["id"] == did), None)
        if not dev or dev["level"] != "full" or not dev.get("cert"):
            return 403, {}
        state = _proofs.setdefault(did, _Proof())
        now = time.monotonic()
        if body is None:
            state.checking = None
            state.nonce = secrets.token_urlsafe(32)
            state.expires = now + 60
            return 200, dict(id=did, nonce=state.nonce, enrolled=bool(dev.get("verify_key")), ok=state.valid())
        enroll = "enroll" in body
        if enroll and source != "局域网":
            return 403, {}
        # 正在验的也先占一个名额，成功再退回，免得并发请求绕过限制。
        state.attempts = {k: t for k, t in state.attempts.items() if now - t < 60}
        if len(state.attempts) >= 10:
            return 429, {"error": "失败次数太多，请稍后再试"}
        attempt = object()
        state.attempts[attempt] = now
        nonce = state.nonce
        if not nonce or now >= state.expires or not _same_text(nonce, body.get("nonce")):
            return 403, {"error": "请重新验证"}
        state.nonce = ""
        key = body.get("enroll") if enroll else dev.get("verify_key")
        state.checking = attempt
    try:
        purpose = "enroll" if enroll else "verify"
        appgate.verify(key, body.get("sig"), f"ccdesk-{purpose}|{did}|{nonce}")
    except (ValueError, OSError, subprocess.SubprocessError):
        return 403, {"error": "验证失败"}
    with _state_lock:
        # 验签期间可能已取消配对、改权限或换了新的验证请求。
        if _proofs.get(did) is not state or state.checking is not attempt:
            return 403, {}
        state.attempts.pop(attempt, None)
        if enroll:
            data = _read()
            dev = next(d for d in data["devices"] if d["id"] == did)
            dev["verify_key"] = key
            _write(data)
            state.until = 0
            return 200, {"ok": True, "enrolled": True}
        now = time.monotonic()
        state.until, state.limit = now + 3600, now + 24 * 3600
        return 200, {"ok": True, "until": int(time.time()) + 3600}


def make_handler(base_handler):
    """基于 server.Handler 生成手机端 Handler 子类，避免循环 import。"""

    class PhoneHandler(base_handler):
        scheme = "https"
        is_phone = True
        is_app = False

        def cert_hash(self):
            return ""

        def parse_request(self):
            if not super().parse_request():
                return False
            # 默认一问一断。只有 App 入口里完整收发的请求才留着连接，见 end_headers。
            self._may_keep = self.is_app and not self.close_connection
            self.close_connection = True
            self._device_id = self._refresh_cookie = None
            self._auth_checked = False
            self._name = self._level = ""
            self._sends = 0
            if self.command not in ("GET", "POST"):
                self.send_error(403)
                return False
            if (self.headers.defects or "Transfer-Encoding" in self.headers
                    or any(len(self.headers.get_all(k, [])) > 1 for k in
                           ("Content-Length", "Cookie", "X-Token", "Host", "Origin"))
                    or not re.fullmatch("[0-9]{1,10}", self.headers.get("Content-Length", "0"))):
                self.send_error(400)
                return False
            if self.is_app:
                self.rfile = _Body(self._raw, int(self.headers.get("Content-Length", "0")))
            return True

        def handle_expect_100(self):
            self.send_error(400)
            return False

        def handle_one_request(self):
            if self.rfile is not self._raw:
                self.rfile = self._raw
                self.connection.settimeout(KEEP_IDLE)
            self._may_keep, self._device_id, self._etag = False, None, None
            self._operation = None
            if WIN:
                self._read_bytes = 0
            super().handle_one_request()

        def finish(self):
            self.rfile = self._raw
            super().finish()

        def send(self, code, body, kind="application/json"):
            self._sends += 1
            path = urlparse(self.path).path if code == 200 and self._device_id else ""
            if path == "/" or path.startswith("/vendor/"):
                # 走到这里已经验过身份，首页也已经换好了这台设备的令牌。
                raw = body.encode() if isinstance(body, str) else body
                self._etag = 'W/"' + hashlib.sha256(raw).hexdigest() + '"'
                tags = self.headers.get("If-None-Match", "").split(",")
                if any(t.strip().removeprefix("W/") in ("*", self._etag[2:]) for t in tags):
                    self.send_response(304)
                    self.send_header("Cache-Control", "private, no-cache")
                    return self.end_headers()
            # 目录查询用 POST，其他轮询都是 GET。
            if "X-Poll" in (self.headers or {}) and (path == "/api/dirs" or self.command == "GET" and
                    path in ("/api/usage", "/api/git", "/api/tasks", "/api/lib", "/api/spend")):
                v = stamp(body)
                body = {"same": True} if self.headers["X-Poll"] == v else dict(body, stamp=v)
            if self.is_app and re.search(r"\bgzip\b", self.headers.get("Accept-Encoding", "") if self.headers else ""):
                if not isinstance(body, bytes):
                    body = (body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)).encode()
                    kind += "; charset=utf-8"
                # 首页有五百多 KB，走外网时差好几秒。图片等本来就压过的不动。
                if len(body) > 1400 and re.match(r"text/|application/(json|javascript)", kind):
                    body, self._gzip = gzip.compress(body, 5), True
            return super().send(code, body, kind)

        def setup(self):
            super().setup()
            ip, port = self.client_address[:2]
            origin = self.server.sources.get(port) if ip == "127.0.0.1" else None
            self._source = "外网" if origin or not _lan_source(ip) else "局域网"
            self._ip = origin or ip
            self._name = self._level = ""
            self._device_id = None
            self._auth_checked = False
            self._refresh_cookie = None
            self._sent_hdrs = set()
            self._raw = self.rfile
            self._may_keep = False
            self._sends = self._code = 0
            self._gzip = False
            self.headers = None

        def send_response(self, code, message=None):
            self._sent_hdrs = set()
            self._code = code
            if code == 403:
                record("被拒", self._name, self._ip, self._source)
            if 200 <= code < 300 and self._operation:
                with _state_lock:
                    self._operation.valid(touch=True)
            super().send_response(code, message)
            if self._device_id:
                self.send_header("X-Remote", "1" if self._source == "外网" else "0")
            if code == 403 and self._level in ("view", "verify", "enroll"):
                self.send_header("X-Access", self._level)

        def send_header(self, keyword, value):
            if keyword.lower() == "cache-control" and getattr(self, "_etag", None):
                value = "private, no-cache"
                super().send_header("ETag", self._etag)
                super().send_header("Vary", "Accept-Encoding")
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
            if self._gzip:
                super().send_header("Content-Encoding", "gzip")
                self._gzip = False
            # 正文读完、回复由 send 一次写完，下一个请求才不会和这一个混在一起。
            keep = (self._may_keep and self._device_id and self._sends == 1 and self._code not in (401, 403)
                    and (self._code == 304 or "content-length" in self._sent_hdrs) and not self.rfile.left)
            self.close_connection = not keep
            if self.is_app:
                super().send_header("Connection", "keep-alive" if keep else "close")
            super().end_headers()

        def send_error(self, code, message=None, explain=None):
            try:
                self.send(403 if code == 403 else code, "", "text/plain")
            except OSError:
                pass

        def _host_ok(self):
            host = (self.headers.get("Host") or "").lower()
            if len(self.headers.get_all("Host") or []) != 1:
                return False
            return bool(host) and host in {h.lower() for h in allowed_hosts(self.server.server_address[1])}

        def _origin_ok(self, required=False):
            origin = self.headers.get("Origin")
            if origin is None:
                return not required
            if len(self.headers.get_all("Origin")) != 1:
                return False
            host = (self.headers.get("Host") or "").lower()
            return bool(host) and origin.lower() == f"https://{host}"

        def _ensure_device(self, by_cert=False):
            if not self._auth_checked:
                self._auth_checked = True
                with _state_lock:
                    cert = self.cert_hash()
                    devices = _read()["devices"]
                    if self.is_app and not any(d.get("cert") == cert for d in devices):
                        return None
                    if by_cert:
                        did, refresh = authenticate_cert(cert), None
                    else:
                        did, refresh = authenticate_cookie(self.headers.get("Cookie"), cert=cert,
                                                           source=self._source, ip=self._ip)
                    if did:
                        dev = next(d for d in devices if d["id"] == did)
                        self._name = dev["name"]
                        self._level = dev["level"]
                        self._enrolled = bool(dev.get("verify_key"))
                        self._device_id = did
                        self._refresh_cookie = refresh
                        self.server.mark_authed(self.connection, did)
            return self._device_id

        def allowed(self, need_token=True, by_cert=False):
            if not self._host_ok():
                return False
            if not self._origin_ok(required=False):
                return False
            dev_id = self._ensure_device(by_cert)
            if not dev_id:
                return False
            path = urlparse(self.path).path
            media = re.fullmatch(r"/studio-media/p[0-9a-f]{8,16}/(?:export|marker|board-img)/.+", path)
            if self.command != "GET" or (path not in VIEW and not media):
                if self._level == "view":
                    return False
                if self._source == "外网":
                    with _state_lock:
                        self._operation = _proofs.get(dev_id)
                        if not self._operation or not self._operation.valid(touch=True):
                            self._level = "verify" if self._enrolled else "enroll"
                            return False
            return not need_token or _same_text(self.headers.get("X-Token"), device_token(dev_id))

        def _app_verify(self):
            if (not self.is_app or not self._host_ok() or not self._origin_ok()
                    or not self._ensure_device() or self._level == "view"):
                return self.send(403, {})
            try:
                n = self.rfile.left
                body = None
                if self.command == "POST":
                    if not 0 < n <= 2048:
                        raise ValueError
                    raw = self.rfile.read(n)
                    body = json.loads(raw.decode(), object_pairs_hook=remote._unique)
                    if not isinstance(body, dict) or len(raw) != n:
                        raise ValueError
                elif n:
                    raise ValueError
                code, result = _verify(self._device_id, self._source, body)
            except (ValueError, RecursionError, OSError):
                return self.send(400, {"error": "验证请求无效"})
            return self.send(code, result)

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
            if u.path == "/api/app/verify":
                return self._app_verify()
            if not self._host_ok():
                return self.send(403, "", "text/plain")
            if u.path == "/pair" and not self.is_app:
                if not self._origin_ok(required=False):
                    return self.send(403, "", "text/plain")
                _, _, name = addrs()
                return self.send(200, _pair_html(name), "text/html")
            if u.path.startswith("/file/"):
                raw_path = unquote(u.path)
                k = raw_path[len("/file/"):].partition("/")[0]
                bare = not self.headers.get("Cookie")
                if not self.is_app and bare and look.is_web_ticket(k):
                    try:
                        return look.send(self, raw_path)
                    except Exception:
                        return self.send(404, "not found", "text/plain")
                # 预览关在沙箱里，它要的图片、样式、脚本带不上 Cookie。App 这边改认手机证书，
                # 权限和外网验指纹照查不误。
                if not self.allowed(False, by_cert=self.is_app and bare):
                    return self.send(403, "", "text/plain")
                return super().do_GET()
            if u.path == "/":
                if not self._origin_ok(required=False):
                    return self.send(403, "", "text/plain")
                if not self.allowed(False):
                    if self.is_app:
                        return self.send(403, _unpaired_html(), "text/html")
                    return self.send(200, _unpaired_html(), "text/html")
                return super().do_GET()
            if not self.allowed(False):
                return self.send(403, "", "text/plain")
            if u.path == "/api/app/relay":
                # App 自己来取，不经过网页，所以没有页面令牌；上面已验过证书和 Cookie。
                if not self.is_app:
                    return self.send(403, "", "text/plain")
                need = parse_qs(u.query).get("need") == ["1"]
                return self.send(200, {"relay": _relay_info(self._device_id, need)})
            if u.path == "/api/phone":
                if not self.allowed(True):
                    return self.send(403, {"error": "请刷新页面"})
                return self.send(400, {"error": "这项操作只能在电脑上进行"})
            return super().do_GET()

        def _do_pair_post(self, path):
            app = path.startswith("/pair/app")
            if (self.is_app or not _lan_source(self.client_address[0])
                    or not self._host_ok() or not self._origin_ok(required=not app)):
                return self.send(403, "", "text/plain")
            try:
                n = int(self.headers.get("Content-Length", "0"))
                if not 0 < n <= (4096 if app else 1024):
                    raise ValueError
                raw = self.rfile.read(n)
                if WIN:
                    self._read_bytes = len(raw)
                body = json.loads(raw.decode(), object_pairs_hook=remote._unique)
                if not isinstance(body, dict) or len(raw) != n:
                    raise ValueError
                if path.endswith("/wait"):
                    result, self._refresh_cookie = _wait_pair(body, app)
                else:
                    result = _begin_pair(body, app, self.headers.get("User-Agent"), self._ip)
                return self.send(200, result)
            except Problem as e:
                return self.send(400, {"error": str(e)})
            except (ValueError, OSError, RecursionError, subprocess.SubprocessError):
                return self.send(400, {"error": "连接请求无效，请重新扫码"})

        def do_POST(self):
            u = urlparse(self.path)
            if u.path == "/api/app/verify":
                return self._app_verify()
            if not self.is_app and u.path in ("/pair", "/pair/wait", "/pair/app", "/pair/app/wait"):
                return self._do_pair_post(u.path)
            if not self._origin_ok(required=True) or not self.allowed(True) or u.path.startswith("/pair"):
                error = "手机端仅支持只读查看剪辑工作台" if u.path == "/api/studio" else "请刷新页面"
                return self.send(403, {"error": error})
            if u.path in ("/api/quit", "/api/phone", "/api/agents"):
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
            srv = PhoneServer((BIND, p), hcls, ctx, sans)
        except OSError:
            _last_error = f"端口 {p} 已被其他程序占用，手机访问暂时无法启动"
            return False
        th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, name="phone-lan", daemon=True)
        th.start()
        _server = srv
        _thread = th
        srv.stopping = threading.Event()
        threading.Thread(target=_maintenance, args=(srv,), daemon=True, name="phone-expiry").start()
        _expire()
        _sync_relay(remote.read(DIR))
        _last_error = ""
        return True


def _ensure_gate():
    global _gate
    if _gate is None:
        port = int(os.environ.get("CS_APP_PORT") or _base_port + 2)
        _gate = appgate.start(_handler_base, port)
    return _gate


def _stop_gate():
    global _gate
    remote.restart()
    if _gate:
        srv, _gate = _gate, None
        srv.disconnect_all()
        srv.shutdown()
        srv.server_close()


def _sync_relay(cfg):
    global _gate_error
    _gate_error = ""
    try:
        apps = [d for d in _read()["devices"] if d.get("cert") and time.time() - d["seen"] < EXPIRE]
        if not _server or not apps:
            _stop_gate()
            return
        gate = _ensure_gate()
        hashes = [d["relay_hash"] for d in apps if d.get("relay_hash")]
        remote.restart(cfg, gate, hashes)
    except Exception:
        remote.restart()
        _gate_error = "App 连接启动失败，请检查端口和证书"


def _relay_info(dev_id, need):
    """转发设置。本机只存令牌的摘要，App 说手里没有时就换发一个新的，旧的作废。"""
    with _state_lock:
        cfg = remote.read(DIR)
        info = remote.settings(cfg)
        if info and need:
            data = _read()
            dev = next((d for d in data["devices"] if d["id"] == dev_id and d.get("cert")), None)
            if not dev:
                return None
            token = secrets.token_bytes(32)
            dev["relay_hash"] = remote.encode(hashlib.sha256(token).digest())
            _write(data)
            _sync_relay(cfg)
            info["t"] = remote.encode(token)
        return info


def _disconnect(dev):
    _proofs.pop(dev["id"], None)
    _online.pop(dev["id"], None)
    _leave(lambda did, last: did == dev["id"])
    for srv in (_server, _gate):
        if srv:
            srv.disconnect_device(dev["id"])


def _check_relay(data):
    cfg = remote.read(DIR)
    if cfg.get("on"):
        now, days = int(time.time()), data.get("days", 7)
        if not data.get("last_remote"):
            # 旧版没记外网使用时间，从升级时开始算。
            data["last_remote"] = now
            _write(data)
        elif days and now - data["last_remote"] >= days * 86400:
            cfg = remote.save(DIR, dict(do="relay", on=False))
            remote.restart()
            data["closed_days"] = days
            _write(data)
    return cfg


def _expire():
    with _state_lock:
        _pending_now()
        data = _read()
        _check_relay(data)
        expired = [d for d in data["devices"] if time.time() - d["seen"] >= EXPIRE]
        if expired:
            for d in expired:
                _disconnect(d)
                data["devices"].remove(d)
                record("取消", d["name"], d.get("ip", ""), d.get("source", "局域网"))
            _write(data)
            _sync_relay(remote.read(DIR))


def _maintenance(srv):
    while not srv.stopping.wait(30):
        with _state_lock:
            if _server is not srv:
                return
            try:
                now = time.monotonic()
                _leave(lambda did, last: now - last > VISIT_GAP and not _live(did))
                _expire()
            except OSError:
                pass


def stop():
    """停止手机端监听并立即断开全部手机连接（保留已配对名单）。"""
    global _server, _thread
    with _state_lock:
        _pending.clear()
        _proofs.clear()
        _leave()
        _stop_gate()
        srv, th = _server, _thread
        _server = None
        _thread = None
        clear_pair_code()
    if srv is not None:
        srv.stopping.set()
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
        result = {"on": _server is not None, "n": len(d["devices"])}
        if _server:
            result["pending"] = [p["id"] for p in _pending_now()]
        return result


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
        data = _read()
        cfg = _check_relay(data)
        err = _last_error or _gate_error
        if is_on and not primary and not err:
            err = "当前没有连上 Wi‑Fi 或局域网，手机暂时连不上"
        now_m = time.monotonic()
        devices = []
        for dev in data["devices"]:
            did = dev["id"]
            online = bool(
                is_on and (
                    (srv is not None and srv.has_live_socket(did))
                    or (_gate is not None and _gate.has_live_socket(did))
                    or (did in _online and now_m - _online[did] < ONLINE_WINDOW)
                )
            )
            devices.append({
                "id": did,
                "name": dev["name"],
                "added": dev["added"],
                "seen": dev["seen"],
                "online": online,
                "level": dev["level"],
                "enrolled": bool(dev.get("verify_key")),
                "verified": did in _proofs and _proofs[did].valid(),
                "kind": "App" if dev.get("cert") else "浏览器",
                "source": dev.get("source", ""),
                "ip": dev.get("ip", ""),
            })
        code, left = _active_pair_code()
        qr_mat = []
        link = ""
        if is_on and code and primary:
            try:
                link = _pair_link(primary, code, ips, p, name)
                if _pair.get("image", (None,))[0] != link:
                    _pair["image"] = (link, qr.encode(link))
                qr_mat = _pair["image"][1]
            except (OSError, subprocess.SubprocessError, ValueError):
                err = "无法生成连接链接，请检查加密证书"
                code, left, link = "", 0, ""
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
            "link": link,
            "relay": dict(remote.public(cfg), notify=data.get("notify", True), days=data.get("days", 7),
                          closed_days=data.get("closed_days", 0)),
            "pending": _pending_now(),
            "left": left,
        }


def action(body):
    """处理 POST /api/phone {do, id?}。"""
    global _last_error
    if not isinstance(body, dict):
        raise Problem("请求无效")
    do = body.get("do")
    if do == "log":
        return {"log": recent()}
    if do in ("allow", "deny"):
        _decide(body.get("id"), body.get("level", "") if do == "allow" else None)
        return status()
    if do == "panic":
        with _state_lock:
            # 先断连接，磁盘出错也不能继续接受请求。
            stop()
            _online.clear()
            data = _read()
            _write(dict(data, on=False, devices=[], closed_days=0))
            for d in data["devices"]:
                record("取消", d["name"], d.get("ip", ""), d.get("source", "局域网"))
            if remote.read(DIR):
                remote.save(DIR, {"do": "relay", "on": False})
        return status()
    if do in ("relay", "relayclear"):
        with _state_lock:
            data = _read()
            if "notify" in body:
                if type(body["notify"]) is not bool:
                    raise Problem("请选择是否提醒")
                data["notify"] = body["notify"]
            if "days" in body:
                if type(body["days"]) is not int or body["days"] not in (0, 7, 30):
                    raise Problem("请选择自动关闭的天数")
                data["days"] = body["days"]
            if do == "relayclear" or "on" in body or "line" in body:
                was_on = remote.read(DIR).get("on")
                try:
                    cfg = remote.save(_ensure_dir(), body)
                except remote.Problem as e:
                    raise Problem(str(e)) from None
                if cfg.get("on") and (not was_on or "line" in body):
                    data["last_remote"] = int(time.time())
                data.pop("closed_days", None)
                _sync_relay(cfg)
            _write(data)
        return status()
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
    if do in ("drop", "level"):
        with _state_lock:
            data = _read()
            dev = next((x for x in data["devices"] if x["id"] == body.get("id")), None)
            if not dev:
                raise Problem("这台设备已经不在配对名单里了")
            if do == "level":
                if body.get("level") not in ("full", "view"):
                    raise Problem("请选择权限")
                dev["level"] = body["level"]
            else:
                data["devices"].remove(dev)
            _write(data)
            _disconnect(dev)
            if do == "drop":
                record("取消", dev["name"], dev.get("ip", ""), dev.get("source", "局域网"))
                _sync_relay(remote.read(DIR))
        return status()
    raise Problem("不支持这项操作")


def protected(path):
    """文件预览也不能充当密钥下载接口，解析软链接及大小写别名。"""
    if not isinstance(path, str) or "\0" in path:
        return True
    if WIN:
        raw = path.strip()
        if not raw or osapi.win_is_extended(raw) or osapi.win_is_drive_rel(raw) or osapi.win_has_ads(raw) or osapi.win_is_unc(raw):
            return True
        if raw == "/":
            return False
        exp = osapi.win_expand(raw, str(Path.home()))
        if not exp:
            return True
        pdir_raw = os.path.realpath(DIR) if os.name == "nt" else str(DIR)
        ag_raw = os.path.realpath(HERE / "agents.json") if os.name == "nt" else str(HERE / "agents.json")
        pdir = osapi.win_long(pdir_raw) or osapi.win_norm(pdir_raw)
        ag = osapi.win_long(ag_raw) or osapi.win_norm(ag_raw)
        if not pdir or not ag:
            return True
        norm = osapi.win_long(exp)
        if norm and (osapi.win_inside(norm, pdir) or osapi.win_eq(norm, ag)):
            return True
        resolved = os.path.realpath(exp) if os.name == "nt" else exp
        real_s = osapi.win_long(resolved)
        if not real_s:
            return True
        if osapi.win_inside(real_s, pdir) or osapi.win_eq(real_s, ag):
            return True
        try:
            real = Path(real_s)
            ag_p = Path(ag)
            pdir_p = Path(pdir)
            if ag_p.exists() and real.exists() and real.samefile(ag_p):
                return True
            if pdir_p.exists() and real.exists():
                if real.parent.samefile(pdir_p):
                    return True
                if real.stat().st_nlink > 1 and real.is_file():
                    for cur, _, files in os.walk(pdir_p):
                        for fn in files:
                            if real.samefile(os.path.join(cur, fn)):
                                return True
        except (OSError, ValueError):
            return True
        return False
    real = Path(os.path.realpath(os.path.normpath(os.path.expanduser(path))))
    protected_dir = DIR.resolve()
    if protected_dir in real.parents or real == protected_dir or real == HERE / "agents.json":
        return True
    try:
        if (HERE / "agents.json").exists() and real.exists() and real.samefile(HERE / "agents.json"):
            return True
        if protected_dir.exists() and (real.parent.samefile(protected_dir) or
                (real.exists() and real.stat().st_nlink > 1 and real.is_file() and
                 any(real.samefile(p) for p in protected_dir.iterdir()))):
            return True
    except (OSError, ValueError):
        return True
    return False
