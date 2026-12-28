// 列表差异：server.py 算出来的，用网页里的函数拼回去，必须和整份一模一样。node tests/delta.cjs
const fs=require("node:fs"),path=require("node:path"),{execFileSync}=require("node:child_process"),assert=require("node:assert/strict");
const root=path.join(__dirname,"..");
const py=`
import sys, json, random, hashlib, ast, threading
src=open("server.py").read(); tree=ast.parse(src)
ns=dict(json=json,hashlib=hashlib,_list_lock=threading.Lock(),_list_marks={})
exec(compile(ast.Module([n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="list_delta"],[]),"s","exec"),ns)
R=random.Random(7); row=lambda i:dict(id=f"r{i}",ts=R.random(),title="标题 <&>\\u2028 %d"%i)
out=[]; n=40; rows=[row(i) for i in range(n)]; data=dict(rows=rows,web=0,live=[],trash=[]); old=""
for step in range(400):
    k=R.randrange(9); rows=[dict(r) for r in data["rows"]]; data=dict(data,rows=rows)
    if k<3 and rows:
        for r in R.sample(rows,min(len(rows),R.randrange(1,4))): r["ts"]=R.random()+step
        rows.sort(key=lambda r:-r["ts"])
    elif k==3: rows.insert(R.randrange(len(rows)+1),row(n)); n+=1
    elif k==4 and rows: rows.pop(R.randrange(len(rows)))
    elif k==5: data["web"]=step
    elif k==6: data.pop("extra",None) if "extra" in data else data.update(extra={"a":[step]})
    elif k==7: R.shuffle(rows)
    elif k==8 and step%5==0: rows[:]=[row(i) for i in range(n,n+30)]; n+=30
    v=str(step); d=ns["list_delta"](data,v,old if R.random()<.95 else str(max(0,step-20)))
    out.append([d,dict(data,v=v)]); old=v
json.dump(out,sys.stdout)
`;
const cases=JSON.parse(execFileSync("python3",["-c",py],{cwd:root,maxBuffer:1<<28}));
const html=fs.readFileSync(path.join(root,"index.html"),"utf8"),at=html.indexOf("let listBase=null;"),end=html.indexOf("async function load(force)");
const whole=new Function(html.slice(at,end)+";return wholeList")();
let delta=0,full=0,refetch=0;
for(const [d,want] of cases){
  let got=d?whole(JSON.parse(JSON.stringify(d))):null;
  if(d&&got)delta++;else if(d)refetch++;else full++;
  if(!got)got=whole(JSON.parse(JSON.stringify(want)));
  assert.deepEqual(got,want);
  if(got.rows[0])got.rows[0].title="页面自己改的";   // 不能影响下一次拼
}
assert(delta>200&&full>20);assert.equal(whole({same:true}).same,true);
assert.equal(whole({delta:"不存在",put:[],drop:[],set:{},del:[]}),null);
console.log(`OK 差异 ${delta} 次，整份 ${full} 次，对不上改要整份 ${refetch} 次`);
