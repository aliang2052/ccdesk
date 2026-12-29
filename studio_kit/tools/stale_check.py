"""失效修改检查：当底稿（scenes.js / data.js / project.json）更新后，检查 edits.json 中哪些用户修改对不上了。"""
import json
import re
from pathlib import Path


def _read_subs(engine_dir: Path) -> set[str]:
    df = engine_dir / "data.js"
    if not df.is_file():
        return set()
    s = df.read_text(encoding="utf-8", errors="replace")
    try:
        data = json.loads(s[s.index("{") : s.rindex("}") + 1])
    except (ValueError, json.JSONDecodeError):
        return set()
    out = set()
    for row in data.get("subs", []):
        if len(row) >= 2:
            t0 = row[0]
            k0 = int(t0) if isinstance(t0, (int, float)) and t0 == int(t0) else t0
            out.add(f"{k0}|{row[1]}")
    return out


def _read_texts(engine_dir: Path) -> set[str]:
    sf = engine_dir / "scenes.js"
    if not sf.is_file():
        return set()
    src = sf.read_text(encoding="utf-8", errors="replace")
    out = set()
    for m in re.finditer(r"""TX\(\s*(?:'((?:\\.|[^'\\\n])*)'|"((?:\\.|[^"\\\n])*)")(?:\s*,\s*\d+)*\s*\)""", src):
        raw = m.group(1) if m.group(1) is not None else m.group(2)
        out.add(re.sub(r"\\(['\"\\])", r"\1", raw))
    return out


def _read_shots(engine_dir: Path) -> set[str]:
    pf = engine_dir / "project.json"
    if not pf.is_file():
        return set()
    try:
        P = json.loads(pf.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(s["i"]) for s in P.get("shots", []) if "i" in s}


def check_stale(engine_dir: Path) -> dict:
    """返回失效修改报告：{ok: bool, total: int, fx: [...], subs: [...], texts: [...]}。"""
    ef = engine_dir / "edits.json"
    if not ef.is_file():
        return {"ok": True, "total": 0, "fx": [], "subs": [], "texts": []}
    try:
        edits = json.loads(ef.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"ok": True, "total": 0, "fx": [], "subs": [], "texts": []}

    valid_shots = _read_shots(engine_dir)
    valid_subs = _read_subs(engine_dir)
    valid_texts = _read_texts(engine_dir)

    bad_fx = []
    if valid_shots:
        for shot_no, items in (edits.get("fx") or {}).items():
            if str(shot_no) not in valid_shots:
                bad_fx.append({"shot": str(shot_no), "count": len(items) if isinstance(items, list) else 0})

    bad_subs = []
    if valid_subs:
        for key, val in (edits.get("subs") or {}).items():
            if key not in valid_subs:
                bad_subs.append({"key": key, "newText": (val or {}).get("text", ""), "hide": bool((val or {}).get("hide"))})

    bad_texts = []
    if valid_texts:
        for orig, repl in (edits.get("texts") or {}).items():
            if orig not in valid_texts:
                bad_texts.append({"orig": orig, "repl": repl})

    total = len(bad_fx) + len(bad_subs) + len(bad_texts)
    return {
        "ok": total == 0,
        "total": total,
        "fx": bad_fx,
        "subs": bad_subs,
        "texts": bad_texts,
    }
