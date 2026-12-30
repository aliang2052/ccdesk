#!/usr/bin/env node
/**
 * 文档上的“继续”端到端测试（Playwright + Chrome headless）。
 * 隔离假 HOME + 随机 CS_PORT，跑完自动清理。
 * 用法：node tests/docgo.cjs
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
    if (f.endsWith(".py") || ["VERSION", "CHANGELOG.md"].includes(f)) fs.copyFileSync(path.join(REPO, f), path.join(srvDir, f));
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
    { type: "user", timestamp: iso(now - 3600000), uuid: "u1", message: { role: "user", content: "置顶任务一：重构左侧菜单\n" + path.join(srvDir, "docs", "20261228-060000-abcd.md") } },
    { type: "assistant", timestamp: iso(now - 3500000), uuid: "a1", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", content: [{ type: "text", text: "好的，先梳理样式。" }] } }
  ]);
  writeClaude(dirA, sid2, projA, [
    { type: "user", timestamp: iso(now - 7200000), uuid: "u2", message: { role: "user", content: "置顶任务二：设置同步联调" } },
    { type: "assistant", timestamp: iso(now - 7100000), uuid: "a2", message: { role: "assistant", model: "claude-sonnet-4-5-20250929", content: [{ type: "text", text: "已经完成接口设计。" }] } }
  ]);
  writeClaude(dirB, sid3, projB, [
    { type: "user", timestamp: iso(now - 10800000), uuid: "u3", message: { role: "user", content: "置顶任务三：后端性能优化\n" + path.join(srvDir, "docs", "20261228-060001-beef.md") } },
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
      JSON.stringify({ type: "message", id: "m1", parentId: null, timestamp: iso(now - 4490000), message: { role: "user", content: [{ type: "text", text: "pi 测试对话：写一个统计脚本\n" + path.join(srvDir, "docs", "20261228-060001-beef.md") }] } }),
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

  fs.writeFileSync(path.join(docsDir, "20261228-060001-beef.md"), "两处用过\n\n- [ ] 新加的\n");
  fs.writeFileSync(path.join(docsDir, "20261228-060002-cafe.md"), "没用过\n");
  fs.writeFileSync(path.join(docsDir, "folders.json"), JSON.stringify({ folders: [{ id: "f_0000000a", name: "夹子", parent: "", ts: "" }], map: {}, pins: {} }));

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

(async () => {
  const baseDir = fs.mkdtempSync(path.join(REPO, ".tmp", "docgo-test-"));
  const { srvDir, homeDir, sids } = makeFixture(baseDir);
  const port = await freePort(), baseUrl = `http://127.0.0.1:${port}`;
  const srv = spawn("/opt/homebrew/bin/python3.13", [path.join(srvDir, "server.py")], {
    cwd: srvDir, env: { ...process.env, HOME: homeDir, CS_RULES_HOME: homeDir, CS_PORT: String(port) }, stdio: "ignore"
  });
  await waitFor(async () => (await fetch(`${baseUrl}/`)).ok, 12000, 150, "后台");
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const one = "20261228-060000-abcd", two = "20261228-060001-beef", none = "20261228-060002-cafe";
  async function open(phone) {
    const ctx = await browser.newContext(phone ? { viewport: { width: 393, height: 852 }, isMobile: true, hasTouch: true } : { viewport: { width: 1400, height: 860 } });
    const page = await ctx.newPage(), said = [], errs = [];
    page.on("pageerror", e => errs.push(e.message));
    if (phone) await page.route(baseUrl + "/", async route => {
      const resp = await route.fetch();
      await route.fulfill({ status: 200, contentType: "text/html; charset=utf-8", body: (await resp.text()).replace(/PHONE="(?:__PHONE__)?"==="1"/, 'PHONE="1"==="1"') });
    });
    // 不真的叫起 AI，只看发出去的内容
    await page.route("**/api/say", async route => { const b = route.request().postDataJSON(); said.push(b); await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify({ id: b.id }) }); });
    await page.goto(baseUrl + "/", { waitUntil: "domcontentloaded" });
    await page.waitForFunction(() => notes.length === 3 && rows.length > 3);
    return { page, said, errs };
  }
  const openDocs = (page, id) => page.evaluate(id => openDoc(id), id).then(() => page.waitForSelector("#noteto", { state: "attached" }));
  try {
    console.log("1) 只在一个对话里用过：点继续就发到那里，不动那边没发的字");
    const { page, said, errs } = await open(false);
    await page.evaluate(id => draft(id, "写了一半的话"), sids.sid1);
    await openDocs(page, one);
    assert(await page.isVisible("#notego"));
    assert((await page.getAttribute("#notego", "title")).includes("置顶任务一"));
    await page.screenshot({ path: path.join(SHOTS, "docgo-1.png") });
    await page.click("#notego");
    await waitFor(() => said.length === 1, 9000, 100, "发出去");
    assert.strictEqual(said[0].id, sids.sid1);
    assert(said[0].text.startsWith("这篇文档更新了"));
    assert(said[0].files.length === 1 && said[0].files[0].endsWith(one + ".md"));
    assert.strictEqual(await page.evaluate(() => view), sids.sid1);
    assert.strictEqual(await page.inputValue("#text"), "写了一半的话");
    assert.strictEqual(await page.evaluate(() => doc), one, "电脑上文档还开着");
    await page.screenshot({ path: path.join(SHOTS, "docgo-2.png") });

    console.log("2) 刚改的字先存好再发");
    await page.click("#notebody [contenteditable]");
    await page.keyboard.press("Meta+ArrowDown");
    await page.keyboard.type("SAVEDNOW");
    await page.click("#notego");
    await waitFor(() => said.length === 2, 9000, 100, "第二次");
    assert(fs.readFileSync(path.join(srvDir, "docs", one + ".md"), "utf8").includes("SAVEDNOW"));

    console.log("3) 两个对话用过：弹出来选；正看着其中一个就直接发");
    await openDocs(page, two);
    await page.click("#notego");
    const items = await page.$$eval("#pop button", b => b.map(x => x.textContent));
    assert.strictEqual(items.length, 2, items.join());
    assert.strictEqual(said.length, 2);
    await page.screenshot({ path: path.join(SHOTS, "docgo-3.png") });
    await page.click("#pop button:has-text('置顶任务三')");
    await waitFor(() => said.length === 3, 9000, 100, "选了再发");
    assert.strictEqual(said[2].id, sids.sid3);
    await waitFor(async () => !(await page.evaluate(() => docGoing)), 5000, 50, "发完");
    await page.click("#notego");
    await waitFor(() => said.length === 4, 9000, 100, "直接发");
    assert.strictEqual(said[3].id, sids.sid3);

    console.log("4) 没用过的没有继续；菜单里的继续和移动到能弹出下一层");
    await openDocs(page, none);
    assert(!(await page.isVisible("#notego")));
    assert(await page.evaluate(() => document.querySelector("#noteto").classList.contains("go")));
    await page.evaluate(() => { location.hash = ""; openDoc("list"); });
    await page.waitForFunction(() => !view);
    await page.click("#doclist .drow:has-text('两处用过') button[title='更多操作']");
    await page.click("#pop button:text-is('继续')");
    await page.waitForSelector("#pop button:has-text('置顶任务三')");
    await page.keyboard.press("Escape");
    await page.click("#doclist .drow:has-text('没用过') button[title='更多操作']");
    assert.strictEqual(await page.locator("#pop button:text-is('继续')").count(), 0);
    await page.click("#pop button:text-is('移动到…')");
    await page.click("#pop button:has-text('夹子')");
    await waitFor(() => JSON.parse(fs.readFileSync(path.join(srvDir, "docs", "folders.json"), "utf8")).map[none] === "f_0000000a", 5000, 100, "移动");

    console.log("5) 对话不在了：说清楚没发出去");
    await openDocs(page, one);
    await page.evaluate(() => { location.hash = ""; });
    await page.route("**/api/chat?*", r => r.fulfill({ status: 400, contentType: "application/json", body: '{"error":"找不到"}' }));
    const n = said.length;
    await page.evaluate(() => { const o = window.setTimeout; window.setTimeout = (f, t, ...a) => o(f, t === 100 ? 5 : t, ...a); });
    await page.click("#notego");
    await page.waitForFunction(() => document.body.innerText.includes("没有发出去"), null, { timeout: 9000 });
    assert.strictEqual(said.length, n);
    assert.deepStrictEqual(errs, []);

    console.log("6) 旧后台不给 used：没有继续，其他照旧");
    await page.evaluate(() => { notes = notes.map(({ used, ...n }) => n); docFoot(); });
    assert(!(await page.isVisible("#notego")));

    console.log("7) 手机：点继续后回到对话画面");
    const m = await open(true);
    await openDocs(m.page, one);
    await m.page.waitForTimeout(500);  // 等面板滑进来
    const box = await m.page.locator("#notego").boundingBox();
    assert(box.height >= 43.5 && box.x + box.width <= 393, JSON.stringify(box));
    const foot = await m.page.locator("#notefoot").boundingBox();
    assert(foot.height < 70, "手机底栏应该只有一行：" + foot.height);
    await m.page.screenshot({ path: path.join(SHOTS, "docgo-m1.png") });
    await m.page.tap("#notego");
    await waitFor(() => m.said.length === 1, 9000, 100, "手机发出去");
    assert.strictEqual(m.said[0].id, sids.sid1);
    await m.page.waitForTimeout(500);
    assert.strictEqual(await m.page.evaluate(() => [view, doc].join()), sids.sid1 + ",");
    await m.page.screenshot({ path: path.join(SHOTS, "docgo-m2.png") });
    assert.deepStrictEqual(m.errs, []);
    console.log("8) 收起和展开对话列表，父子联动，隐藏完成项，框选发送");
    const ui = await open(false), tab = ui.page;
    tab.setDefaultTimeout(6000);
    await tab.evaluate(id => location.hash = id, sids.sid1);
    await tab.waitForFunction(() => !!epoch && canAttach());
    await tab.click("#listgo");
    assert(!(await tab.isVisible("#list")));
    await tab.click("#listgo");
    assert(await tab.isVisible("#list"));
    await openDocs(tab, none);
    await tab.evaluate(async () => {
      const text = "文档标题\n父任务\n  子任务\n> 🤖 之前的记录\n独立任务";
      paper.set(text);
      paper.box.dispatchEvent(new InputEvent("input"));
      await saveNote();
    });
    const point = text => tab.evaluate(text => {
      const tree = document.createTreeWalker(paper.box, NodeFilter.SHOW_TEXT);
      while (tree.nextNode()) if(tree.currentNode.data.includes(text)){
        const r = document.createRange();
        r.selectNodeContents(tree.currentNode);
        const b = r.getBoundingClientRect();
        return [b.left + 6, b.top + b.height / 2];
      }
      throw Error(text);
    }, text);
    await tab.mouse.move(...await point("父任务"));
    await tab.click("#dhov button[title='标记完成']");
    const done = await tab.evaluate(() => paper.text());
    assert.strictEqual(done, "文档标题\n- [x] 父任务\n  - [x] 子任务\n> 🤖 之前的记录\n独立任务");
    await tab.click("#notetop [title='隐藏已完成']");
    assert.strictEqual(await tab.evaluate(() => paper.text()), done);
    assert(!(await tab.locator("#paper").innerText()).includes("父任务"));
    await tab.click("#notetop [title='显示已完成']");
    await tab.mouse.move(...await point("父任务"));
    await tab.click("#dhov button[title='改回未完成']");
    await tab.keyboard.down("Alt");
    await tab.mouse.move(...await point("子任务"));
    await tab.mouse.down();
    await tab.mouse.move(...await point("独立任务"), { steps: 5 });
    await tab.mouse.up();
    await tab.keyboard.up("Alt");
    await tab.click("#dselacts [title='直接发送']");
    await waitFor(() => ui.said.length, 5000, 50, "框选发送");
    assert.deepStrictEqual(ui.said[0].manual[0].lines, [2,3,4]);
    assert(ui.said[0].text.includes("子任务") && ui.said[0].text.includes("独立任务"));
    assert(!ui.said[0].text.includes("父任务") && !ui.said[0].text.includes("之前的记录"));
    assert.deepStrictEqual(ui.errs, []);
    console.log("全部通过");
  } finally {
    await browser.close(); srv.kill();
    fs.rmSync(baseDir, { recursive: true, force: true });
  }
})().catch(e => { console.error(e); process.exit(1); });
