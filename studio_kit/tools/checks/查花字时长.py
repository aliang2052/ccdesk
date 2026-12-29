"""查花字在画面上露多久。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from studio_cli import check_args

args = check_args(__doc__, export=True)
import asyncio, re
from playwright.async_api import async_playwright

JS=r"""fps=>{const step=Math.max(1,Math.round(fps/15)),blank=Object.assign(document.createElement('canvas'),{width:192,height:108}),ctx=Object.assign(document.createElement('canvas'),{width:32,height:18}).getContext('2d'),kv=E.video,kt=CanvasRenderingContext2D.prototype.fillText,kf=FXE.text;let now=0,shot=0;const m={},say=(s,z)=>{s=String(s);if(z<70||!s.trim())return;const L=m[s]=m[s]||[];const q=L[L.length-1];if(q&&now-q[1]<Math.max(.12,1.5*step/fps)){q[1]=now;q[3]=shot}else L.push([now,now,shot,shot,z])};
E.video=()=>blank;CanvasRenderingContext2D.prototype.fillText=function(s,...r){const z=parseFloat((this.font.match(/([\d.]+)px/)||[])[1]);if(this.globalAlpha>.5)say(s,z)};FXE.text=(id,c,s,x,t,t0)=>{if(t>=FXE.when(id,t0,.25)&&c.globalAlpha>.5)say(s,x.size)};
const errs=new Set();try{for(const s of D.shots)for(let f=Math.round(s.start*fps),z=Math.round(s.end*fps);f<z;f+=step){now=(f+.5)/fps;shot=s.i;ctx.reset();ctx.scale(1/60,1/60);try{(typeof VIS==="undefined"?frame:VIS[s.i])(ctx,now)}catch(e){errs.add(s.i+':'+e.message)}}}finally{E.video=kv;CanvasRenderingContext2D.prototype.fillText=kt;FXE.text=kf}
return [Object.entries(m).flatMap(([k,L])=>L.map(q=>[k,+q[0].toFixed(2),+(q[1]-q[0]+step/fps).toFixed(2),q[2],q[3],Math.round(q[4])])).sort((a,b)=>a[1]-b[1]),[...errs]]}"""
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch(channel=__import__('os').environ.get('JIANJI_BROWSER','chrome')); g=await b.new_page(); await g.goto(args.url); await g.wait_for_function('window.READY',timeout=60000)
        r,e=await g.evaluate(JS,args.fps); print('共检测到',len(r),'条花字，绘制错误：',e or '无')
        for w,a,d,i,j,z in r:
            if re.fullmatch(r'\d+',w) and d<.3: continue
            print('短 ' if d<2 else '   ',f'第 {i} 镜 {a:.2f} 秒  “{w}”  露出 {d:.2f} 秒')
        await b.close()
asyncio.run(main())
