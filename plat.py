"""Windows 命令查找、Job 和进程树。"""
import ctypes as ct
import os, re, subprocess, sys, threading
from ctypes import wintypes as wt
from pathlib import Path

WIN = sys.platform == "win32"


def _registry():
    try:
        import winreg
    except ImportError:
        return
    for hive, name in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                       (winreg.HKEY_CURRENT_USER, "Environment")):
        try:
            with winreg.OpenKey(hive, name) as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    key, value, typ = winreg.EnumValue(k, i)
                    if typ in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
                        yield key.upper(), value
        except OSError:
            continue


def environment(env=None):
    out = {k.upper(): v for k, v in (os.environ if env is None else env).items()}
    paths, values = [out.get("PATH", "")], dict(out)
    for k, v in _registry():
        if k == "PATH": paths.append(v)
        else: values[k] = v
    dirs = {}
    for raw in paths:
        for _ in range(8):
            v = re.sub(r"%([^%]+)%", lambda m: values.get(m[1].upper(), m[0]), raw)
            if v == raw or len(v) > 32767: break
            raw = v
        for p in raw.split(";"):
            p = p.strip().strip('"')
            if p and not re.search("%[^%]+%", p):
                dirs.setdefault(p.casefold().rstrip("\\/"), p)
    out["PATH"] = ";".join(dirs.values())
    return out


def _find(name, env):
    exts = [x.lower() for x in env.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";")
            if x.lower() in (".exe", ".com", ".cmd", ".bat")]
    suffix = Path(name).suffix.lower()
    if suffix in (".exe", ".com", ".cmd", ".bat"): exts = [""]
    dirs = [""] if os.path.dirname(name) else env.get("PATH", "").split(";")
    for d in dirs:
        if not os.path.dirname(name) and not os.path.isabs(d): continue
        for ext in exts:
            p = Path(d) / (name + ext)
            if p.is_file(): return p.absolute()
    raise FileNotFoundError(f"找不到程序 {name}")


# npm cmd-shim 的新旧两种入口。不能仅凭脚本里提到了 node_modules 就跳过包装逻辑。
_SHIM = re.compile(r'(?im)(?:^|&)\s*@?"?(?:%_prog%|node(?:\.exe)?|%(?:dp0%|~dp0)[\\/]?node\.exe)"?'
                   r'\s+"%(?:dp0%|~dp0)[\\/]?(node_modules[\\/][^"%\r\n]+\.[cm]?js)"\s+%\*\s*$')


class Batch(list):
    """保留参数列表，交给 CreateProcess 前才按 cmd 的规则拼接。"""


def command_line(cmd):
    if isinstance(cmd, Batch):
        return subprocess.list2cmdline(cmd[:5]) + " " + " ".join('"' + a + '"' for a in cmd[5:])
    return subprocess.list2cmdline(cmd)


def resolve(argv, env=None):
    args = list(map(os.fspath, argv))
    if not WIN: return args
    if not args or any("\0" in x for x in args): raise OSError("启动参数无效")
    values = environment(env)
    # 兼容 agents.argv 加在命令前面的代理设置。
    if args[0] in ("/usr/bin/env", "env") and env is not None:
        args.pop(0)
        while args and re.fullmatch(r"[a-zA-Z_]\w*=.*", args[0]):
            k, v = args.pop(0).split("=", 1)
            values[k.upper()] = v
        if not args: raise OSError("缺少启动命令")
    exe = _find(args[0], values)
    if exe.name.lower() == "powershell.exe":
        # 经 Python 中转时，PowerShell 7 不会替 5.1 移除不兼容的模块路径。
        values.pop("PSMODULEPATH", None)
    if env is not None and env is not os.environ:
        env.clear()
        env.update(values)
    if exe.suffix.lower() not in (".cmd", ".bat"):
        return [str(exe), *args[1:]]
    with exe.open("rb") as f:
        script = f.read(65536).decode("utf-8-sig", "replace")
    matches = set(_SHIM.findall(script))
    if len(matches) == 1:
        parts = re.split(r"[\\/]", matches.pop())
        js = exe.parent.joinpath(*parts)
        if ".." not in parts and js.is_file():
            node = exe.parent / "node.exe"
            if not node.is_file(): node = _find("node.exe", values)
            return [str(node), str(js), *args[1:]]
    # CRT 不会替逗号和等号加引号。call 会二次展开，不能仅依赖引号挡住元字符。
    tail = [str(exe), *args[1:]]
    cmd = Path(values.get("SYSTEMROOT", r"C:\Windows")) / "System32/cmd.exe"
    batch = Batch([str(cmd), "/d", "/v:off", "/c", "call", *tail])
    if (any(re.search(r'[\x00-\x1f"&|<>^%!]', a) or a.endswith("\\") for a in tail)
            or len(command_line(batch).encode("utf-16-le")) > 16000):
        raise OSError("批处理无法安全传递这些参数，请改用 exe 或 npm 命令")
    return batch


# Mac 上 wintypes.DWORD 随 C long 变成了 8 字节，固定宽度才能在两边校验布局。
H, D, P, B, SIZE = wt.HANDLE, ct.c_uint32, wt.LPVOID, wt.BOOL, ct.c_size_t
REF = ct.byref


class BasicLimits(ct.Structure):
    _fields_ = [("times", ct.c_longlong * 2), ("flags", D), ("working", SIZE * 2),
                ("active", D), ("affinity", SIZE), ("priority", D), ("scheduling", D)]


class Limits(ct.Structure):
    _fields_ = [("basic", BasicLimits), ("io", ct.c_ulonglong * 6), ("memory", SIZE * 4)]


class Accounting(ct.Structure):
    _fields_ = [("times", ct.c_longlong * 4), ("faults", D), ("total", D), ("active", D), ("ended", D)]


class Entry(ct.Structure):
    _fields_ = [("size", D), ("usage", D), ("pid", D), ("heap", SIZE), ("module", D),
                ("threads", D), ("parent", D), ("priority", ct.c_int32), ("flags", D), ("exe", ct.c_uint16 * 260)]


def bind(k, specs):
    for name, result, *args in specs:
        fn = getattr(k, name)
        fn.argtypes, fn.restype = args, result
    return k


def _kernel():
    ft = ct.POINTER(wt.FILETIME)
    return bind(ct.WinDLL("kernel32", use_last_error=True), [
        ("CreateJobObjectW", H, P, wt.LPCWSTR), ("SetInformationJobObject", B, H, D, P, D),
        ("AssignProcessToJobObject", B, H, H), ("TerminateJobObject", B, H, wt.UINT),
        ("QueryInformationJobObject", B, H, D, P, D, ct.POINTER(D)),
        ("OpenProcess", H, D, B, D), ("TerminateProcess", B, H, wt.UINT),
        ("GetProcessTimes", B, H, ft, ft, ft, ft), ("GetSystemTimePreciseAsFileTime", None, ft),
        ("GetCurrentProcess", H),
        ("WaitForSingleObject", D, H, D), ("CloseHandle", B, H),
        ("CreateToolhelp32Snapshot", H, D, D), ("Process32FirstW", B, H, ct.POINTER(Entry)),
        ("Process32NextW", B, H, ct.POINTER(Entry)),
        ("ResumeThread", D, H),
    ])


kernel = _kernel() if WIN and hasattr(ct, "WinDLL") else None
_jobs, _lock = {}, threading.RLock()


def checked(ok):
    if not ok: raise OSError(f"Windows 调用失败（错误 {ct.get_last_error()}）")
    return ok


class Job:
    def __init__(self):
        self.pid = self.stop = None
        self.handle = checked(kernel.CreateJobObjectW(None, None))
        limits = Limits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE，keeper 崩溃也能收尾
        try:
            checked(kernel.SetInformationJobObject(self.handle, 9, REF(limits), ct.sizeof(limits)))
        except BaseException:
            self.close()
            raise

    def assign(self, pid, process):
        checked(kernel.AssignProcessToJobObject(self.handle, process))
        with _lock:
            self.pid = pid
            _jobs[pid] = self

    def pids(self):
        # JobObjectBasicProcessIdList 的 PID 是 ULONG_PTR，列表在查询过程中还可能增长。
        with _lock:
            n = 16
            while self.handle and n <= 65536:
                buf = ct.create_string_buffer(8 + n * ct.sizeof(SIZE))
                ok = kernel.QueryInformationJobObject(self.handle, 3, buf, ct.sizeof(buf), None)
                assigned, count = (D * 2).from_buffer(buf)
                if ok and assigned == count <= n:
                    return list((SIZE * count).from_buffer(buf, 8))
                if not ok and ct.get_last_error() != 234:
                    break
                n = max(n * 2, assigned)
            return []

    def busy(self):
        info = Accounting()
        with _lock:
            return bool(self.handle and kernel.QueryInformationJobObject(self.handle, 1, REF(info), ct.sizeof(info), None)
                        and info.active > 1)

    def kill(self):
        with _lock:
            return bool(self.handle and kernel.TerminateJobObject(self.handle, 1))

    def close(self):
        with _lock:
            if _jobs.get(self.pid) is self: del _jobs[self.pid]
            self.stop = None
            if self.handle:
                kernel.CloseHandle(self.handle)
                self.handle = None


def _parents():
    snap = kernel.CreateToolhelp32Snapshot(2, 0)
    if snap == H(-1).value: return {}
    try:
        ent, parents = Entry(), {}
        ent.size = ct.sizeof(ent)
        more = kernel.Process32FirstW(snap, REF(ent))
        while more:
            parents[ent.pid] = ent.parent
            more = kernel.Process32NextW(snap, REF(ent))
        return parents
    finally:
        kernel.CloseHandle(snap)


def _ticks(t):
    return t.dwHighDateTime << 32 | t.dwLowDateTime


def _born(handle):
    ft = [wt.FILETIME() for _ in range(4)]
    if kernel.GetProcessTimes(handle, *(REF(t) for t in ft)):
        return _ticks(ft[0])


def kill_tree(pid, hard=False):
    if not WIN or type(pid) is not int or not 1 < pid < 2**32 or pid == os.getpid(): return False
    with _lock:
        job = _jobs.get(pid)
        if job:
            if hard or not job.stop: return job.kill()
            job.stop(15)
            return True
    # 裸 PID 不携带原始启动时间。无 Job 时只接管可核实是自己创建的进程。
    handles = {}
    try:
        def pin(p):
            h = kernel.OpenProcess(0x101001, False, p)  # SYNCHRONIZE | QUERY_LIMITED_INFORMATION | TERMINATE
            if not h: return None
            handles[p] = h
            if kernel.WaitForSingleObject(h, 0) == 258: return _born(h)

        born = pin(pid)
        if not born: return False
        now = wt.FILETIME()
        kernel.GetSystemTimePreciseAsFileTime(REF(now))
        cutoff, parents = _ticks(now), _parents()
        owner = _born(kernel.GetCurrentProcess())
        if not owner or parents.get(pid) != os.getpid() or not owner <= born <= cutoff: return False
        order, times = [pid], {pid: born}
        children = {}
        for child, parent in parents.items(): children.setdefault(parent, []).append(child)
        for parent in order:
            for p in children.get(parent, ()):
                if p in handles or p <= 1: continue
                if p == os.getpid(): return False
                t = pin(p)
                if t and times[parent] <= t <= cutoff:
                    order.append(p)
                    times[p] = t
        if kernel.WaitForSingleObject(handles[pid], 0) != 258 or _born(handles[pid]) != born: return False
        ok = True
        for p in reversed(order):
            h = handles[p]
            if kernel.WaitForSingleObject(h, 0) == 258:
                if _born(h) != times[p] or not kernel.TerminateProcess(h, 1): ok = False
        return ok
    finally:
        for h in handles.values(): kernel.CloseHandle(h)


def _resume(job, pid, process, thread):
    try:
        job.assign(pid, process)
        if kernel.ResumeThread(thread) != 1:
            raise OSError("无法恢复启动线程")
    except BaseException:
        kernel.TerminateProcess(process, 1)
        raise
    finally:
        kernel.CloseHandle(thread)


class PipeProcess(subprocess.Popen):
    """只替换 CPython Windows 启动步骤，以便在 Popen 关闭主线程句柄前进 Job。"""
    def __init__(self, args, env, cwd, binary=False, *, keep_job=False):
        self.job = Job()
        self.keep_job = keep_job
        try:
            cmd = resolve(args, env)
            super().__init__(command_line(cmd), executable=cmd[0], env=env, cwd=cwd, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE if binary else subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW | 4,
                             **({} if binary else dict(encoding="utf-8", errors="replace")))
        except BaseException:
            self.job.close()
            raise

    def _execute_child(self, args, executable, preexec_fn, close_fds, pass_fds, cwd, env,
                       startupinfo, creationflags, shell, ri, wi, ro, wo, re_, we, *unused):
        import _winapi
        si = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESTDHANDLES,
                                    hStdInput=ri, hStdOutput=wo, hStdError=we)
        si.lpAttributeList = {"handle_list": self._filter_handle_list([ri, wo, we])}
        cwd = os.fsdecode(cwd)
        sys.audit("subprocess.Popen", executable, args, cwd, env)
        try:
            hp, ht, pid, _ = _winapi.CreateProcess(executable, args, None, None, True, creationflags, env, cwd, si)
        finally:
            self._close_pipe_fds(ri, wi, ro, wo, re_, we)
        self._handle, self.pid = subprocess.Handle(hp), pid
        self._child_created = True
        _resume(self.job, pid, hp, ht)

    def wait(self, *args, **kw):
        code = super().wait(*args, **kw)
        if not self.keep_job: self.job.close()
        return code

    def poll(self):
        code = super().poll()
        if code is not None and not self.keep_job: self.job.close()
        return code

    def kill(self):
        self.job.close()

    def __del__(self):
        if hasattr(self, "job"): self.job.close()
        super().__del__()
