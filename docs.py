"""文档：每篇一个 .md 文件，第一行是标题。"""
import os, re, secrets, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path

import osapi

WIN = sys.platform == "win32"

ROOT = Path(__file__).resolve().parent / "docs"
IMAGES = ROOT / "images"
PIC = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}\.(png|jpg|jpeg|gif|webp)")
REF = re.compile(r"!\[[^\]\n]*\]\(images/([\w-]+\.\w+)\)")
ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
_seen = {}
_lock = threading.Lock()


class Missing(Exception):
    pass


def file(sid):
    if not isinstance(sid, str) or not ID.fullmatch(sid):
        raise Missing("文档编号无效")
    return ROOT / (sid + ".md")


def summary(p):
    st = p.stat()
    if _seen.get(p.name, (0,))[0] != st.st_mtime_ns:
        text = p.read_text(encoding="utf-8", errors="replace")
        text = REF.sub("", text)
        lines = [re.sub(r"^\s*(#+|[-*+>]|\d+\.)\s+(\[[ xX]\]\s+)?|\*\*|`", "", x).strip() for x in text.split("\n")]
        lines = [x for x in lines if x]
        _seen[p.name] = (st.st_mtime_ns, {"id": p.stem, "title": lines[0][:80] if lines else "无标题", "intro": " ".join(lines[1:4])[:160],
                                          "ts": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "size": st.st_size}, text.lower())
    return _seen[p.name]


def listing(query):
    words, out = query.lower().split(), []
    for p in ROOT.glob("*.md"):
        if ID.fullmatch(p.stem):
            try:
                _, d, text = summary(p)
            except OSError:
                continue
            out.append(dict(d, hit=all(w in text for w in words)))
    return sorted(out, key=lambda d: d["ts"], reverse=True)


def read(sid):
    p = file(sid)
    try:
        base = p.stat().st_mtime_ns
        return {"id": sid, "text": p.read_text(encoding="utf-8", errors="replace"), "base": str(base), "path": str(p)}
    except OSError:
        raise Missing("找不到这篇文档，可能已被删除")


def write(p, text):
    tmp = p.with_name(f".{p.stem}-{secrets.token_hex(6)}.tmp")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
        if WIN:
            osapi.replace_retry(tmp, p)
        else:
            tmp.replace(p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def save(sid, text, base):
    """base 是打开时的版本。中途被别处改过或删掉时，不覆盖，把你写的另存一篇。"""
    if not isinstance(text, str):
        raise Missing("请求无效")
    ROOT.mkdir(mode=0o700, exist_ok=True)
    with _lock:
        moved = False
        old_ns = 0
        if sid:
            p = file(sid)
            if p.exists():
                old_ns = p.stat().st_mtime_ns
                now = str(old_ns)
            else:
                now = ""
            if now != base:
                if now and p.read_text(encoding="utf-8", errors="replace") == text:
                    return dict(read(sid), moved=False)
                sid, moved, old_ns = None, True, 0
        if not sid:
            while True:
                cand = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
                if not file(cand).exists():
                    sid = cand
                    break
        target = file(sid)
        write(target, text)
        if old_ns and target.stat().st_mtime_ns == old_ns:
            os.utime(target, ns=(old_ns + 1, old_ns + 1))
        d = read(sid)
        return {"id": sid, "base": d["base"], "path": d["path"], "moved": moved}


def new_image(name):
    ext = os.path.splitext(name)[1].lower()
    p = IMAGES / (time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3) + ext)
    if not PIC.fullmatch(p.name):
        raise Missing("文档里只能插 PNG、JPG、GIF、WebP 图片")
    IMAGES.mkdir(mode=0o700, parents=True, exist_ok=True)
    return p


def image(name):
    if not isinstance(name, str) or not PIC.fullmatch(name):
        raise Missing("图片编号无效")
    try:
        return "image/" + name.rsplit(".", 1)[1].replace("jpg", "jpeg"), (IMAGES / name).read_bytes()
    except OSError:
        raise Missing("图片不在了")


def lonely(sid):
    """只有这篇文档用到的图片，删文档时一起移走。"""
    used = lambda p: set(REF.findall(p.read_text(encoding="utf-8", errors="replace")))
    mine = used(file(sid))
    for p in ROOT.glob("*.md") if mine else ():
        if p.stem != sid:
            mine -= used(p)
    return [IMAGES / x for x in mine if PIC.fullmatch(x) and (IMAGES / x).is_file()]


def delete(sid):
    with _lock:
        p = file(sid)
        if not p.exists():
            raise Missing("找不到这篇文档，可能已被删除")
        if WIN:
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", summary(p)[1]["title"]).strip(". ")[:60] or "无标题"
            if osapi.win_valid_name(name):
                name = "文档"
            q = p.with_name(f"{name} {sid}.md")
            pics = lonely(sid)
            if not osapi.win_plain(p, fixed=True):
                raise Missing("文档路径无效")
            p.rename(q)
            try:
                osapi.trash([str(q), *map(str, pics)])
            except OSError as e:
                if q.exists():
                    q.rename(p)
                raise Missing(f"回收未完成：{e}")
            return "已移到电脑的回收站"
        # 换成标题当文件名，在系统废纸篓里才认得出来
        name = re.sub(r"[/:\x00-\x1f]", "_", summary(p)[1]["title"]).strip(". ")[:60] or "无标题"
        q = p.with_name(f"{name} {sid}.md")
        pics = lonely(sid)
        p.rename(q)
        try:
            ok = subprocess.run(["/usr/bin/trash", str(q), *map(str, pics)], capture_output=True, timeout=30).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if not ok and q.exists():
            q.rename(p)
            raise Missing("没删掉，请重试")
        return "已移到电脑的系统废纸篓"
