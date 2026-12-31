"""CCDesk 原生剪辑工作台控制面：项目管理、阶段状态机、对话绑定、发件箱队列、独立预览守护进程调度。仅用标准库。"""
import base64
import functools
import hashlib
import json
from html.parser import HTMLParser
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from studio_kit.tools import media, stale_check, sysutil

HERE = Path(__file__).resolve().parent
HOME = Path.home()
STUDIO_DIR = HERE / "studio_kit"
CORE_DEFAULT = "v2"      # 新建项目用的引擎
CORE_OLD = "v1"          # 没登记版本的老项目按它算，画面才不会变
PHASES = ("prep", "board", "edit", "done")
PHASE_LABELS = {
    "prep": "准备素材",
    "board": "① 分镜",
    "edit": "② 精剪",
    "done": "已交付",
}

DEFAULT_RULES_DIR = HOME / "Documents" / "规则与沉淀"
DEFAULT_PREVIEW_PORT = int(os.environ.get("CS_STUDIO_PORT", "47824"))
OUTBOX_ACK_TIMEOUT = 120.0  # 2 分钟未接单提示用户

_lock = threading.RLock()
_daemon_lock = threading.Lock()
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_dispatch_cb = None  # 由 server.py 注入：fn(sid, text) -> (ok: bool, err: str)
_idle_cb = None  # 由 server.py 注入：fn(sid) -> (idle: bool, reason: str)
_chat_meta_cb = None  # 由 server.py 注入：fn(sid) -> dict | None
_draft_sids: dict[str, float] = {}  # 前端上报「当前输入框有草稿」的 sid -> timestamp


class Problem(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.code = code


def db_path() -> Path:
    return Path(os.environ["CS_STUDIO_DB"]) if os.environ.get("CS_STUDIO_DB") else (HERE / "studio.json")


def srv_meta_path() -> Path:
    return Path(os.environ["CS_STUDIO_SRV_META"]) if os.environ.get("CS_STUDIO_SRV_META") else (HERE / "studio_srv.json")


def _dump(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    sysutil.atomic_replace(tmp, path)


def _load_db() -> dict:
    p = db_path()
    base = {
        "version": 1,
        "rulesDir": str(DEFAULT_RULES_DIR),
        "projects": {},
        "outbox": [],
    }
    if not p.is_file():
        return base
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            base.update(raw)
            base.setdefault("projects", {})
            base.setdefault("outbox", [])
    except (OSError, ValueError):
        pass
    return base


def _save_db(db: dict) -> None:
    _dump(db_path(), db)


def rules_dir() -> Path:
    with _lock:
        d = _load_db().get("rulesDir") or str(DEFAULT_RULES_DIR)
    return Path(d).expanduser()


def set_rules_dir(path: str) -> str:
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        raise Problem("找不到这个规则目录")
    with _lock:
        db = _load_db()
        db["rulesDir"] = str(p)
        _save_db(db)
    return str(p)


def configure(dispatch_cb=None, idle_cb=None, chat_meta_cb=None) -> None:
    """由 server.py 注入 CCDesk 对话能力，避免循环依赖。"""
    global _dispatch_cb, _idle_cb, _chat_meta_cb
    _dispatch_cb = dispatch_cb
    _idle_cb = idle_cb
    _chat_meta_cb = chat_meta_cb


def report_draft(sid: str, has_draft: bool) -> None:
    """前端上报用户是否在某个对话的输入框里留有草稿，避免自动派单清掉草稿。"""
    if not sid:
        return
    with _lock:
        if has_draft:
            _draft_sids[sid] = time.time()
        else:
            _draft_sids.pop(sid, None)


def has_active_draft(sid: str) -> bool:
    with _lock:
        ts = _draft_sids.get(sid, 0.0)
        if ts and time.time() - ts < 30.0:
            return True
        _draft_sids.pop(sid, None)
        return False


def _new_id() -> str:
    return "p" + secrets.token_hex(5)


def _valid_id(pid: str) -> bool:
    return pid == "sample" or bool(re.fullmatch(r"p[0-9a-f]{8,16}", str(pid or "")))


def _project_manifest_path(root: Path) -> Path:
    return root / "视频项目.json"


def _read_manifest(root: Path) -> dict | None:
    mf = _project_manifest_path(root)
    if not mf.is_file():
        return None
    try:
        d = json.loads(mf.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def _write_manifest(root: Path, rec: dict) -> None:
    """仅写公开的、相对路径的项目元数据；不写对话 ID 等本机隐私。"""
    data = {
        "id": rec["id"],
        "title": rec["title"],
        "phase": rec["phase"],
        "engine": rec.get("engineRel") or "工程",
        "coreVersion": rec.get("coreVersion") or CORE_OLD,
        "legacy": bool(rec.get("legacy")),
        "board": rec.get("board") or {"current": "", "all": []},
        "outputs": rec.get("outputs") or [],
        "createdAt": rec.get("createdAt") or time.time(),
        "updatedAt": time.time(),
    }
    _dump(_project_manifest_path(root), data)


def _find_boards(root: Path, engine_dir: Path) -> list[str]:
    """在项目根目录和工程目录内寻找分镜表 HTML（返回相对 root 的路径，按修改时间倒序）。"""
    found = []
    seen = set()
    for base in (root, engine_dir):
        if not base.is_dir():
            continue
        for f in base.glob("分镜表*.html"):
            try:
                rp = f.resolve()
                if rp in seen:
                    continue
                seen.add(rp)
                rel = rp.relative_to(root.resolve()).as_posix()
                found.append((f.stat().st_mtime, rel))
            except (OSError, ValueError):
                pass
    found.sort(key=lambda x: x[0], reverse=True)
    return [rel for _, rel in found]


def _sample_cache_dir() -> Path:
    """CCDesk 专属示例沙盒目录：复制一份样表独立运行，绝不修改用户原 规则与沉淀/样表_分镜表和播放器。"""
    return db_path().resolve().parent / ".studio_sample"


def sample_record() -> dict | None:
    """内置示例/样表记录（独立沙盒副本，不入正式项目清单，不绑定对话，不污染原版样表）。"""
    src_yb = rules_dir() / "样表_分镜表和播放器"
    if not (src_yb / "播放器" / "project.json").is_file():
        return None
    cache_yb = _sample_cache_dir()
    eng = cache_yb / "播放器"
    if not (eng / "project.json").is_file():
        with _lock:
            if not (eng / "project.json").is_file():
                tmp_dst = cache_yb.with_name(f".studio_sample.tmp.{os.getpid()}")
                if tmp_dst.exists():
                    shutil.rmtree(tmp_dst, ignore_errors=True)
                shutil.copytree(
                    src_yb,
                    tmp_dst,
                    ignore=shutil.ignore_patterns("__pycache__", ".DS_Store", ".export", "mixes"),
                )
                if cache_yb.exists():
                    shutil.rmtree(cache_yb, ignore_errors=True)
                shutil.move(str(tmp_dst), str(cache_yb))
    boards = _find_boards(cache_yb, eng)
    return {
        "id": "sample",
        "title": "示例 · 重返月球",
        "root": str(cache_yb.resolve()),
        "engineRel": "播放器",
        "engineDir": str(eng.resolve()),
        "phase": "edit",
        "coreVersion": CORE_DEFAULT,
        "legacy": True,
        "isSample": True,
        "board": {"current": boards[0] if boards else "", "all": boards},
        "outputs": [],
        "primarySid": "",
        "linkedSids": [],
    }


def _export_mark(eng: Path) -> str:
    """最近一次导出视频的记号；没导出过是空。只截图、导声音不算。"""
    v = [f for f in _items(_mobile_json(eng, "导出位置.json").get("files")) if _text(f).lower().endswith((".mp4", ".mov"))]
    return f"{len(v)}|{v[-1]}" if v else ""


def _phase_now(rec: dict, phase: str, eng: Path) -> str:
    """只要导出过视频就算已交付（用户 2026-12-30 定）。交付后又点“重新精剪”的，等下次导出再算。"""
    mark = _export_mark(eng)
    return "done" if mark and mark != rec.get("exportMark") else phase


def resolve_project(proj_id: str) -> dict:
    """解析项目完整记录（包含绝对 root / engineDir），并同步读取视频项目.json。"""
    if proj_id == "sample":
        s = sample_record()
        if not s:
            raise Problem("找不到样表工程（请检查规则与沉淀目录）", 404)
        return s
    with _lock:
        db = _load_db()
        rec = db["projects"].get(proj_id)
        if not rec:
            raise Problem("找不到这个剪辑项目", 404)
        rec = dict(rec)
    root = Path(rec["root"]).expanduser().resolve()
    mf = _read_manifest(root)
    # 同一个文件夹里可能有两个工程：登记文件写的是另一个项目时不采用，否则会打开别人的工程
    if mf and mf.get("id") != proj_id and _valid_id(mf.get("id") or ""):
        mf = None
    if mf:
        rec["title"] = mf.get("title") or rec.get("title") or root.name
        if mf.get("phase") in PHASES:
            rec["phase"] = mf["phase"]
        rec["engineRel"] = mf.get("engine") or rec.get("engineRel") or "工程"
        rec["coreVersion"] = mf.get("coreVersion") or rec.get("coreVersion") or CORE_OLD
        rec["legacy"] = bool(mf.get("legacy", rec.get("legacy")))
        if isinstance(mf.get("board"), dict):
            rec["board"] = mf["board"]
        if isinstance(mf.get("outputs"), list):
            rec["outputs"] = mf["outputs"]
    engine_rel = rec.get("engineRel") or "."
    engine_dir = (root if engine_rel in (".", "") else (root / engine_rel)).resolve()
    rec["root"] = str(root)
    rec["engineDir"] = str(engine_dir)
    rec["missing"] = not root.is_dir() or not engine_dir.is_dir()
    # 自动补充最新发现的分镜表
    if not rec["missing"]:
        boards = _find_boards(root, engine_dir)
        b = dict(rec.get("board") or {"current": "", "all": []})
        cur = b.get("current") or ""
        if cur and not (root / cur).is_file():
            cur = ""
        merged = list(dict.fromkeys([*([cur] if cur else []), *boards, *(x for x in (b.get("all") or []) if (root / x).is_file())]))
        b["all"] = merged
        b["current"] = cur or (merged[0] if merged else "")
        rec["board"] = b
    if not rec["missing"]:
        rec["phase"] = _phase_now(rec, rec["phase"], Path(rec["engineDir"]))
    return rec


def _blank_engine_files(engine_dir: Path, title: str) -> None:
    """创建最精简的新项目工程差异文件（不复制公共引擎脚本）。"""
    for sub in ("media", "audio", "assets", "fonts", "历史", "标记"):
        (engine_dir / sub).mkdir(parents=True, exist_ok=True)
    proj = {
        "title": title,
        "fps": 30,
        "audio": "",
        "sources": {},
        "images": [],
        "shots": [
            {"i": 1, "start": 0.0, "end": 3.0, "text": "开场镜头（待 AI 写入）"}
        ],
        "scripts": [],
        "coreVersion": CORE_DEFAULT,
    }
    (engine_dir / "project.json").write_text(json.dumps(proj, ensure_ascii=False, indent=2), encoding="utf-8")
    data = {"title": title, "DUR": 3.0, "FPS": 30, "PRE": 0, "EV": {}, "audio": "", "shots": proj["shots"], "subs": []}
    (engine_dir / "data.js").write_text("const D = " + json.dumps(data, ensure_ascii=False, indent=2) + ";\n", encoding="utf-8")
    (engine_dir / "sources.js").write_text("window.VSRC = {};\n", encoding="utf-8")
    (engine_dir / "assets.js").write_text("window.ASSETS = [];\n", encoding="utf-8")
    (engine_dir / "audio.json").write_text(json.dumps({"tracks": []}, ensure_ascii=False, indent=2), encoding="utf-8")
    (engine_dir / "scenes.js").write_text(
        "// 本期镜头脚本（由 AI 生成与维护）\n"
        "VIS[1] = (ctx, t) => {\n"
        "  ctx.fillStyle = PAL.dark || '#111318';\n"
        "  ctx.fillRect(0, 0, W, H);\n"
        "  ctx.fillStyle = PAL.text || '#f4f4f6';\n"
        "  ctx.font = 'bold 64px sans-serif';\n"
        "  ctx.textAlign = 'center';\n"
        "  ctx.fillText(TX('" + title.replace("\\", "\\\\").replace("'", "\\'") + "', 1), 960, 520);\n"
        "  ctx.fillStyle = PAL.muted || '#9ca3af';\n"
        "  ctx.font = '32px sans-serif';\n"
        "  ctx.fillText('第一步：让 AI 读取素材并生成分镜表', 960, 600);\n"
        "};\n"
        "window.OWNFX = [];\n",
        encoding="utf-8",
    )
    (engine_dir / "进度.md").write_text(
        f"# {title}\n\n- 当前阶段：准备素材\n- 下一步：确认口播与素材位置，生成第一版分镜表\n",
        encoding="utf-8",
    )


def _check_material_dir(dir_path: str) -> Path:
    if not dir_path or not isinstance(dir_path, str):
        raise Problem("请选择备好素材的文件夹")
    root = Path(dir_path).expanduser().resolve()
    if not root.is_dir():
        raise Problem("找不到这个文件夹")
    if root == HERE or HERE in root.parents:
        raise Problem("项目目录不能放在 CCDesk 程序目录里")
    if root in {HOME, Path(root.anchor), *(HOME / x for x in ("Desktop", "Documents", "Downloads", "Movies", "Music", "Pictures"))}:
        raise Problem("这个范围太大了，请选这一期单独的素材文件夹")
    return root


def inspect_dir(dir_path: str) -> dict:
    """选好文件夹后先看一眼：有哪些素材、是不是已经建过工程。只读。"""
    root = _check_material_dir(dir_path)
    with _lock:
        db = _load_db()
    known = next((k for k, v in db["projects"].items() if Path(v["root"]).expanduser().resolve() == root), "")
    has = (root / "视频项目.json").is_file() or (root / "工程" / "project.json").is_file() or (root / "project.json").is_file() and (root / "scenes.js").is_file()
    return {"path": str(root), "name": media.nfc(root.name), "known": known, "hasProject": has, "found": media.scan(root)}


def create_inplace(dir_path: str, title: str, bgm=None, agent: str = "", bind_sid: str = "") -> dict:
    """直接用已备好素材的文件夹开工：不复制、不改动素材，只在里面新建“工程”文件夹。"""
    title = (title or "").strip()
    if not title or len(title) > 80:
        raise Problem("请填写 1–80 字的项目名称")
    info = inspect_dir(dir_path)
    root = Path(info["path"])
    if info["known"]:
        raise Problem("这个文件夹已经在项目列表里了，直接打开就行")
    if info["hasProject"]:
        raise Problem("这个文件夹里已经有剪辑工程了，请用“导入已有项目”")
    eng = root / "工程"
    if eng.exists() and (not eng.is_dir() or any(eng.iterdir())):
        raise Problem("里面已经有一个“工程”文件夹，为了不覆盖它，请先改名或换个文件夹")
    paths = [str(x) for x in (bgm or [])]
    try:
        for x in paths:
            media.describe(x)
    except ValueError as e:
        raise Problem(str(e))
    eng.mkdir(exist_ok=True)
    _blank_engine_files(eng, title)
    if paths:
        media.bgm_add(eng, paths)
    now, pid = time.time(), _new_id()
    rec = {
        "id": pid, "title": title, "root": str(root), "engineRel": "工程", "phase": "prep",
        "coreVersion": CORE_DEFAULT, "legacy": False, "board": {"current": "", "all": []}, "outputs": [],
        "createdAt": now, "addedAt": now, "primarySid": bind_sid or "", "linkedSids": [bind_sid] if bind_sid else [],
        "phaseRequest": None, "agentKind": str(agent or "")[:30],
    }
    _write_manifest(root, rec)
    with _lock:
        db = _load_db()
        db["projects"][pid] = rec
        _save_db(db)
    return project_summary(pid)


def materials(proj_id: str) -> dict:
    rec = resolve_project(proj_id)
    if rec["missing"]:
        raise Problem("项目目录不存在或已被移动")
    return {"found": media.scan(Path(rec["root"])), "bgm": media.bgm_list(Path(rec["engineDir"]))}


def board_example() -> Path:
    return rules_dir() / "样表_分镜表和播放器" / "播放器" / "分镜.json"


def kickoff_text(proj_id: str) -> str:
    """让 AI 出第一版分镜表的开工说明。"""
    rec = resolve_project(proj_id)
    cli = HERE / "studio_cli.py"
    songs = "，再到".join(f"《{b['name']}》" for b in media.bgm_list(Path(rec["engineDir"])))
    return (
        f"请负责剪辑项目「{rec['title']}」（ID: {rec['id']}），先出第一版分镜表。\n"
        f"素材文件夹：{rec['root']}（原始素材不要移动、改名或改动，工程文件都放在里面的“工程”文件夹）\n"
        + (f"配乐按这个顺序用：{songs}，每首在哪里切换按内容定，引用原文件，不要复制\n" if songs else "")
        + f"先运行下面的命令读取剪辑规则位置、素材和配乐说明，再开始：\npython3 \"{cli}\" take {rec['id']}\n"
        "分镜表一律用默认版式（和“分镜表-样表.html”一样），不要自己另写 HTML：先写 工程/分镜.json，再运行下面的命令，它会截画面、套版式、编版本号，并直接显示到 CCDesk：\n"
        f"python3 \"{cli}\" storyboard {rec['id']} \"{Path(rec['engineDir']) / '分镜.json'}\"\n"
        f"分镜.json 的写法照这个例子：{board_example()}\n"
        "做完停下来等我确认，不要直接进入精剪。"
    )


def wake_text(proj_id: str) -> str:
    rec = resolve_project(proj_id)
    with _lock:
        L = [x for x in _load_db()["outbox"] if x["projId"] == proj_id and x["status"] in ("queued", "sent", "failed")]
    n = sum(int(x.get("count") or 0) for x in L if x["channel"] != "learn")
    cli = HERE / "studio_cli.py"
    return f"请负责剪辑项目「{rec['title']}」（ID: {proj_id}，目录：{rec['root']}）" + (f"，有 {n} 条新的修改要求" if n else "") + f"。\n请先运行接单命令读取完整上下文和要求：\npython3 \"{cli}\" take {proj_id}"


def drop_outbox(proj_id: str, channel: str) -> None:
    """用户取消或重新发起时，把这个频道没办完的旧提醒清掉。"""
    with _lock:
        db = _load_db()
        left = [x for x in db["outbox"] if not (x["projId"] == proj_id and x["channel"] == channel and x["status"] in ("queued", "sent", "failed"))]
        if len(left) != len(db["outbox"]):
            db["outbox"] = left
            _save_db(db)


def mark_handed(proj_id: str) -> None:
    """新开的对话第一句话已经带上接单命令，排队中的提醒不用再发一遍；没接单仍会按超时提示。"""
    with _lock:
        db = _load_db()
        for x in db["outbox"]:
            if x["projId"] == proj_id and x["status"] == "queued":
                x.update(status="sent", dispatchedAt=time.time(), lastError="")
        _save_db(db)


def create_project(dir_path: str, title: str, from_sample: bool = False, bind_sid: str = "") -> dict:
    """创建标准视频项目目录：根目录放 视频项目.json、素材/、分镜表，子目录 工程/ 放差异文件。"""
    title = (title or "").strip()
    if not title or len(title) > 80:
        raise Problem("请填写 1–80 字的项目名称")
    if not dir_path or not isinstance(dir_path, str):
        raise Problem("请选择项目存放文件夹")
    root = Path(dir_path).expanduser().resolve()
    if root == HERE or HERE in root.parents:
        raise Problem("项目目录不能放在 CCDesk 程序目录里")
    if root.exists() and any(root.iterdir()):
        # 如果用户选的是已有空目录以外的目录，在下面自动建以期名命名的子目录
        safe_name = re.sub(r'[/:\\*?"<>|\x00-\x1f]+', "_", title).strip(" ._") or "新视频项目"
        root = root / safe_name
        if root.exists() and any(root.iterdir()):
            raise Problem(f"目录已存在且非空：{root}")

    engine_dir = root / "工程"
    (root / "素材").mkdir(parents=True, exist_ok=True)
    engine_dir.mkdir(parents=True, exist_ok=True)

    pid = _new_id()
    board = {"current": "", "all": []}
    phase = "prep"
    if from_sample:
        src_sample = sample_record()
        if not src_sample:
            raise Problem("找不到样表工程，无法从样表新建")
        src_eng = Path(src_sample["engineDir"])
        # 只复制样表当期数据与素材，不复制公共引擎脚本
        data_items = (
            "media", "audio", "assets", "fonts",
            "project.json", "audio.json", "mix.m4a", "data.js", "sources.js", "assets.js", "scenes.js", "分镜.json", "进度.md",
        )
        for name in data_items:
            sp = src_eng / name
            dp = engine_dir / name
            if sp.is_dir():
                shutil.copytree(sp, dp, dirs_exist_ok=True)
            elif sp.is_file():
                shutil.copy2(sp, dp)
        for sub in ("历史", "标记"):
            (engine_dir / sub).mkdir(exist_ok=True)
        # 更新标题
        pf = engine_dir / "project.json"
        if pf.is_file():
            pj = json.loads(pf.read_text(encoding="utf-8"))
            pj["title"] = title
            pj["coreVersion"] = CORE_DEFAULT
            pf.write_text(json.dumps(pj, ensure_ascii=False, indent=2), encoding="utf-8")
        # 复制样表分镜表到项目根目录
        src_board = Path(src_sample["root"]) / "分镜表-样表.html"
        if src_board.is_file():
            bname = f"分镜表-{re.sub(r'[/:\\\\*?\"<>|\\s]+', '_', title)}_V1.html"
            shutil.copy2(src_board, root / bname)
            board = {"current": bname, "all": [bname]}
            phase = "board"
    else:
        _blank_engine_files(engine_dir, title)

    now = time.time()
    rec = {
        "id": pid,
        "title": title,
        "root": str(root),
        "engineRel": "工程",
        "phase": phase,
        "coreVersion": CORE_DEFAULT,
        "legacy": False,
        "board": board,
        "outputs": [],
        "createdAt": now,
        "addedAt": now,
        "primarySid": bind_sid or "",
        "linkedSids": [bind_sid] if bind_sid else [],
        "phaseRequest": None,
    }
    _write_manifest(root, rec)
    with _lock:
        db = _load_db()
        db["projects"][pid] = rec
        _save_db(db)
    return project_summary(pid)


def import_project(dir_path: str, title: str = "", bind_sid: str = "") -> dict:
    """导入已有项目（支持标准 视频项目.json 或老版工程目录；老项目原地登记，不搬不改）。"""
    if not dir_path or not isinstance(dir_path, str):
        raise Problem("请选择项目文件夹")
    p = Path(dir_path).expanduser().resolve()
    if not p.is_dir():
        raise Problem(f"找不到这个文件夹：{p}")

    # 检查是否已经登记过
    with _lock:
        db = _load_db()
        for existing_id, rec in db["projects"].items():
            er = Path(rec["root"]).expanduser().resolve()
            ee = (er / (rec.get("engineRel") or ".")).resolve()
            if p in (er, ee):
                return project_summary(existing_id)

    mf = _read_manifest(p)
    if mf:
        pid = mf.get("id") if _valid_id(mf.get("id", "")) and mf.get("id") != "sample" else _new_id()
        eng_rel = mf.get("engine") or "工程"
        if not (p / eng_rel / "project.json").is_file():
            raise Problem("视频项目.json 指向的工程目录缺少 project.json")
        now = time.time()
        rec = {
            "id": pid,
            "title": (title or mf.get("title") or p.name).strip(),
            "root": str(p),
            "engineRel": eng_rel,
            "phase": mf.get("phase") if mf.get("phase") in PHASES else "board",
            "coreVersion": mf.get("coreVersion") or CORE_OLD,
            "legacy": bool(mf.get("legacy")),
            "board": mf.get("board") or {"current": "", "all": []},
            "outputs": mf.get("outputs") or [],
            "createdAt": mf.get("createdAt") or now,
            "addedAt": now,
            "primarySid": bind_sid or "",
            "linkedSids": [bind_sid] if bind_sid else [],
            "phaseRequest": None,
        }
    else:
        # 老项目自动识别：p 本身是工程目录，或者 p 下面有含 project.json + scenes.js 的子目录
        engine_dir = None
        root = p
        if (p / "project.json").is_file() and (p / "scenes.js").is_file():
            engine_dir = p
            # 若父目录里有分镜表 HTML，自动把父目录当作项目根目录（如 即梦工作台/ + 剪辑工程_重做版_编辑器/）
            if list(p.parent.glob("分镜表*.html")):
                root = p.parent
        else:
            cands = [
                sub for sub in sorted(p.iterdir())
                if sub.is_dir() and (sub / "project.json").is_file() and (sub / "scenes.js").is_file()
            ]
            if len(cands) == 1:
                engine_dir = cands[0]
            elif len(cands) > 1:
                names = "、".join(c.name for c in cands[:5])
                raise Problem(f"这个文件夹下有多个剪辑工程（{names}），请直接选择具体的工程子文件夹")
        if not engine_dir:
            raise Problem("这个文件夹里没有找到剪辑工程（需要同时包含 project.json 和 scenes.js）")

        pj = {}
        try:
            pj = json.loads((engine_dir / "project.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        engine_rel = "." if engine_dir == root else engine_dir.relative_to(root).as_posix()
        boards = _find_boards(root, engine_dir)
        has_legacy_ui = (engine_dir / "index.html").is_file() and (engine_dir / "engine.js").is_file()
        pid = _new_id()
        now = time.time()
        rec = {
            "id": pid,
            "title": (title or pj.get("title") or engine_dir.name).strip(),
            "root": str(root),
            "engineRel": engine_rel,
            "phase": "edit",
            "coreVersion": pj.get("coreVersion") or CORE_OLD,
            "legacy": has_legacy_ui,
            "board": {"current": boards[0] if boards else "", "all": boards},
            "outputs": [],
            "createdAt": now,
            "addedAt": now,
            "primarySid": bind_sid or "",
            "linkedSids": [bind_sid] if bind_sid else [],
            "phaseRequest": None,
        }

    with _lock:
        db = _load_db()
        db["projects"][rec["id"]] = rec
        _save_db(db)
    return project_summary(rec["id"])


def scan_candidates(known_dirs: list[str] | tuple[str, ...]) -> list[dict]:
    """仅从已知 CCDesk 项目目录往下浅扫 2 层，找出尚未登记的剪辑工程候选。"""
    with _lock:
        db = _load_db()
        existing_engines = set()
        for rec in db["projects"].values():
            r = Path(rec["root"]).expanduser().resolve()
            e = (r / (rec.get("engineRel") or ".")).resolve()
            existing_engines.add(str(e))
    yb = (rules_dir() / "样表_分镜表和播放器").resolve()
    out = []
    seen = set()

    def inspect(d: Path, depth: int):
        if depth > 2 or not d.is_dir():
            return
        try:
            rp = d.resolve()
        except OSError:
            return
        if rp == yb or yb in rp.parents or rp == HERE or HERE in rp.parents:
            return
        if d.name.startswith(".") or d.name in ("node_modules", "__pycache__", ".git", "Library", "历史", "标记", ".export", "mixes"):
            return
        if (d / "serve.py").is_file() and (d / "project.json").is_file() and (d / "scenes.js").is_file():
            key = str(rp)
            if key not in existing_engines and key not in seen:
                seen.add(key)
                title = d.name
                try:
                    title = json.loads((d / "project.json").read_text(encoding="utf-8")).get("title") or title
                except (OSError, ValueError):
                    pass
                out.append({"path": key, "title": title, "hasBoard": bool(list(d.parent.glob("分镜表*.html")) or list(d.glob("分镜表*.html")))})
            return
        try:
            children = list(d.iterdir())
        except OSError:
            return
        for c in children[:60]:
            if c.is_dir():
                inspect(c, depth + 1)

    for raw in known_dirs:
        if not raw or raw in ("~", str(HOME), "/"):
            continue
        p = Path(raw).expanduser()
        if p.is_dir():
            inspect(p, 0)
    out.sort(key=lambda x: x["title"])
    return out[:40]


def remove_project(proj_id: str) -> dict:
    """只从 CCDesk 索引移除，绝不删除磁盘文件。"""
    if proj_id == "sample":
        raise Problem("示例样表不能移除")
    with _lock:
        db = _load_db()
        if proj_id not in db["projects"]:
            raise Problem("找不到这个项目", 404)
        db["projects"].pop(proj_id, None)
        db["outbox"] = [x for x in db["outbox"] if x.get("projId") != proj_id]
        _save_db(db)
    return {"ok": True}


def set_phase(proj_id: str, phase: str) -> dict:
    """用户推进或切换项目阶段。从 edit 退回 board 时自动存档并返回失效修改检查结果。"""
    if proj_id == "sample":
        raise Problem("示例样表不能修改阶段")
    if phase not in PHASES:
        raise Problem("阶段值不对")
    rec = resolve_project(proj_id)
    prev = rec["phase"]
    checkpoint_id = ""
    stale = None
    if prev in ("edit", "done") and phase == "board" and not rec["missing"]:
        try:
            r = daemon_request("POST", "/_internal/checkpoint", {"projId": proj_id, "name": "退回分镜前自动存档"})
            checkpoint_id = r.get("id", "")
        except Problem:
            pass
    if phase in ("edit", "board") and not rec["missing"]:
        stale = stale_check.check_stale(Path(rec["engineDir"]))
    with _lock:
        db = _load_db()
        cur = db["projects"].get(proj_id)
        if not cur:
            raise Problem("找不到这个项目", 404)
        cur["phase"] = phase
        cur["phaseRequest"] = None
        if not rec["missing"]:
            cur["exportMark"] = _export_mark(Path(rec["engineDir"]))
        if not cur.get("legacy") and Path(cur["root"]).is_dir():
            _write_manifest(Path(cur["root"]), cur)
        _save_db(db)
    return {
        "project": project_summary(proj_id),
        "checkpoint": checkpoint_id,
        "stale": stale,
    }


def request_phase(proj_id: str, phase: str, note: str = "") -> dict:
    """AI 申请进入下一阶段（绝不自动切换，由用户在界面确认）。"""
    if proj_id == "sample" or phase not in PHASES:
        raise Problem("无效的阶段申请")
    with _lock:
        db = _load_db()
        cur = db["projects"].get(proj_id)
        if not cur:
            raise Problem("找不到这个项目", 404)
        cur["phaseRequest"] = {"phase": phase, "note": (note or "")[:300], "at": time.time()}
        _save_db(db)
    return {"ok": True, "phaseRequest": cur["phaseRequest"]}


def bind_chat(proj_id: str, sid: str, primary: bool = True) -> dict:
    if proj_id == "sample":
        raise Problem("示例样表不绑定对话")
    sid = (sid or "").strip()
    with _lock:
        db = _load_db()
        cur = db["projects"].get(proj_id)
        if not cur:
            raise Problem("找不到这个项目", 404)
        linked = list(cur.get("linkedSids") or [])
        if sid:
            if sid not in linked:
                linked.append(sid)
            if primary:
                cur["primarySid"] = sid
        else:
            if primary:
                cur["primarySid"] = ""
        cur["linkedSids"] = linked
        _save_db(db)
    return project_summary(proj_id)


def is_std_board(f: Path) -> bool:
    """是不是默认版式的分镜表（用户 2026-12-30 定：都用“分镜表-样表.html”那套，由 make_storyboard.py 出）。"""
    try:
        s = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return all(f'<script id="{k}" type="application/json">' in s for k in ("data", "picker"))


def next_board(rec: dict) -> tuple[str, Path]:
    """下一版分镜表的版本号和文件，旧版都留着。"""
    root, name = Path(rec["root"]), re.sub(r'[/:\\*?"<>|\s]+', "_", rec["title"]).strip("_") or "未命名"
    n = max([int(m[1]) for f in _find_boards(root, Path(rec["engineDir"])) if (m := re.search(r"_V(\d+)\.html$", f))], default=0) + 1
    return f"V{n}", root / f"分镜表-{name}_V{n}.html"


def select_board(proj_id: str, rel_html: str) -> dict:
    rec = resolve_project(proj_id)
    if rec["missing"]:
        raise Problem("项目目录不存在")
    root = Path(rec["root"])
    p = sysutil.safe_subpath(root, rel_html)
    if not p.is_file() or p.suffix.lower() != ".html":
        raise Problem("找不到这张分镜表")
    rel = p.relative_to(root).as_posix()
    with _lock:
        db = _load_db()
        cur = db["projects"].get(proj_id)
        if not cur:
            raise Problem("找不到这个项目", 404)
        b = dict(cur.get("board") or {"current": "", "all": []})
        b["current"] = rel
        if rel not in b["all"]:
            b["all"] = [rel, *b["all"]]
        cur["board"] = b
        if not cur.get("legacy") and root.is_dir():
            _write_manifest(root, cur)
        _save_db(db)
    return project_summary(proj_id)


# ───────── 发件箱（Outbox）：落盘队列 + 安全派单 + 接单确认 ─────────

def enqueue_outbox(proj_id: str, channel: str, count: int, source: str = "user") -> dict:
    """用户提交分镜或标记后写入持久化发件箱；同项目同频道未发送项自动合并。"""
    if proj_id == "sample" or channel not in ("board", "studio", "learn"):
        return {"ok": False}
    now = time.time()
    with _lock:
        db = _load_db()
        rec = db["projects"].get(proj_id)
        if not rec:
            return {"ok": False}
        sid = rec.get("primarySid") or ""
        outbox = db["outbox"]
        existing = next(
            (x for x in outbox if x["projId"] == proj_id and x["channel"] == channel and x["status"] in ("queued", "sent")),
            None,
        )
        if existing:
            existing["count"] = int(count) + int(existing.get("count", 0))      # 传进来的是这次新增的条数，要累加
            existing["updatedAt"] = now
            existing["source"] = source
            existing["sid"] = sid
            if existing["status"] == "sent":
                # 已有新提交，重置回 queued 再投递
                existing["status"] = "queued"
                existing["dispatchedAt"] = 0.0
            item = existing
        else:
            item = {
                "id": "ob_" + secrets.token_hex(6),
                "projId": proj_id,
                "channel": channel,
                "count": int(count),
                "source": source,
                "sid": sid,
                "createdAt": now,
                "updatedAt": now,
                "dispatchedAt": 0.0,
                "attempts": 0,
                "status": "queued",
                "lastError": "",
            }
            outbox.append(item)
            # 最多保留最近 100 条历史记录
            if len(outbox) > 100:
                db["outbox"] = outbox[-100:]
        _save_db(db)
    return dict(item)


def ack_outbox(proj_id: str, channel: str | None = None) -> None:
    """AI 运行 `studio_cli.py take` 后把发件箱中对应项目标为已接单。"""
    now = time.time()
    with _lock:
        db = _load_db()
        changed = False
        for x in db["outbox"]:
            if x["projId"] == proj_id and (channel is None or x["channel"] == channel) and x["status"] in ("queued", "sent", "failed"):
                x["status"] = "acked"
                x["ackedAt"] = now
                changed = True
        if changed:
            _save_db(db)


def retry_outbox(proj_id: str, channel: str | None = None) -> dict:
    with _lock:
        db = _load_db()
        rec = db["projects"].get(proj_id)
        if not rec:
            raise Problem("找不到这个项目", 404)
        sid = rec.get("primarySid") or ""
        if not sid:
            raise Problem("还没有绑定负责对话，请先选一个对话")
        touched = 0
        for x in db["outbox"]:
            if x["projId"] == proj_id and (channel is None or x["channel"] == channel) and x["status"] in ("sent", "failed", "queued"):
                x["status"] = "queued"
                x["sid"] = sid
                x["lastError"] = ""
                x["dispatchedAt"] = 0.0
                touched += 1
        if not touched:
            # 没有待发记录时补一条即时唤醒
            ch = channel or ("board" if rec.get("phase") == "board" else "studio")
            db["outbox"].append({
                "id": "ob_" + secrets.token_hex(6),
                "projId": proj_id,
                "channel": ch,
                "count": 1,
                "source": "user",
                "sid": sid,
                "createdAt": time.time(),
                "updatedAt": time.time(),
                "dispatchedAt": 0.0,
                "attempts": 0,
                "status": "queued",
                "lastError": "",
            })
        _save_db(db)
    dispatch_outbox_once(force=True)
    return {"ok": True}


def build_wake_command(proj_id: str, channel: str, title: str, count: int) -> str:
    cli = HERE / "studio_cli.py"
    if channel == "learn":
        return (
            f"剪辑项目「{title}」（ID: {proj_id}）的用户想整理这一期的经验（来源：用户在 CCDesk 点了“沉淀”）。\n"
            f"请运行下面的命令，读取这一期的全部意见和改动，按里面的要求交回提议。只出提议，不要改片子，也不要自己改规则文档：\n"
            f"python3 \"{cli}\" learn {proj_id}"
        )
    flag = "--board" if channel == "board" else "--studio"
    what = "分镜修改意见" if channel == "board" else "工作台标记"
    return (
        f"剪辑项目「{title}」（ID: {proj_id}）有 {count} 条新的{what}（来源：用户在 CCDesk 提交）。\n"
        f"请先运行接单命令读取完整上下文和要求：\n"
        f"python3 \"{cli}\" take {proj_id} {flag}"
    )


def dispatch_outbox_once(force: bool = False) -> None:
    """后台定期扫描发件箱：仅在负责对话空闲且无草稿时安全发送短指令，绝不覆盖用户草稿。"""
    if not _dispatch_cb:
        return
    now = time.time()
    to_send = []
    with _lock:
        db = _load_db()
        changed = False
        for x in db["outbox"]:
            if x["status"] == "sent":
                if now - (x.get("dispatchedAt") or 0) > OUTBOX_ACK_TIMEOUT:
                    x["lastError"] = "超过 2 分钟 AI 还没开始修改，可点重试或去对话里看看"
                    changed = True
                continue
            if x["status"] != "queued":
                continue
            # 给旧监听 3 秒防抖窗口，非强发时合并快速连续提交
            if not force and now - x["updatedAt"] < 3.0:
                continue
            rec = db["projects"].get(x["projId"])
            if not rec:
                x["status"] = "failed"
                x["lastError"] = "项目已移除"
                changed = True
                continue
            sid = rec.get("primarySid") or x.get("sid") or ""
            if not sid:
                x["lastError"] = "未绑定负责对话"
                changed = True
                continue
            if has_active_draft(sid):
                x["lastError"] = "对话输入框有未发出的草稿，暂缓投递"
                changed = True
                continue
            to_send.append((x["id"], x["projId"], x["channel"], sid, rec["title"], x["count"]))
        if changed:
            _save_db(db)

    for ob_id, pid, channel, sid, title, count in to_send:
        # 检查对话是否空闲
        if _idle_cb:
            idle, reason = _idle_cb(sid)
            if not idle:
                with _lock:
                    db = _load_db()
                    for x in db["outbox"]:
                        if x["id"] == ob_id and x["status"] == "queued":
                            x["lastError"] = reason or "负责对话正忙，排队等待空闲"
                    _save_db(db)
                continue
        msg = build_wake_command(pid, channel, title, count)
        ok, err = _dispatch_cb(sid, msg)
        with _lock:
            db = _load_db()
            for x in db["outbox"]:
                if x["id"] != ob_id:
                    continue
                x["attempts"] = int(x.get("attempts", 0)) + 1
                if ok:
                    x["status"] = "sent"
                    x["dispatchedAt"] = time.time()
                    x["lastError"] = ""
                else:
                    x["lastError"] = err or "投递失败"
                    if x["attempts"] >= 3:
                        x["status"] = "failed"
            _save_db(db)


_dispatcher_started = False


def start_outbox_worker() -> None:
    global _dispatcher_started
    if _dispatcher_started:
        return
    _dispatcher_started = True

    def loop():
        while True:
            try:
                dispatch_outbox_once()
            except Exception:
                pass
            time.sleep(3.0)

    threading.Thread(target=loop, daemon=True, name="studio-outbox").start()


# ───────── 独立预览与导出守护进程调度（CCDesk 重启不杀导出） ─────────

def _read_srv_meta() -> dict | None:
    p = srv_meta_path()
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("port") and d.get("token") else None
    except (OSError, ValueError):
        return None


def _ping_daemon(meta: dict | None) -> dict | None:
    if not meta:
        return None
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{meta['port']}/_health",
            headers={"X-Studio-Token": meta["token"]},
        )
        with _opener.open(req, timeout=1.5) as r:
            d = json.loads(r.read().decode("utf-8"))
            return d if d.get("ok") else None
    except (OSError, ValueError):
        return None


def _pick_free_port(preferred: int) -> int:
    for port in (preferred, *range(preferred + 1, preferred + 40)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ensure_daemon(ccdesk_port: int | None = None) -> dict:
    """确保独立预览守护进程在线；如未启动则脱离父进程组拉起。"""
    meta = _read_srv_meta()
    if _ping_daemon(meta):
        return meta
    with _daemon_lock:
        meta = _read_srv_meta()
        if _ping_daemon(meta):
            return meta
        port = _pick_free_port(DEFAULT_PREVIEW_PORT)
        token = secrets.token_urlsafe(24)
        cc_port = ccdesk_port or int(os.environ.get("CS_PORT", "47821"))
        log_path = HERE / "studio_srv.log"
        env = {
            **os.environ,
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "CS_STUDIO_PORT": str(port),
            "CS_STUDIO_TOKEN": token,
            "CS_PORT": str(cc_port),
            "CS_STUDIO_DB": str(db_path()),
            "CS_STUDIO_SRV_META": str(srv_meta_path()),
        }
        cmd = [sys.executable, "-B", str(HERE / "studio_srv.py")]
        with log_path.open("ab") as lf:
            proc = sysutil.spawn_detached(cmd, cwd=str(HERE), env=env, stdin=subprocess.DEVNULL, stdout=lf, stderr=lf)
        cand = {"pid": proc.pid, "port": port, "token": token}
        for _ in range(80):
            if _ping_daemon(cand):
                return _read_srv_meta() or cand
            if proc.poll() is not None:
                tail = ""
                try:
                    tail = log_path.read_text(encoding="utf-8", errors="replace")[-800:]
                except OSError:
                    pass
                raise Problem(f"剪辑预览服务启动失败：{tail or '进程提前退出'}", 500)
            time.sleep(0.1)
        raise Problem("剪辑预览服务启动超时", 500)


def daemon_request(method: str, path: str, body: dict | None = None, timeout: float = 5.0) -> dict:
    meta = ensure_daemon()
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {"X-Studio-Token": meta["token"]}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"http://127.0.0.1:{meta['port']}{path}", data=data, headers=headers, method=method)
    try:
        with _opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode("utf-8")).get("error") or str(e)
        except ValueError:
            err = str(e)
        raise Problem(err, e.code)
    except OSError as e:
        raise Problem(f"连不上剪辑预览服务：{e}", 502)


# ───────── 实时状态聚合（直接读磁盘与守护进程，不存副本） ─────────

def _live_counts(rec: dict) -> dict:
    """从项目磁盘直接读取待处理分镜数、待处理标记数和导出文件数。"""
    if rec.get("missing"):
        return {"boardPending": 0, "boardTotal": 0, "markersOpen": 0, "markersSent": 0, "markersAi": 0, "markersAsk": 0, "exportsCount": 0, "hasBoard": False}
    eng = Path(rec["engineDir"])
    # 标记统计
    markers_open = 0
    markers_sent = markers_ai = markers_ask = 0
    ef = eng / "edits.json"
    if ef.is_file():
        try:
            ed = json.loads(ef.read_text(encoding="utf-8"))
            for m in ed.get("markers") or []:
                if not m.get("done"):
                    markers_open += 1
                    if m.get("status") == "sent":
                        markers_sent += 1
                    markers_ai += bool(m.get("status"))      # 已交给 AI、还没改完的；先攒着的不算
                    markers_ask += m.get("status") == "ask"
        except (OSError, ValueError):
            pass
    # 分镜修改统计
    board_pending = 0
    board_total = 0
    bf = eng / f"分镜修改_{rec['id']}.json"
    if bf.is_file():
        try:
            bd = json.loads(bf.read_text(encoding="utf-8"))
            edits = bd.get("edits") or {}
            sent = bd.get("sent") or {}
            ai = bd.get("ai") or {}
            board_total = len(edits)
            for k in edits:
                if k in sent and (ai.get(k) or {}).get("st") != "done":
                    board_pending += 1
        except (OSError, ValueError):
            pass
    # 导出记录数
    exports_count = 0
    excfg = eng / "导出位置.json"
    if excfg.is_file():
        try:
            fs = json.loads(excfg.read_text(encoding="utf-8")).get("files") or []
            exports_count = sum(1 for f in fs if Path(f).is_file())
        except (OSError, ValueError):
            pass
    return {
        "boardPending": board_pending,
        "boardTotal": board_total,
        "markersOpen": markers_open,
        "markersSent": markers_sent,
        "markersAi": markers_ai,
        "markersAsk": markers_ask,
        "exportsCount": exports_count,
        "hasBoard": bool((rec.get("board") or {}).get("current")),
    }


# 手机端只读投影。只信任本机登记的项目根，绝不调用预览服务或创建样表。
MARKFILE = re.compile(r"标记/[\w-]{1,80}\.\w{1,5}")
_MOBILE_TYPES = {
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp",
}


def _mobile_path(root, rel):
    import phone
    path = sysutil.safe_subpath(root, rel)
    if Path(rel).is_absolute() or phone.protected(str(path)) or path != root / rel:
        raise ValueError("非法项目路径")
    return path


def _mobile_json(root, name):
    try:
        path = _mobile_path(root, name)
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError, RecursionError, RuntimeError):
        pass
    return {}


def _text(value):
    return value if isinstance(value, str) else ""


def _number(value):
    return value if type(value) in (int, float) and abs(value) < 1e12 else None


def _items(value):
    return value if isinstance(value, list) else []


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _mobile_project(pid, projects):
    if not _valid_id(pid) or pid == "sample" or pid not in projects:
        raise Problem("找不到这个剪辑项目", 404)
    rec = projects[pid]
    try:
        root = Path(rec["root"]).expanduser().resolve()
        mf = _mobile_json(root, "视频项目.json")
        eng = _mobile_path(root, mf.get("engine") or rec.get("engineRel") or ".")
        missing = not eng.is_dir()
    except (OSError, ValueError, RuntimeError, TypeError):
        eng, mf, missing = None, {}, True
    phase = mf.get("phase") or rec.get("phase")
    phase = phase if phase in PHASES else "prep"
    if not missing:
        phase = _phase_now(rec, phase, eng)
    project = dict(id=pid, title=_text(mf.get("title")) or _text(rec.get("title")) or pid,
                   phase=phase, phaseLabel=PHASE_LABELS[phase], missing=missing)
    board = _mapping(mf.get("board") or rec.get("board"))
    return project, eng if not missing else None, board


def _mobile_exports(eng):
    import phone
    # 使用原始登记下标，跳过丢失文件时不能把旧链接重新映射到下一项。
    for index, raw in enumerate(_items(_mobile_json(eng, "导出位置.json").get("files"))):
        path = Path(_text(raw))
        ext = path.suffix.lower()
        try:
            if (ext not in _MOBILE_TYPES or not path.is_absolute() or phone.protected(str(path))
                    or path.resolve() != path or not path.is_file()):
                continue
            st = path.stat()
        except (OSError, ValueError, RuntimeError):
            continue
        yield path, dict(index=index, name=path.name, size=st.st_size, time=st.st_mtime, ext=ext[1:])


def _mobile_markers(eng):
    def attachment(value):
        key = _text(value)
        return key if MARKFILE.fullmatch(key) else ""

    for m in _items(_mobile_json(eng, "edits.json").get("markers")):
        if not isinstance(m, dict):
            continue
        files = [dict(path=key, name=Path(_text(f.get("name")) or key).name)
                 for f in _items(m.get("files")) if isinstance(f, dict) and (key := attachment(f.get("path")))]
        yield dict(t=_number(m.get("t")), end=_number(m.get("end")), shot=_number(m.get("shot")) or _text(m.get("shot")),
                   text=_text(m.get("text")), done=bool(m.get("done")), status=_text(m.get("status")),
                   reply=_text(m.get("reply")), note=_text(m.get("note")), shot_img=attachment(m.get("shot_img")), files=files)


def _mobile_edits(eng, pid):
    doc = _mobile_json(eng, f"分镜修改_{pid}.json")
    ai, sent = _mapping(doc.get("ai")), _mapping(doc.get("sent"))
    edits = {}
    for no, edit in _mapping(doc.get("edits")).items():
        state = _mapping(ai.get(no))
        if not isinstance(edit, dict) or state.get("st") == "done":
            continue
        sig = json.dumps([edit.get("t") or "", edit.get("fx") or None], ensure_ascii=False, separators=(",", ":"))
        submitted = sent.get(no) == sig
        edits[no] = dict(text=_text(edit.get("t")), fx=_text(edit.get("x")),
                         status=(_text(state.get("st")) or "sent") if submitted else "draft",
                         reply=_text(state.get("msg")) if submitted else "")
    return edits


class _MobileBoard(HTMLParser):
    """只提取 JSON 与图片位置。按单字节映射记录偏移，避免每张缩略图重新解析整份分镜。"""
    def __init__(self, raw):
        super().__init__()
        self.shots, self.images = [], {}
        self.data_tag = False
        self.line, self.line_start = 1, 0
        self.raw = raw
        self.feed(raw)
        self.close()
        self.raw = None

    def handle_starttag(self, tag, attrs):
        if tag != "script":
            return
        attr = dict(attrs)
        key = attr.get("id") or ""
        self.data_tag = key == "data" and (attr.get("type") or "").lower() == "application/json"
        if re.fullmatch(r"j-[\w-]+", key):
            line, col = self.getpos()
            while self.line < line:
                self.line_start = self.raw.index("\n", self.line_start) + 1
                self.line += 1
            start = self.line_start + col + len(self.get_starttag_text())
            end = self.raw.find("<", start)
            if end > start and self.raw[end:end+9].lower() == "</script>":
                self.images[key[2:]] = (start, end)

    def handle_endtag(self, tag):
        if tag == "script":
            self.data_tag = False

    def handle_data(self, data):
        if self.data_tag:
            doc = json.loads(data.encode("latin1").decode("utf-8"))
            self.shots = _items(_mapping(doc).get("shots"))


@functools.lru_cache(maxsize=8)
def _board_index(path, stamp):
    parsed = _MobileBoard(path.read_bytes().decode("latin1"))
    return parsed.shots, parsed.images


def _mobile_board(root, eng, board):
    try:
        cur = _text(board.get("current"))
        if not cur or not _mobile_path(root, cur).is_file():
            choices = _find_boards(root, eng) + _items(board.get("all"))
            cur = next((name for name in choices if _text(name) and _mobile_path(root, name).is_file()), "")
        if cur.lower().endswith(".html"):
            path = _mobile_path(root, cur)
            st = path.stat()
            shots, images = _board_index(path, (st.st_ino, st.st_mtime_ns, st.st_size))
            return path, shots, images
    except (OSError, ValueError, RuntimeError, AssertionError):
        pass
    return None, [], {}


def _mobile_shots(shots, images):
    frames = {}
    for key in images:
        no, sep, n = key.rpartition("-")
        if sep and re.fullmatch("[0-9]{1,9}", n):
            frames.setdefault(no, []).append((int(n), key))
    for shot in shots:
        if not isinstance(shot, dict):
            continue
        no = str(shot.get("no", ""))
        if not re.fullmatch(r"[\w-]+", no):
            continue
        keys = [k for _, k in sorted(frames.get(no, []))]
        if no in images:
            keys.append(no)
        fx = shot.get("fx")
        names = [_text(n) for v in _mapping(fx).values() for n in (v if isinstance(v, list) else [v])]
        yield dict(no=no, sec=_text(shot.get("sec")), line=_text(shot.get("line")), desc=_text(shot.get("desc")),
                   dur=_number(shot.get("dur")), fx=_text(fx) or "、".join(filter(None, names)), images=keys)


def _mobile_data(pid, projects, detail=False):
    project, eng, board = _mobile_project(pid, projects)
    sid = projects[pid].get("primarySid")
    chat = _chat_meta_cb(sid) if sid and _chat_meta_cb else None
    markers = list(_mobile_markers(eng)) if eng else []
    edits = _mobile_edits(eng, pid) if eng else {}
    exports = [info for _, info in _mobile_exports(eng)] if eng else []
    project.update(chatTitle=_text(_mapping(chat).get("title")), markersOpen=sum(not m["done"] for m in markers),
                   boardPending=sum(e["status"] != "draft" for e in edits.values()), exportsCount=len(exports))
    if not detail:
        return project
    shots = []
    if eng:
        root = Path(projects[pid]["root"]).expanduser().resolve()
        _, data, images = _mobile_board(root, eng, board)
        shots = list(_mobile_shots(data, images))
    return dict(project=project, shots=shots, edits=edits, markers=markers, exports=exports[::-1])


def mobile_list():
    projects = _load_db()["projects"]
    rows = [_mobile_data(pid, projects) for pid in projects if _valid_id(pid) and pid != "sample"]
    rows.sort(key=lambda p: (p["phase"] == "done", -p["markersOpen"] - p["boardPending"], p["title"]))
    return dict(projects=rows, counts=dict(all=len(rows)))


def mobile_detail(proj_id):
    return _mobile_data(proj_id, _load_db()["projects"], True)


def mobile_media(proj_id, kind, key):
    projects = _load_db()["projects"]
    _, eng, board = _mobile_project(proj_id, projects)
    missing = Problem("找不到媒体文件", 404)
    if not eng or not isinstance(key, str):
        raise missing
    try:
        if kind == "export" and re.fullmatch("[0-9]{1,9}", key):
            for path, info in _mobile_exports(eng):
                if str(info["index"]) == key:
                    return path, _MOBILE_TYPES[path.suffix.lower()]
        elif kind == "marker" and MARKFILE.fullmatch(key):
            path = _mobile_path(eng, key)
            if path.is_file() and any(key == m["shot_img"] or any(key == f["path"] for f in m["files"])
                                      for m in _mobile_markers(eng)):
                return path, _MOBILE_TYPES.get(path.suffix.lower(), "application/octet-stream")
        elif kind == "board-img" and re.fullmatch(r"[\w-]+", key):
            root = Path(projects[proj_id]["root"]).expanduser().resolve()
            path, _, images = _mobile_board(root, eng, board)
            if key in images:
                start, end = images[key]
                with path.open("rb") as f:
                    f.seek(start)
                    data = base64.b64decode(b"".join(f.read(end - start).split()), validate=True)
                if data.startswith(b"\xff\xd8\xff"):
                    return data, "image/jpeg"
    except (OSError, ValueError, RuntimeError):
        pass
    raise missing


def _project_outbox_status(proj_id: str, db: dict) -> dict | None:
    items = [x for x in db.get("outbox", []) if x.get("projId") == proj_id and x.get("status") in ("queued", "sent", "failed")]
    if not items:
        return None
    latest = items[-1]
    overdue = latest["status"] == "sent" and (time.time() - (latest.get("dispatchedAt") or 0) > OUTBOX_ACK_TIMEOUT)
    return {
        "id": latest["id"],
        "channel": latest["channel"],
        "count": latest["count"],
        "status": "overdue" if overdue else latest["status"],
        "error": latest.get("lastError") or "",
        "updatedAt": latest.get("updatedAt") or 0,
    }


def project_outbox(proj_id: str) -> dict | None:
    with _lock:
        return _project_outbox_status(proj_id, _load_db())


def _daemon_export_map() -> dict:
    meta = _read_srv_meta()
    if not _ping_daemon(meta):
        return {}
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{meta['port']}/_internal/status",
            headers={"X-Studio-Token": meta["token"]},
        )
        with _opener.open(req, timeout=1.0) as r:
            return json.loads(r.read().decode("utf-8")).get("projects") or {}
    except (OSError, ValueError):
        return {}


def own_ui(rec: dict) -> bool:
    """老工程用自带的工作台页面，保持原样；示例虽是老格式，但跟着公共新界面走。"""
    return bool(rec.get("legacy")) and not rec.get("isSample")


def _board_ver(rec: dict) -> int:
    """分镜表文件的修改时间：AI 重新生成后，网页据此只刷新分镜表那一页。"""
    cur = (rec.get("board") or {}).get("current") or ""
    try:
        return int(sysutil.safe_subpath(Path(rec["root"]), cur).stat().st_mtime) if cur else 0
    except (OSError, ValueError):
        return 0


# ───────── 项目封面、时长、最后修改时间 ─────────
COVER_DIR = HERE / "thumbs"
_cover_sem = threading.Semaphore(2)
_cover_fail: dict = {}


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


def _engine_sources(eng: Path) -> list[Path]:
    src = _mobile_json(eng, "project.json").get("sources")
    out = []
    for v in _mapping(src).values():
        try:
            p = sysutil.safe_subpath(eng, _text(v))
        except (OSError, ValueError):
            continue
        if _text(v) and p.is_file():
            out.append(p)
    return out


def _last_export(eng: Path) -> Path | None:
    files = _items(_mobile_json(eng, "导出位置.json").get("files"))
    return next((Path(f) for f in reversed(files) if _text(f) and Path(f).suffix.lower() in (".mp4", ".mov") and Path(f).is_file()), None)


def _look(rec: dict) -> dict:
    """列表上要显示的：封面版本号（变了才重取图）、时长、最后修改时间。只看文件信息，不解码。"""
    if rec.get("missing"):
        return {"cover": "", "duration": 0, "updatedAt": 0, "lastVideo": -1}
    root, eng = Path(rec["root"]), Path(rec["engineDir"])
    src, out = _engine_sources(eng), _last_export(eng)
    board = root / ((rec.get("board") or {}).get("current") or "?")
    dur = 0.0
    if src:
        try:
            with (eng / "data.js").open(encoding="utf-8", errors="replace") as f:
                m = re.search(r'"?\bDUR"?\s*:\s*([\d.]+)', f.read(4000))
            dur = float(m[1]) if m else 0.0
        except (OSError, ValueError):
            pass
    first = out or (src[0] if src else board if board.is_file() else root)
    ver = hashlib.sha256(f"{first}\0{_mtime(first)}".encode()).hexdigest()[:16]
    times = [_mtime(eng / n) for n in ("edits.json", "scenes.js", "data.js", "audio.json", "project.json", f"分镜修改_{rec['id']}.json")]
    return {"cover": ver, "duration": dur, "updatedAt": int(max([*times, _mtime(board), _mtime(out) if out else 0])),
            "lastVideo": max((i["index"] for f, i in _mobile_exports(eng) if f.suffix.lower() in (".mp4", ".mov", ".webm")), default=-1)}      # 主页“播放成片”用；-1 是没有


def _frame(src, dst: Path) -> bool:
    """视频取开头几秒里最有代表性的一帧，图片直接缩小；src 也可以是图片内容。"""
    raw = src if isinstance(src, bytes) else None
    video = raw is None and Path(src).suffix.lower() in media.VIDEO
    cmd = ["ffmpeg", "-v", "error", "-y", *(["-t", "6"] if video else []), "-i", "-" if raw else str(src), "-an",
           "-vf", ("thumbnail=90," if video else "") + "scale=480:480:force_original_aspect_ratio=increase:force_divisible_by=2", "-frames:v", "1", "-q:v", "4", str(dst)]
    try:
        subprocess.run(cmd, input=raw, stdin=None if raw else subprocess.DEVNULL, capture_output=True, timeout=25)
    except (OSError, subprocess.SubprocessError):
        return False
    return dst.is_file() and dst.stat().st_size > 0


def cover(proj_id: str) -> bytes | None:
    """项目封面：成片 → 工程里的视频 → 分镜图 → 素材文件夹。都没有就返回 None，由页面画占位图。"""
    rec = resolve_project(proj_id)
    if rec.get("missing"):
        return None
    ver = _look(rec)["cover"]
    f = COVER_DIR / f"studio-{ver}.jpg"
    if f.is_file():
        return f.read_bytes()
    if time.time() - _cover_fail.get(ver, 0) < 300:
        return None
    root, eng = Path(rec["root"]), Path(rec["engineDir"])

    def candidates():
        out = _last_export(eng)
        if out:
            yield out
        yield from _engine_sources(eng)[:2]
        images = _mobile_board(root, eng, rec.get("board") or {})
        if images[2]:
            start, end = next(iter(images[2].values()))
            with images[0].open("rb") as h:
                h.seek(start)
                yield base64.b64decode(b"".join(h.read(end - start).split()))
        found = media.scan(root)
        yield from (root / n for n in (found["voice"] + found["video"] + found["image"])[:3] if Path(n).suffix.lower() not in media.AUDIO)

    with _cover_sem:
        if f.is_file():
            return f.read_bytes()
        COVER_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = COVER_DIR / f"studio-{ver}.{threading.get_ident()}.tmp.jpg"
        try:
            for c in candidates():
                if _frame(c, tmp):
                    sysutil.atomic_replace(tmp, f)
                    return f.read_bytes()
        except (OSError, ValueError, RuntimeError):
            pass
        finally:
            tmp.unlink(missing_ok=True)
    _cover_fail[ver] = time.time()
    return None


def project_summary(proj_id: str, db: dict | None = None, daemon_map: dict | None = None) -> dict:
    rec = resolve_project(proj_id)
    if db is None:
        with _lock:
            db = _load_db()
    if daemon_map is None:
        daemon_map = _daemon_export_map()
    counts = _live_counts(rec)
    dinfo = daemon_map.get(proj_id) or {}
    chat = _chat_meta_cb(rec.get("primarySid")) if (_chat_meta_cb and rec.get("primarySid")) else None
    meta = _read_srv_meta()
    port = meta["port"] if meta else DEFAULT_PREVIEW_PORT
    return {
        "id": rec["id"],
        "title": rec["title"],
        "root": rec["root"],
        "engineRel": rec.get("engineRel") or "工程",
        "engineDir": rec["engineDir"],
        "phase": rec["phase"],
        "phaseLabel": PHASE_LABELS.get(rec["phase"], rec["phase"]),
        "legacy": bool(rec.get("legacy")),
        "newUi": not own_ui(rec),
        "isSample": bool(rec.get("isSample")),
        "missing": bool(rec.get("missing")),
        "coreVersion": rec.get("coreVersion") or CORE_OLD,
        "board": rec.get("board") or {"current": "", "all": []},
        "boardVer": _board_ver(rec),
        "primarySid": rec.get("primarySid") or "",
        "agentKind": rec.get("agentKind") or "",
        "linkedSids": rec.get("linkedSids") or [],
        "chat": chat,
        "phaseRequest": rec.get("phaseRequest"),
        "outbox": None if rec.get("isSample") else _project_outbox_status(proj_id, db),
        "export": dinfo.get("export") or {"running": False, "queued": False},
        "aiOnline": bool(dinfo.get("aiOnline")),
        "aiWorking": bool(dinfo.get("aiWorking")),
        "origin": f"http://{rec['id']}.localhost:{port}",
        "studioUrl": f"http://{rec['id']}.localhost:{port}/studio/",
        "boardUrl": f"http://{rec['id']}.localhost:{port}/board/",
        **counts,
        **_look(rec),
    }


def list_all(ensure_preview: bool = False) -> dict:
    meta = ensure_daemon() if ensure_preview else _read_srv_meta()
    daemon_map = _daemon_export_map() if meta else {}
    with _lock:
        db = _load_db()
        pids = list(db["projects"].keys())
    projects = []
    for pid in pids:
        try:
            projects.append(project_summary(pid, db=db, daemon_map=daemon_map))
        except Problem:
            pass
    projects.sort(key=lambda x: (x["phase"] == "done", -(x.get("markersOpen", 0) + x.get("boardPending", 0)), x["title"]))
    samp = None
    try:
        if sample_record():
            samp = project_summary("sample", db=db, daemon_map=daemon_map)
    except Problem:
        pass
    active_count = sum(1 for p in projects if p["phase"] != "done" and not p["missing"])
    pending_count = sum(p["markersOpen"] + p["boardPending"] for p in projects if not p["missing"])
    return {
        "projects": projects,
        "sample": samp,
        "counts": {"all": len(projects), "active": active_count, "pending": pending_count},
        "rulesDir": str(rules_dir()),
        "previewPort": meta["port"] if meta else DEFAULT_PREVIEW_PORT,
        "daemonAlive": bool(_ping_daemon(meta)),
    }


def open_project(proj_id: str, step: str = "auto", ccdesk_port: int | None = None) -> dict:
    """打开项目工作区前确保独立预览守护进程已启动，并返回最新摘要与直连 URL。"""
    meta = ensure_daemon(ccdesk_port=ccdesk_port)
    info = project_summary(proj_id)
    if info["missing"]:
        raise Problem("项目目录不存在或已被移动")
    if step not in ("board", "edit"):
        step = "board" if info["phase"] in ("prep", "board") else "edit"
    return {
        "project": info,
        "step": step,
        "previewPort": meta["port"],
        "studioUrl": f"http://{info['id']}.localhost:{meta['port']}/studio/",
        "boardUrl": f"http://{info['id']}.localhost:{meta['port']}/board/" + ("?readonly=1" if info["phase"] in ("edit", "done") else ""),
    }


def last_output(proj_id: str) -> tuple[str, str]:
    """这个项目最近导出、还在的那个文件，和项目目录。"""
    rec = resolve_project(proj_id)
    for raw in reversed(_items(_mobile_json(Path(rec["engineDir"]), "导出位置.json").get("files"))):
        if os.path.isabs(_text(raw)) and os.path.isfile(raw):
            return raw, rec["root"]
    raise Problem("没找到导出的成片，可能被移走了", 404)


def is_project_file(path: str) -> bool:
    """在剪辑项目目录里，或是项目用到的配乐原文件。"""
    real = os.path.realpath(path)
    with _lock:
        projects = _load_db()["projects"]
    roots, regs = set(), []
    broad = {os.path.realpath(p) for p in (HOME, HOME / "Desktop", HOME / "Documents", HOME / "Downloads")}
    for rec in projects.values():
        root = os.path.realpath(rec.get("root") or "/")
        if root != "/" and root not in broad:
            roots.add(root + os.sep)
        regs.append(Path(root) / (rec.get("engineRel") or "."))
    if real.startswith(tuple(roots)):
        return True
    if Path(real).suffix.lower() not in media.AUDIO:
        return False
    for eng in regs:
        try:
            if any(os.path.realpath(f.get("path") or "") == real for f in media.registry(eng)["files"].values()):
                return True
        except (OSError, ValueError, KeyError, AttributeError):
            continue
    return False


def locate_audio(files) -> dict:
    """拖进来的音乐按文件名和大小找回原文件。返回找到的（按拖入顺序）和没找到的名字。"""
    if not isinstance(files, list) or len(files) > 60:
        raise Problem("一次最多加 60 首")
    out, miss = [], []
    for f in files:
        name, size = str((f or {}).get("name") or ""), (f or {}).get("size")
        p = media.locate(name, size) if isinstance(size, int) else ""
        if p:
            out.append(media.describe(p))
        else:
            miss.append(name)
    return {"files": out, "missing": miss}


def action(body: dict, known_dirs=(), ccdesk_port: int | None = None) -> dict:
    """CCDesk /api/studio POST 统一入口（仅限 PC 本机调用）。"""
    do = body.get("do") or ""
    if do == "create":
        return {"project": create_project(body.get("dir") or "", body.get("title") or "", body.get("fromSample") is True, body.get("sid") or "")}
    if do == "create-here":
        return {"project": create_inplace(body.get("dir") or "", body.get("title") or "", body.get("bgm"), body.get("agent") or "", body.get("sid") or "")}
    if do == "inspect-dir":
        return inspect_dir(body.get("dir") or "")
    if do == "materials":
        return materials(body.get("id") or "")
    if do == "kickoff-text":
        return {"text": kickoff_text(body.get("id") or "")}
    if do == "wake-text":
        return {"text": wake_text(body.get("id") or "")}
    if do == "handed":
        mark_handed(body.get("id") or "")
        return {"ok": True}
    if do == "bgm-locate":
        return locate_audio(body.get("files"))
    if do == "bgm-pick":
        return {"files": [media.describe(p) for p in sysutil.pick_audio(body.get("start") or str(HOME / "Desktop"))]}
    if do == "import":
        return {"project": import_project(body.get("dir") or "", body.get("title") or "", body.get("sid") or "")}
    if do == "scan":
        return {"candidates": scan_candidates(known_dirs)}
    if do == "remove":
        return remove_project(body.get("id") or "")
    if do == "open":
        return open_project(body.get("id") or "", body.get("step") or "auto", ccdesk_port=ccdesk_port)
    if do == "phase":
        return set_phase(body.get("id") or "", body.get("phase") or "")
    if do == "bind":
        return {"project": bind_chat(body.get("id") or "", body.get("sid") or "", body.get("primary", True) is True)}
    if do == "board-select":
        return {"project": select_board(body.get("id") or "", body.get("board") or "")}
    if do == "retry-outbox":
        return retry_outbox(body.get("id") or "", body.get("channel"))
    if do == "stale":
        rec = resolve_project(body.get("id") or "")
        if rec["missing"]:
            raise Problem("项目目录不存在")
        return {"stale": stale_check.check_stale(Path(rec["engineDir"]))}
    if do == "pick-dir":
        start = body.get("start") or str(HOME / "Desktop")
        picked = sysutil.pick_folder(start)
        return {"path": picked}
    if do == "reveal":
        rec = resolve_project(body.get("id") or "")
        sysutil.show(rec["root"])
        return {"ok": True}
    if do == "draft":
        report_draft(body.get("sid") or "", body.get("has") is True)
        return {"ok": True}
    if do == "rules-dir":
        return {"rulesDir": set_rules_dir(body.get("dir") or "")}
    raise Problem("未知的剪辑工作台操作")
