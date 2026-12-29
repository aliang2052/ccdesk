"""查素材时间：写死某一秒却当视频放（来回抽）、播放速度和画面时间对不上、慢放、放到头。不真的播放，几秒跑完。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from studio_cli import check_args

args = check_args(__doc__)

from playwright.sync_api import sync_playwright

JS = """fps=>{const c=Object.assign(document.createElement('canvas'),{width:32,height:18}).getContext('2d'),blank=Object.assign(document.createElement('canvas'),{width:192,height:108}),v=E.video,out={},DT=Math.max(1,Math.round(fps/15))/fps;let last={},L;
E.video=(k,ts,r=1,sl=0)=>{L[k+'#'+sl]=[ts,r];return blank};let n=0;
try{for(const s of D.shots){last={};for(let t=s.start+.5/fps;t<s.end;t+=DT){L={};c.reset();c.scale(1/60,1/60);(typeof VIS==="undefined"?frame:VIS[s.i])(c,t,true);n++;for(const k in L){if(k.startsWith('aroll'))continue;const [ts,r]=L[k],p=last[k];if(p&&r>0){const sp=(ts-p[0])/DT;const w=Math.abs(sp)<.01?'写死不动却当视频放':Math.abs(sp-r)>.05?'速度对不上':r<.99?'慢放':'';if(w){const q=(out[s.i+' '+k+' '+w]??=[t,t,sp,r]);q[1]=t}}}last=L}}}finally{E.video=v}return [n,out]}"""
with sync_playwright() as p:
    b = p.chromium.launch(channel=__import__('os').environ.get('JIANJI_BROWSER','chrome')); g = b.new_page(); g.goto(args.url); g.wait_for_function('window.READY')
    n, o = g.evaluate(JS, args.fps); print(f'查了 {n} 个时间点，{len(o)} 处有问题')
    for k, (a, e, sp, r) in o.items(): print(f'  {k}：{a:.2f}–{e:.2f} 秒，画面每秒走 {sp:.2f}，写的速度 {r}')
    b.close()
