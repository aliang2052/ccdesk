"""在 Mac/Linux 上模拟 Windows 导入环境，逐个检查所有顶层 .py 能否在无 Unix 模块/符号下导入。"""
import importlib
import os
import signal
import subprocess
import sys
import traceback
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PEER_MODULES = {"keeper", "term", "dshcli", "branch", "usage"}
BLOCKED_MODS = {"fcntl", "termios", "tty", "pty", "resource", "pwd", "grp"}
DROP_OS = (
    "getuid", "geteuid", "getgid", "getegid", "killpg", "setsid",
    "tcgetpgrp", "openpty", "confstr", "fork", "nice", "setpgid", "getpgid",
)
DROP_SIG = ("SIGHUP", "SIGKILL", "SIGALRM", "SIGCHLD", "SIGPIPE", "SIGTSTP", "SIGWINCH", "SIGUSR1", "SIGUSR2")


class _BlockUnixFinder:
    def find_spec(self, fullname, path=None, target=None):
        top = fullname.split(".", 1)[0]
        if top in BLOCKED_MODS:
            raise ModuleNotFoundError(f"winsim blocked Unix module: {fullname}", name=fullname)
        return None


def install_sim(stub_peers=False):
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
    if stub_peers:
        for name in PEER_MODULES:
            mod = types.ModuleType(name)
            mod.__file__ = str(ROOT / f"{name}.py")
            mod.tools = {}
            mod.MODELS = ()
            mod.QUIET = ()
            mod.Problem = type("Problem", (Exception,), {})
            mod.alive = lambda: []
            mod.commands = lambda: []
            mod.models = lambda: []
            mod.load = lambda: {}
            sys.modules[name] = mod


def _check_one_child(mod_name, stub_peers=False):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    install_sim(stub_peers=stub_peers)
    try:
        importlib.import_module(mod_name)
    except BaseException:
        traceback.print_exc()
        sys.exit(2)
    sys.exit(0)


def run_check(mod_name, stub_peers=False):
    args = [sys.executable, str(Path(__file__).resolve()), "--one", mod_name]
    if stub_peers:
        args.append("--stub-peers")
    r = subprocess.run(args, capture_output=True, text=True, timeout=20, cwd=str(ROOT))
    return r.returncode == 0, (r.stderr or r.stdout).strip()


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "--one":
        _check_one_child(sys.argv[2], stub_peers="--stub-peers" in sys.argv[3:])
        return

    mods = sorted(p.stem for p in ROOT.glob("*.py"))
    own = [m for m in mods if m not in PEER_MODULES]
    peers = [m for m in mods if m in PEER_MODULES]

    own_ok, own_peer_dep, own_fail = [], [], []
    for m in own:
        ok, err = run_check(m, stub_peers=False)
        if ok:
            own_ok.append(m)
            continue
        # 若直接导入失败，先判断是不是因为依赖了对方（Codex）尚未改造的模块
        ok_stub, err_stub = run_check(m, stub_peers=True)
        if ok_stub:
            own_peer_dep.append((m, err.splitlines()[-1] if err else "peer import error"))
        else:
            own_fail.append((m, err_stub or err))

    peer_ok, peer_fail = [], []
    for m in peers:
        ok, err = run_check(m, stub_peers=False)
        if ok:
            peer_ok.append(m)
        else:
            peer_fail.append((m, err.splitlines()[-1] if err else "import error"))

    print(f"[winsim] 己方模块直接通过 ({len(own_ok)}): {', '.join(own_ok) or '-'}")
    if own_peer_dep:
        print(f"[winsim] 己方模块本身通过，但间接导入了对方未改造模块 ({len(own_peer_dep)}):")
        for m, line in own_peer_dep:
            print(f"  - {m}: {line}")
    if own_fail:
        print(f"[winsim] 己方模块导入失败 ({len(own_fail)}):")
        for m, err in own_fail:
            print(f"--- {m} ---\n{err}")

    print(f"[winsim] 对方模块（不计入失败）通过 ({len(peer_ok)}): {', '.join(peer_ok) or '-'}")
    if peer_fail:
        print(f"[winsim] 对方模块（尚未改造，单独列出）({len(peer_fail)}):")
        for m, line in peer_fail:
            print(f"  - {m}: {line}")

    sys.exit(1 if own_fail else 0)


if __name__ == "__main__":
    main()
