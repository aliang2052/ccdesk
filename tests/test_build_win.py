"""Windows 免安装打包测试（Mac/Windows 均可运行，下载部分使用假 zip）。"""
import ast
import hashlib
import io
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import build_win


def make_fake_embed_zip(dest: Path, *, drop: set[str] = frozenset(), drop_stdlib: set[str] = frozenset()) -> tuple[Path, str]:
    """构造最小假 embeddable Python 3.13 zip，返回路径和 SHA256。"""
    stdlib_buf = io.BytesIO()
    with zipfile.ZipFile(stdlib_buf, "w", zipfile.ZIP_DEFLATED) as sz:
        stdlib_entries = {
            "sqlite3/__init__.pyc": b"fake-sqlite3",
            "ssl.pyc": b"fake-ssl",
            "ctypes/__init__.pyc": b"fake-ctypes",
            "tomllib/__init__.pyc": b"fake-tomllib",
        }
        for name, data in stdlib_entries.items():
            if not any(name.startswith(d) for d in drop_stdlib):
                sz.writestr(name, data)

    files = {
        "python.exe": b"MZ-py",
        "pythonw.exe": b"MZ-pyw",
        f"python{build_win.PY_MAJOR_MINOR}.dll": b"MZ-dll",
        f"python{build_win.PY_MAJOR_MINOR}.zip": stdlib_buf.getvalue(),
        build_win.PTH_NAME: f"python{build_win.PY_MAJOR_MINOR}.zip\r\n.\r\n\r\n#import site\r\n".encode("ascii"),
        "_sqlite3.pyd": b"MZ-sqlite3",
        "sqlite3.dll": b"MZ-sqlite3-dll",
        "_ssl.pyd": b"MZ-ssl",
        "libcrypto-3.dll": b"MZ-crypto",
        "libssl-3.dll": b"MZ-libssl",
        "_ctypes.pyd": b"MZ-ctypes",
        "vcruntime140.dll": b"MZ-vc",
        "LICENSE.txt": b"PSF License",
    }
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            if name not in drop:
                zf.writestr(name, data)
    return dest, build_win.sha256_file(dest)


def collect_local_imports(repo: Path, entries: tuple[str, ...]) -> set[str]:
    """从入口脚本出发做 AST 闭包扫描，收集全部被引用的同目录模块文件名。"""
    repo_mods = {p.stem for p in repo.glob("*.py")}
    seen: set[str] = set()
    stack = [Path(e).stem for e in entries]
    while stack:
        mod = stack.pop()
        if mod in seen:
            continue
        seen.add(mod)
        tree = ast.parse((repo / f"{mod}.py").read_text(encoding="utf-8"), filename=f"{mod}.py")
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            else:
                continue
            for dep in names:
                if dep in repo_mods and dep not in seen:
                    stack.append(dep)
    return {f"{m}.py" for m in seen}


class BuildWinTests(unittest.TestCase):
    def test_constants_and_repo_files(self):
        self.assertEqual(build_win.VERSION, (ROOT / "VERSION").read_text(encoding="utf-8").strip())
        self.assertRegex(build_win.PY_VERSION, r"^3\.13\.\d+$")
        self.assertRegex(build_win.PY_SHA256, r"^[0-9a-f]{64}$")
        self.assertIn("dist/", (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())

    def test_whitelist_covers_all_imported_local_modules(self):
        build_win.check_local_imports(ROOT)
        needed = collect_local_imports(ROOT, ("server.py", "keeper.py", "term.py", "dshcli.py", "library.py", "spend.py"))
        packed = set(build_win.RUNTIME_PY)
        self.assertEqual(needed - packed, set(), f"白名单遗漏被导入的本地模块：{needed - packed}")
        # 仓库根目录目前所有 .py 均为运行时模块，避免新增文件被漏掉
        all_root_py = {p.name for p in ROOT.glob("*.py")}
        self.assertEqual(all_root_py, packed)

    def test_build_excludes_user_data_and_non_runtime_files(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            stage_repo = tmp / "repo"
            stage_repo.mkdir()
            # 仅复制白名单文件和额外塞入一大批必须被排除的脏数据/开发文件
            for rel in (*build_win.RUNTIME_PY, *build_win.RUNTIME_ASSETS):
                dst = stage_repo / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / rel, dst)

            forbidden_files = [
                "marks.json", "sides.json", "sides.broken", "branches.json", "tasks.json",
                "webopen.json", "places.json", "usage.json", "cache.json", "agents.json",
                "nap.json", "prefs.json", "unread.json", "spend.db", "spend.db-wal", "library.db", "server.log", "server.err.log",
                "files/pic.png", "library/index.json", "thumbs/t.jpg", "docs/note.md",
                "trash/1/info.json", "dshlog/run.log", "phone/cert.pem", "phone/phone.json",
                "phone/relay.json", "phone/ca.key", "phone/ca.crt", "phone/app.key", "phone/app.crt", "phone/access.jsonl",
                "tests/test_all.py", "tools/build_win.py", "reports/r.md",
                "REPORT-win-os.md", "REVIEW-codex.md", "WINDOWS.md", "start.sh",
                ".github/workflows/windows.yml", "__pycache__/server.cpython-313.pyc",
            ]
            for rel in forbidden_files:
                p = stage_repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"forbidden")

            fake_py, fake_sha = make_fake_embed_zip(tmp / "fake-embed.zip")
            out_zip = tmp / "dist" / f"CCDesk-{build_win.VERSION}-win-x64.zip"
            built = build_win.build(stage_repo, out_path=out_zip, python_zip=fake_py, expected_sha256=fake_sha)
            self.assertEqual(built, out_zip.resolve())
            self.assertTrue(built.is_file())

            with zipfile.ZipFile(built, "r") as zf:
                names = set(zf.namelist())
                # 解压后顶层只有 CCDesk/ 一个目录
                self.assertTrue(all(n.startswith("CCDesk/") for n in names))
                self.assertEqual({n.split("/")[0] for n in names}, {"CCDesk"})

                # 运行文件与许可证都在包内
                for rel in (*build_win.RUNTIME_PY, *build_win.RUNTIME_ASSETS):
                    self.assertIn(f"CCDesk/{rel}", names)
                self.assertIn("CCDesk/vendor/LICENSE-xterm.txt", names)
                self.assertIn("CCDesk/python/LICENSE.txt", names)
                self.assertIn("CCDesk/python/pythonw.exe", names)
                self.assertIn("CCDesk/python/python.exe", names)

                # 所有用户数据、测试、工具、文档都不得进入包内
                for rel in forbidden_files:
                    self.assertNotIn(f"CCDesk/{rel}", names, f"不应打包：{rel}")
                for n in names:
                    self.assertFalse(n.endswith(".db"), f"不应包含数据库：{n}")
                    self.assertFalse("__pycache__" in n, f"不应包含缓存：{n}")

                # 检查 _pth 内容与编码（严禁 UTF-8 BOM）
                pth_raw = zf.read(f"CCDesk/python/{build_win.PTH_NAME}")
                self.assertFalse(pth_raw.startswith(b"\xef\xbb\xbf"), "_pth 不能带 UTF-8 BOM")
                self.assertTrue(all(b < 128 for b in pth_raw), "_pth 必须纯 ASCII")
                self.assertNotIn(b"\n", pth_raw.replace(b"\r\n", b""), "_pth 必须使用 CRLF")
                pth_lines = [l.strip() for l in pth_raw.decode("ascii").splitlines() if l.strip() and not l.startswith("#")]
                self.assertEqual(pth_lines, [f"python{build_win.PY_MAJOR_MINOR}.zip", ".", ".."])
                self.assertNotIn("import site", pth_lines)

                # 检查使用说明.txt 编码与核心说明项
                readme_raw = zf.read(f"CCDesk/{build_win.README_NAME}")
                self.assertTrue(readme_raw.startswith(b"\xef\xbb\xbf"), "使用说明.txt 必须带 UTF-8 BOM")
                self.assertIn(b"\r\n", readme_raw)
                self.assertNotIn(b"\n", readme_raw.replace(b"\r\n", b""), "使用说明.txt 必须全 CRLF")
                readme_text = readme_raw.decode("utf-8-sig")
                for kw in ("start.cmd", "SmartScreen", "Program Files", "覆盖", "停止服务", "Git for Windows", "Claude", "Codex"):
                    self.assertIn(kw, readme_text, f"使用说明缺少关键词：{kw}")

    def test_download_and_sha256_verification(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            fake_py, fake_sha = make_fake_embed_zip(tmp / "src.zip")
            raw = fake_py.read_bytes()
            cache = tmp / "cache"

            class FakeResp(io.BytesIO):
                def __enter__(self): return self
                def __exit__(self, *a): self.close()

            with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **kw: FakeResp(raw)) as dl:
                got = build_win.ensure_embed_zip(cache, "https://example.invalid/py.zip", fake_sha)
                self.assertEqual(got, cache / build_win.PY_ZIP_NAME)
                self.assertEqual(dl.call_count, 1)
                # 命中缓存后不再重复下载
                got2 = build_win.ensure_embed_zip(cache, "https://example.invalid/py.zip", fake_sha)
                self.assertEqual(got2, got)
                self.assertEqual(dl.call_count, 1)

            # 校验和不匹配必须失败且不留脏文件
            bad_cache = tmp / "bad-cache"
            with mock.patch("urllib.request.urlopen", side_effect=lambda *a, **kw: FakeResp(raw)):
                with self.assertRaisesRegex(ValueError, "SHA256"):
                    build_win.ensure_embed_zip(bad_cache, "https://example.invalid/py.zip", "0" * 64)
            self.assertEqual(list(bad_cache.iterdir()), [])

    def test_rejects_broken_embed_zip_and_missing_import(self):
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            for label, kw in (
                ("缺 pythonw.exe", {"drop": {"pythonw.exe"}}),
                ("缺 _sqlite3.pyd", {"drop": {"_sqlite3.pyd"}}),
                ("缺 tomllib", {"drop_stdlib": {"tomllib/"}}),
            ):
                bad_zip, bad_sha = make_fake_embed_zip(tmp / f"{abs(hash(label))}.zip", **kw)
                with self.subTest(label), self.assertRaises(ValueError):
                    build_win.build(ROOT, out_path=tmp / "out.zip", python_zip=bad_zip, expected_sha256=bad_sha)

            # 白名单漏模块必须被 check_local_imports 拦截
            with self.assertRaisesRegex(ValueError, "白名单漏掉本地模块"):
                build_win.check_local_imports(ROOT, runtime_py=tuple(p for p in build_win.RUNTIME_PY if p != "osapi.py"))

    def test_start_ps1_prefers_bundled_python(self):
        raw = (ROOT / "start.ps1").read_bytes()
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        text = raw.decode("utf-8-sig")
        idx_pyw = text.find(r"python\python.exe")
        idx_sys = text.find("'python.exe', 'python3.exe'")
        self.assertGreater(idx_pyw, 0)
        self.assertGreater(idx_sys, idx_pyw, "必须先查自带 python\\python.exe 再查系统 Python")
        self.assertNotIn(r"python\pythonw.exe", text, "pythonw 没有标准流，dsh 对话会打不开")


if __name__ == "__main__":
    unittest.main()
