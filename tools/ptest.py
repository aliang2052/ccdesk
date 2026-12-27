"""在指定目录并行跑 tests/test_all.py：按测试方法平均分成 4 份，各用自己的临时规则目录。"""
import subprocess,sys,os,re,tempfile,time,shutil
d=os.path.abspath(sys.argv[1]);py='/opt/homebrew/bin/python3.13';t=time.time()
src=open(d+'/tests/test_all.py',encoding='utf-8').read();names=[];c=None
for l in src.splitlines():
    m=re.match(r'class (\w+)\(.*TestCase',l)
    if m:c=m[1]
    elif re.match(r'(class|def|if) ',l):c=None
    m=re.match(r'    def (test\w*)\(',l)
    if m and c:names.append(c+'.'+m[1])
n=4;ps=[];base=d+'/.pt-%d'%os.getpid()
ig=shutil.ignore_patterns('.git','fix','fork','gitv','keep','tasks','todo','agents','home','lib','local','ref','spend','win','.tmp','.pt-*','__pycache__')
for i in range(n):
    w=f'{base}/{i}';shutil.copytree(d,w,ignore=ig)
    e=dict(os.environ,CS_RULES_HOME=tempfile.mkdtemp());f=tempfile.TemporaryFile('w+')
    ps.append((subprocess.Popen([py,'-W','ignore','tests/test_all.py',*names[i::n]],cwd=w,env=e,stdout=f,stderr=f),f))
bad=0;ran=0
for p,f in ps:
    p.wait();f.seek(0);o=f.read();m=re.search(r'Ran (\d+)',o);ran+=int(m[1]) if m else 0
    if p.returncode:bad=1;print(o[-3500:])
print('共',len(names),'跑了',ran,'失败' if bad else '全部通过',round(time.time()-t,1),'秒')
shutil.rmtree(base,ignore_errors=True)
