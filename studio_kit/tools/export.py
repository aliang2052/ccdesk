"""视频导出器：多页并行 RGBA 无损流式传帧（支持 4K）→ 拼接混音 → 全片解码自查 → 输出成品。
由 studio_srv.py 以独立子进程调用，进度 JSON 逐行写到标准输出。
支持显式 --project 指定工程目录，从 project.json 读取 fps，读取完整快照（--job）。"""
import argparse
import asyncio
import base64
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

# 兼容独立脚本执行与包导入
_HERE = Path(__file__).resolve().parent
if str(_HERE.parent.parent) not in sys.path:
    sys.path.insert(0, str(_HERE.parent.parent))

from studio_kit.tools import audio_mix, sysutil

JS_STREAM = """async ({f0, f1, fps, url}) => {
  const c = document.getElementById('c'); let b, last;
  const send = async (n, body) => {
    for (let k = 0; ; k++) {
      try { return await fetch(url + n, {method: 'POST', mode: 'no-cors', body}); }
      catch (e) {
        if (k > 4) throw e;
        window.RESEND = (window.RESEND || 0) + 1;
        await new Promise(r => setTimeout(r, 200 * (k + 1)));
      }
    }
  };
  for (let n = f0; n < f1; n++) {
    await window.renderAt(n / fps + .004);
    const f = new VideoFrame(c, {timestamp: 0}), o = {format: 'RGBA'};
    b ||= new ArrayBuffer(f.allocationSize(o));
    await f.copyTo(b, o); f.close();
    const body = new Blob([b]);
    await last; last = send(n, body);
    if (n % 24 === 0) window.gc && gc();
  }
  await last;
}"""

OK_RESP = b"HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n"
CRF = {"high": "14", "mid": "19", "low": "25"}


def say(**k):
    print(json.dumps(k, ensure_ascii=False), flush=True)


async def receiver(sinks, size, on):
    """本机收帧端口：/key/worker/frame。校验帧号连续且字节数精确。"""
    key = secrets.token_hex(12)
    want = {}

    async def serve(r, w):
        try:
            while True:
                try:
                    head = (await r.readuntil(b"\r\n\r\n")).decode("latin1")
                except asyncio.IncompleteReadError:
                    return
                p = head.split(" ", 2)[1].split("/")
                m = re.search(r"content-length:\s*(\d+)", head, re.I)
                if len(p) != 4 or p[1] != key or not m:
                    return
                n = int(m[1])
                i, k = int(p[2]), int(p[3])
                ff, f0 = sinks[i]
                try:
                    data = await r.readexactly(n)
                except asyncio.IncompleteReadError:
                    return
                if n == size and k == want.get(i, f0) - 1:
                    w.write(OK_RESP)
                    await w.drain()
                    continue
                if n != size or k != want.setdefault(i, f0):
                    on(RuntimeError(f"第 {k} 帧收得不对（{n} 字节，该收第 {want[i]} 帧）"))
                    return
                want[i] += 1
                ff.stdin.write(data)
                await ff.stdin.drain()
                on(None)
                w.write(OK_RESP)
                await w.drain()
        except (ConnectionError, OSError) as e:
            on(RuntimeError(f"编码中断：{e!r}"))
        finally:
            w.close()

    srv = await asyncio.start_server(serve, "127.0.0.1", 0, limit=1 << 24)
    port = srv.sockets[0].getsockname()[1]
    return srv, f"http://127.0.0.1:{port}/{key}/"


async def render(a, f0: int, N: int, fps: int):
    from playwright.async_api import async_playwright

    nw = max(1, min(4, N // max(1, fps * 2)))
    cut = [f0 + round(N * i / nw) for i in range(nw + 1)]
    done = [0] * nw
    procs = []
    h = a.width * 9 // 16
    ext = "mov" if a.format == "mov" else "mp4"
    pix = "yuv422p10le" if ext == "mov" else "yuv420p"
    codec = (
        ["-c:v", "prores_ks", "-profile:v", "3", "-vendor", "apl0"]
        if ext == "mov"
        else ["-c:v", "libx264", "-preset", "medium", "-crf", "12" if a.format == "gif" else CRF[a.quality], "-g", str(fps * 2)]
    )
    vf = (
        f"scale={a.width}:{h}:in_range=pc:out_range=tv:out_color_matrix=bt709:"
        f"flags=lanczos+accurate_rnd+full_chroma_int,format={pix},"
        f"setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709"
    )
    channel = os.environ.get("JIANJI_BROWSER") or sysutil.browser() or "chrome"
    async with async_playwright() as p:
        b = await p.chromium.launch(
            channel=channel,
            args=["--autoplay-policy=no-user-gesture-required", "--js-flags=--expose-gc"],
        )
        try:
            pages = []
            target_url = a.url + ("&hd=1" if a.width > 1920 else "")
            for i in range(nw):
                say(stage="准备", pct=1 + i, detail=f"加载素材 {i + 1}/{nw}")
                g = await b.new_page(viewport=dict(width=1280, height=720))
                await g.goto(target_url)
                await g.wait_for_function("window.READY||window.LOAD_ERROR", timeout=120000)
                err = await g.evaluate("window.LOAD_ERROR")
                assert not err, err
                await g.wait_for_function("window.VIDEO_BAD!==undefined", timeout=60000)
                bad = await g.evaluate("window.VIDEO_BAD")
                assert not bad, f"素材读不出来：{bad}"
                pages.append(g)

            if a.format in ("png", "zip"):
                (a.job / "png").mkdir(exist_ok=True)
                png_js = "async t=>{await window.renderAt(t);return document.getElementById('c').toDataURL('image/png')}"

                async def pics(i):
                    for n in range(cut[i], cut[i + 1]):
                        d = await pages[i].evaluate(png_js, n / fps + 0.004)
                        f = a.job / "png" / f"{n - f0 + 1:05d}.png"
                        f.write_bytes(base64.b64decode(d.split(",", 1)[1]))
                        done[i] += 1
                        say(stage="逐帧渲染", pct=round(5 + 85 * sum(done) / N, 1), detail=f"{sum(done)} / {N} 帧")

                await asyncio.gather(*(pics(i) for i in range(nw)))
                return nw

            t0 = time.time()
            # 用 VideoFrame 读取画布真实物理像素（避免 hd.js 覆盖 c.width getter 返回逻辑 1920 导致 4K 校验失败）
            cw, ch = await pages[0].evaluate(
                "(()=>{const c=document.getElementById('c'),f=new VideoFrame(c,{timestamp:0});const r=[f.codedWidth,f.codedHeight];f.close();return r})()"
            )
            W, H = int(cw), int(ch)
            sinks = {}
            k = 0
            bad_fut = asyncio.get_running_loop().create_future()
            for i in range(nw):
                ff = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-v", "error", "-y",
                    "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-framerate", str(fps), "-i", "-",
                    "-vf", vf, *codec, "-threads", "3",
                    "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-video_track_timescale", "15360",
                    str(a.job / f"{i}.{ext}"),
                    stdin=asyncio.subprocess.PIPE,
                    limit=1 << 24,
                )
                procs.append(ff)
                sinks[i] = (ff, cut[i])

            def on(err):
                nonlocal k
                if err:
                    if not bad_fut.done():
                        bad_fut.set_exception(err)
                    return
                k += 1
                el = max(time.time() - t0, 1e-6)
                rem = el / k * (N - k)
                if k % 10 == 0 or k == N:
                    say(
                        stage="逐帧渲染",
                        pct=round(5 + 83 * k / N, 1),
                        detail=f"{k} / {N} 帧，{k / el:.1f} 帧/秒",
                        eta=f"{int(rem // 60)} 分 {int(rem % 60):02d} 秒" if k > 60 else "",
                    )

            srv, url = await receiver(sinks, W * H * 4, on)

            async def work(i):
                await pages[i].evaluate(JS_STREAM, dict(f0=cut[i], f1=cut[i + 1], fps=fps, url=f"{url}{i}/"))
                resend = await pages[i].evaluate("window.RESEND||0")
                if resend:
                    print(f"第 {i} 路重发过 {resend} 次", file=sys.stderr)
                ff = procs[i]
                ff.stdin.close()
                assert await ff.wait() == 0, "编码失败"

            job = asyncio.gather(*(work(i) for i in range(nw)))
            try:
                await asyncio.wait({job, bad_fut}, return_when=asyncio.FIRST_COMPLETED)
                if bad_fut.done():
                    bad_fut.result()
                await job
            finally:
                job.cancel()
                bad_fut.cancel()
                await asyncio.gather(job, return_exceptions=True)
                srv.close()
            assert k == N, f"只收到 {k}/{N} 帧"
        finally:
            for f in procs:
                if f.returncode is None:
                    f.kill()
            await b.close()
    return nw


def check(f: Path, N: int, fps: int, partial: bool):
    import numpy as np

    p = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-i", str(f), "-vf", "scale=160:90", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
        stdout=subprocess.PIPE,
    )
    q = []
    n = 0
    fl = []
    bk = []
    while len(d := p.stdout.read(14400)) == 14400:
        x = np.frombuffer(d, np.uint8).astype(np.float32)
        q = (q + [x])[-3:]
        if x.mean() < 2:
            bk.append(round(n / fps, 2))
        if len(q) == 3:
            a, c, z = np.abs(q[0] - q[1]).mean(), np.abs(q[1] - q[2]).mean(), np.abs(q[0] - q[2]).mean()
            if min(a, c) > 5 and z < 0.4 * min(a, c):
                fl.append(round((n - 1) / fps, 2))
        n += 1
        if n % max(1, fps * 2) == 0:
            say(stage="全片自查", pct=round(91 + 8 * n / N, 1), detail=f"{n} / {N} 帧", eta="")
    p.wait()
    e = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(f), "-vn", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    ).stderr
    m_i = re.findall(r"I:\s+(-?[\d.]+) LUFS", e)
    m_pk = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", e)
    lufs, pk = (float(m_i[-1]), float(m_pk[-1])) if (m_i and m_pk) else (None, None)
    w = []
    if n != N:
        w.append(f"帧数不对 {n}/{N}")
    if fl:
        w.append(f"疑似闪帧：{fl[:8]} 秒")
    if not partial and (lufs is None or not (-16.5 <= lufs <= -13.5 and pk <= -1)):
        w.append(f"响度异常：{lufs} LUFS，峰值 {pk} dB")
    return dict(frames=n, flash=fl, black=[bk[0], bk[-1], len(bk)] if bk else [], lufs=lufs, peak=pk), w


def _verify_media_manifest(root: Path, job: Path) -> list[str]:
    mf = job / "media_manifest.json"
    if not mf.is_file():
        return []
    warns = []
    try:
        saved = json.loads(mf.read_text(encoding="utf-8"))
        for rel, mt in saved.items():
            p = root / rel
            if not p.is_file() or p.stat().st_mtime_ns != mt:
                warns.append(f"导出期间素材发生变动：{rel}")
    except (OSError, ValueError):
        pass
    return warns


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", type=Path, required=True, help="项目工程目录")
    ap.add_argument("--url", required=True)
    ap.add_argument("--job", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--format", default="mp4")
    ap.add_argument("--quality", default="high")
    ap.add_argument("--range", type=float, nargs=2)
    a = ap.parse_args()

    root = a.project.resolve()
    snap_proj = a.job / "project.json"
    pf = snap_proj if snap_proj.is_file() else (root / "project.json")
    P = json.loads(pf.read_text(encoding="utf-8"))
    fps = int(P.get("fps") or 30)
    total = round(P["shots"][-1]["end"] * fps)
    f0, f1 = (max(0, round(a.range[0] * fps)), min(total, round(a.range[1] * fps))) if a.range else (0, total)
    N = f1 - f0
    assert N > 0, "导出区间是空的"

    edits = json.loads((a.job / "edits.json").read_text(encoding="utf-8"))
    full = not a.range
    ff = lambda *c: subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, c)], check=True)

    mix = None
    if a.format not in ("png", "zip", "gif"):
        say(stage="准备声音", pct=1, detail="")
        mix = root / await asyncio.to_thread(audio_mix.build, root, edits.get("audio"), pf)

    def finish(src: Path, rep=None, warn=()):
        all_warn = [*warn, *_verify_media_manifest(root, a.job)]
        out = a.out.with_name(a.out.stem + "_待复核" + a.out.suffix) if all_warn else a.out
        assert not out.exists(), "目标文件已存在，没有覆盖"
        shutil.move(str(src), str(out))
        say(
            stage="完成",
            pct=100,
            detail=f"{out.stat().st_size / 1e6:.1f} MB",
            eta="",
            out=str(out),
            report=rep,
            warn="；".join(all_warn),
        )

    if a.format == "wav":
        t = a.job / "声音.wav"
        await asyncio.to_thread(ff, "-ss", f0 / fps, "-i", mix, "-t", N / fps, "-c:a", "pcm_s24le", "-ar", 48000, t)
        return finish(t)

    nw = await render(a, f0, N, fps)
    if a.format in ("png", "zip"):
        fs = sorted((a.job / "png").iterdir())
        assert len(fs) == N, f"帧数不对 {len(fs)}/{N}"
        if a.width < 1920:
            for f in fs:
                await asyncio.to_thread(ff, "-i", f, "-vf", f"scale={a.width}:-1:flags=lanczos", f.with_suffix(".s.png"))
                sysutil.atomic_replace(f.with_suffix(".s.png"), f)
        if a.format == "png":
            return finish(fs[0])
        import zipfile

        with zipfile.ZipFile(a.job / "序列.zip", "w", zipfile.ZIP_STORED) as z:
            for f in fs:
                z.write(f, f.name)
        shutil.rmtree(a.job / "png")
        return finish(a.job / "序列.zip")

    say(stage="合成画面和声音", pct=89, detail="", eta="")
    ext = "mov" if a.format == "mov" else "mp4"
    (a.job / "l.txt").write_text("".join(f"file '{i}.{ext}'\n" for i in range(nw)), encoding="utf-8")
    lst = ["-f", "concat", "-safe", 0, "-i", a.job / "l.txt"]
    if a.format == "gif":
        t = a.job / "动图.gif"
        await asyncio.to_thread(
            ff, *lst,
            "-vf", "fps=15,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4",
            "-loop", 0, t,
        )
        return finish(t)

    au = ["-c:a", "pcm_s24le"] if ext == "mov" else (["-c:a", "copy"] if full else ["-c:a", "aac", "-b:a", "320k"])
    tmp = a.job / f"待复核.{ext}"
    await asyncio.to_thread(
        ff, *lst, "-ss", f0 / fps, "-i", mix,
        "-map", "0:v", "-map", "1:a", "-c:v", "copy", *au, "-t", N / fps, "-movflags", "+faststart", tmp,
    )
    rep, warn = await asyncio.to_thread(check, tmp, N, fps, not full)
    finish(tmp, rep, warn)


async def run():
    task = asyncio.current_task()
    if not sysutil.WIN:
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await main()
    except asyncio.CancelledError:
        say(error="已取消", eta="")
        sys.exit(143)
    except Exception as e:
        say(error=f"导出出错：{e}"[:400], eta="")
        print(repr(e), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(run())
