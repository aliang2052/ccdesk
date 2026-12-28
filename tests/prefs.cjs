#!/usr/bin/env node
/**
 * 电脑与手机设置同步、左侧菜单一致性端到端测试（Playwright + Chrome headless）。
 * 隔离假 HOME + 随机 CS_PORT，跑完自动清理。
 * 用法：node tests/prefs.cjs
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
  const projC = path.join(homeDir, "work", "gamma-tool");
  fs.mkdirSync(projA, { recursive: true });
  fs.mkdirSync(projB, { recursive: true });
  fs.mkdirSync(projC, { recursive: true });
  fs.writeFileSync(path.join(projA, "README.md"), "# Alpha\n");
  fs.writeFileSync(path.join(projB, "app.py"), "print(1)\n");
  fs.writeFileSync(path.join(projC, "main.txt"), "gamma\n");

  const now = Date.now();
  const iso = ms => new Date(ms).toISOString();
  const enc = p => p.replace(/[^a-zA-Z0-9]/g, "-");

  // 1) Claude chats (projA + projB, including pinned, starred, archived, auto)
  const claudeProj = path.join(homeDir, ".claude", "projects");
  const dirA = path.join(claudeProj, enc(projA));
  const dirB = path.join(claudeProj, enc(projB));
  fs.mkdirSync(dirA, { recursive: true });
  fs.mkdirSync(dirB, { recursive: true });

  function writeClaude(dir, sid, cwd, entries) {
    const lines = entries.map(e => JSON.stringify({ cwd, sessionId: sid, ...e }));
    fs.writeFileSync(path.join(dir, `${sid}.jsonl`), lines.join("\n") + "\n");
  }

  const sid1 = "11111111-1111-4111-8111-111111111111";
  const sid2 = "22222222-2222-4222-8222-222222222222";
  const sid3 = "33333333-3333-4333-8333-333333333333";
  const sidArch = "44444444-4444-4444-8444-444444444444";
  const sidAuto = "55555555-5555-4555-8555-555555555555";

  writeClaude(dirA, sid1, projA, [
    { type: "user", timestamp: iso(now - 3600000), uuid: "u1", message: { role: "user", content: "置顶任务一：重构左侧菜单" } },
    { type: "assistant", timestamp: iso(now - 3500000), uuid: "a1", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", content: [{ type: "text", text: "好的，先梳理样式。" }] } }
  ]);
  writeClaude(dirA, sid2, projA, [
    { type: "user", timestamp: iso(now - 7200000), uuid: "u2", message: { role: "user", content: "置顶任务二：设置同步联调" } },
    { type: "assistant", timestamp: iso(now - 7100000), uuid: "a2", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", content: [{ type: "text", text: "已经完成接口设计。" }] } }
  ]);
  writeClaude(dirB, sid3, projB, [
    { type: "user", timestamp: iso(now - 10800000), uuid: "u3", message: { role: "user", content: "置顶任务三：后端性能优化" } },
    { type: "assistant", timestamp: iso(now - 10700000), uuid: "a3", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", content: [{ type: "text", text: "延迟下降了 60%。" }] } }
  ]);
  writeClaude(dirB, sidArch, projB, [
    { type: "user", timestamp: iso(now - 90000000), uuid: "u4", message: { role: "user", content: "已归档的历史排查记录" } },
    { type: "assistant", timestamp: iso(now - 89900000), uuid: "a4", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", content: [{ type: "text", text: "排查完成。" }] } }
  ]);
  writeClaude(dirA, sidAuto, projA, [
    { type: "user", timestamp: iso(now - 500000), uuid: "u5", isMeta: false, message: { role: "user", content: "自动脚本检查构建产物" } },
    { type: "assistant", timestamp: iso(now - 490000), uuid: "a5", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", content: [{ type: "text", text: "构建通过。" }] } }
  ]);

  // 2) Codex chat (~/.codex/state_5.sqlite + rollout jsonl)
  const codexSid = "66666666-6666-4666-8666-666666666666";
  const codexRoot = path.join(homeDir, ".codex");
  const codexDir = path.join(codexRoot, "sessions", "2026", "12", "28");
  fs.mkdirSync(codexDir, { recursive: true });
  const codexRollout = path.join(codexDir, `rollout-2026-12-28T06-00-00-${codexSid}.jsonl`);
  fs.writeFileSync(
    codexRollout,
    [
      JSON.stringify({ timestamp: iso(now - 4000000), type: "session_meta", payload: { id: codexSid, cwd: projA, timestamp: iso(now - 4000000), originator: "codex_cli_rs" } }),
      JSON.stringify({ timestamp: iso(now - 3990000), type: "response_item", payload: { type: "message", role: "user", content: [{ type: "input_text", text: "Codex 测试对话：检查构建配置" }] } }),
      JSON.stringify({ timestamp: iso(now - 3980000), type: "response_item", payload: { type: "message", role: "assistant", content: [{ type: "output_text", text: "配置看起来没有问题。" }] } })
    ].join("\n") + "\n"
  );
  execFileSync("/opt/homebrew/bin/python3.13", ["-c", `
import json, sqlite3, sys
state_db, hist_db, sid, rollout, cwd, ts = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], int(sys.argv[6])
c = sqlite3.connect(state_db)
c.execute("""CREATE TABLE threads (
    id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL,
    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
    source TEXT NOT NULL, model_provider TEXT NOT NULL,
    cwd TEXT NOT NULL, title TEXT NOT NULL,
    sandbox_policy TEXT NOT NULL, approval_mode TEXT NOT NULL,
    archived INTEGER NOT NULL DEFAULT 0,
    created_at_ms INTEGER, updated_at_ms INTEGER,
    thread_source TEXT, recency_at_ms INTEGER NOT NULL DEFAULT 0, name TEXT)""")
c.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
    (sid, rollout, ts // 1000, ts // 1000, "cli", "openai", cwd, "Codex 测试对话", "{}", "on-request", 0, ts, ts, None, ts, "Codex 测试对话"))
c.commit(); c.close()
h = sqlite3.connect(hist_db)
h.execute("""CREATE TABLE thread_items (
    thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, item_id TEXT NOT NULL,
    rollout_ordinal INTEGER NOT NULL, created_at_ms INTEGER NOT NULL,
    item_json TEXT NOT NULL, item_type TEXT NOT NULL DEFAULT '',
    updated_at_ordinal INTEGER NOT NULL DEFAULT 0,
    started_at_ms INTEGER, completed_at_ms INTEGER,
    PRIMARY KEY (thread_id, turn_id, item_id))""")
h.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?,?,?)",
    (sid, "t1", "i1", 1, ts - 2000, json.dumps({"content": [{"type": "text", "text": "Codex 测试对话：检查构建配置"}]}, ensure_ascii=False), "userMessage", 1, ts - 2000, ts - 2000))
h.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?,?,?)",
    (sid, "t1", "i2", 2, ts, json.dumps({"text": "配置看起来没有问题。", "phase": "final_answer"}, ensure_ascii=False), "agentMessage", 2, ts, ts))
h.commit(); h.close()
`, path.join(codexRoot, "state_5.sqlite"), path.join(codexRoot, "thread_history_1.sqlite"), codexSid, codexRollout, projA, String(now - 3980000)]);

  // 3) pi chat (~/.pi/agent/sessions/--...--/)
  const piSid = "77777777-7777-4777-8777-777777777777";
  const piDir = path.join(homeDir, ".pi", "agent", "sessions", `--${projB.replace(/^\//, "").replace(/\//g, "-")}--`);
  fs.mkdirSync(piDir, { recursive: true });
  fs.writeFileSync(
    path.join(piDir, `2026-12-28T06-00-00-000Z_${piSid}.jsonl`),
    [
      JSON.stringify({ type: "session", version: 3, id: piSid, timestamp: iso(now - 4500000), cwd: projB }),
      JSON.stringify({ type: "message", id: "m1", parentId: null, timestamp: iso(now - 4490000), message: { role: "user", content: [{ type: "text", text: "pi 测试对话：写一个统计脚本" }] } }),
      JSON.stringify({ type: "message", id: "m2", parentId: "m1", timestamp: iso(now - 4480000), message: { role: "assistant", model: "claude-sonnet-4-5", content: [{ type: "text", text: "脚本写好了。" }] } })
    ].join("\n") + "\n"
  );

  fs.writeFileSync(path.join(srvDir, "marks.json"), JSON.stringify({
    [sid1]: { pin: now - 5000, star: now - 4000 },
    [sid2]: { pin: now - 3000 },
    [sid3]: { pin: now - 2000 },
    [sidArch]: { arch: now - 6000 }
  }));
  fs.writeFileSync(path.join(srvDir, "places.json"), JSON.stringify([projA, projB]));

  const docsDir = path.join(srvDir, "docs");
  fs.mkdirSync(docsDir, { recursive: true });
  fs.writeFileSync(path.join(docsDir, "20261228-060000-abcd.md"), "# 同步检查清单\n\n- [x] 验证菜单一致\n");

  return { srvDir, homeDir, projA, projB, projC, sids: { sid1, sid2, sid3, sidArch, sidAuto, codexSid, piSid } };
}

async function waitFor(fn, timeoutMs = 9000, stepMs = 200, label = "condition") {
  const end = Date.now() + timeoutMs;
  let lastErr;
  while (Date.now() < end) {
    try {
      const v = await fn();
      if (v) return v;
    } catch (e) { lastErr = e; }
    await new Promise(r => setTimeout(r, stepMs));
  }
  throw new Error(`Timeout waiting for ${label}${lastErr ? ": " + lastErr.message : ""}`);
}

async function extractNavMenu(page) {
  return page.evaluate(() => {
    const isVis = el => {
      if (!el || el.hidden) return false;
      const st = getComputedStyle(el);
      return st.display !== "none" && st.visibility !== "hidden" && parseFloat(st.opacity) > 0;
    };
    const textOf = el => (el?.textContent || "").trim();
    const srcItems = [];
    for (const child of document.querySelectorAll("#src > *")) {
      if (!isVis(child)) continue;
      if (child.matches("button.item")) {
        const sm = child.querySelector("small");
        srcItems.push({
          cls: "newchat",
          label: textOf(child.querySelector("b")),
          badge: sm && isVis(sm) ? textOf(sm) : "",
          hasArrow: false
        });
      } else if (child.matches(".row")) {
        const btn = child.querySelector(":scope > button.item");
        const sm = btn?.querySelector("small");
        const tw = child.querySelector(":scope > .tw");
        srcItems.push({
          cls: child.className,
          label: textOf(btn?.querySelector("b")),
          count: sm && isVis(sm) ? textOf(sm) : "",
          hasArrow: !!(tw && isVis(tw))
        });
      }
    }
    const projSec = document.querySelector("#projh .sec");
    const projHead = projSec && isVis(projSec) ? {
      label: textOf(projSec.querySelector(".nm span")),
      hasArrow: isVis(projSec.querySelector(".tw")),
      hasAdd: isVis(projSec.querySelector(".ic"))
    } : null;
    const projBox = document.querySelector("#proj");
    const projItems = projBox && isVis(projBox)
      ? [...projBox.querySelectorAll(":scope > .item")].filter(isVis).map(it => ({
          label: textOf(it.querySelector(".nm span")),
          count: textOf(it.querySelector(":scope > small"))
        }))
      : [];
    const docSec = document.querySelector("#docs .sec");
    const docHead = docSec && isVis(docSec) ? {
      label: textOf(docSec.querySelector(".nm span")),
      count: textOf(docSec.querySelector(".nm small")),
      hasArrow: isVis(docSec.querySelector(".tw")),
      hasAdd: isVis(docSec.querySelector(".ic"))
    } : null;
    const libBtn = document.querySelector("#libnav .item");
    const libItem = libBtn && isVis(libBtn) ? {
      label: textOf(libBtn.querySelector("b")),
      count: textOf(libBtn.querySelector("small"))
    } : null;
    const footItems = [...document.querySelectorAll("#foot > button")].filter(isVis).map(b => ({
      id: b.id,
      text: textOf(b)
    }));
    return { srcItems, projHead, projItems, docHead, libItem, footItems };
  });
}

async function auditMobileVisible(page, label) {
  const res = await page.evaluate(() => {
    const vw = window.innerWidth;
    const docOverflow = document.documentElement.scrollWidth - vw;
    const small = [];
    const isVis = el => {
      if (!el || el.hidden) return false;
      const st = getComputedStyle(el);
      if (st.display === "none" || st.visibility === "hidden" || parseFloat(st.opacity) === 0) return false;
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0 || r.right <= 0 || r.left >= vw || r.bottom <= 0 || r.top >= window.innerHeight) return false;
      for (let p = el.parentElement; p; p = p.parentElement) {
        const ps = getComputedStyle(p);
        if (ps.display === "none" || ps.visibility === "hidden" || parseFloat(ps.opacity) === 0) return false;
      }
      return true;
    };
    for (const el of document.querySelectorAll("button, a, input, select, textarea")) {
      if (!isVis(el) || el.matches(".md a, .md .fp, .u .x a, .u .x .fp, .t a, .fromlink, .lib-chk, input[type=checkbox], input[type=radio]")) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 43.5 || r.height < 43.5) {
        small.push({ id: el.id, cls: el.className, text: (el.textContent || el.title || "").trim().slice(0, 20), w: Math.round(r.width), h: Math.round(r.height) });
      }
    }
    return { docOverflow, small };
  });
  assert(res.docOverflow <= 0, `[${label}] 横向溢出: ${res.docOverflow}`);
  assert.strictEqual(res.small.length, 0, `[${label}] 按钮小于 44px: ${JSON.stringify(res.small)}`);
}

(async () => {
  const baseDir = fs.mkdtempSync(path.join(REPO, ".tmp", "prefs-test-"));
  const { srvDir, homeDir, projA, projB, sids } = makeFixture(baseDir);
  const port = await freePort();
  const baseUrl = `http://127.0.0.1:${port}`;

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
    // 1) 创建手机页（PHONE=1）带旧 localStorage，先打开以验证手机绝不 seed 后台
    console.log("1) 手机旧设置被电脑覆盖（第一次以电脑为准）...");
    const phoneCtx = await browser.newContext({
      viewport: { width: 393, height: 852 },
      isMobile: true,
      hasTouch: true,
      colorScheme: "light"
    });
    const phonePage = await phoneCtx.newPage();
    let phonePrefsPosts = [];
    await phonePage.route(baseUrl + "/", async route => {
      const resp = await route.fetch();
      const html = (await resp.text()).replace(/PHONE="(?:__PHONE__)?"==="1"/, 'PHONE="1"==="1"');
      await route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: html });
    });
    phonePage.on("request", req => {
      if (req.url().includes("/api/prefs") && req.method() === "POST") {
        phonePrefsPosts.push(req.postDataJSON());
      }
    });
    await phonePage.addInitScript(({ projA, projB, sids }) => {
      if (!sessionStorage.__seededPhone) {
        sessionStorage.__seededPhone = "1";
        localStorage.skipReset = "1";
        localStorage.hideKinds = "pi";
        localStorage.auto = "1";
        localStorage.full = "1";
        localStorage.skip = "0";
        localStorage.hidden = "1";
        localStorage.newDir = "~/old-phone-dir";
        localStorage.pinOrder = JSON.stringify([sids.sid3, sids.sid1, sids.sid2]);
        localStorage.pinColor = JSON.stringify({ [projA]: 0, [projB]: 1 });
      }
    }, { projA, projB, sids });

    await phonePage.goto(baseUrl + "/", { waitUntil: "networkidle" });
    await phonePage.waitForSelector("#main [data-pin]");
    await phonePage.waitForTimeout(400);
    assert.strictEqual(await phonePage.evaluate(() => PHONE), true, "手机页 PHONE 应为 true");
    assert.strictEqual(phonePrefsPosts.length, 0, `手机页初始加载不应 POST /api/prefs，实际发了: ${JSON.stringify(phonePrefsPosts)}`);

    // 创建电脑页（默认开关 + 自定义置顶顺序与颜色）
    const deskCtx = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: "light" });
    const deskPage = await deskCtx.newPage();
    await deskPage.addInitScript(({ projA, projB, sids }) => {
      if (!sessionStorage.__seededDesk) {
        sessionStorage.__seededDesk = "1";
        localStorage.skipReset = "1";
        // 电脑没设 hideKinds/auto/full/skip/newDir/hidden（全用默认值），只设了置顶顺序和颜色
        localStorage.pinOrder = JSON.stringify([sids.sid2, sids.sid1, sids.sid3]);
        localStorage.pinColor = JSON.stringify({ [projA]: 4, [projB]: 2 });
      }
    }, { projA, projB, sids });

    await deskPage.goto(baseUrl + "/", { waitUntil: "networkidle" });
    await deskPage.waitForSelector("#main [data-pin]");

    // 等待手机自动轮询（<= 5s）后被电脑的设置全部覆盖
    await waitFor(async () => {
      const st = await phonePage.evaluate(() => ({
        hideKinds: localStorage.hideKinds || "",
        auto: localStorage.auto,
        full: localStorage.full,
        skip: localStorage.skip,
        hidden: localStorage.hidden,
        newDir: localStorage.newDir || "",
        fullCls: document.body.classList.contains("full"),
        skipChk: document.querySelector("#skip").checked,
        autoChk: document.querySelector("#auto").checked,
        pins: [...document.querySelectorAll("#main [data-pin]")].map(x => x.dataset.pin)
      }));
      return st.hideKinds === "" && st.auto === "0" && st.full === "0" && st.skip === "1" && st.hidden === "0" && st.newDir === "" && !st.fullCls && st.skipChk && !st.autoChk && st.pins.join(",") === `${sids.sid2},${sids.sid1},${sids.sid3}`;
    }, 9000, 250, "phone overwritten by desktop defaults & pins");

    // 校验两边置顶顺序和颜色完全一致
    const getPins = p => p.evaluate(() => ({
      ids: [...document.querySelectorAll("#main [data-pin]")].map(x => x.dataset.pin),
      colors: [...document.querySelectorAll("#main .pg")].map(x => x.style.getPropertyValue("--pj").trim())
    }));
    const dPins = await getPins(deskPage);
    const pPins = await getPins(phonePage);
    assert.deepStrictEqual(pPins, dPins, `置顶顺序和颜色不一致: desk=${JSON.stringify(dPins)} phone=${JSON.stringify(pPins)}`);
    await deskPage.screenshot({ path: path.join(SHOTS, "prefs-desktop-menu.png") });
    console.log("  OK [first-time desktop wins + pins & colors match]");

    // 2) 左侧菜单逐项对比（顺序、文字、图标/箭头、数字）
    console.log("2) 电脑与手机左侧菜单逐项对比...");
    await phonePage.click("#mmenu");
    await phonePage.waitForTimeout(300);
    await auditMobileVisible(phonePage, "phone drawer full");
    await phonePage.screenshot({ path: path.join(SHOTS, "prefs-phone-drawer.png") });

    const deskMenu = await extractNavMenu(deskPage);
    const phoneMenu = await extractNavMenu(phonePage);

    // 快捷键提示 "N" 电脑显示、手机不显示
    assert.strictEqual(deskMenu.srcItems[0].badge, "N", "电脑新对话应显示 N");
    assert.strictEqual(phoneMenu.srcItems[0].badge, "", "手机新对话不应显示 N");
    // 去掉快捷键 badge 差异后逐项深比较
    const norm = m => ({
      ...m,
      srcItems: m.srcItems.map(({ badge, ...rest }) => rest)
    });
    assert.deepStrictEqual(norm(phoneMenu), norm(deskMenu), `左右菜单不一致:\ndesk=${JSON.stringify(norm(deskMenu))}\nphone=${JSON.stringify(norm(phoneMenu))}`);

    // 校验“全部对话 / 项目 / 文档”三个箭头左侧对齐
    const arrowAlign = await phonePage.evaluate(() => {
      const xs = [
        document.querySelector("#src .row.top > .tw"),
        document.querySelector("#projh .sec > .tw"),
        document.querySelector("#docs .sec > .tw")
      ].map(el => Math.round(el.getBoundingClientRect().left));
      return xs;
    });
    assert(Math.max(...arrowAlign) - Math.min(...arrowAlign) <= 2, `全部对话/项目/文档箭头未对齐: ${JSON.stringify(arrowAlign)}`);
    console.log("  OK [desktop & phone left menus strictly equal + arrows aligned]");

    // 3) 手机端收放（srcFold / projFold）与“添加项目”完整走通
    console.log("3) 手机抽屉收放、点全部对话收起抽屉、添加项目（含返回手势）...");
    // 3a. 点“全部对话”箭头：只收放、不收起抽屉，且不同步到电脑
    await phonePage.click("#src .row.top > .tw");
    await phonePage.waitForTimeout(150);
    assert.strictEqual(await phonePage.evaluate(() => document.body.classList.contains("mnav")), true, "点来源箭头不应收起抽屉");
    assert.strictEqual(await phonePage.evaluate(() => document.querySelectorAll("#src .row.sub").length), 0, "收起后 Agent 子项应折叠");
    assert.strictEqual(await deskPage.evaluate(() => document.querySelectorAll("#src .row.sub").length), 3, "srcFold 不应同步到电脑");
    // 3b. 点“项目”收放箭头：#proj 真的收起（display:none）
    await phonePage.click("#projh .sec > .tw");
    await phonePage.waitForTimeout(150);
    assert.strictEqual(await phonePage.evaluate(() => getComputedStyle(document.querySelector("#proj")).display), "none", "projFold 收起时手机 #proj 必须隐藏");
    assert.strictEqual(await deskPage.evaluate(() => getComputedStyle(document.querySelector("#proj")).display !== "none"), true, "projFold 不应同步到电脑");
    await phonePage.screenshot({ path: path.join(SHOTS, "prefs-phone-folded.png") });
    // 展开回来
    await phonePage.click("#src .row.top > .tw");
    await phonePage.click("#projh .sec > .tw");
    await phonePage.waitForTimeout(150);
    assert.strictEqual(await phonePage.evaluate(() => document.querySelectorAll("#src .row.sub").length), 3, "重新展开应恢复 3 个 Agent");
    assert.strictEqual(await phonePage.evaluate(() => getComputedStyle(document.querySelector("#proj")).display !== "none"), true, "重新展开应显示项目列表");

    // 3c. “添加项目”弹窗 + 返回手势 + 选文件夹添加成功
    await phonePage.click('#projh .sec button[title="添加项目"]');
    await phonePage.waitForSelector("#browse[open]");
    await phonePage.waitForSelector("#blist .f");
    await phonePage.waitForTimeout(200);
    assert.strictEqual(await phonePage.textContent("#browseh"), "添加项目");
    await auditMobileVisible(phonePage, "phone add-project browse");
    await phonePage.screenshot({ path: path.join(SHOTS, "prefs-phone-addproj.png") });
    // 返回手势关闭弹窗
    await phonePage.goBack();
    await phonePage.waitForTimeout(200);
    assert.strictEqual(await phonePage.evaluate(() => document.querySelector("#browse").open), false, "返回手势应关闭添加项目弹窗");
    assert.strictEqual(await phonePage.evaluate(() => document.body.classList.contains("mnav")), true, "关闭添加项目弹窗后仍在抽屉里");

    // 再次打开，选 ~/work/gamma-tool 并添加
    await phonePage.click('#projh .sec button[title="添加项目"]');
    await phonePage.waitForSelector("#browse[open]");
    await phonePage.click('#blist .f button:has-text("work")');
    await phonePage.waitForSelector('#blist .f button:has-text("gamma-tool")');
    await phonePage.click('#blist .f button:has-text("gamma-tool")');
    await phonePage.waitForTimeout(150);
    assert((await phonePage.textContent("#bgo")).includes("gamma-tool"), "确认按钮应显示选“gamma-tool”");
    await phonePage.click("#bgo");
    await waitFor(() => phonePage.evaluate(() => [...document.querySelectorAll("#proj .item .nm span")].some(s => s.textContent === "gamma-tool")), 5000, 150, "gamma-tool added to proj");

    // 点“全部对话”本身 -> 选中并收起抽屉
    await phonePage.click("#src .row.top > .item");
    await phonePage.waitForTimeout(250);
    assert.strictEqual(await phonePage.evaluate(() => document.body.classList.contains("mnav")), false, "点全部对话本身应收起抽屉");
    console.log("  OK [fold/unfold, add-project browse + back gesture + select folder, tap all closes drawer]");

    // 4) 双向隐藏 Agent 同步：电脑隐藏 Codex -> 手机几秒内跟着变；手机改回来并隐藏 pi -> 电脑几秒内跟着变
    console.log("4) 双向隐藏 Agent 同步...");
    await deskPage.click("#setup");
    await deskPage.waitForSelector("#settings[open]");
    await deskPage.click('#setnav [data-tab="agents"]');
    await deskPage.click("#agentsgo");
    await deskPage.waitForSelector('#aglist input[aria-label="显示 Codex"]');
    await deskPage.click('#aglist input[aria-label="显示 Codex"]');
    await deskPage.click("#agoff");
    assert.strictEqual(await deskPage.evaluate(() => localStorage.hideKinds), "codex");

    await waitFor(async () => {
      const names = await phonePage.evaluate(() => [...document.querySelectorAll("#src .row.sub .item b")].map(b => b.textContent));
      return !names.includes("Codex") && names.includes("Claude") && names.includes("pi");
    }, 9000, 250, "phone hides Codex after desktop");

    // 手机反过来操作：把 Codex 开回来、把 pi 关掉
    await phonePage.click("#mmenu");
    await phonePage.waitForTimeout(200);
    await phonePage.click("#setup");
    await phonePage.waitForSelector("#settings[open]");
    await phonePage.click('#setnav [data-tab="agents"]');
    await phonePage.click("#agentsgo");
    await phonePage.waitForSelector('#aglist input[aria-label="显示 Codex"]');
    await phonePage.click('#aglist input[aria-label="显示 Codex"]');
    await phonePage.click('#aglist input[aria-label="显示 pi"]');
    await phonePage.click("#agoff");

    await waitFor(async () => {
      const names = await deskPage.evaluate(() => [...document.querySelectorAll("#src .row.sub .item b")].map(b => b.textContent));
      return names.includes("Codex") && !names.includes("pi") && names.includes("Claude");
    }, 9000, 250, "desktop updates after phone hides pi & shows Codex");
    console.log("  OK [bidirectional Agent hide/show sync]");

    // 5) 请求慢时不冲回 + 拖动置顶不被同步打断
    console.log("5) 请求慢时不冲回 & 拖动置顶不被同步打断...");
    let releaseSlow;
    const slowGate = new Promise(r => { releaseSlow = r; });
    let slowSeen = false;
    await deskPage.route("**/api/prefs", async route => {
      if (route.request().method() === "POST" && !slowSeen) {
        slowSeen = true;
        await slowGate;
      }
      await route.continue();
    });
    await deskPage.click("#setup");
    await deskPage.waitForSelector("#settings[open]");
    await deskPage.click('#setnav [data-tab="general"]');
    await deskPage.click("#full");
    assert.strictEqual(await deskPage.evaluate(() => document.body.classList.contains("full") && document.querySelector("#full").checked), true, "本地切换应立刻生效");
    // 请求还在路上时强刷 /api/list（返回的是旧的 full:"0"）
    await deskPage.evaluate(() => load(true));
    await deskPage.waitForTimeout(400);
    assert.strictEqual(await deskPage.evaluate(() => document.body.classList.contains("full") && document.querySelector("#full").checked), true, "请求未返回时收到旧列表不能冲回本地修改");
    releaseSlow();
    await deskPage.click("#settingsoff");
    await waitFor(() => phonePage.evaluate(() => document.body.classList.contains("full") && document.querySelector("#full").checked), 9000, 250, "phone applies full=1 after slow POST finishes");
    await deskPage.unroute("**/api/prefs");

    // 拖动置顶期间收到同步不打断拖动
    await deskPage.evaluate(() => { pinDrag = true; });
    await phonePage.evaluate(() => { pinSave([location.hash, ...document.querySelectorAll("#main [data-pin]")].slice(1).map(x => x.dataset.pin).reverse()); });
    await deskPage.evaluate(() => load(true));
    await deskPage.waitForTimeout(300);
    assert.strictEqual(await deskPage.evaluate(() => pinDrag === true), true, "收到同步不应打断正在进行的 pinDrag");
    await deskPage.evaluate(() => { pinDrag = null; draw(); });
    console.log("  OK [slow POST no-revert & pinDrag uninterrupted]");

    // 6) 旧后台（去掉 prefs 字段）绝不请求 /api/prefs + 侧聊小窗（inside）只读不写
    console.log("6) 旧后台兼容（不请求 /api/prefs）与侧聊小窗只读...");
    {
      const oldCtx = await browser.newContext({ viewport: { width: 1280, height: 800 }, colorScheme: "light" });
      const oldPage = await oldCtx.newPage();
      let oldPrefsCalls = 0;
      await oldPage.route("**/api/list*", async route => {
        const resp = await route.fetch();
        const data = await resp.json();
        delete data.prefs;
        await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(data) });
      });
      await oldPage.route("**/api/prefs*", async route => {
        oldPrefsCalls++;
        await route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ error: "不可用" }) });
      });
      await oldPage.goto(baseUrl + "/", { waitUntil: "networkidle" });
      await oldPage.waitForSelector("#main li");
      await oldPage.click("#setup");
      await oldPage.waitForSelector("#settings[open]");
      await oldPage.click('#setnav [data-tab="general"]');
      await oldPage.click("#full");
      await oldPage.click('#setnav [data-tab="run"]');
      await oldPage.click("#skip");
      await oldPage.click("#settingsoff");
      await oldPage.waitForTimeout(500);
      assert.strictEqual(oldPrefsCalls, 0, `旧后台（无 prefs 字段）绝不能请求 /api/prefs，实际请求了 ${oldPrefsCalls} 次`);
      await oldCtx.close();

      // 侧聊小窗（?side=1）只读不写
      const sideCtx = await browser.newContext({ viewport: { width: 480, height: 800 }, colorScheme: "light" });
      const sidePage = await sideCtx.newPage();
      let sidePrefsCalls = 0;
      sidePage.on("request", req => {
        if (req.url().includes("/api/prefs")) sidePrefsCalls++;
      });
      await sidePage.goto(`${baseUrl}/?side=1#${sids.sid1}`, { waitUntil: "networkidle" });
      await sidePage.waitForTimeout(500);
      assert.strictEqual(sidePrefsCalls, 0, `侧聊小窗不应请求 /api/prefs，实际请求了 ${sidePrefsCalls} 次`);
      await sideCtx.close();
    }
    console.log("  OK [old backend never calls /api/prefs + side window read-only]");

    await deskCtx.close();
    await phoneCtx.close();
    console.log("ALL PREFS & MENU PARITY TESTS PASSED!");
  } finally {
    await browser.close();
    srv.kill("SIGTERM");
    await new Promise(r => setTimeout(r, 300));
    fs.rmSync(baseDir, { recursive: true, force: true });
  }
})().catch(e => {
  console.error("PREFS TEST FAILED:", e);
  process.exit(1);
});
