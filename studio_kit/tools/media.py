"""素材识别与 BGM 登记。BGM 一律引用原文件，不复制；登记表放在 工程/.local/bgm.json，预览服务不会对外提供。"""
import json
import os
import re
import secrets
import subprocess
import time
import unicodedata
from pathlib import Path

from . import sysutil

AUDIO = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".ogg"}
VIDEO = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
IMAGE = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic"}
VOICE = re.compile(r"口播|人声|旁白|配音|a-?roll|voice", re.I)
SKIP = {"工程", "node_modules", "__pycache__", "历史"}


def nfc(s) -> str:
    return unicodedata.normalize("NFC", str(s))


def scan(root: Path, limit: int = 4000, seconds: float = 4.0) -> dict:
    """数一数文件夹里有什么，只看名字，不读内容、不改动。"""
    out = {"voice": [], "video": [], "image": [], "audio": [], "more": False}
    n, end = 0, time.monotonic() + seconds
    for base, dirs, files in os.walk(root):
        depth = len(Path(base).relative_to(root).parts)
        dirs[:] = [] if depth >= 3 else sorted(d for d in dirs if not d.startswith(".") and d not in SKIP)
        for f in sorted(files):
            n += 1
            if n > limit or time.monotonic() > end:
                out["more"] = True
                return out
            if f.startswith("."):
                continue
            ext = os.path.splitext(f)[1].lower()
            kind = "video" if ext in VIDEO else "image" if ext in IMAGE else "audio" if ext in AUDIO else ""
            if kind in ("video", "audio") and VOICE.search(nfc(f)):
                kind = "voice"
            if kind:
                out[kind].append(nfc((Path(base) / f).relative_to(root).as_posix()))
    return out


def locate(name: str, size: int, seconds: float = 4.0) -> str:
    """浏览器拖进来的文件不带路径，按“文件名＋大小”找回原文件；找不到返回空字符串。"""
    name, size = nfc(name), int(size)
    if not name or "/" in name or size <= 0:
        return ""

    def same(p: str) -> bool:
        try:
            return nfc(os.path.basename(p)) == name and "/.Trash/" not in p and os.path.isfile(p) and os.path.getsize(p) == size
        except OSError:
            return False

    if sysutil.MAC:
        try:
            r = subprocess.run(["mdfind", "-0", f"kMDItemFSSize == {size}"], capture_output=True, timeout=seconds)
            hit = [p for p in r.stdout.decode("utf-8", "replace").split("\0") if p and same(p)]
            if hit:
                return min(hit, key=lambda p: ("/工程/" in nfc(p), len(p)))
        except (OSError, subprocess.TimeoutExpired):
            pass
    end = time.monotonic() + seconds
    for top in ("Desktop", "Downloads", "Music", "Movies", "Documents"):
        for base, dirs, files in os.walk(Path.home() / top):
            if time.monotonic() > end:
                return ""
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in SKIP]
            for f in files:
                if nfc(f) == name and same(os.path.join(base, f)):
                    return os.path.join(base, f)
    return ""


def describe(path: str) -> dict:
    p = Path(path)
    if not p.is_absolute() or not p.is_file():
        raise ValueError(f"找不到文件：{p.name}")
    if p.suffix.lower() not in AUDIO:
        raise ValueError(f"不是音频文件：{p.name}")
    return {"name": nfc(p.stem), "path": str(p.resolve()), "size": p.stat().st_size}


# ───────── 登记表：files 只增不删（撤销、旧声音还要用），order 是现在的使用顺序 ─────────

def _reg_file(eng: Path) -> Path:
    return eng / ".local" / "bgm.json"


def registry(eng: Path) -> dict:
    try:
        d = json.loads(_reg_file(eng).read_text(encoding="utf-8"))
        files = {k: v for k, v in d["files"].items() if re.fullmatch(r"b[0-9a-f]{6}", k) and isinstance(v.get("path"), str)}
        return {"files": files, "order": [i for i in d["order"] if i in files]}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return {"files": {}, "order": []}


def _write(eng: Path, reg: dict) -> None:
    f = _reg_file(eng)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".bgm.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False, indent=1), encoding="utf-8")
    sysutil.atomic_replace(tmp, f)


def bgm_list(eng: Path) -> list[dict]:
    reg = registry(eng)
    return [{"id": i, "name": reg["files"][i]["name"], "missing": not os.path.isfile(reg["files"][i]["path"])} for i in reg["order"]]


def bgm_add(eng: Path, paths: list[str], at: int | None = None) -> list[dict]:
    reg = registry(eng)
    ids = []
    for info in [describe(p) for p in paths]:
        i = next((k for k, v in reg["files"].items() if v["path"] == info["path"]), None) or "b" + secrets.token_hex(3)
        reg["files"][i] = info
        if i not in ids:
            ids.append(i)
    rest = [i for i in reg["order"] if i not in ids]
    at = len(rest) if at is None else max(0, min(int(at), len(rest)))
    reg["order"] = rest[:at] + ids + rest[at:]
    _write(eng, reg)
    return bgm_list(eng)


def bgm_order(eng: Path, order: list[str]) -> list[dict]:
    reg = registry(eng)
    if not isinstance(order, list) or len(set(order)) != len(order) or any(i not in reg["files"] for i in order):
        raise ValueError("配乐列表不对，刷新后再试")
    reg["order"] = order
    _write(eng, reg)
    return bgm_list(eng)


def bgm_path(eng: Path, i: str) -> Path:
    """取登记过的原文件；被移动或挪了文件夹就按名字和大小再找一次。"""
    reg = registry(eng)
    f = reg["files"].get(i)
    if not f:
        raise ValueError(f"没有登记过这首配乐：{i}")
    if not os.path.isfile(f["path"]):
        new = locate(os.path.basename(f["path"]), f["size"])
        if not new:
            raise ValueError(f"找不到配乐原文件：{f['name']}，请在 BGM 里重新选一次")
        f["path"] = new
        _write(eng, reg)
    return Path(f["path"])
