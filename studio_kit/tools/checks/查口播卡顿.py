"""模拟高刷新率屏幕播放，数口播视频被暂停、被拽动几次，画面隔多久才换一张。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from studio_cli import check_args

args = check_args(__doc__)
import math
from playwright.sync_api import sync_playwright

a, n = args.start, args.duration
if not (math.isfinite(a) and math.isfinite(n) and a >= 0 and n > 0):
    sys.exit("起点须为非负数，时长须为正数")
JS = """async([a,n])=>{const el=E.allVideos?[...E.allVideos()].map(v=>v.el||v).find(v=>/aroll/.test(v.src||v.currentSrc||'')):null;if(!el)return '找不到口播视频';let p=0,s=0,on=false,raf=0;el.addEventListener('pause',()=>on&&p++);el.addEventListener('seeking',()=>on&&s++);
player.seek(a);await new Promise(r=>setTimeout(r,1200));player.play();await new Promise(r=>setTimeout(r,800));on=true;const G=[];let last=null,lt=0;const T=performance.now();
await new Promise(r=>{const k=()=>{raf++;const x=E.shownTime('aroll'),w=performance.now();if(x!==last){if(last!==null)G.push(w-lt);last=x;lt=w}w-T<n*1000?requestAnimationFrame(k):r()};requestAnimationFrame(k)});on=false;player.pause();if(!G.length)return "检测期间口播画面没有更新";G.sort((x,y)=>x-y);
return `刷新 ${Math.round(raf/n)} 次/秒，被暂停 ${p} 次，跳动 ${s} 次，换画面 ${Math.round(G.length/n)} 张/秒，间隔 95% 在 ${Math.round(G[Math.floor(G.length*.95)])}ms 内，最长 ${Math.round(G.at(-1))}ms，超过 80ms 有 ${G.filter(x=>x>80).length} 次`}"""
with sync_playwright() as p:
    for name, fast in (('普通屏', False), ('高刷屏', True)):
        b = p.chromium.launch(channel=__import__('os').environ.get('JIANJI_BROWSER','chrome'), args=['--autoplay-policy=no-user-gesture-required']); g = b.new_page(); g.set_default_timeout(60000); fast and g.add_init_script('window.requestAnimationFrame=f=>{const D=1000/120,n=performance.now();return setTimeout(()=>f(performance.now()),Math.max(0,D-n%D))}'); g.goto(args.url); g.wait_for_function('window.READY'); print(name, g.evaluate(JS, [a, n]), flush=True); b.close()
