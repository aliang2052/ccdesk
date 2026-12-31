"""电脑和手机之间同步的偏好设置。仅用标准库。"""
import json, os, re, sys, tempfile, threading
from pathlib import Path

import osapi

WIN = sys.platform == "win32"

HERE = Path(__file__).resolve().parent
FILE = HERE / "prefs.json"

KEYS = ("hideKinds", "pinOrder", "pinColor", "newDir", "auto", "full", "skip", "hidden", "dirMarks", "diskPopMode")
BOOL_KEYS = frozenset(("auto", "full", "skip", "hidden"))
DIR_COLORS = frozenset(("red", "orange", "yellow", "green", "blue", "purple", "gray"))
MAX_BYTES = 64 * 1024
ID_RE = re.compile(r"\A[a-z0-9][a-z0-9_-]{0,30}\Z")

_lock = threading.RLock()


class Problem(Exception):
    pass


def _validate(key, val):
    if not isinstance(key, str) or key not in KEYS:
        raise Problem("不支持的设置项")
    if val is None:
        return None
    if not isinstance(val, str):
        raise Problem("设置值格式不对")
    if len(val.encode("utf-8")) > MAX_BYTES:
        raise Problem("设置值过大")
    if key in BOOL_KEYS:
        if val not in ("0", "1"):
            raise Problem("设置值格式不对")
        return val
    if key == "hideKinds":
        if val == "":
            return ""
        parts = val.split(",")
        if not all(ID_RE.fullmatch(p) for p in parts):
            raise Problem("隐藏的 Agent 列表格式不对")
        return val
    if key == "pinOrder":
        try:
            arr = json.loads(val)
        except ValueError:
            raise Problem("置顶顺序格式不对")
        if not isinstance(arr, list) or not all(isinstance(x, str) and x for x in arr):
            raise Problem("置顶顺序格式不对")
        return val
    if key == "pinColor":
        try:
            obj = json.loads(val)
        except ValueError:
            raise Problem("置顶颜色格式不对")
        if not isinstance(obj, dict):
            raise Problem("置顶颜色格式不对")
        for pk, pv in obj.items():
            if not isinstance(pk, str) or isinstance(pv, bool) or not isinstance(pv, int) or not (0 <= pv < 8):
                raise Problem("置顶颜色格式不对")
        return val
    if key == "newDir":
        if val == "":
            return ""
        if "\0" in val or "\r" in val or "\n" in val:
            raise Problem("默认目录路径无效")
        if WIN:
            if not (val == "~" or (val.startswith(("~/", "~\\")) and bool(osapi.win_expand(val, "C:\\Users\\u"))) or osapi.win_isabs(val)):
                raise Problem("默认目录路径无效")
            return val
        if not (val == "~" or val.startswith("~/") or os.path.isabs(val)):
            raise Problem("默认目录路径无效")
        return val
    if key == "diskPopMode":
        if val not in ("side", "center"):
            raise Problem("目录弹窗模式格式不对")
        return val
    if key == "dirMarks":
        try:
            obj = json.loads(val)
        except ValueError:
            raise Problem("文件夹标记格式不对")
        if not isinstance(obj, dict):
            raise Problem("文件夹标记格式不对")
        cleaned = {}
        for pk, pv in obj.items():
            if not isinstance(pk, str) or not pk or "\0" in pk or not isinstance(pv, dict):
                raise Problem("文件夹标记格式不对")
            item = {}
            c = pv.get("color")
            if c is not None and c != "":
                if not isinstance(c, str) or c not in DIR_COLORS:
                    raise Problem("文件夹颜色标记格式不对")
                item["color"] = c
            if pv.get("pin") is True:
                item["pin"] = True
            elif "pin" in pv and not isinstance(pv.get("pin"), bool):
                raise Problem("文件夹标记格式不对")
            if pv.get("star") is True:
                item["star"] = True
            elif "star" in pv and not isinstance(pv.get("star"), bool):
                raise Problem("文件夹标记格式不对")
            if item:
                cleaned[pk] = item
        return json.dumps(cleaned, ensure_ascii=False, separators=(",", ":"))
    raise Problem("不支持的设置项")


def _read():
    try:
        raw = json.loads(Path(FILE).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {"v": 0, "set": {}}
    except (OSError, ValueError):
        return {"v": 0, "set": {}}
    v = raw.get("v", 0)
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        v = 0
    out = {}
    raw_set = raw.get("set")
    if isinstance(raw_set, dict):
        for k, val in raw_set.items():
            if isinstance(k, str) and k in KEYS and isinstance(val, str):
                try:
                    out[k] = _validate(k, val)
                except Problem:
                    pass
    return {"v": v, "set": out}


def _write(data):
    p = Path(FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".prefs.", dir=str(p.parent))
    try:
        if not WIN:
            os.chmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        if WIN:
            osapi.replace_retry(tmp, p)
        else:
            os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def snapshot():
    with _lock:
        d = _read()
        return {"v": d["v"], "set": dict(d["set"])}


def update(patch, seed=False):
    if not isinstance(patch, dict):
        raise Problem("请求无效")
    cleaned = {}
    for k, val in patch.items():
        cleaned[k] = _validate(k, val)
    with _lock:
        d = _read()
        cur = d["set"]
        changed = False
        for k, val in cleaned.items():
            if seed and k in cur:
                continue
            if val is None:
                if k in cur:
                    del cur[k]
                    changed = True
            else:
                if cur.get(k) != val:
                    cur[k] = val
                    changed = True
        if changed:
            d["v"] += 1
            d["set"] = cur
            _write(d)
        return {"v": d["v"], "set": dict(cur)}
