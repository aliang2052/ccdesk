#!/usr/bin/env python3
"""打包免装 Python 的 Windows 压缩包：dist/CCDesk-<版本>-win-x64.zip。仅用标准库。"""
import argparse
import ast
import hashlib
import io
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

VERSION = (Path(__file__).resolve().parents[1] / "VERSION").read_text(encoding="utf-8").strip()
ROOT_DIR = "CCDesk"

# Python 3.13 系列最后一个带 Windows embeddable 二进制包的版本（3.13.18 起仅源码发布）
PY_VERSION = "3.13.17"
PY_MAJOR_MINOR = "313"
PY_ZIP_NAME = f"python-{PY_VERSION}-embed-amd64.zip"
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/{PY_ZIP_NAME}"
PY_SHA256 = "9e35319bffedab8b36ad44d8f377cb4f1733bcec257a0b6d04d94f01486ddb38"

# 严格白名单：只装运行必需的文件，绝不混入测试、工具、文档或用户数据
RUNTIME_PY = (
    "agents.py",
    "agy.py",
    "appgate.py",
    "asks.py",
    "autodoc.py",
    "branch.py",
    "choices.py",
    "codex.py",
    "conpty.py",
    "disk.py",
    "docs.py",
    "dsh.py",
    "dshcli.py",
    "fulltext.py",
    "gitview.py",
    "ipc.py",
    "keeper.py",
    "library.py",
    "look.py",
    "naming.py",
    "next_reply.py",
    "nap.py",
    "osapi.py",
    "phone.py",
    "pi.py",
    "plat.py",
    "prefs.py",
    "preview.py",
    "qr.py",
    "remote.py",
    "rules.py",
    "screen.py",
    "server.py",
    "studio.py", "studio_cli.py", "studio_srv.py",
    "share.py",
    "side.py",
    "sizes.py",
    "skills.py",
    "spend.py",
    "tasks.py",
    "term.py",
    "unread.py",
    "usage.py",
)

RUNTIME_ASSETS = (
    "index.html",
    "CHANGELOG.md",
    "VERSION",
    "start.cmd",
    "start.ps1",
    "vendor/xterm.js",
    "vendor/xterm.css",
    "vendor/addon-fit.js",
    "vendor/addon-unicode11.js",
    "vendor/LICENSE-xterm.txt",
)

OPTIONAL_LICENSES = (
    "LICENSE",
    "LICENSE.txt",
)

# embeddable 会忽略脚本所在目录和 PYTHONPATH；写 .. 让 server/keeper/term/dshcli 及 -I 子进程能 import 上级目录模块。
# 必须纯 ASCII 无 BOM，否则 CPython 会把 BOM 当作首行路径前缀导致找不到 python313.zip。
PTH_NAME = f"python{PY_MAJOR_MINOR}._pth"
PTH_CONTENT = f"python{PY_MAJOR_MINOR}.zip\r\n.\r\n..\r\n#import site\r\n"

REQUIRED_PY_FILES = (
    "python.exe",
    "pythonw.exe",
    f"python{PY_MAJOR_MINOR}.dll",
    f"python{PY_MAJOR_MINOR}.zip",
    PTH_NAME,
    "_sqlite3.pyd",
    "sqlite3.dll",
    "_ssl.pyd",
    "libcrypto-3.dll",
    "libssl-3.dll",
    "_ctypes.pyd",
)

REQUIRED_STDLIB_PREFIXES = (
    ("sqlite3", ("sqlite3/",)),
    ("ssl", ("ssl.pyc", "ssl.py")),
    ("ctypes", ("ctypes/",)),
    ("tomllib", ("tomllib/",)),
)

README_NAME = "使用说明.txt"
README_TEXT = """CCDesk Windows 免安装版使用说明（v{version}）

1. 启动方式
   先将压缩包完整解压到普通文件夹，双击里面的 start.cmd。
   后台启动完成后会自动打开浏览器（默认地址 http://127.0.0.1:47821/）。

2. 遇到 SmartScreen 提示怎么办
   首次运行若提示“Windows 已保护你的电脑”，点击“更多信息”→“仍要运行”。

3. 解压位置注意
   请勿放到 C:\\Program Files、C:\\Program Files (x86) 或 C:\\Windows 等系统受保护目录，
   程序运行需要向当前文件夹写入配置和缓存。建议放在桌面或 D:\\CCDesk。

4. 如何更新
   先停止正在运行的服务，再下载新版压缩包，直接解压并覆盖原文件夹中的文件即可。
   对话标记、置顶、设置、本地记录等数据均保存在当前文件夹，不会被覆盖丢失。

5. 如何停止服务
   在网页左下角点击“设置”→“停止服务”。

6. 手机访问说明
   开启“手机访问”时需要 openssl 生成本地加密证书，请先安装 Git for Windows
   （https://git-scm.com/downloads/win，安装后即自带 OpenSSL）。

7. Claude / Codex 需自行安装
   本压缩包仅内置了运行 CCDesk 所需的 Python 运行环境，
   Claude Code、Codex 等 AI 工具仍需按各自官方方式自行安装。
"""


def render_readme(version: str = VERSION) -> bytes:
    """生成 UTF-8 带 BOM、CRLF 的使用说明，兼容 Windows 记事本和 PowerShell。"""
    body = README_TEXT.format(version=version).replace("\r\n", "\n").replace("\n", "\r\n")
    return body.encode("utf-8-sig")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_local_imports(repo: Path, runtime_py: tuple[str, ...] = RUNTIME_PY) -> None:
    """确认白名单内所有 .py 文件引用的仓库同目录模块都在白名单里。"""
    repo_mods = {p.stem for p in repo.glob("*.py")}
    packed = {Path(name).stem for name in runtime_py}
    missing = set()
    for rel in runtime_py:
        src_path = repo / rel
        if not src_path.is_file():
            raise FileNotFoundError(f"缺少运行文件：{rel}")
        tree = ast.parse(src_path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            else:
                continue
            for mod in names:
                if mod in repo_mods and mod not in packed:
                    missing.add(f"{rel} -> {mod}.py")
    if missing:
        raise ValueError("白名单漏掉本地模块：" + ", ".join(sorted(missing)))


def ensure_embed_zip(cache_dir: Path, url: str = PY_URL, expected_sha256: str = PY_SHA256,
                     local_zip: Path | None = None) -> Path:
    """获取并严格校验官方 embeddable Python 压缩包。"""
    if local_zip is not None:
        if not local_zip.is_file():
            raise FileNotFoundError(f"找不到指定的 Python 压缩包：{local_zip}")
        got = sha256_file(local_zip)
        if got.lower() != expected_sha256.lower():
            raise ValueError(f"Python 压缩包 SHA256 不匹配：期望 {expected_sha256}，实际 {got}")
        return local_zip

    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / PY_ZIP_NAME
    if target.is_file() and sha256_file(target).lower() == expected_sha256.lower():
        return target

    tmp = target.with_suffix(".zip.tmp")
    req = urllib.request.Request(url, headers={"User-Agent": f"CCDesk-build/{VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
            while True:
                buf = resp.read(1 << 18)
                if not buf:
                    break
                out.write(buf)
        got = sha256_file(tmp)
        if got.lower() != expected_sha256.lower():
            raise ValueError(f"下载的 Python 压缩包 SHA256 校验失败：期望 {expected_sha256}，实际 {got}")
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return target


def _safe_rel_zip_path(name: str) -> str:
    norm = name.replace("\\", "/")
    if norm.startswith("/") or ".." in norm.split("/") or (len(norm) >= 2 and norm[1] == ":"):
        raise ValueError(f"压缩包内路径不安全：{name!r}")
    return norm


def inspect_embed_zip(zf: zipfile.ZipFile) -> None:
    """确认 embeddable Python 包含 pythonw.exe 以及 sqlite3/ssl/ctypes/tomllib。"""
    names = {_safe_rel_zip_path(n) for n in zf.namelist()}
    missing = [f for f in REQUIRED_PY_FILES if f not in names]
    if missing:
        raise ValueError("embeddable Python 缺少必要文件：" + ", ".join(missing))

    stdlib_zip = f"python{PY_MAJOR_MINOR}.zip"
    with zipfile.ZipFile(io.BytesIO(zf.read(stdlib_zip))) as sz:
        snames = sz.namelist()
    for mod, prefixes in REQUIRED_STDLIB_PREFIXES:
        if not any(any(s.startswith(p) for p in prefixes) for s in snames):
            raise ValueError(f"{stdlib_zip} 缺少标准库模块：{mod}")


def _write_entry(zf: zipfile.ZipFile, arcname: str, data: bytes) -> None:
    info = zipfile.ZipInfo(arcname)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    zf.writestr(info, data)


def build(repo: Path, out_path: Path | None = None, python_zip: Path | None = None,
          expected_sha256: str = PY_SHA256, version: str = VERSION,
          cache_dir: Path | None = None) -> Path:
    repo = repo.resolve()
    check_local_imports(repo)

    runtime_files = list(RUNTIME_PY) + list(RUNTIME_ASSETS)
    runtime_files.extend(sorted(f.relative_to(repo).as_posix() for f in (repo / "studio_kit").rglob("*")
                                if f.is_file() and not f.is_symlink() and f.suffix in {".py", ".html", ".js", ".css", ".json"}))
    for rel in runtime_files:
        if not (repo / rel).is_file():
            raise FileNotFoundError(f"缺少运行文件：{rel}")
    for rel in OPTIONAL_LICENSES:
        if (repo / rel).is_file():
            runtime_files.append(rel)

    if cache_dir is None:
        cache_dir = repo / ".tmp" / "win-pkg-cache"
    embed_path = ensure_embed_zip(cache_dir, PY_URL, expected_sha256, local_zip=python_zip)

    if out_path is None:
        out_path = repo / "dist" / f"CCDesk-{version}-win-x64.zip"
    out_path = out_path.resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_suffix(".zip.tmp")

    try:
        with zipfile.ZipFile(embed_path, "r") as pyzf:
            inspect_embed_zip(pyzf)
            with zipfile.ZipFile(tmp_out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as out:
                # 1. 写入白名单程序文件
                for rel in sorted(runtime_files):
                    _write_entry(out, f"{ROOT_DIR}/{rel}", (repo / rel).read_bytes())

                # 2. 写入使用说明（UTF-8 带 BOM、CRLF）
                _write_entry(out, f"{ROOT_DIR}/{README_NAME}", render_readme(version))

                # 3. 写入内置 embeddable Python（替换 _pth，使其能 import 上级 CCDesk 目录）
                for info in sorted(pyzf.infolist(), key=lambda i: i.filename):
                    if info.is_dir():
                        continue
                    rel = _safe_rel_zip_path(info.filename)
                    data = PTH_CONTENT.encode("ascii") if rel == PTH_NAME else pyzf.read(info.filename)
                    _write_entry(out, f"{ROOT_DIR}/python/{rel}", data)

        os.replace(tmp_out, out_path)
    finally:
        if tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
    return out_path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="构建免装 Python 的 CCDesk Windows 压缩包")
    ap.add_argument("--out", type=Path, default=None, help="输出 zip 路径")
    ap.add_argument("--python-zip", type=Path, default=None, help="本地 embeddable Python zip 路径")
    ap.add_argument("--version", default=VERSION, help="版本号")
    args = ap.parse_args(argv)
    repo = Path(__file__).resolve().parent.parent
    out = build(repo, out_path=args.out, python_zip=args.python_zip, version=args.version)
    print(f"已生成：{out}（{out.stat().st_size / (1 << 20):.2f} MB）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
