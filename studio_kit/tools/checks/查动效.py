"""查动效够不够：1) 登记了几处、几种；2) 画面定住超过 2 秒的镜头（不算小圆窗和字幕）；3) 短于 1.5 秒的镜头。规则 5.1.1、5.5。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from studio_cli import check_args

args = check_args(__doc__, export=True)
import asyncio, re
import numpy as np
from playwright.async_api import async_playwright

STEP=.25; JS="""async t=>{await renderAt(t);const c=window.__q||(window.__q=Object.assign(document.createElement('canvas'),{width:480,height:270}));const g=c.getContext('2d',{willReadFrequently:true});g.drawImage(document.getElementById('c'),0,0,480,270);g.fillStyle='#000';g.fillRect(0,185,80,85);g.fillRect(80,232,400,38);const d=g.getImageData(0,0,480,270).data,o=new Uint8Array(480*270);for(let i=0;i<o.length;i++)o[i]=(d[i*4]+2*d[i*4+1]+d[i*4+2])>>2;let s='';for(let i=0;i<o.length;i+=8192)s+=String.fromCharCode(...o.subarray(i,i+8192));return btoa(s)}"""
async def main():
    import base64
    async with async_playwright() as p:
        b=await p.chromium.launch(channel=__import__('os').environ.get('JIANJI_BROWSER','chrome'))
        async def page(): g=await b.new_page(); await g.goto(args.url); await g.wait_for_function('window.READY'); return g
        G=[await page() for _ in range(3)]; D=await G[0].evaluate('({dur:D.DUR,shots:D.shots})'); T=[round(i*STEP+.1,3) for i in range(int((D['dur']-.2)/STEP))]; F=[None]*len(T); n=len(T)//3+1
        async def run(k):
            for i in range(k*n,min(len(T),k*n+n)): F[i]=np.frombuffer(base64.b64decode(await G[k].evaluate(JS,T[i])),np.uint8).astype(np.int16)
        await asyncio.gather(*[run(k) for k in range(3)])
        names, own = await G[0].evaluate("""()=>[
          D.shots.flatMap(s=>FXE.origin(s.i).filter(e=>e.k!=='bg').map(e=>e.n)),
          (window.OWNFX||[]).length]""")
        await b.close()
    s = (args.project / 'scenes.js').read_text(encoding='utf-8')
    micro = len(re.findall(r"(?:wiggle|alive|live|sway)[(]", s))
    print(f'登记 {len(names)} 处、{len(set(names))} 种；另有专属动效 {own} 处；微动 {micro} 处代码')
    from collections import Counter
    print('用了两次以上：',{k:v for k,v in Counter(names).items() if v>1})
    if not T:
        print('片长不足，无法判断定格')
        return
    sh=lambda t: next(q['i'] for q in D['shots'] if q['start']<=t<q['end']); a=0; bad=[]
    mv=[(np.abs(y-x)>5).mean()>.0006 for x,y in zip(F,F[1:])]+[True]
    for i,m in enumerate(mv):
        if m:
            if T[i]-T[a]>=2: bad.append((sh(T[a]),T[a],T[i]))
            a=i+1
    print('短于 1.5 秒的镜头：',[f"第{q['i']}镜 {q['end']-q['start']:.2f}" for q in D['shots'] if q['end']-q['start']<1.49] or '没有')
    print('定住超过 2 秒：',[f'第{i}镜 {x:.1f}–{y:.1f}' for i,x,y in bad] or '没有')
asyncio.run(main())
