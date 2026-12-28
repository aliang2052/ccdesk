#!/usr/bin/env node
/**
 * CCDesk 未读红色数字角标端到端测试（Playwright + Chrome headless）。
 * 用假 HOME + 随机 CS_PORT 启动隔离 server.py，跑完按 PID 清理。
 * 用法：node tests/badge.cjs
 */
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const net = require("net");
const { spawn } = require("child_process");
const { chromium } = require("./pw.cjs");

const REPO = path.resolve(__dirname, "..");
const SHOTS = path.join(REPO, ".tmp", "shots");
fs.mkdirSync(SHOTS, { recursive: true });

function freePort() {
  return new Promise((res, rej) => {
    const s = net.createServer();
    s.listen(0, "127.0.0.1", () => { const p = s.address().port; s.close(() => res(p)); });
    s.on("error", rej);
  });
}

function makeFixture(baseDir) {
  const srvDir = path.join(baseDir, "srv");
  const homeDir = path.join(baseDir, "home");
  fs.mkdirSync(srvDir, { recursive: true });
  fs.mkdirSync(homeDir, { recursive: true });
  for (const f of fs.readdirSync(REPO)) {
    if (f.endsWith(".py")) fs.copyFileSync(path.join(REPO, f), path.join(srvDir, f));
  }
  fs.symlinkSync(path.join(REPO, "vendor"), path.join(srvDir, "vendor"));
  fs.symlinkSync(path.join(REPO, "index.html"), path.join(srvDir, "index.html"));

  const projA = path.join(homeDir, "work", "alpha-app");
  const projB = path.join(homeDir, "work", "beta-service");
  fs.mkdirSync(projA, { recursive: true });
  fs.mkdirSync(projB, { recursive: true });

  const enc = p => p.replace(/[^a-zA-Z0-9]/g, "-");
  const claudeProj = path.join(homeDir, ".claude", "projects");
  const dirA = path.join(claudeProj, enc(projA));
  const dirB = path.join(claudeProj, enc(projB));
  fs.mkdirSync(dirA, { recursive: true });
  fs.mkdirSync(dirB, { recursive: true });

  const now = Date.now();
  const iso = ms => new Date(ms).toISOString();
  function writeChat(dir, sid, cwd, title, reply, deltaMs) {
    const entries = [
      { type: "custom-title", customTitle: title },
      { type: "user", timestamp: iso(now - deltaMs), uuid: "u-" + sid.slice(0, 6), message: { role: "user", content: title } },
      { type: "assistant", timestamp: iso(now - deltaMs + 30000), uuid: "a-" + sid.slice(0, 6), message: { role: "assistant", model: "claude-sonnet-4-5-20250929", usage: { input_tokens: 10000, output_tokens: 400 }, content: [{ type: "text", text: reply }] } },
    ];
    const lines = entries.map(e => JSON.stringify({ cwd, sessionId: sid, entrypoint: "cli", ...e }));
    fs.writeFileSync(path.join(dir, `${sid}.jsonl`), lines.join("\n") + "\n");
  }

  const sids = {
    sid1: "11111111-1111-4111-8111-111111111111", // unread 1 (pinned projA)
    sid2: "22222222-2222-4222-8222-222222222222", // unread 9 (pinned projA)
    sid3: "33333333-3333-4333-8333-333333333333", // unread 12 (pinned projB)
    sid4: "44444444-4444-4444-8444-444444444444", // unread 125 -> 99+
    sid5: "55555555-5555-4555-8555-555555555555", // busy + unread 3
    sid6: "66666666-6666-4666-8666-666666666666", // read (0) for layout stability & active-view no-flash
    sid7: "77777777-7777-4777-8777-777777777777", // unread 4 for delete+restore check
  };

  writeChat(dirA, sids.sid1, projA, "单条未读回复：排查构建缓存失效", "已经定位到缓存键漏了依赖版本，修复完成。", 100000);
  writeChat(dirA, sids.sid2, projA, "九条未读回复：重构订单状态机测试", "9 组边界用例全部补齐并通过。", 200000);
  writeChat(dirB, sids.sid3, projB, "十二条未读回复：优化慢查询索引方案", "复合索引上线后 P99 从 1.8s 降到 42ms。", 300000);
  writeChat(dirB, sids.sid4, projB, "超百条未读回复：批量日志分析与汇总", "125 批日志已全部分析完毕，结果写入报告。", 400000);
  writeChat(dirA, sids.sid5, projA, "正在执行但此前有未读：跑完压测继续优化", "第一轮压测完成，正在执行第二轮后台分析。", 50000);
  writeChat(dirA, sids.sid6, projA, "已读基准对话：检查图标与标题对齐", "所有布局参数已确认对齐，没有偏移。", 500000);
  writeChat(dirB, sids.sid7, projB, "删除恢复测试对话：清理临时数据脚本", "临时脚本已经整理完毕。", 600000);

  fs.writeFileSync(path.join(srvDir, "marks.json"), JSON.stringify({
    [sids.sid1]: { pin: now - 5000 },
    [sids.sid2]: { pin: now - 4000 },
    [sids.sid3]: { pin: now - 3000 },
  }));
  fs.writeFileSync(path.join(srvDir, "places.json"), JSON.stringify([projA, projB]));

  const at = now / 1000;
  const unreadSeed = {
    [sids.sid1]: { n: 1, at, turns: 1 },
    [sids.sid2]: { n: 9, at, turns: 1 },
    [sids.sid3]: { n: 12, at, turns: 1 },
    [sids.sid4]: { n: 125, at, turns: 1 },
    [sids.sid5]: { n: 3, at, turns: 1 },
    [sids.sid7]: { n: 4, at, turns: 1 },
  };
  const unreadPath = path.join(srvDir, "unread.json");
  fs.writeFileSync(unreadPath, JSON.stringify(unreadSeed), { mode: 0o600 });

  return { srvDir, homeDir, unreadPath, unreadSeed, sids };
}

function writeUnread(unreadPath, obj) {
  const tmp = unreadPath + ".tmp";
  fs.writeFileSync(tmp, JSON.stringify(obj), { mode: 0o600 });
  fs.renameSync(tmp, unreadPath);
}

async function ensureBusySid5(page, sid5) {
  // 某些沙盒环境禁止调用 setuid 的 ps，server.running() 会安全返回空；此时在 /api/list 响应里补上 sid5 的 busy 状态
  await page.route("**/api/list*", async route => {
    const resp = await route.fetch();
    const d = await resp.json();
    if (!d.same && Array.isArray(d.rows)) {
      const has5 = Array.isArray(d.live) && d.live.some(x => x.id === sid5 && x.status === "busy");
      if (!has5) {
        const r5 = d.rows.find(r => r.id === sid5);
        if (r5) {
          r5.running = true;
          r5.status = "busy";
          d.live = (d.live || []).filter(x => x.id !== sid5);
          d.live.push({ id: sid5, kind: r5.kind, title: r5.title, cwd: r5.cwd, status: "busy", web: false, auto: false, side: "", by: "", missing: false });
        }
      }
    }
    await route.fulfill({ status: resp.status(), contentType: "application/json", body: JSON.stringify(d) });
  });
}

(async () => {
  const baseDir = fs.mkdtempSync(path.join(REPO, ".tmp", "badge-test-"));
  const { srvDir, homeDir, unreadPath, unreadSeed, sids } = makeFixture(baseDir);
  const port = await freePort();
  const baseUrl = `http://127.0.0.1:${port}`;

  // 启动一个短命令行且带 "claude" 的子进程，确保 ps -o command= 不截断并让 server.running() 认出 sid5 处于 busy
  const sleeper = spawn("/bin/sh", ["-c", "sleep 300 # claude"], { stdio: "ignore" });
  const sessDir = path.join(homeDir, ".claude", "sessions");
  fs.mkdirSync(sessDir, { recursive: true });
  fs.writeFileSync(path.join(sessDir, `${sleeper.pid}.json`), JSON.stringify({
    pid: sleeper.pid, sessionId: sids.sid5, status: "busy", statusUpdatedAt: Date.now()
  }));

  const srv = spawn("/opt/homebrew/bin/python3.13", [path.join(srvDir, "server.py")], {
    cwd: srvDir,
    env: { ...process.env, HOME: homeDir, CS_RULES_HOME: homeDir, CS_PORT: String(port) },
    stdio: "pipe",
  });

  let ready = false;
  for (let i = 0; i < 80; i++) {
    try { const r = await fetch(`${baseUrl}/ping`); if (r.ok) { ready = true; break; } } catch {}
    await new Promise(r => setTimeout(r, 150));
  }
  if (!ready) throw new Error("server.py failed to start");

  const browser = await chromium.launch({ channel: "chrome", headless: true });
  // 每个角标都要在所在行的右上角，并且不压到标题、时间、圆环和“···”的图案
  const corners = page => page.evaluate(() => [...document.querySelectorAll("#main .ubadge")].map(b => {
    const row = b.closest("li,.side"), R = row.getBoundingClientRect(), B = b.getBoundingClientRect(), hits = [];
    const boxes = [];
    for (const e of row.querySelectorAll(".t a,.when>*,.side b,.side small,.ring,.mmrow svg")) {
      if (!e.getClientRects().length) continue;
      if (e.tagName === "svg" || e.matches(".ring")) { boxes.push([e.className.baseVal || e.className, e.matches(".mmrow svg") ? (r => ({ left: r.left, right: r.right, top: r.top + r.height / 2 - 2, bottom: r.top + r.height / 2 + 2 }))(e.getBoundingClientRect()) : e.getBoundingClientRect()]); continue; }
      const g = document.createRange(); g.selectNodeContents(e);
      const own = e.getBoundingClientRect();
      for (const q of g.getClientRects()) boxes.push([e.textContent.slice(0, 12), { left: q.left, right: Math.min(q.right, own.right), top: q.top, bottom: q.bottom }]);
    }
    for (const [n, q] of boxes) if (q.left < B.right - .5 && q.right > B.left + .5 && q.top < B.bottom - .5 && q.bottom > B.top + .5) hits.push(n);
    return { text: b.textContent, right: Math.round(R.right - B.right), top: Math.round(B.top - R.top), hits };
  }));
  const checkCorners = async (page, tag) => {
    const all = await corners(page);
    assert(all.length > 0, `[${tag}] 应有角标`);
    for (const c of all) {
      assert(c.right >= 0 && c.right <= 16 && c.top >= 0 && c.top <= 20, `[${tag}] ${c.text} 应在行的右上角: ${JSON.stringify(c)}`);
      assert.deepStrictEqual(c.hits, [], `[${tag}] ${c.text} 不应压到别的内容: ${JSON.stringify(c)}`);
    }
  };

  try {
    console.log("1) 宽列表白天/夜间：1 / 9 / 12 / 99+ 形态、颜色、无蓝点、在右上角...");
    for (const scheme of ["light", "dark"]) {
      const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: scheme });
      const page = await ctx.newPage();
      await ensureBusySid5(page, sids.sid5);
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li .ubadge");
      await page.waitForTimeout(320); // 等 0.25s 弹跳动画结束再量尺寸和截图

      const wantBg = scheme === "light" ? "rgb(255, 59, 48)" : "rgb(255, 69, 58)";
      const check = await page.evaluate((sidsArg) => {
        const out = {};
        for (const [k, id] of Object.entries(sidsArg)) {
          const a = document.querySelector(`#main li a[href="#${id}"]`);
          const li = a && a.closest("li");
          const b = li && li.querySelector(".ubadge");
          const src = li && li.querySelector(".src");
          const dot = li && li.querySelector(".dot");
          const t = li && li.querySelector(".t");
          const br = b ? b.getBoundingClientRect() : null;
          const sr = src ? src.getBoundingClientRect() : null;
          out[k] = {
            hasLi: !!li,
            hasDot: !!dot,
            titleWeight: t ? parseInt(getComputedStyle(t).fontWeight, 10) : 0,
            text: b ? b.textContent : null,
            aria: b ? b.getAttribute("aria-label") : null,
            title: b ? b.title : null,
            bg: b ? getComputedStyle(b).backgroundColor : null,
            liBg: li ? getComputedStyle(li).backgroundColor : null,
            pageBg: getComputedStyle(document.body).backgroundColor,
            w: br ? Math.round(br.width * 10) / 10 : 0,
            h: br ? Math.round(br.height * 10) / 10 : 0,
          };
        }
        return out;
      }, sids);

      assert.strictEqual(check.sid1.text, "1");
      assert.strictEqual(check.sid1.aria, "1 条未读回复");
      assert.strictEqual(check.sid1.title, "1 条未读回复");
      assert.strictEqual(check.sid2.text, "9");
      assert.strictEqual(check.sid3.text, "12");
      assert.strictEqual(check.sid4.text, "99+");
      assert.strictEqual(check.sid4.aria, "125 条未读回复");
      assert.strictEqual(check.sid4.title, "125 条未读回复");
      assert.strictEqual(check.sid5.text, "3");
      assert.strictEqual(check.sid6.text, null);

      for (const k of ["sid1", "sid2", "sid3", "sid4", "sid5"]) {
        assert.strictEqual(check[k].hasDot, false, `[${scheme}] ${k} 不应再显示蓝点`);
        assert(check[k].titleWeight >= 800, `[${scheme}] ${k} 标题应加粗: ${check[k].titleWeight}`);
        assert.strictEqual(check[k].bg, wantBg, `[${scheme}] ${k} 角标颜色不对: ${check[k].bg}`);
        assert(Math.abs(check[k].h - 18) <= 0.6, `[${scheme}] ${k} 高度应约 18px: ${check[k].h}`);
      }
      // 一位数正圆，多位数胶囊
      assert(Math.abs(check.sid1.w - check.sid1.h) <= 0.5, `[${scheme}] 1 应为正圆: ${check.sid1.w}x${check.sid1.h}`);
      assert(Math.abs(check.sid2.w - check.sid2.h) <= 0.5, `[${scheme}] 9 应为正圆: ${check.sid2.w}x${check.sid2.h}`);
      assert(check.sid3.w > check.sid3.h + 3, `[${scheme}] 12 应为胶囊: ${check.sid3.w}x${check.sid3.h}`);
      assert(check.sid4.w > check.sid3.w, `[${scheme}] 99+ 应宽于 12: ${check.sid4.w} vs ${check.sid3.w}`);

      await checkCorners(page, `宽列表 ${scheme}`);
      await page.screenshot({ path: path.join(SHOTS, `badge-desktop-${scheme}-list.png`) });

      // 批量处理模式：选中行也显示角标
      await page.click("#multi");
      await page.waitForSelector("body.picking #main li .ubadge");
      const pickRow = page.locator(`#main li[data-id="${sids.sid4}"]`);
      await pickRow.click();
      await page.waitForTimeout(80);
      const pickInfo = await pickRow.evaluate(li => ({
        on: li.classList.contains("on"),
        liBg: getComputedStyle(li).backgroundColor,
        text: li.querySelector(".ubadge")?.textContent,
      }));
      assert.strictEqual(pickInfo.on, true);
      assert.strictEqual(pickInfo.text, "99+");
      await checkCorners(page, `批量 ${scheme}`);
      if (scheme === "light") {
        await page.screenshot({ path: path.join(SHOTS, "badge-desktop-light-picking.png") });
      }
      await page.click("#multi");

      // 待处理页：sid5（busy + unread 3）归在“正在执行”，不在“做完了，还没看”，总数不重复算
      if (scheme === "light") {
        const todoBtn = page.locator('#src .row.todo > button');
        await todoBtn.click();
        await page.waitForSelector("#main h2.todoh");
        await page.waitForTimeout(260);
        const todoCheck = await page.evaluate((id5) => {
          const td = todoGroups(true);
          const doneIds = td.done.map(r => r.id);
          const runIds = td.run.map(r => r.id);
          const li5 = document.querySelector(`#main li a[href="#${id5}"]`)?.closest("li");
          return {
            inDone: doneIds.includes(id5),
            inRun: runIds.includes(id5),
            total: td.total,
            doneCount: td.doneCount,
            waitCount: td.wait.length,
            lostCount: td.lost.length,
            badge5: li5?.querySelector(".ubadge")?.textContent || null,
          };
        }, sids.sid5);
        assert.strictEqual(todoCheck.inDone, false, "busy 的未读对话不应出现在做完了分组");
        assert.strictEqual(todoCheck.inRun, true, "busy 的未读对话应归入正在执行");
        assert.strictEqual(todoCheck.badge5, "3", "正在执行里的对话仍应显示角标 3");
        assert.strictEqual(todoCheck.total, todoCheck.waitCount + todoCheck.doneCount + todoCheck.lostCount, "待处理总数不能重复算");
        await page.screenshot({ path: path.join(SHOTS, "badge-desktop-light-todo.png") });
        // 切回全部对话
        await page.locator('#src button:has-text("全部对话")').click();
        await page.waitForTimeout(150);
      }

      // 窄列表（打开已读的 sid6，左边窄列表显示 1 / 9 / 12 / 99+ / 3）
      await page.click(`#main li a[href="#${sids.sid6}"]`);
      await page.waitForSelector("#main .side.on");
      await page.waitForTimeout(320);

      await checkCorners(page, `窄列表 ${scheme}`);
      await page.screenshot({ path: path.join(SHOTS, `badge-desktop-${scheme}-side.png`) });
      await ctx.close();
    }
    for (const w of [800, 960, 1120]) {
      const ctx = await browser.newContext({ viewport: { width: w, height: 800 }, colorScheme: "light" });
      const page = await ctx.newPage();
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li .ubadge");
      await page.waitForTimeout(320);
      await checkCorners(page, `窗口 ${w}`);
      await page.screenshot({ path: path.join(SHOTS, `badge-mid-${w}.png`) });
      await ctx.close();
    }
    console.log("  OK [宽列表、窄列表、批量、待处理、白天夜间、各种窗口宽度都在右上角且不压字]");

    console.log("2) 手机 393 宽白天与夜间...");
    for (const scheme of ["light", "dark"]) {
      const ctx = await browser.newContext({
        viewport: { width: 393, height: 852 },
        isMobile: true,
        hasTouch: true,
        colorScheme: scheme,
      });
      const page = await ctx.newPage();
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li .ubadge");
      await page.waitForTimeout(320);

      const mob = await page.evaluate((sidsArg) => {
        const overflow = document.documentElement.scrollWidth - window.innerWidth;
        const vals = {};
        for (const k of ["sid1", "sid2", "sid3", "sid4"]) {
          const li = document.querySelector(`#main li a[href="#${sidsArg[k]}"]`)?.closest("li");
          const b = li?.querySelector(".ubadge");
          vals[k] = b ? { text: b.textContent, w: b.getBoundingClientRect().width, h: b.getBoundingClientRect().height } : null;
        }
        return { overflow, vals };
      }, sids);
      assert.strictEqual(mob.overflow, 0, `[mobile ${scheme}] 不应出现横向溢出`);
      assert.strictEqual(mob.vals.sid1.text, "1");
      assert.strictEqual(mob.vals.sid2.text, "9");
      assert.strictEqual(mob.vals.sid3.text, "12");
      assert.strictEqual(mob.vals.sid4.text, "99+");
      await checkCorners(page, `手机 ${scheme}`);
      await page.screenshot({ path: path.join(SHOTS, `badge-phone-${scheme}.png`) });
      await ctx.close();
    }
    console.log("  OK [手机 393 白天夜间]");

    console.log("3) 位置零偏移、重绘不重复弹、减少动态效果、点击不遮挡、看过清零 + /api/seen、正看着不闪、删除恢复不残留...");
    {
      const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: "light" });
      const page = await ctx.newPage();
      await ensureBusySid5(page, sids.sid5);
      const seenCalls = [];
      page.on("request", req => {
        if (req.method() === "POST" && req.url().endsWith("/api/seen")) {
          seenCalls.push(JSON.parse(req.postData() || "{}"));
        }
      });

      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li .ubadge");
      await page.waitForTimeout(320);

      // 3a) 记录 sid6 无角标时的图标和标题位置
      const beforeRect = await page.evaluate((id6) => {
        const li = document.querySelector(`#main li a[href="#${id6}"]`).closest("li");
        const sr = li.querySelector(".src").getBoundingClientRect();
        const tr = li.querySelector(".t").getBoundingClientRect();
        return {
          src: { x: sr.x, y: sr.y, w: sr.width, h: sr.height },
          t: { x: tr.x, y: tr.y, w: tr.width, h: tr.height },
        };
      }, sids.sid6);

      // 让 sid6 出现角标 7（写入 unread.json 并触发 load(true)）
      const atNow = Date.now() / 1000;
      writeUnread(unreadPath, { ...unreadSeed, [sids.sid6]: { n: 7, at: atNow, turns: 1 } });
      await page.evaluate(() => load(true));
      await page.waitForSelector(`#main li:has(a[href="#${sids.sid6}"]) .ubadge`);

      // 新出现的角标带有 .pop，而其它已有的不带 .pop
      const popCheck = await page.evaluate(([id6, id4]) => {
        const b6 = document.querySelector(`#main li:has(a[href="#${id6}"]) .ubadge`);
        const b4 = document.querySelector(`#main li:has(a[href="#${id4}"]) .ubadge`);
        return {
          b6Pop: b6.classList.contains("pop"),
          b4Pop: b4.classList.contains("pop"),
        };
      }, [sids.sid6, sids.sid4]);
      assert.strictEqual(popCheck.b6Pop, true, "新出现的角标应带 pop 动画");
      assert.strictEqual(popCheck.b4Pop, false, "已有角标重绘时不应再弹");

      // 等动画结束后再调用 draw()，sid6 也不应再带 pop，且图标与标题位置完全不变
      await page.waitForTimeout(320);
      const afterRect = await page.evaluate((id6) => {
        draw();
        const li = document.querySelector(`#main li a[href="#${id6}"]`).closest("li");
        const b = li.querySelector(".ubadge");
        const sr = li.querySelector(".src").getBoundingClientRect();
        const tr = li.querySelector(".t").getBoundingClientRect();
        return {
          popOnRedraw: b.classList.contains("pop"),
          animOnRedraw: getComputedStyle(b).animationName,
          src: { x: sr.x, y: sr.y, w: sr.width, h: sr.height },
          t: { x: tr.x, y: tr.y, w: tr.width, h: tr.height },
        };
      }, sids.sid6);
      assert.strictEqual(afterRect.popOnRedraw, false, "列表重绘后不应再带 pop 类");
      assert.strictEqual(afterRect.animOnRedraw, "none", "列表重绘后动画应为 none");
      assert.deepStrictEqual(afterRect.src, beforeRect.src, "角标出现前后图标位置必须完全不变");
      assert.deepStrictEqual(afterRect.t, beforeRect.t, "角标出现前后标题位置必须完全不变");

      // 3b) 直接点击角标本身：不挡住点击，打开对话并清零、发出 /api/seen
      const seenBefore = seenCalls.length;
      await page.click(`#main li:has(a[href="#${sids.sid1}"]) .ubadge`);
      await page.waitForSelector("#main .side.on");
      await page.waitForTimeout(200);
      assert.strictEqual(await page.evaluate(() => view), sids.sid1, "直接点击角标应能打开对话");
      const badge1After = await page.locator(`#main a.side[href="#${sids.sid1}"] .ubadge`).count();
      assert.strictEqual(badge1After, 0, "打开看过后角标应立即清零");
      assert(seenCalls.slice(seenBefore).some(c => Array.isArray(c.ids) && c.ids.includes(sids.sid1)), "看过后应发出 POST /api/seen");

      // 3c) 正看着的对话完成时不能闪一下角标，且主动发 /api/seen
      const seenBeforeFlash = seenCalls.length;
      await page.evaluate((id1) => {
        window.__flashed = false;
        const obs = new MutationObserver(() => {
          const b = document.querySelector(`#main a.side[href="#${id1}"] .ubadge`);
          if (b) window.__flashed = true;
        });
        obs.observe(document.querySelector("#main"), { childList: true, subtree: true });
        window.__obs = obs;
      }, sids.sid1);
      const curUnread = JSON.parse(fs.readFileSync(unreadPath, "utf8"));
      writeUnread(unreadPath, { ...curUnread, [sids.sid1]: { n: 1, at: Date.now() / 1000, turns: 1 } });
      await page.evaluate(() => load(true));
      await page.waitForTimeout(250);
      const flashed = await page.evaluate(() => { window.__obs.disconnect(); return window.__flashed; });
      assert.strictEqual(flashed, false, "正看着的对话完成时绝不能闪一下角标");
      assert(seenCalls.slice(seenBeforeFlash).some(c => Array.isArray(c.ids) && c.ids.includes(sids.sid1)), "正看着的对话完成时应发 /api/seen 清掉");

      // 3d) busy 对话 sid5 右键菜单有“标为已看”，点击后清零并发 /api/seen
      const seenBeforeCtx = seenCalls.length;
      await page.locator(`#main a.side[href="#${sids.sid5}"]`).click({ button: "right" });
      await page.waitForSelector("#pop");
      const markSeenBtn = page.locator('#pop button:has-text("标为已看")');
      assert.strictEqual(await markSeenBtn.count(), 1, "busy 且有角标的对话右键菜单应有“标为已看”");
      await markSeenBtn.click();
      await page.waitForTimeout(200);
      assert.strictEqual(await page.locator(`#main a.side[href="#${sids.sid5}"] .ubadge`).count(), 0);
      assert(seenCalls.slice(seenBeforeCtx).some(c => Array.isArray(c.ids) && c.ids.includes(sids.sid5)));

      // 3e) 删除 sid7 并恢复后不能残留角标（先清理模拟的 sessions json，避免沙盒禁止 ps 时 delete strict 校验报错）
      try { fs.unlinkSync(path.join(sessDir, `${sleeper.pid}.json`)); } catch {}
      await page.evaluate(async (id7) => {
        await api("/api/delete", { id: id7 });
        await api("/api/restore", { id: id7 });
        await load(true);
      }, sids.sid7);
      await page.waitForTimeout(200);
      assert.strictEqual(await page.locator(`#main a.side[href="#${sids.sid7}"] .ubadge`).count(), 0, "删除恢复后不能残留角标");

      await ctx.close();
    }
    console.log("  OK [零偏移、重绘不弹、点击不挡、看过清零、正看不闪、busy右键标为已看、删后恢复不残留]");

    console.log("4) 尊重减少动态效果（prefers-reduced-motion: reduce）...");
    {
      const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: "reduce" });
      const page = await ctx.newPage();
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li .ubadge");
      const anim = await page.evaluate(() => {
        const b = document.querySelector("#main li .ubadge");
        b.classList.add("pop");
        return getComputedStyle(b).animationName;
      });
      assert.strictEqual(anim, "none", "减少动态效果时角标不应有动画");
      await ctx.close();
    }
    console.log("  OK [prefers-reduced-motion: reduce]");

    console.log("5) 旧后台兼容（去掉 /api/list 的 unread 字段）：不发 /api/seen 且仍有角标...");
    {
      const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: "light" });
      const page = await ctx.newPage();
      let seenCount = 0;
      await page.route("**/api/seen", async route => {
        seenCount++;
        await route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ error: "不可用" }) });
      });
      await page.route("**/api/list*", async route => {
        const resp = await route.fetch();
        const data = await resp.json();
        delete data.unread;
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(data) });
      });
      await page.addInitScript((id2) => {
        localStorage.unread = JSON.stringify([id2]);
      }, sids.sid2);

      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector(`#main li:has(a[href="#${sids.sid2}"]) .ubadge`);
      const legacy = await page.evaluate((id2) => ({
        unreadOk,
        text: document.querySelector(`#main li:has(a[href="#${id2}"]) .ubadge`)?.textContent,
      }), sids.sid2);
      assert.strictEqual(legacy.unreadOk, false, "旧后台时 unreadOk 应为 false");
      assert.strictEqual(legacy.text, "1", "旧后台时角标数字应按 1 显示");

      // 点开 sid2 看过 -> 清零且绝不请求 /api/seen
      await page.click(`#main li a[href="#${sids.sid2}"]`);
      await page.waitForSelector("#main .side.on");
      await page.waitForTimeout(300);
      assert.strictEqual(seenCount, 0, "旧后台时绝不能请求 /api/seen");
      assert.strictEqual(await page.locator(`#main a.side[href="#${sids.sid2}"] .ubadge`).count(), 0);
      await ctx.close();
    }
    console.log("  OK [旧后台兼容]");

    console.log("ALL BADGE TESTS PASSED!");
  } finally {
    await browser.close();
    try { sleeper.kill("SIGTERM"); } catch {}
    try { srv.kill("SIGTERM"); } catch {}
    await new Promise(r => setTimeout(r, 300));
    fs.rmSync(baseDir, { recursive: true, force: true });
  }
})().catch(e => {
  console.error("BADGE TEST FAILED:", e);
  process.exit(1);
});
