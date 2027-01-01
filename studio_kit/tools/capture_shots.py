"""从剪辑工程自动截帧生成分镜表素材（支持显式 --fps / --project，避免写死 30fps）。"""
import argparse
import asyncio
import base64
import json
import os
import subprocess
import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE.parent.parent) not in sys.path:
    sys.path.insert(0, str(_HERE.parent.parent))

from studio_kit.tools import sysutil


async def capture(url: str, src: Path, out: Path, cur: bool = False, fps: int = 30) -> Path:
    from playwright.async_api import async_playwright

    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    base = src.resolve().parent
    D = json.loads(src.read_text(encoding="utf-8"))
    t0 = time.time()
    if (out / "storyboard.json").exists():
        raise FileExistsError(f"{out} 里已经有 storyboard.json，请换个输出文件夹")

    U = [
        dict(m=m, no=str(s["no"]), name=f"镜{s['no']}" + (f"_{k + 1}" if s.get("frames") else ""))
        for s in D["shots"]
        for k, m in enumerate(s.get("frames") or [s.get("media") or {}])
    ]
    L = [u for u in U if "film" in u["m"]]
    todo = sorted(L, key=lambda u: -(u["m"]["film"][1] - u["m"]["film"][0]) if isinstance(u["m"]["film"], list) else 0)
    chunk = max(30, fps * 3)
    Q = []
    for s in todo:
        f = s["m"]["film"]
        a, z = (round(f[0] * fps), round(f[1] * fps)) if isinstance(f, list) else (round(f * fps), round(f * fps) + 1)
        s["_n"] = (a, z)
        Q += [(s, x, min(x + chunk, z)) for x in range(a, z, chunk)]

    F = {}
    total = sum(z - a for _, a, z in Q)
    fx = {}
    errs = []
    channel = os.environ.get("JIANJI_BROWSER") or sysutil.browser() or "chrome"
    async with async_playwright() as p:
        b = await p.chromium.launch(channel=channel, args=["--autoplay-policy=no-user-gesture-required"])

        async def work():
            g = await b.new_page()
            g.on("pageerror", lambda e: errs.append(str(e)))

            async def guard(r):
                await (r.abort() if r.request.method != "GET" else r.continue_())

            await g.route("**/api/**", guard)
            await g.goto(url)
            await g.wait_for_function("window.READY||window.LOAD_ERROR", timeout=60000)
            if e := await g.evaluate("window.LOAD_ERROR"):
                raise RuntimeError(e)
            if not cur and not await g.evaluate(
                "()=>{if(typeof ED==='undefined')return true;ED.apply(ED.blank());return JSON.stringify(ED.doc.fx||{})==='{}'&&!Object.keys(ED.doc.texts).length&&!ED.doc.theme}"
            ):
                raise RuntimeError("没能去掉播放器里的手动修改")
            await g.evaluate(
                "()=>{window.__s=document.createElement('canvas');__s.width=960;__s.height=540;__s.getContext('2d').imageSmoothingQuality='high'}"
            )
            while Q:
                s, a, z = Q.pop(0)
                no = s["no"]
                if no not in fx:
                    fx[no] = None
                    fx[no] = await g.evaluate(
                        "t=>{try{const s=D.shots.find(s=>s.start<=t&&t<s.end);return s?FXE.list(s.i).map(e=>[e.k,e.n]):[]}catch(e){return []}}",
                        a / fps + 0.06,
                    )
                for n in range(a, z):
                    d = await g.evaluate(
                        "async t=>{await renderAt(t);__s.getContext('2d').drawImage(document.getElementById('c'),0,0,960,540);return __s.toDataURL('image/jpeg',.95)}",
                        n / fps + 0.004,
                    )
                    F[s["name"], n] = base64.b64decode(d.split(",", 1)[1])
                    if len(F) % 600 == 0:
                        print(f"{len(F)}/{total} 帧，{len(F) / max(time.time() - t0, 1e-6):.0f} 帧/秒", flush=True)

        await asyncio.gather(*[work() for _ in range(min(4, max(1, len(Q))))])
        await b.close()

    if errs:
        raise RuntimeError("工程报错：" + errs[0])

    for u in U:
        m = u["m"]
        if "_n" not in u:
            for k in ("src", "draw"):
                if m.get(k):
                    m[k] = str((base / os.path.expanduser(m[k])).resolve())
            continue
        a, z = u["_n"]
        clip = z - a > 1
        no = u["name"]
        name = no + ("." + ("mp4" if clip else "png"))
        if clip:
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-framerate", str(fps), "-c:v", "mjpeg", "-i", "-", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(out / name)],
                input=b"".join(F[no, n] for n in range(a, z)),
                check=True,
            )
        else:
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "image2pipe", "-c:v", "mjpeg", "-i", "-", str(out / name)],
                input=F[no, a],
                check=True,
            )
        m.pop("film")
        m.update({"src": name, **({"in": 0, "out": round((z - a) / fps, 3)} if clip else {})})

    for s in D["shots"]:
        no = str(s["no"])
        if fx.get(no):
            g = {}
            for k, n in fx[no]:
                if n not in g.setdefault(k, []):
                    g[k].append(n)
            s["fx"] = {k: v[0] if len(v) == 1 else v for k, v in g.items()}
    sb = out / "storyboard.json"
    sb.write_text(json.dumps(D, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(L)} 处画面，{total} 帧，{time.time() - t0:.0f} 秒 → {out}")
    return sb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url", help="工程预览地址（含 ?export=1）")
    ap.add_argument("src", type=Path, help="分镜.json")
    ap.add_argument("out", type=Path, help="输出目录")
    ap.add_argument("--project", type=Path, help="工程目录（读取 project.json 中的 fps）")
    ap.add_argument("--fps", type=int, default=0)
    ap.add_argument("--cur", "--当前", dest="cur", action="store_true")
    a = ap.parse_args()
    fps = a.fps
    if not fps and a.project and (a.project / "project.json").is_file():
        fps = int(json.loads((a.project / "project.json").read_text(encoding="utf-8")).get("fps") or 30)
    fps = fps or 30
    asyncio.run(capture(a.url, a.src, a.out, a.cur, fps))


if __name__ == "__main__":
    main()
