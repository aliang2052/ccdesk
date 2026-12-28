"""在 Mac/Linux 上模拟 Windows 导入环境，逐个检查所有顶层 .py 能否在无 Unix 模块/符号下导入。"""
import importlib
import os
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLOCKED_MODS = {"fcntl", "termios", "tty", "pty", "resource", "pwd", "grp"}
DROP_OS = (
    "getuid", "geteuid", "getgid", "getegid", "killpg", "setsid",
    "tcgetpgrp", "openpty", "confstr", "fork", "nice", "setpgid", "getpgid",
    "fchmod", "O_NOFOLLOW",
)
DROP_SIG = ("SIGHUP", "SIGKILL", "SIGALRM", "SIGCHLD", "SIGPIPE", "SIGTSTP", "SIGWINCH", "SIGUSR1", "SIGUSR2")


class _BlockUnixFinder:
    def find_spec(self, fullname, path=None, target=None):
        top = fullname.split(".", 1)[0]
        if top in BLOCKED_MODS:
            raise ModuleNotFoundError(f"winsim blocked Unix module: {fullname}", name=fullname)
        return None


def install_sim():
    # 先导入纯跨平台标准库，避免切换 sys.platform="win32" 后 Mac 版 CPython 的 shutil/subprocess 找 _winapi
    for std in (
        "shutil", "subprocess", "tempfile", "socket", "sqlite3", "http.server",
        "ctypes", "ctypes.util", "mimetypes", "plistlib", "tarfile", "zipfile",
        "gzip", "tomllib", "urllib.parse", "concurrent.futures", "select",
    ):
        try:
            importlib.import_module(std)
        except ImportError:
            pass
    sys.platform = "win32"
    for m in list(sys.modules):
        if m.split(".", 1)[0] in BLOCKED_MODS:
            sys.modules.pop(m, None)
    sys.meta_path.insert(0, _BlockUnixFinder())
    for attr in DROP_OS:
        if hasattr(os, attr):
            try:
                delattr(os, attr)
            except (AttributeError, TypeError):
                pass
    for attr in DROP_SIG:
        if hasattr(signal, attr):
            try:
                delattr(signal, attr)
            except (AttributeError, TypeError):
                pass


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--one":
        sys.path.insert(0, str(ROOT))
        install_sim()
        importlib.import_module(sys.argv[2])
        return

    mods = sorted(p.stem for p in ROOT.glob("*.py"))
    failed = []
    for name in mods:
        args = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--one", name]
        r = subprocess.run(args, capture_output=True, encoding="utf-8", timeout=20, cwd=str(ROOT))
        if r.returncode:
            failed.append(name)
            print(name, r.stderr or r.stdout)
    print(f"[winsim] 直接导入通过 {len(mods)-len(failed)}/{len(mods)}")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
