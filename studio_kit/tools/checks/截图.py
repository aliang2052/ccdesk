"""按成片秒截图拼成一张大图，自己看画面用。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from studio_cli import check_args

args = check_args(__doc__, export=True)
import asyncio, base64, io, math
from PIL import Image, ImageDraw
from playwright.async_api import async_playwright

out, C, TS = args.out, args.columns, []
if not 1 <= C <= 1080:
    sys.exit("列数应在 1 到 1080 之间")
for x in args.times:
    try:
        if ':' not in x:
            TS.append(float(x))
            continue
        a, b, step = map(float, x.split(':'))
        if not 0 <= a < b or step <= 0:
            raise ValueError
        TS.extend(a + i * step for i in range(math.ceil((b-a)/step)) if a + i * step < b)
    except (ValueError, OverflowError):
        sys.exit(f"时间格式错误：{x}，请用秒数或 起:止:正间隔")
if not TS or any(not math.isfinite(t) or t < 0 for t in TS):
    sys.exit("请指定有效的非负时间点")
w = 1920//C; h = w*9//16
JS = "async([t,w,h])=>{await renderAt(t);const c=document.createElement('canvas');c.width=w;c.height=h;c.getContext('2d').drawImage(document.getElementById('c'),0,0,w,h);return c.toDataURL('image/jpeg',.9)}"
async def main():
    S = Image.new('RGB', (w*C, h*((len(TS)-1)//C+1))); err = set()
    async with async_playwright() as p:
        b = await p.chromium.launch(channel=__import__('os').environ.get('JIANJI_BROWSER','chrome'))
        async def run(k):
            g = await b.new_page(); g.on('pageerror', lambda e: err.add(str(e)[:200])); await g.goto(args.url); await g.wait_for_function('window.READY', timeout=60000)
            for i, t in list(enumerate(TS))[k::2]:
                im = Image.open(io.BytesIO(base64.b64decode((await g.evaluate(JS, [t, w, h])).split(',')[1]))); ImageDraw.Draw(im).text((4, 2), f'{t:.3f}', fill=(255, 60, 255), font_size=16); S.paste(im, (i%C*w, i//C*h))
        await asyncio.gather(*[run(k) for k in range(min(2, len(TS)))]); S.save(out); print(err or '没有报错', flush=True); await b.close()
asyncio.run(main())
