"""跨平台工具：打开文件夹、选文件夹、独立守护进程启停、查找 Chrome/Edge 与 ffmpeg。仅用标准库。"""
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

WIN = os.name == "nt"
MAC = sys.platform == "darwin"
QUIET = dict(creationflags=0x08000000) if WIN else {}

_bin = Path(sys.executable).resolve().parent
for _d in (_bin / "ffbin", _bin.parent / "ffbin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")):
    if _d.is_dir() and str(_d) not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = (
            str(_d) + os.pathsep + os.environ.get("PATH", "")
            if _d.name == "ffbin"
            else os.environ.get("PATH", "") + os.pathsep + str(_d)
        )


def browser() -> str:
    """返回 playwright 识别的本机浏览器名：chrome / msedge；自带 Chromium 无法解码 H.264。"""
    if WIN:
        cand = [
            (n, Path(os.environ[k]) / p)
            for n, p in (
                ("chrome", "Google/Chrome/Application/chrome.exe"),
                ("msedge", "Microsoft/Edge/Application/msedge.exe"),
            )
            for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
            if os.environ.get(k)
        ]
    elif MAC:
        cand = [
            (n, Path(r) / f"{a}.app")
            for n, a in (("chrome", "Google Chrome"), ("msedge", "Microsoft Edge"))
            for r in ("/Applications", Path.home() / "Applications")
        ]
    else:
        return "chrome"
    return next((n for n, p in cand if p.exists()), "")


os.environ.setdefault("JIANJI_BROWSER", browser() or "chrome")


def show(path) -> None:
    if WIN:
        os.startfile(str(path))
    else:
        subprocess.run(["open", str(path)], check=False)


def reveal(path) -> None:
    if WIN:
        subprocess.Popen(f'explorer /select,"{Path(path)}"')
    else:
        subprocess.run(["open", "-R", str(path)], check=False)


_PICKER_MAC = '''on run argv
tell me to activate
return POSIX path of (choose folder with prompt "选择文件夹" default location (POSIX file (item 1 of argv)))
end run'''

_PICKER_TK = '''import sys, tkinter as tk
from tkinter import filedialog
r = tk.Tk(); r.withdraw(); r.attributes("-topmost", True); r.update()
sys.stdout.buffer.write((filedialog.askdirectory(parent=r, title="选择文件夹", initialdir=sys.argv[1], mustexist=True) or "").encode("utf-8"))'''


def pick_folder(start) -> str:
    """弹出系统选文件夹窗口；用户取消返回空字符串。"""
    cmd = [sys.executable, "-c", _PICKER_TK, str(start)] if WIN else ["osascript", "-e", _PICKER_MAC, str(start)]
    r = subprocess.run(cmd, capture_output=True, **QUIET)
    out = r.stdout.decode("utf-8", "replace")
    err = r.stderr.decode("utf-8", "replace")
    if r.returncode and "-128" not in err:
        raise RuntimeError(err.strip()[-160:])
    return "" if r.returncode else out.rstrip("\r\n")


_FILES_MAC = '''on run argv
tell me to activate
set L to choose file with prompt "选择音乐，可以按住 ⌘ 多选" of type {"public.audio"} default location (POSIX file (item 1 of argv)) with multiple selections allowed
set R to ""
repeat with f in L
set R to R & POSIX path of f & linefeed
end repeat
return R
end run'''

_FILES_TK = '''import sys, tkinter as tk
from tkinter import filedialog
r = tk.Tk(); r.withdraw(); r.attributes("-topmost", True); r.update()
L = filedialog.askopenfilenames(parent=r, title="选择音乐", initialdir=sys.argv[1], filetypes=[("音频", "*.mp3 *.wav *.m4a *.aac *.flac *.aif *.aiff *.ogg")])
sys.stdout.buffer.write("\\n".join(L).encode("utf-8"))'''


def pick_audio(start) -> list[str]:
    """弹出系统选文件窗口，可多选；用户取消返回空列表。"""
    cmd = [sys.executable, "-c", _FILES_TK, str(start)] if WIN else ["osascript", "-e", _FILES_MAC, str(start)]
    r = subprocess.run(cmd, capture_output=True, **QUIET)
    if r.returncode:
        err = r.stderr.decode("utf-8", "replace")
        if "-128" in err:
            return []
        raise RuntimeError(err.strip()[-160:])
    return [x for x in r.stdout.decode("utf-8", "replace").splitlines() if x]


def low_priority(cmd: list[str]) -> tuple[list[str], dict]:
    """低优先级执行导出，避免卡顿前台预览。"""
    if WIN:
        return cmd, dict(creationflags=0x4000 | 0x08000000)
    return ["nice", "-n", "10", *cmd], {}


def spawn_detached(cmd: list[str], **kw) -> subprocess.Popen:
    """启动脱离父进程组的独立守护进程（CCDesk 重启不中断）。"""
    if not WIN:
        return subprocess.Popen(cmd, start_new_session=True, **kw)
    try:
        return subprocess.Popen(cmd, creationflags=0x08000000 | 0x200 | 0x01000000, **kw)
    except OSError:
        return subprocess.Popen(cmd, creationflags=0x08000000 | 0x200, **kw)


def stop_pid(pid: int) -> None:
    if WIN:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, **QUIET)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def patient(fn, *args):
    for i in range(40):
        try:
            return fn(*args)
        except PermissionError:
            if not WIN or i == 39:
                raise
            time.sleep(0.05)


def atomic_replace(src, dst) -> None:
    patient(os.replace, src, dst)


def safe_subpath(root: Path, rel: str) -> Path:
    """校验相对路径不得逃逸 root 目录，防止越界读取。"""
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel:
        raise ValueError(f"路径不合法：{rel!r}")
    p = (root / rel).resolve()
    rr = root.resolve()
    if p != rr and rr not in p.parents:
        raise ValueError(f"路径越界：{rel!r}")
    return p
