"""Windows 系统接口（ctypes，仅标准库）；任何系统都能 import，非 Windows 仅提供路径校验等纯逻辑工具。"""
import ctypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import tempfile
import stat
import time
from http.server import ThreadingHTTPServer

WIN = sys.platform == "win32"

NO_WINDOW = 0x08000000          # CREATE_NO_WINDOW
NEW_CONSOLE = 0x00000010        # CREATE_NEW_CONSOLE
BELOW_NORMAL = 0x00004000       # BELOW_NORMAL_PRIORITY_CLASS

TH32CS_SNAPPROCESS = 0x00000002
PROCESS_TERMINATE = 0x0001
PROCESS_VM_READ = 0x0010
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000
STILL_ACTIVE = 259
WAIT_TIMEOUT = 0x00000102
ERROR_ACCESS_DENIED = 5
ERROR_INVALID_PARAMETER = 87
ERROR_MORE_DATA = 234
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
FILE_ATTRIBUTE_READONLY = 0x0001
FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF

DRIVE_FIXED = 3
MAX_PATH = 260
EPOCH_DIFF_100NS = 116444736000000000

COINIT_APARTMENTTHREADED = 0x2
COINIT_DISABLE_OLE1DDE = 0x4
CLSCTX_INPROC_SERVER = 0x1
RPC_E_CHANGED_MODE = -2147417850  # 0x80010106

# IFileOperation / SHFileOperation 标志：必须进回收站，禁止静默永久删除
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
FOF_NO_CONNECTED_ELEMENTS = 0x2000
TSF_DELETE_RECYCLE_IF_POSSIBLE = 0x80
FOFX_RECYCLEONDELETE = 0x00080000
FOFX_EARLYFAILURE = 0x00100000
FOFX_ADDUNDORECORD = 0x20000000

_RESERVED_RE = re.compile(r"\A(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])\Z", re.I)
_BAD_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_DRIVE_ABS_RE = re.compile(r"\A[A-Za-z]:[\\/]")
_DRIVE_REL_RE = re.compile(r"\A[A-Za-z]:(?![\\/])")
_EXTENDED_RE = re.compile(r"\A(?:\\\\[?.]\\|//[?.]/|\\\?\?\\)")
_UNC_RE = re.compile(r"\A(?:\\\\|//)([^\\/]+)[\\/]([^\\/]+)(?:[\\/](.*))?\Z")
_ENV_SID_RE = re.compile(r"\A(?:CLAUDE_CODE_SESSION_ID|CODEX_THREAD_ID|ANTIGRAVITY_CONVERSATION_ID|DSH_SESSION_ID)=(?:session-)?([0-9a-f-]{36})\Z", re.I)

_procs_lock = threading.Lock()
_procs_cache = {"at": 0.0, "data": []}
_PROCS_TTL = 1.0


# ---------- 纯逻辑 Windows 路径与安全校验（在 Mac 单元测试也可直接测） ----------

def win_is_extended(p):
    r"""\\?\、\\.\、\??\ 等设备/扩展前缀一律拒绝，防止绕过目录校验。"""
    return isinstance(p, str) and bool(_EXTENDED_RE.match(p.replace("/", "\\")))


def win_is_drive_rel(p):
    """盘符相对路径（如 C:foo），在 Windows 上依赖进程每盘当前目录，不能当绝对路径。"""
    return isinstance(p, str) and bool(_DRIVE_REL_RE.match(p))


def win_has_ads(p):
    """检测备用数据流（如 a.txt:x 或 C:\\dir\\a.txt::$DATA）；只允许第 1 位作为盘符冒号。"""
    if not isinstance(p, str):
        return False
    rest = p[2:] if re.match(r"\A[A-Za-z]:", p) else p
    return ":" in rest


def win_is_unc(p):
    return isinstance(p, str) and not win_is_extended(p) and bool(_UNC_RE.match(p))


def win_isabs(p):
    """严格判定 Windows 绝对路径：盘符绝对路径 C:\\... 或 UNC \\\\server\\share。拒绝 C:foo 和 \\\\?\\。"""
    if not isinstance(p, str) or not p or "\0" in p:
        return False
    if win_is_extended(p) or win_is_drive_rel(p) or win_has_ads(p):
        return False
    if _DRIVE_ABS_RE.match(p):
        tail = p[3:]
    elif _UNC_RE.match(p):
        tail = p[2:]
        if any(win_valid_name(x) for x in re.split(r"[\\/]", tail)[:2]):
            return False
    else:
        return False
    return all(not win_valid_name(x) for x in re.split(r"[\\/]", tail) if x not in ("", ".", ".."))


def win_norm(p):
    """跨平台规范化 Windows 路径：统一反斜杠、消解 . 与 ..、盘符大写；非法格式返回空串。"""
    if not win_isabs(p):
        return ""
    s = p.replace("/", "\\")
    m_unc = _UNC_RE.match(s)
    if m_unc:
        prefix = f"\\\\{m_unc.group(1)}\\{m_unc.group(2)}"
        rest = m_unc.group(3) or ""
    else:
        prefix = s[0].upper() + ":"
        rest = s[2:]
    parts = []
    for seg in rest.split("\\"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    if m_unc:
        return prefix + ("\\" + "\\".join(parts) if parts else "")
    return prefix + "\\" + "\\".join(parts)


def win_drive(p):
    """返回规范化盘符根（如 'C:\\'），UNC 或无效路径返回 ''。"""
    n = win_norm(p)
    if len(n) >= 3 and n[1:3] == ":\\":
        return n[:3]
    return ""


def win_eq(a, b):
    na, nb = win_norm(a), win_norm(b)
    return bool(na and nb) and na.lower() == nb.lower()


def win_inside(path, root):
    """大小写不敏感判断 path 是否在 root 内（或等于 root）；先拒掉扩展前缀、盘符相对路径与 ADS。"""
    np, nr = win_norm(path), win_norm(root)
    if not np or not nr:
        return False
    pl, rl = np.lower(), nr.lower()
    if pl == rl:
        return True
    if rl.endswith("\\"):
        return pl.startswith(rl)
    return pl.startswith(rl + "\\")


def win_valid_name(name):
    """校验单个 Windows 文件/文件夹名；不合法返回错误原因，合法返回 ''。"""
    if not isinstance(name, str):
        return "名字无效"
    if not name or name != name.strip():
        if not name.strip():
            return "名字不能为空"
    # Windows 会静默吞掉结尾的空格和点，必须拒绝原串结尾的空格/点
    if name.endswith((" ", ".")):
        return "名字不能以空格或点结尾"
    if name in (".", ".."):
        return "名字无效"
    if _BAD_NAME_RE.search(name):
        return '名字不能包含 <>:"/\\|?* 或控制字符'
    stem = name.split(".", 1)[0].rstrip(" ")
    if _RESERVED_RE.fullmatch(stem):
        return "不能使用系统保留名称"
    if re.search(r"[\ud800-\udfff]", name) or len(name.encode("utf-16-le")) > 510:
        return "名字太长"
    return ""


def _surrogate(st):
    # OneDrive 占位符也有重解析标记，但不重定向路径。
    return bool(getattr(st, "st_reparse_tag", 0) & 0x20000000)


def win_long(path, fixed=False):
    if not isinstance(path, (str, os.PathLike)):
        return ""
    raw = os.fspath(path)
    if not _DRIVE_ABS_RE.match(raw) or not win_isabs(raw):
        return ""
    parts = [x for x in re.split(r"[\\/]", raw[3:]) if x]
    if any(x in (".", "..") for x in parts):
        return ""
    if os.name != "nt":
        return "" if any(re.search(r"~\d+(?:\.|$)", x) for x in parts) else win_norm(raw)
    cur = raw[:2] + "\\"
    try:
        k32 = _load_dlls().get("k32")
        if not k32 or fixed and k32.GetDriveTypeW(cur) != DRIVE_FIXED:
            return ""
        for i, part in enumerate(parts):
            child = os.path.join(cur, part)
            try:
                st = os.lstat(child)
            except FileNotFoundError:
                # 待创建的文件仍要展开已存在的祖先，避免短名绕过保护目录。
                if any(re.search(r"~\d+(?:\.|$)", x) for x in parts[i:]):
                    return ""
                break
            if _surrogate(st):
                return ""
            cur = child
        else:
            i = len(parts)
        buf = ctypes.create_unicode_buffer(max(260, len(cur) + 1))
        n = k32.GetLongPathNameW(cur, buf, len(buf))
        if n >= len(buf):
            buf = ctypes.create_unicode_buffer(n)
            n = k32.GetLongPathNameW(cur, buf, len(buf))
        if not 0 < n < len(buf):
            return ""
        return win_norm(os.path.join(buf.value, *parts[i:]))
    except OSError:
        return ""


def win_plain(path, fixed=False):
    return bool(win_long(path, fixed))


def win_below(path, root):
    # Windows 支持单目录大小写敏感，还要确认根目录确实是同一个对象。
    path, root = win_long(path), win_long(root)
    if not win_inside(path, root):
        return False
    if os.name != "nt":
        return True
    try:
        return os.path.samefile(path[:len(root)], root)
    except OSError:
        return False


def win_short(p, home):
    """把家目录前缀缩成 ~（大小写不敏感，兼容 / 与 \\）。"""
    if not isinstance(p, str) or not p:
        return p or ""
    np, nh = win_norm(p), win_norm(home)
    if not np or not nh:
        return p
    if np.lower() == nh.lower():
        return "~"
    pref = nh.rstrip("\\") + "\\"
    if np.lower().startswith(pref.lower()):
        return "~\\" + np[len(pref):]
    return np


def win_expand(p, home):
    """展开 ~、~/、~\\ 为家目录。"""
    if not isinstance(p, str):
        return ""
    if p == "~":
        return win_norm(home) or home
    if p.startswith(("~/", "~\\")):
        if p[2:].startswith(("/", "\\")) or ":" in p[2:]:
            return ""
        return win_norm(home.rstrip("\\/") + "\\" + p[2:])
    return win_norm(p)


def claude_project_folder(cwd):
    """Claude 项目存储目录名：所有非字母数字替换为 '-'。"""
    if not isinstance(cwd, str) or not cwd:
        return ""
    return re.sub(r"[^a-zA-Z0-9]", "-", cwd)


def win_file_uri_to_path(uri_path):
    """把 file:///C:/a/b 的 urlparse.path 转成 C:\\a\\b。"""
    if not isinstance(uri_path, str):
        return ""
    p = uri_path
    if len(p) >= 3 and p[0] == "/" and p[1].isalpha() and p[2] == ":":
        p = p[1:]
    return p.replace("/", "\\")


def replace_retry(src, dst, attempts=8):
    """Windows 下文件被杀软/索引短暂占用时 os.replace 会报 PermissionError，短暂重试。"""
    if sys.platform != "win32":
        os.replace(src, dst)
        return
    delays = (0.02, 0.04, 0.06, 0.08, 0.1, 0.15, 0.2, 0.25)
    for i in range(max(1, attempts)):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == attempts - 1:
                raise
            time.sleep(delays[min(i, len(delays) - 1)])
        except OSError as e:
            if getattr(e, "winerror", None) not in (5, 32, 33) or i == attempts - 1:
                raise
            time.sleep(delays[min(i, len(delays) - 1)])


def priority_kw():
    """后台子进程参数：Windows 用低优先级 + 不弹黑窗，非 Windows 返回空字典。"""
    if sys.platform != "win32":
        return {}
    return {"creationflags": BELOW_NORMAL | NO_WINDOW}


def nowindow_kw():
    """普通后台子进程不弹黑窗的参数。"""
    if sys.platform != "win32":
        return {}
    return {"creationflags": NO_WINDOW}


# ---------- Windows HTTP Server（禁止端口被抢占） ----------

class ExclusiveHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def make_http_server(addr, handler_cls):
    if sys.platform == "win32":
        return ExclusiveHTTPServer(addr, handler_cls)
    return ThreadingHTTPServer(addr, handler_cls)


# ---------- Win32 结构体与延迟绑定 ----------

class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", ctypes.c_uint32),
        ("cntUsage", ctypes.c_uint32),
        ("th32ProcessID", ctypes.c_uint32),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", ctypes.c_uint32),
        ("cntThreads", ctypes.c_uint32),
        ("th32ParentProcessID", ctypes.c_uint32),
        ("pcPriClassBase", ctypes.c_int32),
        ("dwFlags", ctypes.c_uint32),
        ("szExeFile", ctypes.c_uint16 * MAX_PATH),
    ]


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_uint32),
        ("PageFaultCount", ctypes.c_uint32),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _UNICODE_STRING(ctypes.Structure):
    _fields_ = [
        ("Length", ctypes.c_uint16),
        ("MaximumLength", ctypes.c_uint16),
        ("Buffer", ctypes.c_void_p),
    ]


class _PROCESS_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("ExitStatus", ctypes.c_int32),
        ("PebBaseAddress", ctypes.c_void_p),
        ("AffinityMask", ctypes.c_size_t),
        ("BasePriority", ctypes.c_int32),
        ("UniqueProcessId", ctypes.c_size_t),
        ("InheritedFromUniqueProcessId", ctypes.c_size_t),
    ]


class _RM_UNIQUE_PROCESS(ctypes.Structure):
    _fields_ = [("dwProcessId", ctypes.c_uint32), ("ProcessStartTime", _FILETIME)]


class _RM_PROCESS_INFO(ctypes.Structure):
    _fields_ = [
        ("Process", _RM_UNIQUE_PROCESS),
        ("strAppName", ctypes.c_uint16 * 256),
        ("strServiceShortName", ctypes.c_uint16 * 64),
        ("ApplicationType", ctypes.c_uint32),
        ("AppStatus", ctypes.c_uint32),
        ("TSSessionId", ctypes.c_uint32),
        ("bRestartable", ctypes.c_int),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SHQUERYRBINFO(ctypes.Structure):
    if ctypes.sizeof(ctypes.c_void_p) == 4:
        _pack_ = 1
    _fields_ = [
        ("cbSize", ctypes.c_uint32),
        ("i64Size", ctypes.c_int64),
        ("i64NumItems", ctypes.c_int64),
    ]


def _guid(s):
    parts = s.strip("{}").split("-")
    b = bytes.fromhex(parts[3] + parts[4])
    return _GUID(int(parts[0], 16), int(parts[1], 16), int(parts[2], 16), (ctypes.c_ubyte * 8)(*b))


CLSID_FileOperation = _guid("3ad05575-8857-4850-9277-11b85bdb8e09")
IID_IFileOperation = _guid("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8")
IID_IShellItem = _guid("43826d1e-e718-42ee-bc55-a1e261c37bfe")

_dll_lock = threading.Lock()
_dlls = {}


def _filetime_to_epoch(ft):
    val = (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)
    if val <= EPOCH_DIFF_100NS:
        return 0.0
    return (val - EPOCH_DIFF_100NS) / 1e7


def _load_dlls():
    """延迟加载并完整声明 argtypes/restype；单元测试可通过覆写 _dlls 注入假 DLL。"""
    try:
        return _bind_dlls()
    except (AttributeError, OSError):
        return {}


def _bind_dlls():
    with _dll_lock:
        if _dlls:
            return _dlls
        if sys.platform != "win32":
            return _dlls
        from ctypes import wintypes

        # WinDLL 实例各自缓存函数对象，不能与 plat 共用绑定了另一套结构体的实例。
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k32.Process32FirstW.restype = wintypes.BOOL
        k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
        k32.Process32NextW.restype = wintypes.BOOL
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(ctypes.c_uint32)]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME), ctypes.POINTER(_FILETIME)]
        k32.GetProcessTimes.restype = wintypes.BOOL
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_uint32)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateProcess.restype = wintypes.BOOL
        k32.ReadProcessMemory.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        k32.ReadProcessMemory.restype = wintypes.BOOL
        k32.IsWow64Process.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int)]
        k32.IsWow64Process.restype = wintypes.BOOL
        k32.GetLogicalDrives.argtypes = []
        k32.GetLogicalDrives.restype = wintypes.DWORD
        k32.GetLongPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        k32.GetLongPathNameW.restype = wintypes.DWORD
        k32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
        k32.GetDriveTypeW.restype = wintypes.UINT
        k32.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
        k32.GetFileAttributesW.restype = wintypes.DWORD
        k32.GetVolumeNameForVolumeMountPointW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        k32.GetVolumeNameForVolumeMountPointW.restype = wintypes.BOOL
        if hasattr(k32, "K32GetProcessMemoryInfo"):
            k32.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
            k32.K32GetProcessMemoryInfo.restype = wintypes.BOOL

        nt = ctypes.WinDLL("ntdll", use_last_error=True)
        nt.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32)]
        nt.NtQueryInformationProcess.restype = ctypes.c_long

        sh32 = ctypes.WinDLL("shell32", use_last_error=True)
        sh32.ILCreateFromPathW.argtypes = [wintypes.LPCWSTR]
        sh32.ILCreateFromPathW.restype = ctypes.c_void_p
        sh32.ILFree.argtypes = [ctypes.c_void_p]
        sh32.ILFree.restype = None
        sh32.SHOpenFolderAndSelectItems.argtypes = [ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.DWORD]
        sh32.SHOpenFolderAndSelectItems.restype = ctypes.c_long
        sh32.SHCreateItemFromParsingName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
        sh32.SHCreateItemFromParsingName.restype = ctypes.c_long
        sh32.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_SHQUERYRBINFO)]
        sh32.SHQueryRecycleBinW.restype = ctypes.c_long

        ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None
        ole32.CoCreateInstance.argtypes = [ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
        ole32.CoCreateInstance.restype = ctypes.c_long

        rm = None
        try:
            rm = ctypes.WinDLL("rstrtmgr", use_last_error=True)
            rm.RmStartSession.argtypes = [ctypes.POINTER(ctypes.c_uint32), wintypes.DWORD, wintypes.LPWSTR]
            rm.RmStartSession.restype = wintypes.DWORD
            rm.RmRegisterResources.argtypes = [wintypes.DWORD, wintypes.UINT, ctypes.POINTER(wintypes.LPCWSTR), wintypes.UINT, ctypes.POINTER(_RM_UNIQUE_PROCESS), wintypes.UINT, ctypes.POINTER(wintypes.LPCWSTR)]
            rm.RmRegisterResources.restype = wintypes.DWORD
            rm.RmGetList.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(_RM_PROCESS_INFO), ctypes.POINTER(ctypes.c_uint32)]
            rm.RmGetList.restype = wintypes.DWORD
            rm.RmEndSession.argtypes = [wintypes.DWORD]
            rm.RmEndSession.restype = wintypes.DWORD
        except (OSError, AttributeError):
            rm = None

        _dlls.update(k32=k32, nt=nt, sh32=sh32, ole32=ole32, rm=rm)
        return _dlls


# ---------- 进程查询 ----------

def _query_cmdline(nt, h):
    """NtQueryInformationProcess(ProcessCommandLineInformation=60)，仅需 PROCESS_QUERY_LIMITED_INFORMATION。"""
    size = 1024
    for _ in range(3):
        buf = ctypes.create_string_buffer(size)
        ret = ctypes.c_uint32(0)
        st = nt.NtQueryInformationProcess(h, 60, buf, size, ctypes.byref(ret))
        if st == 0:
            us = _UNICODE_STRING.from_buffer(buf)
            if not us.Length or not us.Buffer:
                return ""
            base = ctypes.addressof(buf)
            if us.Buffer < base or us.Buffer + us.Length > base + size:
                return ""
            return ctypes.wstring_at(us.Buffer, us.Length // 2)
        need = int(ret.value)
        if need > size and need <= 262144:
            size = need + 16
            continue
        return ""
    return ""


def _query_exe(k32, h):
    buf = ctypes.create_unicode_buffer(1024)
    sz = ctypes.c_uint32(len(buf))
    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(sz)):
        return buf.value
    return ""


def _query_start(k32, h):
    ct, et, kt, ut = _FILETIME(), _FILETIME(), _FILETIME(), _FILETIME()
    if k32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
        return _filetime_to_epoch(ct)
    return 0.0


def _query_rss(k32, h):
    fn = getattr(k32, "K32GetProcessMemoryInfo", None)
    if fn is None:
        return 0
    pmc = _PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(pmc)
    if fn(h, ctypes.byref(pmc), pmc.cb):
        return int(pmc.WorkingSetSize)
    return 0


def procs(fresh=False):
    """枚举当前系统进程：[{pid, ppid, name, exe, cmdline, start, rss}]，缓存约 1 秒。"""
    d = _load_dlls()
    if not d:
        return []
    with _procs_lock:
        now = time.monotonic()
        if not fresh and _procs_cache["data"] and now - _procs_cache["at"] < _PROCS_TTL:
            return [dict(x) for x in _procs_cache["data"]]

    k32, nt = d["k32"], d["nt"]
    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return []
    out = []
    try:
        pe = _PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        ok = k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            pid = int(pe.th32ProcessID)
            info = {
                "pid": pid,
                "ppid": int(pe.th32ParentProcessID),
                "name": bytes(pe.szExeFile).decode("utf-16-le", "replace").split("\0", 1)[0],
                "exe": "",
                "cmdline": "",
                "start": 0.0,
                "rss": 0,
            }
            if pid > 0:
                h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                if h:
                    try:
                        info["exe"] = _query_exe(k32, h)
                        info["cmdline"] = _query_cmdline(nt, h)
                        info["start"] = _query_start(k32, h)
                        info["rss"] = _query_rss(k32, h)
                    finally:
                        k32.CloseHandle(h)
            out.append(info)
            pe.dwSize = ctypes.sizeof(pe)
            ok = k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        k32.CloseHandle(snap)

    with _procs_lock:
        _procs_cache.update(at=time.monotonic(), data=out)
    return [dict(x) for x in out]


def _read_mem(k32, h, addr, size):
    buf = ctypes.create_string_buffer(size)
    read = ctypes.c_size_t(0)
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, size, ctypes.byref(read)):
        return b""
    return buf.raw[:read.value]


def _peb_params_addr(k32, nt, h):
    """64 位进程才读 PEB：返回 RTL_USER_PROCESS_PARAMETERS 地址，否则 0。"""
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return 0
    wow64 = ctypes.c_int(0)
    if not k32.IsWow64Process(h, ctypes.byref(wow64)) or wow64.value:
        return 0
    pbi = _PROCESS_BASIC_INFORMATION()
    ret = ctypes.c_uint32(0)
    if nt.NtQueryInformationProcess(h, 0, ctypes.byref(pbi), ctypes.sizeof(pbi), ctypes.byref(ret)) != 0:
        return 0
    peb = pbi.PebBaseAddress
    if not peb:
        return 0
    # x64 PEB + 0x20 = ProcessParameters (PRTL_USER_PROCESS_PARAMETERS)
    raw = _read_mem(k32, h, peb + 0x20, 8)
    if len(raw) < 8:
        return 0
    return int.from_bytes(raw, "little")


def cwd(pid):
    """读 64 位进程的 PEB CurrentDirectory.DosPath；读不到或 32 位进程返回 ''。"""
    d = _load_dlls()
    if not d or type(pid) is not int or not 0 < pid < 2**32:
        return ""
    k32, nt = d["k32"], d["nt"]
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return ""
    try:
        params = _peb_params_addr(k32, nt, h)
        if not params:
            return ""
        # x64 RTL_USER_PROCESS_PARAMETERS + 0x38 = CurrentDirectory.DosPath (UNICODE_STRING, 16 bytes)
        raw_us = _read_mem(k32, h, params + 0x38, 16)
        if len(raw_us) < 16:
            return ""
        length = int.from_bytes(raw_us[0:2], "little")
        buf_ptr = int.from_bytes(raw_us[8:16], "little")
        if length <= 0 or length > 65534 or not buf_ptr:
            return ""
        raw_path = _read_mem(k32, h, buf_ptr, length)
        if not raw_path:
            return ""
        p = raw_path.decode("utf-16-le", "replace").rstrip("\x00")
        if p.startswith("\\\\?\\") and not p.startswith("\\\\?\\UNC\\"):
            p = p[4:]
        if len(p) > 3 and p.endswith("\\"):
            p = p.rstrip("\\")
        return p
    finally:
        k32.CloseHandle(h)


def env_session_id(pid):
    """只从 64 位进程环境块提取几家的对话编号，其余内容立即丢弃。一个时返回编号，多个时返回 (编号, …)。"""
    d = _load_dlls()
    if not d or type(pid) is not int or not 0 < pid < 2**32:
        return None
    k32, nt = d["k32"], d["nt"]
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return None
    try:
        params = _peb_params_addr(k32, nt, h)
        if not params:
            return None
        # x64 RTL_USER_PROCESS_PARAMETERS + 0x80 = Environment (PVOID)
        raw_env = _read_mem(k32, h, params + 0x80, 8)
        if len(raw_env) < 8:
            return None
        env_ptr = int.from_bytes(raw_env, "little")
        if not env_ptr:
            return None
        chunks = []
        off = 0
        # 最多读 128 KB，遇到双 NUL 立即停止
        while off < 131072:
            block = _read_mem(k32, h, env_ptr + off, 4096 - (env_ptr + off) % 4096)
            if not block:
                break
            chunks.append(block)
            if "\0\0" in b"".join(chunks[-2:]).decode("utf-16-le", "replace"):
                break
            off += len(block)
        if not chunks:
            return None
        text = b"".join(chunks).decode("utf-16-le", "replace")
        end = text.find("\x00\x00")
        if end >= 0:
            text = text[:end]
        ids = tuple(dict.fromkeys(m[1].lower() for m in map(_ENV_SID_RE.search, text.split("\x00")) if m))
        return ids if len(ids) > 1 else ids[0] if ids else None
    finally:
        k32.CloseHandle(h)


def _rm_query_one(rm, paths):
    """用 Restart Manager 查一批文件共被哪些 PID 占用；会话一定关闭。"""
    session = ctypes.c_uint32(0)
    key = ctypes.create_unicode_buffer(33)
    if rm.RmStartSession(ctypes.byref(session), 0, key) != 0:
        raise OSError("无法查询文件占用")
    try:
        sid = int(session.value)
        arr = (ctypes.c_wchar_p * len(paths))(*paths)
        if rm.RmRegisterResources(sid, len(paths), arr, 0, None, 0, None) != 0:
            raise OSError("无法登记文件占用")
        needed = ctypes.c_uint32(0)
        count = ctypes.c_uint32(0)
        reasons = ctypes.c_uint32(0)
        rc = rm.RmGetList(sid, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reasons))
        if rc == 0:
            return []
        if rc != ERROR_MORE_DATA or needed.value == 0:
            raise OSError("无法确认文件占用")
        for _ in range(3):
            n = int(needed.value)
            buf = (_RM_PROCESS_INFO * n)()
            count = ctypes.c_uint32(n)
            rc = rm.RmGetList(sid, ctypes.byref(needed), ctypes.byref(count), buf, ctypes.byref(reasons))
            if rc == 0:
                return sorted({int(buf[i].Process.dwProcessId) for i in range(int(count.value)) if buf[i].Process.dwProcessId})
            if rc != ERROR_MORE_DATA:
                break
        raise OSError("无法确认文件占用")
    finally:
        rm.RmEndSession(int(session.value))


_rm_lock = threading.Lock()
_rm_cache = {}
_RM_TTL = 8


def _holders(items):
    out = {p: [] for p in items}
    if not items:
        return out
    rm = _load_dlls().get("rm")
    if rm is None:
        raise OSError("无法查询文件占用")

    def query(batch):
        hits = _rm_query_one(rm, batch)
        if hits:
            if len(batch) == 1:
                out[batch[0]] = hits
            else:
                mid = len(batch) // 2
                query(batch[:mid])
                query(batch[mid:])

    for i in range(0, len(items), 256):
        query(items[i:i+256])
    return out


def holders(paths, strict=False):
    items = list(dict.fromkeys(str(p) for p in paths if p))
    try:
        return _holders(items)
    except OSError:
        if strict:
            raise
        return {p: [] for p in items}


def lock_holders(folder, strict=False, sid=None, cached=False):
    """列表和新会话认领用后台快照。打开、删除等操作绕过缓存。"""
    def scan():
        if sid is not None:
            if not re.fullmatch(r"[0-9a-f-]{36}", sid):
                raise OSError("对话编号无效")
            path = folder / (sid + ".lock")
            try:
                path.stat()
            except FileNotFoundError:
                return {}
            return holders([path], strict)
        paths = [p for p in folder.iterdir() if p.suffix == ".lock" and re.fullmatch(r"[0-9a-f-]{36}", p.stem)]
        return holders(paths, strict)

    if strict or not cached:
        return scan()

    def refresh():
        data = {}
        try:
            data = {p: ids for p, ids in scan().items() if ids}
        except OSError:
            pass
        finally:
            with _rm_lock:
                _rm_cache[folder] = time.monotonic(), data

    with _rm_lock:
        at, old = _rm_cache.get(folder, (float("-inf"), {}))
        if time.monotonic() - at >= _RM_TTL:
            _rm_cache[folder] = float("inf"), old
            threading.Thread(target=refresh, daemon=True).start()
        return old


# ---------- 进程探活与安全结束 ----------

def alive(pid):
    """Windows 下不能用 os.kill(pid, 0)；改用 OpenProcess + WaitForSingleObject/GetExitCodeProcess。"""
    if type(pid) is not int or not 0 < pid < 2**32:
        return False
    d = _load_dlls()
    if not d:
        return False
    k32 = d["k32"]
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, pid)
    if h:
        try:
            return k32.WaitForSingleObject(h, 0) == WAIT_TIMEOUT
        finally:
            k32.CloseHandle(h)
    err = getattr(ctypes, "get_last_error", lambda: 0)()
    if err == ERROR_ACCESS_DENIED:
        h2 = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h2:
            return getattr(ctypes, "get_last_error", lambda: 0)() == ERROR_ACCESS_DENIED
        try:
            code = ctypes.c_uint32(0)
            if k32.GetExitCodeProcess(h2, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return True
        finally:
            k32.CloseHandle(h2)
    return False


def end(pid, start, hard=False):
    # HWND 可以在检查和投递 WM_CLOSE 之间被复用。只允许用同一个进程句柄核对并结束。
    if not hard or type(pid) is not int or not 1 < pid < 2**32 or pid == os.getpid():
        return False
    if type(start) not in (int, float) or not start > 0:
        return False
    k32 = _load_dlls().get("k32")
    if not k32:
        return False
    h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE | PROCESS_TERMINATE, False, pid)
    if not h:
        return False
    try:
        if _query_start(k32, h) != start or k32.WaitForSingleObject(h, 0) != WAIT_TIMEOUT:
            return False
        return bool(k32.TerminateProcess(h, 1))
    finally:
        k32.CloseHandle(h)


# ---------- 磁盘、文件打开、定位、回收站、缩略图、终端 ----------

def drives():
    """列出 Windows 盘符根（如 ['C:\\', 'D:\\']）。"""
    d = _load_dlls()
    if not d:
        return []
    mask = int(d["k32"].GetLogicalDrives())
    out = []
    for i in range(26):
        if mask & (1 << i):
            root = f"{chr(65 + i)}:\\"
            if d["k32"].GetDriveTypeW(root) > 1:
                out.append(root)
    return out


def is_reparse_point(path):
    """判断路径是否为 NTFS junction 或符号链接。"""
    try:
        st = os.lstat(path)
        return _surrogate(st) or stat.S_ISLNK(st.st_mode)
    except FileNotFoundError:
        return False
    except OSError:
        return True


def open_path(p):
    if sys.platform != "win32":
        raise OSError("仅支持 Windows")
    os.startfile(str(p))


def reveal(p):
    """在资源管理器中定位文件：优先 SHOpenFolderAndSelectItems（不受空格/逗号影响），退回 explorer /select,。"""
    norm = os.path.normpath(str(p))
    d = _load_dlls()
    if d:
        ole32, sh32 = d["ole32"], d["sh32"]
        hr_co = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE)
        inited = hr_co in (0, 1)
        try:
            if inited:
                pidl = sh32.ILCreateFromPathW(norm)
                if pidl:
                    try:
                        if sh32.SHOpenFolderAndSelectItems(pidl, 0, None, 0) == 0:
                            return
                    finally:
                        sh32.ILFree(pidl)
        finally:
            if inited:
                ole32.CoUninitialize()
    subprocess.Popen(["explorer.exe", "/select,", norm], close_fds=True)


def _nuke_on_delete_enabled(k32, drive_root):
    """检查该卷是否在注册表里开启了“不移入回收站而是立即删除”（NukeOnDelete=1）。"""
    import winreg
    vol = ctypes.create_unicode_buffer(64)
    if not k32.GetVolumeNameForVolumeMountPointW(drive_root, vol, len(vol)):
        raise OSError("无法确认回收站设置")
    m = re.search(r"Volume(\{[^}]+\})", vol.value, re.I)
    if not m:
        raise OSError("无法确认磁盘")
    explorer = r"Software\Microsoft\Windows\CurrentVersion\Explorer"
    policy = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"
    for hive, key, name in (
        (winreg.HKEY_CURRENT_USER, explorer + "\\BitBucket\\Volume\\" + m[1], "NukeOnDelete"),
        (winreg.HKEY_CURRENT_USER, explorer + "\\BitBucket", "NukeOnDelete"),
        (winreg.HKEY_CURRENT_USER, policy, "NoRecycleFiles"),
        (winreg.HKEY_LOCAL_MACHINE, policy, "NoRecycleFiles"),
    ):
        try:
            with winreg.OpenKey(hive, key) as k:
                if winreg.QueryValueEx(k, name)[0]:
                    return True
        except FileNotFoundError:
            continue
    return False


def _preflight_trash(paths, k32=None, sh32=None):
    """回收站前置校验：网络盘、移动盘、超长路径、禁用回收站一律拒绝，绝不允许静默永久删除。"""
    clean, checked = [], set()
    for raw in paths:
        s = str(raw)
        if not s or "\0" in s:
            raise OSError("路径无效")
        if win_is_extended(s) or win_is_unc(s):
            raise OSError("网络路径或扩展路径无法移到回收站，未删除")
        norm = win_long(s)
        if not norm or norm == win_drive(norm) or norm[3:].split("\\")[0].lower() == "$recycle.bin":
            raise OSError("路径无效，无法移到回收站")
        if len(norm.encode("utf-16-le")) >= 2 * MAX_PATH:
            raise OSError("路径过长，无法移到回收站，未删除")
        if not os.path.lexists(norm):
            raise FileNotFoundError(norm)
        drv = win_drive(norm)
        if not drv:
            raise OSError("该路径不支持回收站，未删除")
        clean.append(norm)
        if drv in checked:
            continue
        checked.add(drv)
        if k32 is not None:
            if int(k32.GetDriveTypeW(drv)) != DRIVE_FIXED:
                raise OSError("非本地固定磁盘不支持回收站，未删除")
            if _nuke_on_delete_enabled(k32, drv):
                raise OSError(f"{drv} 已关闭回收站，未删除")
        if sh32 is not None:
            info = _SHQUERYRBINFO()
            info.cbSize = ctypes.sizeof(info)
            if sh32.SHQueryRecycleBinW(drv, ctypes.byref(info)) != 0:
                raise OSError(f"{drv} 回收站不可用，未删除")
    return clean


def _com_vtable(ptr, idx, restype, *argtypes):
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    fn_ptr = ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))[idx]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fn_ptr)


class _RecycleSink:
    """IFileOperationProgressSink。只排队还不能证明 Shell 最终会选择回收。"""
    def __init__(self):
        self.refs = 1
        self.before = self.after = 0
        self.failed = False
        self.trace = {}
        P, D, R = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32
        proto = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
        def method(fn, *args, result=R):
            return proto(result, P, *args)(fn)

        ok = lambda *_: 0
        self.methods = [
            method(self.query, P, ctypes.POINTER(P)), method(self.add, result=D), method(self.release, result=D),
            method(ok), method(ok, R),
            method(ok, D, P, P), method(ok, D, P, P, R, P),
            method(ok, D, P, P, P), method(ok, D, P, P, P, R, P),
            method(ok, D, P, P, P), method(ok, D, P, P, P, R, P),
            method(self.pre, D, P), method(self.post, D, P, R, P),
            method(ok, D, P, P), method(ok, D, P, P, P, D, R, P),
            method(ok, D, D), method(ok), method(ok), method(ok),
        ]
        self.table = (P * len(self.methods))(*(ctypes.cast(fn, P) for fn in self.methods))
        self.obj = P(ctypes.addressof(self.table))
        self.ptr = ctypes.addressof(self.obj)

    def query(self, this, iid, out):
        out[0] = None
        if ctypes.string_at(iid, 16) not in (bytes(_guid("00000000-0000-0000-c000-000000000046")),
                                            bytes(_guid("04b0f1a7-9490-44bc-96e1-4296a31252e2"))):
            return -2147467262  # E_NOINTERFACE
        out[0] = this
        self.add(this)
        return 0

    def add(self, this):
        self.refs += 1
        return self.refs

    def release(self, this):
        self.refs -= 1
        return self.refs

    def pre(self, this, flags, item):
        self.trace["pre.dwFlags"] = flags
        if self.failed or not item or not flags & TSF_DELETE_RECYCLE_IF_POSSIBLE:
            self.failed = True
            return -2147467260
        self.before += 1
        return 0

    def post(self, this, flags, item, hr, recycled):
        self.trace.update({"post.dwFlags": flags, "hrDelete": hr, "回收项": int(bool(recycled))})
        # HRESULT 的成功码不只 S_OK，仍须拿到实际回收项。
        if self.failed or hr < 0 or not recycled or self.after >= self.before:
            self.failed = True
            return -2147467260
        self.after += 1
        return 0


def _trash_sta(d, clean):
    """在 STA 线程里通过 IFileOperation + FOFX_RECYCLEONDELETE 移入回收站。"""
    ole32, sh32 = d["ole32"], d["sh32"]
    hr = ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE)
    if hr not in (0, 1):
        raise OSError(f"COM 初始化失败 (0x{hr & 0xffffffff:08x})")
    pfo = ctypes.c_void_p(0)
    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(CLSID_FileOperation), None, CLSCTX_INPROC_SERVER,
            ctypes.byref(IID_IFileOperation), ctypes.byref(pfo),
        )
        if hr != 0 or not pfo.value:
            raise OSError(f"无法创建回收站操作对象 (0x{hr & 0xffffffff:08x})")
        try:
            # IFileOperation vtable: 2=Release, 5=SetOperationFlags, 18=DeleteItem, 21=PerformOperations, 22=GetAnyOperationsAborted
            set_flags = _com_vtable(pfo.value, 5, ctypes.c_long, ctypes.c_uint32)
            del_item = _com_vtable(pfo.value, 18, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p)
            perform = _com_vtable(pfo.value, 21, ctypes.c_long)
            aborted = _com_vtable(pfo.value, 22, ctypes.c_long, ctypes.POINTER(ctypes.c_int))

            sink = _RecycleSink()
            flags = (FOFX_RECYCLEONDELETE | FOFX_ADDUNDORECORD | FOFX_EARLYFAILURE | FOF_ALLOWUNDO |
                     FOF_SILENT | FOF_NOERRORUI | FOF_NOCONFIRMATION | FOF_NO_CONNECTED_ELEMENTS)
            def failure():
                details = " ".join(f"{name}=0x{code & 0xffffffff:08x}" for name, code in sink.trace.items())
                return OSError(f"回收未确认（{sink.before}/{sink.after}/{len(clean)}）{details}")

            sink.trace["SetFlags"] = set_flags(pfo.value, flags)
            if sink.trace["SetFlags"] < 0:
                raise failure()
            for path in clean:
                item = ctypes.c_void_p(0)
                hr = sh32.SHCreateItemFromParsingName(path, None, ctypes.byref(IID_IShellItem), ctypes.byref(item))
                sink.trace["Item"] = hr
                if hr < 0 or not item.value:
                    raise failure()
                try:
                    sink.trace["Delete"] = del_item(pfo.value, item.value, sink.ptr)
                    if sink.trace["Delete"] < 0:
                        raise failure()
                finally:
                    _com_vtable(item.value, 2, ctypes.c_uint32)(item.value)
            sink.trace["Perform"] = perform(pfo.value)
            any_aborted = ctypes.c_int(0)
            sink.trace["Aborted"] = aborted(pfo.value, ctypes.byref(any_aborted))
            if (sink.trace["Perform"] < 0 or sink.trace["Aborted"] != 0 or any_aborted.value or sink.failed
                    or sink.before != len(clean) or sink.after != len(clean)):
                sink.trace["取消"] = any_aborted.value
                raise failure()
        finally:
            _com_vtable(pfo.value, 2, ctypes.c_uint32)(pfo.value)
    finally:
        ole32.CoUninitialize()


_trash_lock = threading.Lock()


def _protected_trash(d, clean):
    # 不遍历目录树。普通单文件尽量留一个同卷硬链接，云端占位符可能不支持。
    links = []
    confirmed = False
    try:
        for src in clean:
            st = os.lstat(src)
            if _surrogate(st):
                raise OSError("不能回收链接")
            if stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_READONLY):
                continue
            dst = os.path.join(os.path.dirname(src), ".ccdesk-save-" + os.urandom(12).hex())
            os.link(src, dst)
            links.append((src, dst, st))
        _trash_sta(d, clean)
        confirmed = True
    finally:
        saved = []
        for src, dst, st in reversed(links):
            try:
                cur = os.lstat(dst)
                if (os.path.samestat(cur, st) and cur.st_nlink > st.st_nlink and
                        (confirmed or os.path.samefile(src, dst))):
                    os.unlink(dst)
                    continue
            except OSError:
                pass
            saved.append(dst)
        if saved:
            reason = sys.exc_info()[1] or "回收副本未清理"
            raise OSError(f"已保留副本：{saved[0]}（{reason}）")


def trash(paths):
    """把一个或多个文件/文件夹移到 Windows 回收站；无法进回收站时抛 OSError，绝不永久删除。"""
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    items = [str(p) for p in paths if p]
    if not items:
        return
    d = _load_dlls()
    if not d:
        raise OSError("仅支持 Windows")
    # 独立 STA 线程执行 COM，避免当前线程已处于 MTA（RPC_E_CHANGED_MODE）导致失败
    err = [None]

    def worker():
        try:
            with _trash_lock:
                clean = _preflight_trash(items, k32=d["k32"], sh32=d["sh32"])
                clean = list(dict.fromkeys(clean))
                names = {p.lower() for p in clean}
                if len(names) != len(clean):
                    raise OSError("回收路径重复")
                for path in clean:
                    parent = os.path.dirname(path)
                    while parent != os.path.dirname(parent):
                        if parent.lower() in names:
                            raise OSError("不能同时回收文件夹和其中的文件")
                        parent = os.path.dirname(parent)
                _protected_trash(d, clean)
        except BaseException as e:
            err[0] = e

    th = threading.Thread(target=worker, daemon=True)
    th.start()
    th.join()  # 不能在 Shell 仍可能移动文件时通知调用方回滚
    if err[0] is not None:
        raise err[0]


def _resolve_argv(argv, env=None):
    import plat
    return plat.resolve(argv, env=env)


def open_terminal(argv, cwd, env=None):
    """在独立终端窗口启动命令：有 wt.exe 且无需注入自定义环境/特殊字符时用 Windows Terminal，否则用新控制台窗口。"""
    if not argv:
        raise OSError("命令为空")
    norm_cwd = os.path.normpath(str(cwd)) if cwd else None
    full_env = dict(os.environ, **env) if env else None
    resolved = _resolve_argv(list(argv), env=full_env)
    wt = shutil.which("wt.exe") or shutil.which("wt")
    # wt.exe 会把分号当多标签分隔符，且连到已有窗口时会忽略 Popen 传入的 env
    has_special = any((";" in a or "\n" in a or "\r" in a) for a in [*resolved, norm_cwd or ""])
    import plat
    if isinstance(resolved, plat.Batch):
        subprocess.Popen(plat.command_line(resolved), cwd=norm_cwd, env=full_env, creationflags=NEW_CONSOLE, close_fds=True)
        return
    if wt and not env and not has_special:
        cmd = [wt]
        if norm_cwd:
            cmd += ["-d", norm_cwd]
        cmd += ["--", *resolved]
        subprocess.Popen(cmd, cwd=norm_cwd, close_fds=True)
        return
    subprocess.Popen(resolved, cwd=norm_cwd, env=full_env, creationflags=NEW_CONSOLE, close_fds=True)


def thumb(src, dst, size=480):
    """缩略图生成：暂返回 False，由前端显示文件图标（未在真 Windows 上验证 IShellItemImageFactory + GDI+，避免服务内崩溃）。"""
    return False


# 只读到 OperStatus，后续字段随系统版本变化。
class _Adapter(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("index", ctypes.c_uint32),
                ("next", ctypes.c_void_p), ("name", ctypes.c_void_p), ("first", ctypes.c_void_p),
                ("unused", ctypes.c_void_p * 6), ("mac", ctypes.c_ubyte * 8),
                ("size", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("mtu", ctypes.c_uint32),
                ("kind", ctypes.c_uint32), ("status", ctypes.c_uint32)]


class _Unicast(ctypes.Structure):
    _fields_ = [("header", ctypes.c_uint64), ("next", ctypes.c_void_p),
                ("addr", ctypes.c_void_p), ("length", ctypes.c_int)]


def _adapter_ips(query):
    n = ctypes.c_uint32(15 * 1024)
    for _ in range(3):
        buf = ctypes.create_string_buffer(n.value)
        rc = query(socket.AF_INET, 0x0e, None, buf, ctypes.byref(n))
        if rc == 111:  # ERROR_BUFFER_OVERFLOW，网卡列表可能刚变
            continue
        if rc:
            return []
        ips = []
        ptr = ctypes.addressof(buf)
        while ptr:
            a = _Adapter.from_address(ptr)
            ptr = a.next
            if a.length < _Adapter.status.offset + 4 or a.status != 1 or a.kind not in (6, 71):
                continue
            cur = a.first
            while cur:
                u = _Unicast.from_address(cur)
                cur = u.next
                if u.addr and u.length >= 16 and ctypes.c_uint16.from_address(u.addr).value == socket.AF_INET:
                    ips.append(socket.inet_ntoa(ctypes.string_at(u.addr + 4, 4)))
        return list(dict.fromkeys(ips))
    return []


def adapter_ips():
    try:
        query = ctypes.WinDLL("iphlpapi", use_last_error=True).GetAdaptersAddresses
        D, P = ctypes.c_uint32, ctypes.c_void_p
        query.argtypes = [D, D, P, P, ctypes.POINTER(D)]
        query.restype = D
        return _adapter_ips(query)
    except (OSError, AttributeError):
        return []
