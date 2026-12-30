"""文档：每篇一个 .md 文件，第一行是标题。支持文件夹、置顶、导入。"""
import difflib, json, os, re, secrets, subprocess, sys, threading, time
from datetime import datetime, timezone
from pathlib import Path

import osapi

WIN = sys.platform == "win32"

ROOT = Path(__file__).resolve().parent / "docs"
IMAGES = ROOT / "images"
META = ROOT / "folders.json"
PIC = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}\.(png|jpg|jpeg|gif|webp)")
REF = re.compile(r"!\[[^\]\n]*\]\(images/([\w-]+\.\w+)\)")
ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{4}")
MENTION = re.compile(r"[/\\]docs[/\\](\d{8}-\d{6}-[0-9a-f]{4})\.md")
FID = re.compile(r"f_[0-9a-f]{8}")
_seen = {}
_meta_cache = {"stamp": None, "data": {"folders": [], "map": {}, "pins": {}, "order": []}}
_lock = threading.Lock()


def _meta_stamp():
    try:
        st = META.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def _clean_meta(raw):
    if not isinstance(raw, dict):
        return {"folders": [], "map": {}, "pins": {}, "order": []}
    f_raw = raw.get("folders") if isinstance(raw.get("folders"), list) else []
    folders_out, seen_ids = [], set()
    for x in f_raw:
        if not isinstance(x, dict):
            continue
        fid = x.get("id")
        name = str(x.get("name") or "").strip()[:80]
        if not isinstance(fid, str) or not FID.fullmatch(fid) or fid in seen_ids or not name:
            continue
        seen_ids.add(fid)
        parent = x.get("parent") if isinstance(x.get("parent"), str) and FID.fullmatch(x.get("parent")) else ""
        folders_out.append({"id": fid, "name": name, "parent": parent, "ts": str(x.get("ts") or "")})
    for f in folders_out:
        if f["parent"] and (f["parent"] not in seen_ids or f["parent"] == f["id"]):
            f["parent"] = ""
    fmap = {}
    if isinstance(raw.get("map"), dict):
        for sid, fid in raw["map"].items():
            if isinstance(sid, str) and ID.fullmatch(sid) and isinstance(fid, str) and fid in seen_ids:
                fmap[sid] = fid
    pins = {}
    if isinstance(raw.get("pins"), dict):
        for sid, ts in raw["pins"].items():
            if isinstance(sid, str) and ID.fullmatch(sid) and isinstance(ts, (int, float)) and ts > 0:
                pins[sid] = float(ts)
    order, seen_ord = [], set()
    if isinstance(raw.get("order"), list):
        for sid in raw["order"]:
            if isinstance(sid, str) and ID.fullmatch(sid) and sid not in seen_ord:
                seen_ord.add(sid)
                order.append(sid)
    return {"folders": folders_out, "map": fmap, "pins": pins, "order": order}


def _load_meta():
    stamp = _meta_stamp()
    if _meta_cache["stamp"] == stamp and _meta_cache["data"] is not None:
        d = _meta_cache["data"]
        return {"folders": [dict(x) for x in d["folders"]], "map": dict(d["map"]), "pins": dict(d["pins"]), "order": list(d.get("order") or ())}
    data = {"folders": [], "map": {}, "pins": {}, "order": []}
    if stamp is not None:
        try:
            data = _clean_meta(json.loads(META.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    _meta_cache["stamp"] = stamp
    _meta_cache["data"] = data
    return {"folders": [dict(x) for x in data["folders"]], "map": dict(data["map"]), "pins": dict(data["pins"]), "order": list(data.get("order") or ())}


def _save_meta(data):
    ROOT.mkdir(mode=0o700, exist_ok=True)
    clean = _clean_meta(data)
    write(META, json.dumps(clean, ensure_ascii=False))
    _meta_cache["stamp"] = _meta_stamp()
    _meta_cache["data"] = clean


def folders():
    with _lock:
        return _load_meta()["folders"]


class Missing(Exception):
    pass


# 导入的本机文档不复制，记住原文件位置：{文档编号: 绝对路径}
IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")


def links():
    try:
        d = json.loads((ROOT / "links.json").read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            return {}
        return {k: v for k, v in d.items() if ID.fullmatch(k) and isinstance(v, str)}
    except (OSError, ValueError):
        return {}


def _save_links(d):
    ROOT.mkdir(mode=0o700, exist_ok=True)
    write(ROOT / "links.json", json.dumps(d, ensure_ascii=False, indent=1))


def file(sid):
    if not isinstance(sid, str) or not ID.fullmatch(sid):
        raise Missing("文档编号无效")
    out = links().get(sid)
    if out and Path(out).resolve() != Path(out):
        raise Missing("原文件路径已改变，请重新关联")
    return Path(out) if out else ROOT / (sid + ".md")


def link(path):
    """把本机的 .md/.txt 加进文档列表，之后读写都直接用原文件。已经加过的返回原来的编号。"""
    if not isinstance(path, str) or not path.strip():
        raise Missing("请选择文件")
    p = Path(os.path.expanduser(path)).resolve()
    if p.parent == ROOT.resolve() and ID.fullmatch(p.stem) and p.suffix == ".md" and p.is_file():
        return p.stem
    if p.suffix.lower() not in (".md", ".markdown", ".txt") or not p.is_file():
        raise Missing(f"只能导入 Markdown 或文本文件：{p.name}")
    try:
        if "\x00" in p.read_text(encoding="utf-8"):
            raise Missing("请选择文本文件")
    except (OSError, UnicodeError):
        raise Missing("请确认原文件可以读取且使用 UTF-8 编码")
    with _lock:
        d = links()
        for k, v in d.items():
            if v == str(p):
                return k
        while True:
            sid = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
            if sid not in d and not (ROOT / (sid + ".md")).exists():
                break
        d[sid] = str(p)
        _save_links(d)
        return sid


def pick():
    """弹出系统的选文件窗口，返回选中的路径。"""
    script = 'set l to choose file with prompt "选择要导入的文档" with multiple selections allowed\nset out to ""\nrepeat with f in l\nset out to out & POSIX path of f & linefeed\nend repeat\nreturn out'
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [x for x in r.stdout.split("\n") if x.strip()]


def rel_image(sid, rel):
    """外部文档里用相对路径写的图片，比如 assets/xx.png，只认文档所在文件夹里面的。"""
    if sid not in links():
        raise Missing("未关联本机文档")
    q = image_path(file(sid), rel)
    try:
        return "image/" + q.suffix[1:].lower().replace("jpg", "jpeg"), q.read_bytes()
    except OSError:
        raise Missing("图片不在了")


def image_path(doc, rel):
    base = doc.parent.resolve()
    rel = unquote_path(rel)
    if not rel or "\x00" in rel or Path(rel).is_absolute() or ".." in Path(rel).parts:
        raise Missing("图片路径无效")
    q = (base / rel).resolve()
    if q.suffix.lower() not in IMG_EXT or base not in q.parents or not q.is_file():
        raise Missing("图片路径无效")
    return q


def unquote_path(x):
    from urllib.parse import unquote
    return unquote(x) if isinstance(x, str) else ""


def summary(p, sid=None):
    st = p.stat()
    if _seen.get((p, sid), (0,))[0] != st.st_mtime_ns:
        text = p.read_text(encoding="utf-8", errors="replace")
        text = re.sub(r"!\[[^\]\n]*\]\([^)\n]*\)", "", text)
        text = re.sub(r"</?(?:span|u)\b[^>]*>", "", text)
        lines = [re.sub(r"^\s*(#+|[-*+>]|\d+\.)\s+(\[[ xX]\]\s+)?|\*\*|~~|`", "", x).strip() for x in text.split("\n")]
        lines = [x for x in lines if x]
        _seen[p, sid] = (st.st_mtime_ns, {"id": sid or p.stem, "linked": bool(sid), "title": lines[0][:80] if lines else "无标题", "intro": " ".join(lines[1:4])[:160],
                                          "ts": datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "size": st.st_size}, text.lower())
    return _seen[p, sid]


def note(s, text):
    """对话摘要里记下你的话提到过哪几篇文档：拖进对话的文档，发出去时会带上它的路径。"""
    for sid in MENTION.findall(text or ""):
        if sid not in s.setdefault("docs", []):
            s["docs"].append(sid)


def backfill(s):
    """升级前的缓存没单独记，从留着的原话里补，不用全部重扫。"""
    if "docs" not in s:
        s["docs"] = []
        note(s, s.get("search"))


def used(found):
    """[(对话编号, 摘要)] -> {文档编号: [对话编号]}。"""
    out = {}
    linked = links()
    for sid, s in found:
        for doc_id, path in linked.items():
            if path.lower() in (s.get("search") or "").lower():
                out.setdefault(doc_id, []).append(sid)
        for d in s.get("docs") or ():
            out.setdefault(d, []).append(sid)
    return out


def listing(query, usage=None):
    words, out = query.lower().split(), []
    with _lock:
        meta = _load_meta()
    fmap, pins = meta["map"], meta["pins"]
    ord_map = {sid: idx for idx, sid in enumerate(meta.get("order") or ())}
    for p in ROOT.glob("*.md"):
        if ID.fullmatch(p.stem):
            try:
                _, d, text = summary(p)
            except OSError:
                continue
            pin_ts = pins.get(p.stem, 0)
            out.append(dict(d, hit=all(w in text for w in words), folder=fmap.get(p.stem, ""), pin=pin_ts, used=(usage or {}).get(p.stem, [])))
    for sid, path in links().items():
        try:
            _, d, text = summary(file(sid), sid)
        except (Missing, OSError):
            d, text = {"id": sid, "linked": True, "title": Path(path).name + "（原文件不可用）", "intro": "", "ts": "", "size": 0}, ""
        out.append(dict(d, hit=all(w in text for w in words), folder=fmap.get(sid, ""),
                        pin=pins.get(sid, 0), used=(usage or {}).get(sid, [])))
    out.sort(key=lambda d: (d["pin"], d["ts"]), reverse=True)
    if ord_map:
        out.sort(key=lambda d: (0 if d["pin"] else 1, ord_map.get(d["id"], 10**9)))
    else:
        out.sort(key=lambda d: 0 if d["pin"] else 1)
    return out


def read(sid):
    p = file(sid)
    try:
        base = p.stat().st_mtime_ns
        return {"id": sid, "text": p.read_text(encoding="utf-8"), "base": str(base), "path": str(p), "linked": sid in links()}
    except UnicodeError:
        raise Missing("文档需要使用 UTF-8 编码")
    except OSError:
        raise Missing("找不到这篇文档，可能已被删除")


def write(p, text, expected=None):
    tmp = p.with_name(f".{p.stem}-{secrets.token_hex(6)}.tmp")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
        if expected is not None and (p.is_symlink() or p.stat().st_mtime_ns != expected):
            raise Missing("原文件正在更新，请重试")
        if WIN:
            osapi.replace_retry(tmp, p)
        else:
            if p.parent != ROOT and p.is_file():
                tmp.chmod(p.stat().st_mode & 0o777)
            tmp.replace(p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


class EditConflict(Exception):
    pass


def _merge_text(base_text, disk_text, user_text, strict=False):
    """三方按行合并：保留 AI/外部对其他行的修改（如勾选 [x]），同时保留用户当前编辑；同一行冲突以用户为准。"""
    b = (base_text or "").replace("\r\n", "\n").replace("\r", "\n")
    d = (disk_text or "").replace("\r\n", "\n").replace("\r", "\n")
    u = (user_text or "").replace("\r\n", "\n").replace("\r", "\n")
    if d == b or d == u:
        return u
    if u == b:
        return d
    bl = b.split("\n")
    dl = d.split("\n")
    ul = u.split("\n")

    def hunks(src, dst):
        sm = difflib.SequenceMatcher(None, src, dst, autojunk=False)
        return [(i1, i2, dst[j1:j2]) for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"]

    dh = hunks(bl, dl)
    uh = hunks(bl, ul)

    def apply_cluster(ops, start, end):
        out = []
        cur = start
        for i1, i2, rep in ops:
            if i1 > cur:
                out.extend(bl[cur:i1])
            out.extend(rep)
            cur = i2
        if cur < end:
            out.extend(bl[cur:end])
        return out

    out = []
    pos = 0
    di = ui = 0
    nd, nu = len(dh), len(uh)
    n_base = len(bl)

    while di < nd or ui < nu:
        next_d = dh[di][0] if di < nd else n_base + 1
        next_u = uh[ui][0] if ui < nu else n_base + 1
        nxt = min(next_d, next_u)
        if nxt > pos:
            out.extend(bl[pos:nxt])
            pos = nxt

        # 纯插入（零长度区间）在同一位置
        d_ins = di < nd and dh[di][0] == pos and dh[di][1] == pos
        u_ins = ui < nu and uh[ui][0] == pos and uh[ui][1] == pos
        if d_ins and u_ins:
            d_rep, u_rep = dh[di][2], uh[ui][2]
            if d_rep == u_rep:
                out.extend(u_rep)
            else:
                out.extend(d_rep)
                out.extend(u_rep)
            di += 1
            ui += 1
            continue
        if d_ins and not (ui < nu and uh[ui][0] == pos):
            out.extend(dh[di][2])
            di += 1
            continue
        if u_ins and not (di < nd and dh[di][0] == pos):
            out.extend(uh[ui][2])
            ui += 1
            continue

        # 单侧非重叠块
        if di < nd and dh[di][0] == pos and (ui >= nu or dh[di][1] <= uh[ui][0] and not (uh[ui][0] == pos)):
            out.extend(dh[di][2])
            pos = dh[di][1]
            di += 1
            continue
        if ui < nu and uh[ui][0] == pos and (di >= nd or uh[ui][1] <= dh[di][0] and not (dh[di][0] == pos)):
            out.extend(uh[ui][2])
            pos = uh[ui][1]
            ui += 1
            continue

        # 重叠区间：聚合成一个冲突簇，两边改得一样就取一致结果，否则以用户当前编辑为准
        c_start = pos
        c_end = max(dh[di][1] if di < nd and dh[di][0] == pos else pos,
                    uh[ui][1] if ui < nu and uh[ui][0] == pos else pos)
        d_cl, u_cl = [], []
        while True:
            grew = False
            while di < nd and (dh[di][0] < c_end or (dh[di][0] == c_start and dh[di][1] == c_start)):
                d_cl.append(dh[di])
                if dh[di][1] > c_end:
                    c_end = dh[di][1]
                    grew = True
                di += 1
            while ui < nu and (uh[ui][0] < c_end or (uh[ui][0] == c_start and uh[ui][1] == c_start)):
                u_cl.append(uh[ui])
                if uh[ui][1] > c_end:
                    c_end = uh[ui][1]
                    grew = True
                ui += 1
            if not grew:
                break
        u_seg = apply_cluster(u_cl, c_start, c_end)
        if strict and u_seg != apply_cluster(d_cl, c_start, c_end):
            raise EditConflict
        out.extend(u_seg)
        pos = c_end

    if pos < n_base:
        out.extend(bl[pos:])
    return "\n".join(out)


def save(sid, text, base, folder="", base_text=None):
    """base 是打开时的版本。文档在盘上被 AI/外部改过时优先三方合并写回原文档，保留自动执行与关联记录；仅当原文件被删时才另存。"""
    if not isinstance(text, str):
        raise Missing("请求无效")
    ROOT.mkdir(mode=0o700, exist_ok=True)
    with _lock:
        conflict = False
        moved = False
        merged = False
        old_ns = 0
        was_new = not sid
        final_text = text
        if sid:
            p = file(sid)
            if p.exists():
                old_ns = p.stat().st_mtime_ns
                now = str(old_ns)
            else:
                now = ""
            if now != base:
                if now:
                    disk_text = read(sid)["text"]
                    if disk_text == text:
                        return dict(read(sid), moved=False, merged=False)
                    if isinstance(base_text, str):
                        try:
                            final_text = _merge_text(base_text, disk_text, text, strict=sid in links())
                        except EditConflict:
                            conflict = True
                            sid, moved, old_ns = None, True, 0
                        merged = final_text != text
                    else:
                        sid, moved, old_ns = None, True, 0
                else:
                    sid, moved, old_ns = None, True, 0
        if not sid:
            while True:
                cand = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
                if cand not in links() and not file(cand).exists():
                    sid = cand
                    break
        target = file(sid)
        if sid in links():
            if target.is_symlink() or not target.is_file():
                raise Missing("原文件已移动或变更，请重新关联")
            raw = target.read_bytes()
            if target.stat().st_mtime_ns != old_ns:
                raise Missing("原文件正在更新，请重试")
            # 每篇保留上一次网页保存之前的原始字节，避免自动保存产生无限份备份。
            backup = ROOT / "backups" / (sid + ".bak")
            backup.parent.mkdir(mode=0o700, exist_ok=True)
            write(backup, raw)
            encoded = final_text.replace("\r\n", "\n")
            if b"\r\n" in raw:
                encoded = encoded.replace("\n", "\r\n")
            write(target, encoded.encode("utf-8"), expected=old_ns)
        else:
            write(target, final_text)
        if old_ns and target.stat().st_mtime_ns == old_ns:
            os.utime(target, ns=(old_ns + 1, old_ns + 1))
        if was_new:
            meta = _load_meta()
            meta_dirty = False
            if isinstance(folder, str) and folder and any(f["id"] == folder for f in meta["folders"]):
                meta["map"][sid] = folder
                meta_dirty = True
            if meta.get("order"):
                meta["order"] = [sid] + [x for x in meta["order"] if x != sid]
                meta_dirty = True
            if meta_dirty:
                _save_meta(meta)
        d = read(sid)
        return {"id": sid, "base": d["base"], "path": d["path"], "moved": moved, "conflict": conflict, "linked": d["linked"], "merged": merged, "text": d["text"]}


def new_image(name, sid=None):
    """返回 (存放位置, 写进文档的相对路径)。导入的本机文档，图片放在它旁边的 assets 文件夹，别的编辑器也能看到。"""
    ext = os.path.splitext(name)[1].lower()
    if sid and sid in links():
        if ext not in IMG_EXT:
            raise Missing("文档里只能插 PNG、JPG、GIF、WebP 图片")
        doc = file(sid)
        d = doc.parent / "assets"
        if d.resolve().parent != doc.parent.resolve() or d.is_symlink():
            raise Missing("图片文件夹路径无效")
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"ccdesk-{time.strftime('%Y%m%d%H%M%S')}{secrets.token_hex(2)}{ext}"
        return p, "assets/" + p.name
    p = IMAGES / (time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3) + ext)
    if not PIC.fullmatch(p.name):
        raise Missing("文档里只能插 PNG、JPG、GIF、WebP 图片")
    IMAGES.mkdir(mode=0o700, parents=True, exist_ok=True)
    return p, "images/" + p.name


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
        d = links()
        if sid in d:# 导入的本机文档只从列表里拿掉，原文件不动
            meta = _load_meta()
            meta["map"].pop(sid, None)
            meta["pins"].pop(sid, None)
            meta["order"] = [x for x in meta.get("order", []) if x != sid]
            _save_meta(meta)
            del d[sid]
            _save_links(d)
            return "已从文档列表移除，原文件还在"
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
        meta = _load_meta()
        old_ord = meta.get("order") or []
        new_ord = [x for x in old_ord if x != sid]
        changed = bool(meta["map"].pop(sid, None) or meta["pins"].pop(sid, None) or len(new_ord) != len(old_ord))
        if changed:
            meta["order"] = new_ord
            _save_meta(meta)
        return "已移到电脑的系统废纸篓"


def pin(sid, on):
    with _lock:
        p = file(sid)
        if not p.exists():
            raise Missing("找不到这篇文档，可能已被删除")
        meta = _load_meta()
        if on:
            meta["pins"][sid] = time.time()
        else:
            meta["pins"].pop(sid, None)
        _save_meta(meta)
        return "已置顶" if on else "已取消置顶"


def _folder_depth(fmap_by_id, fid):
    d, cur, seen = 0, fid, set()
    while cur and cur in fmap_by_id and cur not in seen:
        seen.add(cur)
        d += 1
        cur = fmap_by_id[cur].get("parent") or ""
    return d


def folder_create(name, parent=""):
    name = (name or "").strip()[:80]
    if not name:
        raise Missing("请输入文件夹名称")
    parent = (parent or "").strip()
    with _lock:
        meta = _load_meta()
        by_id = {f["id"]: f for f in meta["folders"]}
        if parent and parent not in by_id:
            raise Missing("找不到上级文件夹")
        if parent and _folder_depth(by_id, parent) >= 5:
            raise Missing("文件夹层级太深了")
        while True:
            fid = "f_" + secrets.token_hex(4)
            if fid not in by_id:
                break
        item = {"id": fid, "name": name, "parent": parent, "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        meta["folders"].append(item)
        _save_meta(meta)
        return item


def folder_rename(fid, name):
    name = (name or "").strip()[:80]
    if not name:
        raise Missing("请输入文件夹名称")
    with _lock:
        meta = _load_meta()
        hit = next((f for f in meta["folders"] if f["id"] == fid), None)
        if not hit:
            raise Missing("找不到这个文件夹")
        hit["name"] = name
        _save_meta(meta)
        return "已重命名"


def folder_delete(fid):
    with _lock:
        meta = _load_meta()
        hit = next((f for f in meta["folders"] if f["id"] == fid), None)
        if not hit:
            raise Missing("找不到这个文件夹")
        up = hit.get("parent") or ""
        meta["folders"] = [f for f in meta["folders"] if f["id"] != fid]
        for f in meta["folders"]:
            if f.get("parent") == fid:
                f["parent"] = up
        for sid, cur in list(meta["map"].items()):
            if cur == fid:
                if up:
                    meta["map"][sid] = up
                else:
                    meta["map"].pop(sid, None)
        _save_meta(meta)
        return "已删除文件夹，里面的文档已移到上一级"


def move_doc(sid, folder_id=""):
    folder_id = (folder_id or "").strip()
    with _lock:
        if not file(sid).exists():
            raise Missing("找不到这篇文档")
        meta = _load_meta()
        if folder_id and not any(f["id"] == folder_id for f in meta["folders"]):
            raise Missing("找不到目标文件夹")
        if folder_id:
            meta["map"][sid] = folder_id
        else:
            meta["map"].pop(sid, None)
        _save_meta(meta)
        return "已移动"


def move_folder(fid, parent_id=""):
    parent_id = (parent_id or "").strip()
    with _lock:
        meta = _load_meta()
        by_id = {f["id"]: f for f in meta["folders"]}
        hit = by_id.get(fid)
        if not hit:
            raise Missing("找不到这个文件夹")
        if parent_id:
            if parent_id == fid or parent_id not in by_id:
                raise Missing("目标文件夹无效")
            cur = parent_id
            while cur:
                if cur == fid:
                    raise Missing("不能把文件夹移到自己的子文件夹里")
                cur = (by_id.get(cur) or {}).get("parent") or ""
            if _folder_depth(by_id, parent_id) >= 5:
                raise Missing("文件夹层级太深了")
        hit["parent"] = parent_id
        _save_meta(meta)
        return "已移动"


def reorder_docs(ids, folder=None):
    if not isinstance(ids, list) or not ids:
        raise Missing("排序列表无效")
    clean, seen = [], set()
    for sid in ids:
        if isinstance(sid, str) and ID.fullmatch(sid) and sid not in seen and file(sid).exists():
            seen.add(sid)
            clean.append(sid)
    if not clean:
        raise Missing("没有可排序的文档")
    with _lock:
        meta = _load_meta()
        if folder is not None:
            folder_id = str(folder or "").strip()
            if folder_id and not any(f["id"] == folder_id for f in meta["folders"]):
                raise Missing("找不到目标文件夹")
            for sid in clean:
                if folder_id:
                    meta["map"][sid] = folder_id
                else:
                    meta["map"].pop(sid, None)
        existing = [x for x in (meta.get("order") or ()) if file(x).exists()]
        first_pos = min((existing.index(sid) for sid in clean if sid in existing), default=len(existing))
        rest = [x for x in existing if x not in seen]
        pos = min(first_pos, len(rest))
        meta["order"] = rest[:pos] + clean + rest[pos:]
        _save_meta(meta)
        return "已更新排序"


def reorder_folders(ids, parent=None):
    if not isinstance(ids, list) or not ids:
        raise Missing("排序列表无效")
    with _lock:
        meta = _load_meta()
        by_id = {f["id"]: f for f in meta["folders"]}
        clean, seen = [], set()
        for fid in ids:
            if isinstance(fid, str) and fid in by_id and fid not in seen:
                seen.add(fid)
                clean.append(fid)
        if not clean:
            raise Missing("没有可排序的文件夹")
        if parent is not None:
            parent_id = str(parent or "").strip()
            if parent_id:
                if parent_id not in by_id:
                    raise Missing("目标文件夹无效")
                for fid in clean:
                    if parent_id == fid:
                        raise Missing("不能把文件夹移到自己里面")
                    cur = parent_id
                    while cur:
                        if cur == fid:
                            raise Missing("不能把文件夹移到自己的子文件夹里")
                        cur = (by_id.get(cur) or {}).get("parent") or ""
                if _folder_depth(by_id, parent_id) >= 5:
                    raise Missing("文件夹层级太深了")
            for fid in clean:
                by_id[fid]["parent"] = parent_id
        order_ids = [f["id"] for f in meta["folders"]]
        first_pos = min((order_ids.index(fid) for fid in clean), default=len(order_ids))
        rest = [f for f in meta["folders"] if f["id"] not in seen]
        pos = min(first_pos, len(rest))
        meta["folders"] = rest[:pos] + [by_id[fid] for fid in clean] + rest[pos:]
        _save_meta(meta)
        return "已更新排序"


def import_docs(items, folder=""):
    if not isinstance(items, list) or not items:
        raise Missing("没有可导入的文件")
    if len(items) > 50:
        raise Missing("一次最多导入 50 个文档")
    folder = (folder or "").strip()
    ids = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        text = it.get("text")
        if not isinstance(text, str):
            continue
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if not text.strip():
            stem = os.path.splitext(os.path.basename(name))[0].strip() or "无标题"
            text = stem + "\n"
        res = save(None, text, "", folder=folder)
        ids.append(res["id"])
    if not ids:
        raise Missing("没有可导入的文档内容")
    return {"ids": ids, "message": f"已导入 {len(ids)} 篇文档"}
