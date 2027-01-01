"""全片实时播放查闪帧和卡顿，每段 28 秒，相邻段重叠 1 秒，两路并行。"""
import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from studio_cli import check_args

args = check_args(__doc__)
from playwright.async_api import async_playwright

# 在页面内只保留最近两张不同画面，避免把全片 JPEG 传回 Python。
JS = """async ([start, end, fps]) => {
  const c = Object.assign(document.createElement('canvas'), {width:192,height:108});
  const ctx = c.getContext('2d', {willReadFrequently:true}), src = document.getElementById('c');
  const diff = (a,b) => {
    let sum = 0;
    for (let i=0;i<a.length;i++) sum += Math.abs(a[i]-b[i]);
    return sum/a.length;
  };
  player.seek(start);
  await new Promise(r=>setTimeout(r,1500));
  player.play();
  const begin = performance.now(), flashes = [], sync = [];
  let prev, last, delta, lastT, count=0, distinct=0, gap=0, time=start, wall=begin;
  try {
    do {
      await new Promise(requestAnimationFrame);
      const now = performance.now();
      gap = Math.max(gap,now-wall); wall = now;
      time = player.t;
      const shown = E.shownTime('aroll');
      if (shown != null) sync.push(Math.abs(shown-time)*1000);
      ctx.drawImage(src,0,0,c.width,c.height);
      const pixels = ctx.getImageData(0,0,c.width,c.height).data;
      const gray = new Uint8Array(pixels.length/4);
      for (let i=0,j=0;i<gray.length;i++,j+=4)
        gray[i]=(pixels[j]*77+pixels[j+1]*150+pixels[j+2]*29)>>8;
      count++;
      const d = last ? diff(gray,last) : Infinity;
      if (d>.05) {
        if (prev && Math.min(d,delta)>5 && diff(prev,gray)<.4*Math.min(d,delta))
          flashes.push(+lastT.toFixed(3));
        prev=last; last=gray; lastT=time; delta=d; distinct++;
      }
    } while (time<end-1/fps && wall-begin<(end-start+8)*1000);
  } finally { player.pause(); }
  sync.sort((a,b)=>a-b);
  return {time,count,distinct,gap,flashes,bad:window.VIDEO_BAD,
          median:sync[Math.floor(sync.length/2)],max:sync.at(-1)};
}"""


async def main():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel=os.getenv("JIANJI_BROWSER", "chrome"),
                                           args=["--autoplay-policy=no-user-gesture-required"])
        try:
            async def worker(offset):
                page = await browser.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)[:200]))
                await page.goto(args.url)
                await page.wait_for_function("window.READY", timeout=60000)
                duration = await page.evaluate("D.DUR")
                start = offset
                while start < duration:
                    end = min(start + 28, duration)
                    result = await asyncio.wait_for(page.evaluate(JS, [start, end, args.fps]), 80)
                    t = result["time"]
                    sync = (f"中位 {result['median']:.0f}ms，最大 {result['max']:.0f}ms"
                            if result.get("median") is not None else "无口播数据")
                    rate = result["distinct"] / max(t - start, 1 / args.fps)
                    print(f"{start}–{t:.2f} 秒，采样 {result['count']} 次，不同画面 {rate:.1f} 张/秒，"
                          f"最长刷新间隔 {result['gap']:.0f}ms，口播音画差 {sync}，"
                          f"闪帧 {result['flashes']}，坏素材 {result.get('bad')}，报错 {errors[:3]}", flush=True)
                    if t < end - 1 / args.fps:
                        raise RuntimeError(f"播放未到达 {end:.2f} 秒，请检查混音和素材")
                    errors.clear()
                    start += 54

            await asyncio.gather(worker(0), worker(27))
        finally:
            await browser.close()


try:
    asyncio.run(main())
except TimeoutError:
    sys.exit("播放检查超时，请检查播放器和素材")
except RuntimeError as exc:
    sys.exit(str(exc))
