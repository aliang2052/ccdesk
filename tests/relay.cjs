#!/usr/bin/env node
// 隔离的本机页面，模拟旧后台和新版设备状态，不接触真实连接串。
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const http = require("node:http");
const {chromium} = require("./pw.cjs");
const root = path.resolve(__dirname, "..");
const shots = path.join(root, ".tmp", "shots");
fs.mkdirSync(shots, {recursive: true});

const sample = () => ({
  on: true, name: "测试电脑", devices: [
    {id:"a", name:"小林的 Pixel", kind:"App", online:true, level:"view", source:"外网", ip:"192.0.2.1", seen:Date.now()/1000},
    {id:"b", name:"家里的平板", kind:"浏览器", level:"full", source:"局域网", ip:"192.168.1.9", seen:Date.now()/1000-7200}
  ], relay:{set:true, on:true, addr:"relay.example.invalid:8443", state:"online"}, pending:[]
});
const request = {id:"pair01", name:"小林的手机 <b>", sas:"027913", left:110};
const listing = {rows:[],trash:[],docs:[],live:[],models:[],places:[],latest:{cwd:"~"},sides:[],v:"1",web:0};

// 所有测试页面都由随机回环端口提供。只允许访问这几份静态资源。
function fixture() {
  let state=sample(), old=false;
  const calls=[];
  const server=http.createServer((req,res)=>{
    const url=new URL(req.url,"http://127.0.0.1");
    const send=(data,type="application/json")=>{res.setHeader("Content-Type",type+"; charset=utf-8");res.end(typeof data==="string"?data:JSON.stringify(data))};
    if(url.pathname==="/")return send(fs.readFileSync(path.join(root,"index.html"),"utf8").replaceAll("__PHONE__",""),"text/html");
    if(["/vendor/xterm.js","/vendor/addon-fit.js","/vendor/addon-unicode11.js","/vendor/xterm.css"].includes(url.pathname))
      return send(fs.readFileSync(path.join(root,url.pathname),"utf8"),url.pathname.endsWith(".css")?"text/css":"text/javascript");
    if(url.pathname==="/api/list")return send({...listing,phone:old?{on:false,n:0}:{on:true,n:2,pending:state.pending.map(p=>p.id)}});
    if(url.pathname==="/api/phone"){
      let body="";
      req.on("data",b=>body+=b);
      req.on("end",()=>{
        const d=JSON.parse(body||"{}");
        calls.push(d);
        if(["allow","deny"].includes(d.do))state.pending=[];
        if(d.do==="level")state.devices.find(x=>x.id===d.id).level=d.level;
        if(d.do==="relay")state.relay.on=d.on;
        if(d.do==="log")return send({log:[{time:Date.now()/1000,event:"连上",device:"测试机",ip:"192.0.2.1",source:"外网"}]});
        send(old?{on:false,devices:[]}:state);
      });
      return;
    }
    send({tools:[],items:[],total:0});
  });
  return {server,calls,reset(legacy=false){old=legacy;state=sample();calls.length=0},pair(){state.pending=[request]}};
}

async function run(){
  const f=fixture();
  await new Promise(resolve=>f.server.listen(0,"127.0.0.1",resolve));
  const url="http://127.0.0.1:"+f.server.address().port+"/";
  let browser;
  try{
    browser=await chromium.launch({channel:"chrome",headless:true});
    for(const [width,height] of [[375,812],[1280,900]])for(const colorScheme of ["light","dark"]){
      f.reset();
      const page=await browser.newPage({viewport:{width,height},colorScheme});
      const errors=[];
      page.on("pageerror",e=>errors.push(e.message));
      await page.goto(url);
      await page.waitForFunction(()=>phoneOk);
      await page.evaluate(()=>openPhone());
      const snap=async(kind,id)=>{
        await page.waitForSelector(id+"[open]");
        assert(await page.locator(id).evaluate(d=>d.scrollWidth<=d.clientWidth+1&&d.getBoundingClientRect().right<=innerWidth));
        await page.screenshot({path:path.join(shots,`relay-${kind}-${width}-${colorScheme}.png`)});
      };
      await snap("settings","#phone");
      assert.equal(await page.locator("#phswitch").isChecked(),true);
      await page.click("#phswitch");
      await page.waitForFunction(()=>!phBusy&&!phData.relay.on);
      await page.selectOption("#phlist .ph-dev:first-child select","full");
      await page.waitForFunction(()=>!phBusy&&phData.devices[0].level==="full");
      await page.click("#phlog");
      await page.waitForSelector("#phentries:not([hidden])");
      await page.click("#phoneoff");
      f.pair();
      await page.evaluate(()=>load(true));
      await snap("approval","#phapprove");
      assert.equal(await page.locator("#phsas").innerText(),"027913");
      assert.equal(await page.locator("#phwho b").count(),0);
      assert.equal(await page.evaluate(()=>document.activeElement.id),"phdeny");
      await page.click("#phdeny");
      await page.waitForSelector("#phapprove",{state:"hidden"});
      assert(f.calls.some(d=>d.do==="deny"&&d.id===request.id));
      f.pair();await page.evaluate(()=>load(true));
      await page.check("#phapprove input[value=full]");await page.click("#phallow");
      await page.waitForSelector("#phapprove",{state:"hidden"});
      assert(f.calls.some(d=>d.do==="allow"&&d.level==="full"));
      assert.deepEqual(errors,[]);
      await page.close();
      console.log("OK",width,colorScheme);
    }
    f.reset(true);
    const page=await browser.newPage();
    await page.goto(url);
    await page.waitForFunction(()=>phoneOk);
    assert.equal(f.calls.length,0);
    await page.evaluate(()=>openPhone());
    assert(await page.isHidden("#phremote")&&await page.isHidden("#phmore")&&await page.isHidden("#phapprove"));
    assert.deepEqual(f.calls,[{}]);
    console.log("OK 旧后台");
  }finally{
    await browser?.close();
    f.server.close();
  }
}
if(require.main===module)run().catch(e=>{console.error(e);process.exitCode=1});
module.exports={fixture,request};
