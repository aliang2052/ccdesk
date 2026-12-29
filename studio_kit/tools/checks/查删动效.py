"""逐处去掉动效，看画面会不会变黑、变空。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from studio_cli import check_args

args = check_args(__doc__, export=True)
import asyncio
from playwright.async_api import async_playwright

JS="""async ids=>{const cv=document.getElementById('c'),q=document.createElement('canvas');q.width=64;q.height=36;const g=q.getContext('2d',{willReadFrequently:true});
const look=async t=>{await window.renderAt(t);g.drawImage(cv,0,0,64,36);const d=g.getImageData(0,0,64,32).data;let m=0,v=0,n=64*32;for(let i=0;i<n;i++){const y=.3*d[i*4]+.59*d[i*4+1]+.11*d[i*4+2];m+=y;v+=y*y}m/=n;return [m,Math.sqrt(Math.max(0,v/n-m*m))]};
const out=[];const base=ED.doc.fx;for(const id of ids){const i=+id.split('/')[0],s=D.shots.find(x=>x.i===i),T=[.04,.12,.3,.5,.7,.88,.97].map(k=>s.start+(s.end-s.start)*k);
 for(const t of T){try{ED.doc.fx={};const a=await look(t);ED.doc.fx={[i]:FXE.origin(i).filter(e=>e.id!==id)};const b=await look(t);if((b[1]<4&&a[1]>8)||(b[0]<6&&a[0]>14))out.push([id,+t.toFixed(2),a.map(Math.round),b.map(Math.round)])}catch(e){out.push([id,t,String(e)])}}}
ED.doc.fx=base;return out}"""
async def main():
  async with async_playwright() as p:
    b=await p.chromium.launch(channel=__import__('os').environ.get('JIANJI_BROWSER','chrome'));errs=set()
    async def page():
      g=await b.new_page();await g.route('**/*',lambda r:r.abort() if r.request.method!='GET' else r.continue_())
      g.on('console',lambda m:m.type in('error','warning') and errs.add(m.text[:200]));g.on('pageerror',lambda e:errs.add('页面错误 '+str(e)[:200]))
      await g.goto(args.url);await g.wait_for_function("window.READY&&window.renderAt&&typeof FXE!=='undefined'");return g
    P=[await page() for _ in range(5)]
    ids=await P[0].evaluate("D.shots.flatMap(s=>FXE.origin(s.i).map(e=>e.id))");print(len(ids),'处')
    R=await asyncio.gather(*(g.evaluate(JS,ids[k::5]) for k,g in enumerate(P)))
    for r in sum(R,[]):print(r)
    print('报错',errs);await b.close()
asyncio.run(main())
