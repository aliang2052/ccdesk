#!/usr/bin/env node
/**
 * CCDesk 手机与触屏适配端到端测试（Playwright + Chrome headless）。
 * 自己用假 HOME + 随机 CS_PORT 启动隔离的 server.py，跑完自动清理。
 * 用法：node tests/phone.cjs
 */
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const net = require("net");
const { spawn, execFileSync } = require("child_process");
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
  fs.writeFileSync(path.join(projA, "README.md"), "# Alpha App\n\n这是一个测试项目说明文件。\n");
  fs.writeFileSync(path.join(projA, "app.js"), "console.log('hello alpha');\n");
  fs.writeFileSync(path.join(projB, "server.py"), "print('beta')\n");

  const enc = p => p.replace(/[^a-zA-Z0-9]/g, "-");
  const claudeProj = path.join(homeDir, ".claude", "projects");
  const dirA = path.join(claudeProj, enc(projA));
  const dirB = path.join(claudeProj, enc(projB));
  fs.mkdirSync(dirA, { recursive: true });
  fs.mkdirSync(dirB, { recursive: true });

  const png1x1 = "iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAADUlEQVQYV2P4z8DwHwAFAAH/iZk9HQAAAABJRU5ErkJggg==";
  const now = Date.now();
  const iso = ms => new Date(ms).toISOString();

  function writeChat(dir, sid, cwd, entries) {
    const lines = entries.map(e => JSON.stringify({ cwd, sessionId: sid, ...e }));
    fs.writeFileSync(path.join(dir, `${sid}.jsonl`), lines.join("\n") + "\n");
  }

  const sid1 = "11111111-1111-4111-8111-111111111111";
  const sid2 = "22222222-2222-4222-8222-222222222222";
  const sid3 = "33333333-3333-4333-8333-333333333333";
  const sid4 = "44444444-4444-4444-8444-444444444444";
  const sid5 = "55555555-5555-4555-8555-555555555555";

  writeChat(dirA, sid1, projA, [
    { type: "custom-title", customTitle: "这是一个非常非常长用来测试两行截断和手机端顶栏省略号表现的对话标题重构移动端架构与交互优化" },
    {
      type: "user", timestamp: iso(now - 3600000), uuid: "u1",
      message: {
        role: "user",
        content: [
          { type: "text", text: "请帮我检查一下长链接 https://example.com/very/long/path/with/many/segments/and/query?param1=abcdefghijklmnop&param2=12345678901234567890 和长路径 /Users/me/work/claude-sessions/dev/home/super-deep-directory/nested-module/component-implementation.tsx 还有这张截图。" },
          { type: "image", source: { type: "base64", media_type: "image/png", data: png1x1 } }
        ]
      }
    },
    {
      type: "assistant", timestamp: iso(now - 3500000), uuid: "a1",
      message: {
        role: "assistant", model: "claude-sonnet-4-5-20250929",
        usage: { input_tokens: 45000, output_tokens: 1800, cache_read_input_tokens: 120000 },
        content: [{
          type: "text",
          text: [
            "好的，我已经完整梳理了移动端布局的关键问题，这是一段比较长的说明段落，用来确认正文的换行、行高、留白和视觉节奏在手机小屏以及桌面宽屏下都很舒服，不会挤成一团，也不会产生多余的横向滚动条。",
            "",
            "```javascript",
            "const veryLongConfigurationIdentifierForTestingHorizontalScrollingInsideCodeBlock = { endpoint: 'https://internal.example.local/api/v2/sessions/stream?keepalive=true&retry=5', timeoutMs: 30000 };",
            "```",
            "",
            "| 模块 | 桌面宽度表现 | 手机宽度表现 | 最小点击热区 | 溢出检查 | 备注说明 |",
            "| --- | --- | --- | --- | --- | --- |",
            "| 顶部导航 | 左侧常驻 236px | 抽屉滑出 min(86vw,340px) | 44px×44px | 0px | 支持左滑关闭 |",
            "| 对话输入 | 多行工具条 | 单行胶囊+加号面板 | 44px×44px | 0px | 紧贴软键盘上沿 |",
            "",
            "参考路径：`" + path.join(projA, "README.md") + "` 以及 https://github.com/example-org/very-long-repository-name-for-wrapping-check/blob/main/packages/mobile-ui/src/components/DrawerContainer.tsx"
          ].join("\n")
        }]
      }
    }
  ]);

  writeChat(dirA, sid2, projA, [
    { type: "user", timestamp: iso(now - 7200000), uuid: "u2", message: { role: "user", content: "修复登录页样式抖动问题" } },
    { type: "assistant", timestamp: iso(now - 7100000), uuid: "a2", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", usage: { input_tokens: 12000, output_tokens: 500 }, content: [{ type: "text", text: "已经定位到字号变化导致的重排，已提交修复。" }] } }
  ]);

  writeChat(dirB, sid3, projB, [
    { type: "user", timestamp: iso(now - 10800000), uuid: "u3", message: { role: "user", content: "优化数据库批量写入吞吐量" } },
    { type: "assistant", timestamp: iso(now - 10700000), uuid: "a3", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", usage: { input_tokens: 18000, output_tokens: 600 }, content: [{ type: "text", text: "改为事务分批提交后，耗时从 4.2 秒降到 0.35 秒。" }] } }
  ]);

  writeChat(dirB, sid4, projB, [
    { type: "user", timestamp: iso(now - 90000000), uuid: "u4", message: { role: "user", content: "排查昨天夜里定时任务超时原因" } },
    { type: "assistant", timestamp: iso(now - 89900000), uuid: "a4", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", usage: { input_tokens: 9000, output_tokens: 300 }, content: [{ type: "text", text: "日志显示上游接口偶发限流，已经加上退避重试。" }] } }
  ]);

  writeChat(dirA, sid5, projA, [
    { type: "user", timestamp: iso(now - 1800000), uuid: "u5", message: { role: "user", content: "执行数据库迁移脚本并确认权限" } },
    { type: "assistant", timestamp: iso(now - 1700000), uuid: "a5", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", usage: { input_tokens: 6000, output_tokens: 200 }, content: [{ type: "text", text: "准备执行迁移命令，等待你的确认。" }] } }
  ]);

  // Extra chats so the list is genuinely scrollable for scroll-restoration check
  for (let i = 6; i <= 16; i++) {
    const sid = `${String(i).padStart(8, "0")}-0000-4000-8000-0000000000${String(i).padStart(2, "0")}`;
    writeChat(i % 2 === 0 ? dirA : dirB, sid, i % 2 === 0 ? projA : projB, [
      { type: "user", timestamp: iso(now - i * 86400000), uuid: `ux${i}`, message: { role: "user", content: `历史任务记录 #${i}：检查日志归档与磁盘空间` } },
      { type: "assistant", timestamp: iso(now - i * 86400000 + 60000), uuid: `ax${i}`, message: { role: "assistant", model: "claude-sonnet-4-5-20250929", usage: { input_tokens: 4000, output_tokens: 150 }, content: [{ type: "text", text: `第 ${i} 项任务已完成，一切正常。` }] } }
    ]);
  }

  // Pinned across 2 projects (projA has sid1+sid2, projB has sid3)
  fs.writeFileSync(path.join(srvDir, "marks.json"), JSON.stringify({
    [sid1]: { pin: now - 5000, star: now - 4000 },
    [sid2]: { pin: now - 3000 },
    [sid3]: { pin: now - 2000 }
  }));

  fs.writeFileSync(path.join(srvDir, "places.json"), JSON.stringify([projA, projB]));

  const docsDir = path.join(srvDir, "docs");
  fs.mkdirSync(docsDir, { recursive: true });
  fs.writeFileSync(path.join(docsDir, "20261227-100000-a1b2.md"), "# 移动端适配清单\n\n- [ ] 检查所有按钮热区\n- [x] 阅读完 index.html\n");

  return { srvDir, homeDir, projA, projB, sids: { sid1, sid2, sid3, sid4, sid5 } };
}

async function auditPage(page, label, opts = {}) {
  const res = await page.evaluate((skipSizeCheck) => {
    const vw = window.innerWidth;
    const docOverflow = document.documentElement.scrollWidth - vw;
    const bodyOverflow = document.body.scrollWidth - vw;

    const smallClickables = [];
    const smallInputs = [];

    const isVisible = el => {
      if (!el || el.hidden) return false;
      const st = getComputedStyle(el);
      if (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0) return false;
      // Outside viewport horizontally (like closed drawer)
      if (r.right <= 0 || r.left >= vw) return false;
      if (r.bottom <= 0 || r.top >= window.innerHeight) return false;
      // Check if hidden by ancestor with opacity:0 or pointer-events:none or hidden
      for (let p = el.parentElement; p; p = p.parentElement) {
        const ps = getComputedStyle(p);
        if (ps.display === "none" || ps.visibility === "hidden" || parseFloat(ps.opacity) === 0) return false;
      }
      return true;
    };

    if (!skipSizeCheck) {
      for (const el of document.querySelectorAll("button, a, summary, [role=button], input, select, textarea")) {
        if (!isVisible(el)) continue;
        // Skip inline prose text links & list title links (whole row is clickable)
        if (el.matches(".md a, .md .fp, .u .x a, .u .x .fp, .t a, .fromlink, .lib-chk")) continue;
        if (el.matches("input[type=checkbox], input[type=radio]")) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 43.5 || r.height < 43.5) {
          smallClickables.push({
            tag: el.tagName.toLowerCase(),
            id: el.id || "",
            cls: typeof el.className === "string" ? el.className : "",
            text: (el.textContent || el.getAttribute("aria-label") || el.title || "").trim().slice(0, 24),
            w: Math.round(r.width * 10) / 10,
            h: Math.round(r.height * 10) / 10
          });
        }
      }
      for (const el of document.querySelectorAll("input, textarea, select")) {
        if (!isVisible(el)) continue;
        if (el.matches("input[type=checkbox], input[type=radio]")) continue;
        const fs = parseFloat(getComputedStyle(el).fontSize);
        if (fs < 15.9) {
          smallInputs.push({ tag: el.tagName.toLowerCase(), id: el.id || "", fs });
        }
      }
    }
    return { vw, docOverflow, bodyOverflow, smallClickables, smallInputs };
  }, !!opts.skipSizeCheck);

  assert.strictEqual(res.docOverflow <= 0, true, `[${label}] 整页横向溢出: docOverflow=${res.docOverflow}, bodyOverflow=${res.bodyOverflow}`);
  assert.strictEqual(res.bodyOverflow <= 0, true, `[${label}] body 横向溢出: bodyOverflow=${res.bodyOverflow}`);
  if (!opts.skipSizeCheck) {
    assert.strictEqual(res.smallClickables.length, 0, `[${label}] 可点元素 <44px: ${JSON.stringify(res.smallClickables)}`);
    assert.strictEqual(res.smallInputs.length, 0, `[${label}] 输入控件字号 <16px: ${JSON.stringify(res.smallInputs)}`);
  }
  console.log(`  OK [${label}]: overflow=0, clickables>=44px, inputs>=16px`);
}

async function touchTapHold(cdp, x, y, holdMs, moveTo = null) {
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y, id: 1 }] });
  await new Promise(r => setTimeout(r, holdMs));
  if (moveTo) {
    const steps = 10;
    for (let i = 1; i <= steps; i++) {
      const mx = x + (moveTo.x - x) * (i / steps);
      const my = y + (moveTo.y - y) * (i / steps);
      await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: mx, y: my, id: 1 }] });
      await new Promise(r => setTimeout(r, 25));
    }
  }
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}

async function touchSwipe(cdp, x1, y1, x2, y2, steps = 8) {
  await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: x1, y: y1, id: 1 }] });
  for (let i = 1; i <= steps; i++) {
    const mx = x1 + (x2 - x1) * (i / steps);
    const my = y1 + (y2 - y1) * (i / steps);
    await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: mx, y: my, id: 1 }] });
    await new Promise(r => setTimeout(r, 18));
  }
  await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
}

(async () => {
  const baseDir = fs.mkdtempSync(path.join(REPO, ".tmp", "phone-test-"));
  const { srvDir, homeDir, projA, sids } = makeFixture(baseDir);
  const port = await freePort();
  const baseUrl = `http://127.0.0.1:${port}`;

  // Spawn dummy sleeper for waiting-for-confirmation session
  const sleeper = spawn("/opt/homebrew/bin/python3.13", ["-c", "import time; time.sleep(300)"], { stdio: "ignore" });
  const sessDir = path.join(homeDir, ".claude", "sessions");
  fs.mkdirSync(sessDir, { recursive: true });
  fs.writeFileSync(path.join(sessDir, `${sleeper.pid}.json`), JSON.stringify({
    pid: sleeper.pid, sessionId: sids.sid5, status: "waiting", statusUpdatedAt: Date.now()
  }));

  const srv = spawn("/opt/homebrew/bin/python3.13", [path.join(srvDir, "server.py")], {
    cwd: srvDir,
    env: { ...process.env, HOME: homeDir, CS_RULES_HOME: homeDir, CS_PORT: String(port) },
    stdio: "pipe"
  });

  let ready = false;
  for (let i = 0; i < 80; i++) {
    try { const r = await fetch(`${baseUrl}/`); if (r.ok) { ready = true; break; } } catch {}
    await new Promise(r => setTimeout(r, 150));
  }
  if (!ready) throw new Error("server.py failed to start");

  const browser = await chromium.launch({ channel: "chrome", headless: true });

  try {
    console.log("1) 多尺寸布局、安全区、字号、热区、溢出检查与截图...");
    const sizes = [
      { w: 360, h: 640, name: "360x640", scheme: "light", phoneUI: true },
      { w: 393, h: 852, name: "393x852-light", scheme: "light", phoneUI: true },
      { w: 393, h: 852, name: "393x852-dark", scheme: "dark", phoneUI: true },
      { w: 430, h: 932, name: "430x932", scheme: "light", phoneUI: true },
      { w: 852, h: 393, name: "852x393-land", scheme: "light", phoneUI: true },
      { w: 768, h: 1024, name: "768x1024-tablet", scheme: "light", phoneUI: false },
    ];

    for (const s of sizes) {
      const ctx = await browser.newContext({
        viewport: { width: s.w, height: s.h },
        isMobile: true,
        hasTouch: true,
        colorScheme: s.scheme
      });
      const page = await ctx.newPage();
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li");

      // Check viewport meta & theme-color
      const meta = await page.evaluate(() => ({
        vp: document.querySelector('meta[name="viewport"]')?.content || "",
        tc: document.querySelector('meta[name="theme-color"]')?.content || "",
        theme: document.documentElement.dataset.theme
      }));
      assert(meta.vp.includes("viewport-fit=cover"), "viewport 缺少 viewport-fit=cover");
      assert(meta.vp.includes("interactive-widget=resizes-content"), "viewport 缺少 interactive-widget=resizes-content");
      assert(!/user-scalable\s*=\s*no|maximum-scale\s*=\s*1(\.0)?\b/.test(meta.vp), "禁止了双指缩放");
      assert.strictEqual(meta.tc, s.scheme === "dark" ? "#17181b" : "#ffffff", "theme-color 不匹配明暗主题");

      await auditPage(page, `${s.name} list`);
      await page.screenshot({ path: path.join(SHOTS, `phone-${s.name}-list.png`) });

      // Open chat #sid1
      await page.click(`a[href="#${sids.sid1}"]`);
      await page.waitForSelector("#flow .md pre");
      await page.waitForTimeout(250);
      await auditPage(page, `${s.name} chat`);

      // Verify code block & table scroll inside their own boxes while page has 0 overflow
      const scrollCheck = await page.evaluate(() => {
        const pre = document.querySelector(".md pre");
        const grid = document.querySelector(".md .grid");
        return {
          preOverflow: pre ? pre.scrollWidth > pre.clientWidth : false,
          gridOverflow: grid ? grid.scrollWidth > grid.clientWidth : false
        };
      });
      assert.strictEqual(scrollCheck.preOverflow, true, `[${s.name}] 长代码块应在框内可横向滚动`);
      await page.screenshot({ path: path.join(SHOTS, `phone-${s.name}-chat.png`) });

      if (s.name === "393x852-light" || s.name === "393x852-dark") {
        // Capture drawer, settings, docs, bottom menu, new chat screenshots
        await page.goBack();
        await page.waitForTimeout(200);
        await page.click("#mmenu");
        await page.waitForTimeout(300);
        await auditPage(page, `${s.name} drawer`);
        await page.screenshot({ path: path.join(SHOTS, `phone-${s.name}-drawer.png`) });

        // Open Settings from drawer
        await page.click("#setup");
        await page.waitForSelector("#settings[open]");
        await page.waitForTimeout(250);
        await auditPage(page, `${s.name} settings`);
        await page.screenshot({ path: path.join(SHOTS, `phone-${s.name}-settings.png`) });
        await page.click("#settingsoff");
        await page.waitForTimeout(200);

        // Open Bottom Sheet menu on a chat row
        await page.click("#main li .mmrow");
        await page.waitForSelector("#pop");
        await page.waitForTimeout(250);
        await auditPage(page, `${s.name} popmenu`);
        const popHeights = await page.evaluate(() => [...document.querySelectorAll("#pop button")].map(b => b.getBoundingClientRect().height));
        assert(popHeights.every(h => h >= 47.5), `[${s.name}] popMenu 项高度 <48px: ${popHeights}`);
        await page.screenshot({ path: path.join(SHOTS, `phone-${s.name}-menu.png`) });
        await page.click("#pop-mask", { position: { x: 20, y: 20 } });
        await page.waitForTimeout(200);

        // Open New Chat via FAB
        await page.click("#mfab");
        await page.waitForSelector("#newhome");
        await page.waitForTimeout(250);
        await auditPage(page, `${s.name} newchat`);
        await page.screenshot({ path: path.join(SHOTS, `phone-${s.name}-newchat.png`) });
        await page.goBack();
        await page.waitForTimeout(200);

        // Open Docs fullscreen from drawer
        await page.click("#mmenu");
        await page.waitForTimeout(250);
        await page.click("#docs .sec .nm");
        await page.waitForSelector("body.docs #note");
        await page.waitForTimeout(250);
        await auditPage(page, `${s.name} docs`);
        await page.screenshot({ path: path.join(SHOTS, `phone-${s.name}-docs.png`) });
        await page.click("#notetop .mback");
        await page.waitForTimeout(200);
      }

      await ctx.close();
    }

    console.log("2) 交互专项测试（抽屉手势、长按、置顶拖动、返回栈、软键盘、终端按键、PHONE=1、断线恢复）...");
    {
      const ctx = await browser.newContext({
        viewport: { width: 393, height: 852 },
        isMobile: true,
        hasTouch: true,
        colorScheme: "light"
      });
      const page = await ctx.newPage();
      const cdp = await ctx.newCDPSession(page);
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li");

      // 2a. Drawer open -> swipe left to close -> open -> Back to close
      await page.click("#mmenu");
      await page.waitForTimeout(260);
      assert.strictEqual(await page.evaluate(() => document.body.classList.contains("mnav")), true, "抽屉应打开");
      await touchSwipe(cdp, 260, 400, 40, 400);
      await page.waitForTimeout(260);
      assert.strictEqual(await page.evaluate(() => document.body.classList.contains("mnav")), false, "左滑应关闭抽屉");

      await page.click("#mmenu");
      await page.waitForTimeout(260);
      await page.goBack();
      await page.waitForTimeout(260);
      assert.strictEqual(await page.evaluate(() => document.body.classList.contains("mnav")), false, "按返回应关闭抽屉");
      console.log("  OK [drawer swipe & back]");

      // 2b. Touch Long-Press on non-pinned row -> opens popMenu, no navigation, no Android double popup
      const nonPinRect = await page.evaluate(() => {
        const li = [...document.querySelectorAll("#main li")].find(x => !x.dataset.pin);
        li.scrollIntoView({ block: "center" });
        const r = li.getBoundingClientRect();
        return { x: r.left + 80, y: r.top + r.height / 2 };
      });
      await page.waitForTimeout(100);
      await touchTapHold(cdp, nonPinRect.x, nonPinRect.y, 520);
      await page.waitForTimeout(150);
      const afterLP = await page.evaluate(() => ({
        popCount: document.querySelectorAll("#pop").length,
        hash: location.hash,
        sel: String(getSelection())
      }));
      assert.strictEqual(afterLP.popCount, 1, "长按应弹出 1 个底部菜单");
      assert.strictEqual(afterLP.hash, "", "长按后不能误触发点击进入对话");
      assert.strictEqual(afterLP.sel, "", "长按后不应选中文字");
      // Simulate Android native contextmenu arriving 80ms later -> must NOT duplicate
      await page.evaluate(() => {
        const li = [...document.querySelectorAll("#main li")].find(x => !x.dataset.pin);
        li.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true }));
      });
      assert.strictEqual(await page.evaluate(() => document.querySelectorAll("#pop").length), 1, "安卓不能弹两次菜单");
      // Close pop via swipe down
      await touchSwipe(cdp, 200, 620, 200, 820);
      await page.waitForTimeout(200);
      assert.strictEqual(await page.evaluate(() => document.querySelectorAll("#pop").length), 0, "下滑应关闭底部菜单");

      // Long-press with movement > 10px cancels
      await touchTapHold(cdp, nonPinRect.x, nonPinRect.y, 120, { x: nonPinRect.x, y: nonPinRect.y - 30 });
      await page.waitForTimeout(450);
      assert.strictEqual(await page.evaluate(() => document.querySelectorAll("#pop").length), 0, "移动超过10px应取消长按");
      console.log("  OK [touch long-press & cancel & swipe-close]");

      // 2c. Pinned row long-press: hold without move -> menu; hold + drag -> reorder
      await page.evaluate(() => { document.querySelector("#main").scrollTop = 0; });
      await page.waitForTimeout(100);
      const pinInfo = await page.evaluate(() => {
        const pins = [...document.querySelectorAll("#main [data-pin]")];
        const r0 = pins[0].getBoundingClientRect();
        const r1 = pins[1].getBoundingClientRect();
        const r2 = pins[2].getBoundingClientRect();
        return {
          ids: pins.map(p => p.dataset.pin),
          x0: r0.left + 90, y0: r0.top + r0.height / 2,
          x1: r1.left + 90, y1: r1.top + r1.height / 2,
          x2: r2.left + 90, y2: r2.bottom - 10
        };
      });
      // Hold without moving -> opens menu
      await touchTapHold(cdp, pinInfo.x1, pinInfo.y1, 480);
      await page.waitForTimeout(300);
      assert.strictEqual(await page.evaluate(() => document.querySelectorAll("#pop").length), 1, "置顶行长按不动松手应打开菜单");
      await page.click("#pop-mask", { position: { x: 20, y: 20 } });
      await page.waitForTimeout(200);

      // Hold + drag down within same project group (pins[1] -> below pins[2]) -> reorders without page scrolling
      await touchTapHold(cdp, pinInfo.x1, pinInfo.y1, 480, { x: pinInfo.x2, y: pinInfo.y2 + 15 });
      await page.waitForTimeout(450);
      const afterPin = await page.evaluate(() => ({
        ids: [...document.querySelectorAll("#main [data-pin]")].map(p => p.dataset.pin),
        scrollTop: document.querySelector("#main").scrollTop
      }));
      assert.notStrictEqual(afterPin.ids.join(","), pinInfo.ids.join(","), `置顶拖动后顺序应变化: before=${pinInfo.ids}, after=${afterPin.ids}`);
      assert.strictEqual(afterPin.scrollTop, 0, "置顶拖动时页面不应跟着滚动");
      console.log("  OK [pinned row touch drag & tap-hold menu]");

      // 2d. Back gesture stack + scroll position restoration
      const { scrolledTop, midSid } = await page.evaluate(() => {
        const m = document.querySelector("#main");
        m.scrollTop = 260;
        const mr = m.getBoundingClientRect();
        const vis = [...m.querySelectorAll("li a")].find(a => {
          const r = a.getBoundingClientRect();
          return r.top >= mr.top + 40 && r.bottom <= mr.bottom - 40;
        });
        return { scrolledTop: m.scrollTop, midSid: vis.getAttribute("href").slice(1) };
      });
      assert(scrolledTop >= 200, "列表应能滚动");
      await page.click(`a[href="#${midSid}"]`);
      await page.waitForSelector("#flow .md");
      await page.waitForTimeout(200);

      // Layer 1: open #tmore -> Back closes menu, stays on chat
      await page.click("#tmore");
      await page.waitForSelector("#pop");
      await page.goBack();
      await page.waitForTimeout(200);
      assert.strictEqual(await page.evaluate(() => document.querySelectorAll("#pop").length), 0, "返回应关闭菜单");
      assert.strictEqual(await page.evaluate(() => location.hash), `#${midSid}`, "关闭菜单后不应离开对话");

      // Layer 2: open #tmore -> click 改标题 (opens #rename dialog) -> Back closes dialog, stays on chat
      await page.click("#tmore");
      await page.waitForSelector("#pop");
      await page.click('#pop button:has-text("改标题")');
      await page.waitForSelector("#rename[open]");
      await page.goBack();
      await page.waitForTimeout(200);
      assert.strictEqual(await page.evaluate(() => document.querySelector("#rename").open), false, "返回应关闭改标题弹窗");
      assert.strictEqual(await page.evaluate(() => location.hash), `#${midSid}`, "关闭弹窗后不应离开对话");

      // Layer 3: open #rename -> close via UI Cancel button -> Back MUST immediately return to list at saved scrollTop!
      await page.click("#tmore");
      await page.waitForSelector("#pop");
      await page.click('#pop button:has-text("改标题")');
      await page.waitForSelector("#rename[open]");
      await page.click("#renameno");
      await page.waitForTimeout(250);
      await page.goBack();
      await page.waitForTimeout(300);
      const backRes = await page.evaluate(() => ({
        hash: location.hash,
        scrollTop: document.querySelector("#main").scrollTop
      }));
      assert.strictEqual(backRes.hash, "", "按钮关闭弹窗后再按一次返回应立刻回到列表");
      assert(Math.abs(backRes.scrollTop - scrolledTop) < 30, `返回列表应保留原滚动位置: want=${scrolledTop}, got=${backRes.scrollTop}`);
      console.log("  OK [back gesture layer stack & scroll restore]");

      // 2e. Keyboard simulation (mock visualViewport shrinking + Enter newline vs hardware Enter)
      await page.click(`a[href="#${sids.sid1}"]`);
      await page.waitForSelector("#text");
      await page.evaluate(() => {
        const listeners = [];
        const fakeVV = {
          height: 520,
          offsetTop: 0,
          addEventListener(ev, fn) { listeners.push([ev, fn]); }
        };
        Object.defineProperty(window, "visualViewport", { value: fakeVV, configurable: true });
        window.__setVV = h => {
          fakeVV.height = h;
          window.dispatchEvent(new Event("resize"));
        };
      });
      await page.evaluate(() => window.__setVV(520));
      await page.waitForTimeout(150);
      const kbdOn = await page.evaluate(() => ({
        hasCls: document.body.classList.contains("kbd-open"),
        sayBottom: Math.round(document.querySelector("#say").getBoundingClientRect().bottom)
      }));
      assert.strictEqual(kbdOn.hasCls, true, "visualViewport 变小时应开启 kbd-open");
      assert(Math.abs(kbdOn.sayBottom - 520) <= 4, `输入框底边应紧贴键盘上沿(520): got=${kbdOn.sayBottom}`);

      // Soft keyboard Enter inserts newline instead of sending
      await page.fill("#text", "第一行");
      await page.focus("#text");
      await page.keyboard.press("Enter");
      await page.waitForTimeout(100);
      const valAfterSoftEnter = await page.inputValue("#text");
      assert(valAfterSoftEnter.includes("\n"), `软键盘回车应换行，实际=${JSON.stringify(valAfterSoftEnter)}`);

      // Restore visualViewport -> zero blank gap
      await page.evaluate(() => window.__setVV(852));
      await page.waitForTimeout(150);
      const kbdOff = await page.evaluate(() => ({
        hasCls: document.body.classList.contains("kbd-open"),
        sayBottom: Math.round(document.querySelector("#say").getBoundingClientRect().bottom)
      }));
      assert.strictEqual(kbdOff.hasCls, false, "键盘收起后应移除 kbd-open");
      assert(Math.abs(kbdOff.sayBottom - 852) <= 4, `键盘收起后不应留空白: got=${kbdOff.sayBottom}`);
      console.log("  OK [visualViewport keyboard layout & soft Enter newline]");

      // 2f. Terminal fullscreen, waiting banner tap-to-open, non-focus-stealing keybar
      const sentKeys = [];
      await page.route("**/api/key", async route => {
        const body = route.request().postDataJSON();
        sentKeys.push(body.data);
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) });
      });
      await page.route("**/api/size", async route => {
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ ok: true }) });
      });
      // Intercept /api/chat for sid5 to simulate live waiting state
      await page.route(`**/api/chat?id=${sids.sid5}*`, async route => {
        const resp = await route.fetch();
        const data = await resp.json();
        data.live = { on: true, status: "waiting", kind: "claude", age: 5, quiet: 1, cwd: projA };
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(data) });
      });

      await page.goto(baseUrl + `/#${sids.sid5}`, { waitUntil: "networkidle" });
      await page.evaluate(() => {
        const origFetch = window.fetch.bind(window);
        window.fetch = (url, init) => {
          if (typeof url === "string" && url.startsWith("/api/term")) {
            const lines = Array.from({ length: 100 }, (_, i) => `Line ${i + 1}: output log entry for scrollback testing\r\n`).join("")
              + "Claude Code waiting for approval...\r\n1. Allow once\r\n2. Allow always\r\n3. Deny\r\n> ";
            const stream = new ReadableStream({
              start(ctrl) {
                ctrl.enqueue(new TextEncoder().encode(lines));
                init?.signal?.addEventListener("abort", () => { try { ctrl.close(); } catch {} });
              }
            });
            return Promise.resolve(new Response(stream, {
              status: 200,
              headers: {
                "Content-Type": "application/octet-stream",
                "X-Theme": "dark",
                "X-Size": "60,24",
                "X-Replay": "0"
              }
            }));
          }
          return origFetch(url, init);
        };
      });
      await page.waitForTimeout(300);
      // If waiting auto-opened terminal before our mock, close first so we explicitly test tapping #pulse.ask
      if (await page.evaluate(() => !document.querySelector("#screen").hidden)) {
        await page.click("#termback");
        await page.waitForTimeout(200);
      }
      await page.waitForSelector("#pulse.ask");
      await page.click("#pulse.ask");
      await page.waitForSelector("#screen:not([hidden])");
      await page.waitForSelector("#xt .xterm-screen");
      await page.waitForSelector("#xt .xterm-helper-textarea", { state: "attached" });
      await page.waitForTimeout(300);
      await auditPage(page, "393x852 terminal");
      await page.screenshot({ path: path.join(SHOTS, "phone-393x852-terminal.png") });

      // Test touch vertical swipe scrollback in normal buffer
      const beforeScrollY = await page.evaluate(() => xt.term.buffer.active.viewportY);
      await touchSwipe(cdp, 200, 260, 200, 520);
      await page.waitForTimeout(150);
      const afterScrollY = await page.evaluate(() => xt.term.buffer.active.viewportY);
      assert(afterScrollY < beforeScrollY, `终端下滑应向上翻看历史: before=${beforeScrollY}, after=${afterScrollY}`);

      // Focus xterm textarea, then tap all keybar buttons and assert focus never leaves!
      await page.evaluate(() => xt.term.focus());
      const seqs = ["\x1b", "\t", "\x1b[Z", "\x1b[A", "\x1b[B", "\x1b[D", "\x1b[C", "\r", "\x03", "1", "2", "3"];
      for (const s of seqs) {
        const r = await page.evaluate(seq => {
          const b = [...document.querySelectorAll("#termkeys button")].find(x => x.dataset.seq === seq);
          b.scrollIntoView({ inline: "center" });
          const rect = b.getBoundingClientRect();
          return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
        }, s);
        await touchTapHold(cdp, r.x, r.y, 20);
        await page.waitForTimeout(30);
        const stillFocused = await page.evaluate(() => document.activeElement?.classList?.contains("xterm-helper-textarea"));
        assert.strictEqual(stillFocused, true, `按终端快捷键 ${JSON.stringify(s)} 不应让终端失去焦点`);
      }
      await page.waitForTimeout(120);
      const joinedKeys = sentKeys.join("");
      for (const s of seqs) assert(joinedKeys.includes(s), `缺少发送的终端键 ${JSON.stringify(s)}`);
      // 让“等确认满 1.8 秒就自动弹出终端”的时刻落在关闭之后：手动关掉的不能又弹出来
      await page.evaluate(() => { noCard = Date.now(); needWas = ""; });
      await page.goBack();
      await page.waitForTimeout(200);
      assert.strictEqual(await page.evaluate(() => document.querySelector("#screen").hidden), true, "按返回应关闭全屏终端");
      await page.waitForFunction(() => needWas === view, null, { timeout: 8000 });
      assert.strictEqual(await page.evaluate(() => document.querySelector("#screen").hidden), true, "手动关掉终端后不该又自动弹开");
      console.log("  OK [waiting banner -> fullscreen terminal -> swipe scroll & keybar focus & key() & back]");

      // 2g. Offline banner & recovery + draft preservation
      await page.goto(baseUrl + `/#${sids.sid1}`, { waitUntil: "networkidle" });
      await page.waitForSelector("#text");
      await page.fill("#text", "断线前没发出去的草稿内容");
      let offline = true;
      await page.route("**/api/list*", route => offline ? route.abort("internetdisconnected") : route.continue());
      await page.route("**/api/chat*", route => offline ? route.abort("internetdisconnected") : route.continue());
      await page.evaluate(() => load(true));
      await page.waitForSelector("#netbar:not([hidden])", { timeout: 5000 });
      const toastHidden = await page.evaluate(() => document.querySelector("#toast").hidden);
      assert.strictEqual(toastHidden, true, "断线时只显示顶栏提示条，不应狂弹 toast");
      offline = false;
      await page.evaluate(() => window.dispatchEvent(new Event("online")));
      await page.waitForSelector("#netbar", { state: "hidden", timeout: 5000 });
      assert.strictEqual(await page.inputValue("#text"), "断线前没发出去的草稿内容", "断线恢复后草稿不能丢");
      console.log("  OK [offline banner, auto-recovery & draft preservation]");

      await ctx.close();
    }

    console.log("3) PHONE=1 隐藏电脑端入口与复制降级测试...");
    {
      const ctx = await browser.newContext({
        viewport: { width: 393, height: 852 },
        isMobile: true,
        hasTouch: true,
        colorScheme: "light"
      });
      const page = await ctx.newPage();
      await page.route(baseUrl + "/", async route => {
        const resp = await route.fetch();
        const html = (await resp.text()).replace(/PHONE="(?:__PHONE__)?"==="1"/, 'PHONE="1"==="1"');
        await route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: html });
      });
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li");
      assert.strictEqual(await page.evaluate(() => PHONE), true, "PHONE 应为 true");

      // Settings: 停止服务 hidden
      await page.click("#mmenu");
      await page.waitForTimeout(200);
      await page.click("#setup");
      await page.waitForSelector("#settings[open]");
      assert.strictEqual(await page.evaluate(() => document.querySelector("#quit").hidden), true, "PHONE=1 时停止服务应隐藏");
      await page.click("#settingsoff");

      // Row menu: no 终端继续/在终端打开/跳转, no leading/trailing/consecutive hr
      await page.click("#main li .mmrow");
      await page.waitForSelector("#pop");
      const menuCheck = await page.evaluate(() => {
        const btns = [...document.querySelectorAll("#pop button")].map(b => b.textContent);
        const kids = [...document.querySelectorAll("#pop > :not(.pop-grab)")].map(x => x.tagName);
        let badHr = kids[0] === "HR" || kids.at(-1) === "HR";
        for (let i = 1; i < kids.length; i++) if (kids[i] === "HR" && kids[i - 1] === "HR") badHr = true;
        return { btns, badHr };
      });
      assert(!menuCheck.btns.some(t => /终端继续|在终端打开|跳转|访达/.test(t)), `PHONE=1 菜单仍有电脑入口: ${menuCheck.btns}`);
      assert.strictEqual(menuCheck.badHr, false, "菜单分隔线不应连续或在首尾");
      await page.click("#pop-mask", { position: { x: 20, y: 20 } });

      // New chat: 在终端打开 hidden
      await page.click("#mfab");
      await page.waitForSelector("#newhome");
      assert.strictEqual(await page.evaluate(() => document.querySelector("#freshterm").hidden), true, "PHONE=1 新对话页在终端打开应隐藏");

      // Copy fallback when clipboard fails
      await page.evaluate(() => {
        Object.defineProperty(navigator, "clipboard", { value: { writeText: () => Promise.reject(new Error("denied")) }, configurable: true });
        document.execCommand = () => false;
      });
      await page.evaluate(() => copyText("手动复制测试内容123"));
      await page.waitForSelector("#copybox[open]");
      assert.strictEqual(await page.inputValue("#copytxt"), "手动复制测试内容123", "复制失败时应弹出可手动选中的内容");
      await page.click("#copyoff");
      console.log("  OK [PHONE=1 hiding, menu separators & copy fallback]");
      await ctx.close();
    }

    console.log("3b) 矮屏抽屉：能划动，设置和本机一直露着...");
    for (const [w, h] of [[360, 629], [320, 480], [852, 393]]) {
      const ctx = await browser.newContext({ viewport: { width: w, height: h }, isMobile: true, hasTouch: true });
      const page = await ctx.newPage();
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li");
      await page.tap("#mmenu");
      await page.waitForTimeout(450);
      // 真实用户有几百个项目：塞够多，才看得出底部那排会不会被挤出屏幕
      await page.evaluate(() => {
        const box = document.querySelector("#proj");
        for (let i = 0; i < 80; i++) { const d = document.createElement("div"); d.textContent = "填充项目 " + i; d.style.cssText = "height:44px;flex:none"; box.append(d); }
      });
      const seen = () => page.evaluate(() => Object.fromEntries(["#setup", "#diskgo"].map(s => {
        const e = document.querySelector(s), r = e.getBoundingClientRect(), t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
        return [s, !!t && (t === e || e.contains(t))];
      })));
      assert.deepStrictEqual(await seen(), { "#setup": true, "#diskgo": true }, `${w}x${h} 打开抽屉时设置和本机应看得到、点得到`);
      const cdp = await ctx.newCDPSession(page);
      const y1 = h * 0.7, y2 = h * 0.2;
      await cdp.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x: 120, y: y1 }] });
      for (let i = 1; i <= 10; i++) {
        await cdp.send("Input.dispatchTouchEvent", { type: "touchMove", touchPoints: [{ x: 120, y: y1 + (y2 - y1) * i / 10 }] });
        await page.waitForTimeout(16);
      }
      await cdp.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
      await page.waitForTimeout(500);
      const moved = await page.evaluate(() => document.querySelector("#nav").scrollTop + document.querySelector("#proj").scrollTop);
      assert(moved > 40, `${w}x${h} 抽屉应能用手指划动，实际只动了 ${moved}px`);
      assert.deepStrictEqual(await seen(), { "#setup": true, "#diskgo": true }, `${w}x${h} 划动后设置和本机仍应看得到`);
      console.log(`  OK [抽屉 ${w}x${h}] 划动 ${Math.round(moved)}px`);
      await ctx.close();
    }

    console.log("4) 宽屏回归截图对比（1440×900、1024×768）...");
    for (const [w, h, tag] of [[1440, 900, "1440"], [1024, 768, "1024"]]) {
      const ctx = await browser.newContext({ viewport: { width: w, height: h }, colorScheme: "light" });
      const page = await ctx.newPage();
      await page.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await page.waitForSelector("#main li");
      await auditPage(page, `desktop-${tag} list`, { skipSizeCheck: true });
      await page.screenshot({ path: path.join(SHOTS, `desktop-after-${tag}-list.png`) });
      // Assert mobile-only elements are hidden on desktop
      const mobHidden = await page.evaluate(() => {
        const ids = ["#mbar", "#mfab", "#mdrawer-mask", "#mplus", "#termback", "#termkeys"];
        return ids.every(s => getComputedStyle(document.querySelector(s)).display === "none");
      });
      assert.strictEqual(mobHidden, true, `桌面端 ${tag} 不应显示任何手机专属元素`);

      await page.click(`a[href="#${sids.sid1}"]`);
      await page.waitForSelector("#flow .md");
      await page.waitForTimeout(300);
      await auditPage(page, `desktop-${tag} chat`, { skipSizeCheck: true });
      await page.screenshot({ path: path.join(SHOTS, `desktop-after-${tag}-chat.png`) });
      await ctx.close();
    }
    console.log("ALL PHONE & DESKTOP TESTS PASSED!");
  } finally {
    await browser.close();
    sleeper.kill("SIGTERM");
    srv.kill("SIGTERM");
    await new Promise(r => setTimeout(r, 300));
    fs.rmSync(baseDir, { recursive: true, force: true });
  }
})().catch(e => {
  console.error("TEST FAILED:", e);
  process.exit(1);
});
