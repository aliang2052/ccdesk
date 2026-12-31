"""网页与移动设备预览：本地开发端口探测、Android (adb/AVD)、iOS Simulator (simctl) 与鸿蒙 (hdc) 统一桥接。"""
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path

HOME = Path.home()

_ADB_CANDIDATES = (
    HOME / "Desktop/Tools/android-sdk-macosx/platform-tools/adb",
    HOME / "Library/Android/sdk/platform-tools/adb",
    Path("/opt/homebrew/bin/adb"),
    Path("/usr/local/bin/adb"),
)
_EMU_CANDIDATES = (
    HOME / "Desktop/Tools/android-sdk-macosx/emulator/emulator",
    HOME / "Desktop/Tools/android-sdk-macosx/tools/emulator",
    HOME / "Library/Android/sdk/emulator/emulator",
)
_HDC_CANDIDATES = (
    Path("/Applications/DevEco-Studio.app/Contents/sdk/default/openharmony/toolchains/hdc"),
    Path("/Applications/DevEco-Studio.app/Contents/sdk/default/hms/toolchains/hdc"),
    HOME / "Library/Huawei/Sdk/openharmony/toolchains/hdc",
)
_HM_EMU_CANDIDATES = (
    Path("/Applications/DevEco-Studio.app/Contents/tools/emulator/Emulator"),
    HOME / "Library/Huawei/Sdk/emulator/Emulator",
)

_ANDROID_KEYS = {
    "back": "4",
    "home": "3",
    "recent": "187",
    "enter": "66",
    "power": "26",
    "volup": "24",
    "voldown": "25",
}
_HARMONY_KEYS = {
    "back": "Back",
    "home": "Home",
    "recent": "RecentApps",
    "enter": "2054",
}

_SKIP_PROCS = {
    "ControlCe", "rapportd", "AirPlayXP", "sharingd", "mDNSRespo", "WiFiAgent",
    "identitys", "mysqld", "postgres", "redis-ser", "mongod", "mongos",
    "ssh", "sshd", "cupsd", "launchd", "antigravi", "language_", "Cursor",
    "Code", "Electron", "Google", "Chrome", "Arc", "Safari", "WeChat",
    "Lark", "Feishu", "adb", "qemu-syst", "Simulator",
}

_shot_locks = {}
_shot_meta = {}  # dev_id -> (w, h, ts)
_meta_lock = threading.Lock()


class Problem(Exception):
    pass


def _find_bin(name, candidates):
    hit = shutil.which(name)
    if hit:
        return hit
    for p in candidates:
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    return ""


def _adb():
    return _find_bin("adb", _ADB_CANDIDATES)


def _emulator():
    return _find_bin("emulator", _EMU_CANDIDATES)


def _xcrun():
    return _find_bin("xcrun", (Path("/usr/bin/xcrun"),))


def _hdc():
    hit = _find_bin("hdc", _HDC_CANDIDATES)
    if hit:
        return hit
    for root in (HOME / "Library/OpenHarmony/Sdk", HOME / "Library/Huawei/Sdk"):
        if root.is_dir():
            for p in root.rglob("hdc"):
                if p.is_file() and os.access(p, os.X_OK):
                    return str(p)
    return ""


def _hm_emulator():
    for p in _HM_EMU_CANDIDATES:
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
    hit = shutil.which("Emulator")
    if hit and any(k in hit.lower() for k in ("deveco", "huawei", "harmony")):
        return hit
    return ""


def _run(cmd, timeout=8, text=True):
    try:
        return subprocess.run(cmd, capture_output=True, text=text, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Problem(f"命令执行失败：{e}")


def _png_size(data):
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    return 0, 0


def _jpeg_size(data):
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return 0, 0
    i, n = 2, len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9, 0x01) or 0xD0 <= marker <= 0xD7:
            continue
        if i + 2 > n:
            break
        seg_len = struct.unpack(">H", data[i:i + 2])[0]
        if seg_len < 2 or i + seg_len > n:
            break
        if marker in (0xC0, 0xC1, 0xC2, 0xC3) and seg_len >= 7:
            h, w = struct.unpack(">HH", data[i + 3:i + 7])
            return w, h
        i += seg_len
    return 0, 0


def _local_ports(exclude_ports=()):
    """探测本机正在监听的常见开发服务器端口，供网页预览一键打开。"""
    skip = set(exclude_ports or ())
    out, seen = [], set()
    try:
        r = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fpcn"],
            capture_output=True, text=True, timeout=3, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    proc = ""
    for line in r.stdout.splitlines():
        if not line:
            continue
        tag, val = line[0], line[1:]
        if tag == "c":
            proc = val
        elif tag == "n":
            m = re.search(r":(\d+)$", val)
            if not m:
                continue
            port = int(m.group(1))
            if port in skip or port in seen or port < 1024 or port > 65000 or 47820 <= port <= 47830:
                continue
            if any(proc.startswith(s) for s in _SKIP_PROCS) or "AirPlay" in proc:
                continue
            # 只优先列常见 Web 开发进程/端口，避免把系统后台端口全列出来
            is_web_port = port in (3000, 3001, 3002, 4000, 4173, 4200, 4321, 5000, 5001, 5173, 5174, 5175, 5500, 8000, 8080, 8081, 8088, 8888, 9000, 9090)
            is_web_proc = proc.lower() in ("node", "bun", "deno", "vite", "python", "python3", "python3.1", "python3.13", "ruby", "go", "hugo", "caddy", "nginx", "php", "uvicorn", "flask", "next-serv")
            if not (is_web_port or is_web_proc):
                continue
            seen.add(port)
            out.append({
                "port": port,
                "url": f"http://127.0.0.1:{port}/",
                "proc": proc,
            })
    out.sort(key=lambda x: x["port"])
    return out[:12]


def _android_avds():
    avd_dir = HOME / ".android/avd"
    if not avd_dir.is_dir():
        return []
    names = []
    for p in sorted(avd_dir.glob("*.ini")):
        name = p.stem
        if name and (avd_dir / f"{name}.avd").is_dir():
            names.append(name)
    return names


def _android_devices(adb_bin, emu_bin):
    items = []
    running_avds = set()
    if adb_bin:
        try:
            r = _run([adb_bin, "devices", "-l"], timeout=5)
            for line in r.stdout.splitlines()[1:]:
                line = line.strip()
                if not line:
                    continue
                parts = line.split()
                if len(parts) < 2:
                    continue
                serial, state = parts[0], parts[1]
                kv = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
                model = (kv.get("model") or kv.get("device") or serial).replace("_", " ")
                is_emu = serial.startswith("emulator-")
                avd_name = ""
                if is_emu and state == "device":
                    try:
                        ar = _run([adb_bin, "-s", serial, "shell", "getprop", "ro.boot.qemu.avd_name"], timeout=2)
                        avd_name = ar.stdout.strip()
                        if avd_name:
                            running_avds.add(avd_name)
                    except Problem:
                        pass
                label = f"{avd_name} ({serial})" if avd_name else (f"{model} ({serial})" if model != serial else serial)
                items.append({
                    "id": f"android:{serial}",
                    "platform": "android",
                    "serial": serial,
                    "name": label,
                    "state": "online" if state == "device" else state,
                    "can_interact": state == "device",
                    "can_boot": False,
                    "can_shutdown": is_emu and state == "device",
                })
        except Problem:
            pass
    for avd in _android_avds():
        if avd in running_avds:
            continue
        items.append({
            "id": f"avd:{avd}",
            "platform": "android",
            "serial": avd,
            "name": f"{avd}（Android 模拟器）",
            "state": "shutdown",
            "can_interact": False,
            "can_boot": bool(emu_bin),
            "can_shutdown": False,
        })
    return items


def _ios_devices(xcrun_bin):
    if not xcrun_bin:
        return []
    try:
        r = _run([xcrun_bin, "simctl", "list", "devices", "available", "-j"], timeout=6)
        data = json.loads(r.stdout or "{}")
    except (Problem, ValueError):
        return []
    booted, shutdown = [], []
    for runtime, devs in (data.get("devices") or {}).items():
        if "iOS" not in runtime:
            continue
        m = re.search(r"iOS[- ](\d+)[-.](\d+)", runtime)
        ver = f"iOS {m.group(1)}.{m.group(2)}" if m else "iOS"
        for d in devs or ():
            if not d.get("isAvailable", True):
                continue
            udid = d.get("udid") or ""
            name = d.get("name") or udid
            st = (d.get("state") or "").lower()
            is_on = st == "booted"
            row = {
                "id": f"ios:{udid}",
                "platform": "ios",
                "serial": udid,
                "name": f"{name} ({ver})",
                "state": "online" if is_on else "shutdown",
                "can_interact": False,
                "can_boot": not is_on,
                "can_shutdown": is_on,
            }
            (booted if is_on else shutdown).append(row)
    return booted + shutdown[:8]


def _harmony_emulators(hm_emu_bin):
    if not hm_emu_bin:
        return []
    try:
        r = _run([hm_emu_bin, "-list", "-details"], timeout=5)
        raw = json.loads(r.stdout or "[]")
        if not isinstance(raw, list):
            return []
    except (Problem, ValueError):
        return []
    out = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        running = str(item.get("isRunning") or "").lower() == "true"
        out.append({
            "name": name,
            "running": running,
            "os_version": str(item.get("os.osVersion") or "").strip(),
            "hdc_port": str(item.get("hw.hdc.port") or "").strip(),
        })
    return out


def _harmony_local_port(serial):
    m = re.fullmatch(r"(?:127\.0\.0\.1|localhost):(\d+)", serial or "")
    return int(m.group(1)) if m else 0


def _harmony_pid_for_port(port):
    """通过本地监听端口反查鸿蒙 Emulator 进程 PID 和实例名。"""
    if not port:
        return 0, ""
    try:
        r = subprocess.run(
            ["/usr/sbin/lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp"],
            capture_output=True, text=True, timeout=2, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 0, ""
    for line in r.stdout.splitlines():
        if not line.startswith("p"):
            continue
        try:
            pid = int(line[1:])
        except ValueError:
            continue
        try:
            pr = subprocess.run(
                ["/bin/ps", "-p", str(pid), "-o", "command="],
                capture_output=True, text=True, timeout=2, stdin=subprocess.DEVNULL,
            )
            cmd = (pr.stdout or "").strip()
        except (OSError, subprocess.TimeoutExpired):
            continue
        if "/Emulator" not in cmd and not cmd.startswith("Emulator "):
            continue
        m = re.search(r"(?:-start|-hvd)\s+(\S+)", cmd)
        return pid, (m.group(1) if m else "")
    return 0, ""


def _resolve_harmony_instance(serial, emus):
    port = _harmony_local_port(serial)
    pid, name = _harmony_pid_for_port(port) if port else (0, "")
    running = [e for e in emus if e["running"]]
    if not name and port:
        for e in running:
            if e["hdc_port"] == str(port):
                name = e["name"]
                break
    if not name and port and len(running) == 1:
        name = running[0]["name"]
    return pid, name


def _harmony_devices(hdc_bin, hm_emu_bin):
    items = []
    emus = _harmony_emulators(hm_emu_bin)
    matched_emus = set()
    if hdc_bin:
        try:
            r = _run([hdc_bin, "list", "targets"], timeout=4)
            for line in r.stdout.splitlines():
                serial = line.strip()
                if not serial or serial == "[Empty]":
                    continue
                pid, inst_name = _resolve_harmony_instance(serial, emus)
                if inst_name:
                    matched_emus.add(inst_name)
                is_emu = bool(inst_name or pid)
                label = f"{inst_name} ({serial})" if inst_name else (f"鸿蒙模拟器 ({serial})" if is_emu else f"鸿蒙设备 ({serial})")
                items.append({
                    "id": f"harmony:{serial}",
                    "platform": "harmony",
                    "serial": serial,
                    "name": label,
                    "state": "online",
                    "can_interact": True,
                    "can_boot": False,
                    "can_shutdown": is_emu,
                })
        except Problem:
            pass
    for e in emus:
        if e["running"] or e["name"] in matched_emus:
            continue
        os_ver = e["os_version"]
        items.append({
            "id": f"hmemu:{e['name']}",
            "platform": "harmony",
            "serial": e["name"],
            "name": f"{e['name']}（鸿蒙模拟器" + (f" · {os_ver}" if os_ver else "") + "）",
            "state": "shutdown",
            "can_interact": False,
            "can_boot": bool(hm_emu_bin),
            "can_shutdown": False,
        })
    return items


def list_devices(exclude_ports=()):
    adb_bin, emu_bin, xcrun_bin, hdc_bin, hm_emu_bin = _adb(), _emulator(), _xcrun(), _hdc(), _hm_emulator()
    devices = _android_devices(adb_bin, emu_bin) + _ios_devices(xcrun_bin) + _harmony_devices(hdc_bin, hm_emu_bin)
    # 在线设备排最前面
    devices.sort(key=lambda d: (0 if d["state"] == "online" else 1, d["platform"], d["name"]))
    return {
        "tools": {"adb": bool(adb_bin), "emulator": bool(emu_bin), "ios": bool(xcrun_bin), "hdc": bool(hdc_bin), "hm_emulator": bool(hm_emu_bin)},
        "devices": devices,
        "ports": _local_ports(exclude_ports),
    }


def _parse_id(dev_id):
    if not isinstance(dev_id, str) or ":" not in dev_id:
        raise Problem("设备编号无效")
    kind, serial = dev_id.split(":", 1)
    if kind not in ("android", "avd", "ios", "harmony", "hmemu") or not re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", serial):
        raise Problem("设备编号无效")
    return kind, serial


def _device_lock(dev_id):
    with _meta_lock:
        lk = _shot_locks.get(dev_id)
        if lk is None:
            lk = threading.Lock()
            _shot_locks[dev_id] = lk
        return lk


def screenshot(dev_id):
    """截取设备当前画面，返回 (mime, bytes, width, height)。"""
    kind, serial = _parse_id(dev_id)
    with _device_lock(dev_id):
        if kind == "android":
            adb_bin = _adb()
            if not adb_bin:
                raise Problem("本机未找到 adb")
            r = _run([adb_bin, "-s", serial, "exec-out", "screencap", "-p"], timeout=10, text=False)
            data = r.stdout or b""
            if r.returncode != 0 or not data.startswith(b"\x89PNG"):
                err = (r.stderr or b"").decode("utf-8", "ignore").strip()
                raise Problem("Android 截屏失败" + (f"：{err}" if err else "，请确认设备在线且已解锁"))
            w, h = _png_size(data)
            with _meta_lock:
                _shot_meta[dev_id] = (w, h, time.time())
            return "image/png", data, w, h

        if kind == "ios":
            xcrun_bin = _xcrun()
            if not xcrun_bin:
                raise Problem("本机未找到 xcrun")
            r = _run([xcrun_bin, "simctl", "io", serial, "screenshot", "--type=jpeg", "-"], timeout=10, text=False)
            data = r.stdout or b""
            if r.returncode != 0 or not data.startswith(b"\xff\xd8"):
                err = (r.stderr or b"").decode("utf-8", "ignore").strip()
                raise Problem("iOS 模拟器截屏失败" + (f"：{err}" if err else "，请先启动模拟器"))
            w, h = _jpeg_size(data)
            with _meta_lock:
                _shot_meta[dev_id] = (w, h, time.time())
            return "image/jpeg", data, w, h

        if kind == "harmony":
            hdc_bin = _hdc()
            if not hdc_bin:
                raise Problem("本机未找到 hdc（需先安装 DevEco Studio）")
            remote = "/data/local/tmp/_ccdesk_shot.jpeg"
            _run([hdc_bin, "-t", serial, "shell", "snapshot_display", "-f", remote], timeout=8)
            with tempfile.NamedTemporaryFile(suffix=".jpeg", delete=False) as tf:
                local = tf.name
            try:
                _run([hdc_bin, "-t", serial, "file", "recv", remote, local], timeout=8)
                data = Path(local).read_bytes()
            finally:
                try:
                    os.unlink(local)
                except OSError:
                    pass
            if not data:
                raise Problem("鸿蒙设备截屏失败")
            w, h = _jpeg_size(data)
            with _meta_lock:
                _shot_meta[dev_id] = (w, h, time.time())
            return "image/jpeg", data, w, h

        raise Problem("模拟器未启动，请先点击启动")


def _device_size(dev_id):
    with _meta_lock:
        hit = _shot_meta.get(dev_id)
    if hit and hit[0] > 0 and hit[1] > 0:
        return hit[0], hit[1]
    kind, serial = _parse_id(dev_id)
    if kind == "android":
        adb_bin = _adb()
        if adb_bin:
            try:
                r = _run([adb_bin, "-s", serial, "shell", "wm", "size"], timeout=4)
                m = re.findall(r"(\d+)x(\d+)", r.stdout or "")
                if m:
                    w, h = int(m[-1][0]), int(m[-1][1])
                    with _meta_lock:
                        _shot_meta[dev_id] = (w, h, time.time())
                    return w, h
            except Problem:
                pass
    _, _, w, h = screenshot(dev_id)
    if w > 0 and h > 0:
        return w, h
    raise Problem("无法获取设备分辨率")


def _norm_xy(dev_id, x, y):
    try:
        fx, fy = float(x), float(y)
    except (TypeError, ValueError):
        raise Problem("坐标无效")
    w, h = _device_size(dev_id)
    px = max(0, min(w - 1, int(round(fx * w))))
    py = max(0, min(h - 1, int(round(fy * h))))
    return px, py


def _escape_adb_text(text):
    # adb shell input text 的安全转义；非 ASCII 提示用户
    if not text:
        return ""
    if any(ord(c) > 127 for c in text):
        raise Problem("adb input 暂不支持直接输入中文，请用英文或直接在模拟器里输入")
    out = []
    for ch in text:
        if ch == " ":
            out.append("%s")
        elif ch in "\\'\"`$&|;()<>*?[]{}~#!":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


def act(body, save_file_fn=None):
    do = body.get("do")
    dev_id = body.get("id")
    kind, serial = _parse_id(dev_id)

    if do == "boot":
        if kind == "avd":
            emu_bin = _emulator()
            if not emu_bin:
                raise Problem("本机未找到 Android emulator 程序")
            if serial not in _android_avds():
                raise Problem(f"找不到 Android 模拟器：{serial}")
            subprocess.Popen(
                [emu_bin, "-avd", serial, "-no-snapshot-save"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"ok": True, "message": f"正在启动 Android 模拟器 {serial}，约 10–30 秒后上线"}
        if kind == "ios":
            xcrun_bin = _xcrun()
            if not xcrun_bin:
                raise Problem("本机未找到 xcrun")
            r = _run([xcrun_bin, "simctl", "boot", serial], timeout=15)
            if r.returncode != 0 and "Booted" not in (r.stderr or ""):
                raise Problem("启动 iOS 模拟器失败：" + (r.stderr or "").strip())
            # 后台打开 Simulator 进程（-g 不抢浏览器焦点），这样渲染帧才会刷新
            subprocess.Popen(
                ["open", "-g", "-a", "Simulator", "--args", "-CurrentDeviceUDID", serial],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"ok": True, "message": "正在启动 iOS 模拟器，几秒后自动刷新画面"}
        if kind == "hmemu":
            hm_emu_bin = _hm_emulator()
            if not hm_emu_bin:
                raise Problem("本机未找到鸿蒙 Emulator 程序")
            names = {e["name"] for e in _harmony_emulators(hm_emu_bin)}
            if serial not in names:
                raise Problem(f"找不到鸿蒙模拟器：{serial}")
            subprocess.Popen(
                [hm_emu_bin, "-start", serial],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                start_new_session=True,
            )
            return {"ok": True, "message": f"正在启动鸿蒙模拟器 {serial}，约 10–30 秒后上线"}
        raise Problem("该设备无需启动")

    if do == "shutdown":
        if kind == "android" and serial.startswith("emulator-"):
            adb_bin = _adb()
            if not adb_bin:
                raise Problem("本机未找到 adb")
            _run([adb_bin, "-s", serial, "emu", "kill"], timeout=8)
            return {"ok": True, "message": f"已关闭 {serial}"}
        if kind == "ios":
            xcrun_bin = _xcrun()
            if not xcrun_bin:
                raise Problem("本机未找到 xcrun")
            _run([xcrun_bin, "simctl", "shutdown", serial], timeout=10)
            return {"ok": True, "message": "已关闭 iOS 模拟器"}
        if kind == "harmony":
            hm_emu_bin = _hm_emulator()
            emus = _harmony_emulators(hm_emu_bin)
            pid, inst_name = _resolve_harmony_instance(serial, emus)
            if hm_emu_bin and inst_name:
                r = _run([hm_emu_bin, "-stop", inst_name], timeout=15)
                if r.returncode == 0:
                    return {"ok": True, "message": f"已关闭鸿蒙模拟器 {inst_name}"}
                if pid:
                    try:
                        os.kill(pid, signal.SIGTERM)
                        return {"ok": True, "message": f"已关闭鸿蒙模拟器 {inst_name}"}
                    except OSError:
                        pass
                err = (r.stderr or r.stdout or "").strip()
                raise Problem("关闭鸿蒙模拟器失败" + (f"：{err}" if err else ""))
            if pid:
                try:
                    os.kill(pid, signal.SIGTERM)
                    return {"ok": True, "message": f"已关闭鸿蒙模拟器 ({serial})"}
                except OSError as e:
                    raise Problem(f"关闭鸿蒙模拟器失败：{e}")
            raise Problem("仅支持关闭本机运行的鸿蒙模拟器，真机不支持远程关闭")
        raise Problem("该设备不支持远程关闭")

    if do == "tap":
        px, py = _norm_xy(dev_id, body.get("x"), body.get("y"))
        if kind == "android":
            adb_bin = _adb()
            if not adb_bin:
                raise Problem("本机未找到 adb")
            _run([adb_bin, "-s", serial, "shell", "input", "tap", str(px), str(py)], timeout=6)
            return {"ok": True, "px": px, "py": py}
        if kind == "harmony":
            hdc_bin = _hdc()
            if not hdc_bin:
                raise Problem("本机未找到 hdc")
            _run([hdc_bin, "-t", serial, "shell", "uitest", "uiInput", "click", str(px), str(py)], timeout=6)
            return {"ok": True, "px": px, "py": py}
        raise Problem("该设备暂不支持网页点击注入")

    if do == "swipe":
        px1, py1 = _norm_xy(dev_id, body.get("x1"), body.get("y1"))
        px2, py2 = _norm_xy(dev_id, body.get("x2"), body.get("y2"))
        ms = max(80, min(1500, int(body.get("ms") or 260)))
        if kind == "android":
            adb_bin = _adb()
            if not adb_bin:
                raise Problem("本机未找到 adb")
            _run([adb_bin, "-s", serial, "shell", "input", "swipe", str(px1), str(py1), str(px2), str(py2), str(ms)], timeout=6)
            return {"ok": True}
        if kind == "harmony":
            hdc_bin = _hdc()
            if not hdc_bin:
                raise Problem("本机未找到 hdc")
            _run([hdc_bin, "-t", serial, "shell", "uitest", "uiInput", "swipe", str(px1), str(py1), str(px2), str(py2), "600"], timeout=6)
            return {"ok": True}
        raise Problem("该设备暂不支持网页滑动注入")

    if do == "key":
        k = str(body.get("key") or "").lower()
        if kind == "android":
            code = _ANDROID_KEYS.get(k)
            if not code:
                raise Problem("不支持的按键")
            adb_bin = _adb()
            if not adb_bin:
                raise Problem("本机未找到 adb")
            _run([adb_bin, "-s", serial, "shell", "input", "keyevent", code], timeout=6)
            return {"ok": True}
        if kind == "harmony":
            code = _HARMONY_KEYS.get(k)
            if not code:
                raise Problem("不支持的按键")
            hdc_bin = _hdc()
            if not hdc_bin:
                raise Problem("本机未找到 hdc")
            _run([hdc_bin, "-t", serial, "shell", "uitest", "uiInput", "keyEvent", code], timeout=6)
            return {"ok": True}
        raise Problem("该设备暂不支持按键注入")

    if do == "text":
        text = str(body.get("text") or "")
        if not text:
            raise Problem("请输入文字")
        if kind == "android":
            adb_bin = _adb()
            if not adb_bin:
                raise Problem("本机未找到 adb")
            escaped = _escape_adb_text(text)
            _run([adb_bin, "-s", serial, "shell", "input", "text", escaped], timeout=6)
            return {"ok": True, "message": "已输入文字"}
        raise Problem("该设备暂不支持文字输入")

    if do == "open_url":
        url = str(body.get("url") or "").strip()
        if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
            raise Problem("请输入完整链接（如 https:// 或自定义 scheme）")
        if kind == "ios":
            xcrun_bin = _xcrun()
            if not xcrun_bin:
                raise Problem("本机未找到 xcrun")
            r = _run([xcrun_bin, "simctl", "openurl", serial, url], timeout=8)
            if r.returncode != 0:
                raise Problem("打开链接失败：" + (r.stderr or "").strip())
            return {"ok": True, "message": "已在 iOS 模拟器打开链接"}
        if kind == "android":
            adb_bin = _adb()
            if not adb_bin:
                raise Problem("本机未找到 adb")
            r = _run([adb_bin, "-s", serial, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", url], timeout=8)
            if r.returncode != 0:
                raise Problem("打开链接失败：" + (r.stderr or "").strip())
            return {"ok": True, "message": "已在 Android 设备打开链接"}
        raise Problem("该设备暂不支持打开链接")

    if do == "capture":
        if not save_file_fn:
            raise Problem("服务未配置保存路径")
        mime, data, w, h = screenshot(dev_id)
        ext = ".png" if mime == "image/png" else ".jpg"
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "-", serial)[:32]
        saved = save_file_fn(f"device-{kind}-{safe_name}{ext}", data)
        return {"ok": True, **saved, "width": w, "height": h, "message": "已截图并添加到对话输入框"}

    raise Problem("请求无效")
