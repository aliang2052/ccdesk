"""查换人头和切镜头是不是同一帧。逐个换条点渲染前后各 6 帧，跳变只能有 1 次，而且必须正好在换条那一帧。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from studio_cli import check_args

args = check_args(__doc__)
import asyncio, json, base64, io
import numpy as np
from PIL import Image
from playwright.async_api import async_playwright

F = args.fps
edit = args.project / "edit.json"
if not edit.is_file():
    sys.exit("工程缺少 edit.json，无法确定口播换条点")
pieces = json.loads(edit.read_text(encoding="utf-8")).get("pieces")
if not pieces:
    sys.exit("edit.json 缺少口播分段 pieces，无法对帧")
t, B = 0, []
for piece in pieces:
    if t:
        B.append(t)
    t += round((piece[1] - piece[0]) * F)
JS="async t=>{await window.renderAt(t);const c=document.createElement('canvas');c.width=480;c.height=270;c.getContext('2d').drawImage(document.getElementById('c'),0,0,480,270);return c.toDataURL('image/jpeg',.9)}"
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch(channel=__import__('os').environ.get('JIANJI_BROWSER','chrome'));out={}
        async def w(k):
            g=await b.new_page();await g.goto(args.url);await g.wait_for_function('window.READY')
            for f in B[k::4]:
                im=[np.asarray(Image.open(io.BytesIO(base64.b64decode((await g.evaluate(JS,(max(0,min(n,t-1))+.2)/F)).split(',')[1]))).convert('RGB')).astype(int) for n in range(f-6,f+7)]
                d=[np.abs(y-x) for x,y in zip(im,im[1:])];pip=np.array([x[202:252,18:68].mean() for x in d]);al=np.array([x.mean() for x in d])
                out[f]=(pip,al)
        await asyncio.gather(*(w(k) for k in range(4)));await b.close();bad=0
        for f in B:
            pip,al=out[f];hit=[]
            for nm,d in(('圆窗',pip),('整屏',al)):
                m=np.median(d)
                hit+=[(nm,i-5) for i in range(12) if d[i]>max(9,4*m+3)]
            off=[h for h in hit if h[1]!=0];bad+=bool(off);print(f'{f/F:7.2f}s 跳变帧差 {hit}', '← 看一下' if off else '')
        print('换条点',len(B),'处，需要看的',bad)
asyncio.run(main())
