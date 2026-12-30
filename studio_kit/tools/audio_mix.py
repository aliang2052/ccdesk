"""分轨混音模块（显式传入项目工程目录，校验音频路径不越界）。"""
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from . import media, sysutil

FIELDS = ("start", "offset", "dur", "volume", "fadeIn", "fadeOut", "mute", "cut")
PIECE = re.compile(r"(.+)~\d{1,4}")      # 时间轴上分割出来的一段：bgm1~2 = bgm1 的又一段，记在 edits.audio 里，audio.json 不动


def _audio_path(root: Path, src: str) -> Path:
    if isinstance(src, str) and src.startswith("bgm:"):
        return media.bgm_path(root, src[4:])      # 只认登记过的配乐原文件，不接受任意外部路径
    return sysutil.safe_subpath(root, src)


def base_id(k: str) -> str:
    m = PIECE.fullmatch(k)
    return m[1] if m else k


def tracks(root: Path, edits=None) -> list[dict]:
    af = root / "audio.json"
    if not af.is_file():
        return []
    raw = json.loads(af.read_text(encoding="utf-8")).get("tracks", [])
    out = []
    for t in raw:
        _audio_path(root, t["src"])  # 校验不得指向工程目录外部
        for k, e in [(t["id"], (edits or {}).get(t["id"], {})), *((k, e) for k, e in (edits or {}).items() if base_id(k) == t["id"] != k)]:
            merged = {**t, **{x: v for x, v in e.items() if x in FIELDS}, "id": k}
            if not merged.pop("cut", False):      # cut = 这一段删掉了
                out.append(merged)
    return out


def _encoders() -> str:
    return subprocess.run(
        ["ffmpeg", "-v", "error", "-hide_banner", "-encoders"],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stdout


def build(root: Path, edits=None, project_json: Path | None = None) -> str:
    """根据 edits 里的音轨调整重混音频；返回相对 root 的音频路径。"""
    pf = project_json or (root / "project.json")
    P = json.loads(pf.read_text(encoding="utf-8"))
    if not edits:
        return P.get("audio", "mix.m4a")
    T = [t for t in tracks(root, edits) if not t.get("mute") and t["dur"] > 0.01]
    shots = P.get("shots") or []
    total = shots[-1]["end"] if shots else float(P.get("duration") or 1.0)
    key = hashlib.sha1(
        json.dumps(
            [T, total, [_audio_path(root, t["src"]).stat().st_mtime_ns for t in T]],
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()[:16]
    out = root / "mixes" / f"{key}.m4a"
    if out.is_file():
        os.utime(out)
        return f"mixes/{key}.m4a"
    out.parent.mkdir(exist_ok=True)
    tmp = out.with_name(f".{key}.{os.getpid()}.m4a")
    cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={total}"]
    fc = []
    for i, t in enumerate(T, 1):
        src = _audio_path(root, t["src"])
        cmd += ["-ss", str(t["offset"]), "-t", str(t["dur"]), "-i", str(src)]
        d = t["dur"]
        fi, fo = min(t["fadeIn"], d), min(t["fadeOut"], d)
        chain = f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,volume={t['volume']}dB"
        if fi > 0:
            chain += f",afade=t=in:d={fi}"
        if fo > 0:
            chain += f",afade=t=out:st={d - fo}:d={fo}"
        chain += f",adelay={round(t['start'] * 48000)}S:all=1[a{i}]"
        fc.append(chain)
    inputs = "".join(f"[{'0:a' if i == 0 else 'a' + str(i)}]" for i in range(len(T) + 1))
    fc.append(
        f"{inputs}amix=inputs={len(T) + 1}:normalize=0:duration=first,"
        f"atrim=0:{total},alimiter=limit=0.8:attack=2:release=60:level=disabled:latency=1[o]"
    )
    codec = "aac_at" if sysutil.MAC and "aac_at" in _encoders() else "aac"
    subprocess.run(
        [*cmd, "-filter_complex", ";".join(fc), "-map", "[o]", "-c:a", codec, "-b:a", "320k", "-movflags", "+faststart", str(tmp)],
        check=True,
        capture_output=True,
    )
    sysutil.atomic_replace(tmp, out)
    for f in sorted(out.parent.glob("[0-9a-f]*.m4a"), key=lambda x: x.stat().st_mtime)[:-20]:
        f.unlink(missing_ok=True)
    return f"mixes/{key}.m4a"


def rebuild(root: Path) -> Path:
    """按 audio.json 重新合成工程的总音轨（project.json 里 audio 指的文件）。先写临时文件，成功才替换。"""
    if not tracks(root):
        raise ValueError("audio.json 里还没有音轨")
    P = json.loads((root / "project.json").read_text(encoding="utf-8"))
    out = sysutil.safe_subpath(root, P.get("audio") or "mix.m4a")
    made = root / build(root, {"": {}})
    tmp = out.with_name(f".{out.name}.{os.getpid()}")
    shutil.copyfile(made, tmp)
    os.replace(tmp, out)
    return out


def peaks(root: Path) -> dict:
    """每条分轨每秒 50 个峰值（0–100），供时间轴绘制波形。"""
    T = tracks(root)
    if not T:
        return {}
    import numpy as np

    key = hashlib.sha1(
        json.dumps([(t["src"], _audio_path(root, t["src"]).stat().st_mtime_ns) for t in T]).encode("utf-8")
    ).hexdigest()[:12]
    f = root / "mixes" / f"peaks-{key}.json"
    if not f.is_file():
        d = {}
        for t in T:
            src = _audio_path(root, t["src"])
            raw = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(src), "-ac", "1", "-ar", "8000", "-f", "f32le", "-"],
                capture_output=True,
                check=True,
            ).stdout
            x = np.abs(np.frombuffer(raw, np.float32))
            n = len(x) // 160
            d[t["id"]] = (np.minimum(x[: n * 160].reshape(n, 160).max(1), 1) * 100).round().astype(int).tolist() if n else []
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps(d), encoding="utf-8")
    return json.loads(f.read_text(encoding="utf-8"))
