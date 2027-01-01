"""CCDesk 剪辑工作台独立隔离预览与导出守护进程（单端口、按项目分子域名隔离）。
- 仅监听 127.0.0.1（默认端口 47824）
- 每个项目通过 http://<proj_id>.localhost:<port>/ 获得独立浏览器 Origin，彻底隔离 CCDesk 主服务与多项目间存储
- 独立进程组运行：CCDesk 主服务重启不会中断正在进行的视频导出
- 全局单槽导出队列 + 完整快照（edits.json + scenes.js + data.js + audio.json + project.json + 素材指纹）"""
import base64
import collections
import hashlib
import html as html_lib
import http.server
import io
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import studio
from studio_kit.tools import audio_mix, learn, media, stale_check, sysutil, undo_one

PORT = int(os.environ.get("CS_STUDIO_PORT", "47824"))
CCDESK_PORT = int(os.environ.get("CS_PORT", "47821"))
TOKEN = os.environ.get("CS_STUDIO_TOKEN") or secrets.token_urlsafe(24)

STUDIO_UI_DIR = HERE / "studio_kit" / "ui"
STUDIO_CORE_DIR = HERE / "studio_kit" / "core"
EXPORT_SCRIPT = HERE / "studio_kit" / "tools" / "export.py"

UI_FILES = {"editor.css", "editor.js", "timeline.js", "marks.js", "pick.js", "bgm.js", "fxpanel.js", "fontpick.js", "learn.js", "theme.js"}
CORE_FILES = {"engine.js", "common.js", "fx.js", "fxscan.js", "fonts.js", "edits.js", "player.js", "hd.js", "kit.js"}
SNAPSHOT_FILES = {"scenes.js", "data.js", "sources.js", "assets.js", "audio.json", "project.json", "links.js", "接口.js"}

KEYS = {"rev", "texts", "theme", "paper", "skin", "colors", "subs", "subStyle", "markers", "audio", "fx", "base", "colorsLight", "fonts", "glows"}
LAYER = ("texts", "theme", "paper", "skin", "colors", "colorsLight", "base", "subs", "subStyle", "audio", "fx", "fonts", "glows")
BLANK = dict(rev=0, texts={}, theme="", paper="", skin="", colors={}, subs={}, subStyle={}, markers=[], audio={}, fx={}, base="", colorsLight={}, fonts={}, glows={})
MKEYS = {"id", "t", "end", "x", "y", "w", "h", "shapes", "shot", "text", "color", "files", "shot_img", "done", "reply", "created", "doneAt", "status", "statusAt", "note", "source"}
STAT_FIELDS = ("status", "statusAt", "note", "reply", "done", "doneAt")
MARKFILE = re.compile(r"标记/[\w-]{1,80}\.\w{1,5}")
EXTS = {"png", "jpg", "jpeg", "webp", "gif", "mp4", "mov", "mp3", "wav", "m4a", "pdf", "txt", "md", "csv", "ttf", "otf", "woff2", "psd", "zip"}
FEXT = {".ttf", ".otf", ".ttc", ".woff2"}
FMT = {"mp4": ".mp4", "mov": ".mov", "gif": ".gif", "wav": ".wav", "png": ".png", "zip": ".zip"}
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}

_PICK_LOCK = threading.Lock()
_FXLIB_LOCK = threading.Lock()
_FXLIB_CACHE: str | None = None


class Bad(Exception):
    def __init__(self, msg: str, code: int = 400, **extra):
        super().__init__(msg)
        self.code = code
        self.extra = extra


def num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) < 1e7


def need(ok: bool, msg: str, code: int = 400) -> None:
    if not ok:
        raise Bad(msg, code)


def _dump(p: Path, d) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    t.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    sysutil.atomic_replace(t, p)


def _board_sig(e: dict) -> str:
    return json.dumps([e.get("t") or "", e.get("fx") or None], ensure_ascii=False, separators=(",", ":"))


class ProjectCtx:
    """按项目严格隔离的运行时上下文（独立锁、混音锁、心跳、导出状态）。"""

    def __init__(self, proj_id: str):
        self.id = proj_id
        self.lock = threading.RLock()
        self.mix_lock = threading.Lock()
        self.board_lock = threading.RLock()
        self.listen = [0.0, 0.0]  # [在线报到, 处理中报到]
        self.board_listen = 0.0
        self.ex = dict(running=False, queued=False, queuePos=0, stage="", pct=0, detail="", eta="", error="", warn="", out="", report=None)
        self.proc: subprocess.Popen | None = None

    def rec(self) -> dict:
        try:
            r = studio.resolve_project(self.id)
        except studio.Problem as e:
            raise Bad(str(e), e.code)
        if r.get("missing"):
            raise Bad("项目目录不存在或已被移动", 404)
        return r

    def paths(self) -> tuple[dict, Path, Path]:
        r = self.rec()
        return r, Path(r["root"]), Path(r["engineDir"])

    # ───────── 编辑器状态（edits.json） ─────────

    def _subs0(self, eng: Path) -> list:
        df = eng / "data.js"
        if not df.is_file():
            return []
        s = df.read_text(encoding="utf-8", errors="replace")
        try:
            return json.loads(s[s.index("{") : s.rindex("}") + 1]).get("subs") or []
        except (ValueError, json.JSONDecodeError):
            return []

    def state(self) -> dict:
        _, _, eng = self.paths()
        ef = eng / "edits.json"
        if not ef.is_file():
            return dict(BLANK)
        return {**BLANK, **json.loads(sysutil.patient(ef.read_text, "utf-8"))}

    def validate(self, eng: Path, d) -> dict:
        need(isinstance(d, dict) and set(d) <= KEYS, "修改数据格式不对")
        d = {**BLANK, **d}
        for k in ("texts", "colors", "colorsLight", "subs", "subStyle", "audio", "fx", "fonts", "glows"):
            need(isinstance(d[k], dict), f"{k} 格式不对")
        need(all(isinstance(v, str) and 0 < len(v) <= 60 for v in d["texts"].values()), "画面文字要在 1–60 个字以内")
        need(isinstance(d["theme"], str) and isinstance(d["paper"], str) and len(d["paper"]) <= 20 and isinstance(d["skin"], str) and len(d["skin"]) <= 20 and d["base"] in ("", "light"), "配色格式不对")
        need(all(isinstance(v, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", v) for v in [*d["colors"].values(), *d["colorsLight"].values()]), "颜色要写成 #RRGGBB")
        base_subs = {f"{int(s[0]) if s[0] == int(s[0]) else s[0]}|{s[1]}": s for s in self._subs0(eng)}
        for k, e in d["subs"].items():
            need(isinstance(e, dict) and set(e) <= {"text", "start", "end", "hide"}, "字幕格式不对")
            if "text" in e:
                need(
                    isinstance(e["text"], str) and 0 < len(e["text"]) <= 60 and not re.search("[，。？！：；「」（）…、\n]", e["text"]),
                    f"字幕不能带标点：{e.get('text')}",
                )
            need(all(num(e[x]) for x in ("start", "end") if x in e), "字幕时间要是数字")
        rows = sorted([
            (e.get("start", s[0]), e.get("end", s[3]), e.get("text", s[1]))
            for k, s in base_subs.items()
            for e in [d["subs"].get(k, {})]
            if not e.get("hide")
        ])
        for a, b, t in rows:
            need(0 <= a < b, f"字幕时间不对：{t}")
        for x, y in zip(rows, rows[1:]):
            need(x[1] <= y[0] + 1e-6, f"两条字幕时间重叠：{x[2]} / {y[2]}")
        st = d["subStyle"]
        need(set(st) <= {"size", "bottom", "show", "box"} and st.get("box", "auto") in ("auto", "on", "off"), "字幕样式格式不对")
        need(num(st.get("size", 60)) and 24 <= st.get("size", 60) <= 160 and num(st.get("bottom", 92)) and 20 <= st.get("bottom", 92) <= 1000, "字幕字号或位置超出范围")
        need(isinstance(d["markers"], list) and len(d["markers"]) <= 2000, "标记格式不对")
        seen = set()
        for m in d["markers"]:
            need(isinstance(m, dict) and set(m) <= MKEYS and isinstance(m.get("id"), str) and re.fullmatch(r"[\w-]{1,40}", m["id"]) and m["id"] not in seen, "标记编号不对")
            seen.add(m["id"])
            need(isinstance(m.get("text"), str) and len(m["text"]) <= 4000, "标记文字太长")
            t, z = m.get("t"), m.get("end")
            need(m.get("status") in (None, "sent", "seen", "doing", "ask") and (m.get("statusAt") is None or isinstance(m["statusAt"], (int, float))) and len(str(m.get("note") or "")) <= 500, "标记状态不对")
            need(t is None or (num(t) and t >= 0), "标记时间不对")
            need(z is None or (num(z) and t is not None and z > t), "标记的结束时间要晚于开始")
            need(all(m.get(k) is None or num(m[k]) for k in "xywh"), "标记位置不对")
            need(isinstance(m.get("shapes", []), list) and len(m.get("shapes", [])) <= 200, "标记图形太多")
            need(isinstance(m.get("files", []), list) and len(m.get("files", [])) <= 6, "一条标记最多 6 个附件")
            need(
                all(isinstance(f, dict) and MARKFILE.fullmatch(str(f.get("path", ""))) for f in m.get("files", []))
                and (not m.get("shot_img") or MARKFILE.fullmatch(str(m["shot_img"]))),
                "附件路径不对",
            )
        for k, l in d["fx"].items():
            need(re.fullmatch(r"\d{1,4}", k) and isinstance(l, list) and len(l) <= 20, "动效格式不对")
            for e in l:
                need(
                    isinstance(e, dict)
                    and set(e) <= {"k", "n", "o", "id"}
                    and e.get("k") in ("in", "out", "cut", "text", "cloud", "data", "bg", "link", "hl", "real", "set")
                    and isinstance(e.get("n"), str)
                    and len(e["n"]) <= 20
                    and isinstance(e.get("o", {}), dict)
                    and len(json.dumps(e, ensure_ascii=False)) < 6000,
                    "动效格式不对",
                )
        glows = [*d["glows"].values(), *(e["o"]["glow"] for l in d["fx"].values() for e in l if (e.get("o") or {}).get("glow"))]
        need(
            len(d["glows"]) <= 500
            and all(len(k) <= 200 for k in d["glows"])
            and all(
                isinstance(g, dict)
                and set(g) <= {"way", "k", "r", "col", "move", "mat", "matk", "ink", "z", "dx", "dy", "pap", "cut", "rot"}
                and all(isinstance(g.get(x, ""), str) and len(g.get(x, "")) <= 8 for x in ("way", "move", "col", "mat", "pap", "cut"))
                and all(isinstance(g.get(x, ""), str) and re.fullmatch(r"(#[0-9a-fA-F]{6})?", g.get(x, "")) for x in ("col", "ink"))
                and num(g.get("z", 1)) and 0.1 <= g.get("z", 1) <= 4
                and all(num(g.get(x, 0)) and abs(g.get(x, 0)) <= 4000 for x in ("dx", "dy"))
                and num(g.get("rot", 0)) and abs(g.get("rot", 0)) <= 30
                and all(num(g.get(x, 1)) and 0 <= g.get(x, 1) <= 3 for x in ("k", "r", "matk"))
                for g in glows
            ),
            "花字的发光、质感、材质或颜色大小格式不对",
        )
        base_fonts = studio.rules_dir() / "02_代码工程模板" / "web" / "fonts"
        use = [*d["fonts"].values(), *(e["o"]["font"] for l in d["fx"].values() for e in l if "font" in e.get("o", {}))]
        need(
            len(d["fonts"]) <= 500
            and all(len(k) <= 200 for k in d["fonts"])
            and all(
                isinstance(f, str)
                and "/" not in f
                and not f.startswith(".")
                and ((eng / "fonts" / f).is_file() or (base_fonts / f).is_file())
                for f in use
            ),
            "有花字用的字体不在工程或基础字体库里",
        )
        base_audio = {t["id"]: t for t in audio_mix.tracks(eng)}
        for k, e in d["audio"].items():
            b = k if k in base_audio else audio_mix.base_id(k)
            need(b in base_audio and isinstance(e, dict) and set(e) <= set(audio_mix.FIELDS), "音轨格式不对")
            need(b == k or {"start", "offset", "dur"} <= set(e), "分割出来的音轨缺少起止时间")
            t = {**base_audio[b], **e}
            need(all(num(t[x]) for x in ("start", "offset", "dur", "volume", "fadeIn", "fadeOut")) and isinstance(t.get("mute", False), bool) and isinstance(t.get("cut", False), bool), "音轨数值不对")
            need(
                t["start"] >= 0 and t["offset"] >= 0 and t["dur"] > 0 and t["offset"] + t["dur"] <= t["len"] + 0.01
                and -60 <= t["volume"] <= 24 and 0 <= t["fadeIn"] <= 30 and 0 <= t["fadeOut"] <= 30,
                f"音轨超出范围：{t['name']}",
            )
        return d

    @staticmethod
    def base_files(eng: Path) -> list[str]:
        """AI 会改的底稿：公共的几份，加上 project.json 里声明的本期脚本。"""
        names = {"scenes.js", "data.js", "audio.json", "project.json", "sources.js", "assets.js", "links.js"}
        try:
            for s in json.loads((eng / "project.json").read_text(encoding="utf-8")).get("scripts") or []:
                if isinstance(s, str) and s.endswith(".js"):
                    sysutil.safe_subpath(eng, s)
                    names.add(s)
        except (OSError, ValueError, AttributeError):
            pass
        return sorted(names)

    @staticmethod
    def mix_file(eng: Path) -> Path | None:
        try:
            p = sysutil.safe_subpath(eng, json.loads((eng / "project.json").read_text(encoding="utf-8")).get("audio") or "")
            return p if p.is_file() else None
        except (OSError, ValueError, AttributeError):
            return None

    def keep_mix(self, eng: Path) -> dict | None:
        """成片总音轨单独留一份，内容相同只存一次。"""
        src = self.mix_file(eng)
        if not src:
            return None
        h = hashlib.sha1(src.read_bytes()).hexdigest()[:16]
        box = eng / "历史" / "声音"
        box.mkdir(parents=True, exist_ok=True)
        dst = box / f"{h}{src.suffix}"
        if not dst.is_file():
            tmp = dst.with_name(f".{h}.{os.getpid()}.tmp")
            shutil.copy2(src, tmp)
            sysutil.atomic_replace(tmp, dst)
        os.utime(dst)
        for f in sorted(box.glob("[0-9a-f]*"), key=lambda x: x.stat().st_mtime)[:-30]:
            f.unlink(missing_ok=True)
        return dict(rel=src.relative_to(eng.resolve()).as_posix(), keep=dst.name)

    # ───────── 退回某一条意见 ─────────
    # AI 接单时留一份“前”、改完时留一份“后”，两份的差别就是这一条的改动。
    # 处理期间用户自己也可能在调：was-<编号>.json 是“改之前”的修改层，用户每存一次就把他的改动也搬上去，这样差别里只剩 AI 改的。

    @staticmethod
    def was_file(eng: Path, mid: str) -> Path:
        need(bool(re.fullmatch(r"[\w-]{1,40}", mid)), "标记编号不对")
        return eng / "历史" / f"was-{mid}.json"

    @staticmethod
    def carry_user(eng: Path, cur: dict, doc: dict) -> None:
        a, b = {k: doc[k] for k in LAYER}, {k: cur[k] for k in LAYER}
        if a == b:
            return
        for f in (eng / "历史").glob("was-*.json"):
            try:
                _dump(f, undo_one.layer(a, b, json.loads(f.read_text(encoding="utf-8")), force=True))
            except (OSError, ValueError):
                f.unlink(missing_ok=True)

    @staticmethod
    def _saves(eng: Path) -> list[dict]:
        out = []
        for f in (eng / "历史").glob("*-存档-*.json"):
            try:
                j = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(j, dict) and j.get("code"):
                out.append({**j, "file": f.name})
        return sorted(out, key=lambda j: j["time"])

    @staticmethod
    def _span(saves: list[dict], m: dict, now: dict) -> tuple[dict, dict] | None:
        """这条意见的（改之前，改完后）。老记录没留“后”的，用改完之后最近的一份存档代替，标上 rough。"""
        a = next((j for j in reversed(saves) if j.get("name") == f"AI处理标记{m['id']}前自动备份"), None)
        if not a:
            return None
        z = next((j for j in reversed(saves) if j.get("name") == f"AI处理标记{m['id']}后自动备份" and j["time"] >= a["time"]), None)
        return a, z or {**next((j for j in saves if j["time"] > a["time"] and j["time"] >= (m.get("doneAt") or 0)), now), "rough": True}

    @staticmethod
    def _pull(a: dict, z: dict, code: dict) -> dict:
        """从 code 里抽掉 a→z 的改动，返回变了的文件；碰到同一处抛 Clash。"""
        out = {}
        for fn, was in a["code"].items():
            done, now = z["code"].get(fn), code.get(fn)
            if done is None or done == was:
                continue
            if now is None:
                raise undo_one.Clash(f"{fn} 不见了")
            new = undo_one.text(was, done, now)
            if new == now:
                continue
            if fn.endswith(".json"):
                try:
                    json.loads(new)
                except ValueError:
                    raise undo_one.Clash(f"{fn} 合不起来")
            out[fn] = new
        rest = "\n".join(v for k, v in {**code, **out}.items() if k.endswith(".js"))
        for fn, new in out.items():
            if fn.endswith(".js") and (lost := undo_one.lost_names(code[fn], new, rest)):
                raise undo_one.Clash(f"后面的画面还在用 {lost[0]}")
        return out

    @staticmethod
    def _put(v, path, old):
        """把修改层里 path 这一处写回 old。"""
        if not path:
            return old
        m = {e["id"]: e for e in v} if isinstance(v, list) else dict(v)
        x = ProjectCtx._put(m.get(path[0], undo_one.NONE), path[1:], old)
        if x is undo_one.NONE:
            m.pop(path[0], None)
        else:
            m[path[0]] = x
        return list(m.values()) if isinstance(v, list) else m

    def _one(self, eng: Path, m: dict, now: dict, saves: list[dict], byai: list[dict], row) -> dict:
        """只退 m 这一条要改什么：{code, mix, hit, kept, clash, why}。"""
        snap, after = self._span(saves, m, now)
        r = dict(code={}, mix=None, hit=[], kept=[], clash="", why=[])
        doc = lambda d: {k: d.get(k, BLANK[k]) for k in LAYER}
        if after.get("rough"):      # 修改层每分钟都有自动存档，取改完后最早的一份，少混进后来的调整
            for f in sorted((eng / "历史").glob("*-自动-*.json")):
                if snap["time"] < f.stat().st_mtime < after["time"]:
                    try:
                        j = json.loads(f.read_text(encoding="utf-8"))
                        if (m.get("doneAt") or 0) <= j["time"] < after["time"]:
                            after = {**after, "doc": j["doc"]}
                            break
                    except (OSError, ValueError, KeyError):
                        pass
        r["layer"] = undo_one.layer(after.get("was") or doc(snap["doc"]), doc(after["doc"]), doc(now["doc"]), hit=r["hit"], kept=r["kept"])
        try:
            # 几条是交叉着改的：两份备份之间混着别条的改动，分不开
            for x in byai:
                s = self._span(saves, x, now)
                if s and s[0]["time"] < (m.get("doneAt") or after["time"]) and (x.get("doneAt") or 0) > snap["time"]:
                    r["why"].append(row(x))
            if r["why"]:
                raise undo_one.Clash("AI 是把这几条放在一起改的")
            r["code"] = self._pull(snap, after, now["code"])
            ma, mz, mn = ((j.get("mix") or {}).get("keep") for j in (snap, after, now))
            if ma and mz and ma != mz and mn != ma:
                if mn != mz:
                    raise undo_one.Clash("总音轨后来又合成过")
                r["mix"] = snap["mix"]
        except undo_one.Clash as e:
            r["clash"] = str(e)
            if not r["why"]:      # 找出是后面哪一条：从这条改完起一条条往后套，第一条套不上的就是
                for x in sorted(byai, key=lambda x: x.get("doneAt") or 0):
                    s = self._span(saves, x, now)
                    if s and s[0]["time"] >= (m.get("doneAt") or 0):
                        try:
                            self._pull(snap, after, s[1]["code"])
                        except undo_one.Clash:
                            r["why"] = [row(x)]
                            break
        return r

    def revert(self, mid: str, dry: bool, mode: str = "one", sig: str = "", pick: list | None = None) -> dict:
        """mode=one 只退这一条，别的意见和用户自己的调整都不动；mode=all 连同它之后 AI 改完的一起退（只动底稿）。"""
        _, _, eng = self.paths()
        with self.lock:
            d = self.state()
            m = next((x for x in d["markers"] if x["id"] == mid), None)
            need(m is not None and bool(m.get("done")), "这条意见还没有改完")
            saves = self._saves(eng)
            now = dict(time=time.time(), doc=d, mix=self.keep_mix(eng), code={fn: (eng / fn).read_text(encoding="utf-8", errors="replace") for fn in self.base_files(eng) if (eng / fn).is_file()})
            span = self._span(saves, m, now)
            need(span is not None, "AI 改这条之前没有留下备份，退不回去")
            need(not any(x.get("status") in ("doing", "seen") and not x.get("done") for x in d["markers"]), "AI 正在改别的，等它改完再退", 409)
            snap, after = span
            no = {x["id"]: i for i, x in enumerate(d["markers"], 1)}
            row = lambda x: dict(id=x["id"], n=no[x["id"]], text=(x.get("text") or "")[:60])
            byai = [x for x in d["markers"] if x["id"] != mid and x.get("done") and "reply" in x]
            also = [row(x) for x in byai if (x.get("doneAt") or 0) > snap["time"]]
            old = {k: d[k] for k in LAYER}
            out = dict(ok=True, n=no[mid], time=snap["time"], also=also, rough=bool(after.get("rough")), files=[snap["file"], after.get("file") or ""], clash="", why=[], layer=[], kept=[])
            if mode == "all":
                code, mix, layer = {fn: t for fn, t in snap["code"].items() if now["code"].get(fn) != t}, snap.get("mix"), old
            else:
                r = self._one(eng, m, now, saves, byai, row)
                code, mix, layer = r["code"], r["mix"], r["layer"]
                if out["rough"] and not dry:      # 老记录分不清修改层里哪些是用户自己调的，只退用户勾上的
                    good, layer = {json.dumps(p) for p in pick or []}, old
                    for p, was, _ in r["hit"]:
                        if json.dumps(p) in good:
                            layer = self._put(layer, p, was)
                word = lambda v: None if v is undo_one.NONE else v
                out.update(clash=r["clash"], why=r["why"], layer=[dict(path=list(p), old=word(o), new=word(n)) for p, o, n in r["hit"]], kept=[list(p) for p in r["kept"]])
                if layer != old and not out["clash"]:
                    try:
                        self.validate(eng, {**d, **layer})
                    except Bad as e:
                        out["clash"] = str(e)
            if out["clash"]:
                need(dry, "刚刚又有新的改动，这条现在没法单独退，请重新点一次", 409)
                return {**out, "changed": True}
            keep = eng / "历史" / "声音" / mix["keep"] if mix and re.fullmatch(r"[0-9a-f]{16}\.\w+", str(mix.get("keep"))) else None
            mixp = sysutil.safe_subpath(eng, mix["rel"]) if keep else None
            new_mix = bool(keep and keep.is_file() and (now["mix"] or {}).get("keep") != keep.name)
            out["soundLost"] = not keep.is_file() if keep else "mix" not in snap and "audio.json" in code
            out["changed"] = bool(code or new_mix or layer != old)
            out["sig"] = hashlib.sha1(json.dumps([code, mix, now["code"], now["mix"], out["layer"]], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            if dry:
                return {**out, "code": {k: v for k, v in code.items() if k.endswith(".js")}}
            need(not sig or sig == out["sig"], "刚刚又有新的改动，请重新点一次“退回”", 409)
            if not out["changed"]:
                return out
            self.snapshot(d, name="退回前自动备份", include_code=True)
            for fn, text in code.items():
                p = sysutil.safe_subpath(eng, fn)
                tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
                tmp.write_text(text, encoding="utf-8")
                sysutil.atomic_replace(tmp, p)
            if new_mix:
                tmp = mixp.with_name(f".{mixp.name}.{os.getpid()}.tmp")
                shutil.copy2(keep, tmp)
                sysutil.atomic_replace(tmp, mixp)
            d.update(layer)
            back = {mid, *(x["id"] for x in also)} if mode == "all" else {mid}
            for x in d["markers"]:
                if x["id"] in back:
                    for k in ("doneAt", "status", "reply", "note"):
                        x.pop(k, None)
                    x.update(done=False, statusAt=time.time())
            d["rev"] += 1
            _dump(eng / "edits.json", d)
            return out

    def bgm(self, b: dict) -> dict:
        _, root, eng = self.paths()
        do = b.get("do")
        if do == "set":
            return dict(list=media.bgm_order(eng, b.get("order")), missing=[])
        at = b.get("at") if isinstance(b.get("at"), int) else None
        if do == "drop":
            r = studio.locate_audio(b.get("files"))
            return dict(list=media.bgm_add(eng, [f["path"] for f in r["files"]], at), missing=r["missing"])
        if do == "pick":
            if not _PICK_LOCK.acquire(blocking=False):
                raise Bad("选文件的窗口已经打开了，看看是不是被挡住了", 409)
            try:
                paths = sysutil.pick_audio(root)
            except RuntimeError as e:
                raise Bad(f"打不开选文件的窗口：{e}")
            finally:
                _PICK_LOCK.release()
            return dict(list=media.bgm_add(eng, paths, at) if paths else media.bgm_list(eng), missing=[])
        raise Bad("没有这个配乐操作")

    def snapshot(self, d: dict, name: str = "", include_code: bool = False, extra: dict | None = None) -> str:
        _, _, eng = self.paths()
        hist = eng / "历史"
        hist.mkdir(exist_ok=True)
        ts = time.strftime("%Y%m%d-%H%M%S")
        kind = "存档" if name else "自动"
        p = hist / f"{ts}-{kind}-{d.get('rev', 0)}.json"
        payload = dict(name=name, time=time.time(), doc=d, **(extra or {}))
        if include_code:
            code_snap = {}
            for fn in self.base_files(eng):
                fp = eng / fn
                if fp.is_file() and fp.stat().st_size < 2_000_000:
                    code_snap[fn] = fp.read_text(encoding="utf-8", errors="replace")
            payload["code"] = code_snap
            payload["mix"] = self.keep_mix(eng)
        _dump(p, payload)
        for f in sorted(hist.glob("*-自动-*.json"))[:-100]:
            f.unlink(missing_ok=True)
        return p.name

    def save(self, body: dict, notify: bool = True) -> dict:
        _, _, eng = self.paths()
        doc = self.validate(eng, body.get("doc"))
        newly_sent = 0
        with self.lock:
            cur = self.state()
            if "fonts" not in (body.get("doc") or {}):
                doc["fonts"] = cur["fonts"]
            if body.get("base") != cur["rev"]:
                raise Bad("别处已经改过", 409, rev=cur["rev"])
            # 保留服务端更新过的标记状态
            old_map = {m["id"]: m for m in cur["markers"]}
            for m in doc["markers"]:
                c = old_map.get(m["id"], {})
                if (c.get("statusAt") or 0) > (m.get("statusAt") or 0):
                    for k in STAT_FIELDS:
                        m.pop(k, None)
                    m.update({k: c[k] for k in STAT_FIELDS if k in c})
            # 计算本次新提交发给 AI 的标记数量
            for m in doc["markers"]:
                if m.get("status") == "sent" and not m.get("done"):
                    prev = old_map.get(m["id"])
                    if not prev or prev.get("status") != "sent" or (prev.get("text") or "") != (m.get("text") or ""):
                        m.setdefault("source", "user")
                        newly_sent += 1
            hist = eng / "历史"
            autos = sorted(hist.glob("*-自动-*.json")) if hist.is_dir() else []
            if cur["rev"] and (not autos or time.time() - autos[-1].stat().st_mtime > 60):
                self.snapshot(cur)
            doc["rev"] = cur["rev"] + 1
            self.carry_user(eng, cur, doc)
            _dump(eng / "edits.json", doc)
        if notify and newly_sent > 0:
            studio.enqueue_outbox(self.id, "studio", newly_sent, source="user")
        return dict(rev=doc["rev"])

    def upload(self, b: dict) -> dict:
        _, _, eng = self.paths()
        name, i = str(b.get("name", "")), str(b.get("id", ""))
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        need(bool(re.fullmatch(r"[\w-]{1,40}", i)), "编号不对")
        need("." in name and ext in EXTS, f"不支持这种附件：{name[-20:]}")
        try:
            data = base64.b64decode(b.get("data", ""), validate=True)
        except ValueError:
            raise Bad("附件内容不对")
        need(0 < len(data) <= 10 * 1024 * 1024, "附件最大 10 MB")
        d = eng / "标记"
        d.mkdir(exist_ok=True)
        p = d / f"{i}-{time.time_ns() // 1000000:x}.{ext}"
        need(not p.exists(), "重名了，再试一次")
        p.write_bytes(data)
        return dict(path=f"标记/{p.name}", name=name[-80:])

    def fontlib(self):
        _, _, eng = self.paths()
        flib = studio.rules_dir()
        fweb = flib / "02_代码工程模板" / "web"
        R = {}
        cover = {}
        chars = ""
        try:
            s = (fweb / "ui" / "fonts_data.js").read_text(encoding="utf-8")
            grab = lambda n: json.loads(re.search(rf"const {n} = (\[.*?\]);\n", s + "\n", re.S)[1])
            c = json.loads((fweb / "ui" / "fonts_cover.json").read_text(encoding="utf-8"))
            chars, cover = c["chars"], c["fonts"]
            for d, base in [*((d, fweb / "fonts") for d in grab("FONTS_COMMON")), *((d, flib / "免费商用简体中文 创意字体_100font") for d in grab("FONTS"))]:
                p = base / d["r"]
                if p.is_file() and "打不开" not in d.get("x", ""):
                    R.setdefault(p.name, (dict(id=p.name, n=d["n"], c=d.get("c", "常用"), x=d.get("x", ""), cover=cover.get(d["r"], "")), p))
        except (OSError, ValueError, TypeError, KeyError):
            pass
        fdir = eng / "fonts"
        if fdir.is_dir():
            for p in sorted(fdir.iterdir()):
                if p.suffix.lower() in FEXT and "yishu" not in p.name:
                    R.setdefault(p.name, (dict(id=p.name, n=p.stem, c="工程里已有", x="", cover=""), p))
        return R, chars

    def fonts(self) -> dict:
        _, _, eng = self.paths()
        R, chars = self.fontlib()
        rec_f = eng / "fonts" / "推荐.json"
        return dict(
            list=[d for d, _ in R.values()],
            chars=chars,
            rec=json.loads(rec_f.read_text(encoding="utf-8")) if rec_f.is_file() else [],
            note="" if chars else "找不到规则与沉淀里的字体包，只能选工程里已有的",
        )

    def fontfile(self, f: str) -> Path:
        R, _ = self.fontlib()
        need(f in R, "没有这款字体", 404)
        return R[f][1]

    def font_use(self, b: dict) -> dict:
        _, _, eng = self.paths()
        f = b.get("id")
        src = self.fontfile(f)
        fdir = eng / "fonts"
        fdir.mkdir(exist_ok=True)
        to = fdir / f
        if not to.is_file():
            tmp = fdir / f".{time.time_ns()}.tmp"
            shutil.copyfile(src, tmp)
            sysutil.atomic_replace(tmp, to)
        return dict(ok=True)

    def mix(self) -> dict:
        _, _, eng = self.paths()
        with self.mix_lock:
            return dict(url=audio_mix.build(eng, self.state()["audio"]))

    def history(self) -> list[dict]:
        _, _, eng = self.paths()
        hist = eng / "历史"
        r = []
        for f in sorted(hist.glob("*.json"), reverse=True) if hist.is_dir() else []:
            try:
                j = json.loads(f.read_text(encoding="utf-8"))
                if re.fullmatch(r"AI处理标记[\w-]+后自动备份", j["name"]):
                    continue      # 只给“退回这一条”对照用，不在存档列表里占地方
                r.append(dict(id=f.name, name=j["name"], time=j["time"], rev=j["doc"]["rev"]))
            except (ValueError, KeyError, OSError):
                pass
        return r

    def history_doc(self, i: str) -> dict:
        _, _, eng = self.paths()
        hist = eng / "历史"
        need(isinstance(i, str) and bool(re.fullmatch(r"[\w\- ]+\.json", i)) and (hist / i).is_file(), "找不到这个存档")
        return json.loads((hist / i).read_text(encoding="utf-8"))["doc"]

    def excfg(self) -> dict:
        _, _, eng = self.paths()
        p = eng / "导出位置.json"
        try:
            c = json.loads(p.read_text(encoding="utf-8"))
            return dict(dir=str(c.get("dir") or ""), files=[str(f) for f in c.get("files", [])])
        except (OSError, ValueError):
            return dict(dir="", files=[])

    def exdir(self) -> dict:
        _, root, _ = self.paths()
        d = Path(self.excfg()["dir"] or root)
        ok = d.is_dir() and os.access(d, os.W_OK)
        s, home = str(d), str(Path.home())
        return dict(path=s, show="~" + s[len(home) :] if s.startswith(home + os.sep) else s, default=d == root, ok=ok)

    def exset(self, **k) -> None:
        _, _, eng = self.paths()
        with self.lock:
            _dump(eng / "导出位置.json", {**self.excfg(), **k})

    def pick_dir(self) -> dict:
        _, root, _ = self.paths()
        if not _PICK_LOCK.acquire(blocking=False):
            raise Bad("选文件夹的窗口已经打开了，看看是不是被挡住了", 409)
        try:
            cur = self.exdir()
            try:
                s = sysutil.pick_folder(cur["path"] if cur["ok"] else root)
            except RuntimeError as e:
                raise Bad(f"打不开选文件夹的窗口：{e}")
            if not s:
                return cur
            d = Path(s)
            need(d.is_dir() and os.access(d, os.W_OK), "这个文件夹不能写入，换一个")
            self.exset(dir="" if d == root else str(d))
            return self.exdir()
        finally:
            _PICK_LOCK.release()

    def exports(self) -> list[dict]:
        fs = [f for f in map(Path, reversed(self.excfg()["files"])) if f.is_file()]
        return [dict(path=str(f), name=f.name, dir=f.parent.name, size=f.stat().st_size, time=f.stat().st_mtime) for f in fs]

    def watch_info(self) -> dict:
        _, _, eng = self.paths()
        sf = eng / "scenes.js"
        df = eng / "data.js"
        sv = f"{sf.stat().st_mtime_ns if sf.is_file() else 0}:{df.stat().st_mtime_ns if df.is_file() else 0}"
        return {"scenesVer": sv, "rev": self.state().get("rev", 0)}

    # ───────── 沉淀：AI 出提议，用户勾选的才写进剪辑规则文档 ─────────

    @staticmethod
    def rules_doc() -> Path:
        return studio.rules_dir() / "00_剪辑规则与经验沉淀.md"

    def _rules_text(self) -> str:
        doc = self.rules_doc()
        need(doc.is_file(), "找不到剪辑规则文档", 404)
        return doc.read_text(encoding="utf-8")

    def learn_brief(self) -> dict:
        d = learn.load(self.paths()[2])
        return dict(st=d["st"], at=d["at"], readyAt=d["readyAt"], n=sum("saved" not in x for x in d["items"]))

    def learn_state(self) -> dict:
        rec, _, eng = self.paths()
        d, m = learn.load(eng), learn.material(self.state(), self.board_state())
        ok = self.rules_doc().is_file()
        return {**d, "sections": learn.sections(self._rules_text()) if ok else [], "doc": self.rules_doc().name if ok else "", "sample": bool(rec.get("isSample")),
                "count": len(m["marks"]) + len(m["board"]), "adjusted": len(m["adjusted"]), "exported": any(Path(x["path"]).suffix in (".mp4", ".mov") for x in self.exports())}

    def _learn_put(self, eng: Path, **k) -> dict:
        d = {**learn.load(eng), **k}
        _dump(eng / learn.FILE, d)
        return d

    def learn_act(self, b: dict) -> dict:
        rec, _, eng = self.paths()
        do, bak = b.get("do"), studio.db_path().parent / ".studio_rules_bak"
        need(not rec.get("isSample"), "示例片不能沉淀")
        with self.lock:
            if do == "ask":
                self._rules_text()
                self._learn_put(eng, st="asked", at=time.time())
                studio.drop_outbox(self.id, "learn")
                studio.enqueue_outbox(self.id, "learn", 1)
            elif do == "cancel":
                d = learn.load(eng)
                self._learn_put(eng, st="ready" if d["readyAt"] else "idle", at=time.time())
                studio.drop_outbox(self.id, "learn")
            elif do == "save":
                picks = b.get("items")
                need(isinstance(picks, list) and 0 < len(picks) <= 50 and all(isinstance(x, dict) for x in picks), "先勾选要沉淀的")
                d = learn.load(eng)
                by = {x["id"]: x for x in d["items"]}

                def write(text):
                    done, fails = {}, {}
                    for p in picks:
                        it = by.get(str(p.get("id")))
                        try:
                            learn.ok(it is not None and "saved" not in it, "这一条已经不在列表里了，刷新看看")
                            new = {**it, "title": learn.flat(p.get("title"), "标题", 40).replace("*", ""), "rule": learn.flat(p.get("rule"), "内容", 500, 6), "section": str(p.get("section") or "")}
                            text, w = learn.put(text, new, bool(it.get("replaces")) and p.get("swap") is True)
                            done[it["id"]] = {**new, "saved": {**w, "at": time.time()}}
                        except learn.Bad as e:
                            fails[str(p.get("id"))] = str(e)
                    return text, (done, fails)

                done, fails = learn.edit_doc(self.rules_doc(), bak, write)
                self._learn_put(eng, items=[done.get(x["id"], x) for x in d["items"]])
                return dict(ok=True, done=len(done), fails=fails)
            elif do == "undo":
                d = learn.load(eng)
                it = next((x for x in d["items"] if x["id"] == b.get("id") and "saved" in x), None)
                need(it is not None, "这一条已经撤回了")
                learn.edit_doc(self.rules_doc(), bak, lambda text: (learn.cut(text, it["saved"]), None))
                it.pop("saved")
                self._learn_put(eng, items=d["items"])
            elif do == "open":
                self._rules_text()
                sysutil.reveal(self.rules_doc())
            else:
                raise Bad("没有这个操作", 404)
        return dict(ok=True)

    def learn_ai(self, b: dict) -> dict:
        """AI 取材料；带 items 时是交提议。"""
        rec, root, eng = self.paths()
        text, d = self._rules_text(), self.state()
        self.listen[0] = time.time()
        with self.lock:
            cur = learn.load(eng)
            if "items" in b:
                items = learn.check(b["items"], text, d["markers"])
                kept = [x for x in cur["items"] if "saved" in x]
                self._learn_put(eng, st="ready", at=time.time(), readyAt=time.time(), note=str(b.get("note") or "")[:300], items=[*items, *kept])
                studio.ack_outbox(self.id, "learn")
                return dict(ok=True, n=len(items))
            if cur["st"] == "asked":
                self._learn_put(eng, st="doing", at=time.time())
            studio.ack_outbox(self.id, "learn")
        pm = eng / "进度.md"
        return dict(ok=True, project=dict(id=self.id, title=rec["title"], root=str(root), engineDir=str(eng)), rulesDoc=str(self.rules_doc()), sections=learn.sections(text),
                    progressMd=pm.read_text(encoding="utf-8", errors="replace")[:4000] if pm.is_file() else "", saved=[x["rule"] for x in cur["items"] if "saved" in x], **learn.material(d, self.board_state()))

    # ───────── 分镜表状态（按项目 ID 隔离，彻底避免重名） ─────────

    def _board_file(self) -> tuple[Path, Path]:
        rec, root, eng = self.paths()
        cur = (rec.get("board") or {}).get("current") or ""
        html_path = sysutil.safe_subpath(root, cur) if cur else Path("")
        st_path = eng / f"分镜修改_{self.id}.json"
        return html_path, st_path

    def board_state(self) -> dict:
        html_path, st_path = self._board_file()
        with self.board_lock:
            D = dict(html=str(html_path) if str(html_path) else "", edits={}, sent={}, ai={}, round=[])
            if st_path.is_file():
                try:
                    D.update(json.loads(st_path.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    pass
            D["html"] = str(html_path) if str(html_path) else ""
            mtime = html_path.stat().st_mtime if html_path.is_file() else 0
            online = (time.time() - self.board_listen < 8) or any(
                a.get("st") in ("seen", "doing") and time.time() - a.get("at", 0) < 1200 for a in D["ai"].values()
            )
            return {**D, "page": f"{D['html']}:{mtime}", "online": online}

    def board_act(self, path: str, b: dict) -> dict:
        html_path, st_path = self._board_file()
        newly_sent = 0
        with self.board_lock:
            D = dict(html=str(html_path) if str(html_path) else "", edits={}, sent={}, ai={}, round=[])
            if st_path.is_file():
                try:
                    D.update(json.loads(st_path.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    pass
            D["html"] = str(html_path) if str(html_path) else ""
            if path == "edit":
                no, e = b["no"], b["edit"]
                need(isinstance(no, str) and len(no) < 12 and (e is None or (isinstance(e, dict) and set(e) <= {"t", "fx", "x", "pics", "s"})), "改动格式不对")
                if e:
                    D["edits"][no] = e
                else:
                    D["edits"].pop(no, None)
                    D["sent"].pop(no, None)
                if D["ai"].get(no, {}).get("st") == "done" and e:
                    D["ai"].pop(no, None)
            elif path == "send":
                if not any(D["ai"].get(k, {}).get("st") != "done" for k in D["sent"]):
                    D["round"] = []
                for no, e in D["edits"].items():
                    if D["sent"].get(no) != _board_sig(e):
                        D["sent"][no] = _board_sig(e)
                        D["ai"].pop(no, None)
                        D["round"] = [*(x for x in D["round"] if x != no), no]
                        newly_sent += 1
            elif path == "ai":
                no, s = str(b["no"]), b["st"]
                if s != "done" and no not in D["edits"]:
                    raise Bad(f"第 {no} 镜没有改动")
                if s == "done":
                    e = D["edits"].get(no)
                    if e and D["sent"].get(no) != _board_sig(e):
                        D["ai"].pop(no, None)
                        D["sent"].pop(no, None)
                        _dump(st_path, D)
                        return dict(ok=True, again=True)
                    D["edits"].pop(no, None)
                    D["sent"].pop(no, None)
                D["ai"][no] = dict(st=s, msg=b.get("msg", ""), at=time.time())
            elif path == "listen":
                self.board_listen = time.time()
                return dict(ok=True)
            else:
                raise Bad("没有这个分镜接口", 404)
            _dump(st_path, D)
        if path == "send" and newly_sent > 0:
            studio.enqueue_outbox(self.id, "board", newly_sent, source="user")
        return dict(ok=True)


_CTXS: dict[str, ProjectCtx] = {}
_CTXS_LOCK = threading.Lock()


def get_ctx(proj_id: str) -> ProjectCtx:
    with _CTXS_LOCK:
        c = _CTXS.get(proj_id)
        if not c:
            c = ProjectCtx(proj_id)
            _CTXS[proj_id] = c
        return c


# ───────── 全局单槽导出队列 + 完整快照 ─────────

_EX_LOCK = threading.Lock()
_EX_COND = threading.Condition(_EX_LOCK)
_EX_QUEUE: collections.deque[dict] = collections.deque()
_EX_ACTIVE: dict | None = None


def _named(folder: Path, name: str, ext: str) -> Path:
    name = re.sub(r'[/:\\*?"<>|\x00-\x1f]+', "_", name).strip()
    name = name[: -len(ext)] if name.lower().endswith(ext) else name
    name = name.strip(" ._")
    need(0 < len(name) <= 80 and len(name.encode("utf-8")) <= 220, "文件名是空的，或者太长了")
    n = 1
    while True:
        s = name + (f"_{n}" if n > 1 else "")
        f = folder / (s + ext)
        n += 1
        if not f.exists() and not (folder / (s + "_待复核" + ext)).exists():
            return f


def _create_export_snapshot(eng: Path, job: Path, edits_doc: dict) -> None:
    """导出瞬间冻结 edits.json + 代码底稿 + 素材 mtime 指纹，防止导出中途 AI 改底稿导致画面分裂。"""
    _dump(job / "edits.json", edits_doc)
    extra_scripts = []
    pf = eng / "project.json"
    if pf.is_file():
        try:
            extra_scripts = list(json.loads(pf.read_text(encoding="utf-8")).get("scripts") or [])
        except (OSError, ValueError):
            pass
    for fn in (*SNAPSHOT_FILES, *extra_scripts):
        try:
            src = sysutil.safe_subpath(eng, fn)
        except ValueError:
            continue
        if src.is_file():
            dst = job / fn
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    manifest = {}
    for folder in ("media", "audio", "assets"):
        d = eng / folder
        if d.is_dir():
            for p in d.rglob("*"):
                if p.is_file():
                    manifest[p.relative_to(eng).as_posix()] = p.stat().st_mtime_ns
    _dump(job / "media_manifest.json", manifest)


def _refresh_queue_positions() -> None:
    for idx, item in enumerate(_EX_QUEUE, start=1):
        ctx = get_ctx(item["projId"])
        ctx.ex["queuePos"] = idx


def enqueue_export(ctx: ProjectCtx, b: dict) -> dict:
    _, _, eng = ctx.paths()
    width = b.get("width", 1920)
    a, z = b.get("start"), b.get("end")
    fmt = b.get("format", "mp4")
    q = b.get("quality", "high")
    need(width in (3840, 1920, 1280, 960, 640), "尺寸不对")
    need(fmt in FMT, "格式不对")
    need(q in ("high", "mid", "low"), "质量不对")
    if fmt == "png":
        need(num(a) and a >= 0, "要先选一帧")
        z = None
    else:
        need((a is None and z is None) or (num(a) and num(z) and 0 <= a < z), "导出区间不对")
    if fmt == "gif":
        need(a is not None and z - a <= 30, "GIF 最长 30 秒，先选一段")
    if fmt == "zip":
        need(a is not None and z - a <= 60, "PNG 序列最长 60 秒，先选一段")
    e = ctx.exdir()
    need(e["ok"], "导出位置打不开或不能写入，换一个位置再导：" + e["show"])
    name = b.get("name")
    need(name is None or isinstance(name, str), "文件名不对")
    own = _named(Path(e["path"]), name, FMT[fmt]) if name is not None else None

    with _EX_LOCK:
        if ctx.ex["running"] or ctx.ex["queued"]:
            raise Bad("这个项目正在导出或排队中，请先等待或取消", 409)
        jobs_dir = eng / ".export"
        job = jobs_dir / time.strftime("%Y%m%d-%H%M%S")
        if job.exists():
            job = jobs_dir / f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(2)}"
        job.mkdir(parents=True)
        _create_export_snapshot(eng, job, ctx.state())

        pj = json.loads((eng / "project.json").read_text(encoding="utf-8"))
        fps = int(pj.get("fps") or 30)
        rng = "" if a is None else f"_{a:.2f}秒" if z is None else f"_{a:.1f}-{z:.1f}秒"
        size = "" if fmt == "wav" else f"_{width * 9 // 16}p"
        title = re.sub(r'[/:\\*?"<>|\s]+', "_", pj.get("title") or ctx.id).strip("._") or ctx.id
        out = own or (Path(e["path"]) / f"{title}_成片{size}{rng}_{job.name}{FMT[fmt]}")
        url = f"http://{ctx.id}.localhost:{PORT}/studio/index.html?export=1&snap={job.name}"
        cmd = [
            sys.executable, "-u", "-B", str(EXPORT_SCRIPT),
            "--project", str(eng),
            "--url", url,
            "--job", str(job),
            "--out", str(out),
            "--width", str(width),
            "--format", fmt,
            "--quality", q,
        ]
        if a is not None:
            cmd += ["--range", str(a), str(a + 1 / fps if z is None else z)]

        item = {"projId": ctx.id, "eng": eng, "job": job, "cmd": cmd, "cancelled": False}
        _EX_QUEUE.append(item)
        pos = len(_EX_QUEUE) if _EX_ACTIVE else 0
        ctx.ex.update(running=False, queued=True, queuePos=pos, stage="排队中" if pos else "准备", pct=0, detail="", eta="", error="", warn="", out="", report=None)
        _refresh_queue_positions()
        _EX_COND.notify()
        return dict(ctx.ex)


def cancel_export(ctx: ProjectCtx) -> dict:
    with _EX_LOCK:
        for item in list(_EX_QUEUE):
            if item["projId"] == ctx.id:
                item["cancelled"] = True
                _EX_QUEUE.remove(item)
                ctx.ex.update(running=False, queued=False, queuePos=0, error="已取消")
                _refresh_queue_positions()
                return dict(ok=True)
        if _EX_ACTIVE and _EX_ACTIVE["projId"] == ctx.id:
            _EX_ACTIVE["cancelled"] = True
        if ctx.proc and ctx.proc.poll() is None:
            ctx.proc.cancelled = True
            sysutil.stop_pid(ctx.proc.pid)
    return dict(ok=True)


def _export_worker() -> None:
    global _EX_ACTIVE
    while True:
        with _EX_LOCK:
            while not _EX_QUEUE:
                _EX_COND.wait()
            item = _EX_QUEUE.popleft()
            if item.get("cancelled"):
                _refresh_queue_positions()
                continue
            _EX_ACTIVE = item
            _refresh_queue_positions()
            ctx = get_ctx(item["projId"])
            ctx.ex.update(running=True, queued=False, queuePos=0, stage="准备", pct=0, detail="", eta="", error="", warn="", out="", report=None)

        job: Path = item["job"]
        eng: Path = item["eng"]
        log = (job / "log.txt").open("w", encoding="utf-8")
        cmd, kw = sysutil.low_priority(item["cmd"])
        try:
            with _EX_LOCK:
                if item.get("cancelled"):
                    code = 143
                    proc = None
                else:
                    proc = subprocess.Popen(
                        cmd,
                        stdout=subprocess.PIPE,
                        stderr=log,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        cwd=str(HERE),
                        env={**os.environ, "PYTHONUTF8": "1"},
                        **kw,
                    )
                    proc.cancelled = False
                    ctx.proc = proc
            if proc is not None:
                for line in proc.stdout:
                    try:
                        ctx.ex.update(json.loads(line))
                    except ValueError:
                        pass
                code = proc.wait()
        except Exception as e:
            code = 1
            ctx.ex["error"] = f"无法启动导出：{e}"
        finally:
            log.close()
        if code and not ctx.ex.get("error"):
            tail = (job / "log.txt").read_text(encoding="utf-8", errors="replace").strip().split("\n")[-1][:300]
            was_cancelled = item.get("cancelled") or getattr(ctx.proc, "cancelled", False) or code in (-signal.SIGTERM, 143)
            ctx.ex["error"] = "已取消" if was_cancelled else f"导出出错：{tail or f'代码 {code}'}"
        for f in [*job.glob("*.mp4"), *job.glob("*.mov"), *job.glob("*.zip"), *job.glob("*.gif")]:
            sysutil.patient(f.unlink)
        if ctx.ex.get("out"):
            ctx.exset(files=[*ctx.excfg()["files"], ctx.ex["out"]][-50:])
        with _EX_LOCK:
            ctx.ex["running"] = False
            ctx.ex["queued"] = False
            ctx.ex["queuePos"] = 0
            ctx.proc = None
            _EX_ACTIVE = None


# ───────── 动态生成 index.html / fxlib.html / 分镜表改写 ─────────

def _core_manifest(rec: dict) -> dict:
    """这个项目锁定的引擎要加载哪些动效库文件和字体。v1 的清单没写，用原来固定的那几个。"""
    m = json.loads((STUDIO_CORE_DIR / (rec.get("coreVersion") or studio.CORE_OLD) / "manifest.json").read_text(encoding="utf-8"))
    m.setdefault("libs", ["base", "palettes", "highlight", "easing", "motion", "library"])
    m.setdefault("fonts", [["Sub", "SmileySans.woff2"], ["Title", "PuHui-Bold.ttf"], ["Hard", "NotoSansSC-Black-yishu.woff2", 900]])
    return m


def _render_studio_html(rec: dict, eng: Path) -> bytes:
    """为新版项目动态拼装 index.html（保序加载 project.json 声明的 scripts 与字体）。"""
    pj = {}
    pf = eng / "project.json"
    if pf.is_file():
        try:
            pj = json.loads(pf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    title = html_lib.escape(pj.get("title") or rec.get("title") or "剪辑工作台")
    extra_scripts = [s for s in (pj.get("scripts") or []) if isinstance(s, str) and not s.startswith("/") and ".." not in s]
    extra_tags = "\n".join(f'<script src="{html_lib.escape(s)}"></script>' for s in extra_scripts)
    # 动态检查可用基础字体
    font_css = []
    fdir = eng / "fonts"
    bdir = studio.rules_dir() / "02_代码工程模板" / "web" / "fonts"
    core = _core_manifest(rec)
    for fam, fname, *weight in core["fonts"]:
        extra = f" font-weight: {weight[0]};" if weight else ""
        if (fdir / fname).is_file() or (bdir / fname).is_file():
            font_css.append(f"  @font-face {{ font-family: '{fam}'; src: url('fonts/{fname}');{extra} }}")
    font_block = "\n".join(font_css)
    lib_tags = "\n".join(f'<script src="lib/{n}.js"></script>' for n in core["libs"])
    kit_tag = '\n<script src="kit.js"></script>' if core.get("kit") else ""      # 面板里能点的实物花字、成套花字，v2 才有

    page = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>剪辑工作台 · {title}</title>
<link rel="icon" href="data:,">
<script src="hd.js"></script>
<script src="theme.js"></script>
<style>
{font_block}
</style>
<link rel="stylesheet" href="editor.css">
</head>
<body>
<header id="top">
  <strong id="title">剪辑工作台</strong><span id="proj"></span><span id="saved" role="status"></span><span id="link" role="status"></span><span class="grow"></span><div id="exchip" role="status" hidden></div>
  <button id="bgmBtn">BGM</button><button id="undo" class="ico" aria-label="撤销" title="撤销"></button><button id="redo" class="ico" aria-label="重做" title="重做"></button>
  <button id="goExport" class="pri"></button>
</header>
<main id="work">
  <section id="viewer" aria-label="监视器">
    <div id="stage"><div id="frame"><canvas id="c" width="1920" height="1080"></canvas><svg id="anno" viewBox="0 0 1920 1080"></svg></div></div>
    <div id="meta"><span id="shotName"></span><button id="fxBtn" class="mini">换动效</button><button id="bgBtn" class="mini">换底图</button><button id="sayBtn" class="mini" title="也可以直接在画面上拖一个框，或按 M">提意见</button><span class="grow"></span><span id="fps"></span><span id="frameNo"></span></div>
    <div id="done" role="status" hidden></div>
    <div id="dock"><div id="slot"></div></div>
    <div id="toast" role="status" hidden></div>
  </section>
  <aside id="side" aria-label="编辑面板"><div id="tabs" role="tablist"></div><div id="panel"></div><div id="foot"></div></aside>
</main>
<section id="tl" aria-label="时间轴">
  <div id="trans"><button id="play" class="ico round" aria-label="播放"></button><input id="time" type="text" aria-label="当前时间"><span id="dur"></span><button id="loopOff" class="pri mini" title="Esc 也可以停" hidden></button><span class="grow"></span>
    <button id="speed" class="mini" title="预览倍速"></button><span class="grp"><button id="zout" class="ico" aria-label="缩小时间轴"></button><input id="tzoom" type="range" min="0" max="100" value="0" aria-label="时间轴缩放"><button id="zin" class="ico" aria-label="放大时间轴"></button><button id="zfit" class="mini">全片</button></span>
    <button id="viewBtn" class="mini" aria-expanded="false">视图</button>
    <button id="lock" class="mini"></button><span class="grp"><button id="mute" class="ico" aria-label="预览静音"></button><input id="vol" type="range" min="0" max="100" value="100" aria-label="预览音量"></span><button id="fold" class="ico" aria-label="收起时间轴"></button>
    <div id="view" hidden><button id="hand" class="ico" aria-label="拖动画面" title="拖动画面"></button><button id="fit" class="mini">适合</button><input id="zoom" type="range" min="50" max="400" value="100" aria-label="画面缩放"><span id="zoomV">100%</span><button id="cog" class="ico" aria-label="预览设置" title="预览设置"></button></div></div>
  <div id="lanes"><canvas id="tc"></canvas><div id="ph"></div></div>
</section>
<svg id="wire"><path/></svg>
<div id="load">正在加载素材…</div>
<div id="warn" role="alert"></div>
<audio id="mix" preload="auto"></audio>
<script src="data.js"></script>
<script src="sources.js"></script>
<script src="assets.js"></script>
<script src="engine.js"></script>
{lib_tags}
<script src="common.js"></script>{kit_tag}
{extra_tags}
<script src="fxscan.js"></script>
<script src="fonts.js"></script>
<script src="edits.js"></script>
<script src="fx.js"></script>
<script src="timeline.js"></script>
<script src="marks.js"></script>
<script src="fontpick.js"></script>
<script src="fxpanel.js"></script>
<script src="bgm.js"></script>
<script src="learn.js"></script>
<script src="pick.js"></script>
<script src="editor.js"></script>
<script src="player.js"></script>
</body>
</html>"""
    return page.encode("utf-8")


def _clean_fxlib(raw: str) -> str:
    """缓存和响应中只保留示意图。用不同配色区分转场前后的画面。"""
    colors = iter(("#2563eb", "#0f766e", "#7c3aed", "#d97706"))

    def placeholder(_):
        color = next(colors, "#2563eb")
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360">'
            f'<rect width="640" height="360" rx="32" fill="{color}"/>'
            '<circle cx="460" cy="94" r="45" fill="#fde68a"/>'
            '<path d="M40 310L230 95 370 250 460 170 600 310Z" fill="#dbeafe"/></svg>'
        )
        return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()

    # 从“换底图、换花字”点进来，直接停在那一类、选中那一处
    raw = raw.replace("cur = sel[0] || null; cat = m.cat ||", "cur = (m.cat ? sel.filter((s) => s.k === m.cat)[m.nth || 0] : sel[0]) || null; cat = m.cat ||", 1)
    return re.sub(
        r"""data:image/[^"'()\x60\s,]+,[^"'\x60)]*|(?<![\w:./%+-])(?:[\w:./%+-]*/)?demo_img/[^"'\x60)\s>]+""",
        placeholder, raw, flags=re.I,
    )


def _get_fxlib_html() -> bytes:
    """动态构建动效选用面板（不把大体积 demo_img 写进 CCDesk 仓库）。"""
    global _FXLIB_CACHE
    with _FXLIB_LOCK:
        if _FXLIB_CACHE is not None:
            return _FXLIB_CACHE.encode("utf-8")
        # 优先调用规则目录的 make_storyboard.picker()
        sb_dir = studio.rules_dir() / "02_代码工程模板" / "tools" / "storyboard"
        if (sb_dir / "make_storyboard.py").is_file():
            try:
                if str(sb_dir) not in sys.path:
                    sys.path.insert(0, str(sb_dir))
                import make_storyboard
                _FXLIB_CACHE = _clean_fxlib(json.loads(make_storyboard.picker()))
                return _FXLIB_CACHE.encode("utf-8")
            except Exception:
                pass
        # 兜底：样表里现成的 fxlib.html
        fb = studio.rules_dir() / "样表_分镜表和播放器" / "播放器" / "fxlib.html"
        if fb.is_file():
            _FXLIB_CACHE = _clean_fxlib(fb.read_text(encoding="utf-8", errors="replace"))
            return _FXLIB_CACHE.encode("utf-8")
        return b"<!doctype html><meta charset=utf-8><body style='font-family:sans-serif;padding:24px'>\xe6\x9c\xaa\xe6\x89\xbe\xe5\x88\xb0\xe5\x8a\xa8\xe6\x95\x88\xe5\xba\x93\xe9\x9d\xa2\xe6\x9d\xbf\xef\xbc\x8c\xe8\xaf\xb7\xe6\xa3\x80\xe6\x9f\xa5\xe8\xa7\x84\xe5\x88\x99\xe4\xb8\x8e\xe6\xb2\x89\xe6\xb7\x80\xe7\x9b\xae\xe5\xbd\x95\xe3\x80\x82</body>"


def _fxlib_for(rec: dict) -> bytes:
    """换动效面板。v2 项目多带实物花字、成套花字：这两类的素材几十兆，不打进面板，从 lib/ 里现读。"""
    raw = _get_fxlib_html()
    if not _core_manifest(rec).get("kit"):
        return raw
    at = raw.rfind(b"<script>", 0, max(0, raw.find(b"const PICK = ")))
    if at < 0:
        return raw
    return raw[:at] + b"".join(b'<script src="%s"></script>' % f for f in (b"lib/materials.js", b"kit.js")) + raw[at:]


# 分镜表和工作台停在同一镜：外壳告诉这里看到第几镜；每一镜多一个“去工作台看这镜”
BOARD_LINK = """<style>.row.ccd-at{outline:3px solid #ffb000;outline-offset:2px}.ccd-go{width:100%}</style><script>(function(){
if(parent===window)return;
const ok=o=>/^http:\\/\\/(127\\.0\\.0\\.1|localhost)(:\\d+)?$/.test(o),rows=[...document.querySelectorAll('article.row[id^="s"]')].filter(r=>/^s\\d+$/.test(r.id));
rows.forEach(r=>{const b=document.createElement('button');b.className='ccd-go';b.textContent='去工作台看这镜';b.onclick=()=>parent.postMessage({type:'ccdesk-goto',shot:+r.id.slice(1)},'*');(r.querySelector('.fb')||r).append(b)});
addEventListener('pointerdown',()=>parent.postMessage({type:'ccdesk-touch'},'*'));
addEventListener('message',e=>{if(!ok(e.origin)||!e.data||e.data.type!=='ccdesk-shot'||!rows.length)return;const n=+e.data.shot;
let r=rows[0];for(const x of rows)if(+x.id.slice(1)<=n)r=x;rows.forEach(x=>x.classList.toggle('ccd-at',x===r));
if(!r.offsetParent){const a=document.querySelector('[data-k=all]');if(a)a.click()}r.scrollIntoView({block:'center'})});
parent.postMessage({type:'ccdesk-ready'},'*');})();</script>"""


def _rewrite_board_html(raw: str, readonly: bool, ui: str = "") -> bytes:
    """兼容旧版单文件分镜表 HTML：改写 /api/* 为相对 api/*，支持只读模式与跟随 CCDesk 浅/深色主题。"""
    # 单文件分镜表也可能内嵌同一份面板，只处理 picker，保留工程本身的分镜素材。
    def clean_picker(match):
        try:
            panel = _clean_fxlib(json.loads(match[2]))
        except (ValueError, TypeError):
            panel = _get_fxlib_html().decode("utf-8")
        return match[1] + json.dumps(panel, ensure_ascii=False).replace("<", "\\u003c") + match[3]

    raw = re.sub(r"""(<script\b[^>]*\bid=["']picker["'][^>]*>)(.*?)(</script>)""",
                 clean_picker, raw, flags=re.I | re.S)
    s = raw.replace("'/api/edit'", "'api/edit'").replace("'/api/send'", "'api/send'").replace("'/api/state'", "'api/state'")
    s = s.replace('"/api/edit"', '"api/edit"').replace('"/api/send"', '"api/send"').replace('"/api/state"', '"api/state"')
    theme_block = (
        "<style>"
        "html[data-ui='dark']{--bg:#15171b;--card:#1e2127;--ink:#eceef2;--sub:#9aa3b2;--line:#2d323b;--acc:#5aa2e8;--pop:#f59e0b;--ok:#34d399;--soft:#252a33}"
        "html[data-ui='dark'] .row.hd{background:#22262e;border-color:#303642}"
        "html[data-ui='dark'] #cp:disabled{background:#2a2f38;border-color:#2a2f38;color:#667080}"
        "html[data-ui='dark'] #toast{background:#eceef2;color:#15171b}"
        "</style>"
        "<script>(function(){"
        "const set=m=>{if(m==='light'||m==='dark')document.documentElement.dataset.ui=m};"
        "const q=new URLSearchParams(location.search).get('ui');"
        "if(q==='light'||q==='dark')set(q);"
        "else if(matchMedia('(prefers-color-scheme:dark)').matches)set('dark');"
        "addEventListener('message',e=>{if(!e.data||e.data.type!=='ccdesk-theme')return;"
        "if(!/^http:\\/\\/(127\\.0\\.0\\.1|localhost)(:\\d+)?$/.test(e.origin))return;"
        "set(e.data.mode)});"
        "})();</script>"
    )
    if "</head>" in s:
        s = s.replace("</head>", theme_block + "</head>", 1)
    else:
        s = theme_block + s
    at = s.rfind("</body>")
    s = s[:at] + BOARD_LINK + s[at:] if at >= 0 else s + BOARD_LINK
    if readonly and "readonly')==='1'" not in s:
        inject = (
            "<script>(function(){"
            "const lock=()=>{document.querySelectorAll('textarea').forEach(x=>{x.readOnly=true;x.placeholder='当前处于精剪阶段，分镜表为只读'});"
            "document.querySelectorAll('.fxb,#fxo,#cp').forEach(x=>{x.style.display='none'});"
            "const ai=document.getElementById('ai');if(ai){ai.textContent='只读预览（当前处于精剪阶段）';ai.className='';}};"
            "lock();setTimeout(lock,500);setInterval(lock,2000);"
            "})();</script>"
        )
        s = s.replace("</body>", inject + "</body>") if "</body>" in s else (s + inject)
    return s.encode("utf-8")


# ───────── 统一内部接口（给 studio.py 与 studio_cli.py 调用） ─────────

def internal_dispatch(action: str, body: dict) -> dict:
    if action == "status":
        out = {}
        with _CTXS_LOCK:
            items = list(_CTXS.items())
        now = time.time()
        for pid, ctx in items:
            out[pid] = {
                "export": dict(ctx.ex),
                "aiOnline": (now - ctx.listen[0] < 10) or (now - ctx.board_listen < 10),
                "aiWorking": now - ctx.listen[1] < 10,
            }
        return {"ok": True, "projects": out, "queueLen": len(_EX_QUEUE), "activeExport": _EX_ACTIVE["projId"] if _EX_ACTIVE else ""}

    pid = body.get("projId") or ""
    need(bool(pid), "缺少 projId")
    ctx = get_ctx(pid)
    rec, root, eng = ctx.paths()

    if action == "checkpoint":
        name = (body.get("name") or "手动存档").strip()[:60]
        with ctx.lock:
            cid = ctx.snapshot(ctx.state(), name=name, include_code=True)
        return {"ok": True, "id": cid}

    if action == "stale":
        return {"ok": True, "stale": stale_check.check_stale(eng)}

    if action == "take":
        ch = body.get("channel") or "all"
        ctx.listen[0] = time.time()
        ctx.board_listen = time.time()
        taken_board = []
        taken_studio = []
        if ch in ("all", "board"):
            bs = ctx.board_state()
            for no, e in bs["edits"].items():
                if bs["sent"].get(no) == _board_sig(e) and no not in bs["ai"]:
                    ctx.board_act("ai", {"no": no, "st": "seen"})
                    taken_board.append({"no": no, **e})
            # 同时列出尚未完成的已交分镜项
            bs2 = ctx.board_state()
            open_board = [
                {"no": no, "ai": bs2["ai"].get(no), **e}
                for no, e in bs2["edits"].items()
                if (bs2["ai"].get(no) or {}).get("st") != "done"
            ]
        else:
            open_board = []

        if ch in ("all", "studio"):
            with ctx.lock:
                d = ctx.state()
                changed = False
                for m in d["markers"]:
                    if m.get("status") == "sent" and not m.get("done"):
                        m["status"] = "seen"
                        m["statusAt"] = time.time()
                        taken_studio.append(m)
                        changed = True
                if changed:
                    d["rev"] += 1
                    _dump(eng / "edits.json", d)
            left = [m for m in ctx.state()["markers"] if not m.get("done")]
            open_studio = [m for m in left if m.get("status")]      # 没有状态的是用户先攒着、还没发出来的，不交给 AI
            held = len(left) - len(open_studio)
        else:
            open_studio, held = [], 0

        studio.ack_outbox(pid, None if ch == "all" else ch)
        prog_md = (eng / "进度.md").read_text(encoding="utf-8", errors="replace")[:4000] if (eng / "进度.md").is_file() else ""
        return {
            "ok": True,
            "project": {"id": pid, "title": rec["title"], "phase": rec["phase"], "root": str(root), "engineDir": str(eng), "board": rec.get("board")},
            "rulesDoc": str(studio.rules_dir() / "00_剪辑规则与经验沉淀.md"),
            "progressMd": prog_md,
            "materials": media.scan(root),
            "bgm": [{**x, "src": f"bgm:{x['id']}", "path": media.registry(eng)["files"][x["id"]]["path"]} for x in media.bgm_list(eng)],
            "takenBoard": taken_board,
            "openBoard": open_board,
            "takenStudio": taken_studio,
            "openStudio": open_studio,
            "heldStudio": held,
            "learn": learn.load(eng)["st"] in ("asked", "doing"),
        }

    if action == "learn":
        return ctx.learn_ai(body)

    if action == "board-ai":
        ctx.board_listen = time.time()
        st_map = {"start": "doing", "doing": "doing", "ask": "ask", "done": "done", "seen": "seen"}
        st = st_map.get(body.get("status") or "", "")
        need(bool(st), "无效的分镜状态")
        if st == "doing":
            with ctx.lock:
                ctx.snapshot(ctx.state(), name=f"AI修改分镜{body.get('no')}前自动备份", include_code=True)
        return ctx.board_act("ai", {"no": str(body.get("no")), "st": st, "msg": body.get("msg") or ""})

    if action == "marker-ai":
        ctx.listen[0] = time.time()
        act = body.get("act") or ""
        mid = str(body.get("id") or "")
        msg = str(body.get("msg") or "")
        need(act in ("start", "progress", "ask", "done") and bool(mid), "参数不对")
        if act in ("start", "progress"):
            ctx.listen[1] = time.time()
        again = False
        with ctx.lock:
            d = ctx.state()
            if act == "start":
                ctx.snapshot(d, name=f"AI处理标记{mid}前自动备份", include_code=True)
                _dump(ctx.was_file(eng, mid), {k: d[k] for k in LAYER})
            m = next((x for x in d["markers"] if x["id"] == mid), None)
            need(m is not None, "这条标记已经被用户删掉了", 404)
            now = time.time()
            if act == "done":
                # 防止用户在 AI 处理期间修改了这条标记被直接覆盖关闭
                if m.get("status") == "sent":
                    again = True
                else:
                    m.update(done=True, doneAt=now, reply=msg)
                    m.pop("status", None)
                    m.pop("note", None)
                    wf = ctx.was_file(eng, mid)
                    try:
                        was = json.loads(wf.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        was = None
                    if was is not None:
                        ctx.snapshot(d, name=f"AI处理标记{mid}后自动备份", include_code=True, extra={"was": was})
                        wf.unlink(missing_ok=True)
            elif act == "ask":
                m.update(status="ask", statusAt=now, note="AI：" + msg)
            else:
                m["status"] = "doing"
                m["statusAt"] = m.get("statusAt") if act == "progress" else now
                if msg:
                    m["note"] = "AI：" + msg
                else:
                    m.pop("note", None)
            d["rev"] += 1
            _dump(eng / "edits.json", d)
        return {"ok": True, "again": again}

    if action == "board-set":
        rel = body.get("board") or ""
        f = sysutil.safe_subpath(root, rel)
        need(body.get("any") is True or not f.is_file() or studio.is_std_board(f), "这张分镜表不是默认版式。写好 分镜.json 后用 studio_cli.py storyboard 出表；只有用户当期明确要别的版式时才加 --any")
        p = studio.select_board(pid, rel)
        return {"ok": True, "project": p}

    if action == "request-phase":
        return studio.request_phase(pid, body.get("phase") or "", body.get("note") or "")

    raise Bad("未知的内部接口", 404)


def _sandbox_req_worker() -> None:
    """扫描各项目工程下的 .studio_req/*.req.json，支持无本地网络权限的沙盒 Agent 通过文件调用 CLI。"""
    while True:
        try:
            data = studio.list_all(ensure_preview=False)
            for p in data.get("projects") or []:
                if p.get("missing"):
                    continue
                req_dir = Path(p["engineDir"]) / ".studio_req"
                if not req_dir.is_dir():
                    continue
                for rf in sorted(req_dir.glob("*.req.json")):
                    res_f = rf.with_name(rf.name.replace(".req.json", ".res.json"))
                    if res_f.exists():
                        continue
                    try:
                        payload = json.loads(rf.read_text(encoding="utf-8"))
                        act = payload.get("action") or ""
                        body = payload.get("body") or {}
                        body["projId"] = p["id"]
                        out = internal_dispatch(act, body)
                    except (Bad, studio.Problem, learn.Bad) as e:
                        out = {"ok": False, "error": str(e)}
                    except Exception as e:
                        out = {"ok": False, "error": repr(e)}
                    _dump(res_f, out)
                    rf.unlink(missing_ok=True)
        except Exception:
            pass
        time.sleep(1.5)


# ───────── HTTP 服务处理器（按子域名隔离 Origin） ─────────

_HOST_RE = re.compile(r"^(sample|p[0-9a-f]{8,16})\.localhost(?::(\d+))?$", re.I)


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _csp_headers(self):
        self.send_header("Content-Security-Policy", f"frame-ancestors 'self' http://127.0.0.1:{CCDESK_PORT} http://localhost:{CCDESK_PORT}")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Accept-Ranges", "bytes")

    def _reply_bytes(self, data: bytes, ctype: str, code: int = 200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self._csp_headers()
        self.end_headers()
        try:
            self.wfile.write(data)
        except ConnectionError:
            pass

    def _reply_json(self, obj, code: int = 200):
        self._reply_bytes(json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", code)

    def _is_internal(self) -> bool:
        tok = self.headers.get("X-Studio-Token") or ""
        return bool(tok) and secrets.compare_digest(tok, TOKEN)

    def _project_from_host(self) -> tuple[str, str]:
        host = (self.headers.get("Host") or "").strip().lower()
        m = _HOST_RE.match(host)
        if not m:
            raise Bad("只允许通过项目隔离域名访问", 403)
        pid = m.group(1)
        expected_origin = f"http://{pid}.localhost:{PORT}"
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() != expected_origin:
            raise Bad("跨域写操作被拒绝", 403)
        return pid, expected_origin

    def _serve_file(self, p: Path):
        if not p.is_file():
            return self._reply_json({"error": "文件不存在"}, 404)
        if p.name.lower() == "fxlib.html":
            panel = _clean_fxlib(p.read_text(encoding="utf-8", errors="replace"))
            return self._reply_bytes(panel.encode("utf-8"), "text/html; charset=utf-8")
        ctype = TYPES.get(p.suffix.lower(), "application/octet-stream")
        size = p.stat().st_size
        rng = self.headers.get("Range")
        if rng:
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", rng)
            if not m or not any(m.groups()):
                return self._reply_json({"error": "无效的 Range"}, 400)
            a_s, b_s = m.groups()
            if a_s:
                a = int(a_s)
                b = min(int(b_s) if b_s else size - 1, size - 1)
            else:
                a = max(0, size - int(b_s))
                b = size - 1
            if a > b or a >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self._csp_headers()
                self.end_headers()
                return
            rem = b - a + 1
            self.send_response(206)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            self.send_header("Content-Length", str(rem))
            self._csp_headers()
            self.end_headers()
            try:
                with p.open("rb") as f:
                    f.seek(a)
                    while rem > 0:
                        chunk = f.read(min(rem, 1024 * 1024))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        rem -= len(chunk)
            except ConnectionError:
                pass
            return

        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self._csp_headers()
        self.end_headers()
        try:
            with p.open("rb") as f:
                while chunk := f.read(1024 * 1024):
                    self.wfile.write(chunk)
        except ConnectionError:
            pass

    def _resolve_studio_asset(self, rec: dict, eng: Path, rel: str, snap: str) -> Path | None:
        """明确的三层静态文件映射（不模糊回退）。"""
        if not rel or any(part.startswith(".") for part in Path(rel).parts):
            return None
        # 导出快照优先：冻结所有底稿代码，避免导出期间被 AI 改动造成分裂
        if snap and re.fullmatch(r"\d{8}-\d{6}(?:-[0-9a-f]+)?", snap):
            sp = eng / ".export" / snap / rel
            if sp.is_file():
                return sp
        # 老项目：前端原样使用项目自带文件，确保画面一像素不差
        if studio.own_ui(rec):
            try:
                cand = sysutil.safe_subpath(eng, rel)
                if cand.is_file():
                    return cand
            except ValueError:
                return None
            # 老项目缺 hd.js / theme.js 时补公共版
            if rel == "hd.js":
                return STUDIO_CORE_DIR / studio.CORE_DEFAULT / "hd.js"
            if rel == "theme.js":
                return STUDIO_UI_DIR / "theme.js"
            return None

        # 新项目：三层严格分流
        core_ver = rec.get("coreVersion") or studio.CORE_OLD
        core_dir = STUDIO_CORE_DIR / core_ver
        if rel in UI_FILES:
            return STUDIO_UI_DIR / rel
        if rel in CORE_FILES:
            return core_dir / rel
        if rel.startswith("lib/"):
            try:
                f = sysutil.safe_subpath(core_dir, rel)
                # 实物花字的照片、字体和屏幕机器图体积大，留在规则文件夹里，按需去读
                if not f.is_file() and rel.startswith(("lib/material/", "lib/screens/")):
                    f = sysutil.safe_subpath(studio.rules_dir() / "02_代码工程模板" / "web", rel[4:])
                return f
            except ValueError:
                return None
        try:
            cand = sysutil.safe_subpath(eng, rel)
            if cand.is_file():
                return cand
        except ValueError:
            return None
        # 基础字体回退到本机规则字体库（不越界）
        if rel.startswith("fonts/") and "/" not in rel[6:]:
            bf = studio.rules_dir() / "02_代码工程模板" / "web" / "fonts" / rel[6:]
            if bf.is_file():
                return bf
        return None

    def do_GET(self):
        u = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        try:
            if u.path == "/_health":
                if not self._is_internal():
                    return self._reply_json({"error": "禁止访问"}, 403)
                return self._reply_json({
                    "ok": True,
                    "pid": os.getpid(),
                    "port": PORT,
                    "exporting": bool(_EX_ACTIVE),
                    "queueLen": len(_EX_QUEUE),
                })
            if u.path == "/_internal/status":
                if not self._is_internal():
                    return self._reply_json({"error": "禁止访问"}, 403)
                return self._reply_json(internal_dispatch("status", {}))

            pid, expected_origin = self._project_from_host()
            ctx = get_ctx(pid)
            rec, root, eng = ctx.paths()

            def _snap_id() -> str:
                s = q.get("snap") or ""
                if s:
                    return s
                ref = self.headers.get("Referer") or ""
                if ref.lower().startswith(expected_origin + "/studio/"):
                    rq = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(ref).query))
                    return rq.get("snap") or ""
                return ""

            if u.path in ("", "/"):
                self.send_response(302)
                self.send_header("Location", "/studio/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            # ── 分镜表路由 (/board/ 与 /board/api/*) ──
            if u.path == "/board":
                self.send_response(302)
                self.send_header("Location", "/board/" + (f"?{u.query}" if u.query else ""))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if u.path in ("/board/", "/board/index.html"):
                cur = (rec.get("board") or {}).get("current") or ""
                if not cur:
                    return self._reply_bytes(
                        b"<!doctype html><meta charset=utf-8><body style='font-family:sans-serif;padding:40px;color:#666'>\xe6\x9a\x82\xe6\x97\xa0\xe5\x88\x86\xe9\x95\x9c\xe8\xa1\xa8\xe3\x80\x82\xe8\xaf\xb7\xe5\x9c\xa8\xe8\xb4\x9f\xe8\xb4\xa3\xe5\xaf\xb9\xe8\xaf\x9d\xe9\x87\x8c\xe8\xae\xa9 AI \xe7\x94\x9f\xe6\x88\x90\xe7\xac\xac\xe4\xb8\x80\xe7\x89\x88\xe5\x88\x86\xe9\x95\x9c\xe8\xa1\xa8\xe3\x80\x82</body>",
                        "text/html; charset=utf-8",
                    )
                bp = sysutil.safe_subpath(root, cur)
                if not bp.is_file():
                    return self._reply_json({"error": "找不到当前分镜表文件"}, 404)
                raw = bp.read_text(encoding="utf-8", errors="replace")
                return self._reply_bytes(_rewrite_board_html(raw, q.get("readonly") == "1", q.get("ui") or ""), "text/html; charset=utf-8")
            if u.path == "/board/api/state":
                return self._reply_json(ctx.board_state())
            if u.path.startswith("/board/api/"):
                return self._reply_json({"error": "没有这个分镜接口"}, 404)

            # ── 剪辑工作台路由 (/studio/ 与 /studio/api/*) ──
            if u.path == "/studio":
                self.send_response(302)
                self.send_header("Location", "/studio/" + (f"?{u.query}" if u.query else ""))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if u.path.startswith("/studio/api/"):
                api_name = u.path[len("/studio/api/") :]
                if api_name == "state":
                    snap = _snap_id()
                    if not snap:
                        return self._reply_json(ctx.state())
                    need(bool(re.fullmatch(r"\d{8}-\d{6}(?:-[0-9a-f]+)?", snap)) and (eng / ".export" / snap / "edits.json").is_file(), "找不到导出快照")
                    return self._reply_json(json.loads((eng / ".export" / snap / "edits.json").read_text(encoding="utf-8")))
                if api_name == "history":
                    return self._reply_json(ctx.history_doc(q["id"]) if "id" in q else ctx.history())
                if api_name == "export":
                    return self._reply_json(ctx.ex)
                if api_name == "claude":
                    r = ctx.rec()
                    ob = None if r.get("isSample") else studio.project_outbox(pid)
                    return self._reply_json(dict(online=time.time() - ctx.listen[0] < 10, working=time.time() - ctx.listen[1] < 10, bound=bool(r.get("primarySid")), sample=bool(r.get("isSample")), outbox=ob, learn=ctx.learn_brief()))
                if api_name == "learn":
                    return self._reply_json(ctx.learn_state())
                if api_name == "bgm":
                    return self._reply_json(dict(list=media.bgm_list(eng)))
                if api_name == "exportdir":
                    return self._reply_json(ctx.exdir())
                if api_name == "outfile":
                    out = ctx.ex.get("out") or ""
                    need(out and out in {x["path"] for x in ctx.exports()} and Path(out).is_file(), "成片不在了", 404)
                    return self._serve_file(Path(out))
                if api_name == "exports":
                    return self._reply_json(ctx.exports())
                if api_name == "fonts":
                    return self._reply_json(ctx.fonts())
                if api_name == "fontfile":
                    fp = ctx.fontfile(q.get("f") or "")
                    return self._serve_file(fp)
                if api_name == "mix":
                    return self._reply_json(ctx.mix())
                if api_name == "watch":
                    return self._reply_json(ctx.watch_info())
                if api_name == "stale":
                    return self._reply_json(stale_check.check_stale(eng))
                if api_name == "meta":
                    pj = json.loads((eng / "project.json").read_text(encoding="utf-8"))
                    return self._reply_json(dict(
                        id=pid,
                        root=str(eng),
                        projectRoot=str(root),
                        title=pj.get("title") or rec["title"],
                        tracks=audio_mix.tracks(eng),
                        peaks=audio_mix.peaks(eng),
                    ))
                return self._reply_json({"error": "没有这个接口"}, 404)

            if u.path in ("/studio/", "/studio/index.html"):
                if studio.own_ui(rec) and (eng / "index.html").is_file():
                    raw = (eng / "index.html").read_text(encoding="utf-8", errors="replace")
                    # 给老项目也注入 4K 支持、隐藏独立昼夜按钮、并跟随 CCDesk 外观（不改动磁盘文件）
                    if "hd.js" not in raw:
                        raw = raw.replace("<head>", '<head><script src="hd.js"></script>', 1)
                    embed_sync = (
                        "<style>#look{display:none!important}</style>"
                        "<script>(function(){"
                        "const apply=m=>{if(m!=='light'&&m!=='dark')return;"
                        "if(typeof UI!=='undefined'&&UI.set)UI.set(m);else document.documentElement.dataset.ui=m;"
                        "window.player && player.refresh()};"
                        "const q=new URLSearchParams(location.search).get('ui');"
                        "if(q==='light'||q==='dark')apply(q);"
                        "addEventListener('message',e=>{if(!e.data||e.data.type!=='ccdesk-theme')return;"
                        "if(!/^http:\\/\\/(127\\.0\\.0\\.1|localhost)(:\\d+)?$/.test(e.origin))return;"
                        "apply(e.data.mode)});"
                        "})();</script>"
                    )
                    raw = raw.replace("</head>", embed_sync + "</head>", 1) if "</head>" in raw else (embed_sync + raw)
                    return self._reply_bytes(raw.encode("utf-8"), "text/html; charset=utf-8")
                return self._reply_bytes(_render_studio_html(rec, eng), "text/html; charset=utf-8")

            if u.path.startswith("/studio/"):
                rel = urllib.parse.unquote(u.path[len("/studio/") :]).lstrip("/")
                if rel == "fxlib.html":
                    if studio.own_ui(rec) and (eng / "fxlib.html").is_file():
                        return self._serve_file(eng / "fxlib.html")
                    return self._reply_bytes(_fxlib_for(rec), "text/html; charset=utf-8")
                if rel == "__local_hd_status__":
                    return self._reply_json({"mode": "project", "originals": []})
                # 检查 .local/media.json（仅允许指向项目根目录内的本地高清映射，防止越界）
                lm = eng / ".local" / "media.json"
                if lm.is_file():
                    try:
                        originals = json.loads(lm.read_text(encoding="utf-8"))
                        if rel in originals:
                            mp = Path(originals[rel])
                            mp = mp if mp.is_absolute() else (eng / mp)
                            mp = mp.resolve()
                            if (mp == root or root in mp.parents) and mp.is_file():
                                return self._serve_file(mp)
                    except (OSError, ValueError):
                        pass
                fp = self._resolve_studio_asset(rec, eng, rel, _snap_id())
                if not fp:
                    return self._reply_json({"error": "找不到文件"}, 404)
                return self._serve_file(fp)

            return self._reply_json({"error": "路径不存在"}, 404)
        except Bad as e:
            return self._reply_json(dict(error=str(e), **e.extra), e.code)
        except (studio.Problem, ValueError) as e:
            return self._reply_json({"error": str(e)}, getattr(e, "code", 400))
        except Exception as e:
            return self._reply_json({"error": f"服务出错：{e!r}"}, 500)

    def do_POST(self):
        u = urllib.parse.urlsplit(self.path)
        try:
            ctype = self.headers.get("Content-Type") or ""
            need(ctype.startswith("application/json"), "要用 JSON")
            n = int(self.headers.get("Content-Length") or 0)
            limit = 15_000_000 if u.path.endswith("/upload") else 8_000_000
            need(0 <= n <= limit, "内容太大")
            raw = self.rfile.read(n) if n else b"{}"
            try:
                b = json.loads(raw or b"{}")
            except ValueError:
                raise Bad("JSON 格式不对")
            need(isinstance(b, dict), "JSON 格式不对")

            # ── 内部控制接口（仅 CCDesk 主服务与 studio_cli.py 可用） ──
            if u.path.startswith("/_internal/"):
                if not self._is_internal():
                    raise Bad("禁止访问", 403)
                act = u.path[len("/_internal/") :]
                return self._reply_json(internal_dispatch(act, b))

            pid, expected_origin = self._project_from_host()
            origin = (self.headers.get("Origin") or "").lower()
            if origin != expected_origin and not self._is_internal():
                raise Bad("缺少合法 Origin", 403)
            ctx = get_ctx(pid)

            # ── 分镜表写接口 ──
            if u.path.startswith("/board/api/"):
                sub = u.path[len("/board/api/") :]
                return self._reply_json(ctx.board_act(sub, b))

            # ── 剪辑工作台写接口 ──
            if u.path.startswith("/studio/api/"):
                sub = u.path[len("/studio/api/") :]
                if sub == "save":
                    return self._reply_json(ctx.save(b))
                if sub == "listen":
                    ctx.listen[1 if b.get("work") else 0] = 0.0 if b.get("stop") else time.time()
                    return self._reply_json(dict(ok=True))
                if sub == "upload":
                    return self._reply_json(ctx.upload(b))
                if sub == "bgm":
                    return self._reply_json(ctx.bgm(b))
                if sub == "learn":
                    return self._reply_json(ctx.learn_act(b))
                if sub == "revert":
                    return self._reply_json(ctx.revert(str(b.get("id") or ""), b.get("dry") is True, "all" if b.get("mode") == "all" else "one", str(b.get("sig") or ""), b.get("pick") if isinstance(b.get("pick"), list) else None))
                if sub == "resend":
                    return self._reply_json(studio.retry_outbox(pid, "studio"))
                if sub == "font":
                    return self._reply_json(ctx.font_use(b))
                if sub == "checkpoint":
                    name = b.get("name")
                    need(isinstance(name, str) and 0 < len(name.strip()) <= 60, "存档要起个名字")
                    with ctx.lock:
                        return self._reply_json(dict(id=ctx.snapshot(ctx.state(), name.strip(), include_code=True)))
                if sub == "export":
                    return self._reply_json(enqueue_export(ctx, b))
                if sub == "export/cancel":
                    return self._reply_json(cancel_export(ctx))
                if sub == "exportdir":
                    if b.get("default"):
                        ctx.exset(dir="")
                        return self._reply_json(ctx.exdir())
                    return self._reply_json(ctx.pick_dir())
                if sub == "reveal":
                    if b.get("dir"):
                        e = ctx.exdir()
                        need(e["ok"], "这个文件夹打不开")
                        sysutil.show(e["path"])
                        return self._reply_json(dict(ok=True))
                    npath = b.get("path")
                    allowed = {x["path"] for x in ctx.exports()}
                    target = Path(npath if isinstance(npath, str) and npath in allowed else ctx.ex.get("out") or ctx.exdir()["path"])
                    need(target.exists(), "文件不在了")
                    sysutil.reveal(target)
                    return self._reply_json(dict(ok=True))
                raise Bad("没有这个接口", 404)

            raise Bad("路径不存在", 404)
        except Bad as e:
            return self._reply_json(dict(error=str(e), **e.extra), e.code)
        except (studio.Problem, ValueError) as e:
            return self._reply_json({"error": str(e)}, getattr(e, "code", 400))
        except Exception as e:
            return self._reply_json({"error": f"服务出错：{e!r}"}, 500)


def main():
    http.server.ThreadingHTTPServer.request_queue_size = 256
    if sysutil.WIN:
        http.server.ThreadingHTTPServer.allow_reuse_address = False
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    meta_path = studio.srv_meta_path()
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(
        json.dumps({"pid": os.getpid(), "port": PORT, "token": TOKEN, "startedAt": time.time()}, indent=2),
        encoding="utf-8",
    )
    if not sysutil.WIN:
        os.chmod(meta_path, 0o600)

    threading.Thread(target=_export_worker, daemon=True, name="studio-export-queue").start()
    threading.Thread(target=_sandbox_req_worker, daemon=True, name="studio-sandbox-req").start()

    def _bye(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _bye)
    print(f"CCDesk Studio preview daemon listening on 127.0.0.1:{PORT}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        with _CTXS_LOCK:
            for ctx in _CTXS.values():
                if ctx.proc and ctx.proc.poll() is None:
                    sysutil.stop_pid(ctx.proc.pid)
        srv.server_close()


if __name__ == "__main__":
    main()
