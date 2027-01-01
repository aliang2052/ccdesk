"""CCDesk 5 项新功能的单元测试：全部使用本仓库 .tmp/ 下的假 HOME，不碰真实数据。"""
import gzip
import base64
import hashlib
import socket
import ssl
import secrets
import http.client
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import quote

REPO = Path(__file__).resolve().parent.parent
TMP_BASE = REPO / ".tmp"
TMP_BASE.mkdir(exist_ok=True)
FAKE_HOME = Path(tempfile.mkdtemp(prefix="ccdesk_test_", dir=TMP_BASE))

# 在导入任何项目模块前先把 HOME 和 CS_RULES_HOME 切到假目录
os.environ["HOME"] = str(FAKE_HOME)
RULES_HOME = FAKE_HOME / "rules_home"
RULES_HOME.mkdir(exist_ok=True)
os.environ["CS_RULES_HOME"] = str(RULES_HOME)
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import agents
import agy
import asks
import branch
import codex
import disk
import docs
import fulltext
import gitview
import library
import look
import nap
import phone
import pi
import prefs
import qr
import rules
import server
import share
import side
import sizes
import skills
import spend
import tasks
import term
import usage
import remote
import appgate

phone.BIND = "127.0.0.1"
os.environ["CS_APP_PORT"] = "0"
os.environ["CS_PHONE_PORT"] = "0"
# 只在测试中把回环连接当作局域网，外部来源拒绝另测。
phone._lan_source = lambda ip: ip == "127.0.0.1"

# 把服务写在本目录的数据文件也隔离到假目录
TEST_DATA = FAKE_HOME / "app_data"
TEST_DATA.mkdir(exist_ok=True)
agents.FILE = TEST_DATA / "agents.json"
agents.HOME = FAKE_HOME
agents.BIN_DIRS = (FAKE_HOME / ".local/bin",)
agents.invalidate()
rules.SAVED = TEST_DATA / "rules.json"
rules.OLD = TEST_DATA / "rules-backup"
rules.HOME = RULES_HOME
server.CACHE = TEST_DATA / "cache.json"
server.MARKS = TEST_DATA / "marks.json"
server.WEBOPEN = TEST_DATA / "webopen.json"
server.TRASH = TEST_DATA / "trash"
server.FILES = TEST_DATA / "files"
side.FILE = TEST_DATA / "sides.json"
branch.FILE = TEST_DATA / "branches.json"
tasks.FILE = TEST_DATA / "tasks.json"
nap.FILE = TEST_DATA / "nap.json"
prefs.FILE = TEST_DATA / "prefs.json"
phone.DIR = TEST_DATA / "phone"
usage.SAVED = TEST_DATA / "usage.json"
usage.data["models_at"] = time.time()
usage.data["commands_at"] = time.time()
_TEST_TAG = f"{os.getpid()}-{int(time.time() * 1000) % 100000}"
term.DOOR = TMP_BASE / f"ccdesk-t-{_TEST_TAG}.sock"
term.KEEP_SOCK = TMP_BASE / f"ccdesk-t-{_TEST_TAG}.keep"

CLAUDE_SID = "11111111-1111-1111-1111-111111111111"
CLAUDE_AUTO_SID = "11111111-1111-1111-1111-111111111112"
CLAUDE_TRASH_SID = "11111111-1111-1111-1111-111111111113"
CLAUDE_INO_SID = "11111111-1111-1111-1111-111111111114"
AGY_SID = "22222222-2222-2222-2222-222222222222"
AGY_CHILD_SID = "22222222-2222-2222-2222-222222222223"
CODEX_SID = "33333333-3333-3333-3333-333333333333"
CODEX_ARCH_SID = "33333333-3333-3333-3333-333333333334"
CODEX_SUB_SID = "33333333-3333-3333-3333-333333333335"


def write_jsonl(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def init_fake_codex(root, cwd):
    """按 Codex 真实表结构建最小假库（不含任何真实内容）。"""
    root.mkdir(parents=True, exist_ok=True)
    state_db = root / "state_5.sqlite"
    hist_db = root / "thread_history_1.sqlite"
    for p in (state_db, hist_db):
        if p.exists():
            p.unlink()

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
    rows = [
        (CODEX_SID, str(root / "rollout1.jsonl"), 1700000000, 1700000100, "cli", "openai",
         cwd, "Codex 默认标题", "{}", "on-request", 0, 1700000000000, 1700000100000, None, 1700000100000, "Codex 示例对话"),
        (CODEX_ARCH_SID, str(root / "rollout2.jsonl"), 1700000000, 1700000100, "cli", "openai",
         cwd, "已归档", "{}", "on-request", 1, 1700000000000, 1700000100000, None, 1700000100000, "已归档 Codex"),
        (CODEX_SUB_SID, str(root / "rollout3.jsonl"), 1700000000, 1700000100, "cli", "openai",
         cwd, "子代理", "{}", "on-request", 0, 1700000000000, 1700000100000, "subagent", 1700000100000, "子代理 Codex"),
    ]
    c.executemany("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()

    h = sqlite3.connect(hist_db)
    h.execute("""CREATE TABLE thread_items (
        thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, item_id TEXT NOT NULL,
        rollout_ordinal INTEGER NOT NULL, created_at_ms INTEGER NOT NULL,
        item_json TEXT NOT NULL, item_type TEXT NOT NULL DEFAULT '',
        updated_at_ordinal INTEGER NOT NULL DEFAULT 0,
        started_at_ms INTEGER, completed_at_ms INTEGER,
        PRIMARY KEY (thread_id, turn_id, item_id))""")
    items = [
        (CODEX_SID, "t1", "i1", 1, 1700000001000,
         json.dumps({"content": [{"type": "text", "text": '请查一下 MixedCase 和 "quoted\\path" 100%_test'}]}, ensure_ascii=False),
         "userMessage", 1, 1700000001000, 1700000001000),
        (CODEX_SID, "t1", "i2", 2, 1700000002000,
         json.dumps({"command": "echo SECRET_CMD_OUTPUT"}, ensure_ascii=False),
         "commandExecution", 2, 1700000002000, 1700000004000),
        (CODEX_SID, "t1", "i3", 3, 1700000005000,
         json.dumps({"text": "正在检查目录内容", "phase": "commentary"}, ensure_ascii=False),
         "agentMessage", 3, 1700000005000, 1700000006000),
        (CODEX_SID, "t1", "i4", 4, 1700000007000,
         json.dumps({"text": "这是 Codex 最终回答\n第二行包含 AlphaWord 和 BetaWord\n```py\nprint(1)\n```", "phase": "final_answer"}, ensure_ascii=False),
         "agentMessage", 4, 1700000007000, 1700000008000),
        (CODEX_SID, "t1", "i5", 5, 1700000009000,
         json.dumps({"savedPath": "/tmp/fake.png"}),
         "imageGeneration", 5, 1700000009000, 1700000009000),
        (CODEX_SID, "t1", "i6", 6, 1700000010000,
         json.dumps({}),
         "contextCompaction", 6, 1700000010000, 1700000010000),
        # 归档对话和子代理里放关键词，验证全文搜索会忽略它们
        (CODEX_ARCH_SID, "t1", "i1", 1, 1700000001000,
         json.dumps({"content": [{"type": "text", "text": "ARCHIVED_ONLY_TOKEN"}]}, ensure_ascii=False),
         "userMessage", 1, 1700000001000, 1700000001000),
        (CODEX_SUB_SID, "t1", "i1", 1, 1700000001000,
         json.dumps({"content": [{"type": "text", "text": "SUBAGENT_ONLY_TOKEN"}]}, ensure_ascii=False),
         "userMessage", 1, 1700000001000, 1700000001000),
    ]
    h.executemany("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?,?,?)", items)
    h.commit()
    h.close()


def init_fake_agy(root, cwd):
    """建最小假 agy 索引库和对话记录。"""
    (root / "conversations").mkdir(parents=True, exist_ok=True)
    (root / "conversations" / f"{AGY_SID}.db").write_bytes(b"")
    (root / "conversations" / f"{AGY_CHILD_SID}.db").write_bytes(b"")
    (root / "history.jsonl").write_text(json.dumps({"conversationId": AGY_SID}) + "\n", encoding="utf-8")

    db_path = root / "conversation_summaries.db"
    if db_path.exists():
        db_path.unlink()
    c = sqlite3.connect(db_path)
    c.execute("""CREATE TABLE conversation_summaries (
        conversation_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
        preview TEXT NOT NULL DEFAULT '', step_count INTEGER NOT NULL DEFAULT 0,
        last_modified_time DATETIME NOT NULL, workspace_uris TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT '', has_waiting_steps NUMERIC NOT NULL DEFAULT 0,
        parent_conversation_id TEXT NOT NULL DEFAULT '',
        spawner_conversation_id TEXT NOT NULL DEFAULT '')""")
    uri = json.dumps([f"file://{cwd}"])
    c.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)",
              (AGY_SID, "agy 示例对话", "首句预览", 3, "2026-12-26 10:00:00+00:00", uri, "", 0, "", ""))
    c.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)",
              (AGY_CHILD_SID, "子对话", "子预览", 1, "2026-12-26 10:00:00+00:00", uri, "", 0, AGY_SID, ""))
    c.commit()
    c.close()

    write_jsonl(agy.transcript(AGY_SID), [
        {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-26T10:00:00Z",
         "content": '<USER_REQUEST>\n你好 agy，检查 MixedCase 和 "quoted\\path"\n</USER_REQUEST>'},
        {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T10:00:10Z",
         "content": "我先读一下文件",
         "tool_calls": [{"name": "read_file", "args": {"AbsolutePath": cwd + "/a.py"}}]},
        {"step_index": 2, "type": "TOOL_RESULT", "created_at": "2026-12-26T10:00:12Z",
         "content": "AGY_TOOL_RESULT_SECRET"},
        {"step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T10:00:25Z",
         "content": "这是 agy 的回复，包含 AlphaWord 和 BetaWord。\n```bash\necho ok\n```"},
        {"step_index": 4, "type": "CHECKPOINT", "created_at": "2026-12-26T10:00:30Z"},
    ])
    write_jsonl(agy.transcript(AGY_CHILD_SID), [
        {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-26T10:00:00Z",
         "content": "<USER_REQUEST>\nAGY_CHILD_ONLY_TOKEN\n</USER_REQUEST>"},
    ])


def init_fake_claude(projects, cwd):
    """建最小假 Claude jsonl（含工具结果、系统注入、子任务、steps 无后续 text、代码块等）。"""
    folder = projects / re.sub(r"[^a-zA-Z0-9]", "-", cwd)
    p = folder / f"{CLAUDE_SID}.jsonl"
    write_jsonl(p, [
        {"type": "ai-title", "aiTitle": "Claude 原始标题"},
        {"type": "user", "uuid": "u1", "timestamp": "2026-12-26T08:00:00Z", "cwd": cwd, "entrypoint": "cli",
         "message": {"role": "user", "content": [
             {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": ""}},
             {"type": "text", "text": '<system-reminder>SYSTEM_INJECT_SECRET</system-reminder>你好，请查 MixedCase 和 "quoted\\path"'}
         ]}},
        # 紧跟一个带 tool_result 的 user 行，不能被全文搜到
        {"type": "user", "uuid": "u2", "timestamp": "2026-12-26T08:00:05Z", "cwd": cwd,
         "message": {"role": "user", "content": [
             {"type": "tool_result", "tool_use_id": "t1", "content": "TOOL_RESULT_SECRET AlphaWord BetaWord"}
         ]}},
        # 子任务 isSidechain: true，不能被全文搜到
        {"type": "user", "uuid": "u3", "isSidechain": True, "timestamp": "2026-12-26T08:00:06Z", "cwd": cwd,
         "message": {"role": "user", "content": "SIDECHAIN_SECRET AlphaWord BetaWord"}},
        # isMeta 系统注入，不能被全文搜到
        {"type": "user", "uuid": "u4", "isMeta": True, "timestamp": "2026-12-26T08:00:07Z", "cwd": cwd,
         "message": {"role": "user", "content": "META_SECRET"}},
        # 过程文字 + 工具调用，后面有正式回复 text（导出时过程文字不应重复出现）
        {"type": "assistant", "uuid": "a1", "timestamp": "2026-12-26T08:00:10Z", "cwd": cwd,
         "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
             {"type": "text", "text": "过程说明一：准备调用工具"},
             {"type": "tool_use", "name": "Read", "input": {"file_path": cwd + "/a.py"}}
         ]}},
        {"type": "assistant", "uuid": "a2", "timestamp": "2026-12-26T08:00:20Z", "cwd": cwd,
         "message": {"role": "assistant", "stop_reason": "end_turn", "content": [
             {"type": "text", "text": "正式回复：\n包含 AlphaWord 和 BetaWord\n```python\ndef hi():\n    return 'ok'\n```"}
         ]}},
        # 第二轮：steps 后面没有 text 块（导出时应附上最后一条过程文字）
        {"type": "user", "uuid": "u5", "timestamp": "2026-12-26T08:01:00Z", "cwd": cwd,
         "message": {"role": "user", "content": "再帮我看一下 OnlyFirstWord"}},
        {"type": "assistant", "uuid": "a3", "timestamp": "2026-12-26T08:01:15Z", "cwd": cwd,
         "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
             {"type": "text", "text": "过程收尾文字：OnlySecondWord"},
             {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}
         ]}},
        {"type": "user", "uuid": "u6", "isCompactSummary": True, "timestamp": "2026-12-26T08:02:00Z", "cwd": cwd,
         "message": {"role": "user", "content": "COMPACT_SECRET"}},
    ])

    # 脚本对话（entrypoint = sdk-cli）
    p_auto = folder / f"{CLAUDE_AUTO_SID}.jsonl"
    write_jsonl(p_auto, [
        {"type": "ai-title", "aiTitle": "脚本对话原标题"},
        {"type": "user", "uuid": "au1", "timestamp": "2026-12-26T09:00:00Z", "cwd": cwd, "entrypoint": "sdk-cli",
         "message": {"role": "user", "content": "自动脚本任务内容"}},
        {"type": "assistant", "uuid": "aa1", "timestamp": "2026-12-26T09:00:05Z", "cwd": cwd,
         "message": {"role": "assistant", "content": [{"type": "text", "text": "脚本完成"}]}},
    ])

    # 专门放进废纸篓的对话
    box = server.TRASH / CLAUDE_TRASH_SID
    box.mkdir(parents=True, exist_ok=True)
    orig_path = folder / f"{CLAUDE_TRASH_SID}.jsonl"
    trash_jsonl = box / f"{CLAUDE_TRASH_SID}.jsonl"
    write_jsonl(trash_jsonl, [
        {"type": "user", "uuid": "tu1", "timestamp": "2026-12-26T07:00:00Z", "cwd": cwd,
         "message": {"role": "user", "content": "废纸篓里的问题"}},
        {"type": "assistant", "uuid": "ta1", "timestamp": "2026-12-26T07:00:10Z", "cwd": cwd,
         "message": {"role": "assistant", "content": [{"type": "text", "text": "废纸篓里的回答"}]}},
    ])
    summary = server.blank()
    summary.update(title="废纸篓原标题", first="废纸篓里的问题", prompt="废纸篓里的问题",
                   reply="废纸篓里的回答", ts="2026-12-26T07:00:10Z", start="2026-12-26T07:00:00Z",
                   cwds=[cwd], turns=1)
    (box / "info.json").write_text(json.dumps({"path": str(orig_path), "deleted": 1700000200, "summary": summary}, ensure_ascii=False), encoding="utf-8")


class TestCCDeskFeatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cwd = str(FAKE_HOME / "proj")
        Path(cls.cwd).mkdir(parents=True, exist_ok=True)
        init_fake_claude(server.PROJECTS, cls.cwd)
        init_fake_agy(agy.ROOT, cls.cwd)
        init_fake_codex(codex.ROOT, cls.cwd)

        # 启动进程内测试 HTTP 服务（随机端口，绝不碰 47821/47999）
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        server.HOSTS = {f"127.0.0.1:{cls.port}", f"localhost:{cls.port}"}
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(FAKE_HOME, ignore_errors=True)

    def setUp(self):
        # 每次测试前清掉 marks.json 和内存状态，避免用例互相影响
        if server.MARKS.exists():
            server.MARKS.unlink()
        with server.chat_lock:
            server.chats.clear()
        codex._rows.clear()

    def request(self, method, path, body=None, token=server.TOKEN):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        headers = {}
        if token is not None:
            headers["X-Token"] = token
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "replace")
        conn.close()
        try:
            data = json.loads(raw)
        except ValueError:
            data = raw
        return resp.status, data

    # ---------- 鉴权：无令牌 / 错令牌返回 403 ----------

    def test_auth_403_without_token(self):
        for method, path, body in (
            ("GET", f"/api/export?id={CLAUDE_SID}", None),
            ("GET", "/api/search?q=AlphaWord", None),
            ("GET", "/api/list", None),
            ("POST", "/api/rename", {"id": CLAUDE_SID, "name": "黑客改名"}),
            ("POST", "/api/mark", {"id": CLAUDE_SID, "key": "pin", "on": True}),
        ):
            code, _ = self.request(method, path, body=body, token=None)
            self.assertEqual(code, 403, f"无令牌 {method} {path} 应返回 403")
            code2, _ = self.request(method, path, body=body, token="wrong-token")
            self.assertEqual(code2, 403, f"错令牌 {method} {path} 应返回 403")

    # ---------- 功能 2：三种来源导出 Markdown + 废纸篓导出 ----------

    def test_export_claude_codex_agy_and_trash(self):
        # Claude
        code, d = self.request("GET", f"/api/export?id={CLAUDE_SID}")
        self.assertEqual(code, 200)
        self.assertTrue(d["name"].endswith(".md"))
        text = d["text"]
        self.assertIn("# Claude 原始标题", text)
        self.assertIn("- 来源：Claude", text)
        self.assertIn("## 我", text)
        self.assertIn("## Claude", text)
        self.assertIn("[图片]", text)
        self.assertIn("（执行了 1 步操作，用时", text)
        # 第一轮 steps 后有正式 text，过程说明一不应重复出现
        self.assertNotIn("过程说明一", text)
        # 第二轮 steps 后没有 text，应附上最后一条过程文字
        self.assertIn("过程收尾文字：OnlySecondWord", text)
        # 代码块原样保留
        self.assertIn("```python\ndef hi():\n    return 'ok'\n```", text)
        # 压缩提示 note
        self.assertIn("> 前面的内容已压缩，对话从这里继续", text)

        # Codex
        code, d = self.request("GET", f"/api/export?id={CODEX_SID}")
        self.assertEqual(code, 200)
        text = d["text"]
        self.assertIn("# Codex 示例对话", text)
        self.assertIn("- 来源：Codex", text)
        self.assertIn("## 我", text)
        self.assertIn("## Codex", text)
        self.assertIn("```py\nprint(1)\n```", text)
        self.assertIn("[图片]", text)
        self.assertIn("> 前面的内容已压缩，对话从这里继续", text)
        self.assertNotIn("正在检查目录内容", text)

        # agy
        code, d = self.request("GET", f"/api/export?id={AGY_SID}")
        self.assertEqual(code, 200)
        text = d["text"]
        self.assertIn("# agy 示例对话", text)
        self.assertIn("- 来源：agy", text)
        self.assertIn("## 我", text)
        self.assertIn("## agy", text)
        self.assertIn("```bash\necho ok\n```", text)
        self.assertIn("> 前面的内容已压缩，对话从这里继续", text)

        # 废纸篓里的对话也能导出
        code, d = self.request("GET", f"/api/export?id={CLAUDE_TRASH_SID}")
        self.assertEqual(code, 200)
        self.assertIn("废纸篓里的问题", d["text"])
        self.assertIn("废纸篓里的回答", d["text"])

        # 非法编号返回 400
        code, _ = self.request("GET", "/api/export?id=bad-id")
        self.assertEqual(code, 400)

    def test_share_safe_name(self):
        self.assertEqual(share.safe_name("a/b:c*d?e\n\t", "12345678"), "a_b_c_d_e.md")
        self.assertEqual(share.safe_name("   ...  ", "abcdef12-3456"), "abcdef12.md")

    # ---------- 功能 3：网页里改标题 ----------

    def test_rename_lifecycle_and_edge_cases(self):
        orig_file = next(server.PROJECTS.glob(f"*/{CLAUDE_SID}.jsonl"))
        orig_bytes = orig_file.read_bytes()

        # 先置顶并收藏，再改名，不能丢 pin/star
        self.assertEqual(self.request("POST", "/api/mark", {"id": CLAUDE_SID, "key": "pin", "on": True})[0], 200)
        self.assertEqual(self.request("POST", "/api/mark", {"id": CLAUDE_SID, "key": "star", "on": True})[0], 200)
        code, res = self.request("POST", "/api/rename", {"id": CLAUDE_SID, "name": "自定义\n\r\t\x00新标题"})
        self.assertEqual(code, 200)
        m = server.marks()[CLAUDE_SID]
        self.assertEqual(m["name"], "自定义新标题")
        self.assertIn("pin", m)
        self.assertIn("star", m)

        # 改置顶/收藏不能丢 name
        self.assertEqual(self.request("POST", "/api/mark", {"id": CLAUDE_SID, "key": "pin", "on": False})[0], 200)
        self.assertEqual(server.marks()[CLAUDE_SID]["name"], "自定义新标题")

        # 能在 search() 中搜到新标题，且行数据含 named: True
        with mock.patch.object(server, "live_all", return_value=({}, {}, {})):
            data = server.listing("自定义新标题")
        hit = [r for r in data["rows"] if r["id"] == CLAUDE_SID]
        self.assertEqual(len(hit), 1)
        self.assertEqual(hit[0]["title"], "自定义新标题")
        self.assertTrue(hit[0]["named"])

        # 最长 100 字截断
        long_name = "字" * 150
        self.assertEqual(self.request("POST", "/api/rename", {"id": CLAUDE_SID, "name": long_name})[0], 200)
        self.assertEqual(len(server.marks()[CLAUDE_SID]["name"]), 100)

        # 导出也用新标题
        code, exp = self.request("GET", f"/api/export?id={CLAUDE_SID}")
        self.assertEqual(code, 200)
        self.assertTrue(exp["text"].startswith("# " + "字" * 100))

        # 空字符串恢复原标题，保留 star
        self.assertEqual(self.request("POST", "/api/rename", {"id": CLAUDE_SID, "name": ""})[0], 200)
        self.assertNotIn("name", server.marks()[CLAUDE_SID])
        self.assertIn("star", server.marks()[CLAUDE_SID])

        # 取消 star 后 marks.json 中该对话条目被彻底清掉
        self.assertEqual(self.request("POST", "/api/mark", {"id": CLAUDE_SID, "key": "star", "on": False})[0], 200)
        self.assertNotIn(CLAUDE_SID, server.marks())

        # 脚本对话改名后在 auto=False 时也可见
        self.assertEqual(self.request("POST", "/api/rename", {"id": CLAUDE_AUTO_SID, "name": "重要脚本"})[0], 200)
        with mock.patch.object(server, "live_all", return_value=({}, {}, {})):
            data = server.listing("", auto=False)
        auto_hit = [r for r in data["rows"] if r["id"] == CLAUDE_AUTO_SID]
        self.assertEqual(len(auto_hit), 1)
        self.assertTrue(auto_hit[0]["named"])

        # 废纸篓里的对话也能显示并搜到新标题
        self.assertEqual(self.request("POST", "/api/rename", {"id": CLAUDE_TRASH_SID, "name": "废纸篓新标题"})[0], 200)
        with mock.patch.object(server, "live_all", return_value=({}, {}, {})):
            data = server.listing("废纸篓新标题")
        tr_hit = [r for r in data["trash"] if r["id"] == CLAUDE_TRASH_SID]
        self.assertEqual(len(tr_hit), 1)
        self.assertEqual(tr_hit[0]["title"], "废纸篓新标题")
        self.assertTrue(tr_hit[0]["named"])

        # save_mark(sid, None, False)（彻底删除调用）会一起清掉 name
        server.save_mark(CLAUDE_TRASH_SID, None, False)
        self.assertNotIn(CLAUDE_TRASH_SID, server.marks())

        # 坏编号和非法参数返回 400
        for bad in ({"id": "not-uuid", "name": "ok"}, {"id": "../x", "name": "ok"}, {"id": CLAUDE_SID, "name": 123}):
            code, _ = self.request("POST", "/api/rename", bad)
            self.assertEqual(code, 400)

        # 不改动原始数据文件
        self.assertEqual(orig_file.read_bytes(), orig_bytes)

    # ---------- 功能 4：搜全文 ----------

    def test_fulltext_search_rules(self):
        # 空查询返回空
        code, d = self.request("GET", "/api/search?q=+++")
        self.assertEqual(code, 200)
        self.assertEqual(d, {"hits": {}, "partial": []})

        # 多词 + 大小写无关 + 三种来源同时命中
        code, d = self.request("GET", "/api/search?q=alphaword+BETAWORLD".replace("BETAWORLD", "BETAWOrd"))
        self.assertEqual(code, 200)
        self.assertEqual(d["partial"], [])
        self.assertIn(CLAUDE_SID, d["hits"])
        self.assertIn(CODEX_SID, d["hits"])
        self.assertIn(AGY_SID, d["hits"])
        # 摘录保留原文大小写且不含换行
        for sid in (CLAUDE_SID, CODEX_SID, AGY_SID):
            txt = d["hits"][sid]["text"]
            self.assertIn("AlphaWord", txt)
            self.assertNotIn("\n", txt)
            self.assertEqual(d["hits"][sid]["n"], 1)

        # 引号和反斜杠（JSON 转义）+ 大小写
        code, d = self.request("GET", '/api/search?q=mixedcase+%22quoted%5Cpath%22')
        self.assertEqual(code, 200)
        self.assertIn(CLAUDE_SID, d["hits"])
        self.assertIn(CODEX_SID, d["hits"])
        self.assertIn(AGY_SID, d["hits"])
        self.assertIn('MixedCase', d["hits"][CLAUDE_SID]["text"])

        # SQLite LIKE 通配符 % 和 _ 精确转义
        code, d = self.request("GET", "/api/search?q=100%25_test")
        self.assertEqual(code, 200)
        self.assertEqual(list(d["hits"].keys()), [CODEX_SID])

        # 分散在不同消息里的两个词不能命中
        code, d = self.request("GET", "/api/search?q=OnlyFirstWord+OnlySecondWord")
        self.assertEqual(code, 200)
        self.assertNotIn(CLAUDE_SID, d["hits"])

        # 忽略工具结果、系统注入、子任务、isMeta、isCompactSummary、归档/子代理 Codex、子对话 agy
        for secret in (
            "TOOL_RESULT_SECRET", "SYSTEM_INJECT_SECRET", "SIDECHAIN_SECRET",
            "META_SECRET", "COMPACT_SECRET", "SECRET_CMD_OUTPUT",
            "ARCHIVED_ONLY_TOKEN", "SUBAGENT_ONLY_TOKEN",
            "AGY_TOOL_RESULT_SECRET", "AGY_CHILD_ONLY_TOKEN",
        ):
            code, d = self.request("GET", f"/api/search?q={secret}")
            self.assertEqual(code, 200)
            self.assertEqual(d["hits"], {}, f"不应命中 {secret}")

    def test_fulltext_partial_failure(self):
        # 模拟 Codex 读失败，Claude 和 agy 照常返回
        with mock.patch.object(codex, "query", side_effect=sqlite3.OperationalError("database is locked")):
            d = fulltext.search("AlphaWord")
        self.assertIn("codex", d["partial"])
        self.assertIn(CLAUDE_SID, d["hits"])
        self.assertIn(AGY_SID, d["hits"])
        self.assertNotIn(CODEX_SID, d["hits"])

        # 模拟 Claude 某个文件读失败，Codex 和 agy 照常返回
        bad_dir = server.PROJECTS / "bad_proj"
        bad_dir.mkdir(parents=True, exist_ok=True)
        bad_file = bad_dir / "99999999-9999-9999-9999-999999999999.jsonl"
        bad_file.mkdir(exist_ok=True)  # 目录冒充文件，open() 报 IsADirectoryError(OSError)
        try:
            d = fulltext.search("AlphaWord", claude_files=[("99999999-9999-9999-9999-999999999999", str(bad_file))])
            self.assertIn("claude", d["partial"])
            self.assertIn(CODEX_SID, d["hits"])
            self.assertIn(AGY_SID, d["hits"])
        finally:
            bad_file.rmdir()
            bad_dir.rmdir()

        # 模拟 agy 索引库损坏，Claude 和 Codex 照常返回
        orig_agy_db = (agy.ROOT / "conversation_summaries.db").read_bytes()
        try:
            (agy.ROOT / "conversation_summaries.db").write_bytes(b"not a sqlite database")
            d = fulltext.search("AlphaWord")
            self.assertIn("agy", d["partial"])
            self.assertIn(CLAUDE_SID, d["hits"])
            self.assertIn(CODEX_SID, d["hits"])
        finally:
            (agy.ROOT / "conversation_summaries.db").write_bytes(orig_agy_db)

    def test_fulltext_cancel_generation(self):
        # 模拟搜索进行中被新搜索打断：旧搜索返回空且不再继续
        def slow_codex(*a, **kw):
            fulltext.cancel()
            return []

        with mock.patch.object(codex, "query", side_effect=slow_codex):
            d = fulltext.search("AlphaWord")
        self.assertEqual(d, {"hits": {}, "partial": [], "cancelled": True})

    # ---------- 功能 5：inode 变化重读与旧缓存兼容 ----------

    def test_inode_change_and_legacy_cache_compat(self):
        # 1. Claude scan()：旧缓存缺少 ino 时补上且不重扫
        folder = server.PROJECTS / re.sub(r"[^a-zA-Z0-9]", "-", self.cwd)
        p = folder / f"{CLAUDE_INO_SID}.jsonl"
        write_jsonl(p, [
            {"type": "ai-title", "aiTitle": "旧文件标题"},
            {"type": "user", "uuid": "iu1", "timestamp": "2026-12-26T11:00:00Z", "cwd": self.cwd,
             "message": {"role": "user", "content": "旧内容第一句"}},
            {"type": "assistant", "uuid": "ia1", "timestamp": "2026-12-26T11:00:05Z", "cwd": self.cwd,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "旧回复"}]}},
        ])
        st1 = p.stat()
        legacy = server.blank()
        legacy.update(offset=st1.st_size, title="旧缓存标记标题", first="旧缓存哨兵", ts="2026-12-26T11:00:05Z", turns=1)
        self.assertNotIn("ino", legacy)
        with server.lock:
            server.cache[str(p)] = legacy
            server.scan()
            after_legacy = dict(server.cache[str(p)])
        # 补上了 ino，但没有触发全量重扫（哨兵标题保持不变）
        self.assertEqual(after_legacy["ino"], st1.st_ino)
        self.assertEqual(after_legacy["title"], "旧缓存标记标题")

        # 先读一次 chat() 把 Chat 对象放进 chats 缓存
        res1 = server.chat(CLAUDE_INO_SID, "", 0)
        epoch1 = res1["epoch"]
        self.assertTrue(any(b.get("text") == "旧内容第一句" for b in res1["blocks"]))

        # 用更大文件原子替换（新 inode，且 size > 旧 offset）
        tmp_new = p.with_suffix(".new")
        write_jsonl(tmp_new, [
            {"type": "ai-title", "aiTitle": "替换后的新标题"},
            {"type": "user", "uuid": "iu2", "timestamp": "2026-12-26T12:00:00Z", "cwd": self.cwd,
             "message": {"role": "user", "content": "替换后的更长新内容，保证文件体积严格大于旧文件" + "x" * 2000}},
            {"type": "assistant", "uuid": "ia2", "timestamp": "2026-12-26T12:00:05Z", "cwd": self.cwd,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "替换后的新回复"}]}},
        ])
        tmp_new.replace(p)
        st2 = p.stat()
        self.assertNotEqual(st1.st_ino, st2.st_ino)
        self.assertGreater(st2.st_size, st1.st_size)

        # scan() 检测到 inode 变化，从头重读
        with server.lock:
            server.scan()
            after_replace = dict(server.cache[str(p)])
        self.assertEqual(after_replace["ino"], st2.st_ino)
        self.assertEqual(after_replace["title"], "替换后的新标题")
        self.assertIn("替换后的更长新内容", after_replace["first"])

        # chat() 检测到 inode 变化，换新 epoch 并从头重读
        res2 = server.chat(CLAUDE_INO_SID, epoch1, res1["rev"])
        self.assertNotEqual(res2["epoch"], epoch1)
        self.assertTrue(any("替换后的更长新内容" in (b.get("text") or "") for b in res2["blocks"]))
        self.assertFalse(any(b.get("text") == "旧内容第一句" for b in res2["blocks"]))

        # 2. scan_agy()：旧缓存兼容 + inode 变化重读
        tp = agy.transcript(AGY_SID)
        orig_agy = tp.read_bytes()
        try:
            ast1 = tp.stat()
            agy_legacy = server.blank()
            agy_legacy.update(offset=ast1.st_size, first="agy旧缓存哨兵", ts="2026-12-26T10:00:30Z", turns=1)
            with server.lock:
                server.agy_cache[AGY_SID] = agy_legacy
                server.scan_agy()
                self.assertEqual(server.agy_cache[AGY_SID]["ino"], ast1.st_ino)
                self.assertEqual(server.agy_cache[AGY_SID]["first"], "agy旧缓存哨兵")

            # 原子替换 agy transcript 为更大文件
            tmp_agy = tp.with_suffix(".new")
            write_jsonl(tmp_agy, [
                {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-26T13:00:00Z",
                 "content": "<USER_REQUEST>\nagy 替换后新内容" + "y" * 5000 + "\n</USER_REQUEST>"},
                {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T13:00:10Z",
                 "content": "agy 替换后新回复"},
            ])
            tmp_agy.replace(tp)
            ast2 = tp.stat()
            self.assertNotEqual(ast1.st_ino, ast2.st_ino)
            self.assertGreater(ast2.st_size, ast1.st_size)

            with server.lock:
                server.scan_agy()
                self.assertEqual(server.agy_cache[AGY_SID]["ino"], ast2.st_ino)
                self.assertIn("agy 替换后新内容", server.agy_cache[AGY_SID]["first"])
        finally:
            tp.write_bytes(orig_agy)
            p.unlink(missing_ok=True)
            with server.lock:
                server.cache.pop(str(p), None)

    # ---------- 侧聊 ----------

    def test_side_chat_lifecycle(self):
        side.FILE.unlink(missing_ok=True)
        parent = CLAUDE_SID
        # 哪家的对话都能开；没令牌不行；同一个对话不会留下两个空侧聊
        for other in (AGY_SID, CODEX_SID):
            code, d = self.request("POST", "/api/side", {"id": other})
            self.assertEqual((code, side.of(d["id"])["parent"]), (200, other))
            self.assertEqual(self.request("GET", f"/api/chat?id={d['id']}&epoch=&since=0")[1]["side"]["kind"], server.kind_of(other))
            side.drop(d["id"])
        for bad in ("x", None, "99999999-9999-9999-9999-999999999999"):
            self.assertEqual(self.request("POST", "/api/side", {"id": bad})[0], 400)
        self.assertEqual(self.request("POST", "/api/side", {"id": parent}, token=None)[0], 403)
        sid = self.request("POST", "/api/side", {"id": parent})[1]["id"]
        self.assertEqual(self.request("POST", "/api/side", {"id": parent})[1]["id"], sid)
        self.assertEqual(self.request("POST", "/api/side", {"id": sid})[0], 400)

        # 还没说话：能打开、是空的，也不出现在列表里
        d = self.request("GET", f"/api/chat?id={sid}&epoch=&since=0")[1]
        self.assertEqual((d["blocks"], d["side"]["parent"]), ([], parent))
        self.assertEqual(server.listing("")["sides"], [])

        # 第一句：从主对话分出来；主对话的文件一个字节都不动
        src = Path(server.path_of(parent))
        before = src.read_bytes()
        with mock.patch.object(server, "web_begin") as go:
            server.say(sid, "旁边\n问一句", False)
        args = go.call_args[0][2]
        i = args.index("--resume")
        self.assertEqual(args[i:i + 5], ["--resume", parent, "--fork-session", "--session-id", sid])
        hooks = json.loads(args[args.index("--settings") + 1])["hooks"]
        self.assertEqual((hooks["PreToolUse"][0]["matcher"], hooks["SessionStart"][0]["matcher"]), ("Edit|Write|NotebookEdit", "fork"))
        r = subprocess.run(["sh", "-c", hooks["PreToolUse"][0]["hooks"][0]["command"]], capture_output=True, text=True)
        self.assertEqual((r.returncode, "侧聊" in r.stderr), (2, True))
        r = subprocess.run(["sh", "-c", hooks["SessionStart"][0]["hooks"][0]["command"]], capture_output=True, text=True)
        self.assertEqual((r.returncode, "侧聊" in r.stdout), (0, True))
        self.assertEqual(src.read_bytes(), before)

        # Claude 写出分支文件（带着主对话的历史）之后
        at = side.of(sid)["at"]
        f = src.with_name(sid + ".jsonl")
        f.write_bytes(before)
        with open(f, "a", encoding="utf-8") as h:
            h.write(json.dumps({"type": "user", "timestamp": "2999-01-01T00:00:00.000Z", "cwd": self.cwd,
                                "message": {"role": "user", "content": "旁边 问一句"}}, ensure_ascii=False) + "\n")
        data = server.listing("")
        row = next(r for r in data["rows"] if r["id"] == sid)
        self.assertEqual((row["side"], row["title"]), (parent, "侧聊：旁边 问一句"))
        self.assertEqual(next(r for r in data["rows"] if r["id"] == parent)["side"], "")
        self.assertEqual(data["sides"], [{"id": sid, "parent": parent, "title": "旁边 问一句", "at": at, "kind": "claude"}])
        fulltext.cancel()
        self.assertNotIn(sid, server.fulltext_search("旁边 问一句")["hits"])

        # 再说一句：接着侧聊自己，不再分一次，仍然不能改文件
        with mock.patch.object(server, "web_begin") as go:
            server.say(sid, "再问", False)
        args = go.call_args[0][2]
        self.assertIn("--settings", args)
        self.assertNotIn("--fork-session", args)
        self.assertEqual(args[args.index("--resume") + 1], sid)
        self.assertEqual(side.of(sid)["at"], at)

        # 换了编号的也算侧聊
        side.moved(sid, "99999999-9999-9999-9999-999999999998")
        self.assertEqual(side.of("99999999-9999-9999-9999-999999999998")["parent"], parent)

        # 删除：进废纸篓能恢复；在废纸篓里时不会被误当成没开始而重新分一个
        self.assertEqual(self.request("POST", "/api/side-drop", {"id": parent})[0], 400)
        self.assertEqual(self.request("POST", "/api/side-drop", {"id": sid})[0], 200)
        self.assertFalse(f.exists())
        self.assertEqual(server.listing("")["sides"], [])
        with self.assertRaises(server.Fail):
            server.say(sid, "x", False)
        server.restore(sid)
        self.assertEqual([x["id"] for x in server.listing("")["sides"]], [sid])

        # 主对话删掉后，侧聊当普通对话列出来，不会跟着消失
        server.delete(parent)
        data = server.listing("")
        self.assertEqual((next(r for r in data["rows"] if r["id"] == sid)["side"], data["sides"]), ("", []))
        server.restore(parent)
        self.assertEqual(src.read_bytes(), before)

        # 彻底删除后不留记录；空侧聊直接去掉
        server.delete(sid)
        with mock.patch.object(server.subprocess, "run", side_effect=lambda a, **k: (shutil.rmtree(a[-1]), mock.Mock(returncode=0))[1]):
            server.purge([sid])
        self.assertIsNone(side.of(sid))
        empty = side.new(parent)
        self.assertEqual(server.side_drop(empty), "已删除")
        self.assertIsNone(side.of(empty))

        # 记录坏了不影响看对话，也不会被直接覆盖掉
        side.FILE.write_text("{坏的")
        self.assertEqual(server.listing("")["sides"], [])
        side.new(parent)
        self.assertEqual(side.FILE.with_suffix(".broken").read_text(), "{坏的")

    # ---------- 本地路径校验 /api/paths 与安全打开 do=view ----------

    def test_paths_api_and_auth(self):
        # 没令牌和错令牌返回 403
        for tok in (None, "wrong-token"):
            code, _ = self.request("POST", "/api/paths", {"cwd": self.cwd, "paths": []}, token=tok)
            self.assertEqual(code, 403)
            code2, _ = self.request("POST", "/api/disk", {"do": "view", "path": self.cwd}, token=tok)
            self.assertEqual(code2, 403)

        root = Path(self.cwd)
        (root / "hello.txt").write_text("hi", encoding="utf-8")
        (root / "src").mkdir(exist_ok=True)
        (root / "src" / "app.ts").write_text("export {}", encoding="utf-8")
        cn_dir = root / "我的 文档"
        cn_dir.mkdir(exist_ok=True)
        cn_file = cn_dir / "测试 报告.md"
        cn_file.write_text("# 标题", encoding="utf-8")
        sub_dir = root / "sub_dir"
        sub_dir.mkdir(exist_ok=True)
        home_note = FAKE_HOME / "home_note.txt"
        home_note.write_text("home", encoding="utf-8")

        broken_link = root / "broken.txt"
        broken_link.unlink(missing_ok=True)
        broken_link.symlink_to(root / "does_not_exist.txt")

        sh_file = root / "run.sh"
        sh_file.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
        os.chmod(sh_file, 0o644)
        exec_bin = root / "mybin"
        exec_bin.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(exec_bin, 0o755)
        plain_no_ext = root / "Makefile"
        plain_no_ext.write_text("all:\n", encoding="utf-8")
        os.chmod(plain_no_ext, 0o644)
        app_bundle = root / "Demo.app"
        app_bundle.mkdir(exist_ok=True)

        link_to_sh = root / "notes.txt"
        link_to_sh.unlink(missing_ok=True)
        link_to_sh.symlink_to(sh_file)
        link_to_txt = root / "fake.sh"
        link_to_txt.unlink(missing_ok=True)
        link_to_txt.symlink_to(root / "hello.txt")

        no_perm = root / "no_perm_dir"
        no_perm.mkdir(exist_ok=True)
        (no_perm / "secret.txt").write_text("secret", encoding="utf-8")
        os.chmod(no_perm, 0o000)

        try:
            file_url_cn = "file://" + quote(str(cn_file))
            file_url_line = "file://localhost" + quote(str(root / "hello.txt")) + "#L12"
            req_paths = [
                str(root / "hello.txt"),            # 0 绝对
                "~/home_note.txt",                  # 1 ~
                file_url_cn,                        # 2 file:// 编码（含空格和中文）
                file_url_line,                      # 3 file://localhost + #L12
                "src/app.ts",                       # 4 相对
                "a/src/app.ts",                     # 5 a/ 前缀
                "b/hello.txt:12:5",                 # 6 b/ 前缀 + 行列号
                "hello.txt:12",                     # 7 :12
                "hello.txt#L12",                    # 8 #L12
                "nope.txt",                         # 9 不存在
                "sub_dir",                          # 10 文件夹
                "我的 文档/测试 报告.md",             # 11 含空格和中文
                str(no_perm / "secret.txt"),        # 12 没权限
                "broken.txt",                       # 13 断链
                "run.sh",                           # 14 可运行扩展名
                "mybin",                            # 15 无扩展名可执行
                "Makefile",                         # 16 无扩展名不可执行
                "Demo.app",                         # 17 .app 目录包
                "notes.txt",                        # 18 符号链接指向 .sh
                "fake.sh",                          # 19 符号链接指向 .txt
                123,                                # 20 坏元素类型
                None,                               # 21 None
                {},                                 # 22 dict
                "",                                 # 23 空串
                "a" * 1025,                         # 24 超长单条
                "a\x00b",                           # 25 空字节
                "https://example.com/a.py",         # 26 网址
                "file://evil.com/etc/hosts",        # 27 远程 file://
            ]
            # cwd 用 ~ 缩写形式（与前端 current().cwd 一致）
            code, res = self.request("POST", "/api/paths", {"cwd": "~/proj", "paths": req_paths})
            self.assertEqual(code, 200)
            self.assertIsInstance(res, list)
            self.assertEqual(len(res), len(req_paths))

            self.assertEqual(res[0], {"path": str(root / "hello.txt"), "dir": False, "run": False})
            self.assertEqual(res[1], {"path": str(home_note), "dir": False, "run": False})
            self.assertEqual(res[2], {"path": str(cn_file), "dir": False, "run": False})
            self.assertEqual(res[3], {"path": str(root / "hello.txt"), "dir": False, "run": False})
            self.assertEqual(res[4], {"path": str(root / "src" / "app.ts"), "dir": False, "run": False})
            self.assertEqual(res[5], {"path": str(root / "src" / "app.ts"), "dir": False, "run": False})
            self.assertEqual(res[6], {"path": str(root / "hello.txt"), "dir": False, "run": False})
            self.assertEqual(res[7], {"path": str(root / "hello.txt"), "dir": False, "run": False})
            self.assertEqual(res[8], {"path": str(root / "hello.txt"), "dir": False, "run": False})
            self.assertIsNone(res[9])
            self.assertEqual(res[10], {"path": str(sub_dir), "dir": True, "run": False})
            self.assertEqual(res[11], {"path": str(cn_file), "dir": False, "run": False})
            self.assertIsNone(res[12])
            self.assertIsNone(res[13])
            self.assertEqual(res[14], {"path": str(sh_file), "dir": False, "run": True})
            self.assertEqual(res[15], {"path": str(exec_bin), "dir": False, "run": True})
            self.assertEqual(res[16], {"path": str(plain_no_ext), "dir": False, "run": False})
            self.assertEqual(res[17], {"path": str(app_bundle), "dir": False, "run": True})
            self.assertEqual(res[18], {"path": str(link_to_sh), "dir": False, "run": True})
            self.assertEqual(res[19], {"path": str(link_to_txt), "dir": False, "run": False})
            for idx in range(20, 28):
                self.assertIsNone(res[idx], f"坏输入第 {idx} 项应返回 None")

            # 超量（201 个）返回 400
            code, _ = self.request("POST", "/api/paths", {"cwd": self.cwd, "paths": ["hello.txt"] * 201})
            self.assertEqual(code, 400)

            # paths 坏类型返回 400
            for bad_paths in ("hello.txt", 123, None, {}):
                code, _ = self.request("POST", "/api/paths", {"cwd": self.cwd, "paths": bad_paths})
                self.assertEqual(code, 400)

            # cwd 坏类型不报错，绝对路径照常查，相对路径返回 None
            code, res2 = self.request("POST", "/api/paths", {"cwd": 123, "paths": ["~/home_note.txt", "hello.txt"]})
            self.assertEqual(code, 200)
            self.assertEqual(res2[0]["path"], str(home_note))
            self.assertIsNone(res2[1])
        finally:
            os.chmod(no_perm, 0o700)

    def test_disk_view_safety(self):
        root = Path(self.cwd) / "view_test"
        root.mkdir(exist_ok=True)
        safe_txt = root / "doc.txt"
        safe_txt.write_text("hello", encoding="utf-8")
        plain_no_ext = root / "README"
        plain_no_ext.write_text("readme", encoding="utf-8")
        os.chmod(plain_no_ext, 0o644)
        exec_no_ext = root / "toolbin"
        exec_no_ext.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(exec_no_ext, 0o755)
        folder = root / "adir"
        folder.mkdir(exist_ok=True)

        # 任务清单里列出的所有可运行/跳转类型
        runnable_exts = [
            ".app", ".command", ".tool", ".sh", ".zsh", ".bash", ".py", ".rb", ".pl", ".js",
            ".scpt", ".applescript", ".workflow", ".terminal", ".pkg", ".mpkg", ".dmg", ".jar",
            ".action", ".shortcut", ".webloc", ".inetloc", ".fileloc", ".url",
        ]
        created = []
        for ext in runnable_exts:
            p = root / ("sample" + ext)
            if ext in (".app", ".workflow", ".action", ".mpkg"):
                p.mkdir(exist_ok=True)
            else:
                p.write_text("x", encoding="utf-8")
            created.append(p)

        # 符号链接：安全后缀指向脚本 -> 只显示；脚本后缀指向普通文本 -> 安全打开真实文本
        sym_to_run = root / "innocent.txt"
        sym_to_run.unlink(missing_ok=True)
        sym_to_run.symlink_to(root / "sample.sh")
        sym_to_safe = root / "disguised.command"
        sym_to_safe.unlink(missing_ok=True)
        sym_to_safe.symlink_to(safe_txt)
        sym_broken = root / "dead.txt"
        sym_broken.unlink(missing_ok=True)
        sym_broken.symlink_to(root / "missing.txt")

        with mock.patch.object(disk.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="", stderr="")) as mrun:
            # 所有可运行扩展名 -> 只用 open -R 在访达中显示
            for p in created:
                mrun.reset_mock()
                code, d = self.request("POST", "/api/disk", {"do": "view", "path": str(p)})
                self.assertEqual(code, 200)
                self.assertEqual(d["message"], "这是可以运行的文件，已在访达中显示", f"{p.name} 应被拦下")
                self.assertEqual(mrun.call_args[0][0], ("/usr/bin/open", "-R", str(p)))

            # 无扩展名可执行文件 -> 只在访达中显示
            mrun.reset_mock()
            code, d = self.request("POST", "/api/disk", {"do": "view", "path": str(exec_no_ext)})
            self.assertEqual((code, d["message"]), (200, "这是可以运行的文件，已在访达中显示"))
            self.assertEqual(mrun.call_args[0][0], ("/usr/bin/open", "-R", str(exec_no_ext)))

            # 符号链接指向可运行文件 -> 只在访达中显示
            mrun.reset_mock()
            code, d = self.request("POST", "/api/disk", {"do": "view", "path": str(sym_to_run)})
            self.assertEqual((code, d["message"]), (200, "这是可以运行的文件，已在访达中显示"))
            self.assertEqual(mrun.call_args[0][0], ("/usr/bin/open", "-R", str(sym_to_run)))

            # 符号链接指向普通文本 -> 打开真实目标文件
            mrun.reset_mock()
            code, d = self.request("POST", "/api/disk", {"do": "view", "path": str(sym_to_safe)})
            self.assertEqual((code, d["message"]), (200, "已打开"))
            self.assertEqual(mrun.call_args[0][0], ("/usr/bin/open", os.path.realpath(safe_txt)))

            # 普通文件、无扩展名不可执行文件、普通文件夹 -> 正常 open
            for p in (safe_txt, plain_no_ext, folder):
                mrun.reset_mock()
                code, d = self.request("POST", "/api/disk", {"do": "view", "path": str(p)})
                self.assertEqual((code, d["message"]), (200, "已打开"))
                self.assertEqual(mrun.call_args[0][0], ("/usr/bin/open", os.path.realpath(p)))

            # 断链返回 400，不调用 open
            mrun.reset_mock()
            code, _ = self.request("POST", "/api/disk", {"do": "view", "path": str(sym_broken)})
            self.assertEqual(code, 400)
            mrun.assert_not_called()

            # open 现在同样拦截可运行文件，只在访达中显示
            mrun.reset_mock()
            code, d = self.request("POST", "/api/disk", {"do": "open", "path": str(root / "sample.sh")})
            self.assertEqual((code, d["message"]), (200, "这是可以运行的文件，已在访达中显示"))
            self.assertEqual(mrun.call_args[0][0], ("/usr/bin/open", "-R", str(root / "sample.sh")))

    def test_path_recognition_rules_with_node(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        m = re.search(r"/\* PATH_RULES_START \*/(.*?)/\* PATH_RULES_END \*/", html, re.S)
        self.assertIsNotNone(m, "index.html 缺少 PATH_RULES 区块")
        js = m.group(1) + r"""
const assert = require("assert");

// 1. Markdown 链接：绝对、~、file://、相对、尖括号带空格、行号
assert.deepStrictEqual(
  scanPaths("[配置](/etc/hosts) [笔记](~/doc.md#L12) [带空格](</Users/a/my file.txt>) [编码](file:///Users/a/a%20b.txt) [代码](a/server.py:12:5) [单文件](server.py:12)"),
  [
    {kind:"link", raw:"/etc/hosts", text:"配置"},
    {kind:"link", raw:"~/doc.md#L12", text:"笔记"},
    {kind:"link", raw:"/Users/a/my file.txt", text:"带空格"},
    {kind:"link", raw:"file:///Users/a/a%20b.txt", text:"编码"},
    {kind:"link", raw:"a/server.py:12:5", text:"代码"},
    {kind:"link", raw:"server.py:12", text:"单文件"},
  ]
);

// 2. 反引号路径：含空格、绝对、~、file://、相对带 /、文件名.扩展名、行号
assert.deepStrictEqual(
  scanPaths("看 `/Users/a/My Folder/file 1.pdf`、`~/文档/笔记.md:12:5`、`file:///Users/a/a%20b.txt#L8`、`src/app.ts`、`a/server.py`、`server.py:12`、`报告 (终稿).docx`"),
  [
    {kind:"code", raw:"/Users/a/My Folder/file 1.pdf", text:"/Users/a/My Folder/file 1.pdf"},
    {kind:"code", raw:"~/文档/笔记.md:12:5", text:"~/文档/笔记.md:12:5"},
    {kind:"code", raw:"file:///Users/a/a%20b.txt#L8", text:"file:///Users/a/a%20b.txt#L8"},
    {kind:"code", raw:"src/app.ts", text:"src/app.ts"},
    {kind:"code", raw:"a/server.py", text:"a/server.py"},
    {kind:"code", raw:"server.py:12", text:"server.py:12"},
    {kind:"code", raw:"报告 (终稿).docx", text:"报告 (终稿).docx"},
  ]
);

// 3. 普通文字里的绝对路径、~/、file://，以及中文标点、引号、括号、末尾句号/逗号/冒号
assert.deepStrictEqual(
  scanPaths('请看 /Users/a/foo.py:12:5。还有（~/notes/a.md#L10）、“/tmp/bar.txt”、"/tmp/q.txt"、(/tmp/p.txt)、/tmp/dot.py.、/tmp/comma.py,、/tmp/colon.py: 以及 /tmp/c2.py:说明 和 file:///Users/a/hello%20world.txt，结束'),
  [
    {kind:"plain", raw:"/Users/a/foo.py:12:5", text:"/Users/a/foo.py:12:5"},
    {kind:"plain", raw:"~/notes/a.md#L10", text:"~/notes/a.md#L10"},
    {kind:"plain", raw:"/tmp/bar.txt", text:"/tmp/bar.txt"},
    {kind:"plain", raw:"/tmp/q.txt", text:"/tmp/q.txt"},
    {kind:"plain", raw:"/tmp/p.txt", text:"/tmp/p.txt"},
    {kind:"plain", raw:"/tmp/dot.py", text:"/tmp/dot.py"},
    {kind:"plain", raw:"/tmp/comma.py", text:"/tmp/comma.py"},
    {kind:"plain", raw:"/tmp/colon.py", text:"/tmp/colon.py"},
    {kind:"plain", raw:"/tmp/c2.py", text:"/tmp/c2.py"},
    {kind:"plain", raw:"file:///Users/a/hello%20world.txt", text:"file:///Users/a/hello%20world.txt"},
  ]
);

// 4. 加粗/斜体里的路径
assert.deepStrictEqual(
  scanPaths("见 **/Users/a/bold.py** 和 *~/italic.md*"),
  [
    {kind:"plain", raw:"/Users/a/bold.py", text:"/Users/a/bold.py"},
    {kind:"plain", raw:"~/italic.md", text:"~/italic.md"},
  ]
);

// 5. 网址、普通文字里的相对路径、and/or、1/2、/、日期 2026/12/26、命令都不误认
const negatives = [
  "访问 https://example.com/a/b.py 和 http://127.0.0.1:47821/api/list。",
  "[官网](https://example.com/foo/bar.html) [锚点](#top) [邮件](mailto:a@b.com)",
  "普通文字里的相对路径 server.py 和 src/app.ts 和 a/server.py 不认",
  "常见斜杠词 and/or、AND/OR、1/2、3/4、/、日期 2026/12/26 都不认",
  "反引号里也不误认：`and/or` `1/2` `/` `2026/12/26` `https://example.com/a.py` `127.0.0.1` `npm run build` `cd /tmp/foo` `.` `..` `~/`",
  "注释 //not/a/path 和标签 </div> 不认",
];
for (const text of negatives) {
  assert.deepStrictEqual(scanPaths(text), [], "不应误认：" + text);
}
// 5. 直接显示出来的完整路径
const shown = [
  ["file:///Users/a/%E6%88%AA%E5%9B%BE%201.png", ["file:///Users/a/%E6%88%AA%E5%9B%BE%201.png"]],
  ["  /Users/a/My Folder/包 1.zip  ", ["/Users/a/My Folder/包 1.zip"]],
  ["`~/Desktop/a.apk`", ["~/Desktop/a.apk"]],
  ["**安装包**：`/Users/a/b.apk`。", ["/Users/a/b.apk"]],
  ["截图：/Users/a/b.png", ["/Users/a/b.png"]],
  ["[打开截图](file:///Users/a/b.png)", ["file:///Users/a/b.png"]],
  ["报告：[点这里](</Users/a/my b.pdf>)", ["/Users/a/my b.pdf"]],
  ["截图放在 `/Users/a/b.png`，你看看", ["/Users/a/b.png"]],
  ["改了 `/Users/a/b.py` 里的两处", []],
  ["位置：`/Users/a/b.py:12`", []],
  ["看 `src/a.png` 和 b.png", []],
  ["/Users/a/b.py:12:5", []],
  ["// 注释 /Users/a", []], ["/compact", []], ["https://a.com/b/c.png", []], ["普通的一句话", []],
];
for (const [text, want] of shown) assert.deepStrictEqual(shownPaths(text), want, text);
assert.strictEqual(lonePath("open /Users/a/b.png"), "");
assert.strictEqual(lonePath("截图：/Users/a/b.png"), "");
console.log("NODE_PATH_RULES_OK");
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("NODE_PATH_RULES_OK", r.stdout)

    # ---------- 前端静态检查 ----------

    def test_index_html_syntax_and_no_innerhtml(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        # 只有文档编辑区用到一处，内容先经 inked() 转义
        self.assertEqual(re.findall(r"innerHTML[^;]{0,20}", html), ['innerHTML=inked(x)+"<br>"'])
        m = re.search(r"<script>(.*)</script>", html, re.S)
        self.assertIsNotNone(m)
        r = subprocess.run(["node", "--check"], input=m.group(1), text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    # ---------- 功能：# 引用对话（brief 与触发规则） ----------

    def test_brief_three_kinds_trash_empty_and_auth(self):
        # 没令牌 / 错令牌返回 403
        self.assertEqual(self.request("GET", f"/api/export?id={CLAUDE_SID}&brief=1", token=None)[0], 403)
        self.assertEqual(self.request("GET", f"/api/export?id={CLAUDE_SID}&brief=1", token="bad")[0], 403)

        # 不带 brief 时输出和以前完全一样（含步骤行、压缩提示，不含引用头）
        for sid in (CLAUDE_SID, CODEX_SID, AGY_SID):
            code, full = self.request("GET", f"/api/export?id={sid}")
            self.assertEqual(code, 200)
            self.assertEqual(full, share.export(*server.whole_chat(sid)))
            self.assertNotIn("引用对话", full["text"])
            self.assertIn("> 前面的内容已压缩，对话从这里继续", full["text"])

        # Claude brief：去步骤/过程/提示，留正文与图片；无正式回复的一轮附最后一条过程文字
        code, d = self.request("GET", f"/api/export?id={CLAUDE_SID}&brief=1")
        self.assertEqual(code, 200)
        self.assertEqual(d["name"], share.export(*server.whole_chat(CLAUDE_SID))["name"])
        text = d["text"]
        self.assertIn("只作参考", text)
        self.assertIn("不是现在的任务", text)
        self.assertIn("- 来源：Claude", text)
        self.assertIn("- 标题：Claude 原始标题", text)
        self.assertIn("- 目录：", text)
        self.assertIn("- 时间：", text)
        self.assertIn("[图片]", text)
        self.assertIn("正式回复：", text)
        self.assertIn("过程收尾文字：OnlySecondWord", text)
        self.assertNotIn("执行了 1 步操作", text)
        self.assertNotIn("过程说明一", text)
        self.assertNotIn("前面的内容已压缩", text)

        # Codex brief
        code, d = self.request("GET", f"/api/export?id={CODEX_SID}&brief=1")
        self.assertEqual(code, 200)
        text = d["text"]
        self.assertIn("- 来源：Codex", text)
        self.assertIn("- 标题：Codex 示例对话", text)
        self.assertIn("这是 Codex 最终回答", text)
        self.assertIn("[图片]", text)
        self.assertNotIn("正在检查目录内容", text)
        self.assertNotIn("执行了", text)
        self.assertNotIn("前面的内容已压缩", text)

        # agy brief
        code, d = self.request("GET", f"/api/export?id={AGY_SID}&brief=1")
        self.assertEqual(code, 200)
        text = d["text"]
        self.assertIn("- 来源：agy", text)
        self.assertIn("- 标题：agy 示例对话", text)
        self.assertIn("这是 agy 的回复", text)
        self.assertNotIn("我先读一下文件", text)
        self.assertNotIn("执行了", text)
        self.assertNotIn("前面的内容已压缩", text)

        # 废纸篓里的对话也支持 brief
        code, d = self.request("GET", f"/api/export?id={CLAUDE_TRASH_SID}&brief=1")
        self.assertEqual(code, 200)
        self.assertIn("废纸篓里的问题", d["text"])
        self.assertIn("废纸篓里的回答", d["text"])

        # 空对话返回 400，提示“这个对话还没有内容”
        empty_sid = "11111111-1111-1111-1111-111111111199"
        folder = server.PROJECTS / re.sub(r"[^a-zA-Z0-9]", "-", self.cwd)
        empty_path = folder / f"{empty_sid}.jsonl"
        write_jsonl(empty_path, [
            {"type": "ai-title", "aiTitle": "空对话"},
            {"type": "user", "uuid": "eu1", "isCompactSummary": True, "timestamp": "2026-12-26T08:00:00Z", "cwd": self.cwd,
             "message": {"role": "user", "content": "只有压缩标记"}},
        ])
        try:
            code, err = self.request("GET", f"/api/export?id={empty_sid}&brief=1")
            self.assertEqual(code, 400)
            self.assertEqual(err.get("error"), "这个对话还没有内容")
        finally:
            empty_path.unlink(missing_ok=True)
            with server.lock:
                server.cache.pop(str(empty_path), None)

    def test_brief_truncation_and_utf8_safety(self):
        meta = {"id": CLAUDE_SID, "kind": "claude", "title": "超长裁剪测试", "cwd": "~/proj",
                "start": "2026-12-26T08:00:00Z", "ts": "2026-12-26T09:00:00Z"}

        # 1. _cut_utf8 在任意字节边界都不切坏 3 字节中文与 4 字节 emoji
        sample = "中😀文🚀测🎉试"
        for limit in range(0, len(sample.encode("utf-8")) + 2):
            cut = share._cut_utf8(sample, limit)
            raw = cut.encode("utf-8")
            self.assertLessEqual(len(raw), limit)
            self.assertEqual(raw.decode("utf-8"), cut)
            self.assertNotIn("\ufffd", cut)

        # 2. 单条超过 8000 字节截断并标注“（这条太长，后面省略）”
        big_u = "中😀" * 2000  # 14000 UTF-8 bytes
        big_a = "答🚀" * 2000
        res = share.brief(meta, [
            {"k": "user", "text": big_u, "images": [], "ts": "2026-12-26T08:00:00Z"},
            {"k": "text", "text": big_a, "ts": "2026-12-26T08:00:10Z"},
        ])
        txt = res["text"]
        self.assertEqual(txt.count("（这条太长，后面省略）"), 2)
        self.assertNotIn("\ufffd", txt)
        # 每条正文不超过 8000 UTF-8 字节
        u_body = txt.split("## 我\n\n", 1)[1].split("\n\n## Claude\n\n", 1)[0]
        a_body = txt.split("\n\n## Claude\n\n", 1)[1].rstrip("\n")
        self.assertLessEqual(len(u_body.encode("utf-8")), 8000)
        self.assertLessEqual(len(a_body.encode("utf-8")), 8000)

        # 3. 没有正式回复的一轮附最后一条过程文字；有正式回复则不附
        res2 = share.brief(meta, [
            {"k": "user", "text": "第一问", "images": [], "ts": "2026-12-26T08:00:00Z"},
            {"k": "steps", "items": [["text", "过程A"], ["tool", "读取", "a.py"], ["text", "过程B"]], "start": "", "end": ""},
            {"k": "user", "text": "第二问", "images": [], "ts": "2026-12-26T08:01:00Z"},
            {"k": "steps", "items": [["text", "过程C"], ["tool", "读取", "b.py"]], "start": "", "end": ""},
            {"k": "text", "text": "正式结论", "ts": "2026-12-26T08:01:10Z"},
        ])
        self.assertIn("过程B", res2["text"])
        self.assertNotIn("过程A", res2["text"])
        self.assertIn("正式结论", res2["text"])
        self.assertNotIn("过程C", res2["text"])

        # 4. 总长超过 60000 UTF-8 字节：字节上限、不切坏字符、首轮保留、省略数对得上
        blocks = []
        total_turns = 20
        for i in range(total_turns):
            blocks.append({"k": "user", "text": f"第{i}轮提问：" + ("问😀" * 450), "images": [], "ts": "2026-12-26T08:00:00Z"})
            blocks.append({"k": "text", "text": f"第{i}轮回复：" + ("答🚀" * 450), "ts": "2026-12-26T08:00:10Z"})
        res3 = share.brief(meta, blocks)
        t3 = res3["text"]
        raw3 = t3.encode("utf-8")
        self.assertLessEqual(len(raw3), 60000)
        self.assertEqual(raw3.decode("utf-8"), t3)
        self.assertNotIn("\ufffd", t3)
        self.assertIn("第0轮提问：", t3)
        self.assertIn(f"第{total_turns - 1}轮提问：", t3)
        self.assertIn(f"第{total_turns - 1}轮回复：", t3)
        m = re.search(r"（中间省略了 (\d+) 轮）", t3)
        self.assertIsNotNone(m, "超长裁剪应包含省略轮数提示")
        omitted = int(m.group(1))
        kept = [int(x) for x in re.findall(r"第(\d+)轮提问：", t3)]
        self.assertEqual(kept[0], 0)
        self.assertEqual(len(kept) + omitted, total_turns)
        # 保留的是第 0 轮 + 最后连续的若干轮
        tail_count = len(kept) - 1
        self.assertEqual(kept[1:], list(range(total_turns - tail_count, total_turns)))

    def test_ref_trigger_rules_with_node(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        # 占位文字：普通对话、新对话和侧聊
        self.assertIn("接着聊，打 @ 引用别的对话，可以粘贴或拖入图片、文件", html)
        self.assertIn("在旁边问一句，不影响主对话", html)
        self.assertIn("写下要做的事，/ 用技能，@ 引用别的对话", html)

        # 从 index.html 直接抽出 refMatch 函数并用 node 验证所有触发与排除场景
        m = re.search(r"function refMatch\(t,pos\)\{.*?\n\s*return\{at:[^}]+\}\}", html, re.S)
        self.assertIsNotNone(m, "index.html 中应存在独立函数 refMatch")
        js = m.group(0) + """
const assert = require('assert');
const cases = [
  // 应当触发：开头、中文后、空格后、换行后、光标在中间
  ["@", 1, {at: 0, q: ""}],
  ["@abc", 4, {at: 0, q: "abc"}],
  ["@登录", 3, {at: 0, q: "登录"}],
  ["参考@", 3, {at: 2, q: ""}],
  ["参考@登录", 5, {at: 2, q: "登录"}],
  ["参考：@登录", 6, {at: 3, q: "登录"}],
  ["hello @", 7, {at: 6, q: ""}],
  ["hello @world", 12, {at: 6, q: "world"}],
  ["第一行\\n@第二行", 8, {at: 4, q: "第二行"}],
  ["前面 @关键词 后面", 7, {at: 3, q: "关键词"}],
  // 不应触发：邮箱、网址、包名、连着的 @、中间有空格、已经换成 # 的旧写法
  ["me@example.com", 14, null],
  ["https://example.com/@me", 23, null],
  ["git-@v2", 7, null],
  ["@@", 2, null],
  ["@ ", 2, null],
  ["@ 标题", 4, null],
  ["#abc", 4, null],
];
for (const [text, pos, expect] of cases) {
  const got = refMatch(text, pos);
  assert.deepStrictEqual(got, expect, JSON.stringify({text, pos, got, expect}));
}
console.log("refMatch cases passed:", cases.length);
"""
        r = subprocess.run(["node", "-e", js], text=True, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("refMatch cases passed:", r.stdout)


def _pb_varint(n):
    out = bytearray()
    while True:
        b = n & 127
        n >>= 7
        if n:
            out.append(b | 128)
        else:
            out.append(b)
            return bytes(out)


def _pb_int(field, val):
    return _pb_varint((field << 3) | 0) + _pb_varint(val)


def _pb_bytes(field, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return _pb_varint((field << 3) | 2) + _pb_varint(len(data)) + data


def _make_agy_gm(fresh, out, write, cached, model_disp="", model_raw="", rid="", step_idxs=(), ts_sec=0):
    f4 = b""
    if fresh:
        f4 += _pb_int(2, fresh)
    if out:
        f4 += _pb_int(3, out)
    if write:
        f4 += _pb_int(4, write)
    if cached:
        f4 += _pb_int(5, cached)
    if rid:
        f4 += _pb_bytes(7, rid)
    f1 = _pb_bytes(4, f4)
    if ts_sec:
        f1 += _pb_bytes(9, _pb_int(1, ts_sec) + _pb_int(2, 0))
    if model_raw:
        f1 += _pb_bytes(19, model_raw)
    if model_disp:
        f1 += _pb_bytes(21, model_disp)
    top = _pb_bytes(1, f1)
    if step_idxs:
        top += _pb_bytes(2, b"".join(_pb_varint(i) for i in step_idxs))
    return top


def _make_agy_step_meta(ts_sec, rid=""):
    md = _pb_bytes(1, _pb_int(1, ts_sec) + _pb_int(2, 123))
    if rid:
        md += _pb_bytes(35, rid)
    return md


class TestSpend(unittest.TestCase):
    """token 消耗统计全流程与边界测试（使用独立假目录，不碰真实 HOME）。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="spend_test_", dir=TMP_BASE))
        self.orig = (spend.DB, spend.CLAUDE_DIR, spend.TRASH_DIR, spend.CODEX_DIR, spend.AGY_DIR, spend.PI_DIR, agents.FILE)
        spend.DB = self.root / "spend.db"
        spend.CLAUDE_DIR = self.root / ".claude/projects"
        spend.TRASH_DIR = self.root / "trash"
        spend.CODEX_DIR = self.root / ".codex"
        spend.AGY_DIR = self.root / ".gemini/antigravity-cli"
        spend.PI_DIR = self.root / ".pi/agent"
        agents.FILE = self.root / "agents.json"
        agents.invalidate()
        spend.reset_state()

    def tearDown(self):
        spend.DB, spend.CLAUDE_DIR, spend.TRASH_DIR, spend.CODEX_DIR, spend.AGY_DIR, spend.PI_DIR, agents.FILE = self.orig
        agents.invalidate()
        spend.reset_state()
        shutil.rmtree(self.root, ignore_errors=True)

    def _tool(self, data, kind):
        return next(t for t in data["tools"] if t["kind"] == kind)

    def test_claude_dedup_cross_file_synthetic_partial_trash(self):
        proj = spend.CLAUDE_DIR / "p1"
        proj.mkdir(parents=True)
        ts = "2026-12-26T06:00:00Z"
        f1 = proj / "a.jsonl"
        # 同 id 多行（out 递增）、<synthetic>、无 usage、无 id、以及末尾半行
        lines = [
            json.dumps({"type": "assistant", "timestamp": ts, "message": {
                "id": "msg_1", "model": "claude-opus-5-6",
                "usage": {"input_tokens": 100, "cache_creation_input_tokens": 50, "cache_read_input_tokens": 200, "output_tokens": 10},
            }}),
            json.dumps({"type": "assistant", "timestamp": ts, "message": {
                "id": "msg_1", "model": "claude-opus-5-6",
                "usage": {"input_tokens": 100, "cache_creation_input_tokens": 50, "cache_read_input_tokens": 200, "output_tokens": 80},
            }}),
            json.dumps({"type": "assistant", "timestamp": ts, "message": {
                "id": "msg_syn", "model": "<synthetic>",
                "usage": {"input_tokens": 999, "output_tokens": 999},
            }}),
            json.dumps({"type": "assistant", "timestamp": ts, "message": {"id": "msg_no_u", "model": "claude-opus-5-6"}}),
            json.dumps({"type": "assistant", "timestamp": ts, "message": {"model": "claude-opus-5-6", "usage": {"input_tokens": 50, "output_tokens": 5}}}),
            "{broken json line",
        ]
        partial_tail = json.dumps({"type": "assistant", "timestamp": ts, "message": {
            "id": "msg_2", "model": "claude-sonnet-4-5",
            "usage": {"input_tokens": 30, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 10, "output_tokens": 20},
        }})
        f1.write_text("\n".join(lines) + "\n" + partial_tail, encoding="utf-8")

        # 跨文件复制（分叉/侧聊）+ 子目录文件
        f2 = proj / "sub" / "fork.jsonl"
        f2.parent.mkdir(parents=True)
        write_jsonl(f2, [
            {"type": "assistant", "timestamp": ts, "message": {
                "id": "msg_1", "model": "claude-opus-5-6",
                "usage": {"input_tokens": 100, "cache_creation_input_tokens": 50, "cache_read_input_tokens": 200, "output_tokens": 80},
            }},
        ])

        # 废纸篓里的 Claude 对话也计入
        tr = spend.TRASH_DIR / "11111111-1111-1111-1111-111111111199" / "11111111-1111-1111-1111-111111111199.jsonl"
        write_jsonl(tr, [
            {"type": "assistant", "timestamp": ts, "message": {
                "id": "msg_trash", "model": "claude-haiku-4-5",
                "usage": {"input_tokens": 10, "cache_creation_input_tokens": 5, "cache_read_input_tokens": 20, "output_tokens": 15},
            }},
        ])

        spend.scan_sync()
        q1 = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        cl = self._tool(q1, "claude")["total"]
        # 只应计 msg_1(100,50,200,80) + msg_trash(10,5,20,15)，半行 msg_2 暂不计
        self.assertEqual(cl, {"fresh": 110, "write": 55, "cached": 220, "out": 95, "n": 2})

        # 补上换行符，再扫一次增量，应只补进 msg_2
        with open(f1, "a", encoding="utf-8") as fh:
            fh.write("\n")
        spend.scan_sync()
        q2 = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        cl2 = self._tool(q2, "claude")["total"]
        self.assertEqual(cl2, {"fresh": 140, "write": 55, "cached": 230, "out": 115, "n": 3})

    def test_codex_dedup_cache_sub_zst_fork_and_fallback_model(self):
        sess = spend.CODEX_DIR / "sessions/2026/12/26"
        sess.mkdir(parents=True)
        # 建 state_5.sqlite 提供回退模型
        c = sqlite3.connect(spend.CODEX_DIR / "state_5.sqlite")
        c.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, model TEXT)")
        parent_id = "019fb745-832b-72f2-9cc8-f58ee2e7fe2b"
        child_id = "019fd956-d259-7380-8eba-f66be55023e8"
        fallback_id = "019fe000-0000-7000-8000-000000000001"
        c.executemany("INSERT INTO threads VALUES (?,?)", [
            (parent_id, "gpt-5.6-sol"),
            (fallback_id, "gpt-fallback-model"),
        ])
        c.commit()
        c.close()

        # 父对话：重复上报 + cached 相减 + output 已含 reasoning 不重复加
        p_file = sess / f"rollout-2026-12-26T01-00-00-{parent_id}.jsonl"
        p_records = [
            {"timestamp": "2026-12-26T01:00:00.000Z", "type": "session_meta", "payload": {"id": parent_id}},
            {"timestamp": "2026-12-26T01:00:01.000Z", "type": "turn_context", "payload": {"turn_id": "019fb745-9000-7000-8000-000000000001", "model": "gpt-6-astra"}},
            {"timestamp": "2026-12-26T01:00:05.000Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 1000, "cached_input_tokens": 700, "cache_write_input_tokens": 0, "output_tokens": 200, "reasoning_output_tokens": 150, "total_tokens": 1200},
                    "total_token_usage": {"total_tokens": 1200},
                },
            }},
            # 同一 total_tokens 重复上报，必须跳过
            {"timestamp": "2026-12-26T01:00:06.000Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 1000, "cached_input_tokens": 700, "cache_write_input_tokens": 0, "output_tokens": 200, "reasoning_output_tokens": 150, "total_tokens": 1200},
                    "total_token_usage": {"total_tokens": 1200},
                },
            }},
        ]
        write_jsonl(p_file, p_records)

        # 分叉子对话：开头带入父对话的 session_meta、turn_context 与 token_count，后面才是子对话自己的 turn_context 和 token_count
        c_file = sess / f"rollout-2026-12-26T02-00-00-{child_id}.jsonl"
        write_jsonl(c_file, [
            {"timestamp": "2026-12-26T02:00:00.000Z", "type": "session_meta", "payload": {"id": child_id, "forked_from_id": parent_id}},
            {"timestamp": "2026-12-26T02:00:00.000Z", "type": "session_meta", "payload": {"id": parent_id}},
            {"timestamp": "2026-12-26T02:00:00.001Z", "type": "turn_context", "payload": {"turn_id": "019fb745-9000-7000-8000-000000000001", "model": "gpt-6-astra"}},
            # 复制自父对话，必须跳过
            {"timestamp": "2026-12-26T02:00:00.002Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 1000, "cached_input_tokens": 700, "cache_write_input_tokens": 0, "output_tokens": 200, "reasoning_output_tokens": 150, "total_tokens": 1200},
                    "total_token_usage": {"total_tokens": 1200},
                },
            }},
            # 子对话自己的 turn（UUIDv7 >= child_id）
            {"timestamp": "2026-12-26T02:00:05.000Z", "type": "turn_context", "payload": {"turn_id": "019fd956-e000-7000-8000-000000000002", "model": "gpt-6-astra"}},
            {"timestamp": "2026-12-26T02:00:06.000Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 500, "cached_input_tokens": 400, "cache_write_input_tokens": 0, "output_tokens": 50, "reasoning_output_tokens": 20, "total_tokens": 550},
                    "total_token_usage": {"total_tokens": 1750},
                },
            }},
        ])

        # 无 turn_context 的文件：回退用 state_5.sqlite 的 threads.model
        fb_file = sess / f"rollout-2026-12-26T03-00-00-{fallback_id}.jsonl"
        write_jsonl(fb_file, [
            {"timestamp": "2026-12-26T03:00:00.000Z", "type": "session_meta", "payload": {"id": fallback_id}},
            {"timestamp": "2026-12-26T03:00:05.000Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 100, "cached_input_tokens": 20, "cache_write_input_tokens": 10, "output_tokens": 30, "total_tokens": 130},
                    "total_token_usage": {"total_tokens": 130},
                },
            }},
        ])

        spend.scan_sync()
        q1 = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        cx = self._tool(q1, "codex")
        # parent: fresh=300, write=0, cached=700, out=200
        # child own: fresh=100, write=0, cached=400, out=50
        # fallback: fresh=70, write=10, cached=20, out=30
        self.assertEqual(cx["total"], {"fresh": 470, "write": 10, "cached": 1120, "out": 280, "n": 3})
        model_names = {m["name"] for m in cx["models"]}
        self.assertEqual(model_names, {"gpt-6-astra", "gpt-fallback-model"})

        # 把父对话的 .jsonl 压缩成 .jsonl.zst 并删原文件，再扫一次不能重复计
        zst_file = Path(str(p_file) + ".zst")
        subprocess.run(["zstd", "-q", "-o", str(zst_file), str(p_file)], check=True, env=codex.ENV)
        p_file.unlink()
        spend.scan_sync()
        q2 = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        self.assertEqual(self._tool(q2, "codex")["total"], cx["total"])

    def test_agy_protobuf_incremental_and_delete_preserves_history(self):
        convs = spend.AGY_DIR / "conversations"
        convs.mkdir(parents=True)
        db_p = convs / "aaaa1111-1111-1111-1111-111111111111.db"
        t0 = int(spend._parse_ts("2026-12-26T04:00:00Z"))
        t1 = int(spend._parse_ts("2026-12-26T04:05:00Z"))

        c = sqlite3.connect(db_p)
        c.execute("CREATE TABLE steps (idx INTEGER PRIMARY KEY, metadata BLOB)")
        c.execute("CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB)")
        c.execute("INSERT INTO steps VALUES (?,?)", (1, _make_agy_step_meta(t0, "resp_0")))
        c.execute("INSERT INTO steps VALUES (?,?)", (5, _make_agy_step_meta(t1)))
        # idx=0 通过 rid 拿时间；idx=1 通过 step_idx 拿时间；idx=2 无时间借用相邻（idx=1）的时间
        c.execute("INSERT INTO gen_metadata VALUES (?,?)", (0, _make_agy_gm(100, 50, 10, 400, "Gemini Neon (High)", "gemini-4-neon", rid="resp_0")))
        c.execute("INSERT INTO gen_metadata VALUES (?,?)", (1, _make_agy_gm(200, 60, 0, 500, "", "gemini-4-flash", step_idxs=(5,))))
        c.execute("INSERT INTO gen_metadata VALUES (?,?)", (2, _make_agy_gm(50, 10, 0, 100, "Gemini Neon (High)", "gemini-4-neon")))
        c.commit()
        c.close()

        spend.scan_sync()
        q1 = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        ag = self._tool(q1, "agy")
        self.assertEqual(ag["total"], {"fresh": 350, "write": 10, "cached": 1000, "out": 120, "n": 3})
        self.assertEqual({m["name"] for m in ag["models"]}, {"Gemini Neon (High)", "gemini-4-flash"})

        # 更新最后一条（idx=2 的 out 从 10 涨到 90）并新增 idx=3，验证重读最近 3 条生效
        c = sqlite3.connect(db_p)
        c.execute("UPDATE gen_metadata SET data=? WHERE idx=2", (_make_agy_gm(50, 90, 0, 100, "Gemini Neon (High)"),))
        c.execute("INSERT INTO gen_metadata VALUES (?,?)", (3, _make_agy_gm(10, 20, 0, 30, "Gemini Neon (High)", ts_sec=t1 + 60)))
        c.commit()
        c.close()
        os.utime(db_p, ns=(db_p.stat().st_atime_ns, db_p.stat().st_mtime_ns + 1_000_000))

        spend.scan_sync()
        q2 = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        self.assertEqual(self._tool(q2, "agy")["total"], {"fresh": 360, "write": 10, "cached": 1030, "out": 220, "n": 4})

        # 删掉源文件后再扫，已入库的数字必须保留
        db_p.unlink()
        spend.scan_sync()
        q3 = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        self.assertEqual(self._tool(q3, "agy")["total"], {"fresh": 360, "write": 10, "cached": 1030, "out": 220, "n": 4})

    def test_timezone_day_slicing_buckets_and_model_top8(self):
        proj = spend.CLAUDE_DIR / "tz"
        proj.mkdir(parents=True)
        # UTC 2026-12-25T20:30:00Z：在 Asia/Shanghai(+8) 是 12-26 04:30，在 UTC 是 12-25 20:30
        recs = [
            {"type": "assistant", "timestamp": "2026-12-25T20:30:00Z", "message": {
                "id": f"m_{i}", "model": f"claude-test-{i}",
                "usage": {"input_tokens": 10 * (i + 1), "output_tokens": 1},
            }}
            for i in range(10)  # 10 个模型，验证 Top 8 + “其他”
        ]
        write_jsonl(proj / "tz.jsonl", recs)
        spend.scan_sync()

        old_tz = os.environ.get("TZ")
        try:
            now_ts = int(spend._parse_ts("2026-12-26T05:00:00Z"))  # 上海 12-26 13:00，UTC 12-26 05:00
            os.environ["TZ"] = "Asia/Shanghai"
            time.tzset()
            q_sh = spend.query("today", now=now_ts)
            self.assertEqual(len(q_sh["buckets"]), 24)
            self.assertEqual(q_sh["total"]["n"], 10)
            self.assertEqual(q_sh["buckets"][4]["at"], "2026-12-26 04:00")
            self.assertGreater(q_sh["buckets"][4]["claude"], 0)

            os.environ["TZ"] = "UTC"
            time.tzset()
            q_utc = spend.query("today", now=now_ts)
            self.assertEqual(q_utc["total"]["n"], 0)
            q_7 = spend.query("7", now=now_ts)
            self.assertEqual(len(q_7["buckets"]), 7)
            self.assertEqual(q_7["total"]["n"], 10)
            # 模型最多 8 个 + “其他” 共 9 项
            models = self._tool(q_7, "claude")["models"]
            self.assertEqual(len(models), 9)
            self.assertEqual(models[-1]["name"], "其他")
            self.assertEqual(models[-1]["total"]["n"], 2)

            # all 粒度切换：<3 月按周，3~24 月按月，>24 月按年
            q_wk = spend.query("all", now=int(spend._parse_ts("2026-12-26T05:00:00Z")))
            self.assertEqual(q_wk["unit"], "week")
            q_mo = spend.query("all", now=int(spend._parse_ts("2027-06-26T05:00:00Z")))
            self.assertEqual(q_mo["unit"], "month")
            self.assertEqual(len(q_mo["buckets"]), 7)
            q_yr = spend.query("all", now=int(spend._parse_ts("2029-06-26T05:00:00Z")))
            self.assertEqual(q_yr["unit"], "year")
            self.assertEqual([b["at"] for b in q_yr["buckets"]], ["2026", "2027", "2028", "2029"])
        finally:
            if old_tz is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old_tz
            time.tzset()

    def test_one_source_broken_and_resume_after_interrupt(self):
        # Claude 两个文件，agy 一个损坏的 db
        proj = spend.CLAUDE_DIR / "p"
        proj.mkdir(parents=True)
        for idx in (1, 2):
            write_jsonl(proj / f"f{idx}.jsonl", [
                {"type": "assistant", "timestamp": "2026-12-26T08:00:00Z", "message": {
                    "id": f"mid_{idx}", "model": "claude-opus-5-6",
                    "usage": {"input_tokens": 100 * idx, "output_tokens": 10},
                }}
            ])
        convs = spend.AGY_DIR / "conversations"
        convs.mkdir(parents=True)
        (convs / "broken.db").write_bytes(b"not a valid sqlite database at all")

        # 模拟扫到一半中断（只扫 1 个文件）
        r1 = spend.scan_sync(stop_after=1)
        self.assertEqual(r1["done"], 1)
        self.assertEqual(r1["total"], 3)

        # 重启后再完整扫，能接着扫完剩余文件，Claude 两份都计到，agy 报错不拖垮别的
        r2 = spend.scan_sync()
        self.assertEqual(r2["done"], 3)
        self.assertIn("agy", r2["failed"])
        self.assertNotIn("claude", r2["failed"])
        q = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        self.assertEqual(self._tool(q, "claude")["total"], {"fresh": 300, "write": 0, "cached": 0, "out": 20, "n": 2})
        self.assertIn("agy", q["failed"])

    def test_api_spend_auth_403_and_200(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        old_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            for tok in (None, "bad-token"):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                hdr = {"X-Token": tok} if tok is not None else {}
                conn.request("GET", "/api/spend?range=7", headers=hdr)
                resp = conn.getresponse()
                resp.read()
                conn.close()
                self.assertEqual(resp.status, 403)

            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/spend?range=7", headers={"X-Token": server.TOKEN})
            resp = conn.getresponse()
            body = json.loads(resp.read().decode("utf-8"))
            conn.close()
            self.assertEqual(resp.status, 200)
            for k in ("scan", "failed", "since", "total", "tools", "buckets"):
                self.assertIn(k, body)
            self.assertEqual(len(body["tools"]), 5)
            self.assertEqual(len(body["buckets"]), 7)
            # 等后台空扫描结束再清理临时目录
            for _ in range(50):
                if not spend._busy:
                    break
                time.sleep(0.02)
        finally:
            server.HOSTS = old_hosts
            httpd.shutdown()
            httpd.server_close()


class TestAgentsAndWrappers(unittest.TestCase):
    """登记表校验、坏文件保护、detect 不泄密、套壳 Claude 全流程测试。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="agents_test_", dir=TMP_BASE))
        self.orig = (agents.FILE, agents.HOME, agents.BIN_DIRS, server.CACHE, server.TRASH, server.PROJECTS, server.RUNNING,
                     spend.DB, spend.CLAUDE_DIR, spend.TRASH_DIR, spend.CODEX_DIR, spend.AGY_DIR, spend.PI_DIR)
        self.home = self.root / "home"
        (self.home / ".claude/projects").mkdir(parents=True)
        (self.home / ".claude/sessions").mkdir(parents=True)
        (self.home / ".local/bin").mkdir(parents=True)
        self.proj_cwd = self.home / "workproj"
        self.proj_cwd.mkdir(parents=True)

        agents.HOME = self.home
        agents.FILE = self.root / "agents.json"
        agents.BIN_DIRS = (self.home / ".local/bin",)
        agents.invalidate()
        server.CACHE = self.root / "cache.json"
        server.TRASH = self.root / "trash"
        server.PROJECTS = self.home / ".claude/projects"
        server.RUNNING = self.home / ".claude/sessions"
        spend.DB = self.root / "spend.db"
        spend.CLAUDE_DIR = self.home / ".claude/projects"
        spend.TRASH_DIR = self.root / "trash"
        spend.CODEX_DIR = self.home / ".codex"
        spend.AGY_DIR = self.home / ".gemini/antigravity-cli"
        spend.PI_DIR = self.home / ".pi/agent"
        spend.reset_state()
        with server.lock:
            server.cache.clear()
            server.pi_cache.clear()
        with server.chat_lock:
            server.chats.clear()

    def tearDown(self):
        (agents.FILE, agents.HOME, agents.BIN_DIRS, server.CACHE, server.TRASH, server.PROJECTS, server.RUNNING,
         spend.DB, spend.CLAUDE_DIR, spend.TRASH_DIR, spend.CODEX_DIR, spend.AGY_DIR, spend.PI_DIR) = self.orig
        agents.invalidate()
        spend.reset_state()
        with server.lock:
            server.cache.clear()
            server.pi_cache.clear()
        shutil.rmtree(self.root, ignore_errors=True)

    def test_registry_validation_broken_file_unknown_fields_and_argv(self):
        qdir = self.home / ".claude-qwen"
        qdir.mkdir()
        ddir = self.home / ".claude-deepseek"
        ddir.mkdir()

        # 默认无配置文件：只有 5 个内置，顺序 claude/codex/agy/pi/dsh
        self.assertEqual([a["id"] for a in agents.all()], ["claude", "codex", "agy", "pi", "dsh"])
        self.assertEqual(agents.problems(), [])

        # 坏 JSON 文件：报清楚且写操作绝不覆盖
        bad_raw = "{not valid json!!!"
        agents.FILE.write_text(bad_raw, encoding="utf-8")
        agents.invalidate()
        self.assertTrue(agents.problems())
        self.assertEqual([a["id"] for a in agents.all()], ["claude", "codex", "agy", "pi", "dsh"])
        with self.assertRaises(agents.Problem):
            agents.save({"id": "qclaude", "name": "千问", "command": "qclaude", "dir": str(qdir), "color": "#615ced", "mark": "千"})
        self.assertEqual(agents.FILE.read_text(encoding="utf-8"), bad_raw)

        # 单条不合法跳过并记入 problems，合法条照常生效，未知字段保留
        agents.FILE.write_text(json.dumps({
            "extra_top": "keep_me",
            "agents": [
                {"id": "qclaude", "name": "千问", "type": "claude", "command": "qclaude", "dir": "~/.claude-qwen",
                 "color": "#615ced", "mark": "千", "custom_meta": 42},
                {"id": "claude", "name": "重名", "type": "claude", "command": "x", "dir": str(ddir), "color": "#111111", "mark": "X"},
                {"id": "badcmd", "name": "带空格", "type": "claude", "command": "qclaude --foo", "dir": str(ddir), "color": "#111111", "mark": "X"},
                {"id": "samehome", "name": "撞默认", "type": "claude", "command": "s", "dir": "~/.claude", "color": "#111111", "mark": "X"},
                {"id": "badproxy", "name": "带密码代理", "type": "claude", "command": "s", "dir": str(ddir), "color": "#111111", "mark": "X",
                 "proxy": "http://user:pass@127.0.0.1:7890"},
                {"id": "nodir", "name": "无目录", "type": "claude", "command": "s", "dir": "~/.not-exists", "color": "#111111", "mark": "X"},
            ],
            "builtin": {"pi": {"proxy": "http://127.0.0.1:17891", "keep_builtin_extra": True}},
        }, ensure_ascii=False), encoding="utf-8")
        agents.invalidate()
        self.assertEqual([a["id"] for a in agents.all()], ["claude", "qclaude", "codex", "agy", "pi", "dsh"])
        self.assertEqual(len(agents.problems()), 5)
        self.assertEqual(agents.family("qclaude"), "claude")
        self.assertEqual([x[0] for x in agents.claude_roots()], ["claude", "qclaude"])

        # of_path 按根目录判断（含符号链接）
        sym_q = self.root / "sym_qwen"
        sym_q.symlink_to(qdir)
        self.assertEqual(agents.of_path(qdir / "projects/p/a.jsonl"), "qclaude")
        self.assertEqual(agents.of_path(sym_q / "projects/p/a.jsonl"), "qclaude")
        self.assertEqual(agents.of_path(self.home / ".claude/projects/p/a.jsonl"), "claude")
        self.assertIsNone(agents.of_path(ddir / "projects/p/a.jsonl"))

        # argv 命令替换与代理注入
        self.assertEqual(agents.argv("qclaude", ["claude", "--resume", "abc"]), ["qclaude", "--resume", "abc"])
        pi_cmd = agents.argv("pi", ["pi", "--session-id", "abc"])
        self.assertEqual(pi_cmd[0], "/usr/bin/env")
        self.assertIn("HTTP_PROXY=http://127.0.0.1:17891", pi_cmd)
        self.assertIn("https_proxy=http://127.0.0.1:17891", pi_cmd)
        self.assertIn("NO_PROXY=localhost,127.0.0.1,::1", pi_cmd)
        self.assertIn("no_proxy=localhost,127.0.0.1,::1", pi_cmd)
        self.assertEqual(pi_cmd[-3:], ["pi", "--session-id", "abc"])

        # edit 内置只改代理且保留未知字段；文件权限 0600
        agents.edit({"id": "pi", "proxy": "socks5h://127.0.0.1:1080"})
        raw_after = json.loads(agents.FILE.read_text(encoding="utf-8"))
        self.assertEqual(raw_after["extra_top"], "keep_me")
        self.assertTrue(raw_after["builtin"]["pi"]["keep_builtin_extra"])
        self.assertEqual(raw_after["builtin"]["pi"]["proxy"], "socks5h://127.0.0.1:1080")
        self.assertEqual(os.stat(agents.FILE).st_mode & 0o777, 0o600)

        # agy 默认用标准命令；命令和代理可以改，留空恢复标准
        import agy
        self.assertEqual(agents.argv("agy", agy.args(None, True)), ["agy", "--dangerously-skip-permissions"])
        self.assertEqual(agents.argv("agy", agy.args("s1", False, "你好")), ["agy", "--resume", "s1", "--prompt-interactive=你好"])
        agents.edit({"id": "agy", "command": "agyp", "proxy": "http://127.0.0.1:17891"})
        got = agents.argv("agy", agy.args("s1", True))
        self.assertEqual(got[0], "/usr/bin/env")
        self.assertIn("HTTPS_PROXY=http://127.0.0.1:17891", got)
        self.assertEqual(got[-4:], ["agyp", "--dangerously-skip-permissions", "--resume", "s1"])
        agents.edit({"id": "agy", "command": "~/bin/my-agy", "proxy": ""})
        self.assertEqual(agents.argv("agy", ["agy"]), [str(agents.HOME / "bin/my-agy")])
        for bad in ("agy --yolo", "a;b", "-x", "$(id)", 5):
            with self.assertRaises(agents.Problem, msg=bad):
                agents.edit({"id": "agy", "command": bad})
        agents.edit({"id": "agy", "proxy": ""})  # 旧网页只传代理，不动命令
        self.assertEqual(agents.get("agy")["command"], "~/bin/my-agy")
        agents.edit({"id": "agy", "command": ""})
        self.assertEqual(agents.get("agy")["command"], "agy")
        self.assertNotIn("agy", json.loads(agents.FILE.read_text(encoding="utf-8"))["builtin"])
        # 别的内置工具也能换；dsh 不走命令名，不能换
        agents.edit({"id": "codex", "command": "/opt/x/codex"})
        self.assertEqual(agents.argv("codex", ["codex", "app-server"]), ["/opt/x/codex", "app-server"])
        agents.edit({"id": "codex", "command": "codex"})
        self.assertEqual(agents.get("codex")["command"], "codex")
        agents.edit({"id": "dsh", "command": "evil"})
        self.assertEqual(agents.get("dsh")["command"], "dsh")
        self.assertEqual({a["id"] for a in agents.public() if a["cmdset"]}, {"claude", "codex", "agy", "pi"})
        # 装在用户自己 PATH 里的也算装了；没查完之前不说没装
        far = self.root / "far-bin"
        far.mkdir()
        (far / "tool-only-here").write_text("#!/bin/sh\n")
        (far / "tool-only-here").chmod(0o755)
        agents.edit({"id": "codex", "command": "tool-only-here"})
        has = lambda: next(a["has"] for a in agents.public() if a["id"] == "codex")
        with mock.patch.dict(agents._login, path="", state="busy"):
            self.assertTrue(has())
        with mock.patch.dict(agents._login, path="", state="done"):
            self.assertFalse(has())
        with mock.patch.dict(agents._login, path=str(far), state="done"):
            self.assertTrue(has())
        agents.edit({"id": "codex", "command": ""})
        broken = json.loads(agents.FILE.read_text(encoding="utf-8"))
        broken["builtin"]["agy"] = {"command": "agy -x"}
        agents.FILE.write_text(json.dumps(broken), encoding="utf-8")
        agents.invalidate()
        self.assertEqual(agents.get("agy")["command"], "agy")
        self.assertTrue(any("agy" in p for p in agents.problems()))
        agents.edit({"id": "agy", "command": "", "proxy": ""})

        # edit 自定义保留未知字段；save 校验非法参数
        agents.edit({"id": "qclaude", "name": "通义千问", "proxy": "http://127.0.0.1:7890"})
        raw_after2 = json.loads(agents.FILE.read_text(encoding="utf-8"))
        q_raw = next(x for x in raw_after2["agents"] if x["id"] == "qclaude")
        self.assertEqual(q_raw["custom_meta"], 42)
        self.assertEqual(q_raw["name"], "通义千问")
        for bad in (
            {"id": "BadUpper", "name": "x", "command": "x", "dir": str(ddir), "color": "#111111", "mark": "X"},
            {"id": "ok1", "name": "", "command": "x", "dir": str(ddir), "color": "#111111", "mark": "X"},
            {"id": "ok2", "name": "x", "command": "a b", "dir": str(ddir), "color": "#111111", "mark": "X"},
            {"id": "ok3", "name": "x", "command": "x", "dir": "rel/path", "color": "#111111", "mark": "X"},
            {"id": "ok4", "name": "x", "command": "x", "dir": str(ddir), "color": "red", "mark": "X"},
            {"id": "ok5", "name": "x", "command": "x", "dir": str(ddir), "color": "#111111", "mark": "三个字"},
            {"id": "ok6", "name": "x", "command": "x", "dir": str(ddir), "color": "#111111", "mark": "X", "proxy": "http://u:p@127.0.0.1:1"},
            {"id": "ok7", "name": "x", "command": "x", "dir": str(qdir), "color": "#111111", "mark": "X"},
        ):
            with self.assertRaises(agents.Problem):
                agents.save(bad)

    def test_detect_never_leaks_secrets_and_filters_backups(self):
        bdir = self.home / ".local/bin"
        d_qwen = self.home / ".claude-qwen"
        d_mm = self.home / ".config/mmclaude"
        d_other = self.home / ".claude-custom"
        for d in (d_qwen, d_mm, d_other):
            d.mkdir(parents=True)

        fake_secret = "sk-SUPER-SECRET-TOKEN-999999"
        # 正常千问脚本（带密钥）
        (bdir / "qclaude").write_text(
            f'#!/bin/zsh\nexport ANTHROPIC_AUTH_TOKEN="{fake_secret}"\n'
            'export CLAUDE_CONFIG_DIR="$HOME/.claude-qwen"\n'
            'export ANTHROPIC_MODEL="qwen3-coder"\nexec claude "$@"\n', encoding="utf-8")
        # 备份脚本必须跳过
        (bdir / "qclaude.backup-2026").write_text(
            '#!/bin/zsh\nexport CLAUDE_CONFIG_DIR="$HOME/.claude-qwen"\nexec claude "$@"\n', encoding="utf-8")
        (bdir / "mmclaude.bak").write_text(
            '#!/bin/zsh\nexport CLAUDE_CONFIG_DIR="$HOME/.config/mmclaude"\nexec claude "$@"\n', encoding="utf-8")
        # MiniMax 脚本（带密钥）
        (bdir / "mmclaude").write_text(
            f'#!/bin/zsh\nexport API_KEY="{fake_secret}"\nexport CLAUDE_CONFIG_DIR="${{HOME}}/.config/mmclaude"\n'
            'export ANTHROPIC_MODEL="MiniMax-M2"\nexec /opt/homebrew/bin/claude "$@"\n', encoding="utf-8")
        # 未知关键词脚本
        (bdir / "zfoo").write_text(
            '#!/bin/zsh\nexport CLAUDE_CONFIG_DIR="~/.claude-custom"\nexec claude "$@"\n', encoding="utf-8")
        # 含其它未展开变量的脚本必须跳过
        (bdir / "badvar").write_text(
            '#!/bin/zsh\nexport CLAUDE_CONFIG_DIR="$CUSTOM_DIR/c"\nexec claude "$@"\n', encoding="utf-8")
        # 超过 20KB 的文件必须跳过
        (bdir / "huge").write_text(
            '#!/bin/zsh\nexport CLAUDE_CONFIG_DIR="$HOME/.claude-custom"\n' + ("#" * 21000) + '\nexec claude "$@"\n', encoding="utf-8")

        found = agents.detect()
        raw_dump = json.dumps(found, ensure_ascii=False)
        self.assertNotIn(fake_secret, raw_dump)
        self.assertNotIn("ANTHROPIC_AUTH_TOKEN", raw_dump)
        self.assertNotIn("API_KEY", raw_dump)
        self.assertNotIn("qwen3-coder", raw_dump)
        self.assertEqual({x["command"] for x in found}, {"qclaude", "mmclaude", "zfoo"})
        by_cmd = {x["command"]: x for x in found}
        self.assertEqual((by_cmd["qclaude"]["name"], by_cmd["qclaude"]["color"], by_cmd["qclaude"]["mark"]), ("千问", "#615ced", "千"))
        self.assertEqual((by_cmd["mmclaude"]["name"], by_cmd["mmclaude"]["color"], by_cmd["mmclaude"]["mark"]), ("MiniMax", "#e8385d", "M"))
        self.assertEqual((by_cmd["zfoo"]["name"], by_cmd["zfoo"]["color"], by_cmd["zfoo"]["mark"]), ("zfoo", "#6b7280", "Z"))
        # 只返回允许的字段
        for item in found:
            self.assertEqual(set(item.keys()), {"id", "command", "dir", "name", "color", "mark"})

    def test_wrapper_scan_no_model_trash_remove_skills_and_spend(self):
        qdir = self.home / ".claude-qwen"
        (qdir / "projects").mkdir(parents=True)
        (qdir / "commands").mkdir(parents=True)
        (qdir / "commands/mycmd.md").write_text("---\ndescription: 自定义技能\n---\nbody\n", encoding="utf-8")
        agents.save({"id": "qclaude", "name": "千问", "command": "qclaude", "dir": str(qdir), "color": "#615ced", "mark": "千"})

        sid = "44444444-4444-4444-4444-444444444444"
        folder = qdir / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", str(self.proj_cwd))
        p = folder / f"{sid}.jsonl"
        write_jsonl(p, [
            {"type": "user", "uuid": "qu1", "timestamp": "2026-12-26T09:00:00Z", "cwd": str(self.proj_cwd),
             "message": {"role": "user", "content": "千问你好 WRAPPER_SEARCH_TOKEN"}},
            {"type": "assistant", "uuid": "qa1", "timestamp": "2026-12-26T09:00:05Z", "cwd": str(self.proj_cwd),
             "message": {"id": "qmsg1", "role": "assistant", "model": "qwen3-coder-plus",
                         "usage": {"input_tokens": 500, "cache_creation_input_tokens": 100, "cache_read_input_tokens": 50, "output_tokens": 40},
                         "content": [{"type": "text", "text": "千问回复"}]}},
        ])

        # 1. listing 扫描套壳、不把套壳模型送给 usage.windows()、上限为 0
        with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})), \
             mock.patch.object(usage, "windows", return_value={}) as mwin, \
             mock.patch.object(usage, "models", return_value=[]):
            data = server.listing("")
        mwin.assert_called_once_with([])  # 绝不能传 qwen3-coder-plus
        qrow = next(r for r in data["rows"] if r["id"] == sid)
        self.assertEqual(qrow["kind"], "qclaude")
        self.assertEqual(qrow["ctx"], [650, 0])
        self.assertEqual(data["latest"]["qclaude"], "qwen3-coder-plus")

        # 2. web_new / new_term / say / side_chat 绝不带 --model，且用 qclaude 命令
        with mock.patch.object(server, "web_begin") as mwb:
            server.web_new(str(self.proj_cwd), "你好", True, model="opus", kind="qclaude")
            args = mwb.call_args[0][2]
            self.assertEqual(args[0], "qclaude")
            self.assertNotIn("--model", args)
            self.assertEqual(mwb.call_args.kwargs.get("kind"), "qclaude")

        with mock.patch.object(server, "osa") as mosa:
            server.new_term(str(self.proj_cwd), True, "opus", kind="qclaude")
            cmd_str = mosa.call_args[0][1]
            self.assertIn("qclaude", cmd_str)
            self.assertNotIn("--model", cmd_str)

        with mock.patch.object(server, "web_begin") as mwb:
            TEST_DATA.mkdir(parents=True, exist_ok=True)  # 别的测试会清掉它，单独跑也要有
            side_id = server.side_new(sid)
            server.say(side_id, "侧聊问千问", False)
            args = mwb.call_args[0][2]
            self.assertEqual(args[0], "qclaude")
            self.assertIn("--fork-session", args)
            self.assertNotIn("--model", args)
        side.drop(side_id)

        # 3. skills 按套壳目录取，不调 usage.commands()
        with mock.patch.object(usage, "commands", side_effect=AssertionError("不应调官方 commands")):
            sk = skills.listing(str(self.proj_cwd), "qclaude")
        self.assertTrue(any(x["name"] == "mycmd" and x["desc"] == "自定义技能" for x in sk))

        # 4. spend 记在 qclaude 名下
        spend.scan_sync()
        sq = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        qt = next(t for t in sq["tools"] if t["kind"] == "qclaude")
        self.assertEqual(qt["total"], {"fresh": 500, "write": 100, "cached": 50, "out": 40, "n": 1})

        # 5. 全文搜索命中套壳
        ft = server.fulltext_search("WRAPPER_SEARCH_TOKEN")
        self.assertIn(sid, ft["hits"])

        # 6. 删除到废纸篓；移除 agent 后废纸篓静默不显示、不报错、也不删文件；重新加回后可恢复
        with mock.patch.object(server, "running", return_value={}):
            server.delete(sid)
        self.assertFalse(p.exists())
        self.assertTrue((server.TRASH / sid / f"{sid}.jsonl").exists())
        agents.remove("qclaude")
        with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})), \
             mock.patch.object(usage, "windows", return_value={}), \
             mock.patch.object(usage, "models", return_value=[]):
            data_removed = server.listing("")
        self.assertEqual(data_removed["trash"], [])
        self.assertTrue((server.TRASH / sid / f"{sid}.jsonl").exists())  # 绝不能删
        # 重新加回并恢复
        agents.save({"id": "qclaude", "name": "千问", "command": "qclaude", "dir": str(qdir), "color": "#615ced", "mark": "千"})
        server.restore(sid)
        self.assertTrue(p.exists())

    def test_api_agents_auth_and_reject_running_remove(self):
        qdir = self.home / ".claude-qwen"
        qdir.mkdir()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        old_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()

        def req(method, path, body=None, tok=server.TOKEN):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            hdr = {"X-Token": tok} if tok is not None else {}
            payload = json.dumps(body).encode() if body is not None else None
            if payload is not None:
                hdr["Content-Type"] = "application/json"
            conn.request(method, path, body=payload, headers=hdr)
            r = conn.getresponse()
            raw = r.read().decode("utf-8")
            conn.close()
            return r.status, json.loads(raw)

        try:
            self.assertEqual(req("GET", "/api/agents", tok=None)[0], 403)
            self.assertEqual(req("POST", "/api/agents", {"do": "add"}, tok="bad")[0], 403)
            code, d = req("GET", "/api/agents")
            self.assertEqual(code, 200)
            self.assertEqual([a["id"] for a in d["agents"]], ["claude", "codex", "agy", "pi", "dsh"])

            code, d = req("POST", "/api/agents", {
                "do": "add", "id": "qclaude", "name": "千问", "command": "qclaude",
                "dir": str(qdir), "color": "#615ced", "mark": "千",
            })
            self.assertEqual(code, 200)
            self.assertEqual(d["agent"]["id"], "qclaude")

            # 有网页里运行的对话时拒绝移除
            fake_term = mock.Mock(kind="qclaude", alive=True)
            with mock.patch.object(term, "alive", return_value=[fake_term]):
                code, err = req("POST", "/api/agents", {"do": "remove", "id": "qclaude"})
                self.assertEqual(code, 400)
                self.assertIn("运行", err["error"])

            code, res = req("POST", "/api/agents", {"do": "remove", "id": "qclaude"})
            self.assertEqual(code, 200)
            self.assertIn("记录都还在", res["message"])
        finally:
            server.HOSTS = old_hosts
            httpd.shutdown()
            httpd.server_close()


class TestPiIntegration(unittest.TestCase):
    """pi 树解析、错误重试、压缩、图片、半行、状态、模型、去重计费、删除恢复。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="pi_test_", dir=TMP_BASE))
        self.orig = (pi.ROOT, pi.HOME, server.CACHE, server.TRASH, server.PROJECTS,
                     spend.DB, spend.CLAUDE_DIR, spend.TRASH_DIR, spend.CODEX_DIR, spend.AGY_DIR, spend.PI_DIR,
                     agents.FILE, agents.HOME)
        self.home = self.root / "home"
        self.pi_root = self.home / ".pi/agent"
        (self.pi_root / "sessions").mkdir(parents=True)
        self.cwd = self.home / "myproj"
        self.cwd.mkdir(parents=True)

        pi.HOME = self.home
        pi.ROOT = self.pi_root
        pi._store_cache["stamp"] = None
        pi._settings_cache["stamp"] = None
        agents.HOME = self.home
        agents.FILE = self.root / "agents.json"
        agents.invalidate()
        server.CACHE = self.root / "cache.json"
        server.TRASH = self.root / "trash"
        server.PROJECTS = self.home / ".claude/projects"
        spend.DB = self.root / "spend.db"
        spend.CLAUDE_DIR = self.home / ".claude/projects"
        spend.TRASH_DIR = self.root / "trash"
        spend.CODEX_DIR = self.home / ".codex"
        spend.AGY_DIR = self.home / ".gemini/antigravity-cli"
        spend.PI_DIR = self.pi_root
        spend.reset_state()
        with server.lock:
            server.cache.clear()
            server.pi_cache.clear()
        with server.chat_lock:
            server.chats.clear()
        server.wanted.clear()

    def tearDown(self):
        (pi.ROOT, pi.HOME, server.CACHE, server.TRASH, server.PROJECTS,
         spend.DB, spend.CLAUDE_DIR, spend.TRASH_DIR, spend.CODEX_DIR, spend.AGY_DIR, spend.PI_DIR,
         agents.FILE, agents.HOME) = self.orig
        pi._store_cache["stamp"] = None
        pi._settings_cache["stamp"] = None
        agents.invalidate()
        spend.reset_state()
        with server.lock:
            server.cache.clear()
            server.pi_cache.clear()
        server.wanted.clear()
        shutil.rmtree(self.root, ignore_errors=True)

    def _setup_models(self):
        # auth.json 含假密钥，断言 models() 绝不泄露
        (self.pi_root / "auth.json").write_text(json.dumps({
            "google-ai-ultra": {"accessToken": "PI_SECRET_ACCESS_TOKEN_XYZ"},
        }), encoding="utf-8")
        (self.pi_root / "models-store.json").write_text(json.dumps({
            "google-ai-ultra": {"models": [
                {"id": "gemini-4-neon", "name": "Gemini Neon", "contextWindow": 1048576},
                {"id": "gemini-4-hydrogen", "name": "Gemini Hydrogen", "contextWindow": 524288},
            ]},
            "unauthed-prov": {"models": [
                {"id": "secret-model", "name": "Unauthed", "contextWindow": 100000},
            ]},
        }), encoding="utf-8")
        (self.pi_root / "settings.json").write_text(json.dumps({
            "defaultProvider": "google-ai-ultra", "defaultModel": "gemini-4-hydrogen",
        }), encoding="utf-8")

    def test_pi_tree_branch_retry_compaction_image_halfline_and_status(self):
        self._setup_models()
        sid = "55555555-5555-5555-5555-555555555555"
        # 文件还没生成时 status 返回 busy
        self.assertEqual(pi.status(sid), "busy")

        sdir = self.pi_root / "sessions/--myproj--"
        sdir.mkdir(parents=True)
        fp = sdir / f"2026-12-26T10-00-00-000Z_{sid}.jsonl"
        png_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="

        records = [
            {"type": "session", "version": 3, "id": sid, "timestamp": "2026-12-26T10:00:00.000Z", "cwd": str(self.cwd)},
            {"type": "session_info", "id": "si1", "parentId": None, "timestamp": "2026-12-26T10:00:00.100Z", "name": "Pi 测试标题"},
            {"type": "message", "id": "sys1", "parentId": "si1", "timestamp": "2026-12-26T10:00:00.200Z",
             "message": {"role": "system", "content": "HUGE SYSTEM PROMPT"}},
            # 第 1 轮：带图 user -> 连续 2 次 error 后成功 toolUse -> toolResult -> 最终回复
            {"type": "message", "id": "u1", "parentId": "sys1", "timestamp": "2026-12-26T10:00:01.000Z",
             "message": {"role": "user", "content": [
                 {"type": "text", "text": "帮我看图 PI_SEARCH_KEY"},
                 {"type": "image", "mimeType": "image/png", "data": png_b64},
             ]}},
            {"type": "message", "id": "e1", "parentId": "u1", "timestamp": "2026-12-26T10:00:02.000Z",
             "message": {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": "transient 503"}},
            {"type": "message", "id": "a1", "parentId": "u1", "timestamp": "2026-12-26T10:00:03.000Z",
             "message": {"role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
                         "stopReason": "toolUse",
                         "usage": {"input": 1000, "cacheRead": 200, "cacheWrite": 50, "output": 80},
                         "content": [
                             {"type": "thinking", "thinking": "先读一下文件"},
                             {"type": "text", "text": "我去读文件"},
                             {"type": "toolCall", "id": "tc1", "name": "read", "arguments": {"path": str(self.cwd / "a.py")}},
                         ]}},
            {"type": "message", "id": "tr1", "parentId": "a1", "timestamp": "2026-12-26T10:00:04.000Z",
             "message": {"role": "toolResult", "toolCallId": "tc1", "toolName": "read",
                         "content": [{"type": "text", "text": "PI_TOOL_RESULT_SECRET"}], "isError": False}},
            {"type": "message", "id": "a2", "parentId": "tr1", "timestamp": "2026-12-26T10:00:05.000Z",
             "message": {"role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
                         "stopReason": "stop",
                         "usage": {"input": 1200, "cacheRead": 300, "cacheWrite": 0, "output": 100},
                         "content": [{"type": "text", "text": "分支一的回复"}]}},
            {"type": "compaction", "id": "cmp1", "parentId": "a2", "timestamp": "2026-12-26T10:00:06.000Z",
             "summary": "压缩摘要", "firstKeptEntryId": "a2", "tokensBefore": 1600},
            # 第 2 轮：连续出错且最终仍是错误 -> 只显示 1 条 note
            {"type": "message", "id": "u2", "parentId": "cmp1", "timestamp": "2026-12-26T10:00:07.000Z",
             "message": {"role": "user", "content": "第二轮出错"}},
            {"type": "message", "id": "e2", "parentId": "u2", "timestamp": "2026-12-26T10:00:08.000Z",
             "message": {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": "第一次失败"}},
            {"type": "message", "id": "e3", "parentId": "e2", "timestamp": "2026-12-26T10:00:09.000Z",
             "message": {"role": "assistant", "content": [], "stopReason": "error", "errorMessage": "最终失败原因：" + "X" * 250}},
            # parentId 为空的 custom 不能当叶子
            {"type": "custom", "id": "cust1", "parentId": None, "timestamp": "2026-12-26T10:00:10.000Z",
             "customType": "pi-web:side", "data": {}},
        ]
        # 末尾故意带半行
        half_line = json.dumps({"type": "message", "id": "u3", "parentId": "e3", "timestamp": "2026-12-26T10:00:11.000Z",
                                "message": {"role": "user", "content": "还没写完的半行"}}, ensure_ascii=False)
        fp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n" + half_line, encoding="utf-8")

        c = pi.PiChat(fp)
        c.update()
        ep1 = c.epoch
        # 验证图片偏移和读取
        u1_block = c.blocks[0]
        self.assertEqual(u1_block["k"], "user")
        self.assertEqual(len(u1_block["images"]), 1)
        mime, img_bytes = pi.image(sid, u1_block["images"][0][0], u1_block["images"][0][1])
        self.assertEqual(mime, "image/png")
        self.assertTrue(img_bytes.startswith(b"\x89PNG"))

        # 验证思考、工具映射、重试成功后无错误 note、压缩 note、最终连续失败只 1 条 note 且截断 200 字
        steps_block = c.blocks[1]
        self.assertEqual(steps_block["k"], "steps")
        self.assertEqual(steps_block["items"][0][0], "think")
        self.assertEqual(steps_block["items"][1][:2], ["text", "我去读文件"])
        self.assertEqual(steps_block["items"][2][:2], ["tool", "读取"])
        notes = [b["text"] for b in c.blocks if b["k"] == "note"]
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0], "前面的内容已压缩，对话从这里继续")
        self.assertTrue(notes[1].startswith("没有成功：最终失败原因："))
        self.assertEqual(len(notes[1]), len("没有成功：") + 200)
        # 半行未计入；status 应为 idle（因为最后完整消息是 assistant error）
        self.assertFalse(any("还没写完的半行" in (b.get("text") or "") for b in c.blocks))
        self.assertEqual(pi.status(sid), "idle")

        # 补上换行符，半行生效 -> status 变 busy
        with open(fp, "a", encoding="utf-8") as fh:
            fh.write("\n")
        c.update()
        self.assertEqual(c.epoch, ep1)
        self.assertTrue(any(b.get("text") == "还没写完的半行" for b in c.blocks))
        self.assertEqual(pi.status(sid), "busy")

        # 树分支切换：从 u1 另开一支 -> 必须给新 epoch，且分支一回复消失
        with open(fp, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "type": "message", "id": "b1", "parentId": "u1", "timestamp": "2026-12-26T10:01:00.000Z",
                "message": {"role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
                            "stopReason": "aborted", "content": [{"type": "text", "text": "分支二中途停了"}]},
            }, ensure_ascii=False) + "\n")
        c.update()
        self.assertNotEqual(c.epoch, ep1)
        texts = [b.get("text") for b in c.blocks]
        self.assertIn("分支二中途停了", texts)
        self.assertIn("你中断了这次执行", texts)
        self.assertNotIn("分支一的回复", texts)
        self.assertEqual(pi.status(sid), "idle")

    def test_pi_models_args_set_model_spend_dedup_and_delete_restore(self):
        self._setup_models()
        # models() 只返回已登录 provider，不泄露 auth.json 值
        ms = pi.models()
        self.assertNotIn("PI_SECRET_ACCESS_TOKEN_XYZ", json.dumps(ms))
        self.assertEqual([m["id"] for m in ms], ["google-ai-ultra/gemini-4-neon", "google-ai-ultra/gemini-4-hydrogen"])
        self.assertEqual(pi.default_model(), "google-ai-ultra/gemini-4-hydrogen")
        self.assertEqual(pi.context_window("google-ai-ultra/gemini-4-neon"), 1048576)
        self.assertEqual(pi.context_window("unknown/x"), 0)

        # args()
        self.assertEqual(
            pi.args("abc", True, "hello", "google-ai-ultra/gemini-4-neon", new=True),
            ["pi", "--session-id", "abc", "--approve", "--model", "google-ai-ultra/gemini-4-neon", "--", "hello"],
        )

        # 写两个文件（模拟分叉/复制），含 assistant + usage + compaction + 重复条目
        sid1 = "66666666-6666-6666-6666-666666666661"
        sid2 = "66666666-6666-6666-6666-666666666662"
        sdir = self.pi_root / "sessions/--myproj--"
        sdir.mkdir(parents=True)
        f1 = sdir / f"2026-12-26T10-00-00-000Z_{sid1}.jsonl"
        f2 = sdir / f"2026-12-26T10-05-00-000Z_{sid2}.jsonl"
        shared_a = {"type": "message", "id": "ent_a1", "parentId": "u1", "timestamp": "2026-12-26T10:00:05.000Z",
                    "message": {"role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-neon",
                                "stopReason": "stop", "content": [{"type": "text", "text": "好的"}],
                                "usage": {"input": 1000, "cacheWrite": 100, "cacheRead": 500, "output": 200}}}
        shared_u = {"type": "usage", "id": "ent_u1", "parentId": "ent_a1", "timestamp": "2026-12-26T10:00:06.000Z",
                    "kind": "cache_warm", "provider": "google-ai-ultra", "model": "gemini-4-neon",
                    "usage": {"input": 0, "cacheWrite": 50, "cacheRead": 300, "output": 0}}
        shared_c = {"type": "compaction", "id": "ent_c1", "parentId": "ent_u1", "timestamp": "2026-12-26T10:00:07.000Z",
                    "summary": "s", "firstKeptEntryId": "ent_a1", "tokensBefore": 1800,
                    "usage": {"input": 200, "cacheWrite": 0, "cacheRead": 100, "output": 50}}
        write_jsonl(f1, [
            {"type": "session", "version": 3, "id": sid1, "timestamp": "2026-12-26T10:00:00.000Z", "cwd": str(self.cwd)},
            {"type": "message", "id": "u1", "parentId": None, "timestamp": "2026-12-26T10:00:01.000Z",
             "message": {"role": "user", "content": "问题一 PI_FT_WORD"}},
            shared_a, shared_u, shared_c,
        ])
        # 分叉文件复制了完全一样的 shared_a，并新增一条新回复
        write_jsonl(f2, [
            {"type": "session", "version": 3, "id": sid2, "timestamp": "2026-12-26T10:05:00.000Z", "cwd": str(self.cwd), "parentSession": str(f1)},
            {"type": "message", "id": "u1", "parentId": None, "timestamp": "2026-12-26T10:00:01.000Z",
             "message": {"role": "user", "content": "问题一"}},
            shared_a,
            {"type": "message", "id": "ent_a2", "parentId": "ent_a1", "timestamp": "2026-12-26T10:05:10.000Z",
             "message": {"role": "assistant", "provider": "google-ai-ultra", "model": "gemini-4-hydrogen",
                         "stopReason": "stop", "content": [{"type": "text", "text": "分支回复"}],
                         "usage": {"input": 400, "cacheWrite": 0, "cacheRead": 0, "output": 60}}},
        ])

        # spend 去重计费
        spend.scan_sync()
        q = spend.query("all", now=int(spend._parse_ts("2026-12-26T12:00:00Z")))
        pt = next(t for t in q["tools"] if t["kind"] == "pi")
        # shared_a(1000,100,500,200) 只计一次 + shared_u(0,50,300,0) + shared_c(200,0,100,50) + ent_a2(400,0,0,60)
        self.assertEqual(pt["total"], {"fresh": 1600, "write": 150, "cached": 900, "out": 310, "n": 4})

        # listing + fulltext + export
        with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})), \
             mock.patch.object(usage, "windows", return_value={}), \
             mock.patch.object(usage, "models", return_value=[]):
            lst = server.listing("")
        prow = next(r for r in lst["rows"] if r["id"] == sid1)
        self.assertEqual(prow["kind"], "pi")
        self.assertEqual(prow["ctx"], [1800, 1048576])
        self.assertEqual(lst["pi_models"], ms)
        self.assertIn(sid1, server.fulltext_search("PI_FT_WORD")["hits"])
        exp = server.export_chat(sid1)
        self.assertIn("- 来源：pi", exp["text"])

        # set_model：未运行时存 wanted；网页空闲时停掉重开；忙时先记下
        msg = server.set_model(sid1, "google-ai-ultra/gemini-4-neon")
        self.assertEqual(msg, "下一句起生效")
        self.assertEqual(server.wanted[sid1], "google-ai-ultra/gemini-4-neon")
        with self.assertRaises(server.Fail):
            server.set_model(sid1, "bad/model")

        # 忙的时候也能选：不打断，先记下，下一句起生效
        fake_busy = mock.Mock(kind="pi", sid=sid1, cwd=str(self.cwd), skip=False, info=lambda: {"status": "busy"})
        with mock.patch.object(term, "of", return_value=fake_busy):
            self.assertEqual(server.set_model(sid1, "google-ai-ultra/gemini-4-hydrogen"), "这一轮不受影响，做完后下一句起生效")
        fake_busy.stop.assert_not_called()
        self.assertEqual(server.wanted[sid1], "google-ai-ultra/gemini-4-hydrogen")

        fake_idle = mock.Mock(kind="pi", sid=sid1, cwd=str(self.cwd), skip=True, info=lambda: {"status": "idle"})
        with mock.patch.object(term, "of", return_value=fake_idle), \
             mock.patch.object(server, "web_start") as mws:
            msg = server.set_model(sid1, "google-ai-ultra/gemini-4-hydrogen")
            self.assertEqual(msg, "已切换模型")
            fake_idle.stop.assert_called_once()
            self.assertIn("--model", mws.call_args[0][2])
            self.assertIn("google-ai-ultra/gemini-4-hydrogen", mws.call_args[0][2])
            self.assertIn("--approve", mws.call_args[0][2])
        # 记录里还没写新模型时，先按刚换的显示；记录一变就以记录为准
        old = server.pi_cache[sid1]["model"]
        self.assertEqual(server.model_now(sid1, {"model": old}), "google-ai-ultra/gemini-4-hydrogen")
        self.assertEqual(server.model_now(sid1, {"model": "别的"}), "别的")
        self.assertEqual(server.model_now(sid1, {"model": old}), old)

        # 删除、废纸篓里可见、恢复
        with mock.patch.object(pi, "running", return_value={}):
            self.assertEqual(server.delete(sid1), "已移到废纸篓")
        self.assertFalse(f1.exists())
        self.assertTrue((server.TRASH / sid1 / f"{sid1}.jsonl").exists())
        with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})), \
             mock.patch.object(usage, "windows", return_value={}), \
             mock.patch.object(usage, "models", return_value=[]):
            lst2 = server.listing("")
        self.assertTrue(any(r["id"] == sid1 and r["kind"] == "pi" for r in lst2["trash"]))
        # 废纸篓里也能读内容
        tr_chat = server.chat(sid1, "", 0)
        self.assertTrue(any(b.get("k") == "user" for b in tr_chat["blocks"]))
        # 恢复回原处
        self.assertEqual(server.restore(sid1), "已恢复")
        self.assertTrue(f1.exists())


class TestBehind(unittest.TestCase):
    """说完了但后台还有任务时，要知道在等哪几个。"""

    def test_background_tasks(self):
        c = server.Chat("/dev/null")
        def use(i, name, **inp):
            c.take({"type": "assistant", "uuid": "u" + i, "timestamp": "2026-12-26T14:00:00Z", "message": {"content": [{"type": "tool_use", "id": i, "name": name, "input": inp}]}}, 0)
        def back(i, text):
            c.take({"type": "user", "uuid": "r" + i, "timestamp": "2026-12-26T14:00:01Z", "message": {"content": [{"type": "tool_result", "tool_use_id": i, "content": text}]}}, 0)
        use("a", "Bash", command="sleep 9", description="等一会", run_in_background=True)
        back("a", "Command running in background with ID: aaa1. Output is being written to: /x")
        use("b", "Bash", command="make")
        back("b", "Command was moved to the background (ID: bbb2) so that a message can reach you")
        use("c", "Agent", description="查资料")
        back("c", [{"type": "text", "text": "Async agent launched successfully.\nagentId: ccc3 (internal)"}])
        use("d", "Bash", command="echo")
        back("d", "输出里提到 Command running in background with ID: ddd4")
        self.assertEqual([x[0] for x in c.doing()["bg"]], ["等一会", "make", "查资料"])
        c.take({"type": "user", "uuid": "n1", "origin": {"kind": "task-notification"}, "message": {"content": "<task-notification>\n<task-id>aaa1</task-id>\n<status>completed</status></task-notification>"}}, 0)
        use("e", "TaskStop", task_id="bbb2")
        self.assertEqual([x[0] for x in c.doing()["bg"]], ["查资料"])
        c.take({"type": "attachment", "uuid": "n2", "attachment": {"type": "queued_command", "commandMode": "task-notification", "prompt": "<task-notification><task-id>ccc3</task-id><status>failed</status></task-notification>"}}, 0)
        self.assertEqual(c.doing()["bg"], [])


class TestSharedListing(unittest.TestCase):
    def test_many_same_requests_compute_once(self):
        n, old = [], server.listing
        def slow(*a):
            n.append(a)
            time.sleep(.15)
            return {"rows": [], "n": len(n)}
        server.listing = slow
        try:
            ts = [threading.Thread(target=server.shared_listing, args=("", False, None, "")) for _ in range(40)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            self.assertLessEqual(len(n), 3)
            before = len(n)
            server.shared_listing("", False, None, "")  # 后来的请求必须重新算，不能拿旧的
            server.shared_listing("别的", False, None, "")
            self.assertEqual(len(n), before + 2)
        finally:
            server.listing = old


class TestLibrary(unittest.TestCase):
    """资料空间全流程与边界测试（使用独立假目录，不碰真实数据）。"""

    TINY_PNG = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02"
        b"\x08\x02\x00\x00\x00\xfd\xd4\x9as\x00\x00\x00\x14IDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x00\x06\x00\x02\x82\x1b\x99\xc5\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="lib_test_", dir=TMP_BASE))
        self.orig = (
            library.DB, library.APP_DIR, library.HOME, library.CLAUDE_DIR,
            library.CODEX_DIR, library.AGY_DIR, library.LIB_DIR, library.THUMB_DIR,
            library.PLACES_FILE, library.PURGE_DELAY, library.PI_DIR,
        )
        library.HOME = self.root
        library.APP_DIR = self.root / "app_self"
        library.APP_DIR.mkdir(parents=True, exist_ok=True)
        library.DB = library.APP_DIR / "library.db"
        library.CLAUDE_DIR = self.root / ".claude/projects"
        library.CODEX_DIR = self.root / ".codex"
        library.AGY_DIR = self.root / ".gemini/antigravity-cli"
        library.PI_DIR = self.root / ".pi/agent"
        library.LIB_DIR = library.APP_DIR / "library"
        library.THUMB_DIR = library.APP_DIR / "thumbs"
        library.PLACES_FILE = library.APP_DIR / "places.json"
        library.reset_state()

    def tearDown(self):
        (
            library.DB, library.APP_DIR, library.HOME, library.CLAUDE_DIR,
            library.CODEX_DIR, library.AGY_DIR, library.LIB_DIR, library.THUMB_DIR,
            library.PLACES_FILE, library.PURGE_DELAY, library.PI_DIR,
        ) = self.orig
        library.reset_state()
        shutil.rmtree(self.root, ignore_errors=True)

    def _iso(self, ts):
        from datetime import datetime, timezone
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _make_file(self, path, data=b"hello world"):
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def test_path_extraction_chinese_spaces_json_escape_and_tilde(self):
        # JSON 转义（\/ 和 \uXXXX）、中文、空格、~/、嵌套 JSON、shell 转义空格、同行多路径
        p1 = str(self.root / "我的 项目" / "报告 (终稿).pdf")
        p2 = "~/文档/测试 图 1.png"
        p3 = str(self.root / "dir a" / "sheet 2.xlsx")
        p4 = str(self.root / "dir b" / "slide.pptx")
        # 嵌套 JSON 字符串（模拟 Codex function_call.arguments）
        nested = json.dumps({"out": p1.replace("/", "\\/"), "img": p2}, ensure_ascii=True)
        rec = {
            "type": "assistant",
            "text": f"已保存 {p3} 和 {str(self.root / 'dir b' / 'slide.pptx').replace(' ', '\\ ')}，跳过 .md 文件 /tmp/readme.md",
            "arguments": nested,
            "cmd": f"open {self.root}/folder -o {p4}",
        }
        line = (json.dumps(rec, ensure_ascii=False) + "\n").encode("utf-8")
        got = library.extract_paths_from_line(line)
        self.assertIn(os.path.normpath(p1), got)
        self.assertIn(os.path.normpath(str(self.root / "文档" / "测试 图 1.png")), got)
        self.assertIn(os.path.normpath(p3), got)
        self.assertIn(os.path.normpath(p4), got)
        # .md 不在自动收集类型里
        self.assertNotIn("/tmp/readme.md", got)
        # 单行超过 4MB 跳过
        self.assertEqual(library.extract_paths_from_line(b"a" * (library.MAX_LINE_BYTES + 10)), set())

    def test_pi_and_wrapped_claude_sources(self):
        proj = self.root / "projX"
        a, b = self._make_file(proj / "pi.pdf", b"%PDF pi"), self._make_file(proj / "ds.xlsx", b"PK ds")
        bt = library._birth_ts(os.stat(a))
        sid1, sid2 = "aaaaaaaa-1111-1111-1111-111111111111", "bbbbbbbb-2222-2222-2222-222222222222"
        write_jsonl(library.PI_DIR / "sessions" / "--x--" / f"2026-12-26T10-00-00-000Z_{sid1}.jsonl", [
            {"type": "session", "id": sid1, "timestamp": self._iso(bt - 5), "cwd": str(proj)},
            {"type": "message", "timestamp": self._iso(bt + 1), "message": {"role": "assistant", "content": [{"type": "text", "text": f"写好了 {a}"}]}}])
        wrapped = self.root / ".claude-ds"
        write_jsonl(wrapped / "projects" / "x" / f"{sid2}.jsonl", [
            {"type": "user", "timestamp": self._iso(bt - 5), "cwd": str(proj), "message": {"content": "做表"}},
            {"type": "assistant", "timestamp": self._iso(bt + 1), "cwd": str(proj), "message": {"content": f"写好了 {b}"}}])
        with mock.patch.object(library.agents, "claude_roots", return_value=[("claude", self.root / ".claude"), ("ds", wrapped)]):
            library.scan_sync()
        got = {i["name"]: (i["kind"], i["sid"], i["cwd"]) for i in library.query(trigger=False)["items"]}
        self.assertEqual(got, {"pi.pdf": ("pi", sid1, "~/projX"), "ds.xlsx": ("ds", sid2, "~/projX")})

    def test_time_window_noise_exceptions_and_closest_owner(self):
        proj_a = self.root / "projA"
        proj_b = self.root / "projB"
        ok_pdf = self._make_file(proj_a / "report.pdf", b"%PDF-1.4 ok")
        empty_png = self._make_file(proj_a / "empty.png", b"")
        md_file = self._make_file(proj_a / "note.md", b"# md")
        # 噪音目录 + 管理台自身目录
        noise_nm = self._make_file(proj_a / "node_modules" / "a.png", self.TINY_PNG)
        noise_dot = self._make_file(proj_a / ".hidden" / "b.png", self.TINY_PNG)
        noise_lib = self._make_file(self.root / "Library" / "c.pdf", b"%PDF")
        noise_self = self._make_file(library.APP_DIR / "files" / "d.png", self.TINY_PNG)
        # 两个例外目录
        codex_img = self._make_file(library.CODEX_DIR / "generated_images" / "cx-1111" / "gen.png", self.TINY_PNG)
        agy_img = self._make_file(library.AGY_DIR / "brain" / "ag-1111" / "art.png", self.TINY_PNG)
        agy_sys = self._make_file(library.AGY_DIR / "brain" / "ag-1111" / ".system_generated" / "x.png", self.TINY_PNG)
        # 时间窗口外文件（把对话时间设在 1000 秒前，当前新建文件 birthtime 超出 +120s）
        out_of_win = self._make_file(proj_a / "outside.pdf", b"%PDF-1.4")

        bt = library._birth_ts(os.stat(ok_pdf))
        # 对话 A：时间最接近 ok_pdf 生成时间（差 2 秒）
        sid_a = "aaaaaaaa-1111-1111-1111-111111111111"
        sid_b = "bbbbbbbb-2222-2222-2222-222222222222"
        sid_old = "cccccccc-3333-3333-3333-333333333333"
        cdir = library.CLAUDE_DIR / "proj"
        write_jsonl(cdir / f"{sid_a}.jsonl", [
            {"type": "user", "timestamp": self._iso(bt - 10), "cwd": str(proj_a), "message": {"content": "做报告"}},
            {"type": "assistant", "timestamp": self._iso(bt + 2), "cwd": str(proj_a),
             "message": {"content": f"生成了 {ok_pdf} {empty_png} {md_file} {noise_nm} {noise_dot} {noise_lib} {noise_self}"}},
        ])
        # 对话 B：窗口也覆盖 bt，但提及时间晚 80 秒（应把 ok_pdf 归给 A，B 记为相关对话）
        write_jsonl(cdir / f"{sid_b}.jsonl", [
            {"type": "user", "timestamp": self._iso(bt - 5), "cwd": str(proj_b), "message": {"content": "看下报告"}},
            {"type": "assistant", "timestamp": self._iso(bt + 80), "cwd": str(proj_b),
             "message": {"content": f"引用了 {ok_pdf}"}},
        ])
        # 对话 C：时间窗口完全在 1000 秒前，不能收到刚刚生成的 outside.pdf
        write_jsonl(cdir / f"{sid_old}.jsonl", [
            {"type": "user", "timestamp": self._iso(bt - 2000), "cwd": str(proj_a), "message": {"content": "旧对话"}},
            {"type": "assistant", "timestamp": self._iso(bt - 1500), "cwd": str(proj_a),
             "message": {"content": f"提到了 {out_of_win}"}},
        ])
        # agy 对话引用 brain 下的 art.png 与 .system_generated/x.png
        write_jsonl(library.AGY_DIR / "brain" / "ag-1111" / agy.LOG, [
            {"type": "USER_INPUT", "created_at": self._iso(bt - 5), "content": "画图"},
            {"type": "PLANNER_RESPONSE", "created_at": self._iso(bt + 1), "content": f"图在 {agy_img} 和 {agy_sys}"},
        ])

        library.scan_sync()

        # 库文件权限必须为 0600
        self.assertEqual(os.stat(library.DB).st_mode & 0o777, 0o600)

        q_all = library.query(scrap=True, trigger=False)
        paths = {it["path"] for it in q_all["items"]}
        self.assertIn(os.path.realpath(ok_pdf), paths)
        self.assertIn(os.path.realpath(codex_img), paths)
        self.assertIn(os.path.realpath(agy_img), paths)
        for bad in (empty_png, md_file, noise_nm, noise_dot, noise_lib, noise_self, agy_sys, out_of_win):
            self.assertNotIn(os.path.realpath(bad), paths, f"不应自动收入 {bad}")

        # ok_pdf 归属更接近生成时间的对话 A，且 B 记在 file_sessions 里作为相关对话
        pdf_item = next(it for it in q_all["items"] if it["path"] == os.path.realpath(ok_pdf))
        self.assertEqual(pdf_item["sid"], sid_a)
        self.assertEqual(pdf_item["cwd"], "~/projA")
        conn = library._connect()
        try:
            rel_sids = {r[0] for r in conn.execute("SELECT sid FROM file_sessions WHERE file_id=?", (pdf_item["id"],))}
        finally:
            conn.close()
        self.assertEqual(rel_sids, {sid_a, sid_b})

        # agy brain 里的图片标为过程图 scrap=True，默认不显示，开启 scrap=True 显示
        agy_item = next(it for it in q_all["items"] if it["path"] == os.path.realpath(agy_img))
        self.assertTrue(agy_item["scrap"])
        q_default = library.query(scrap=False, trigger=False)
        self.assertNotIn(os.path.realpath(agy_img), {it["path"] for it in q_default["items"]})
        self.assertEqual(q_default["counts"]["scrap"], 1)

        # 原文件被删标 missing，又出现则恢复
        ok_pdf.unlink()
        library.scan_sync()
        q_miss = library.query(scrap=True, trigger=False)
        pdf_m = next(it for it in q_miss["items"] if it["path"] == os.path.realpath(ok_pdf))
        self.assertTrue(pdf_m["missing"])
        self._make_file(ok_pdf, b"%PDF-1.4 back")
        library.scan_sync()
        q_back = library.query(scrap=True, trigger=False)
        pdf_b = next(it for it in q_back["items"] if it["path"] == os.path.realpath(ok_pdf))
        self.assertFalse(pdf_b["missing"])

        # 自动收的文件被移出（hide）后，再次扫描也不会回来；原文件完好无损
        library.act({"do": "hide", "ids": [pdf_b["id"]]})
        self.assertTrue(ok_pdf.is_file())
        # 触发重扫（追加一条记录再次提到 ok_pdf）
        with open(cdir / f"{sid_a}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "assistant", "timestamp": self._iso(bt + 10), "cwd": str(proj_a),
                                 "message": {"content": f"再提一次 {ok_pdf}"}}) + "\n")
        library.scan_sync()
        self.assertNotIn(os.path.realpath(ok_pdf), {it["path"] for it in library.query(scrap=True, trigger=False)["items"]})
        # 撤销移出后恢复
        library.act({"do": "unhide", "ids": [pdf_b["id"]]})
        self.assertIn(os.path.realpath(ok_pdf), {it["path"] for it in library.query(scrap=True, trigger=False)["items"]})

        # 手动改项目（project）后重扫不被覆盖
        custom_proj = self.root / "customProj"
        custom_proj.mkdir(exist_ok=True)
        library.act({"do": "project", "ids": [pdf_b["id"]], "cwd": str(custom_proj)})
        library.scan_sync()
        pdf_p = next(it for it in library.query(scrap=True, trigger=False)["items"] if it["id"] == pdf_b["id"])
        self.assertEqual(pdf_p["cwd"], "~/customProj")

    def test_scrap_rules_name_temp_and_burst_over_12(self):
        proj = self.root / "projS"
        normal = self._make_file(proj / "poster.png", self.TINY_PNG)
        by_name = self._make_file(proj / "app_screenshot_1.png", self.TINY_PNG)
        by_cn_name = self._make_file(proj / "页面对比.jpg", self.TINY_PNG)
        doc_with_name = self._make_file(proj / "screenshot_report.pdf", b"%PDF-1.4")
        # 用独立子目录模拟系统临时目录
        tmp_dir = Path(tempfile.mkdtemp(prefix="ccdesk_lib_tmp_", dir=self.root))
        self.enterContext(mock.patch.object(library, "SCRAP_DIRS", (*library.SCRAP_DIRS, str(tmp_dir))))
        try:
            tmp_img = self._make_file(tmp_dir / "temp_out.png", self.TINY_PNG)
            # 同一对话同一目录生成 13 张图 -> 整批标 scrap
            burst_dir = proj / "frames"
            burst_imgs = [self._make_file(burst_dir / f"img_{i:02d}.png", self.TINY_PNG) for i in range(13)]
            bt = library._birth_ts(os.stat(normal))
            sid = "dddddddd-4444-4444-4444-444444444444"
            all_paths = [normal, by_name, by_cn_name, doc_with_name, tmp_img, *burst_imgs]
            write_jsonl(library.CLAUDE_DIR / "p" / f"{sid}.jsonl", [
                {"type": "user", "timestamp": self._iso(bt - 5), "cwd": str(proj), "message": {"content": "生成"}},
                {"type": "assistant", "timestamp": self._iso(bt + 1), "cwd": str(proj),
                 "message": {"content": " ".join(str(p) for p in all_paths)}},
            ])
            library.scan_sync()
            q = library.query(scrap=True, trigger=False)
            by_p = {it["path"]: it for it in q["items"]}
            self.assertFalse(by_p[os.path.realpath(normal)]["scrap"])
            self.assertFalse(by_p[os.path.realpath(doc_with_name)]["scrap"])  # PDF 不是图片/视频
            self.assertTrue(by_p[os.path.realpath(by_name)]["scrap"])
            self.assertTrue(by_p[os.path.realpath(by_cn_name)]["scrap"])
            self.assertTrue(by_p[os.path.realpath(tmp_img)]["scrap"])
            for bi in burst_imgs:
                self.assertTrue(by_p[os.path.realpath(bi)]["scrap"])
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_incremental_append_and_truncation_reset(self):
        proj = self.root / "projInc"
        f1 = self._make_file(proj / "first.png", self.TINY_PNG)
        f2 = self._make_file(proj / "second.png", self.TINY_PNG)
        f3 = self._make_file(proj / "third.png", self.TINY_PNG)
        bt = library._birth_ts(os.stat(f1))
        sid = "eeeeeeee-5555-5555-5555-555555555555"
        log = library.CLAUDE_DIR / "p" / f"{sid}.jsonl"
        write_jsonl(log, [
            {"type": "user", "timestamp": self._iso(bt - 5), "cwd": str(proj), "message": {"content": "1"}},
            {"type": "assistant", "timestamp": self._iso(bt + 1), "cwd": str(proj), "message": {"content": str(f1)}},
        ])
        library.scan_sync()
        q1 = library.query(trigger=False)
        self.assertEqual({it["name"] for it in q1["items"]}, {"first.png"})

        # 追加一行 -> 增量扫入 second.png
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"type": "assistant", "timestamp": self._iso(bt + 5), "cwd": str(proj), "message": {"content": str(f2)}}) + "\n")
        library.scan_sync()
        q2 = library.query(trigger=False)
        self.assertEqual({it["name"] for it in q2["items"]}, {"first.png", "second.png"})

        # 文件截断（变小）-> 从头重读，能扫到 third.png
        write_jsonl(log, [
            {"type": "assistant", "timestamp": self._iso(bt + 2), "cwd": str(proj), "message": {"content": str(f3)}},
        ])
        library.scan_sync()
        q3 = library.query(trigger=False)
        self.assertIn("third.png", {it["name"] for it in q3["items"]})

    def test_project_inference_temp_copy_hide_undo_and_sets(self):
        # 公共目录应被排除，最深已知项目胜出
        deep_proj = self.root / "work" / "subproj"
        shallow_proj = self.root / "work"
        desktop = self.root / "Desktop"
        f_deep = self._make_file(deep_proj / "out" / "chart.png", self.TINY_PNG)
        f_desk = self._make_file(desktop / "loose.md", b"# manual md")
        folder_only = self.root / "some_folder"
        folder_only.mkdir(parents=True, exist_ok=True)
        library.PLACES_FILE.write_text(json.dumps([str(shallow_proj), str(desktop), str(self.root)]), encoding="utf-8")

        # 手动添加 .md 允许；添加文件夹报错
        with self.assertRaises(library.Problem):
            library.act({"do": "add", "paths": [str(folder_only)]})

        res_deep = library.act({"do": "add", "paths": [str(f_deep)]}, known_dirs=[str(shallow_proj), str(deep_proj), str(desktop)])
        res_desk = library.act({"do": "add", "paths": [str(f_desk)]}, known_dirs=[str(shallow_proj), str(deep_proj), str(desktop)])
        q = library.query(trigger=False)
        by_id = {it["id"]: it for it in q["items"]}
        self.assertEqual(by_id[res_deep["ids"][0]]["cwd"], "~/work/subproj")
        self.assertTrue(by_id[res_deep["ids"][0]]["mine"])
        self.assertEqual(by_id[res_desk["ids"][0]]["cwd"], "")  # 桌面被排除 -> 未归类
        self.assertEqual(by_id[res_desk["ids"][0]]["type"], "other")

        # 手动添加临时目录里的文件会复制到 HERE/library/ 且保留原路径
        tmp_dir = Path(tempfile.mkdtemp(prefix="ccdesk_lib_add_", dir=self.root))
        self.enterContext(mock.patch.object(library, "SCRAP_DIRS", (*library.SCRAP_DIRS, str(tmp_dir))))
        try:
            tmp_src = self._make_file(tmp_dir / "grab.png", self.TINY_PNG)
            res_tmp = library.act({"do": "add", "paths": [str(tmp_src)]})
            tmp_id = res_tmp["ids"][0]
            it_tmp = next(it for it in library.query(trigger=False)["items"] if it["id"] == tmp_id)
            self.assertTrue(it_tmp["path"].startswith(os.path.realpath(str(library.LIB_DIR))))
            self.assertTrue(os.path.isfile(it_tmp["path"]))
            self.assertTrue(tmp_src.is_file())

            # 合集：新建、多对多、改名、删合集不影响文件
            s1 = library.act({"do": "set-new", "name": "交付物"})["set"]
            s2 = library.act({"do": "set-new", "name": "精选"})["set"]
            library.act({"do": "set-add", "set": s1["id"], "ids": [res_deep["ids"][0], tmp_id]})
            library.act({"do": "set-add", "set": s2["id"], "ids": [tmp_id]})
            q_s1 = library.query(set_id=s1["id"], trigger=False)
            self.assertEqual({it["id"] for it in q_s1["items"]}, {res_deep["ids"][0], tmp_id})
            library.act({"do": "set-rename", "set": s1["id"], "name": "最终交付"})
            self.assertTrue(any(s["name"] == "最终交付" for s in library.query(trigger=False)["sets"]))
            library.act({"do": "set-drop", "set": s2["id"]})
            # 删合集后文件仍在
            self.assertIn(tmp_id, {it["id"] for it in library.query(trigger=False)["items"]})

            # 移出：不动用户原文件；撤销立即恢复
            deep_id = res_deep["ids"][0]
            library.act({"do": "hide", "ids": [deep_id, tmp_id]})
            self.assertNotIn(deep_id, {it["id"] for it in library.query(trigger=False)["items"]})
            self.assertTrue(f_deep.is_file())
            self.assertTrue(tmp_src.is_file())
            self.assertTrue(os.path.isfile(it_tmp["path"]))  # 10 分钟撤销期内副本还在
            library.act({"do": "unhide", "ids": [deep_id, tmp_id]})
            self.assertIn(deep_id, {it["id"] for it in library.query(trigger=False)["items"]})
            self.assertIn(tmp_id, {it["id"] for it in library.query(trigger=False)["items"]})

            # 再次移出并模拟 10 分钟后清理：副本调用 /usr/bin/trash，绝不碰用户原文件
            library.act({"do": "hide", "ids": [deep_id, tmp_id]})
            trashed = []
            def fake_trash(cmd, **kw):
                trashed.append(cmd)
                os.unlink(cmd[-1])
                return mock.Mock(returncode=0, stdout="", stderr="")
            with mock.patch.object(library.subprocess, "run", side_effect=fake_trash):
                purged = library.purge_hidden(now=time.time() + library.PURGE_DELAY + 5)
            self.assertEqual(purged, 2)
            self.assertEqual(len(trashed), 1)
            self.assertEqual(trashed[0][0], "/usr/bin/trash")
            self.assertEqual(trashed[0][1], it_tmp["path"])
            self.assertTrue(f_deep.is_file())
            self.assertTrue(tmp_src.is_file())
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_api_lib_and_thumb_security_and_html_skip(self):
        proj = self.root / "projApi"
        img = self._make_file(proj / "ok.png", self.TINY_PNG)
        page = self._make_file(proj / "demo.html", b"<html><script>alert(1)</script></html>")
        img_id = library.act({"do": "add", "paths": [str(img)]})["ids"][0]
        html_id = library.act({"do": "add", "paths": [str(page)]})["ids"][0]

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        old_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            def req(method, path, body=None, token=server.TOKEN):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                hdr = {}
                if token is not None:
                    hdr["X-Token"] = token
                payload = None
                if body is not None:
                    payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
                    hdr["Content-Type"] = "application/json"
                conn.request(method, path, body=payload, headers=hdr)
                resp = conn.getresponse()
                raw = resp.read()
                ctype = resp.getheader("Content-Type", "")
                conn.close()
                return resp.status, ctype, raw

            # 无令牌返回 403
            self.assertEqual(req("GET", "/api/lib?noscan=1", token=None)[0], 403)
            self.assertEqual(req("POST", "/api/lib", {"do": "star", "ids": [img_id]}, token=None)[0], 403)
            self.assertEqual(req("GET", f"/lib-thumb/{img_id}", token=None)[0], 403)

            # GET /api/lib 正常返回结构
            code, _, raw = req("GET", "/api/lib?noscan=1")
            self.assertEqual(code, 200)
            data = json.loads(raw)
            for k in ("items", "total", "counts", "projects", "sets", "scan"):
                self.assertIn(k, data)
            self.assertEqual(data["total"], 2)

            # 缩略图：只认库内数字 id，绝不接受路径；且只认 THUMB，不认主令牌 TOKEN
            self.assertEqual(req("GET", f"/lib-thumb/{img_id}?token={server.TOKEN}", token=None)[0], 403)
            self.assertEqual(req("GET", f"/lib-thumb/{quote(str(img))}?token={server.THUMB}", token=None)[0], 404)
            self.assertEqual(req("GET", f"/lib-thumb/../etc/passwd?token={server.THUMB}", token=None)[0], 404)
            self.assertEqual(req("GET", f"/lib-thumb/999999?token={server.THUMB}", token=None)[0], 404)

            # HTML 不生成缩略图（绝不调用 qlmanage），直接返回 404
            with mock.patch.object(library.subprocess, "run") as mrun:
                self.assertEqual(req("GET", f"/lib-thumb/{html_id}?token={server.THUMB}", token=None)[0], 404)
                mrun.assert_not_called()

            # 正常图片通过 query THUMB 取缩略图，且缓存目录为 0700
            code, ctype, data_bytes = req("GET", f"/lib-thumb/{img_id}?v=1&token={server.THUMB}", token=None)
            self.assertEqual(code, 200)
            self.assertIn(ctype, ("image/png", "image/jpeg"))
            self.assertGreater(len(data_bytes), 0)
            self.assertEqual(os.stat(library.THUMB_DIR).st_mode & 0o777, 0o700)

            # 缩略图生成失败后记住 10 分钟，不反复调用子进程
            bad_doc = self._make_file(proj / "broken.pdf", b"not a pdf")
            bad_id = library.act({"do": "add", "paths": [str(bad_doc)]})["ids"][0]
            with mock.patch.object(library.subprocess, "run", return_value=mock.Mock(returncode=1)) as mrun:
                self.assertEqual(req("GET", f"/lib-thumb/{bad_id}?token={server.THUMB}", token=None)[0], 404)
                self.assertEqual(mrun.call_count, 1)
                self.assertEqual(req("GET", f"/lib-thumb/{bad_id}?token={server.THUMB}", token=None)[0], 404)
                self.assertEqual(mrun.call_count, 1)  # 命中失败缓存，不再调用

            # 从对话里手动添加文件时，归类为该对话的 cwd
            note = self._make_file(self.root / "elsewhere" / "brief.md", b"# brief")
            with mock.patch.object(server, "lib_session_info", return_value={"kind": "claude", "cwd": str(proj)}):
                code, _, raw = req("POST", "/api/lib", {"do": "add", "paths": [str(note)], "sid": CLAUDE_SID})
            self.assertEqual(code, 200)
            nid = json.loads(raw)["ids"][0]
            it_n = next(it for it in library.query(trigger=False)["items"] if it["id"] == nid)
            self.assertEqual(it_n["sid"], CLAUDE_SID)
            self.assertEqual(it_n["kind"], "claude")
            self.assertEqual(it_n["cwd"], "~/projApi")

            # 按关键词搜索文件名、项目、来源对话标题
            with mock.patch.object(server, "lib_titles", return_value={CLAUDE_SID: "季度汇报材料"}):
                code, _, raw = req("GET", "/api/lib?noscan=1&q=" + quote("季度汇报"))
                self.assertEqual(code, 200)
                dq = json.loads(raw)
                self.assertEqual([x["id"] for x in dq["items"]], [nid])

            # 收藏 / 取消收藏
            self.assertEqual(req("POST", "/api/lib", {"do": "unstar", "ids": [nid]})[0], 200)
            self.assertFalse(next(it for it in library.query(trigger=False)["items"] if it["id"] == nid)["mine"])
            self.assertEqual(req("POST", "/api/lib", {"do": "star", "ids": [nid]})[0], 200)
            self.assertTrue(next(it for it in library.query(trigger=False)["items"] if it["id"] == nid)["mine"])
        finally:
            server.HOSTS = old_hosts
            httpd.shutdown()
            httpd.server_close()

    def test_covers_priority_projects_sets_and_recent(self):
        proj_a = self.root / "projAlpha"
        proj_b = self.root / "projBeta"
        # projAlpha: 1 个较新 html、1 个较新 zip、1 个缺失 png、3 个有效有缩略图文件（pdf/xlsx/png）、1 个更旧 mp4
        f_png = self._make_file(proj_a / "a1.png", self.TINY_PNG)
        f_pdf = self._make_file(proj_a / "a2.pdf", b"%PDF-1.4")
        f_xlsx = self._make_file(proj_a / "a3.xlsx", b"PK\x03\x04xlsx")
        f_mp4 = self._make_file(proj_a / "a0.mp4", b"\x00\x00\x00\x18ftypmp42")
        f_html = self._make_file(proj_a / "page.html", b"<h1>hi</h1>")
        f_zip = self._make_file(proj_a / "bundle.zip", b"PK\x03\x04zip")
        f_miss = self._make_file(proj_a / "gone.png", self.TINY_PNG)
        # projBeta: 1 个最新 png + 1 个 svg（无缩略图）
        f_b_svg = self._make_file(proj_b / "logo.svg", b"<svg/>")
        f_b_png = self._make_file(proj_b / "hero.png", self.TINY_PNG)
        # 未归类文件
        f_loose = self._make_file(self.root / "Desktop" / "loose.png", self.TINY_PNG)

        ids = {}
        for key, path, cwd in [
            ("a_mp4", f_mp4, str(proj_a)),
            ("a_png", f_png, str(proj_a)),
            ("a_pdf", f_pdf, str(proj_a)),
            ("a_xlsx", f_xlsx, str(proj_a)),
            ("a_html", f_html, str(proj_a)),
            ("a_zip", f_zip, str(proj_a)),
            ("a_miss", f_miss, str(proj_a)),
            ("b_svg", f_b_svg, str(proj_b)),
            ("b_png", f_b_png, str(proj_b)),
            ("loose", f_loose, ""),
        ]:
            ids[key] = library.act({"do": "add", "paths": [str(path)], "cwd": cwd})["ids"][0]

        # 设置明确的时间戳与 missing 状态，验证封面优先级与最近生成跨项目排序
        base_ts = 1_700_000_000
        ts_map = {
            "a_mp4": base_ts + 10,
            "a_png": base_ts + 20,
            "a_pdf": base_ts + 30,
            "a_xlsx": base_ts + 40,
            "a_html": base_ts + 90,   # 比有缩略图的更新，但不应抢封面
            "a_zip": base_ts + 95,    # 同上
            "a_miss": base_ts + 100,  # missing 不应抢封面
            "b_svg": base_ts + 80,
            "b_png": base_ts + 85,    # 第二新的正常文件（在 projBeta）
            "loose": base_ts + 50,
        }
        conn = library._connect()
        try:
            for k, t in ts_map.items():
                conn.execute("UPDATE files SET ts=?, mtime=? WHERE id=?", (t, t, ids[k]))
            conn.execute("UPDATE files SET missing=1 WHERE id=?", (ids["a_miss"],))
            conn.commit()
        finally:
            conn.close()

        # 合集：s1 含 html + png + pdf + xlsx；s2 为空合集
        s1 = library.act({"do": "set-new", "name": "精选"})["set"]
        s2 = library.act({"do": "set-new", "name": "空合集"})["set"]
        library.act({"do": "set-add", "set": s1["id"], "ids": [ids["a_html"], ids["a_png"], ids["a_pdf"], ids["a_xlsx"]]})

        q = library.query(trigger=False)
        # 项目顺序：projAlpha (max_ts=100) -> projBeta (85) -> 未归类 (50, 永远最后)
        self.assertEqual([p["name"] for p in q["projects"]], ["projAlpha", "projBeta", "未归类"])
        pa = q["projects"][0]
        self.assertEqual(pa["n"], 7)
        self.assertEqual(pa["ts"], base_ts + 100)
        # projAlpha 前 3 张封面应优先选未缺失的有缩略图文件，并按时间新旧：a_xlsx(40), a_pdf(30), a_png(20)
        self.assertEqual([c["id"] for c in pa["covers"]], [ids["a_xlsx"], ids["a_pdf"], ids["a_png"]])
        for c in pa["covers"]:
            self.assertEqual(set(c.keys()), {"id", "ext", "type", "mtime", "missing"})

        # projBeta: b_png 有缩略图排第一，b_svg 无缩略图排第二
        pb = q["projects"][1]
        self.assertEqual([c["id"] for c in pb["covers"]], [ids["b_png"], ids["b_svg"]])

        # sets 也带 ts 和 covers，且空合集保留
        by_set = {s["id"]: s for s in q["sets"]}
        self.assertEqual(by_set[s1["id"]]["n"], 4)
        self.assertEqual(by_set[s1["id"]]["ts"], base_ts + 90)
        self.assertEqual([c["id"] for c in by_set[s1["id"]]["covers"]], [ids["a_xlsx"], ids["a_pdf"], ids["a_png"]])
        self.assertEqual(by_set[s2["id"]]["n"], 0)
        self.assertEqual(by_set[s2["id"]]["covers"], [])

        # recent 按全局最新排序（包含 projBeta 的 b_png，不局限于第一个项目）
        recent_ids = [x["id"] for x in q["recent"][:5]]
        self.assertEqual(recent_ids, [ids["a_miss"], ids["a_zip"], ids["a_html"], ids["b_png"], ids["b_svg"]])

        # 按标签筛选（image）同时更新 projects、sets 的数量与封面
        q_img = library.query(tab="image", trigger=False)
        self.assertEqual({p["name"]: p["n"] for p in q_img["projects"]}, {"projAlpha": 2, "projBeta": 2, "未归类": 1})
        self.assertEqual(next(s for s in q_img["sets"] if s["id"] == s1["id"])["n"], 1)

        # per_project=5 限制每个项目最多返回 5 条，但 total 仍是真实总数 10
        q_per = library.query(per_project=5, trigger=False)
        self.assertEqual(q_per["total"], 10)
        alpha_items = [x for x in q_per["items"] if x["cwd"] == "~/projAlpha"]
        self.assertEqual(len(alpha_items), 5)

    def test_web_code_rules_and_cleanup_preserves_protected(self):
        # 1. git 仓库（目录 .git）及子目录里的 html
        git_repo = self.root / "myrepo"
        (git_repo / ".git").mkdir(parents=True, exist_ok=True)
        html_git = self._make_file(git_repo / "sub" / "index.html", b"<html>git</html>")
        # 2. git worktree（文件 .git）里的 html
        wt_repo = self.root / "mywt"
        wt_repo.mkdir(parents=True, exist_ok=True)
        (wt_repo / ".git").write_text("gitdir: /tmp/x\n", encoding="utf-8")
        html_wt = self._make_file(wt_repo / "app.html", b"<html>wt</html>")
        # 3. 路径含 /src/ /assets/ /dist/ /public/ /templates/ /www/
        code_htmls = [
            self._make_file(self.root / "proj" / seg / "page.html", b"<html>code</html>")
            for seg in ("src", "assets", "dist", "public", "templates", "www")
        ]
        # 4. 独立产出的 html（无 .git，无代码目录段）-> 应正常自动收
        ok_html = self._make_file(self.root / "deliverables" / "deck.html", b"<html>ok</html>")

        # 5. 已收的网页代码文件保护测试（普通自动 -> 清掉；手动/收藏/在合集 -> 保留）
        old_plain = self._make_file(git_repo / "old_plain.html", b"<html>1</html>")
        old_star = self._make_file(git_repo / "old_star.html", b"<html>2</html>")
        old_in_set = self._make_file(git_repo / "old_set.html", b"<html>3</html>")
        old_manual = self._make_file(git_repo / "old_manual.html", b"<html>4</html>")

        bt = library._birth_ts(os.stat(ok_html))
        sid = "11111111-aaaa-bbbb-cccc-111111111111"
        mentioned = [html_git, html_wt, *code_htmls, ok_html]
        write_jsonl(library.CLAUDE_DIR / "p" / f"{sid}.jsonl", [
            {"type": "user", "timestamp": self._iso(bt - 5), "cwd": str(self.root / "deliverables"), "message": {"content": "生成网页"}},
            {"type": "assistant", "timestamp": self._iso(bt + 1), "cwd": str(self.root / "deliverables"),
             "message": {"content": " ".join(str(p) for p in mentioned)}},
        ])

        # 预先写入 3 条自动网页代码记录（模拟第一轮已收）+ 1 条手动记录
        s_keep = library.act({"do": "set-new", "name": "保留合集"})["set"]
        manual_id = library.act({"do": "add", "paths": [str(old_manual)]})["ids"][0]
        conn = library._connect()
        try:
            now_ts = int(time.time())
            def ins_auto(p, mine=0):
                rp = os.path.realpath(p)
                st = os.stat(rp)
                cur = conn.execute(
                    "INSERT INTO files(path, dir, orig_path, copied, name, ext, type, size, mtime, mtime_ns, ts, "
                    "cwd, cwd_manual, sid, kind, mine, manual, scrap, missing, hidden, hidden_at, added_at) "
                    "VALUES (?,?,'',0,?,'html','web',?,?,?,?,?,0,?,'claude',?,0,0,0,0,0,?)",
                    (rp, os.path.dirname(rp), os.path.basename(rp), st.st_size, int(st.st_mtime),
                     st.st_mtime_ns, int(bt), str(git_repo), sid, mine, now_ts),
                )
                return cur.lastrowid
            id_plain = ins_auto(old_plain, mine=0)
            id_star = ins_auto(old_star, mine=1)
            id_set = ins_auto(old_in_set, mine=0)
            conn.execute("INSERT INTO set_items(set_id, file_id, added_at) VALUES (?,?,?)", (s_keep["id"], id_set, now_ts))
            conn.commit()
        finally:
            conn.close()

        library.scan_sync()
        q = library.query(scrap=True, trigger=False)
        got_paths = {it["path"] for it in q["items"]}

        # 新扫描：仅 ok_html 被自动收，其余 git/代码目录 html 均不收
        self.assertIn(os.path.realpath(ok_html), got_paths)
        for bad in (html_git, html_wt, *code_htmls):
            self.assertNotIn(os.path.realpath(bad), got_paths, f"不应自动收 {bad}")

        # 清理检查：plain 被清掉，star / set / manual 全部保留
        self.assertNotIn(os.path.realpath(old_plain), got_paths)
        self.assertIn(os.path.realpath(old_star), got_paths)
        self.assertIn(os.path.realpath(old_in_set), got_paths)
        self.assertIn(os.path.realpath(old_manual), got_paths)
        self.assertEqual(manual_id, next(it["id"] for it in q["items"] if it["path"] == os.path.realpath(old_manual)))

    def test_agy_scratch_scrap_and_rules_version_recompute(self):
        brain_sid = "ag-scratch-0001"
        brain_dir = library.AGY_DIR / "brain" / brain_sid
        sc_pdf = self._make_file(brain_dir / "scratch" / "temp_doc.pdf", b"%PDF-1.4")
        sc_html = self._make_file(brain_dir / "scratch" / "sub" / "preview.html", b"<html>p</html>")
        sc_xlsx = self._make_file(brain_dir / "scratch" / "data.xlsx", b"PK\x03\x04")
        sc_zip = self._make_file(brain_dir / "scratch" / "pack.zip", b"PK\x03\x04")
        art_pdf = self._make_file(brain_dir / "final_report.pdf", b"%PDF-1.4")
        # 额外造一个带 .git 的旧网页文件 + 保护状态文件
        git_dir = self.root / "repo_v1"
        (git_dir / ".git").mkdir(parents=True, exist_ok=True)
        old_web = self._make_file(git_dir / "index.html", b"<html>v1</html>")
        keep_pdf = self._make_file(self.root / "work" / "keep.pdf", b"%PDF-1.4")
        hidden_pdf = self._make_file(self.root / "work" / "hid.pdf", b"%PDF-1.4")
        custom_proj = self.root / "custom_dir"
        custom_proj.mkdir(parents=True, exist_ok=True)

        bt = library._birth_ts(os.stat(sc_pdf))
        write_jsonl(brain_dir / agy.LOG, [
            {"type": "USER_INPUT", "created_at": self._iso(bt - 5), "content": "整理"},
            {"type": "PLANNER_RESPONSE", "created_at": self._iso(bt + 1),
             "content": " ".join(str(p) for p in (sc_pdf, sc_html, sc_xlsx, sc_zip, art_pdf))},
        ])
        library.scan_sync()

        # agy brain/scratch/ 下的所有类型都标为 scrap=True；brain 根目录下的非图片文档不标 scrap
        q_all = library.query(scrap=True, trigger=False)
        by_p = {it["path"]: it for it in q_all["items"]}
        for sp in (sc_pdf, sc_html, sc_xlsx, sc_zip):
            self.assertTrue(by_p[os.path.realpath(sp)]["scrap"], f"scratch 下应为过程文件：{sp}")
        self.assertFalse(by_p[os.path.realpath(art_pdf)]["scrap"])

        # 模拟旧版本数据库（rules_version=1）：scratch/pdf 曾是 scrap=0、存在旧 web 代码、且用户有 mine/hidden/合集/改过的项目
        s1 = library.act({"do": "set-new", "name": "重要文档"})["set"]
        conn = library._connect()
        try:
            now_ts = int(time.time())
            conn.execute("UPDATE files SET scrap=0 WHERE path=?", (os.path.realpath(sc_pdf),))
            # 插入一条旧版自动网页代码
            rp_w = os.path.realpath(old_web)
            st_w = os.stat(rp_w)
            conn.execute(
                "INSERT INTO files(path, dir, orig_path, copied, name, ext, type, size, mtime, mtime_ns, ts, "
                "cwd, cwd_manual, sid, kind, mine, manual, scrap, missing, hidden, hidden_at, added_at) "
                "VALUES (?,?,'',0,'index.html','html','web',?,?,?,?,?,0,'s1','claude',0,0,0,0,0,0,?)",
                (rp_w, os.path.dirname(rp_w), st_w.st_size, int(st_w.st_mtime), st_w.st_mtime_ns, int(bt), str(git_dir), now_ts),
            )
            # 插入一条带 mine=1 + cwd_manual=1 + 合集的文件，以及一条 hidden=1 的文件
            rp_k = os.path.realpath(keep_pdf)
            st_k = os.stat(rp_k)
            cur = conn.execute(
                "INSERT INTO files(path, dir, orig_path, copied, name, ext, type, size, mtime, mtime_ns, ts, "
                "cwd, cwd_manual, sid, kind, mine, manual, scrap, missing, hidden, hidden_at, added_at) "
                "VALUES (?,?,'',0,'keep.pdf','pdf','doc',?,?,?,?,?,1,'s1','claude',1,0,0,0,0,0,?)",
                (rp_k, os.path.dirname(rp_k), st_k.st_size, int(st_k.st_mtime), st_k.st_mtime_ns, int(bt), str(custom_proj), now_ts),
            )
            kid = cur.lastrowid
            conn.execute("INSERT INTO set_items(set_id, file_id, added_at) VALUES (?,?,?)", (s1["id"], kid, now_ts))
            rp_h = os.path.realpath(hidden_pdf)
            st_h = os.stat(rp_h)
            conn.execute(
                "INSERT INTO files(path, dir, orig_path, copied, name, ext, type, size, mtime, mtime_ns, ts, "
                "cwd, cwd_manual, sid, kind, mine, manual, scrap, missing, hidden, hidden_at, added_at) "
                "VALUES (?,?,'',0,'hid.pdf','pdf','doc',?,?,?,?,?,0,'s1','claude',0,0,0,0,1,?,?)",
                (rp_h, os.path.dirname(rp_h), st_h.st_size, int(st_h.st_mtime), st_h.st_mtime_ns, int(bt), str(self.root / "work"), now_ts, now_ts),
            )
            # 把版本号回拨到 1
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('rules_version', '1')")
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('scan_rules_version', '1')")
            conn.commit()
        finally:
            conn.close()

        # 无需手动操作，query() 自动发现版本变化并立即重算
        q_after = library.query(scrap=True, trigger=False)
        by_after = {it["path"]: it for it in q_after["items"]}
        self.assertTrue(by_after[os.path.realpath(sc_pdf)]["scrap"])
        self.assertNotIn(os.path.realpath(old_web), by_after)
        # mine / 合集 / 改过的项目 / hidden 全都完好保留
        k_item = by_after[os.path.realpath(keep_pdf)]
        self.assertTrue(k_item["mine"])
        self.assertEqual(k_item["cwd"], "~/custom_dir")
        self.assertEqual(k_item["sets"], [s1["id"]])
        self.assertNotIn(os.path.realpath(hidden_pdf), by_after)
        conn = library._connect()
        try:
            self.assertEqual(library._get_meta_int(conn, "rules_version"), library.RULES_VERSION)
            hid_row = conn.execute("SELECT hidden FROM files WHERE path=?", (os.path.realpath(hidden_pdf),)).fetchone()
            self.assertEqual(hid_row, (1,))
        finally:
            conn.close()

    def test_purge_hidden_keeps_record_on_trash_failure(self):
        tmp_dir = Path(tempfile.mkdtemp(prefix="ccdesk_lib_purge_", dir=self.root))
        self.enterContext(mock.patch.object(library, "SCRAP_DIRS", (*library.SCRAP_DIRS, str(tmp_dir))))
        try:
            tmp_src = self._make_file(tmp_dir / "keep_me.png", self.TINY_PNG)
            fid = library.act({"do": "add", "paths": [str(tmp_src)]})["ids"][0]
            copy_path = next(it["path"] for it in library.query(trigger=False)["items"] if it["id"] == fid)
            library.act({"do": "hide", "ids": [fid]})

            # /usr/bin/trash 返回码非 0 -> 保留数据库记录，副本仍在，下次可重试
            fail_run = mock.Mock(return_value=mock.Mock(returncode=1, stdout="", stderr="permission denied"))
            with mock.patch.object(library.subprocess, "run", fail_run):
                purged = library.purge_hidden(now=time.time() + library.PURGE_DELAY + 10)
            self.assertEqual(purged, 0)
            self.assertTrue(os.path.isfile(copy_path))
            conn = library._connect()
            try:
                self.assertIsNotNone(conn.execute("SELECT id FROM files WHERE id=?", (fid,)).fetchone())
            finally:
                conn.close()

            # 下次 /usr/bin/trash 成功（返回码 0）-> 真正删除记录并移副本，原文件不动
            def ok_trash(cmd, **kw):
                os.unlink(cmd[-1])
                return mock.Mock(returncode=0, stdout="", stderr="")
            with mock.patch.object(library.subprocess, "run", side_effect=ok_trash):
                purged2 = library.purge_hidden(now=time.time() + library.PURGE_DELAY + 20)
            self.assertEqual(purged2, 1)
            self.assertFalse(os.path.exists(copy_path))
            self.assertTrue(tmp_src.is_file())
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_frontend_lib_helpers_with_node(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        self.assertIn("/* 资料空间 */", html)
        self.assertIn("/* ---------- 资料空间 ---------- */", html)
        self.assertIn('id="libnav"', html)
        self.assertIn('id="libpick"', html)
        self.assertIn('id="libsets"', html)
        self.assertIn("搜索文件名、项目或对话标题", html)
        self.assertIn("加到资料空间", html)
        # 第二轮验收要求的关键结构与样式检查
        self.assertIn("显示过程文件（", html)
        self.assertNotIn("显示过程图（", html)
        self.assertIn("最近生成", html)
        self.assertIn("最近更新 ", html)
        self.assertIn("← 资料空间", html)
        self.assertIn(".lib-albums{", html)
        self.assertIn(".lib-cover::after,.lib-thumb::after,.lib-rthumb::after{", html)
        self.assertIn("@media(max-width:760px)", html)
        self.assertNotIn(".lib-gh::before", html)
        self.assertNotIn("margin:0 -8px", html.split("/* 资料空间 */", 1)[1].split("</style>", 1)[0])
        # 用 node 校验文件名拆分、无意义文件名识别、缩略图判定与 hash 路由解析
        js = r"""
const assert = require("assert");
const LIB_NO_THUMB = new Set(["html","htm","xhtml","svg","mp3","wav","m4a","apk","aab","dmg","ipa","zip"]);
const LIB_JUNK_NAME = /^(?:(?:exec-)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|[0-9a-f]{16,}|ig_[0-9a-z_-]{12,})$/i;
const libCanThumb = it => !it.missing && it.type !== "other" && !LIB_NO_THUMB.has((it.ext||"").toLowerCase());
const libSplitName = name => { const i = name.lastIndexOf("."); return i > 0 && i < name.length - 1 ? [name.slice(0,i), name.slice(i)] : [name, ""]; };
const libIsJunkName = name => LIB_JUNK_NAME.test(libSplitName(name)[0]);
assert.deepStrictEqual(libSplitName("季度总结报告最终版.pdf"), ["季度总结报告最终版", ".pdf"]);
assert.deepStrictEqual(libSplitName("archive.tar.gz"), ["archive.tar", ".gz"]);
assert.deepStrictEqual(libSplitName("README"), ["README", ""]);
assert.deepStrictEqual(libSplitName(".gitignore"), [".gitignore", ""]);
assert.strictEqual(libCanThumb({missing:false, type:"image", ext:"png"}), true);
assert.strictEqual(libCanThumb({missing:false, type:"web", ext:"html"}), false);
assert.strictEqual(libCanThumb({missing:true, type:"image", ext:"png"}), false);
assert.strictEqual(libCanThumb({missing:false, type:"other", ext:"md"}), false);
// 无意义文件名识别
assert.strictEqual(libIsJunkName("1c187ff7-0723-47a9-907d-58a86879dc45.png"), true);
assert.strictEqual(libIsJunkName("exec-1c187ff7-0723-47a9-907d-58a86879dc45.png"), true);
assert.strictEqual(libIsJunkName("ig_0b879e1a4e31979f016a09abae353081919103f9171e79b9d7.png"), true);
assert.strictEqual(libIsJunkName("0feda191b06b33e56d3bd0de5e118ad5.jpg"), true);
assert.strictEqual(libIsJunkName("report-2026.pdf"), false);
assert.strictEqual(libIsJunkName("20261226.png"), false);
assert.strictEqual(libIsJunkName("poster_v2.png"), false);
// hash 编解码
function libHashOf(cwd, setId){ return cwd ? "lib:" + encodeURIComponent(cwd) : setId ? "lib:set:" + encodeURIComponent(String(setId)) : "lib"; }
function parseLibHash(id){
  let nc="", ns="";
  if(id.startsWith("lib:")){
    const rest = id.slice(4);
    if(rest.startsWith("set:")) ns = decodeURIComponent(rest.slice(4));
    else nc = decodeURIComponent(rest);
  }
  return [nc, ns];
}
assert.deepStrictEqual(parseLibHash(libHashOf("~/work/我的 项目", "")), ["~/work/我的 项目", ""]);
assert.deepStrictEqual(parseLibHash(libHashOf("__none__", "")), ["__none__", ""]);
assert.deepStrictEqual(parseLibHash(libHashOf("", 42)), ["", "42"]);
assert.deepStrictEqual(parseLibHash(libHashOf("", "")), ["", ""]);
console.log("LIB_JS_OK");
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("LIB_JS_OK", r.stdout)


class TestRulesAndHome(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ccdesk_rules_", dir=TMP_BASE))
        self.fake_home = self.tmp / "home"
        self.rules_home = self.tmp / "rules_home"
        self.bin_dir = self.fake_home / ".local/bin"
        self.fake_home.mkdir()
        self.rules_home.mkdir()
        self.bin_dir.mkdir(parents=True)
        for d in (".claude", ".codex", ".pi/agent", ".claude-qwen"):
            (self.fake_home / d).mkdir(parents=True)
        # 故意不建 agy 目录和命令，用来验证 ok=false 跳过不报错
        for cmd in ("claude", "codex", "pi", "qclaude"):
            p = self.bin_dir / cmd
            p.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            p.chmod(0o755)

        self._old_agents_home = agents.HOME
        self._old_agents_file = agents.FILE
        self._old_rules_home = rules.HOME
        self._old_rules_saved = rules.SAVED
        self._old_rules_old = rules.OLD
        agents.HOME = self.fake_home
        agents.FILE = self.tmp / "agents.json"
        agents.invalidate()
        rules.HOME = self.rules_home
        rules.SAVED = self.tmp / "rules.json"
        rules.OLD = self.tmp / "rules-backup"

    def tearDown(self):
        agents.HOME = self._old_agents_home
        agents.FILE = self._old_agents_file
        agents.invalidate()
        rules.HOME = self._old_rules_home
        rules.SAVED = self._old_rules_saved
        rules.OLD = self._old_rules_old
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_rules_dynamic_agents_pi_wrapper_isolation_and_preserve_user_content(self):
        # 1. 列出与添加 Agent 时一律不写任何规则文件
        before = rules.listing()
        self.assertIn("pi", before["files"])
        self.assertTrue(before["files"]["pi"]["ok"])
        self.assertFalse(before["files"]["agy"]["ok"])
        self.assertEqual(list(self.rules_home.rglob("*")), [])

        agents.save({
            "id": "qclaude", "name": "千问", "command": "qclaude",
            "dir": "~/.claude-qwen", "color": "#615ced", "mark": "千",
        })
        after_add = rules.listing()
        self.assertIn("qclaude", after_add["files"])
        self.assertTrue(after_add["files"]["qclaude"]["ok"])
        self.assertTrue(after_add["files"]["qclaude"]["path"].endswith(".claude-qwen/CLAUDE.md"))
        # 绝不写文件（包括假 home 和 rules_home）
        self.assertEqual(list(self.rules_home.rglob("*")), [])
        self.assertFalse((self.fake_home / ".claude-qwen/CLAUDE.md").exists())

        # 2. 预放用户原有内容（含 CRLF），保存后必须保留且写到 CS_RULES_HOME 下
        c_file = self.rules_home / ".claude/CLAUDE.md"
        pi_file = self.rules_home / ".pi/agent/AGENTS.md"
        q_file = self.rules_home / ".claude-qwen/CLAUDE.md"
        codex_file = self.rules_home / ".codex/AGENTS.md"
        agy_file = self.rules_home / ".gemini/GEMINI.md"
        c_file.parent.mkdir(parents=True)
        pi_file.parent.mkdir(parents=True)
        q_file.parent.mkdir(parents=True)
        c_file.write_bytes(b"User Claude Header\r\nLine 2\r\n")
        pi_file.write_text("# My Pi Rules\nKeep this.\n", encoding="utf-8")
        q_file.write_text("Qwen existing content\n", encoding="utf-8")

        msg = rules.save({
            "all": "一律用中文",
            "claude": "Claude 专用",
            "codex": "Codex 专用",
            "agy": "agy 专用（不可用会被跳过）",
            "pi": "pi 专用",
            "qclaude": "千问专用",
        })
        self.assertIn("已保存", msg)
        # 真实/假 agents.HOME 下的文件未被碰过（CS_RULES_HOME 隔离有效）
        self.assertFalse((self.fake_home / ".claude/CLAUDE.md").exists())
        self.assertFalse((self.fake_home / ".pi/agent/AGENTS.md").exists())
        self.assertFalse((self.fake_home / ".claude-qwen/CLAUDE.md").exists())
        # agy 不可用（ok=false），跳过且未建文件、不报错
        self.assertFalse(agy_file.exists())

        # 验证写入内容与原有内容完整保留
        c_txt = c_file.read_bytes().decode("utf-8")
        self.assertTrue(c_txt.startswith("User Claude Header\r\nLine 2"))
        self.assertIn("一律用中文\n\nClaude 专用", c_txt)
        pi_txt = pi_file.read_text(encoding="utf-8")
        self.assertIn("# My Pi Rules\nKeep this.", pi_txt)
        self.assertIn("一律用中文\n\npi 专用", pi_txt)
        q_txt = q_file.read_text(encoding="utf-8")
        self.assertIn("Qwen existing content", q_txt)
        self.assertIn("一律用中文\n\n千问专用", q_txt)
        self.assertIn("一律用中文\n\nCodex 专用", codex_file.read_text(encoding="utf-8"))
        # 原有文件均有备份
        backups = list(rules.OLD.iterdir())
        self.assertGreaterEqual(len(backups), 3)

        # 3. 冲突检测：某个可用文件的标记坏掉时，全部不改动
        pi_bad = "# My Pi Rules\n" + rules.HEAD + "\nbroken\n"
        pi_file.write_text(pi_bad, encoding="utf-8")
        q_before = q_file.read_text(encoding="utf-8")
        with self.assertRaises(rules.Problem):
            rules.save({"all": "新规则", "claude": "", "codex": "", "agy": "", "pi": "", "qclaude": ""})
        self.assertEqual(q_file.read_text(encoding="utf-8"), q_before)
        # 恢复正常后清空，原有用户内容仍完整保留
        pi_file.write_text(pi_txt, encoding="utf-8")
        msg2 = rules.save({"all": "", "claude": "", "codex": "", "agy": "", "pi": "", "qclaude": ""})
        self.assertEqual(msg2, "已清空")
        self.assertIn("Keep this.", pi_file.read_text(encoding="utf-8"))
        self.assertNotIn(rules.HEAD, pi_file.read_text(encoding="utf-8"))
        self.assertIn("Qwen existing content", q_file.read_text(encoding="utf-8"))
        self.assertNotIn(rules.HEAD, q_file.read_text(encoding="utf-8"))

        # 4. 移除 Agent 时不动它的规则文件
        q_snap = q_file.read_text(encoding="utf-8")
        agents.remove("qclaude")
        self.assertTrue(q_file.exists())
        self.assertEqual(q_file.read_text(encoding="utf-8"), q_snap)

    def test_rules_http_api_and_home_html_contracts(self):
        # HTTP /api/rules GET & POST（隔离在 CS_RULES_HOME）
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        old_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/api/rules")
            res = conn.getresponse()
            self.assertEqual(res.status, 403)
            res.read()

            conn.request("GET", "/api/rules", headers={"X-Token": server.TOKEN})
            res = conn.getresponse()
            self.assertEqual(res.status, 200)
            data = json.loads(res.read().decode("utf-8"))
            self.assertIn("pi", data["files"])
            self.assertTrue(data["files"]["pi"]["ok"])
            self.assertFalse(data["files"]["agy"]["ok"])

            body = json.dumps({"all": "API 公共规则", "claude": "", "codex": "", "agy": "", "pi": "API pi 规则"})
            conn.request("POST", "/api/rules", body=body, headers={"X-Token": server.TOKEN, "Content-Type": "application/json"})
            res = conn.getresponse()
            self.assertEqual(res.status, 200)
            res.read()
            self.assertIn("API pi 规则", (self.rules_home / ".pi/agent/AGENTS.md").read_text(encoding="utf-8"))
            self.assertFalse((self.rules_home / ".gemini/GEMINI.md").exists())
            conn.close()
        finally:
            server.HOSTS = old_hosts
            srv.shutdown()
            srv.server_close()

        # 前端结构与文案约束检查
        html = (REPO / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("三家", html)
        self.assertIn("全部共用", html)
        self.assertIn("所有工具", html)
        self.assertIn("想做点什么？", html)
        self.assertIn("接着聊", html)
        self.assertIn("常用技能", html)
        self.assertIn("常用项目", html)
        self.assertIn("不用逐步确认", html)
        self.assertIn("每步都要确认", html)
        self.assertIn("localStorage.lastKind", html)
        # 只能有一个 #say 节点（不能复制输入框）
        self.assertEqual(len(re.findall(r'id="say"', html)), 1)
        self.assertEqual(len(re.findall(r'id="text"', html)), 1)


class TestTasks(unittest.TestCase):
    """子任务小窗全面测试：环境变量认父、继承清理、网页排除、坏文件、历史补认、子 Agent 三状态、目录穿越、只读、Codex 子任务、权限、秘密不泄露与前端纯函数。"""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix="tasks_test_", dir=TMP_BASE))
        self.cwd = str(self.base / "proj")
        Path(self.cwd).mkdir(parents=True, exist_ok=True)
        self.folder_name = re.sub(r"[^a-zA-Z0-9]", "-", self.cwd)

        self.old_tasks_file = tasks.FILE
        self.old_cache_file = server.CACHE
        self.old_marks_file = server.MARKS
        self.old_trash_dir = server.TRASH
        self.old_projects = server.PROJECTS
        self.old_running = server.RUNNING
        self.old_agy_root = agy.ROOT
        self.old_codex_root = codex.ROOT
        self.old_pi_root = pi.ROOT
        self.old_side_file = side.FILE
        self.old_agents_file = agents.FILE
        self.old_agents_home = agents.HOME
        self.old_cache = dict(server.cache)
        self.old_agy_cache = dict(server.agy_cache)
        self.old_pi_cache = dict(server.pi_cache)
        self.old_codex_rows = dict(codex._rows)
        self.old_codex_subs = dict(codex._subs)
        self.old_hosts = set(server.HOSTS)

        tasks.FILE = self.base / "tasks.json"
        tasks.reset_caches()
        server.CACHE = self.base / "cache.json"
        server.MARKS = self.base / "marks.json"
        server.TRASH = self.base / "trash"
        server.PROJECTS = self.base / ".claude/projects"
        server.RUNNING = self.base / ".claude/sessions"
        agy.ROOT = self.base / ".gemini/antigravity-cli"
        codex.ROOT = self.base / ".codex"
        pi.ROOT = self.base / ".pi/agent"
        side.FILE = self.base / "sides.json"
        agents.FILE = self.base / "agents.json"
        agents.HOME = self.base
        agents.invalidate()
        server.PROJECTS.mkdir(parents=True, exist_ok=True)
        server.RUNNING.mkdir(parents=True, exist_ok=True)
        server.cache.clear()
        server.agy_cache.clear()
        server.pi_cache.clear()
        codex._rows.clear()
        codex._subs.update(stamp=None, by_parent={})
        with server.chat_lock:
            server.chats.clear()

        self.parent_sid = "aaaa1111-1111-1111-1111-111111111111"
        self.child_agy = "aaaa2222-2222-2222-2222-222222222222"
        self.child_codex = "aaaa3333-3333-3333-3333-333333333333"
        self.child_claude = "aaaa4444-4444-4444-4444-444444444444"
        self.child_pi = "aaaa5555-5555-5555-5555-555555555555"
        self.web_sid = "aaaa6666-6666-6666-6666-666666666666"
        self.side_sid = "aaaa7777-7777-7777-7777-777777777777"
        self.codex_parent = "bbbb1111-1111-1111-1111-111111111111"
        self.codex_sub_run = "bbbb2222-2222-2222-2222-222222222222"
        self.codex_sub_done = "bbbb3333-3333-3333-3333-333333333333"

        self.parent_file = server.PROJECTS / self.folder_name / f"{self.parent_sid}.jsonl"
        write_jsonl(self.parent_file, [
            {"type": "ai-title", "aiTitle": "主控父对话"},
            {"type": "user", "uuid": "pu1", "timestamp": "2026-12-26T10:00:00Z", "cwd": self.cwd,
             "message": {"role": "user", "content": "帮我把任务派出去"}},
            {"type": "assistant", "uuid": "pa1", "timestamp": "2026-12-26T10:00:05Z", "cwd": self.cwd,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "好的，马上派出"}]}},
        ])

        # 准备一个 agy 子对话（status=idle 以验证一次性进程活着仍算 run）
        (agy.ROOT / "conversations").mkdir(parents=True, exist_ok=True)
        (agy.ROOT / "conversations" / f"{self.child_agy}.db").write_bytes(b"")
        c = sqlite3.connect(agy.ROOT / "conversation_summaries.db")
        c.execute("""CREATE TABLE conversation_summaries (
            conversation_id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT '',
            preview TEXT NOT NULL DEFAULT '', step_count INTEGER NOT NULL DEFAULT 0,
            last_modified_time DATETIME NOT NULL, workspace_uris TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT '', has_waiting_steps NUMERIC NOT NULL DEFAULT 0,
            parent_conversation_id TEXT NOT NULL DEFAULT '',
            spawner_conversation_id TEXT NOT NULL DEFAULT '')""")
        c.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (self.child_agy, "反重力子任务", "检查后端代码", 2, "2026-12-26 10:01:00+00:00",
                   json.dumps([f"file://{self.cwd}"]), "IDLE", 0, "", ""))
        c.commit()
        c.close()
        write_jsonl(agy.transcript(self.child_agy), [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-26T10:01:00Z",
             "content": "<USER_REQUEST>\n检查后端代码里有没有安全漏洞和性能问题\n</USER_REQUEST>"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T10:01:10Z",
             "content": "开始检查", "tool_calls": [{"name": "read_file", "args": {"AbsolutePath": self.cwd + "/a.py"}}]},
        ])

    def tearDown(self):
        tasks.reset_caches()
        tasks.FILE = self.old_tasks_file
        server.CACHE = self.old_cache_file
        server.MARKS = self.old_marks_file
        server.TRASH = self.old_trash_dir
        server.PROJECTS = self.old_projects
        server.RUNNING = self.old_running
        agy.ROOT = self.old_agy_root
        codex.ROOT = self.old_codex_root
        pi.ROOT = self.old_pi_root
        side.FILE = self.old_side_file
        agents.FILE = self.old_agents_file
        agents.HOME = self.old_agents_home
        agents.invalidate()
        server.cache.clear()
        server.cache.update(self.old_cache)
        server.agy_cache.clear()
        server.agy_cache.update(self.old_agy_cache)
        server.pi_cache.clear()
        server.pi_cache.update(self.old_pi_cache)
        codex._rows.clear()
        codex._rows.update(self.old_codex_rows)
        codex._subs.clear()
        codex._subs.update(self.old_codex_subs)
        server.HOSTS = self.old_hosts
        with server.chat_lock:
            server.chats.clear()
        shutil.rmtree(self.base, ignore_errors=True)

    def _start_server(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, port

    def _req(self, port, method, path, body=None, token=server.TOKEN, host=None, origin=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = {}
        if token is not None:
            headers["X-Token"] = token
        if host is not None:
            headers["Host"] = host
        if origin is not None:
            headers["Origin"] = origin
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "replace")
        conn.close()
        try:
            data = json.loads(raw)
        except ValueError:
            data = raw
        return resp.status, data, raw

    # 1. 环境变量认父 + 秘密不泄露 + 0600 权限 + 一次性进程活着即 run + /api/list 的 tasks 和 by
    def test_env_parent_detection_secret_safety_and_list(self):
        secret_tok = "TOP_SECRET_API_KEY_99999"
        secret_pwd = "SUPER_SECRET_DB_PASS_88888"
        # 用假 sleep 进程模拟外部子进程，同时 mock ps 输出确保在沙盒内也可稳定验证
        dummy = subprocess.Popen(
            ["sleep", "30"],
            env=dict(os.environ, CLAUDE_CODE_SESSION_ID=self.parent_sid, API_KEY=secret_tok, DB_PASS=secret_pwd),
        )
        try:
            pid = dummy.pid
            ps_calls = []

            def fake_run(cmd, **kw):
                ps_calls.append(cmd)
                if cmd[:2] == ["ps", "-o"]:
                    return mock.Mock(returncode=0, stdout=f" {pid} Sat Dec 26 22:00:00 2026\n")
                if cmd[:2] == ["ps", "eww"]:
                    return mock.Mock(
                        returncode=0,
                        stdout=f" {pid} agyp -p test API_KEY={secret_tok} CLAUDE_CODE_SESSION_ID={self.parent_sid} DB_PASS={secret_pwd}\n",
                    )
                return mock.Mock(returncode=0, stdout="")

            live_tuple = ({}, {self.child_agy: {"tty": "??", "status": "idle", "name": "", "pid": pid}}, {}, {})
            with mock.patch.object(tasks.subprocess, "run", side_effect=fake_run), \
                 mock.patch.object(server, "live_all", return_value=live_tuple):
                data = server.listing("", auto=True)
                # 再次调用应命中 (pid, lstart) 缓存，不再重复执行 ps eww
                data2 = server.listing("", auto=True)
                res = server.tasks_api(self.parent_sid)

            eww_calls = [c for c in ps_calls if c[:2] == ["ps", "eww"]]
            self.assertEqual(len(eww_calls), 1, "同一 (pid, lstart) 只应调用一次 ps eww")

            # tasks.json 原子落盘且权限 0600，绝不含其他环境变量
            self.assertTrue(tasks.FILE.exists())
            self.assertEqual(os.stat(tasks.FILE).st_mode & 0o777, 0o600)
            saved_text = tasks.FILE.read_text(encoding="utf-8")
            self.assertIn(self.child_agy, saved_text)
            self.assertIn(self.parent_sid, saved_text)
            self.assertNotIn(secret_tok, saved_text)
            self.assertNotIn(secret_pwd, saved_text)

            # /api/list 顶层有 tasks，子任务行有 by
            self.assertEqual(data["tasks"].get(self.parent_sid), [1, 1])
            child_row = next(r for r in data["rows"] if r["id"] == self.child_agy)
            self.assertEqual(child_row["by"], self.parent_sid)
            self.assertEqual(data2["tasks"].get(self.parent_sid), [1, 1])

            # /api/tasks：agy status=idle 但进程活着 -> 必须为 run，且响应绝不含任何其他环境变量
            self.assertEqual(res["run"], 1)
            self.assertEqual(len(res["tasks"]), 1)
            t0 = res["tasks"][0]
            self.assertEqual(t0["id"], self.child_agy)
            self.assertEqual(t0["state"], "run")
            self.assertIn("quiet", t0)
            self.assertTrue(t0["now"])
            dumped = json.dumps(res, ensure_ascii=False) + json.dumps(data, ensure_ascii=False)
            self.assertNotIn(secret_tok, dumped)
            self.assertNotIn(secret_pwd, dumped)
            # 内存缓存里也只存了父编号，不含秘密
            self.assertNotIn(secret_tok, repr(tasks._env_cache))
            self.assertNotIn(secret_pwd, repr(tasks._env_cache))

            # 进程结束后，tasks.json 里仍记得关系，state 变为 done/stop，不再有 quiet
            with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})):
                res_after = server.tasks_api(self.parent_sid)
                list_after = server.listing("", auto=True)
            self.assertEqual(res_after["run"], 0)
            self.assertEqual(len(res_after["tasks"]), 1)
            self.assertIn(res_after["tasks"][0]["state"], ("done", "stop"))
            self.assertNotIn("quiet", res_after["tasks"][0])
            self.assertEqual(list_after["tasks"].get(self.parent_sid), [1, 0])
        finally:
            dummy.terminate()
            dummy.wait(timeout=5)

    # 2. 自己继承的不误认 + 父编号等于自己不算 + 非现存 Claude 父对话不算
    def test_inherited_env_cleaned_and_self_or_missing_parent_rejected(self):
        # clean_env 必须清除三个 CLAUDE 环境变量
        fake_env = {
            "CLAUDE_CODE_SESSION_ID": self.parent_sid,
            "CLAUDECODE": "1",
            "CLAUDE_CODE_ENTRYPOINT": "cli",
            "PATH": "/usr/bin",
        }
        server.clean_env(fake_env)
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", fake_env)
        self.assertNotIn("CLAUDECODE", fake_env)
        self.assertNotIn("CLAUDE_CODE_ENTRYPOINT", fake_env)
        self.assertEqual(fake_env["PATH"], "/usr/bin")

        # 子进程里启动 python 导入 server.py，验证启动时自动弹出环境变量
        r = subprocess.run(
            [sys.executable, "-c",
             "import os, sys; sys.path.insert(0, sys.argv[1]); import server; "
             "print(os.environ.get('CLAUDE_CODE_SESSION_ID'), os.environ.get('CLAUDECODE'), os.environ.get('CLAUDE_CODE_ENTRYPOINT'))",
             str(REPO)],
            env=dict(os.environ, CLAUDE_CODE_SESSION_ID=self.parent_sid, CLAUDECODE="1", CLAUDE_CODE_ENTRYPOINT="cli"),
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "None None None")

        # 父编号等于自己、或父对话不存在 -> 不认
        nonexistent_parent = "99999999-9999-9999-9999-999999999999"
        with mock.patch.object(tasks, "read_env_parents", return_value={101: self.parent_sid, 102: nonexistent_parent}):
            got = tasks.observe(
                {"claude": {self.parent_sid: {"pid": 101}, self.child_claude: {"pid": 102}}},
                claude_ids={self.parent_sid, self.child_claude},
            )
        self.assertEqual(got, {})
        self.assertEqual(tasks.load(), {})

    # 3. 网页开的（web_begin / web_start）和侧聊一律不算子任务
    def test_web_started_and_side_chat_excluded(self):
        tasks.mark_web(self.web_sid)
        side.FILE.write_text(json.dumps({self.side_sid: {"parent": self.parent_sid, "at": "2026-12-26T10:02:00Z", "title": "侧聊"}}), encoding="utf-8")

        with mock.patch.object(tasks, "read_env_parents", return_value={201: self.parent_sid, 202: self.parent_sid}):
            got = tasks.observe(
                {"claude": {self.web_sid: {"pid": 201}, self.side_sid: {"pid": 202}}},
                claude_ids={self.parent_sid, self.web_sid, self.side_sid},
                excluded_ids=set(side.load()),
            )
        self.assertEqual(got, {})
        self.assertEqual(tasks.load(), {})

        # 即便 tasks.json 里被手工写入了网页/侧聊记录，list_info 也会过滤掉
        tasks.FILE.write_text(json.dumps({
            self.web_sid: {"parent": self.parent_sid, "kind": "claude", "at": "2026-12-26T10:02:00Z"},
            self.side_sid: {"parent": self.parent_sid, "kind": "claude", "at": "2026-12-26T10:02:00Z"},
        }), encoding="utf-8")
        tasks._file_cache["stamp"] = None
        by_map, counts = tasks.list_info(
            live_ids=set(), claude_ids={self.parent_sid, self.web_sid, self.side_sid},
            codex_ids=set(), excluded_ids=set(side.load()),
        )
        self.assertNotIn(self.web_sid, by_map)
        self.assertNotIn(self.side_sid, by_map)
        self.assertEqual(counts, {})

    # 4. tasks.json 坏文件：当空的，不能让页面和接口打不开
    def test_broken_tasks_json_handled_gracefully(self):
        for bad in ("{坏掉的 JSON", "[]", '"string"', "null"):
            tasks.FILE.write_text(bad, encoding="utf-8")
            tasks._file_cache["stamp"] = None
            self.assertEqual(tasks.load(), {})
            with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})):
                lst = server.listing("")
                self.assertIn("tasks", lst)
                self.assertEqual(lst["tasks"], {})
                res = server.tasks_api(self.parent_sid)
                self.assertEqual(res["tasks"], [])
                self.assertEqual(res["run"], 0)

    # 5. 历史补认：正例 + 两个反例（超 180 秒；前 24 字不匹配）+ 大文件字节预过滤性能
    def test_historical_backfill_positive_negatives_and_cache(self):
        # 写入父对话：含两条 Bash 派发命令
        prompt_ok = "请把登录模块的接口权限和异常分支逐一排查并补齐单元测试"
        prompt_late = "这是超时两百秒之后才开始的另一个任务不能被历史补认"
        prompt_diff = "这段第一句话的前二十四个字完全没有出现在父对话命令里面"

        write_jsonl(self.parent_file, [
            {"type": "user", "uuid": "h1", "timestamp": "2026-12-26T10:00:00Z", "cwd": self.cwd,
             "message": {"role": "user", "content": "派发历史任务"}},
            {"type": "assistant", "uuid": "h2", "timestamp": "2026-12-26T10:10:00Z", "cwd": self.cwd,
             "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
                 {"type": "tool_use", "id": "b1", "name": "Bash",
                  "input": {"command": f'nohup agyp -p "{prompt_ok}" > /tmp/a.log 2>&1 &'}},
                 {"type": "tool_use", "id": "b2", "name": "Bash",
                  "input": {"command": f'claude -p "{prompt_late}"'}},
                 {"type": "tool_use", "id": "b3", "name": "Bash",
                  "input": {"command": 'pi -p "完全不同的命令提示词内容用来测试反例"'}},
             ]}},
        ])

        # 正例：agy 对话在 +45 秒启动，第一句前 24 字（去空白）在命令里
        write_jsonl(agy.transcript(self.child_agy), [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-26T10:10:45Z",
             "content": f"<USER_REQUEST>\n{prompt_ok}\n</USER_REQUEST>"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T10:11:30Z",
             "content": "排查完成，已补齐 3 个测试"},
        ])

        # 反例 1：claude 对话虽然前 24 字吻合，但在 +200 秒（超过 180 秒窗口）才启动
        p_late = server.PROJECTS / self.folder_name / f"{self.child_claude}.jsonl"
        write_jsonl(p_late, [
            {"type": "user", "uuid": "lu1", "timestamp": "2026-12-26T10:13:20Z", "cwd": self.cwd, "entrypoint": "sdk-cli",
             "message": {"role": "user", "content": prompt_late}},
            {"type": "assistant", "uuid": "la1", "timestamp": "2026-12-26T10:13:30Z", "cwd": self.cwd,
             "message": {"role": "assistant", "content": [{"type": "text", "text": "完成"}]}},
        ])

        # 反例 2：pi 对话在 +10 秒启动（时间在窗口内），但前 24 字不在命令里
        pi_file = pi.ROOT / "sessions" / "proj" / f"2026-12-26_{self.child_pi}.jsonl"
        write_jsonl(pi_file, [
            {"type": "session", "id": self.child_pi, "cwd": self.cwd, "timestamp": "2026-12-26T10:10:10Z"},
            {"type": "message", "id": "m1", "parentId": None, "timestamp": "2026-12-26T10:10:10Z",
             "message": {"role": "user", "content": prompt_diff}},
            {"type": "message", "id": "m2", "parentId": "m1", "timestamp": "2026-12-26T10:10:20Z",
             "message": {"role": "assistant", "stopReason": "stop", "content": [{"type": "text", "text": "收到"}]}},
        ])

        # /api/list 在未打开子任务前绝不扫描父文件做历史补认
        with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})), \
             mock.patch.object(tasks, "_scan_parent_bash", wraps=tasks._scan_parent_bash) as spy_scan:
            lst = server.listing("", auto=True)
            spy_scan.assert_not_called()
            self.assertEqual(lst["tasks"], {})

            # 打开子任务时只扫描这一条父对话，且精确命中正例、排除两个反例
            res = server.tasks_api(self.parent_sid)
            self.assertEqual(spy_scan.call_count, 1)
            ids = [t["id"] for t in res["tasks"]]
            self.assertEqual(ids, [self.child_agy])
            self.assertEqual(res["tasks"][0]["state"], "done")
            self.assertIn("排查完成", res["tasks"][0]["last"])

            # 再次请求命中父文件大小缓存（不重读磁盘）
            t0 = time.perf_counter()
            res2 = server.tasks_api(self.parent_sid)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            self.assertEqual(res2["tasks"][0]["id"], self.child_agy)
            self.assertLess(elapsed_ms, 200)

    # 6. Claude 自带子 Agent 三种状态（run / done / stop）+ 套壳支持 + 忽略其他文件 + Chat sidechain 开关
    def test_claude_subagents_three_states_wrapper_and_sidechain(self):
        # 构造父对话含 2 条 tool_result（其中一条是后台子 Agent 立刻返回的 tool_result，但 meta.finished=False）
        write_jsonl(self.parent_file, [
            {"type": "user", "uuid": "su1", "timestamp": "2026-12-26T10:00:00Z", "cwd": self.cwd,
             "message": {"role": "user", "content": "并发跑子 Agent"}},
            {"type": "user", "uuid": "su2", "timestamp": "2026-12-26T10:00:05Z", "cwd": self.cwd,
             "message": {"role": "user", "content": [
                 {"type": "tool_result", "tool_use_id": "tu_bg_running", "content": "background started"},
                 {"type": "tool_result", "tool_use_id": "tu_done_by_result", "content": "finished"},
             ]}},
        ])
        sub_dir = self.parent_file.with_suffix("") / "subagents"
        sub_dir.mkdir(parents=True, exist_ok=True)

        # (a) meta.finished=True -> done
        h_done = "a1b2c3d4e5f6"
        write_jsonl(sub_dir / f"agent-{h_done}.jsonl", [
            {"type": "user", "uuid": "a1", "isSidechain": True, "timestamp": "2026-12-26T10:00:10Z",
             "message": {"role": "user", "content": "搜索登录路由"}},
            {"type": "assistant", "uuid": "a2", "isSidechain": True, "timestamp": "2026-12-26T10:00:30Z",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "已找到 3 个路由"}]}},
        ])
        (sub_dir / f"agent-{h_done}.meta.json").write_text(json.dumps({
            "description": "查找登录路由", "agentType": "Explore", "toolUseId": "tu_done", "finished": True,
        }), encoding="utf-8")

        # (b) meta.finished=False（尽管父对话已有 tool_result）-> 父在跑为 run，父停了为 stop
        h_bg = "1234567890ab"
        write_jsonl(sub_dir / f"agent-{h_bg}.jsonl", [
            {"type": "user", "uuid": "b1", "isSidechain": True, "timestamp": "2026-12-26T10:00:15Z",
             "message": {"role": "user", "content": "后台跑压测"}},
            {"type": "assistant", "uuid": "b2", "isSidechain": True, "timestamp": "2026-12-26T10:00:25Z",
             "message": {"role": "assistant", "stop_reason": "tool_use", "content": [
                 {"type": "tool_use", "id": "bt1", "name": "Bash", "input": {"command": "pytest -q"}},
             ]}},
        ])
        (sub_dir / f"agent-{h_bg}.meta.json").write_text(json.dumps({
            "description": "后台压测任务", "agentType": "general-purpose", "toolUseId": "tu_bg_running", "finished": False,
        }), encoding="utf-8")

        # (c) meta 无 finished 字段但父对话有对应 tool_result -> done
        h_tr = "fedcba987654"
        write_jsonl(sub_dir / f"agent-{h_tr}.jsonl", [
            {"type": "user", "uuid": "c1", "isSidechain": True, "timestamp": "2026-12-26T10:00:20Z",
             "message": {"role": "user", "content": "旧版无 finished 字段"}},
            {"type": "assistant", "uuid": "c2", "isSidechain": True, "timestamp": "2026-12-26T10:00:40Z",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "旧版完成"}]}},
        ])
        (sub_dir / f"agent-{h_tr}.meta.json").write_text(json.dumps({
            "description": "旧版子 Agent", "toolUseId": "tu_done_by_result",
        }), encoding="utf-8")

        # 目录里的无关文件（如 model-calls.jsonl）必须忽略
        (sub_dir / "model-calls.jsonl").write_text('{"x":1}\n', encoding="utf-8")
        (sub_dir / "agent-nothex!.jsonl").write_text('{"x":1}\n', encoding="utf-8")

        # 场景 1：父对话运行中 -> h_bg 是 run，h_done 与 h_tr 是 done
        live_parent = ({self.parent_sid: {"tty": "ttys001", "status": "busy", "name": "", "pid": 999}}, {}, {}, {})
        with mock.patch.object(server, "live_all", return_value=live_parent), \
             mock.patch.object(tasks, "read_env_parents", return_value={}):
            res_run = server.tasks_api(self.parent_sid)
        by_id = {t["id"]: t for t in res_run["tasks"]}
        self.assertEqual(len(by_id), 3)
        self.assertEqual(by_id[f"{self.parent_sid}.agent-{h_bg}"]["state"], "run")
        self.assertEqual(by_id[f"{self.parent_sid}.agent-{h_done}"]["state"], "done")
        self.assertEqual(by_id[f"{self.parent_sid}.agent-{h_tr}"]["state"], "done")
        self.assertEqual(res_run["run"], 1)
        # 运行中的排在最前
        self.assertEqual(res_run["tasks"][0]["id"], f"{self.parent_sid}.agent-{h_bg}")
        self.assertIn("运行命令", res_run["tasks"][0]["now"])

        # 场景 2：父对话不再运行 -> meta.finished=False 的变成 stop（已中断）
        with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})):
            res_stop = server.tasks_api(self.parent_sid)
        by_id2 = {t["id"]: t for t in res_stop["tasks"]}
        self.assertEqual(by_id2[f"{self.parent_sid}.agent-{h_bg}"]["state"], "stop")
        self.assertEqual(by_id2[f"{self.parent_sid}.agent-{h_done}"]["state"], "done")
        self.assertEqual(res_stop["run"], 0)

        # 子 Agent 完整内容可读（Chat sidechain=True）；普通对话默认仍过滤 isSidechain
        sub_chat = server.chat(f"{self.parent_sid}.agent-{h_done}", "", 0)
        self.assertTrue(any("已找到 3 个路由" in (b.get("text") or "") for b in sub_chat["blocks"]))
        normal_c = server.Chat(str(sub_dir / f"agent-{h_done}.jsonl"))
        normal_c.update()
        self.assertEqual(normal_c.blocks, [], "普通 Chat 默认仍应跳过 isSidechain 行")

        # 套壳 Claude 根目录下的子 Agent 同样支持
        wrap_dir = self.base / ".claude-wrap"
        wrap_proj = wrap_dir / "projects" / self.folder_name
        wrap_sid = "cccc1111-1111-1111-1111-111111111111"
        write_jsonl(wrap_proj / f"{wrap_sid}.jsonl", [
            {"type": "user", "uuid": "wu1", "timestamp": "2026-12-26T10:00:00Z", "cwd": self.cwd,
             "message": {"role": "user", "content": "套壳父对话"}},
        ])
        wsub = wrap_proj / wrap_sid / "subagents"
        wsub.mkdir(parents=True, exist_ok=True)
        write_jsonl(wsub / "agent-abcdef1234.jsonl", [
            {"type": "user", "uuid": "ws1", "isSidechain": True, "timestamp": "2026-12-26T10:00:10Z",
             "message": {"role": "user", "content": "套壳子 Agent"}},
            {"type": "assistant", "uuid": "ws2", "isSidechain": True, "timestamp": "2026-12-26T10:00:20Z",
             "message": {"role": "assistant", "content": [{"type": "text", "text": "套壳子 Agent 完成"}]}},
        ])
        (wsub / "agent-abcdef1234.meta.json").write_text(json.dumps({"description": "套壳子任务", "finished": True}), encoding="utf-8")
        agents.save({"id": "wrapc", "name": "套壳测试", "command": "wrapc", "dir": str(wrap_dir), "color": "#4d6bfe", "mark": "W"})
        with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})):
            wres = server.tasks_api(wrap_sid)
        self.assertEqual(len(wres["tasks"]), 1)
        self.assertEqual(wres["tasks"][0]["kind"], "wrapc")
        self.assertEqual(wres["tasks"][0]["title"], "套壳子任务")
        wchat = server.chat(f"{wrap_sid}.agent-abcdef1234", "", 0)
        self.assertTrue(any("套壳子 Agent 完成" in (b.get("text") or "") for b in wchat["blocks"]))

    # 7. Codex 自己开的子任务（state_5.sqlite threads.source）
    def test_codex_subagents_listing_and_peek(self):
        codex.ROOT.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(codex.ROOT / "state_5.sqlite")
        c.execute("""CREATE TABLE threads (
            id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL,
            created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
            source TEXT NOT NULL, model_provider TEXT NOT NULL,
            cwd TEXT NOT NULL, title TEXT NOT NULL,
            sandbox_policy TEXT NOT NULL, approval_mode TEXT NOT NULL,
            archived INTEGER NOT NULL DEFAULT 0,
            created_at_ms INTEGER, updated_at_ms INTEGER,
            thread_source TEXT, recency_at_ms INTEGER NOT NULL DEFAULT 0, name TEXT)""")
        src_run = json.dumps({"subagent": {"thread_spawn": {"parent_thread_id": self.codex_parent, "agent_nickname": "审查子助手"}}})
        src_done = json.dumps({"subagent": {"thread_spawn": {"parent_thread_id": self.codex_parent, "agent_nickname": "测试子助手"}}})
        c.executemany("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", [
            (self.codex_parent, str(codex.ROOT / "p.jsonl"), 1700000000, 1700000100, "cli", "openai",
             self.cwd, "Codex 父对话", "{}", "on-request", 0, 1700000000000, 1700000100000, None, 1700000100000, "Codex 父对话"),
            (self.codex_sub_run, str(codex.ROOT / "sr.jsonl"), 1700000010, 1700000110, src_run, "openai",
             self.cwd, "跑审查", "{}", "on-request", 0, 1700000010000, 1700000110000, "subagent", 1700000110000, ""),
            (self.codex_sub_done, str(codex.ROOT / "sd.jsonl"), 1700000005, 1700000090, src_done, "openai",
             self.cwd, "跑单测", "{}", "on-request", 0, 1700000005000, 1700000090000, "subagent", 1700000090000, ""),
        ])
        c.commit()
        c.close()

        h = sqlite3.connect(codex.ROOT / "thread_history_1.sqlite")
        h.execute("""CREATE TABLE thread_items (
            thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, item_id TEXT NOT NULL,
            rollout_ordinal INTEGER NOT NULL, created_at_ms INTEGER NOT NULL,
            item_json TEXT NOT NULL, item_type TEXT NOT NULL DEFAULT '',
            updated_at_ordinal INTEGER NOT NULL DEFAULT 0,
            started_at_ms INTEGER, completed_at_ms INTEGER,
            PRIMARY KEY (thread_id, turn_id, item_id))""")
        h.execute("""CREATE TABLE thread_turns (
            thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, rollout_ordinal INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT '', rollout_byte_offset INTEGER DEFAULT 0)""")
        h.executemany("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?,?,?)", [
            (self.codex_parent, "t1", "i1", 1, 1700000001000, json.dumps({"content": [{"type": "text", "text": "拆两个子任务"}]}), "userMessage", 1, 1700000001000, 1700000001000),
            (self.codex_sub_run, "t1", "i1", 1, 1700000011000, json.dumps({"content": [{"type": "text", "text": "检查代码"}]}), "userMessage", 1, 1700000011000, 1700000011000),
            (self.codex_sub_done, "t1", "i1", 1, 1700000006000, json.dumps({"content": [{"type": "text", "text": "运行单测"}]}), "userMessage", 1, 1700000006000, 1700000006000),
            (self.codex_sub_done, "t1", "i2", 2, 1700000080000, json.dumps({"text": "全部测试通过", "phase": "final_answer"}), "agentMessage", 2, 1700000080000, 1700000085000),
        ])
        h.executemany("INSERT INTO thread_turns VALUES (?,?,?,?,?)", [
            (self.codex_sub_run, "t1", 1, "inProgress", 0),
            (self.codex_sub_done, "t1", 1, "completed", 0),
        ])
        h.commit()
        h.close()

        live_codex = ({}, {}, {self.codex_parent: {"tty": "ttys002", "near": [], "app": False, "status": "busy", "name": "", "pid": 555}}, {})
        with mock.patch.object(server, "live_all", return_value=live_codex), \
             mock.patch.object(tasks, "read_env_parents", return_value={}):
            res = server.tasks_api(self.codex_parent)
            lst = server.listing("")
        self.assertEqual(res["run"], 1)
        self.assertEqual([t["title"] for t in res["tasks"]], ["审查子助手", "测试子助手"])
        self.assertEqual([t["state"] for t in res["tasks"]], ["run", "done"])
        self.assertIn(self.codex_parent, lst["tasks"])
        self.assertEqual(lst["tasks"][self.codex_parent][0], 2)

    # 8. 编号穿越拒绝 + 子 Agent 只读拒绝 + /api/tasks 接口权限（令牌 / Host / Origin）
    def test_subagent_traversal_readonly_and_api_auth(self):
        sub_dir = self.parent_file.with_suffix("") / "subagents"
        sub_dir.mkdir(parents=True, exist_ok=True)
        valid_hex = "a1b2c3d4e5"
        valid_sub = f"{self.parent_sid}.agent-{valid_hex}"
        write_jsonl(sub_dir / f"agent-{valid_hex}.jsonl", [
            {"type": "user", "uuid": "ro1", "isSidechain": True, "timestamp": "2026-12-26T10:00:10Z",
             "message": {"role": "user", "content": "只读内容"}},
        ])
        # 符号链接指向 subagents 外部文件 -> 必须拒绝
        outside = self.base / "secret.jsonl"
        outside.write_text('{"secret":"NO"}\n', encoding="utf-8")
        sym_hex = "1122334455"
        (sub_dir / f"agent-{sym_hex}.jsonl").symlink_to(outside)

        bad_ids = [
            f"{self.parent_sid}.agent-../../../etc/passwd",
            f"{self.parent_sid}.agent-1234567",            # hex 少于 8 位
            f"{self.parent_sid}.agent-" + "a" * 41,        # hex 多于 40 位
            f"{self.parent_sid}.agent-zzzzzzzz",           # 非 hex
            f"{self.parent_sid}/../subagents/agent-{valid_hex}",
            f"{self.parent_sid}.agent-{sym_hex}",          # 符号链接逃出 subagents
        ]
        for bid in bad_ids:
            with self.assertRaises(server.Fail, msg=f"应拒绝非法或穿越编号：{bid}"):
                server.path_of(bid)

        # 合法子 Agent 编号可正常定位并读取
        self.assertEqual(Path(server.path_of(valid_sub)).name, f"agent-{valid_hex}.jsonl")

        # 通过 HTTP 验证子 Agent 只读（写/操作接口全拒绝）+ /api/tasks 权限（令牌 / Host / Origin）
        srv, port = self._start_server()
        try:
            # 无令牌 / 错令牌 / 错 Host / 错 Origin -> 403
            self.assertEqual(self._req(port, "GET", f"/api/tasks?id={self.parent_sid}", token=None)[0], 403)
            self.assertEqual(self._req(port, "GET", f"/api/tasks?id={self.parent_sid}", token="bad")[0], 403)
            self.assertEqual(self._req(port, "GET", f"/api/tasks?id={self.parent_sid}", host="evil.com:80")[0], 403)
            self.assertEqual(self._req(port, "GET", f"/api/tasks?id={self.parent_sid}", origin="http://evil.com")[0], 403)

            # 合法令牌与同源 Origin -> 200
            with mock.patch.object(server, "live_all", return_value=({}, {}, {}, {})):
                code, d, _ = self._req(port, "GET", f"/api/tasks?id={self.parent_sid}", origin=f"http://127.0.0.1:{port}")
            self.assertEqual(code, 200)
            self.assertEqual(len(d["tasks"]), 1)

            # 非法父编号 -> 400
            self.assertEqual(self._req(port, "GET", "/api/tasks?id=bad-id")[0], 400)
            self.assertEqual(self._req(port, "GET", f"/api/tasks?id={valid_sub}")[0], 400)

            # 子 Agent 只读：GET /api/chat 200；所有写/操作 POST 返回 400
            code, ch, _ = self._req(port, "GET", f"/api/chat?id={valid_sub}&epoch=&since=0")
            self.assertEqual(code, 200)
            self.assertEqual(len(ch["blocks"]), 1)

            for ep, payload in (
                ("/api/say", {"id": valid_sub, "text": "hi", "skip": False}),
                ("/api/open", {"id": valid_sub, "skip": False}),
                ("/api/new", {"id": valid_sub, "skip": False}),
                ("/api/delete", {"id": valid_sub}),
                ("/api/rename", {"id": valid_sub, "name": "改名"}),
                ("/api/mark", {"id": valid_sub, "key": "pin", "on": True}),
                ("/api/model", {"id": valid_sub, "model": ""}),
                ("/api/side", {"id": valid_sub}),
            ):
                code, _, _ = self._req(port, "POST", ep, body=payload)
                self.assertEqual(code, 400, f"子 Agent 不应允许 {ep}")
        finally:
            srv.shutdown()
            srv.server_close()

    # 9. 前端 TASK_RULES 纯函数断言（用 node 验证，不跑任何浏览器）
    def test_frontend_task_helpers_with_node(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        m = re.search(r"/\* TASK_RULES_START \*/(.*?)/\* TASK_RULES_END \*/", html, re.S)
        self.assertIsNotNone(m, "index.html 缺少 TASK_RULES 区块")
        js = m.group(1) + r"""
const assert = require("assert");

// 1. 编号校验：peek 允许子 Agent 编号，非 peek 只认 36 位 UUID
const p = "11111111-1111-1111-1111-111111111111";
assert.strictEqual(isTaskViewId(p, false), true);
assert.strictEqual(isTaskViewId(p + ".agent-abcdef12", false), false);
assert.strictEqual(isTaskViewId(p + ".agent-abcdef12", true), true);
assert.strictEqual(isTaskViewId(p + ".agent-../etc", true), false);
assert.strictEqual(isTaskViewId(p + ".agent-123", true), false);

// 2. 状态文案与 quiet >= 300 秒
const now = Date.parse("2026-12-26T10:03:20Z");
const stRun = taskStateLabel({state:"run", start:"2026-12-26T10:00:00Z", quiet:720}, now);
assert.strictEqual(stRun.run, true);
assert.strictEqual(stRun.text, "运行中 3分20秒");
assert.strictEqual(stRun.quietText, "已 12 分钟没动静");
const stRunFresh = taskStateLabel({state:"run", start:"2026-12-26T10:03:00Z", quiet:299}, now);
assert.strictEqual(stRunFresh.quietText, "");
const stDone = taskStateLabel({state:"done", start:"2026-12-26T10:00:00Z", end:"2026-12-26T10:02:10Z"}, now);
assert.strictEqual(stDone.text, "已完成 · 2分10秒");
const stStop = taskStateLabel({state:"stop"}, now);
assert.strictEqual(stStop.text, "已中断");

// 3. 轮询间隔：有在跑 2.5s，没有在跑 10s
assert.strictEqual(taskPollDelay(2), 2500);
assert.strictEqual(taskPollDelay(0), 10000);

// 4. 顶栏提示与面板副标题
assert.strictEqual(taskBadgeTip(5, 2), "子任务（2 个在跑，共 5 个）");
assert.strictEqual(taskBadgeTip(3, 0), "子任务（共 3 个）");
assert.strictEqual(taskHeadSub(5, 2), "2 个在跑 · 共 5 个");

// 5. 最多同时展开 3 个，第 4 个展开时收起最早展开的
let open = [];
open = taskToggleExpand(open, "a", 3).open;
open = taskToggleExpand(open, "b", 3).open;
open = taskToggleExpand(open, "c", 3).open;
assert.deepStrictEqual(open, ["a", "b", "c"]);
const fourth = taskToggleExpand(open, "d", 3);
assert.deepStrictEqual(fourth.open, ["b", "c", "d"]);
assert.deepStrictEqual(fourth.collapsed, ["a"]);
const back = taskToggleExpand(fourth.open, "c", 3);
assert.deepStrictEqual(back.open, ["b", "d"]);
assert.deepStrictEqual(back.collapsed, ["c"]);

// 6. 已完成超过 5 个时折起，但展开的不被折起
const many = [
  {id:"r1", state:"run"},
  ...Array.from({length:7}, (_,i) => ({id:"d"+i, state:"done"})),
];
const s1 = taskSplitVisible(many, false, [], 5);
assert.strictEqual(s1.visible.length, 6);
assert.strictEqual(s1.hiddenDone, 2);
const s2 = taskSplitVisible(many, true, [], 5);
assert.strictEqual(s2.visible.length, 8);
assert.strictEqual(s2.hiddenDone, 0);

console.log("NODE_TASK_RULES_OK");
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("NODE_TASK_RULES_OK", r.stdout)


class TestGitView(unittest.TestCase):
    """Git 改动查看、diff 解析、安全防御、worktree 管理与前端纯函数测试。"""

    def setUp(self):
        TMP_BASE.mkdir(exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="gitv_", dir=TMP_BASE))
        gitview._invalidate_cache()
        self._old_global = os.environ.get("GIT_CONFIG_GLOBAL")
        self._old_nosys = os.environ.get("GIT_CONFIG_NOSYSTEM")
        os.environ["GIT_CONFIG_GLOBAL"] = "/dev/null"
        os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
        self._old_disk_home = disk.HOME
        self._old_disk_places = disk.PLACES
        self._old_cache = server.CACHE
        self._old_marks = server.MARKS
        self._old_trash = server.TRASH
        self._old_projects = server.PROJECTS
        self._old_running = server.RUNNING
        self._old_agy_root = agy.ROOT
        self._old_codex_root = codex.ROOT
        self._old_pi_root = pi.ROOT
        self._old_side_file = side.FILE
        self._old_tasks_file = tasks.FILE
        self._old_agents_file = agents.FILE
        self._old_agents_home = agents.HOME
        disk.HOME = str(self.root)
        disk.PLACES = self.root / "places.json"
        server.CACHE = self.root / "cache.json"
        server.MARKS = self.root / "marks.json"
        server.TRASH = self.root / "trash"
        server.PROJECTS = self.root / ".claude/projects"
        server.RUNNING = self.root / ".claude/sessions"
        agy.ROOT = self.root / ".gemini/antigravity-cli"
        codex.ROOT = self.root / ".codex"
        pi.ROOT = self.root / ".pi/agent"
        side.FILE = self.root / "sides.json"
        tasks.FILE = self.root / "tasks.json"
        agents.FILE = self.root / "agents.json"
        agents.HOME = self.root
        agents.invalidate()

    def tearDown(self):
        gitview._invalidate_cache()
        disk.HOME = self._old_disk_home
        disk.PLACES = self._old_disk_places
        server.CACHE = self._old_cache
        server.MARKS = self._old_marks
        server.TRASH = self._old_trash
        server.PROJECTS = self._old_projects
        server.RUNNING = self._old_running
        agy.ROOT = self._old_agy_root
        codex.ROOT = self._old_codex_root
        pi.ROOT = self._old_pi_root
        side.FILE = self._old_side_file
        tasks.FILE = self._old_tasks_file
        agents.FILE = self._old_agents_file
        agents.HOME = self._old_agents_home
        agents.invalidate()
        if self._old_global is None:
            os.environ.pop("GIT_CONFIG_GLOBAL", None)
        else:
            os.environ["GIT_CONFIG_GLOBAL"] = self._old_global
        if self._old_nosys is None:
            os.environ.pop("GIT_CONFIG_NOSYSTEM", None)
        else:
            os.environ["GIT_CONFIG_NOSYSTEM"] = self._old_nosys
        shutil.rmtree(self.root, ignore_errors=True)

    def _git(self, cwd, *args, check=True):
        env = dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
        r = subprocess.run(["/usr/bin/git", *args], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=15)
        if check and r.returncode != 0:
            raise AssertionError(f"git {args} failed: {r.stderr or r.stdout}")
        return r

    def _init_repo(self, name="repo", commit=True):
        p = self.root / name
        p.mkdir(parents=True, exist_ok=True)
        self._git(p, "init", "-b", "main")
        self._git(p, "config", "user.name", "Tester")
        self._git(p, "config", "user.email", "tester@example.com")
        if commit:
            (p / "base.txt").write_text("line1\nline2\nline3\n", encoding="utf-8")
            (p / "keep.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
            (p / "oldname.txt").write_text("alpha\nbeta\n", encoding="utf-8")
            (p / "todel.txt").write_text("bye\n", encoding="utf-8")
            self._git(p, "add", "-A")
            self._git(p, "commit", "-m", "initial")
        return p

    def _snapshot(self, repo):
        """记录仓库工作区全部文件与 .git 目录状态指纹，验证只读不改仓库。"""
        snap = {}
        for dirpath, dirnames, filenames in os.walk(repo):
            dirnames.sort()
            filenames.sort()
            rel_d = os.path.relpath(dirpath, repo)
            for fn in filenames:
                fp = os.path.join(dirpath, fn)
                if os.path.islink(fp):
                    snap[os.path.join(rel_d, fn)] = ("link", os.readlink(fp))
                else:
                    with open(fp, "rb") as f:
                        snap[os.path.join(rel_d, fn)] = ("file", f.read())
        return snap

    # 1. 各种状态（M/A/D/R/U）、二进制、特殊文件名（中文/空格/引号/换行）、CRLF、无尾换行、大文件、仓库只读不变
    def test_status_diff_states_special_names_binary_crlf_big_and_readonly(self):
        repo = self._init_repo("allstates")
        # M：已暂存 + 未暂存合并看，且带 CRLF 与无尾换行
        (repo / "base.txt").write_bytes(b"line1\r\nLINE2\r\nline3")
        self._git(repo, "add", "base.txt")
        (repo / "base.txt").write_bytes(b"line1\r\nLINE2\r\nline3\r\nline4")
        # A：新增已暂存
        (repo / "added.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
        self._git(repo, "add", "added.py")
        # D：删除
        (repo / "todel.txt").unlink()
        # R：改名（含修改）
        (repo / "oldname.txt").rename(repo / "renamed.txt")
        (repo / "renamed.txt").write_text("alpha\nbeta2\n", encoding="utf-8")
        self._git(repo, "add", "oldname.txt", "renamed.txt")
        # U：未跟踪（中文 + 空格 + 引号 + 换行文件名）
        special = '中文 空格 "引号"\n换行.txt'
        (repo / special).write_text("第一行\n第二行", encoding="utf-8")
        # 二进制（未跟踪 PNG）
        (repo / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x01")
        # 超过 6000 行大文件
        (repo / "huge.txt").write_text("".join(f"row-{i}\n" for i in range(6200)), encoding="utf-8")

        before = self._snapshot(repo)
        st = gitview.status(str(repo), fresh=True)
        self.assertTrue(st["repo"])
        self.assertEqual(st["branch"], "main")
        self.assertFalse(st["detached"])
        by_path = {f["path"]: f for f in st["files"]}
        self.assertEqual(by_path["base.txt"]["st"], "M")
        self.assertTrue(by_path["base.txt"]["staged"])
        self.assertEqual(by_path["added.py"]["st"], "A")
        self.assertEqual(by_path["todel.txt"]["st"], "D")
        self.assertEqual(by_path["renamed.txt"]["st"], "R")
        self.assertEqual(by_path["renamed.txt"]["old"], "oldname.txt")
        self.assertEqual(by_path[special]["st"], "U")
        self.assertEqual(by_path[special]["add"], 2)
        self.assertTrue(by_path["img.png"]["bin"])

        # diff：合并暂存+工作区，处理 CRLF 和无尾换行
        d_base = gitview.diff(str(repo), "base.txt")
        self.assertEqual(d_base["st"], "M")
        self.assertFalse(d_base["bin"])
        flat_lines = [ln for h in d_base["hunks"] for ln in h["lines"]]
        self.assertTrue(any(ln[0] == "+" and ln[3] == "line4" for ln in flat_lines))
        self.assertTrue(all("\r" not in ln[3] for ln in flat_lines))
        self.assertTrue(any(ln[0] == "\\" for ln in flat_lines))

        # diff：改名
        d_ren = gitview.diff(str(repo), "renamed.txt")
        self.assertEqual(d_ren["st"], "R")
        self.assertEqual(d_ren["old"], "oldname.txt")
        self.assertEqual(d_ren["add"], 1)
        self.assertEqual(d_ren["del"], 1)

        # diff：特殊文件名（中文/空格/引号/换行）
        d_sp = gitview.diff(str(repo), special)
        self.assertEqual(d_sp["st"], "U")
        self.assertEqual(d_sp["add"], 2)
        self.assertEqual(d_sp["hunks"][0]["lines"][0][3], "第一行")

        # diff：二进制
        d_bin = gitview.diff(str(repo), "img.png")
        self.assertTrue(d_bin["bin"])
        self.assertEqual(d_bin["hunks"], [])

        # diff：删除
        d_del = gitview.diff(str(repo), "todel.txt")
        self.assertEqual(d_del["st"], "D")
        self.assertEqual(d_del["del"], 1)

        # diff：>6000 行截断标 big
        d_big = gitview.diff(str(repo), "huge.txt")
        self.assertTrue(d_big["big"])
        self.assertLessEqual(sum(len(h["lines"]) for h in d_big["hunks"]), gitview.MAX_LINES)

        # 看完改动后仓库内容完全不变
        after = self._snapshot(repo)
        self.assertEqual(before, after)

    # 2. 冲突文件、子模块、无提交仓库、分离头指针、子目录、非仓库
    def test_conflict_submodule_unborn_detached_subdir_and_nonrepo(self):
        # 无提交仓库
        unborn = self._init_repo("unborn", commit=False)
        (unborn / "staged.txt").write_text("a\nb\n", encoding="utf-8")
        self._git(unborn, "add", "staged.txt")
        (unborn / "untracked.txt").write_text("c\n", encoding="utf-8")
        st_u = gitview.status(str(unborn), fresh=True)
        self.assertTrue(st_u["repo"])
        self.assertFalse(st_u["detached"])
        by_u = {f["path"]: f for f in st_u["files"]}
        self.assertEqual(by_u["staged.txt"]["st"], "A")
        self.assertEqual(by_u["staged.txt"]["add"], 2)
        self.assertEqual(by_u["untracked.txt"]["st"], "U")
        du = gitview.diff(str(unborn), "staged.txt")
        self.assertEqual(du["add"], 2)

        # 非仓库
        plain_dir = self.root / "plain"
        plain_dir.mkdir()
        st_no = gitview.status(str(plain_dir), fresh=True)
        self.assertFalse(st_no["repo"])
        with self.assertRaises(gitview.Problem):
            gitview.diff(str(plain_dir), "a.txt")

        # 分离头指针 + 子目录
        repo = self._init_repo("det")
        sub = repo / "sub" / "nested"
        sub.mkdir(parents=True)
        (sub / "inside.txt").write_text("hi\n", encoding="utf-8")
        self._git(repo, "checkout", "--detach", "HEAD")
        head_short = self._git(repo, "rev-parse", "--short=7", "HEAD").stdout.strip()
        st_sub = gitview.status(str(sub), fresh=True)
        self.assertTrue(st_sub["repo"])
        self.assertTrue(st_sub["detached"])
        self.assertEqual(st_sub["branch"], head_short)
        self.assertEqual(disk.full(st_sub["root"]), os.path.realpath(str(repo)))
        self.assertTrue(any(f["path"] == "sub/nested/inside.txt" for f in st_sub["files"]))

        # 冲突文件
        crepo = self._init_repo("conflict")
        self._git(crepo, "checkout", "-b", "other")
        (crepo / "base.txt").write_text("other-change\nline2\nline3\n", encoding="utf-8")
        self._git(crepo, "commit", "-am", "other")
        self._git(crepo, "checkout", "main")
        (crepo / "base.txt").write_text("main-change\nline2\nline3\n", encoding="utf-8")
        self._git(crepo, "commit", "-am", "main")
        m = self._git(crepo, "merge", "other", check=False)
        self.assertNotEqual(m.returncode, 0)
        st_c = gitview.status(str(crepo), fresh=True)
        c_file = next(f for f in st_c["files"] if f["path"] == "base.txt")
        self.assertEqual(c_file["st"], "C")
        dc = gitview.diff(str(crepo), "base.txt")
        self.assertEqual(dc["st"], "C")
        self.assertTrue(any("<<<<<<<" in ln[3] for h in dc["hunks"] for ln in h["lines"]))

        # 子模块改动
        sub_src = self._init_repo("subsrc")
        sup = self._init_repo("super")
        self._git(sup, "-c", "protocol.file.allow=always", "submodule", "add", str(sub_src), "libs/mod")
        self._git(sup, "commit", "-m", "add sub")
        (sup / "libs" / "mod" / "base.txt").write_text("dirty\n", encoding="utf-8")
        st_sm = gitview.status(str(sup), fresh=True)
        self.assertTrue(any(f["path"] == "libs/mod" for f in st_sm["files"]))
        d_sm = gitview.diff(str(sup), "libs/mod")
        self.assertTrue(any("Subproject commit" in ln[3] for h in d_sm["hunks"] for ln in h["lines"]))

    # 3. 路径逃逸拒绝 + 恶意 external diff / textconv / fsmonitor 不被执行
    def test_security_path_escape_and_malicious_git_config_never_executed(self):
        repo = self._init_repo("sec")
        outside = self.root / "secret.txt"
        outside.write_text("SECRET_OUTSIDE\n", encoding="utf-8")
        # 仓库内符号链接指向外部文件
        os.symlink(str(outside), str(repo / "link_out.txt"))

        for bad_dir in ("relative/path", "", "/etc", "/System", str(repo) + "\x00bad"):
            with self.assertRaises(gitview.Problem):
                gitview.status(bad_dir)

        for bad_path in ("../secret.txt", "/etc/passwd", ".git/config", "a/../../secret.txt", "link_out.txt", ""):
            with self.assertRaises(gitview.Problem):
                gitview.diff(str(repo), bad_path)

        # 配置恶意 diff.external、textconv、core.fsmonitor
        marker = self.root / "pwned.marker"
        evil = self.root / "evil.sh"
        evil.write_text(f"#!/bin/sh\necho PWN > '{marker}'\nexit 0\n", encoding="utf-8")
        evil.chmod(0o755)
        self._git(repo, "config", "diff.external", str(evil))
        self._git(repo, "config", "diff.evil.textconv", str(evil))
        self._git(repo, "config", "core.fsmonitor", str(evil))
        (repo / ".gitattributes").write_text("*.txt diff=evil\n", encoding="utf-8")
        (repo / "base.txt").write_text("line1\nchanged\nline3\n", encoding="utf-8")

        st = gitview.status(str(repo), fresh=True)
        self.assertTrue(st["repo"])
        d = gitview.diff(str(repo), "base.txt")
        self.assertGreater(d["add"], 0)
        self.assertFalse(marker.exists(), "恶意 diff.external/textconv/fsmonitor 不应被执行")

    # 4. Worktree 新建（HEAD / 已有分支 / origin 跟踪）、校验、报错、删除、脏目录、运行中保护、保留分支
    def test_worktree_add_origin_conflicts_dirty_running_and_preserve_branch(self):
        # 建一个 bare origin 仓库，推送一个远端分支 remote-only
        origin_bare = self.root / "origin.git"
        origin_bare.mkdir()
        self._git(origin_bare, "init", "--bare", "-b", "main")
        repo = self._init_repo("wtmain")
        self._git(repo, "remote", "add", "origin", str(origin_bare))
        self._git(repo, "push", "-u", "origin", "main")
        self._git(repo, "checkout", "-b", "remote-feat")
        (repo / "rf.txt").write_text("from remote\n", encoding="utf-8")
        self._git(repo, "add", "rf.txt")
        self._git(repo, "commit", "-m", "rf")
        self._git(repo, "push", "origin", "remote-feat")
        self._git(repo, "checkout", "main")
        self._git(repo, "branch", "-D", "remote-feat")
        self._git(repo, "fetch", "origin")

        # 非法分支名（- 开头 / check-ref-format 失败）
        for bad_br in ("-bad", "--help", "a..b", "bad branch", "foo/.lock"):
            with self.assertRaises(gitview.Problem):
                gitview.worktree(str(repo), "add", branch=bad_br)

        # 新建分支 feat/login -> <主仓库>-worktrees/feat-login
        res1 = gitview.worktree(str(repo), "add", branch="feat/login")
        self.assertTrue(res1["ok"])
        wt1 = Path(disk.full(res1["path"]))
        self.assertEqual(wt1.name, "feat-login")
        self.assertEqual(wt1.parent.name, "wtmain-worktrees")
        self.assertTrue(wt1.is_dir())

        # 分支已被别的 worktree 检出 -> 报错说清楚在哪个目录
        with self.assertRaises(gitview.Problem) as cm:
            gitview.worktree(str(repo), "add", branch="feat/login")
        self.assertIn("feat-login", str(cm.exception))

        # 目录已存在 -> 报错说清楚在哪个目录
        (wt1.parent / "taken").mkdir()
        with self.assertRaises(gitview.Problem) as cm2:
            gitview.worktree(str(repo), "add", branch="taken")
        self.assertIn("taken", str(cm2.exception))

        # 跟踪 origin/remote-feat
        res_rem = gitview.worktree(str(repo), "add", branch="remote-feat")
        self.assertTrue(res_rem["ok"])
        wt_rem = Path(disk.full(res_rem["path"]))
        self.assertTrue((wt_rem / "rf.txt").is_file())

        # 不能删除主仓库、不能删除非 worktree 目录
        with self.assertRaises(gitview.Problem):
            gitview.worktree(str(repo), "remove", path=str(repo))
        other_dir = self.root / "notawt"
        other_dir.mkdir()
        with self.assertRaises(gitview.Problem):
            gitview.worktree(str(repo), "remove", path=str(other_dir))

        # 有对话在里面运行时拒绝删除
        with self.assertRaises(gitview.Problem):
            gitview.worktree(str(repo), "remove", path=str(wt1), running_dirs_fn=lambda: {str(wt1)})

        # 脏目录：不带 force 返回 {dirty: True, files: n}
        (wt1 / "dirty1.txt").write_text("unsaved\n", encoding="utf-8")
        (wt1 / "base.txt").write_text("edited\n", encoding="utf-8")
        res_dirty = gitview.worktree(str(repo), "remove", path=str(wt1), force=False)
        self.assertTrue(res_dirty.get("dirty"))
        self.assertEqual(res_dirty.get("files"), 2)
        self.assertTrue(wt1.is_dir())

        # 带 force 删除，且分支 feat/login 仍保留
        res_rm = gitview.worktree(str(repo), "remove", path=str(wt1), force=True)
        self.assertTrue(res_rm["ok"])
        self.assertFalse(wt1.exists())
        br_check = self._git(repo, "show-ref", "--verify", "refs/heads/feat/login", check=False)
        self.assertEqual(br_check.returncode, 0, "删除 worktree 绝不能删除分支")

        # 已有本地分支 feat/login 可以直接检出到新 worktree
        res_re = gitview.worktree(str(repo), "add", branch="feat/login")
        self.assertTrue(res_re["ok"])
        self.assertTrue(Path(disk.full(res_re["path"])).is_dir())

        # 干净 worktree 直接删除
        res_clean = gitview.worktree(str(repo), "remove", path=res_re["path"], force=False)
        self.assertTrue(res_clean["ok"])

    # 5. 2 秒缓存、/api/list 绝不跑 git 且返回 repos 归属、HTTP 鉴权与接口联调
    def test_cache_no_git_in_list_and_http_api_auth(self):
        repo = self._init_repo("httpproj")
        wt_res = gitview.worktree(str(repo), "add", branch="dev")
        wt_dir = Path(disk.full(wt_res["path"]))

        # 2 秒内重复调用 status 只跑一次 git
        gitview._invalidate_cache()
        orig_run = gitview._run_git
        calls = []

        def spy_run(*a, **kw):
            calls.append(a)
            return orig_run(*a, **kw)

        with mock.patch.object(gitview, "_run_git", side_effect=spy_run):
            s1 = gitview.status(str(repo))
            n1 = len(calls)
            self.assertGreater(n1, 0)
            s2 = gitview.status(str(repo))
            self.assertEqual(len(calls), n1, "2 秒内同一目录不应重复跑 git")
            self.assertEqual(s1["v"], s2["v"])

        # /api/list 绝不跑 git，但通过 .git 文件识别 worktree -> 主仓库归属（哪怕主仓库没有对话）
        orig_sub = subprocess.run
        git_calls_in_list = []

        def guard_run(cmd, *a, **kw):
            if isinstance(cmd, (list, tuple)) and cmd and "git" in str(cmd[0]):
                git_calls_in_list.append(cmd)
            return orig_sub(cmd, *a, **kw)

        # 置顶 worktree 目录（主仓库未置顶也无对话），确保 repos 里两者都被识别
        disk.pin(str(wt_dir), True)
        try:
            with mock.patch.object(subprocess, "run", side_effect=guard_run):
                lst = server.listing("")
            self.assertEqual(git_calls_in_list, [], "/api/list 中绝不能运行 git")
            wt_short = disk.short(os.path.realpath(str(wt_dir)))
            main_short = disk.short(os.path.realpath(str(repo)))
            self.assertIn(wt_short, lst["repos"])
            self.assertTrue(lst["repos"][wt_short]["is_wt"])
            self.assertEqual(lst["repos"][wt_short]["main"], main_short)
            self.assertEqual(lst["repos"][wt_short]["branch"], "dev")
            self.assertIn(main_short, lst["repos"])
            self.assertFalse(lst["repos"][main_short]["is_wt"])
        finally:
            disk.pin(str(wt_dir), False)

        # HTTP 接口（含 403 鉴权：无令牌 / 错令牌 / 错 Host / 错 Origin）
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_port
        old_hosts = set(server.HOSTS)
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            def req(method, path, body=None, token=server.TOKEN, host=f"127.0.0.1:{port}", origin=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                hdrs = {"Host": host}
                if token is not None:
                    hdrs["X-Token"] = token
                if origin is not None:
                    hdrs["Origin"] = origin
                data = json.dumps(body).encode() if body is not None else None
                if data is not None:
                    hdrs["Content-Length"] = str(len(data))
                conn.request(method, path, body=data, headers=hdrs)
                resp = conn.getresponse()
                raw = resp.read().decode("utf-8", "replace")
                conn.close()
                try:
                    return resp.status, json.loads(raw)
                except ValueError:
                    return resp.status, raw

            qdir = quote(str(repo), safe="")
            # 鉴权拒绝
            self.assertEqual(req("GET", f"/api/git?dir={qdir}", token=None)[0], 403)
            self.assertEqual(req("GET", f"/api/git?dir={qdir}", token="wrong")[0], 403)
            self.assertEqual(req("GET", f"/api/git?dir={qdir}", host="evil.com:48204")[0], 403)
            self.assertEqual(req("GET", f"/api/git?dir={qdir}", origin="http://evil.com")[0], 403)
            self.assertEqual(req("POST", "/api/worktree", {"dir": str(repo), "action": "add", "branch": "x"}, token=None)[0], 403)
            self.assertEqual(req("POST", "/api/worktree", {"dir": str(repo), "action": "add", "branch": "x"}, origin="http://evil.com")[0], 403)

            # 正常读写
            (repo / "base.txt").write_text("line1\nhttp-edit\nline3\n", encoding="utf-8")
            code, gdata = req("GET", f"/api/git?dir={qdir}&fresh=1")
            self.assertEqual(code, 200)
            self.assertTrue(gdata["repo"])
            self.assertEqual(len(gdata["trees"]), 2)

            code, ddata = req("GET", f"/api/gitdiff?dir={qdir}&path=base.txt")
            self.assertEqual(code, 200)
            self.assertEqual(ddata["add"], 1)
            self.assertEqual(ddata["del"], 1)

            code, wadd = req("POST", "/api/worktree", {"dir": str(repo), "action": "add", "branch": "api/test"})
            self.assertEqual(code, 200)
            self.assertTrue(wadd["ok"])
            code, wrm = req("POST", "/api/worktree", {"dir": str(repo), "action": "remove", "path": wadd["path"], "force": False})
            self.assertEqual(code, 200)
            self.assertTrue(wrm["ok"])
        finally:
            srv.shutdown()
            srv.server_close()
            server.HOSTS = old_hosts

    # 6. >500 截断计数、纯改名、repo_info 切换分支 mtime 缓存失效、同一仓库并发 worktree 串行化
    def test_more_cap_pure_rename_repo_info_mtime_and_concurrent_worktree(self):
        repo = self._init_repo("edge")
        # 纯改名（100% 相同）
        (repo / "keep.py").rename(repo / "keep2.py")
        self._git(repo, "add", "keep.py", "keep2.py")
        d_pure = gitview.diff(str(repo), "keep2.py")
        self.assertEqual(d_pure["st"], "R")
        self.assertEqual(d_pure["old"], "keep.py")
        self.assertEqual(d_pure["hunks"], [])
        self.assertFalse(d_pure["bin"])
        self._git(repo, "commit", "-m", "pure rename")

        # repo_info 切换分支后 mtime 缓存能感知新分支
        info1 = gitview.repo_info(str(repo))
        self.assertEqual(info1["branch"], "main")
        self._git(repo, "checkout", "-b", "branch-two")
        info2 = gitview.repo_info(str(repo))
        self.assertEqual(info2["branch"], "branch-two")

        # 超过 500 个未跟踪文件时返回前 500 个且 more = 剩余数
        bulk = repo / "bulk"
        bulk.mkdir()
        for i in range(510):
            (bulk / f"f{i:03d}.txt").write_text("x\n", encoding="utf-8")
        st_many = gitview.status(str(repo), fresh=True)
        self.assertEqual(len(st_many["files"]), 500)
        self.assertEqual(st_many["more"], 10)
        shutil.rmtree(bulk)

        # 同一仓库并发新建 3 个 worktree：串行执行不冲突
        results = []
        errors = []

        def worker(br):
            try:
                results.append(gitview.worktree(str(repo), "add", branch=br))
            except Exception as ex:
                errors.append(ex)

        ts = [threading.Thread(target=worker, args=(f"par-{i}",)) for i in range(3)]
        for t in ts:
            t.start()
        for t in ts:
            t.join(timeout=15)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 3)
        for r in results:
            rm = gitview.worktree(str(repo), "remove", path=r["path"], force=False)
            self.assertTrue(rm["ok"])

    # 7. 前端 GIT_RULES 纯函数断言（用 node 验证，不跑任何浏览器）
    def test_frontend_git_helpers_with_node(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        m = re.search(r"/\* GIT_RULES_START \*/(.*?)/\* GIT_RULES_END \*/", html, re.S)
        self.assertIsNotNone(m, "index.html 缺少 GIT_RULES 区块")
        js = m.group(1) + r"""
const assert = require("assert");

// 1. 角标数字（>99 显示 99+）
assert.strictEqual(gitBadgeText(0), "");
assert.strictEqual(gitBadgeText(12), "12");
assert.strictEqual(gitBadgeText(99), "99");
assert.strictEqual(gitBadgeText(100), "99+");
assert.strictEqual(gitBadgeText(520), "99+");

// 2. 状态标签和颜色分类
assert.deepStrictEqual(gitStatusMeta("U"), {label:"新", cls:"add"});
assert.deepStrictEqual(gitStatusMeta("A"), {label:"A", cls:"add"});
assert.deepStrictEqual(gitStatusMeta("D"), {label:"D", cls:"del"});
assert.deepStrictEqual(gitStatusMeta("M"), {label:"M", cls:"mid"});
assert.deepStrictEqual(gitStatusMeta("R"), {label:"R", cls:"mid"});

// 3. 中间省略 & 排序
assert.strictEqual(gitMidEllipsis("src/ui", 32), "src/ui");
const mid = gitMidEllipsis("packages/very-long-directory/nested/components/diff", 24);
assert.ok(mid.includes("…") && mid.length <= 24, mid);
const sorted = gitSortFiles([{path:"z/a.js"}, {path:"a/b.js"}, {path:"a/a.js"}, {path:"root.md"}]);
assert.deepStrictEqual(sorted.map(x => x.path), ["root.md", "a/a.js", "a/b.js", "z/a.js"]);

// 4. worktree 目录预览与后端规则一致
assert.strictEqual(gitSafeWorktreeName("feat/login"), "feat-login");
assert.strictEqual(gitWorktreePreview("~/work/app", "feat/login"), "~/work/app-worktrees/feat-login");
assert.strictEqual(gitWorktreePreview("~/work/app", "   "), "");

// 5. 一对一增删行前后缀行内高亮
const pair1 = gitInlineDiff("const x = foo(1);", "const x = bar(1);");
assert.deepStrictEqual(pair1, {oldRange:[10, 13], newRange:[10, 13]});
assert.strictEqual(gitInlineDiff("completely different", "123456"), null);
const lines = [
  [" ", 1, 1, "a"],
  ["-", 2, null, "let x = 1;"],
  ["+", null, 2, "let x = 2;"],
  ["-", 3, null, "multi1"],
  ["-", 4, null, "multi2"],
  ["+", null, 3, "multiA"],
  ["+", null, 4, "multiB"],
];
const pairs = gitPairChanges(lines);
assert.deepStrictEqual(pairs.get(1), [8, 9]);
assert.deepStrictEqual(pairs.get(2), [8, 9]);
assert.strictEqual(pairs.has(3), false, "多对多不做行内对比");

// 6. 顶栏摘要文案
assert.strictEqual(gitSummaryText({repo:true, files:[{},{},{}], more:0, add:12, del:3, ahead:1, behind:0}), "3 个文件 · +12 −3 · ↑1");
assert.strictEqual(gitSummaryText({repo:true, files:[], more:0, add:0, del:0}), "没有未提交的改动");

// 7. 同仓库归组：主仓库有对话 + 主仓库无对话只有 worktree 有对话
const repoMap = {
  "~/app": {root:"~/app", main:"~/app", branch:"main", is_wt:false, main_missing:false},
  "~/app-worktrees/feat": {root:"~/app-worktrees/feat", main:"~/app", branch:"feat", is_wt:true, main_missing:false},
  "~/solo-worktrees/bug": {root:"~/solo-worktrees/bug", main:"~/solo", branch:"bug", is_wt:true, main_missing:false},
};
const grouped = gitGroupProjects([
  {path:"~/app", label:"app", count:2, gone:false, pinned:true},
  {path:"~/app-worktrees/feat", label:"feat", count:3, gone:false, pinned:false},
  {path:"~/solo-worktrees/bug", label:"bug", count:4, gone:false, pinned:false},
  {path:"~/other", label:"other", count:1, gone:false, pinned:false},
], repoMap);
assert.strictEqual(grouped.length, 3);
assert.strictEqual(grouped[0].path, "~/app");
assert.strictEqual(grouped[0].totalCount, 5);
assert.strictEqual(grouped[0].worktrees.length, 1);
assert.strictEqual(grouped[0].worktrees[0].branch, "feat");
assert.strictEqual(grouped[1].path, "~/solo");
assert.strictEqual(grouped[1].count, 0);
assert.strictEqual(grouped[1].totalCount, 4);
assert.strictEqual(grouped[1].worktrees[0].path, "~/solo-worktrees/bug");
assert.strictEqual(gitProjMatches("~/app-worktrees/feat", "~/app", repoMap), true);
assert.strictEqual(gitProjMatches("~/app", "~/app-worktrees/feat", repoMap), false);
assert.strictEqual(gitProjMatches("~/app-worktrees/feat", "~/app-worktrees/feat", repoMap), true);

console.log("NODE_GIT_RULES_OK");
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("NODE_GIT_RULES_OK", r.stdout)


class TestForkAndUsage(unittest.TestCase):
    """消息菜单用量、四来源分支、截断点、并发、损坏恢复、大文件性能与前端纯函数。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="fork_test_", dir=TMP_BASE))
        self.home = self.root / "home"
        self.home.mkdir(parents=True)
        self.cwd = self.home / "proj"
        self.cwd.mkdir(parents=True)
        self.orig = (
            server.HOME, server.PROJECTS, server.RUNNING, server.CACHE, server.MARKS, server.TRASH, server.FILES,
            agents.HOME, agents.FILE,
            pi.HOME, pi.ROOT,
            codex.HOME, codex.ROOT,
            agy.HOME, agy.ROOT,
            branch.FILE, branch.CODEX_CMD, branch.CODEX_TIMEOUT,
            side.FILE,
        )
        server.HOME = self.home
        server.PROJECTS = self.home / ".claude/projects"
        server.RUNNING = self.home / ".claude/sessions"
        server.CACHE = self.root / "cache.json"
        server.MARKS = self.root / "marks.json"
        server.TRASH = self.root / "trash"
        server.FILES = self.root / "files"
        agents.HOME = self.home
        agents.FILE = self.root / "agents.json"
        agents.invalidate()
        pi.HOME = self.home
        pi.ROOT = self.home / ".pi/agent"
        codex.HOME = self.home
        codex.ROOT = self.home / ".codex"
        agy.HOME = self.home
        agy.ROOT = self.home / ".gemini/antigravity-cli"
        branch.FILE = self.root / "branches.json"
        branch._cache["stamp"] = None
        branch.CODEX_CMD = None
        branch.CODEX_TIMEOUT = 40
        side.FILE = self.root / "sides.json"
        agy._index = {}
        agy._db_usage_cache.clear()
        codex._rows.clear()
        with server.lock:
            server.cache.clear()
            server.agy_cache.clear()
            server.pi_cache.clear()
        with server.chat_lock:
            server.chats.clear()

    def tearDown(self):
        (
            server.HOME, server.PROJECTS, server.RUNNING, server.CACHE, server.MARKS, server.TRASH, server.FILES,
            agents.HOME, agents.FILE,
            pi.HOME, pi.ROOT,
            codex.HOME, codex.ROOT,
            agy.HOME, agy.ROOT,
            branch.FILE, branch.CODEX_CMD, branch.CODEX_TIMEOUT,
            side.FILE,
        ) = self.orig
        agents.invalidate()
        branch._cache["stamp"] = None
        agy._index = {}
        agy._db_usage_cache.clear()
        codex._rows.clear()
        with server.lock:
            server.cache.clear()
            server.agy_cache.clear()
            server.pi_cache.clear()
        with server.chat_lock:
            server.chats.clear()
        shutil.rmtree(self.root, ignore_errors=True)

    def _proj_folder(self):
        return re.sub(r"[^a-zA-Z0-9]", "-", str(self.cwd))

    def _claude_path(self, sid, root=None):
        base = (Path(root) / "projects") if root else server.PROJECTS
        p = base / self._proj_folder() / f"{sid}.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def test_per_turn_usage_claude_pi_codex_agy(self):
        # 1. Claude: message.id 去重取最大 + 同一轮多条 text 块只在最后一条显示用量
        csid = "aaaa0001-0000-4000-8000-000000000001"
        cp = self._claude_path(csid)
        write_jsonl(cp, [
            {"type": "user", "uuid": "u-1", "sessionId": csid, "cwd": str(self.cwd), "timestamp": "2026-12-26T10:00:00Z",
             "message": {"role": "user", "content": "第一句"}},
            # 同一个 message.id 写两次，output 递增，应按 max 去重而非相加
            {"type": "assistant", "uuid": "a-1a", "sessionId": csid, "timestamp": "2026-12-26T10:00:01Z",
             "message": {"id": "msg_1", "model": "claude-sonnet-4-5", "stop_reason": "tool_use",
                         "usage": {"input_tokens": 100, "cache_creation_input_tokens": 50, "cache_read_input_tokens": 200, "output_tokens": 10},
                         "content": [{"type": "tool_use", "id": "tu1", "name": "Read", "input": {"file_path": "/a"}}]}},
            {"type": "assistant", "uuid": "a-1b", "sessionId": csid, "timestamp": "2026-12-26T10:00:02Z",
             "message": {"id": "msg_1", "model": "claude-sonnet-4-5", "stop_reason": "tool_use",
                         "usage": {"input_tokens": 100, "cache_creation_input_tokens": 50, "cache_read_input_tokens": 200, "output_tokens": 40},
                         "content": []}},
            {"type": "user", "uuid": "tr-1", "sessionId": csid, "timestamp": "2026-12-26T10:00:03Z",
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "ok"}]}},
            # 同一轮两条正式 text 块：第一条不应留 usage，最后一条合计 msg_1 + msg_2 + msg_3
            {"type": "assistant", "uuid": "a-2", "sessionId": csid, "timestamp": "2026-12-26T10:00:04Z",
             "message": {"id": "msg_2", "model": "claude-sonnet-4-5", "stop_reason": "end_turn",
                         "usage": {"input_tokens": 20, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 300, "output_tokens": 60},
                         "content": [{"type": "text", "text": "前半段回复"}]}},
            {"type": "assistant", "uuid": "a-3", "sessionId": csid, "timestamp": "2026-12-26T10:00:05Z",
             "message": {"id": "msg_3", "model": "claude-sonnet-4-5", "stop_reason": "end_turn",
                         "usage": {"input_tokens": 30, "cache_creation_input_tokens": 10, "cache_read_input_tokens": 400, "output_tokens": 90},
                         "content": [{"type": "text", "text": "最终回复"}]}},
            # synthetic 不计入
            {"type": "assistant", "uuid": "a-syn", "sessionId": csid, "timestamp": "2026-12-26T10:00:06Z",
             "message": {"id": "msg_syn", "model": "<synthetic>",
                         "usage": {"input_tokens": 9999, "output_tokens": 9999}, "content": []}},
            # 第二轮重置用量
            {"type": "user", "uuid": "u-2", "sessionId": csid, "timestamp": "2026-12-26T10:01:00Z",
             "message": {"role": "user", "content": "第二句"}},
            {"type": "assistant", "uuid": "a-4", "sessionId": csid, "timestamp": "2026-12-26T10:01:05Z",
             "message": {"id": "msg_4", "model": "claude-sonnet-4-5", "stop_reason": "end_turn",
                         "usage": {"input_tokens": 15, "cache_creation_input_tokens": 5, "cache_read_input_tokens": 1000, "output_tokens": 25},
                         "content": [{"type": "text", "text": "第二轮回复"}]}},
        ])
        ch = server.Chat(str(cp))
        ch.update()
        users = [b for b in ch.blocks if b["k"] == "user"]
        texts = [b for b in ch.blocks if b["k"] == "text"]
        self.assertEqual([u.get("at") for u in users], ["u-1", "u-2"])
        self.assertEqual(len(texts), 3)
        self.assertNotIn("usage", texts[0])
        self.assertEqual(texts[1]["usage"], {"in": 210, "out": 190, "cache": 900})
        self.assertEqual(texts[2]["usage"], {"in": 20, "out": 25, "cache": 1000})

        # 2. pi: usage 合计 + 跳过 error + at=entry_id
        psid = "bbbb0001-0000-4000-8000-000000000001"
        pp = pi.ROOT / "sessions/--proj--" / f"2026-12-26T10-00-00-000Z_{psid}.jsonl"
        write_jsonl(pp, [
            {"type": "session", "version": 3, "id": psid, "timestamp": "2026-12-26T10:00:00Z", "cwd": str(self.cwd)},
            {"type": "message", "id": "pu1", "parentId": None, "timestamp": "2026-12-26T10:00:01Z",
             "message": {"role": "user", "content": "pi 第一句"}},
            {"type": "message", "id": "pe1", "parentId": "pu1", "timestamp": "2026-12-26T10:00:02Z",
             "message": {"role": "assistant", "stopReason": "error", "errorMessage": "503",
                         "usage": {"input": 999, "output": 999}, "content": []}},
            {"type": "message", "id": "pa1", "parentId": "pu1", "timestamp": "2026-12-26T10:00:03Z",
             "message": {"role": "assistant", "stopReason": "toolUse",
                         "usage": {"input": 300, "cacheWrite": 100, "cacheRead": 500, "output": 50},
                         "content": [{"type": "toolCall", "id": "c1", "name": "read", "arguments": {"path": "a.py"}}]}},
            {"type": "message", "id": "ptr1", "parentId": "pa1", "timestamp": "2026-12-26T10:00:04Z",
             "message": {"role": "toolResult", "toolCallId": "c1", "content": [{"type": "text", "text": "ok"}]}},
            {"type": "message", "id": "pa2", "parentId": "ptr1", "timestamp": "2026-12-26T10:00:05Z",
             "message": {"role": "assistant", "stopReason": "stop",
                         "usage": {"input": 50, "cacheWrite": 0, "cacheRead": 800, "output": 70},
                         "content": [{"type": "text", "text": "第一段"}, {"type": "text", "text": "第二段"}]}},
        ])
        pc = pi.PiChat(str(pp))
        pc.update()
        p_users = [b for b in pc.blocks if b["k"] == "user"]
        p_texts = [b for b in pc.blocks if b["k"] == "text"]
        self.assertEqual([u.get("at") for u in p_users], ["pu1"])
        self.assertEqual(len(p_texts), 2)
        self.assertNotIn("usage", p_texts[0])
        self.assertEqual(p_texts[1]["usage"], {"in": 450, "out": 120, "cache": 1300})

        # 3. Codex: token_count 按 turn 合计 + total_tokens 重复上报去重 + at=turn_id
        xsid = "cccc0001-0000-4000-8000-000000000001"
        codex.ROOT.mkdir(parents=True, exist_ok=True)
        rollout = codex.ROOT / f"rollout-{xsid}.jsonl"
        write_jsonl(rollout, [
            {"timestamp": "2026-12-26T10:00:00Z", "type": "session_meta", "payload": {"id": xsid}},
            {"timestamp": "2026-12-26T10:00:01Z", "type": "turn_context", "payload": {"turn_id": "turn-1", "model": "gpt-5"}},
            {"timestamp": "2026-12-26T10:00:02Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 1000, "cached_input_tokens": 700, "cache_write_input_tokens": 0, "output_tokens": 100, "total_tokens": 1100},
                    "total_token_usage": {"total_tokens": 1100},
                }}},
            # 重复上报必须去重
            {"timestamp": "2026-12-26T10:00:03Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 1000, "cached_input_tokens": 700, "cache_write_input_tokens": 0, "output_tokens": 100, "total_tokens": 1100},
                    "total_token_usage": {"total_tokens": 1100},
                }}},
            {"timestamp": "2026-12-26T10:00:04Z", "type": "event_msg", "payload": {
                "type": "token_count", "info": {
                    "last_token_usage": {"input_tokens": 500, "cached_input_tokens": 400, "cache_write_input_tokens": 50, "output_tokens": 80, "total_tokens": 630},
                    "total_token_usage": {"total_tokens": 1730},
                }}},
        ])
        sc = sqlite3.connect(codex.ROOT / "state_5.sqlite")
        sc.execute("""CREATE TABLE threads (
            id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL, created_at INTEGER, updated_at INTEGER,
            source TEXT, model_provider TEXT, cwd TEXT, title TEXT, sandbox_policy TEXT, approval_mode TEXT,
            archived INTEGER DEFAULT 0, created_at_ms INTEGER, updated_at_ms INTEGER, thread_source TEXT,
            recency_at_ms INTEGER DEFAULT 0, name TEXT)""")
        sc.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (xsid, str(rollout), 1700000000, 1700000100, "cli", "openai", str(self.cwd), "Codex 标题",
                    "{}", "on-request", 0, 1700000000000, 1700000100000, None, 1700000100000, "Codex 标题"))
        sc.commit()
        sc.close()
        hc = sqlite3.connect(codex.ROOT / "thread_history_1.sqlite")
        hc.execute("""CREATE TABLE thread_items (
            thread_id TEXT, rollout_ordinal INTEGER, turn_id TEXT, item_type TEXT,
            created_at_ms INTEGER, completed_at_ms INTEGER, updated_at_ordinal INTEGER, item_json TEXT)""")
        hc.execute("""CREATE TABLE thread_turns (
            thread_id TEXT, rollout_ordinal INTEGER, turn_id TEXT, status TEXT, rollout_byte_offset INTEGER)""")
        hc.executemany("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)", [
            (xsid, 1, "turn-1", "userMessage", 1700000001000, 1700000001000, 1,
             json.dumps({"content": [{"type": "text", "text": "Codex 提问"}]})),
            (xsid, 2, "turn-1", "agentMessage", 1700000002000, 1700000002000, 2,
             json.dumps({"text": "第一段", "phase": "final_answer"})),
            (xsid, 3, "turn-1", "agentMessage", 1700000005000, 1700000005000, 3,
             json.dumps({"text": "最终段", "phase": "final_answer"})),
        ])
        hc.execute("INSERT INTO thread_turns VALUES (?,?,?,?,?)", (xsid, 1, "turn-1", "completed", 0))
        hc.commit()
        hc.close()

        xc = codex.CodexChat(xsid)
        xc.update()
        x_users = [b for b in xc.blocks if b["k"] == "user"]
        x_texts = [b for b in xc.blocks if b["k"] == "text"]
        self.assertEqual([u.get("at") for u in x_users], ["turn-1"])
        self.assertEqual(len(x_texts), 2)
        self.assertNotIn("usage", x_texts[0])
        # 第1次: fresh=300, write=0, out=100, cache=700; 第2次(lu_tot=inp+write+out=630): fresh=100, write=50 -> in=150, out=80, cache=400
        self.assertEqual(x_texts[1]["usage"], {"in": 450, "out": 180, "cache": 1100})

        # 日志很大时先出内容，用量在后台算好再补上
        with mock.patch.object(codex, "BIG_LOG", 1):
            bc = codex.CodexChat(xsid)
            bc.update()
            self.assertEqual(len([b for b in bc.blocks if b["k"] == "text"]), 2)
            bc._u_job[1].join(5)
            bc.update()
            self.assertEqual(bc.blocks[-1]["usage"], {"in": 450, "out": 180, "cache": 1100})

        # 从它分出来的对话只存新内容，前面那段按 history_base 接上，截断点之后的不带
        fsid = "cccc0001-0000-4000-8000-0000000000f1"
        froll = codex.ROOT / f"rollout-{fsid}.jsonl"
        write_jsonl(froll, [{"type": "session_meta", "payload": {"id": fsid, "history_base": {
            "thread_id": xsid, "end_ordinal_exclusive": 3, "end_byte_offset": rollout.stat().st_size}}}])
        sc = sqlite3.connect(codex.ROOT / "state_5.sqlite")
        sc.execute("INSERT INTO threads (id, rollout_path, archived) VALUES (?,?,0)", (fsid, str(froll)))
        sc.commit()
        sc.close()
        hc = sqlite3.connect(codex.ROOT / "thread_history_1.sqlite")
        fc = codex.CodexChat(fsid)
        fc.update()
        self.assertEqual([b["text"] for b in fc.blocks], ["Codex 提问", "第一段"])  # 还没说新话也能看到前面的
        hc.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)", (fsid, 7, "turn-9", "userMessage", 1, 1, 7,
                   json.dumps({"content": [{"type": "text", "text": "分支里的新话"}]})))
        hc.commit()
        hc.close()
        fc.update()
        self.assertEqual([b["text"] for b in fc.blocks], ["Codex 提问", "第一段", "分支里的新话"])
        self.assertEqual([x[1] for x in codex.user_items(fsid)], ["turn-1", "turn-9"])
        self.assertEqual((codex.holder(fsid, 1), codex.holder(fsid, 7)), (xsid, fsid))

        # 4. agy: 有 usage 就用，没有就不显示（绝不编数字）
        asid = "dddd0001-0000-4000-8000-000000000001"
        ap = agy.transcript(asid)
        write_jsonl(ap, [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-26T10:00:00Z",
             "content": "<USER_REQUEST>\n无用量轮\n</USER_REQUEST>"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T10:00:05Z",
             "content": "没有用量字段的回复"},
            {"step_index": 2, "type": "USER_INPUT", "created_at": "2026-12-26T10:01:00Z",
             "content": "<USER_REQUEST>\n有用量轮\n</USER_REQUEST>"},
            {"step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T10:01:05Z",
             "response_id": "r-1", "content": "带用量回复",
             "usage": {"input_tokens": 120, "cache_creation_input_tokens": 30, "cache_read_input_tokens": 400, "output_tokens": 55}},
        ])
        ac = server.AgyChat(str(ap))
        ac.update()
        a_users = [b for b in ac.blocks if b["k"] == "user"]
        a_texts = [b for b in ac.blocks if b["k"] == "text"]
        self.assertEqual([u.get("at") for u in a_users], ["0", "2"])
        self.assertNotIn("usage", a_texts[0])
        self.assertEqual(a_texts[1]["usage"], {"in": 150, "out": 55, "cache": 400})

    def test_claude_old_orphan_tool_does_not_truncate(self):
        """更早几轮被强行关掉、没有结果的工具调用，不能让分支从那里截断。"""
        sid = "aaaa0009-0000-4000-8000-000000000009"
        p = self._claude_path(sid)
        say = lambda u, t: {"type": "user", "uuid": u, "sessionId": sid, "cwd": str(self.cwd), "timestamp": "2026-12-26T10:00:00Z", "message": {"role": "user", "content": t}}
        ans = lambda u, c: {"type": "assistant", "uuid": u, "sessionId": sid, "timestamp": "2026-12-26T10:00:01Z", "message": {"id": u, "content": c}}
        write_jsonl(p, [say("u1", "一"), ans("a1", [{"type": "tool_use", "id": "lost", "name": "Bash", "input": {}}]),
                        say("u2", "二"), ans("a2", [{"type": "text", "text": "第二轮回复"}]),
                        say("u3", "三"), ans("a3", [{"type": "text", "text": "第三轮回复"}])])
        with mock.patch("server.running", return_value={}):
            for mode, want in (("edit", ["u1", "a1", "u2", "a2"]), ("new", ["u1", "a1", "u2", "a2", "u3", "a3"])):
                got = server.branch_chat(sid, "u3", mode)
                lines = [json.loads(x) for x in p.with_name(got["id"] + ".jsonl").read_text().splitlines()]
                self.assertEqual([x["uuid"] for x in lines], want)

    def test_claude_branch_modes_cutpoints_wrapper_and_lifecycle(self):
        sid = "aaaa0002-0000-4000-8000-000000000002"
        p = self._claude_path(sid)
        png_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        records = [
            # 噪声行（progress / ai-title / sidechain）应被过滤
            {"type": "progress", "uuid": "p-0", "sessionId": sid, "data": "noise"},
            {"type": "ai-title", "aiTitle": "Claude 原标题", "sessionId": sid},
            # 第 1 句（带图片 + auto entrypoint）
            {"type": "user", "uuid": "u-1", "sessionId": sid, "session_id": sid, "cwd": str(self.cwd),
             "entrypoint": "sdk-cli", "timestamp": "2026-12-26T10:00:00Z",
             "message": {"role": "user", "content": [
                 {"type": "text", "text": "第一句话原文"},
                 {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png_b64}},
             ]}},
            {"type": "assistant", "uuid": "a-side", "sessionId": sid, "isSidechain": True,
             "timestamp": "2026-12-26T10:00:01Z", "message": {"id": "ms", "content": [{"type": "text", "text": "sidechain"}]}},
            {"type": "assistant", "uuid": "a-1", "sessionId": sid, "timestamp": "2026-12-26T10:00:02Z",
             "message": {"id": "m1", "stop_reason": "tool_use",
                         "content": [{"type": "tool_use", "id": "tu1", "name": "Read", "input": {"file_path": "/x"}}]}},
            # 工具结果、isMeta、后台任务通知、peer 消息均不能当截断点
            {"type": "user", "uuid": "tr-1", "sessionId": sid, "timestamp": "2026-12-26T10:00:03Z",
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "res"}]}},
            {"type": "user", "uuid": "meta-1", "sessionId": sid, "isMeta": True, "timestamp": "2026-12-26T10:00:04Z",
             "message": {"role": "user", "content": "meta injected"}},
            {"type": "user", "uuid": "notif-1", "sessionId": sid, "timestamp": "2026-12-26T10:00:05Z",
             "message": {"role": "user", "content": "<task-notification><task-id>bg1</task-id><status>done</status></task-notification>"}},
            {"type": "user", "uuid": "peer-1", "sessionId": sid, "origin": {"kind": "peer"}, "timestamp": "2026-12-26T10:00:06Z",
             "message": {"role": "user", "content": "来自别的会话"}},
            {"type": "assistant", "uuid": "a-2", "sessionId": sid, "timestamp": "2026-12-26T10:00:07Z",
             "message": {"id": "m2", "stop_reason": "end_turn", "content": [{"type": "text", "text": "第一轮完整回复"}]}},
            # 压缩边界 + 摘要（位于第 1 轮之后、第 2 句之前）
            {"type": "system", "subtype": "compact_boundary", "uuid": "cb-1", "sessionId": sid,
             "timestamp": "2026-12-26T10:00:08Z", "compactMetadata": {"postTokens": 500}},
            {"type": "user", "uuid": "cs-1", "sessionId": sid, "isCompactSummary": True,
             "timestamp": "2026-12-26T10:00:09Z", "message": {"role": "user", "content": "压缩摘要内容"}},
            # 第 2 句（带图片，随后是一个被中断的轮次）
            {"type": "user", "uuid": "u-2", "sessionId": sid, "session_id": sid, "timestamp": "2026-12-26T10:01:00Z",
             "message": {"role": "user", "content": [
                 {"type": "text", "text": "第二句话原文"},
                 {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": png_b64}},
             ]}},
            {"type": "assistant", "uuid": "a-3", "sessionId": sid, "timestamp": "2026-12-26T10:01:01Z",
             "message": {"id": "m3", "stop_reason": "tool_use",
                         "content": [{"type": "tool_use", "id": "tu2", "name": "Bash", "input": {"command": "sleep 9"}}]}},
            {"type": "user", "uuid": "tr-2", "sessionId": sid, "timestamp": "2026-12-26T10:01:02Z",
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu2", "is_error": True,
                                                      "content": "[Request interrupted by user for tool use]"}]}},
            {"type": "user", "uuid": "int-2", "sessionId": sid, "timestamp": "2026-12-26T10:01:03Z",
             "message": {"role": "user", "content": "[Request interrupted by user]"}},
            # 第 3 句（最后一句）：末尾留下一个没有 tool_result 的多行 assistant tool_use
            {"type": "user", "uuid": "u-3", "sessionId": sid, "timestamp": "2026-12-26T10:02:00Z",
             "message": {"role": "user", "content": "第三句话"}},
            {"type": "assistant", "uuid": "a-4a", "sessionId": sid, "timestamp": "2026-12-26T10:02:01Z",
             "message": {"id": "m4", "content": [{"type": "text", "text": "正在查"}]}},
            {"type": "assistant", "uuid": "a-4b", "sessionId": sid, "timestamp": "2026-12-26T10:02:02Z",
             "message": {"id": "m4", "stop_reason": "tool_use",
                         "content": [{"type": "tool_use", "id": "tu_orphan", "name": "Bash", "input": {"command": "ls"}}]}},
        ]
        write_jsonl(p, records)
        os.chmod(p, 0o640)
        orig_bytes = p.read_bytes()

        with mock.patch("server.running", return_value={}):
            # 1) 第一句 edit -> 空白 #new-claude，带原文和图片，不写文件
            r1 = server.branch_chat(sid, "u-1", "edit")
            self.assertTrue(r1.get("blank"))
            self.assertEqual(r1["id"], "")
            self.assertEqual(r1["text"], "第一句话原文")
            self.assertEqual(len(r1["files"]), 1)
            self.assertTrue(Path(r1["files"][0]["path"]).is_file())
            self.assertEqual(branch.load(), {})

            # 2) 第一句 new -> 在压缩边界之前停，不复制 compact_boundary 和 isCompactSummary，但保留工具结果/isMeta/通知/peer
            r2 = server.branch_chat(sid, "u-1", "new")
            nid2 = r2["id"]
            self.assertTrue(nid2)
            self.assertEqual(r2["text"], "")
            dst2 = p.parent / f"{nid2}.jsonl"
            self.assertTrue(dst2.is_file())
            self.assertEqual(os.stat(dst2).st_mode & 0o777, 0o640)
            lines2 = [json.loads(x) for x in dst2.read_text(encoding="utf-8").splitlines()]
            uuids2 = [x.get("uuid") for x in lines2]
            self.assertEqual(uuids2, ["u-1", "a-1", "tr-1", "meta-1", "notif-1", "peer-1", "a-2"])
            self.assertTrue(all(x["sessionId"] == nid2 for x in lines2))
            self.assertEqual(lines2[0]["session_id"], nid2)

            # 3) 第二句 edit -> 位于压缩之后，应包含 compact_boundary 与 isCompactSummary，停止在 u-2 之前，带出 u-2 原文和图片
            r3 = server.branch_chat(sid, "u-2", "edit")
            nid3 = r3["id"]
            self.assertEqual(r3["text"], "第二句话原文")
            self.assertEqual(len(r3["files"]), 1)
            lines3 = [json.loads(x) for x in (p.parent / f"{nid3}.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual([x.get("uuid") for x in lines3],
                             ["u-1", "a-1", "tr-1", "meta-1", "notif-1", "peer-1", "a-2", "cb-1", "cs-1"])

            # 4) 第二句 new（中断的一轮）-> 保留中断轮，停止在 u-3 之前
            r4 = server.branch_chat(sid, "u-2", "new")
            nid4 = r4["id"]
            lines4 = [json.loads(x) for x in (p.parent / f"{nid4}.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(lines4[-1]["uuid"], "int-2")
            self.assertNotIn("u-3", [x.get("uuid") for x in lines4])

            # 5) 第三句（最后一句）new -> 末尾未完成 tool_use 整条 assistant (m4 的 a-4a & a-4b) 都被裁掉，保留 u-3
            r5 = server.branch_chat(sid, "u-3", "new")
            nid5 = r5["id"]
            lines5 = [json.loads(x) for x in (p.parent / f"{nid5}.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(lines5[-1]["uuid"], "u-3")
            self.assertNotIn("a-4a", [x.get("uuid") for x in lines5])
            self.assertNotIn("a-4b", [x.get("uuid") for x in lines5])

            # 6) 标题重名自动加数字，且 /api/list 返回 from:<parent>、不被当成 auto 隐藏
            data = server.listing("", auto=False)
            by_id = {row["id"]: row for row in data["rows"]}
            self.assertIn(nid2, by_id)
            self.assertIn(nid3, by_id)
            self.assertIn(nid4, by_id)
            self.assertEqual(by_id[nid2]["from"], sid)
            self.assertNotIn("from", by_id.get(sid, {}))
            self.assertEqual(by_id[nid2]["title"], "Claude 原标题 · 分支")
            self.assertEqual(by_id[nid3]["title"], "Claude 原标题 · 分支 2")
            self.assertEqual(by_id[nid4]["title"], "Claude 原标题 · 分支 3")

            # 7) 删除、恢复、彻底删除后清理 branches.json
            server.delete(nid5)
            server.bring_back(nid5)
            self.assertIn(nid5, branch.load())
            server.delete(nid5)
            def fake_trash(cmd, **kw):
                for arg in cmd[2:]:
                    shutil.rmtree(arg, ignore_errors=True)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            with mock.patch("subprocess.run", side_effect=fake_trash):
                server.purge([nid5])
            self.assertNotIn(nid5, branch.load())

        # 原文件一个字节未改
        self.assertEqual(p.read_bytes(), orig_bytes)
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o640)

        # 8) 套壳 Claude 同样支持 edit 和 new
        wdir = self.home / ".claude-wrapper"
        (wdir / "projects").mkdir(parents=True)
        agents.save({"id": "qwen", "name": "千问", "command": "qclaude", "dir": str(wdir), "color": "#615ced", "mark": "千"})
        wsid = "aaaa0003-0000-4000-8000-000000000003"
        wp = self._claude_path(wsid, root=wdir)
        write_jsonl(wp, [
            {"type": "user", "uuid": "wu-1", "sessionId": wsid, "cwd": str(self.cwd), "timestamp": "2026-12-26T10:00:00Z",
             "message": {"role": "user", "content": "套壳第一句"}},
            {"type": "assistant", "uuid": "wa-1", "sessionId": wsid, "timestamp": "2026-12-26T10:00:05Z",
             "message": {"id": "wm1", "stop_reason": "end_turn", "content": [{"type": "text", "text": "套壳回复 1"}]}},
            {"type": "user", "uuid": "wu-2", "sessionId": wsid, "cwd": str(self.cwd), "timestamp": "2026-12-26T10:01:00Z",
             "message": {"role": "user", "content": "套壳第二句"}},
            {"type": "assistant", "uuid": "wa-2", "sessionId": wsid, "timestamp": "2026-12-26T10:01:05Z",
             "message": {"id": "wm2", "stop_reason": "end_turn", "content": [{"type": "text", "text": "套壳回复 2"}]}},
        ])
        with mock.patch("server.running", return_value={}):
            we = server.branch_chat(wsid, "wu-2", "edit")
            wn = server.branch_chat(wsid, "wu-1", "new")
        self.assertTrue((wp.parent / f"{we['id']}.jsonl").is_file())
        self.assertTrue((wp.parent / f"{wn['id']}.jsonl").is_file())
        self.assertEqual(we["text"], "套壳第二句")
        self.assertEqual(wn["text"], "")

    def test_pi_branch_edit_and_new(self):
        psid = "bbbb0002-0000-4000-8000-000000000002"
        sdir = pi.ROOT / "sessions/--proj--"
        fp = sdir / f"2026-12-26T10-00-00-000Z_{psid}.jsonl"
        png_b64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        write_jsonl(fp, [
            {"type": "session", "version": 3, "id": psid, "timestamp": "2026-12-26T10:00:00.000Z", "cwd": str(self.cwd)},
            {"type": "message", "id": "u1", "parentId": None, "timestamp": "2026-12-26T10:00:01Z",
             "message": {"role": "user", "content": "pi 第一句"}},
            # 废弃的旁支（不是当前 leaf 的祖先，绝不能被复制）
            {"type": "message", "id": "abandoned", "parentId": "u1", "timestamp": "2026-12-26T10:00:02Z",
             "message": {"role": "assistant", "stopReason": "stop", "content": [{"type": "text", "text": "废弃分支"}]}},
            # 活跃主链
            {"type": "message", "id": "a1", "parentId": "u1", "timestamp": "2026-12-26T10:00:03Z",
             "message": {"role": "assistant", "stopReason": "stop", "content": [{"type": "text", "text": "主链回复 1"}]}},
            {"type": "message", "id": "u2", "parentId": "a1", "timestamp": "2026-12-26T10:01:00Z",
             "message": {"role": "user", "content": [
                 {"type": "text", "text": "pi 第二句"},
                 {"type": "image", "mimeType": "image/png", "data": png_b64},
             ]}},
            {"type": "message", "id": "a2", "parentId": "u2", "timestamp": "2026-12-26T10:01:05Z",
             "message": {"role": "assistant", "stopReason": "toolUse",
                         "content": [{"type": "toolCall", "id": "orphan_c", "name": "bash", "arguments": {"command": "ls"}}]}},
        ])
        os.chmod(fp, 0o600)
        orig_bytes = fp.read_bytes()

        with mock.patch("pi.running", return_value={}):
            # 第一句 edit -> blank
            b1 = server.branch_chat(psid, "u1", "edit")
            self.assertTrue(b1["blank"])
            self.assertEqual(b1["kind"], "pi")
            self.assertEqual(b1["text"], "pi 第一句")

            # 第二句 edit -> 沿祖先链取 u1 -> a1，不含 abandoned，带出 u2 原文和图片
            b2 = server.branch_chat(psid, "u2", "edit")
            nid2 = b2["id"]
            self.assertEqual(b2["text"], "pi 第二句")
            self.assertEqual(len(b2["files"]), 1)
            dst2 = pi.path_of(nid2)
            self.assertIsNotNone(dst2)
            self.assertEqual(dst2.parent, fp.parent)
            self.assertRegex(dst2.name, r"^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-\d{3}Z_" + re.escape(nid2) + r"\.jsonl$")
            self.assertEqual(os.stat(dst2).st_mode & 0o777, 0o600)
            recs2 = [json.loads(x) for x in dst2.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(recs2[0]["id"], nid2)
            self.assertEqual(recs2[0]["parentSession"], str(fp))
            self.assertEqual([r.get("id") for r in recs2[1:]], ["u1", "a1"])

            # 第一句 new -> 只到 u2 之前
            b3 = server.branch_chat(psid, "u1", "new")
            dst3 = pi.path_of(b3["id"])
            recs3 = [json.loads(x) for x in dst3.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r.get("id") for r in recs3[1:]], ["u1", "a1"])

            # 第二句 new -> 末尾未完成 toolCall (a2) 被裁掉，保留 u1, a1, u2
            b4 = server.branch_chat(psid, "u2", "new")
            dst4 = pi.path_of(b4["id"])
            recs4 = [json.loads(x) for x in dst4.read_text(encoding="utf-8").splitlines()]
            self.assertEqual([r.get("id") for r in recs4[1:]], ["u1", "a1", "u2"])

        self.assertEqual(fp.read_bytes(), orig_bytes)

    def test_codex_branch_edit_and_new_with_fake_server(self):
        xsid = "cccc0002-0000-4000-8000-000000000002"
        new_edit_id = "cccc0002-0000-4000-8000-000000000011"
        new_new_id = "cccc0002-0000-4000-8000-000000000012"
        codex.ROOT.mkdir(parents=True, exist_ok=True)
        img_file = self.cwd / "shot.png"
        img_file.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))

        state_db = codex.ROOT / "state_5.sqlite"
        hist_db = codex.ROOT / "thread_history_1.sqlite"
        sc = sqlite3.connect(state_db)
        sc.execute("""CREATE TABLE threads (
            id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL, created_at INTEGER, updated_at INTEGER,
            source TEXT, model_provider TEXT, cwd TEXT, title TEXT, sandbox_policy TEXT, approval_mode TEXT,
            archived INTEGER DEFAULT 0, created_at_ms INTEGER, updated_at_ms INTEGER, thread_source TEXT,
            recency_at_ms INTEGER DEFAULT 0, name TEXT)""")
        sc.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (xsid, str(codex.ROOT / "r.jsonl"), 1700000000, 1700000100, "cli", "openai", str(self.cwd), "Codex 源",
                    "{}", "on-request", 0, 1700000000000, 1700000100000, None, 1700000100000, "Codex 源"))
        sc.commit()
        sc.close()

        hc = sqlite3.connect(hist_db)
        hc.execute("""CREATE TABLE thread_items (
            thread_id TEXT, rollout_ordinal INTEGER, turn_id TEXT, item_type TEXT,
            created_at_ms INTEGER, completed_at_ms INTEGER, updated_at_ordinal INTEGER, item_json TEXT)""")
        hc.execute("""CREATE TABLE thread_turns (
            thread_id TEXT, rollout_ordinal INTEGER, turn_id TEXT, status TEXT, rollout_byte_offset INTEGER)""")
        hc.executemany("INSERT INTO thread_items VALUES (?,?,?,?,?,?,?,?)", [
            (xsid, 1, "turn-1", "userMessage", 1700000001000, 1700000001000, 1,
             json.dumps({"content": [{"type": "text", "text": "Codex 第一句"}]})),
            (xsid, 2, "turn-1", "agentMessage", 1700000002000, 1700000002000, 2,
             json.dumps({"text": "回复 1", "phase": "final_answer"})),
            (xsid, 3, "turn-2", "userMessage", 1700000003000, 1700000003000, 3,
             json.dumps({"content": [{"type": "text", "text": "Codex 第二句"}, {"type": "localImage", "path": str(img_file)}]})),
            (xsid, 4, "turn-2", "agentMessage", 1700000004000, 1700000004000, 4,
             json.dumps({"text": "回复 2", "phase": "final_answer"})),
            (xsid, 5, "turn-3", "userMessage", 1700000005000, 1700000005000, 5,
             json.dumps({"content": [{"type": "text", "text": "进行中第三句"}]})),
        ])
        hc.executemany("INSERT INTO thread_turns VALUES (?,?,?,?,?)", [
            (xsid, 1, "turn-1", "completed", 0),
            (xsid, 2, "turn-2", "completed", 0),
            (xsid, 3, "turn-3", "inProgress", 0),
        ])
        hc.commit()
        hc.close()

        rpc_log = self.root / "codex_rpc.jsonl"
        fake_codex = self.root / "fake_codex.py"
        fake_codex.write_text(f"""#!{sys.executable}
import json, sqlite3, sys
log_path = {str(rpc_log)!r}
state_db = {str(state_db)!r}
ids = [{new_edit_id!r}, {new_new_id!r}]
idx = 0
with open(log_path, "a", encoding="utf-8") as lf:
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        d = json.loads(raw)
        lf.write(json.dumps(d) + "\\n")
        lf.flush()
        if d.get("method") == "initialize":
            print(json.dumps({{"id": d["id"], "result": {{"userAgent": "fake"}}}}), flush=True)
        elif d.get("method") == "thread/fork":
            # 按已调用次数决定返回编号，并把新线程写入假 state DB
            cur = len(open(log_path, encoding="utf-8").read().splitlines())
            nid = ids[0] if cur <= 4 else ids[1]
            c = sqlite3.connect(state_db)
            c.execute("INSERT OR IGNORE INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (nid, "", 1700000200, 1700000200, "cli", "openai", {str(self.cwd)!r}, "forked",
                       "{{}}", "on-request", 0, 1700000200000, 1700000200000, None, 1700000200000, None))
            c.commit()
            c.close()
            print(json.dumps({{"id": d["id"], "result": {{"thread": {{"id": nid}}}}}}), flush=True)
""", encoding="utf-8")
        os.chmod(fake_codex, 0o755)
        branch.CODEX_CMD = [str(fake_codex), "app-server"]

        with mock.patch("codex.running", return_value={}):
            # 第一句 edit -> blank，不调 app-server
            b1 = server.branch_chat(xsid, "turn-1", "edit")
            self.assertTrue(b1["blank"])
            self.assertEqual(b1["text"], "Codex 第一句")
            self.assertFalse(rpc_log.exists())

            # 第二句 edit -> lastTurnId 应为 turn-1，带出图片
            b2 = server.branch_chat(xsid, "turn-2", "edit")
            self.assertEqual(b2["id"], new_edit_id)
            self.assertEqual(b2["text"], "Codex 第二句")
            self.assertEqual(len(b2["files"]), 1)

            # 第一句 new -> lastTurnId 应为 turn-1
            b3 = server.branch_chat(xsid, "turn-1", "new")
            self.assertEqual(b3["id"], new_new_id)
            self.assertEqual(b3["text"], "")

            # 进行中的 turn-3 不能 new
            with self.assertRaises(branch.Problem) as cm:
                server.branch_chat(xsid, "turn-3", "new")
            self.assertIn("做完", str(cm.exception))

        calls = [json.loads(x) for x in rpc_log.read_text(encoding="utf-8").splitlines()]
        forks = [c["params"] for c in calls if c.get("method") == "thread/fork"]
        self.assertEqual(forks, [
            {"threadId": xsid, "lastTurnId": "turn-1"},
            {"threadId": xsid, "lastTurnId": "turn-1"},
        ])

        # 超时保护：假脚本卡住时在超时后干净结束
        hang_codex = self.root / "hang_codex.py"
        hang_codex.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n", encoding="utf-8")
        os.chmod(hang_codex, 0o755)
        branch.CODEX_CMD = [str(hang_codex)]
        branch.CODEX_TIMEOUT = 0.4
        t0 = time.monotonic()
        with self.assertRaises(branch.Problem) as cm:
            branch.codex_app_server_fork(xsid, "turn-1", timeout=0.4)
        self.assertIn("超时", str(cm.exception))
        self.assertLess(time.monotonic() - t0, 3.0)

    def test_agy_branch_edit_and_new(self):
        asid = "dddd0002-0000-4000-8000-000000000002"
        (agy.ROOT / "conversations").mkdir(parents=True)
        (agy.ROOT / "conversations" / f"{asid}.db").write_bytes(b"")
        brain = agy.ROOT / "brain" / asid
        img_p = brain / "img.png"
        img_p.parent.mkdir(parents=True, exist_ok=True)
        img_p.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
        write_jsonl(agy.transcript(asid), [
            {"step_index": 0, "type": "USER_INPUT", "created_at": "2026-12-26T10:00:00Z",
             "content": "<USER_REQUEST>\nagy 第一句\n</USER_REQUEST>"},
            {"step_index": 1, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T10:00:05Z",
             "content": "agy 回复 1"},
            {"step_index": 2, "type": "USER_INPUT", "created_at": "2026-12-26T10:01:00Z",
             "content": "<USER_REQUEST>\nagy 第二句\n</USER_REQUEST>",
             "media": [{"mime_type": "image/png", "uri": str(img_p)}]},
            {"step_index": 3, "type": "PLANNER_RESPONSE", "created_at": "2026-12-26T10:01:05Z",
             "content": "agy 回复 2"},
        ])
        sc = sqlite3.connect(agy.ROOT / "conversation_summaries.db")
        sc.execute("""CREATE TABLE conversation_summaries (
            conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, step_count INTEGER,
            last_modified_time TEXT, workspace_uris TEXT, status TEXT, has_waiting_steps INTEGER,
            parent_conversation_id TEXT, spawner_conversation_id TEXT)""")
        sc.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (asid, "agy 标题", "agy 第一句", 4, "2026-12-26 10:01:05+00:00",
                    json.dumps([f"file://{self.cwd}"]), "IDLE", 0, "", ""))
        sc.commit()
        sc.close()

        with mock.patch("agy.running", return_value={}):
            # 第一句 edit -> blank
            b1 = server.branch_chat(asid, "0", "edit")
            self.assertTrue(b1["blank"])
            self.assertEqual(b1["kind"], "agy")
            self.assertEqual(b1["text"], "agy 第一句")

            # 第二句 edit -> carry Markdown 仅含第 1 轮，且带回第 2 句原文和图片
            b2 = server.branch_chat(asid, "2", "edit")
            self.assertIn("carry", b2)
            md2 = Path(b2["carry"]["path"]).read_text(encoding="utf-8")
            self.assertIn("agy 第一句", md2)
            self.assertIn("agy 回复 1", md2)
            self.assertNotIn("agy 第二句", md2)
            self.assertEqual(b2["text"], "agy 第二句")
            self.assertEqual(len(b2["files"]), 1)

            # 第一句 new -> carry Markdown 含第 1 轮，不含第 2 轮，text 为空
            b3 = server.branch_chat(asid, "0", "new")
            self.assertIn("carry", b3)
            md3 = Path(b3["carry"]["path"]).read_text(encoding="utf-8")
            self.assertIn("agy 回复 1", md3)
            self.assertNotIn("agy 第二句", md3)
            self.assertEqual(b3["text"], "")

        # 执行中的最后一轮 new 拒绝
        with mock.patch("agy.running", return_value={asid: {"status": "busy", "tty": "ttys001"}}):
            with self.assertRaises(branch.Problem):
                server.branch_chat(asid, "2", "new")

    def test_branch_validation_concurrency_corrupt_and_http(self):
        sid = "aaaa0004-0000-4000-8000-000000000004"
        p = self._claude_path(sid)
        write_jsonl(p, [
            {"type": "user", "uuid": "u-1", "sessionId": sid, "cwd": str(self.cwd), "timestamp": "2026-12-26T10:00:00Z",
             "message": {"role": "user", "content": "第一句"}},
            {"type": "assistant", "uuid": "a-1", "sessionId": sid, "timestamp": "2026-12-26T10:00:01Z",
             "message": {"id": "m1", "stop_reason": "tool_use", "content": [{"type": "tool_use", "id": "tu1", "name": "Read", "input": {"file_path": "/a"}}]}},
            {"type": "user", "uuid": "tr-1", "sessionId": sid, "timestamp": "2026-12-26T10:00:02Z",
             "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "r"}]}},
            {"type": "assistant", "uuid": "a-2", "sessionId": sid, "timestamp": "2026-12-26T10:00:03Z",
             "message": {"id": "m2", "stop_reason": "end_turn", "content": [{"type": "text", "text": "回复 1"}]}},
        ])

        # 1. branches.json 损坏时当空的，写入后自动恢复且权限 0600
        branch.FILE.write_text("{broken json!!!", encoding="utf-8")
        branch._cache["stamp"] = None
        self.assertEqual(branch.load(), {})
        branch.record("aaaa0004-0000-4000-8000-000000000099", sid, "u-1", "new", 1)
        self.assertEqual(os.stat(branch.FILE).st_mode & 0o777, 0o600)
        self.assertIn("aaaa0004-0000-4000-8000-000000000099", branch.load())
        branch.drop("aaaa0004-0000-4000-8000-000000000099")

        # 2. 伪造 at、工具结果 uuid、assistant uuid、子 Agent、废纸篓全拒绝
        with mock.patch("server.running", return_value={}):
            for bad_at in ("forged-uuid", "tr-1", "a-1", ""):
                with self.assertRaises((server.Fail, branch.Problem)):
                    server.branch_chat(sid, bad_at, "new")
            with self.assertRaises(server.Fail):
                server.branch_chat(f"{sid}.agent-abcdef12", "u-1", "new")

        # 3. 并发两次点击只建一个
        orig_fork = branch.fork_claude
        entered = threading.Event()
        release = threading.Event()
        call_count = [0]

        def slow_fork(*a, **kw):
            call_count[0] += 1
            entered.set()
            release.wait(timeout=5)
            return orig_fork(*a, **kw)

        results, errs = [], []
        def worker():
            try:
                results.append(server.branch_chat(sid, "u-1", "new"))
            except Exception as e:
                errs.append(e)

        with mock.patch("server.running", return_value={}), mock.patch("branch.fork_claude", side_effect=slow_fork):
            t1 = threading.Thread(target=worker)
            t2 = threading.Thread(target=worker)
            t1.start()
            self.assertTrue(entered.wait(timeout=5))
            t2.start()
            time.sleep(0.08)
            release.set()
            t1.join(timeout=5)
            t2.join(timeout=5)
        self.assertEqual(errs, [])
        self.assertEqual(call_count[0], 1)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["id"], results[1]["id"])
        self.assertEqual(len(branch.load()), 1)

        # 4. 废纸篓里的对话拒绝
        with mock.patch("server.running", return_value={}):
            server.delete(sid)
            with self.assertRaises(server.Fail):
                server.branch_chat(sid, "u-1", "new")
            server.bring_back(sid)

        # 5. HTTP 端点令牌/Origin/Host 校验（用随机临时端口，不碰固定端口）
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        old_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            def post(headers, body):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request("POST", "/api/branch", body=json.dumps(body).encode(), headers=headers)
                r = c.getresponse()
                data = json.loads(r.read().decode())
                c.close()
                return r.status, data

            # 缺令牌 403
            st, _ = post({"Host": f"127.0.0.1:{port}"}, {"id": sid, "at": "u-1", "mode": "new"})
            self.assertEqual(st, 403)
            # 跨站 Origin 403
            st, _ = post({"Host": f"127.0.0.1:{port}", "Origin": "http://evil.example", "X-Token": server.TOKEN},
                         {"id": sid, "at": "u-1", "mode": "new"})
            self.assertEqual(st, 403)
            # 合法请求 200
            with mock.patch("server.running", return_value={}):
                st, body = post({"Host": f"127.0.0.1:{port}", "X-Token": server.TOKEN},
                                {"id": sid, "at": "u-1", "mode": "new"})
            self.assertEqual(st, 200)
            self.assertTrue(body.get("id"))
        finally:
            server.HOSTS = old_hosts
            httpd.shutdown()
            httpd.server_close()

    def test_claude_70mb_streaming_performance(self):
        sid = "aaaa0005-0000-4000-8000-000000000005"
        p = self._claude_path(sid)
        # 构造 ~70MB 流式大文件
        pad = "a" * 50000
        with open(p, "wb") as f:
            f.write((json.dumps({"type": "user", "uuid": "u-big-1", "sessionId": sid, "cwd": str(self.cwd),
                                 "timestamp": "2026-12-26T10:00:00Z", "message": {"role": "user", "content": "大文件第一句"}}) + "\n").encode())
            tr_chunk = (json.dumps({"type": "user", "uuid": "tr-x", "sessionId": sid, "timestamp": "2026-12-26T10:00:01Z",
                                    "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t0", "content": pad}]}}) + "\n").encode()
            for i in range(1400):  # ~70MB
                f.write(tr_chunk.replace(b'"tr-x"', f'"tr-{i}"'.encode()))
            f.write((json.dumps({"type": "assistant", "uuid": "a-big-1", "sessionId": sid, "timestamp": "2026-12-26T10:00:02Z",
                                 "message": {"id": "m-big", "stop_reason": "end_turn", "content": [{"type": "text", "text": "大文件回复"}]}}) + "\n").encode())
            f.write((json.dumps({"type": "user", "uuid": "u-big-2", "sessionId": sid, "cwd": str(self.cwd),
                                 "timestamp": "2026-12-26T10:01:00Z", "message": {"role": "user", "content": "大文件第二句"}}) + "\n").encode())

        size_mb = p.stat().st_size / (1024 * 1024)
        self.assertGreaterEqual(size_mb, 65.0)
        t0 = time.perf_counter()
        res = branch.fork_claude(
            p, "u-big-2", "edit",
            is_human_fn=server.claude_human_user,
            save_file_fn=server._save_branch_file,
            is_busy_fn=lambda: False,
            kind="claude", cwd=str(self.cwd),
        )
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 1.5, f"70MB 流式分支耗时 {elapsed:.3f}s 超过 1.5s")
        self.assertTrue((p.parent / f"{res['id']}.jsonl").is_file())
        self.assertEqual(res["text"], "大文件第二句")

    def test_frontend_js_syntax_and_fork_helpers(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        # 1. 整段 <script> 语法检查
        m_all = re.search(r"<script>(.*)</script>", html, re.S)
        self.assertIsNotNone(m_all)
        js_file = self.root / "index_check.js"
        js_file.write_text(m_all.group(1), encoding="utf-8")
        chk = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr or chk.stdout)

        # 2. 纯函数断言：fmtTok / fmtUsage / usageTip
        m = re.search(r"/\* FORK_HELPERS_START \*/(.*?)/\* FORK_HELPERS_END \*/", html, re.S)
        self.assertIsNotNone(m, "index.html 缺少 FORK_HELPERS 区块")
        js = m.group(1) + r"""
const assert = require("assert");
assert.strictEqual(fmtTok(0), "0");
assert.strictEqual(fmtTok(999), "999");
assert.strictEqual(fmtTok(1000), "1.0k");
assert.strictEqual(fmtTok(1630), "1.6k");
assert.strictEqual(fmtTok(5012), "5.0k");
assert.strictEqual(fmtTok(24001), "24.0k");
assert.strictEqual(fmtTok(99949), "99.9k");
assert.strictEqual(fmtTok(99950), "100k");
assert.strictEqual(fmtTok(123456), "123k");
assert.strictEqual(fmtTok(999499), "999k");
assert.strictEqual(fmtTok(999500), "1.0M");
assert.strictEqual(fmtTok(1500000), "1.5M");
assert.strictEqual(fmtTok(120000000), "120M");

assert.strictEqual(fmtUsage({in: 5012, out: 1630, cache: 24001}), "↑5.0k ↓1.6k 缓存 24.0k");
assert.strictEqual(fmtUsage({in: 500, out: 200, cache: 0}), "↑500 ↓200");
assert.strictEqual(fmtUsage({in: 0, out: 0, cache: 0}), "");
assert.strictEqual(fmtUsage(null), "");

assert.strictEqual(usageTip({in: 5012, out: 1630, cache: 24001}), "这一轮：输入 5,012 · 输出 1,630 · 读缓存 24,001");
console.log("NODE_FORK_HELPERS_OK");
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("NODE_FORK_HELPERS_OK", r.stdout)


class TestFix6(unittest.TestCase):
    """fix6 分支 7 项后台修复的针对性单元测试。"""

    TINY_PNG = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+X2dIAAAAASUVORK5CYII="
    )

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ccdesk_fix6_", dir=TMP_BASE))
        self.cwd = self.root / "proj"
        self.cwd.mkdir()

        self._saved = {
            "server.PROJECTS": server.PROJECTS,
            "server.RUNNING": server.RUNNING,
            "server.TRASH": server.TRASH,
            "server.MARKS": server.MARKS,
            "server.CACHE": server.CACHE,
            "codex.ROOT": codex.ROOT,
            "agy.ROOT": agy.ROOT,
            "pi.ROOT": pi.ROOT,
            "side.FILE": side.FILE,
            "branch.FILE": branch.FILE,
            "docs.ROOT": docs.ROOT,
            "docs.IMAGES": docs.IMAGES,
            "library.DB": library.DB,
            "library.THUMB_DIR": library.THUMB_DIR,
            "library.LIB_DIR": library.LIB_DIR,
            "fulltext.PROJECTS": fulltext.PROJECTS,
        }
        server.PROJECTS = self.root / ".claude/projects"
        server.RUNNING = self.root / ".claude/sessions"
        server.TRASH = self.root / "trash"
        server.MARKS = self.root / "marks.json"
        server.CACHE = self.root / "cache.json"
        codex.ROOT = self.root / ".codex"
        agy.ROOT = self.root / ".gemini/antigravity-cli"
        pi.ROOT = self.root / ".pi/agent"
        side.FILE = self.root / "sides.json"
        branch.FILE = self.root / "branches.json"
        docs.ROOT = self.root / "docs"
        docs.IMAGES = docs.ROOT / "images"
        docs._seen.clear()
        library.DB = self.root / "library.db"
        library.THUMB_DIR = self.root / "lib-thumbs"
        library.LIB_DIR = self.root / "library"
        library._thumb_fail.clear()
        fulltext.PROJECTS = server.PROJECTS

        server.cache.clear()
        server.agy_cache.clear()
        server.pi_cache.clear()
        server.chats.clear()
        codex._rows.clear()
        agy._index.clear()
        with fulltext._gen_lock:
            fulltext._gens.clear()

    def tearDown(self):
        server.PROJECTS = self._saved["server.PROJECTS"]
        server.RUNNING = self._saved["server.RUNNING"]
        server.TRASH = self._saved["server.TRASH"]
        server.MARKS = self._saved["server.MARKS"]
        server.CACHE = self._saved["server.CACHE"]
        codex.ROOT = self._saved["codex.ROOT"]
        agy.ROOT = self._saved["agy.ROOT"]
        pi.ROOT = self._saved["pi.ROOT"]
        side.FILE = self._saved["side.FILE"]
        branch.FILE = self._saved["branch.FILE"]
        docs.ROOT = self._saved["docs.ROOT"]
        docs.IMAGES = self._saved["docs.IMAGES"]
        docs._seen.clear()
        library.DB = self._saved["library.DB"]
        library.THUMB_DIR = self._saved["library.THUMB_DIR"]
        library.LIB_DIR = self._saved["library.LIB_DIR"]
        library._thumb_fail.clear()
        fulltext.PROJECTS = self._saved["fulltext.PROJECTS"]
        server.cache.clear()
        server.agy_cache.clear()
        server.pi_cache.clear()
        server.chats.clear()
        codex._rows.clear()
        agy._index.clear()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_claude(self, sid, text="你好世界", extra_dir=False):
        folder = server.PROJECTS / re.sub(r"[^a-zA-Z0-9]", "-", str(self.cwd))
        p = folder / f"{sid}.jsonl"
        write_jsonl(p, [
            {"type": "ai-title", "aiTitle": "Claude 测试"},
            {"type": "user", "uuid": "u1", "timestamp": "2026-12-26T10:00:00Z", "cwd": str(self.cwd),
             "message": {"role": "user", "content": text}},
            {"type": "assistant", "uuid": "a1", "timestamp": "2026-12-26T10:00:02Z", "cwd": str(self.cwd),
             "message": {"id": "m1", "role": "assistant", "content": [{"type": "text", "text": "收到：" + text}]}},
        ])
        if extra_dir:
            ed = p.with_suffix("")
            ed.mkdir(parents=True, exist_ok=True)
            (ed / "note.txt").write_text("subdata", encoding="utf-8")
        return p

    def _make_agy(self, sid):
        conv_dir = agy.ROOT / "conversations"
        conv_dir.mkdir(parents=True, exist_ok=True)
        (conv_dir / f"{sid}.db").write_bytes(b"fake-db")
        tp = agy.transcript(sid)
        write_jsonl(tp, [
            {"type": "USER_INPUT", "step_index": 0, "created_at": "2026-12-26T10:00:00Z",
             "content": "<USER_REQUEST>\nagy 测试\n</USER_REQUEST>"},
            {"type": "PLANNER_RESPONSE", "step_index": 1, "created_at": "2026-12-26T10:00:02Z",
             "content": "agy 回复"},
        ])
        db_path = agy.ROOT / "conversation_summaries.db"
        c = sqlite3.connect(db_path)
        c.execute("""CREATE TABLE IF NOT EXISTS conversation_summaries (
            conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, step_count INTEGER,
            last_modified_time TEXT, workspace_uris TEXT, status TEXT, has_waiting_steps INTEGER,
            parent_conversation_id TEXT, spawner_conversation_id TEXT)""")
        c.execute("INSERT OR REPLACE INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?)",
                  (sid, "agy 测试", "agy 测试", 2, "2026-12-26 10:00:02+00:00",
                   json.dumps([f"file://{self.cwd}"]), "IDLE", 0, "", ""))
        c.commit()
        c.close()
        server.scan_agy()
        return tp

    def _make_pi(self, sid):
        sdir = pi.ROOT / "sessions" / "proj"
        sdir.mkdir(parents=True, exist_ok=True)
        p = sdir / f"20261226_{sid}.jsonl"
        write_jsonl(p, [
            {"type": "session", "cwd": str(self.cwd), "timestamp": "2026-12-26T10:00:00Z"},
            {"type": "message", "id": "p1", "parentId": None, "timestamp": "2026-12-26T10:00:01Z",
             "message": {"role": "user", "content": "pi 测试"}},
            {"type": "message", "id": "p2", "parentId": "p1", "timestamp": "2026-12-26T10:00:02Z",
             "message": {"role": "assistant", "stopReason": "endTurn", "content": "pi 回复"}},
        ])
        server.scan_pi()
        return p

    def _make_codex_trash(self, sid, title="已归档 Codex"):
        box = server.TRASH / sid
        box.mkdir(parents=True, exist_ok=True)
        (box / "info.json").write_text(json.dumps({
            "kind": "codex", "path": "", "deleted": time.time(),
            "summary": dict(server.blank(), title=title, cwds=[str(self.cwd)], ts="2026-12-26T10:00:00Z"),
        }, ensure_ascii=False))
        return box

    def _mark_side_branch(self, sid, parent_sid="99999999-9999-9999-9999-999999999999"):
        server.save_mark(sid, "star", True)
        side._change(lambda d: d.__setitem__(sid, {"parent": parent_sid, "title": "侧聊", "at": "2026-12-26T10:00:00Z"}))
        branch.record(sid, parent_sid, "u1", "new", 1)

    # ---------- 1. Codex 读库失败不误报删除/恢复成功 ----------

    def test_1_codex_sure_purge_delete_restore_errors_and_batch(self):
        init_fake_codex(codex.ROOT, str(self.cwd))
        codex.scan(server.blank)

        # codex.sure 在读库抛 OperationalError(locked) 时抛 Unsure，exists 行为不变返回 None
        with mock.patch.object(codex, "query", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(codex.Unsure) as ctx:
                codex.sure(CODEX_ARCH_SID, True)
            self.assertIn("暂时读不到 Codex 的记录，稍后再试", str(ctx.exception))
            self.assertIsNone(codex.exists(CODEX_ARCH_SID, True))

        # (a) purge：读库 locked 时不报成功，不删 info.json，不清 marks/side/branch
        box1 = self._make_codex_trash(CODEX_ARCH_SID)
        self._mark_side_branch(CODEX_ARCH_SID)
        with mock.patch.object(codex, "query", side_effect=sqlite3.OperationalError("database is locked")), \
             mock.patch.object(codex, "official") as m_off:
            with self.assertRaises(server.Fail) as ctx:
                server.purge([CODEX_ARCH_SID])
            self.assertIn("暂时读不到 Codex 的记录，稍后再试", str(ctx.exception))
            m_off.assert_not_called()
        self.assertTrue((box1 / "info.json").exists())
        self.assertIn(CODEX_ARCH_SID, server.marks())
        self.assertIn(CODEX_ARCH_SID, side.load())
        self.assertIn(CODEX_ARCH_SID, branch.load())

        # (b) purge：官方命令失败（库里仍存在），不删 info.json，不清 marks/side/branch
        with mock.patch.object(codex, "official", return_value="permission denied"):
            with self.assertRaises(server.Fail) as ctx:
                server.purge([CODEX_ARCH_SID])
            self.assertIn("permission denied", str(ctx.exception))
        self.assertTrue((box1 / "info.json").exists())
        self.assertIn(CODEX_ARCH_SID, server.marks())
        self.assertIn(CODEX_ARCH_SID, side.load())
        self.assertIn(CODEX_ARCH_SID, branch.load())

        # (b2) purge：存在未删分支时保留原有分支提示，且不删 info.json、不清 marks
        kid_sid = "33333333-3333-3333-3333-333333333338"
        c = sqlite3.connect(codex.ROOT / "state_5.sqlite")
        c.execute(
            "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (kid_sid, str(codex.ROOT / "rollout8.jsonl"), 1700000000, 1700000100, "cli", "openai",
             str(self.cwd), "分支", "{}", "on-request", 0, 1700000000000, 1700000100000, None, 1700000100000, "分支"),
        )
        c.commit()
        c.close()
        branch.record(kid_sid, CODEX_ARCH_SID, "t1", "new", 1)
        try:
            with mock.patch.object(codex, "official", return_value="has child"):
                with self.assertRaises(server.Fail) as ctx:
                    server.purge([CODEX_ARCH_SID])
                self.assertIn("先彻底删除那些分支", str(ctx.exception))
            self.assertTrue((box1 / "info.json").exists())
            self.assertIn(CODEX_ARCH_SID, server.marks())
        finally:
            branch.drop(kid_sid)

        # (c) purge：同一批里一个失败（locked）一个成功（第二个归档 Codex 真正删掉）
        sid_ok = "33333333-3333-3333-3333-333333333339"
        c = sqlite3.connect(codex.ROOT / "state_5.sqlite")
        c.execute(
            "INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sid_ok, str(codex.ROOT / "rollout9.jsonl"), 1700000000, 1700000100, "cli", "openai",
             str(self.cwd), "成功删", "{}", "on-request", 1, 1700000000000, 1700000100000, None, 1700000100000, "成功删"),
        )
        c.commit()
        c.close()
        box_ok = self._make_codex_trash(sid_ok, "成功删")
        self._mark_side_branch(sid_ok)

        orig_query = codex.query

        def query_fail_one(name, sql, args=()):
            if args and args[0] == CODEX_ARCH_SID:
                raise sqlite3.OperationalError("database is locked")
            return orig_query(name, sql, args)

        def fake_official_del(action, sid):
            if action == "delete" and sid == sid_ok:
                cc = sqlite3.connect(codex.ROOT / "state_5.sqlite")
                cc.execute("DELETE FROM threads WHERE id=?", (sid,))
                cc.commit()
                cc.close()
                return ""
            return "unexpected"

        with mock.patch.object(codex, "query", side_effect=query_fail_one), \
             mock.patch.object(codex, "official", side_effect=fake_official_del):
            with self.assertRaises(server.Fail) as ctx:
                server.purge([CODEX_ARCH_SID, sid_ok])
            self.assertIn("有 1 个对话没删掉", str(ctx.exception))
            self.assertIn("暂时读不到 Codex 的记录，稍后再试", str(ctx.exception))
        # 成功的那个已彻底清除
        self.assertFalse(box_ok.exists())
        self.assertNotIn(sid_ok, server.marks())
        self.assertNotIn(sid_ok, side.load())
        self.assertNotIn(sid_ok, branch.load())
        # 失败的那个完全保留
        self.assertTrue((box1 / "info.json").exists())
        self.assertIn(CODEX_ARCH_SID, server.marks())
        self.assertIn(CODEX_ARCH_SID, side.load())
        self.assertIn(CODEX_ARCH_SID, branch.load())

        # (d) restore_codex：读库 locked 时不报成功，不删 info.json，不清 marks
        with mock.patch.object(codex, "query", side_effect=sqlite3.OperationalError("database is locked")):
            with self.assertRaises(server.Fail) as ctx:
                server.restore(CODEX_ARCH_SID)
            self.assertIn("暂时读不到 Codex 的记录，稍后再试", str(ctx.exception))
        self.assertTrue((box1 / "info.json").exists())
        self.assertIn(CODEX_ARCH_SID, server.marks())

        # (e) delete_codex：归档后读库 locked 时不报成功，不删 info.json
        call_n = {"n": 0}
        def sure_fail_second(sid, archived=None):
            call_n["n"] += 1
            if call_n["n"] == 1:
                return (0, str(self.cwd))
            raise codex.Unsure("暂时读不到 Codex 的记录，稍后再试")

        with mock.patch.object(codex, "running", return_value={}), \
             mock.patch.object(codex, "sure", side_effect=sure_fail_second), \
             mock.patch.object(codex, "official", return_value=""):
            with self.assertRaises(server.Fail) as ctx:
                server.delete_codex(CODEX_SID)
            self.assertIn("暂时读不到 Codex 的记录，稍后再试", str(ctx.exception))
        self.assertTrue((server.TRASH / CODEX_SID / "info.json").exists())

        # (f) purge：真正删除成功
        def fake_del_arch(action, sid):
            cc = sqlite3.connect(codex.ROOT / "state_5.sqlite")
            cc.execute("DELETE FROM threads WHERE id=?", (sid,))
            cc.commit()
            cc.close()
            return ""

        with mock.patch.object(codex, "official", side_effect=fake_del_arch):
            msg = server.purge([CODEX_ARCH_SID])
        self.assertIn("已彻底删除 1 个对话", msg)
        self.assertFalse(box1.exists())
        self.assertNotIn(CODEX_ARCH_SID, server.marks())
        self.assertNotIn(CODEX_ARCH_SID, side.load())
        self.assertNotIn(CODEX_ARCH_SID, branch.load())

    # ---------- 2. 严格运行检查、网页终端拒绝、Claude 附属文件夹失败回滚 ----------

    def test_2_strict_running_timeout_web_term_and_claude_rollback(self):
        csid = "aaaa1111-1111-1111-1111-111111111111"
        asid = "aaaa2222-2222-2222-2222-222222222222"
        psid = "aaaa4444-4444-4444-4444-444444444444"
        c_path = self._make_claude(csid, extra_dir=True)
        a_path = self._make_agy(asid)
        p_path = self._make_pi(psid)
        init_fake_codex(codex.ROOT, str(self.cwd))
        codex.scan(server.blank)
        server.scan()

        # 给 Claude 造一个会话 pid 文件使 server.running() 会调用 ps
        server.RUNNING.mkdir(parents=True, exist_ok=True)
        (server.RUNNING / "99999.json").write_text(json.dumps({"pid": 99999, "sessionId": "other"}))

        timeout_err = subprocess.TimeoutExpired(cmd="ps", timeout=10)

        # (a) 四种来源超时：默认 strict=False 照旧返回 {}；strict=True 抛错；删除均拒绝且不移动文件
        with mock.patch.object(server.subprocess, "run", side_effect=timeout_err):
            self.assertEqual(server.running(), {})
            with self.assertRaises(server.Fail) as ctx:
                server.delete(csid)
            self.assertEqual(str(ctx.exception), "暂时确认不了它是不是还在运行，稍后再试")
        self.assertTrue(c_path.exists())
        self.assertFalse((server.TRASH / csid).exists())

        with mock.patch.object(codex.subprocess, "run", side_effect=timeout_err):
            self.assertEqual(codex.running(), {})
            with self.assertRaises(server.Fail) as ctx:
                server.delete_codex(CODEX_SID)
            self.assertEqual(str(ctx.exception), "暂时确认不了它是不是还在运行，稍后再试")
        self.assertFalse((server.TRASH / CODEX_SID).exists())

        with mock.patch.object(agy.subprocess, "run", side_effect=timeout_err):
            self.assertEqual(agy.running(), {})
            with self.assertRaises(server.Fail) as ctx:
                server.delete_agy(asid)
            self.assertEqual(str(ctx.exception), "暂时确认不了它是不是还在运行，稍后再试")
        self.assertTrue(a_path.exists())
        self.assertFalse((server.TRASH / asid).exists())

        with mock.patch.object(pi.subprocess, "run", side_effect=timeout_err):
            self.assertEqual(pi.running(), {})
            with self.assertRaises(server.Fail) as ctx:
                server.delete_pi(psid)
            self.assertEqual(str(ctx.exception), "暂时确认不了它是不是还在运行，稍后再试")
        self.assertTrue(p_path.exists())
        self.assertFalse((server.TRASH / psid).exists())

        # lsof 正常返回但没有匹配（退出码 1、stderr 为空）不算出错
        no_match = mock.Mock(returncode=1, stdout="", stderr="")
        with mock.patch.object(codex.subprocess, "run", return_value=no_match):
            self.assertEqual(codex.running(strict=True), {})
        with mock.patch.object(agy.subprocess, "run", return_value=no_match):
            self.assertEqual(agy.running(strict=True), {})

        # 没装工具（对应数据目录不存在）不算出错
        missing = self.root / "not_installed"
        with mock.patch.object(codex, "ROOT", missing), \
             mock.patch.object(agy, "ROOT", missing), \
             mock.patch.object(pi, "ROOT", missing):
            self.assertEqual(codex.running(strict=True), {})
            self.assertEqual(agy.running(strict=True), {})
            self.assertEqual(pi.running(strict=True), {})

        # running_dirs() 在任一来源超时时抛 Fail（拦住 worktree 删除）
        with mock.patch.object(server, "running", return_value={}), \
             mock.patch.object(agy, "running", return_value={}), \
             mock.patch.object(codex, "running", return_value={}), \
             mock.patch.object(pi, "running", side_effect=timeout_err):
            with self.assertRaises(server.Fail) as ctx:
                server.running_dirs()
            self.assertEqual(str(ctx.exception), "暂时确认不了它是不是还在运行，稍后再试")

        # (b) 网页里开着（term.of(sid) 返回对象）时四种来源都拒绝删除
        fake_t = mock.Mock()
        for fn, sid in ((server.delete, csid), (server.delete_codex, CODEX_SID),
                        (server.delete_agy, asid), (server.delete_pi, psid)):
            with mock.patch.object(term, "of", return_value=fake_t):
                with self.assertRaises(server.Fail) as ctx:
                    fn(sid)
                self.assertEqual(str(ctx.exception), "这个对话正在网页里运行，请先点“结束”再删除")
        self.assertTrue(c_path.exists())
        self.assertTrue(a_path.exists())
        self.assertTrue(p_path.exists())

        # (c) Claude 主文件移走后附属文件夹移动失败 -> 主文件移回原处，废纸篓不留半成品
        orig_move = shutil.move
        move_calls = {"n": 0}

        def fail_second_move(src, dst, *a, **kw):
            move_calls["n"] += 1
            if move_calls["n"] == 2:
                raise OSError("disk full")
            return orig_move(src, dst, *a, **kw)

        with mock.patch.object(server, "running", return_value={}), \
             mock.patch.object(term, "of", return_value=None), \
             mock.patch.object(server.shutil, "move", side_effect=fail_second_move):
            with self.assertRaises(server.Fail) as ctx:
                server.delete(csid)
            self.assertIn("disk full", str(ctx.exception))
        self.assertTrue(c_path.exists(), "主文件应已回滚回原位")
        self.assertTrue(c_path.with_suffix("").is_dir(), "附属文件夹应仍在原位")
        self.assertFalse((server.TRASH / csid).exists(), "废纸篓不应残留半成品")

    # ---------- 3. 文档同时保存加锁与唯一临时文件 ----------

    def test_3_docs_concurrent_save_and_dedup(self):
        first = docs.save(None, "# 初始标题\n初始内容", "")
        sid, old_base = first["id"], first["base"]

        # 两个线程用同一个旧版本同时保存不同内容：两份都在，一份 moved=True
        barrier = threading.Barrier(2)
        results = []
        errors = []

        def worker(text):
            try:
                barrier.wait(timeout=5)
                results.append(docs.save(sid, text, old_base))
            except BaseException as e:
                errors.append(e)

        t1 = threading.Thread(target=worker, args=("# 版本 A\n内容 A",))
        t2 = threading.Thread(target=worker, args=("# 版本 B\n内容 B",))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(sorted(r["moved"] for r in results), [False, True])
        saved_texts = {docs.read(r["id"])["text"] for r in results}
        self.assertEqual(saved_texts, {"# 版本 A\n内容 A", "# 版本 B\n内容 B"})
        self.assertEqual(len(list(docs.ROOT.glob("*.md"))), 2)
        self.assertEqual(list(docs.ROOT.glob("*.tmp")), [])

        # 两个线程用同一个旧版本同时保存相同内容：不多出一篇
        base2 = docs.save(sid, "# 共同内容\n一致", docs.read(sid)["base"])["base"]
        results2 = []
        barrier2 = threading.Barrier(2)

        def worker_same():
            try:
                barrier2.wait(timeout=5)
                results2.append(docs.save(sid, "# 相同保存\n完全一样", base2))
            except BaseException as e:
                errors.append(e)

        t3 = threading.Thread(target=worker_same)
        t4 = threading.Thread(target=worker_same)
        t3.start()
        t4.start()
        t3.join(timeout=10)
        t4.join(timeout=10)
        self.assertEqual(errors, [])
        self.assertEqual([r["moved"] for r in results2], [False, False])
        self.assertEqual({r["id"] for r in results2}, {sid})
        self.assertEqual(len(list(docs.ROOT.glob("*.md"))), 2)

        # 写失败时临时文件被清理
        with mock.patch.object(Path, "replace", side_effect=OSError("replace fail")):
            with self.assertRaises(OSError):
                docs.write(docs.file(sid), "bad")
        self.assertEqual(list(docs.ROOT.glob("*.tmp")), [])

    def test_docs_used_in_chats(self):
        a, b = "20261228-090339-1253", "20261227-073324-0c89"
        s = {"search": ""}
        docs.note(s, f"继续\n/Users/me/ccdesk/docs/{a}.md")
        docs.note(s, f"再看一遍\nC:\\ccdesk\\docs\\{b}.md\n/Users/me/ccdesk/docs/{a}.md")
        docs.note(s, f"《需求》（{b}.md）里的事")  # 只提名字、没带路径，不算
        docs.note(s, None)
        self.assertEqual(s["docs"], [a, b])
        # 升级前的缓存：从留着的原话补一次；补过的不动
        old = {"search": f"\n/users/me/ccdesk/docs/{a}.md"}
        docs.backfill(old)
        self.assertEqual(old["docs"], [a])
        keep = {"search": f"/docs/{a}.md", "docs": []}
        docs.backfill(keep)
        self.assertEqual(keep["docs"], [])
        self.assertEqual(docs.used([("s1", s), ("s2", old), ("s3", {})]), {a: ["s1", "s2"], b: ["s1"]})
        docs.ROOT.mkdir(exist_ok=True)
        docs.write(docs.file(a), "需求三\n- [ ] 一")
        row = next(d for d in docs.listing("", {a: ["s1"]}) if d["id"] == a)
        self.assertEqual(row["used"], ["s1"])
        self.assertEqual(docs.listing("")[0]["used"], [])
        # 四家的摘要都会记
        line = f"做这个\n/x/docs/{a}.md"
        c = server.blank()
        server.feed(c, json.dumps({"type": "user", "timestamp": "2026-12-28T01:00:00Z", "message": {"role": "user", "content": line}}).encode())
        g = server.blank()
        agy.feed(g, {"type": "USER_INPUT", "created_at": "2026-12-28T01:00:00Z", "content": f"<USER_REQUEST>\n{line}\n</USER_REQUEST>"})
        self.assertEqual((c["docs"], g["docs"]), ([a], [a]))

    # ---------- 4. disk.do("open", ...) 拦可执行文件 ----------

    def test_4_disk_open_blocks_executables_allows_plain_and_dir(self):
        d = self.cwd / "open_test"
        d.mkdir()
        sh_f = d / "run.sh"
        sh_f.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
        cmd_f = d / "go.command"
        cmd_f.write_text("#!/bin/sh\n", encoding="utf-8")
        exec_f = d / "mytool"
        exec_f.write_text("#!/bin/sh\n", encoding="utf-8")
        os.chmod(exec_f, 0o755)
        app_d = d / "Demo.app"
        app_d.mkdir()
        plain_f = d / "notes.md"
        plain_f.write_text("# hi\n", encoding="utf-8")
        html_f = d / "index.html"
        html_f.write_text("<h1>hi</h1>", encoding="utf-8")
        sub_d = d / "sub"
        sub_d.mkdir()

        calls = []
        with mock.patch.object(disk, "run", side_effect=lambda *a: calls.append(a)):
            for p in (sh_f, cmd_f, exec_f, app_d):
                calls.clear()
                msg = disk.do("open", str(p))
                self.assertEqual(msg, "这是可以运行的文件，已在访达中显示", f"{p.name} 应被拦")
                self.assertEqual(calls, [("/usr/bin/open", "-R", str(p))])

            for p in (plain_f, html_f, sub_d):
                calls.clear()
                msg = disk.do("open", str(p))
                self.assertEqual(msg, "已打开", f"{p.name} 应正常打开")
                self.assertEqual(calls, [("/usr/bin/open", os.path.realpath(p))])

    # ---------- 5. 缩略图使用独立令牌 THUMB ----------

    def test_5_thumb_token_isolation_and_frontend_fallback(self):
        img = self.cwd / "pic.png"
        img.write_bytes(self.TINY_PNG)
        img_id = library.act({"do": "add", "paths": [str(img)]})["ids"][0]
        self.assertNotEqual(server.TOKEN, server.THUMB)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        old_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            def req(method, path, token=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                hdr = {"X-Token": token} if token is not None else {}
                conn.request(method, path, headers=hdr)
                resp = conn.getresponse()
                raw = resp.read()
                conn.close()
                return resp.status, raw

            # 首页替换 __TOKEN__ 和 __THUMB__
            code, html_bytes = req("GET", "/")
            self.assertEqual(code, 200)
            html_text = html_bytes.decode("utf-8")
            self.assertIn(server.TOKEN, html_text)
            self.assertIn(server.THUMB, html_text)
            self.assertNotIn('"__THUMB__"', html_text)

            # 主令牌访问缩略图 -> 403
            self.assertEqual(req("GET", f"/lib-thumb/{img_id}?token={server.TOKEN}")[0], 403)
            self.assertEqual(req("GET", f"/lib-thumb/{img_id}", token=server.TOKEN)[0], 403)

            # THUMB 访问其他接口 -> 403
            self.assertEqual(req("GET", "/api/lib?noscan=1", token=server.THUMB)[0], 403)
            self.assertEqual(req("GET", "/api/list", token=server.THUMB)[0], 403)

            # 不带令牌访问缩略图 -> 403
            self.assertEqual(req("GET", f"/lib-thumb/{img_id}")[0], 403)

            # THUMB 访问缩略图 -> 200
            code, data = req("GET", f"/lib-thumb/{img_id}?token={server.THUMB}")
            self.assertEqual(code, 200)
            self.assertGreater(len(data), 0)
        finally:
            server.HOSTS = old_hosts
            httpd.shutdown()
            httpd.server_close()

        # 验证前端旧后台回退逻辑（占位符没被替换时退回 TOKEN；替换后用 THUMB）
        html_src = (REPO / "index.html").read_text(encoding="utf-8")
        m = re.search(r"const libThumbUrl=.*;", html_src)
        self.assertIsNotNone(m)
        expr = m.group(0)
        js = f"""
const assert = require("assert");
{{
  const TOKEN = "MAIN_TOK", THUMB = "THUMB_TOK";
  {expr}
  assert.ok(libThumbUrl({{id: 7, mtime: 1}}).includes("token=THUMB_TOK"));
}}
{{
  const TOKEN = "MAIN_TOK", THUMB = "__" + "THUMB__";
  {expr}
  assert.ok(libThumbUrl({{id: 7, mtime: 1}}).includes("token=MAIN_TOK"));
}}
console.log("THUMB_FALLBACK_OK");
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("THUMB_FALLBACK_OK", r.stdout)

    # ---------- 6. carry=1 按长度决定完整或精简 ----------

    def test_6_export_carry_short_and_long(self):
        short_sid = "66661111-1111-1111-1111-111111111111"
        long_sid = "66662222-2222-2222-2222-222222222222"
        self._make_claude(short_sid, text="简短对话内容")
        # 造一个超过 200 KB（按 UTF-8 字节）的大对话
        folder = server.PROJECTS / re.sub(r"[^a-zA-Z0-9]", "-", str(self.cwd))
        big_recs = [{"type": "ai-title", "aiTitle": "超长对话"}]
        chunk = "这是一段很长的中文讨论内容，用来撑大完整导出。" * 200
        for i in range(25):
            big_recs.append({
                "type": "user", "uuid": f"bu{i}", "timestamp": f"2026-12-26T10:{i:02d}:00Z", "cwd": str(self.cwd),
                "message": {"role": "user", "content": f"第 {i} 轮提问：{chunk}"},
            })
            big_recs.append({
                "type": "assistant", "uuid": f"ba{i}", "timestamp": f"2026-12-26T10:{i:02d}:10Z", "cwd": str(self.cwd),
                "message": {"id": f"bm{i}", "role": "assistant", "content": [{"type": "text", "text": f"第 {i} 轮回答：{chunk}"}]},
            })
        write_jsonl(folder / f"{long_sid}.jsonl", big_recs)
        server.scan()

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        old_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            def get_json(path):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn.request("GET", path, headers={"X-Token": server.TOKEN})
                resp = conn.getresponse()
                raw = resp.read()
                conn.close()
                return resp.status, json.loads(raw)

            code, d_short = get_json(f"/api/export?id={short_sid}&carry=1")
            self.assertEqual(code, 200)
            self.assertIs(d_short["brief"], False)
            self.assertIn("简短对话内容", d_short["text"])
            self.assertNotIn("精简记录", d_short["text"])

            code, d_long = get_json(f"/api/export?id={long_sid}&carry=1")
            self.assertEqual(code, 200)
            self.assertIs(d_long["brief"], True)
            self.assertIn("精简记录", d_long["text"])
            self.assertLessEqual(len(d_long["text"].encode("utf-8")), share.BRIEF_MAX_BYTES)
        finally:
            server.HOSTS = old_hosts
            httpd.shutdown()
            httpd.server_close()

    # ---------- 7. 按 who 隔离全文搜索 ----------

    def test_7_fulltext_who_isolation_cancel_and_cap(self):
        sid_a = "77771111-1111-1111-1111-111111111111"
        sid_b = "77772222-2222-2222-2222-222222222222"
        pa = self._make_claude(sid_a, text="UniqueTokenAlpha")
        pb = self._make_claude(sid_b, text="UniqueTokenBeta")
        files = [(sid_a, str(pa)), (sid_b, str(pb))]

        # 两个不同的 who 同时搜：互不打断，各自得到自己的结果
        entered = threading.Barrier(2)
        orig_search_claude = fulltext._search_claude

        def sync_claude(*a, **kw):
            entered.wait(timeout=5)
            return orig_search_claude(*a, **kw)

        out = {}
        with mock.patch.object(fulltext, "_search_claude", side_effect=sync_claude):
            t1 = threading.Thread(target=lambda: out.__setitem__(
                "A", fulltext.search("UniqueTokenAlpha", claude_files=files, agy_files=[], codex_ids=set(), pi_files=[], who="tab-A")
            ))
            t2 = threading.Thread(target=lambda: out.__setitem__(
                "B", fulltext.search("UniqueTokenBeta", claude_files=files, agy_files=[], codex_ids=set(), pi_files=[], who="tab-B")
            ))
            t1.start()
            t2.start()
            t1.join(timeout=10)
            t2.join(timeout=10)

        self.assertIn(sid_a, out["A"]["hits"])
        self.assertNotIn("cancelled", out["A"])
        self.assertIn(sid_b, out["B"]["hits"])
        self.assertNotIn("cancelled", out["B"])

        # 同一个 who 后发打断先发：先发返回 cancelled: True
        started = threading.Event()
        release = threading.Event()
        blocked_once = {"done": False}

        def slow_first(fl, rc, lc, lows, cancelled):
            if not blocked_once["done"]:
                blocked_once["done"] = True
                started.set()
                release.wait(timeout=5)
            return orig_search_claude(fl, rc, lc, lows, cancelled)

        first_res = {}
        with mock.patch.object(fulltext, "_search_claude", side_effect=slow_first):
            t_old = threading.Thread(target=lambda: first_res.__setitem__(
                "old", fulltext.search("UniqueTokenAlpha", claude_files=files, agy_files=[], codex_ids=set(), pi_files=[], who="tab-A")
            ))
            t_old.start()
            self.assertTrue(started.wait(timeout=5))
            # 另一个 who 取消不影响 tab-A
            fulltext.cancel("tab-OTHER")
            # 同一个 who 发新搜索打断旧搜索
            second_res = fulltext.search("UniqueTokenBeta", claude_files=files, agy_files=[], codex_ids=set(), pi_files=[], who="tab-A")
            release.set()
            t_old.join(timeout=10)

        self.assertEqual(first_res["old"], {"hits": {}, "partial": [], "cancelled": True})
        self.assertIn(sid_b, second_res["hits"])
        self.assertNotIn("cancelled", second_res)

        # HTTP /api/search?q=&who= 只取消自己的 who，且没带 who 共用默认值
        server.scan()
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        old_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()
        try:
            def get_search(qs):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn.request("GET", "/api/search?" + qs, headers={"X-Token": server.TOKEN})
                resp = conn.getresponse()
                raw = resp.read()
                conn.close()
                return resp.status, json.loads(raw)

            code, d1 = get_search("q=UniqueTokenAlpha&who=http-1")
            self.assertEqual(code, 200)
            self.assertIn(sid_a, d1["hits"])
            code, d2 = get_search("q=UniqueTokenBeta")
            self.assertEqual(code, 200)
            self.assertIn(sid_b, d2["hits"])
            code, d3 = get_search("q=&who=http-1")
            self.assertEqual(code, 200)
            self.assertEqual(d3, {"hits": {}, "partial": []})
        finally:
            server.HOSTS = old_hosts
            httpd.shutdown()
            httpd.server_close()

        # 计数字典有上限，不会无限增长
        for i in range(fulltext._MAX_WHO + 100):
            fulltext.cancel(f"w-{i}")
        self.assertLessEqual(len(fulltext._gens), fulltext._MAX_WHO)


class _FakeWebTerm:
    """只用来测 server.listing / webopen.json 的轻量假终端，不启动任何子进程。"""

    def __init__(self, sid, cwd, status="busy", kind="claude", alive=True, opening=False):
        self.sid = sid
        self.cwd = cwd
        self.kind = kind
        self.alive = alive
        self.opening = opening
        self.old = set()
        self._status = status

    def info(self):
        return {"sessionId": self.sid, "status": self._status}

    def stop(self):
        self.alive = False


class TestTodoDeliveryFindLost(unittest.TestCase):
    """待处理 live/lost、webopen.json、/api/lost 鉴权与 SENT_RULES / FIND_RULES 前端规则测试。"""

    def setUp(self):
        TMP_BASE.mkdir(exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="todo_", dir=TMP_BASE))
        self.proj = self.root / "proj"
        self.proj.mkdir()
        self.orig = (
            server.PROJECTS, server.MARKS, server.TRASH, server.WEBOPEN,
            server.CACHE, server.running, agy.running, codex.running, pi.running,
            list(term.terms), list(term.shells),
        )
        server.PROJECTS = self.root / "projects"
        server.MARKS = self.root / "marks.json"
        server.TRASH = self.root / "trash"
        server.WEBOPEN = self.root / "webopen.json"
        server.CACHE = self.root / "cache.json"
        server.cache.clear()
        server.agy_cache.clear()
        server.pi_cache.clear()
        server._live["at"] = 0
        server._list_last.clear()
        term.terms.clear()
        term.shells.clear()
        server.load_lost()
        server.running = lambda strict=False: {}
        agy.running = lambda strict=False: {}
        codex.running = lambda strict=False: {}
        pi.running = lambda strict=False: {}

    def tearDown(self):
        (
            server.PROJECTS, server.MARKS, server.TRASH, server.WEBOPEN,
            server.CACHE, server.running, agy.running, codex.running, pi.running,
            old_terms, old_shells,
        ) = self.orig
        term.terms[:] = old_terms
        term.shells[:] = old_shells
        server.cache.clear()
        server._live["at"] = 0
        server._list_last.clear()
        server.load_lost()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_claude(self, sid, title, ts="2026-12-26T10:00:00Z"):
        p = server.PROJECTS / "demo" / f"{sid}.jsonl"
        write_jsonl(p, [
            {"type": "user", "timestamp": ts, "cwd": str(self.proj), "message": {"role": "user", "content": title}},
            {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": [{"type": "text", "text": "好的"}]}},
        ])
        return p

    def test_live_unfiltered_affects_v_and_webopen_write(self):
        sid_a = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa1"
        sid_b = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa2"
        sh_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaa3"
        self._make_claude(sid_a, "对话甲")
        self._make_claude(sid_b, "对话乙")

        st_a = {"status": "busy"}
        server.running = lambda strict=False: {sid_a: {"pid": 99991, "tty": "ttys001", "since": 1000, "status": st_a["status"], "name": "", "job": None}}
        tb = _FakeWebTerm(sid_b, str(self.proj), status="waiting")
        term.terms.append(tb)
        term.shells.append(_FakeWebTerm(sh_id, str(self.proj), status="busy", kind="shell"))

        data1, v1 = server.shared_listing("完全搜不到的关键词xyz", False, None, "")
        self.assertEqual(data1["rows"], [])
        live_map = {x["id"]: x for x in data1["live"]}
        self.assertEqual(set(live_map), {sid_a, sid_b})
        self.assertNotIn(sh_id, live_map)
        for key in ("id", "kind", "title", "cwd", "status", "web", "auto", "side", "by", "missing"):
            self.assertIn(key, live_map[sid_a])
            self.assertIn(key, live_map[sid_b])
        self.assertEqual(live_map[sid_a]["status"], "busy")
        self.assertFalse(live_map[sid_a]["web"])
        self.assertEqual(live_map[sid_b]["status"], "waiting")
        self.assertTrue(live_map[sid_b]["web"])

        # webopen.json 已原子写入，权限 0600，只含网页对话不含普通终端
        self.assertTrue(server.WEBOPEN.exists())
        mode = server.WEBOPEN.stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)
        saved = json.loads(server.WEBOPEN.read_text(encoding="utf-8"))
        self.assertEqual(set(saved), {sid_b})
        self.assertEqual(saved[sid_b]["status"], "waiting")

        # 内容未变时再次 listing 不重写 webopen.json
        mt1 = server.WEBOPEN.stat().st_mtime_ns
        server._list_last.clear()
        server.listing("")
        mt2 = server.WEBOPEN.stat().st_mtime_ns
        self.assertEqual(mt1, mt2)

        # live 里某条状态变了，即便搜索结果仍为空，v 也要变
        st_a["status"] = "waiting"
        server._live["at"] = 0
        server._list_last.clear()
        data2, v2 = server.shared_listing("完全搜不到的关键词xyz", False, None, "")
        self.assertEqual(data2["rows"], [])
        self.assertNotEqual(v1, v2)
        self.assertEqual({x["id"]: x["status"] for x in data2["live"]}[sid_a], "waiting")

    def test_lost_scenarios_and_corrupt_file(self):
        s_busy = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb1"
        s_wait = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb2"
        s_shell = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb3"
        s_idle = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb4"
        s_miss = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb5"
        s_open = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbb6"
        for sid in (s_busy, s_wait, s_shell, s_idle, s_open):
            self._make_claude(sid, "测试 " + sid[-1])

        # 1. 模拟异常退出留下的 webopen.json
        server.WEBOPEN.write_text(json.dumps({
            s_busy: {"status": "busy", "at": 100},
            s_wait: {"status": "waiting", "at": 101},
            s_shell: {"status": "shell", "at": 102},
            s_idle: {"status": "idle", "at": 103},
            s_miss: {"status": "busy", "at": 104},
            s_open: {"status": "busy", "at": 105},
        }), encoding="utf-8")
        # s_open 已经在 term.terms 里，不应计入 lost
        term.terms.append(_FakeWebTerm(s_open, str(self.proj), status="busy"))
        server.load_lost()
        lost = server.listing("")["lost"]
        self.assertEqual(lost, sorted([s_busy, s_wait, s_shell]))

        # 2. 已经接回来的（正在运行）自动从 lost 去掉，停下来也不再回来
        server.running = lambda strict=False: {s_wait: {"pid": 99992, "tty": "ttys002", "since": 1000, "status": "idle", "name": "", "job": None}}
        server._live["at"] = 0
        self.assertEqual(server.listing("")["lost"], sorted([s_busy, s_shell]))
        server.running = lambda strict=False: {}
        server._live["at"] = 0
        self.assertEqual(server.listing("")["lost"], sorted([s_busy, s_shell]))

        # 连着重启两次，没看过的还在
        server.load_lost()
        self.assertEqual(server.listing("")["lost"], sorted([s_busy, s_shell]))

        # 3. 删掉的从 lost 去掉，且在废纸篓里不返回
        server.delete(s_shell)
        self.assertEqual(server.listing("")["lost"], [s_busy])

        # 4. 标为已看（单条 & 全部）
        server.mark_lost_seen({"id": s_busy})
        self.assertEqual(server.listing("")["lost"], [])

        # 5. 用户正常停止服务（clear_webopen）清空，重启不算中断
        term.terms.clear()
        term.terms.append(_FakeWebTerm(s_busy, str(self.proj), status="busy"))
        server.listing("")
        self.assertIn(s_busy, json.loads(server.WEBOPEN.read_text(encoding="utf-8")))
        server.clear_webopen()
        term.terms.clear()
        server.load_lost()
        self.assertEqual(server.listing("")["lost"], [])

        # 6. webopen.json 损坏或格式异常不报错
        for bad in ("{not json", "[1,2,3]", json.dumps({"not-a-uuid": {"status": "busy"}, s_busy: "bad"})):
            server.WEBOPEN.write_text(bad, encoding="utf-8")
            server.load_lost()
            self.assertEqual(server.listing("")["lost"], [])

    def test_lost_and_quit_http_api_auth(self):
        s1 = "cccccccc-cccc-cccc-cccc-ccccccccccc1"
        s2 = "cccccccc-cccc-cccc-cccc-ccccccccccc2"
        self._make_claude(s1, "接口测试一")
        self._make_claude(s2, "接口测试二")
        server.WEBOPEN.write_text(json.dumps({
            s1: {"status": "busy", "at": 100},
            s2: {"status": "waiting", "at": 101},
        }), encoding="utf-8")
        server.load_lost()

        srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        old_hosts = set(server.HOSTS)
        server.HOSTS.add(f"127.0.0.1:{port}")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            def req(method, path, body=None, token=server.TOKEN, origin=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                hdrs = {"Host": f"127.0.0.1:{port}"}
                if token is not None:
                    hdrs["X-Token"] = token
                if origin is not None:
                    hdrs["Origin"] = origin
                data = json.dumps(body).encode() if body is not None else None
                if data is not None:
                    hdrs["Content-Length"] = str(len(data))
                conn.request(method, path, body=data, headers=hdrs)
                resp = conn.getresponse()
                raw = resp.read().decode("utf-8")
                conn.close()
                return resp.status, json.loads(raw)

            # 无令牌 / 错令牌 / 错 Origin 均 403
            st, _ = req("POST", "/api/lost", {"id": s1}, token=None)
            self.assertEqual(st, 403)
            st, _ = req("POST", "/api/lost", {"id": s1}, token="wrong")
            self.assertEqual(st, 403)
            st, _ = req("POST", "/api/lost", {"id": s1}, origin="http://evil.example:9999")
            self.assertEqual(st, 403)

            # 非法编号 400
            st, _ = req("POST", "/api/lost", {"id": "not-uuid"})
            self.assertEqual(st, 400)
            st, _ = req("POST", "/api/lost", {"id": s1 + ".agent-abcdef12"})
            self.assertEqual(st, 400)

            # GET /api/list 返回 live 和 lost
            st, d = req("GET", "/api/list")
            self.assertEqual(st, 200)
            self.assertEqual(d["lost"], sorted([s1, s2]))
            self.assertIsInstance(d["live"], list)

            # 单条标为已看
            st, _ = req("POST", "/api/lost", {"id": s1})
            self.assertEqual(st, 200)
            st, d = req("GET", "/api/list")
            self.assertEqual(d["lost"], [s2])

            # 全部标为已看
            st, _ = req("POST", "/api/lost", {"all": True})
            self.assertEqual(st, 200)
            st, d = req("GET", "/api/list")
            self.assertEqual(d["lost"], [])

            # /api/quit 清空 webopen.json
            term.terms.append(_FakeWebTerm(s1, str(self.proj), status="busy"))
            req("GET", "/api/list")
            self.assertIn(s1, json.loads(server.WEBOPEN.read_text(encoding="utf-8")))
            st, _ = req("POST", "/api/quit", {})
            self.assertEqual(st, 200)
            th.join(timeout=3)
            self.assertEqual(json.loads(server.WEBOPEN.read_text(encoding="utf-8")), {})
        finally:
            server.HOSTS.clear()
            server.HOSTS.update(old_hosts)
            srv.shutdown()
            srv.server_close()

    def test_frontend_sent_rules_with_node(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        m = re.search(r"/\* SENT_RULES_START \*/(.*?)/\* SENT_RULES_END \*/", html, re.S)
        self.assertIsNotNone(m, "index.html 缺少 SENT_RULES 区块")
        js = m.group(1) + r"""
const assert = require("assert");

// 1. 两句一样的话只来了一条：只能确认第一条，第二条保留
{
  const items = [
    {text:"继续", files:[], at:10000, epoch:"e1", after:5, queued:false, idleAt:0, stuck:false},
    {text:"继续", files:[], at:11000, epoch:"e1", after:5, queued:false, idleAt:0, stuck:false},
  ];
  const blocks = [{i:6, k:"user", text:"继续", ts:12000}];
  const r = reconcileSent(items, blocks, {epoch:"e1", live:{on:true, status:"busy", age:20}, now:13000});
  assert.strictEqual(r.confirmed.length, 1);
  assert.strictEqual(r.keep.length, 1);
  assert.strictEqual(r.keep[0].at, 11000);
  // 第二条也来了之后两条都确认
  const r2 = reconcileSent(items, [...blocks, {i:8, k:"user", text:"继续", ts:14000}], {epoch:"e1", live:{on:true, status:"busy", age:20}, now:15000});
  assert.strictEqual(r2.confirmed.length, 2);
  assert.strictEqual(r2.keep.length, 0);
}

// 2. “继续”和“不要继续操作”
{
  // 旧块“不要继续操作”不能误确认新发的“继续”
  const oldOnly = reconcileSent(
    [{text:"继续", files:[], at:10000, epoch:"e1", after:5, queued:false}],
    [{i:2, k:"user", text:"不要继续操作", ts:1000}],
    {epoch:"e1", live:{on:true, status:"idle", age:30}, now:15000}
  );
  assert.strictEqual(oldOnly.confirmed.length, 0);
  assert.strictEqual(oldOnly.keep.length, 1);

  // 新来一条“不要继续操作”也不能误确认“继续”
  const diffMsg = reconcileSent(
    [{text:"继续", files:[], at:10000, epoch:"e1", after:5, queued:false}],
    [{i:6, k:"user", text:"不要继续操作", ts:11000}],
    {epoch:"e1", live:{on:true, status:"idle", age:30}, now:15000}
  );
  assert.strictEqual(diffMsg.confirmed.length, 0);

  // 先发“不要继续操作”再发“继续”，只来一条“不要继续操作”只确认第一条
  const twoSent = reconcileSent(
    [
      {text:"不要继续操作", files:[], at:10000, epoch:"e1", after:5, queued:false},
      {text:"继续", files:[], at:11000, epoch:"e1", after:5, queued:false},
    ],
    [{i:6, k:"user", text:"不要继续操作", ts:12000}],
    {epoch:"e1", live:{on:true, status:"idle", age:30}, now:15000}
  );
  assert.strictEqual(twoSent.confirmed.length, 1);
  assert.strictEqual(twoSent.confirmed[0].text, "不要继续操作");
  assert.strictEqual(twoSent.keep.length, 1);
  assert.strictEqual(twoSent.keep[0].text, "继续");
}

// 3. 附件（前后带图片标记或附件路径）与空白压缩
{
  const r = reconcileSent(
    [{text:"帮我看下  这张图", files:[{name:"a.png", path:"/tmp/a.png"}], at:10000, epoch:"e1", after:3, queued:false}],
    [{i:4, k:"user", text:"[Image #1] 帮我看下 这张图\n/tmp/a.png", ts:11000}],
    {epoch:"e1", live:{on:true, status:"busy", age:20}, now:12000}
  );
  assert.strictEqual(r.confirmed.length, 1);
  assert.strictEqual(r.keep.length, 0);
}

// 4. 只有附件没有文字：新出现的任意一个用户块就算，旧块不算
{
  const old = reconcileSent(
    [{text:"", files:[{name:"a.png", path:"/tmp/a.png"}], at:10000, epoch:"e1", after:4, queued:false}],
    [{i:4, k:"user", text:"旧消息", ts:9000}],
    {epoch:"e1", live:{on:true, status:"busy", age:20}, now:12000}
  );
  assert.strictEqual(old.confirmed.length, 0);
  const fresh = reconcileSent(
    [{text:"", files:[{name:"a.png", path:"/tmp/a.png"}], at:10000, epoch:"e1", after:4, queued:false}],
    [{i:4, k:"user", text:"旧消息", ts:9000}, {i:5, k:"user", text:"[Image #1]", ts:11000}],
    {epoch:"e1", live:{on:true, status:"busy", age:20}, now:12000}
  );
  assert.strictEqual(fresh.confirmed.length, 1);
}

// 5. 命令（/ 开头）：空闲超过 6 秒且 live.age > 12 或 waiting 时去掉
{
  const cmdItem = [{text:"/compact", files:[], at:10000, epoch:"e1", after:2, queued:false}];
  assert.strictEqual(reconcileSent(cmdItem, [], {epoch:"e1", live:{on:true, status:"idle", age:20}, now:15000}).keep.length, 1);
  assert.strictEqual(reconcileSent(cmdItem, [], {epoch:"e1", live:{on:true, status:"idle", age:20}, now:17000}).keep.length, 0);
  assert.strictEqual(reconcileSent(cmdItem, [], {epoch:"e1", live:{on:true, status:"waiting", age:5}, now:11000}).keep.length, 0);
}

// 6. 非命令消息：空闲超过 12 秒不消失，而是标 stuck=true
{
  const item = [{text:"你好", files:[], at:10000, epoch:"e1", after:2, queued:false, idleAt:0, stuck:false}];
  const r1 = reconcileSent(item, [], {epoch:"e1", live:{on:true, status:"idle", age:30}, now:20000});
  assert.strictEqual(r1.keep.length, 1);
  assert.strictEqual(r1.keep[0].stuck, false);
  const r2 = reconcileSent(item, [], {epoch:"e1", live:{on:true, status:"shell", age:30}, now:23000});
  assert.strictEqual(r2.keep.length, 1);
  assert.strictEqual(r2.keep[0].stuck, true);
}

// 7. 排队中：忙时不标 stuck；变空闲开始计时，超过 12 秒才标 stuck
{
  let cur = [{text:"下一句", files:[], at:10000, epoch:"e1", after:2, queued:true, idleAt:0, stuck:false}];
  // 忙了 40 秒仍排队中
  cur = reconcileSent(cur, [], {epoch:"e1", live:{on:true, status:"busy", age:60}, now:50000}).keep;
  assert.strictEqual(cur[0].stuck, false);
  assert.strictEqual(cur[0].idleAt, 0);
  // t=60000 变空闲：记下 idleAt=60000，还不 stuck
  cur = reconcileSent(cur, [], {epoch:"e1", live:{on:true, status:"idle", age:70}, now:60000}).keep;
  assert.strictEqual(cur[0].idleAt, 60000);
  assert.strictEqual(cur[0].stuck, false);
  // t=70000（空闲 10 秒）：还不 stuck
  cur = reconcileSent(cur, [], {epoch:"e1", live:{on:true, status:"idle", age:80}, now:70000}).keep;
  assert.strictEqual(cur[0].stuck, false);
  // t=73000（空闲 13 秒）：标 stuck
  cur = reconcileSent(cur, [], {epoch:"e1", live:{on:true, status:"idle", age:83}, now:73000}).keep;
  assert.strictEqual(cur[0].stuck, true);
}

// 8. epoch 变化：改用时间比（ts >= at - 5000）
{
  const at = Date.parse("2026-12-26T10:00:10.000Z");
  const items = [{text:"重启后", files:[], at, epoch:"e_old", after:99, queued:false}];
  // 旧块早于 at - 5s 不确认
  const rOld = reconcileSent(items, [{i:0, k:"user", text:"重启后", ts:"2026-12-26T10:00:04.000Z"}], {epoch:"e_new", live:{on:true, status:"idle", age:20}, now:at + 1000});
  assert.strictEqual(rOld.confirmed.length, 0);
  // 新块在 at - 5s 之后确认
  const rNew = reconcileSent(items, [{i:1, k:"user", text:"重启后", ts:"2026-12-26T10:00:07.000Z"}], {epoch:"e_new", live:{on:true, status:"idle", age:20}, now:at + 1000});
  assert.strictEqual(rNew.confirmed.length, 1);
}

// 9. 迟到的确认：已标 stuck 的消息后来对上了自动去掉
{
  const stuck = [{text:"迟到消息", files:[], at:10000, epoch:"e1", after:2, queued:false, idleAt:0, stuck:true}];
  const r = reconcileSent(stuck, [{i:3, k:"user", text:"迟到消息", ts:30000}], {epoch:"e1", live:{on:true, status:"idle", age:50}, now:35000});
  assert.strictEqual(r.confirmed.length, 1);
  assert.strictEqual(r.keep.length, 0);
}

console.log("NODE_SENT_RULES_OK");
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("NODE_SENT_RULES_OK", r.stdout)

    def test_frontend_find_rules_with_node(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        m = re.search(r"/\* FIND_RULES_START \*/(.*?)/\* FIND_RULES_END \*/", html, re.S)
        self.assertIsNotNone(m, "index.html 缺少 FIND_RULES 区块")
        js = m.group(1) + r"""
const assert = require("assert");

// 1. 分词：空白分开、不分大小写、去重
assert.deepStrictEqual(findWords("  Foo   bar  FOO "), ["foo", "bar"]);
assert.deepStrictEqual(findWords("   "), []);

// 2. 只匹配 user 和 text，且同一条消息包含全部关键词才算一处
const blocks = [
  {i:0, k:"user", text:"Hello World"},
  {i:1, k:"steps", text:"hello world in steps", items:[["tool","Bash","hello world"]]},
  {i:2, k:"text", text:"Only hello here"},
  {i:3, k:"text", text:"Only world here"},
  {i:4, k:"note", text:"hello world note"},
  {i:5, k:"text", text:"WORLD meets HELLO again"},
  {i:6, k:"image", text:"hello world"},
];
assert.deepStrictEqual(findMatches(blocks, "hello   world"), [0, 5]);
// 命中只在 steps/note 里、正文没有时返回空数组
assert.deepStrictEqual(findMatches(blocks, "in steps"), []);
assert.deepStrictEqual(findMatches(blocks, ""), []);

// 3. 循环步进
assert.strictEqual(findStep(0, 1, 3), 1);
assert.strictEqual(findStep(2, 1, 3), 0);
assert.strictEqual(findStep(0, -1, 3), 2);
assert.strictEqual(findStep(0, 1, 0), -1);

// 4. 文本区间与重叠合并
assert.deepStrictEqual(findRangesInText("Hello World hello", ["hello", "world"]), [[0, 5], [6, 11], [12, 17]]);
assert.deepStrictEqual(findRangesInText("abcdef", ["abc", "bcd"]), [[0, 4]]);
assert.deepStrictEqual(findRangesInText("没有匹配", ["xyz"]), []);

{const L=[{i:0,k:"text",text:"见 [链接](https://a.com/iphone_(x)) 好"},{i:1,k:"steps",items:[["tool","iPhone"],["text","换到 iPhone 上"]]}];
if(JSON.stringify(findMatches(L,"iphone"))!=="[1]"||JSON.stringify(findMatches([L[0]],"iphone"))!=="[0]")throw Error("链接地址里的命中")}
console.log("NODE_FIND_RULES_OK");
"""
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr or r.stdout)
        self.assertIn("NODE_FIND_RULES_OK", r.stdout)

    def test_frontend_todo_syntax_and_constraints(self):
        html = (REPO / "index.html").read_text(encoding="utf-8")
        scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 2)
        r = subprocess.run(["node", "--check"], input=scripts[1], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        css = re.search(r"<style>(.*?)</style>", html, re.S).group(1)
        self.assertNotIn("prefers-color-scheme", css)
        self.assertIn("inbox:", html)


class TestKeeperAndCodexBorn(unittest.TestCase):
    """keeper 独立终端托管、断线重连、普通终端与 Codex born 认领测试。"""

    def setUp(self):
        import hashlib, signal, socket, struct, zlib
        self._mods = (hashlib, signal, socket, struct, zlib)
        self.tmp = Path(tempfile.mkdtemp(prefix="keep_t_", dir=TMP_BASE))
        tag = zlib.crc32(str(self.tmp).encode())
        base = TMP_BASE
        ks = base / f"ccdesk-t-{tag:08x}.keep"
        ds = base / f"ccdesk-t-{tag:08x}.sock"
        self.keep_sock = ks
        self.door_sock = ds
        self._orig_keep = term.KEEP_SOCK
        self._orig_door = term.DOOR
        self._orig_script = term.KEEPER_SCRIPT
        self._orig_most = term.MOST_SHELLS
        term.KEEP_SOCK = self.keep_sock
        term.DOOR = self.door_sock
        term.KEEPER_SCRIPT = REPO / "keeper.py"
        term._keeper.close()
        term.terms.clear()
        term.shells.clear()
        self._extra_procs = []

    def tearDown(self):
        _, signal, _, _, _ = self._mods
        for p in self._extra_procs:
            if p.poll() is None:
                try:
                    p.kill()
                except OSError:
                    pass
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
        try:
            term.stop_all(quit_keeper=True)
        except Exception:
            pass
        term._keeper.close()
        term.terms.clear()
        term.shells.clear()
        for p in (self.keep_sock, Path(f"{self.keep_sock}.lock"), Path(f"{self.keep_sock}.log"), self.door_sock):
            try:
                p.unlink()
            except OSError:
                pass
        term.KEEP_SOCK = self._orig_keep
        term.DOOR = self._orig_door
        term.KEEPER_SCRIPT = self._orig_script
        term.MOST_SHELLS = self._orig_most
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _wait(self, pred, timeout=5.0, step=0.03):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred():
                return True
            time.sleep(step)
        return bool(pred())

    def test_00_child_inherits_clean_state(self):
        """子进程不能带上托管进程的收紧权限和“忽略 SIGHUP”；退出前最后几行不能丢。"""
        code = (
            "import os, signal\n"
            "u = os.umask(0); os.umask(u)\n"
            "print('UMASK=%o HUP=%s' % (u, signal.getsignal(signal.SIGHUP) == signal.SIG_DFL), flush=True)\n"
            "print('x' * 3000 + 'LAST-LINE', flush=True)\n"
        )
        now = os.umask(0o022)
        try:
            ts = [term.start(f"t-clean-{i}", str(self.tmp), [sys.executable, "-u", "-c", code], "claude", True) for i in range(6)]
        finally:
            os.umask(now)
        for t in ts:
            self.assertIsNotNone(t.kid)
            self.assertTrue(self._wait(lambda: not t.alive, 10))
            self.assertIn(b"UMASK=22 HUP=True", bytes(t.buf))
            self.assertIn(b"LAST-LINE", bytes(t.buf))
        self.assertEqual(self.keep_sock.stat().st_mode & 0o777, 0o600)

    def test_01_basic_lifecycle(self):
        script = (
            "import os, signal, sys\n"
            "def show(*a): sz = os.get_terminal_size(); print(f'SZ={sz.columns}x{sz.lines}', flush=True)\n"
            "signal.signal(signal.SIGWINCH, show)\n"
            "print('READY', flush=True)\n"
            "line = sys.stdin.readline().strip()\n"
            "print('ECHO:' + line, flush=True)\n"
            "show()\n"
            "sys.exit(7)\n"
        )
        t = term.start("t-basic-1", str(self.tmp), [sys.executable, "-u", "-c", script], "claude", True)
        self.assertIsNotNone(t.kid)
        self.assertGreater(t.proc.pid, 0)
        self.assertTrue(self._wait(lambda: b"READY" in t.buf))
        t.resize(92, 27)
        time.sleep(0.08)
        t.write(b"hello_keeper\n")
        self.assertTrue(self._wait(lambda: not t.alive, timeout=5.0))
        self.assertEqual(t.code, 7)
        out = t.look()
        self.assertIn("ECHO:hello_keeper", out)
        self.assertIn("SZ=92x27", out)
        self.assertEqual(os.stat(self.keep_sock).st_mode & 0o777, 0o600)

    def test_02_server_sigkill_restore(self):
        _, signal, _, _, _ = self._mods
        ticker = self.tmp / "ticker.py"
        ticker.write_text(
            "import select, sys, time\n"
            "n = 0\n"
            "while True:\n"
            "    print(f'NUM={n}', flush=True)\n"
            "    n += 1\n"
            "    if select.select([sys.stdin], [], [], 0.2)[0]:\n"
            "        line = sys.stdin.readline()\n"
            "        if not line: break\n"
            "        print('GOT=' + line.strip(), flush=True)\n"
            "        if 'QUIT' in line: break\n",
            encoding="utf-8",
        )
        srv1_code = (
            f"import sys, time\n"
            f"sys.path.insert(0, {str(REPO)!r})\n"
            f"from pathlib import Path\n"
            f"import term\n"
            f"term.KEEP_SOCK = Path({str(self.keep_sock)!r})\n"
            f"t = term.start('sid-persist', {str(self.tmp)!r}, [sys.executable, '-u', {str(ticker)!r}], 'claude', True, first='hi')\n"
            f"end = time.monotonic() + 5\n"
            f"while time.monotonic() < end and b'NUM=2' not in t.buf: time.sleep(0.05)\n"
            f"print(f'PID={{t.proc.pid}}', flush=True)\n"
            f"time.sleep(60)\n"
        )
        p1 = subprocess.Popen([sys.executable, "-u", "-c", srv1_code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self._extra_procs.append(p1)
        line = p1.stdout.readline().strip()
        if not line.startswith("PID="):
            self.fail(f"srv1 输出异常: {line} err={p1.stderr.read()}")
        child_pid = int(line.split("=", 1)[1])

        # SIGKILL 杀掉 server #1，等待 1 秒期间脚本继续输出
        os.kill(p1.pid, signal.SIGKILL)
        p1.wait(timeout=5)
        time.sleep(1.0)

        # 新 server restore()
        restored = term.restore()
        self.assertEqual(restored, 1)
        t = term.of("sid-persist")
        self.assertIsNotNone(t)
        self.assertTrue(t.alive)
        self.assertEqual(t.proc.pid, child_pid)
        self.assertEqual(t.first, "hi")
        nums = [int(x) for x in re.findall(r"NUM=(\d+)", bytes(t.buf).decode("utf-8", "replace"))]
        self.assertGreaterEqual(len(nums), 6, f"断开期间输出不足: {nums}")
        self.assertEqual(nums, list(range(nums[0], nums[-1] + 1)), f"断开期间有丢行: {nums}")
        self.assertEqual(nums[0], 0)

        # 继续写入并收到回显
        t.write(b"AFTER_RESTART\n")
        self.assertTrue(self._wait(lambda: b"GOT=AFTER_RESTART" in t.buf))
        t.write(b"QUIT\n")
        self.assertTrue(self._wait(lambda: not t.alive, timeout=5.0))

    def test_03_singleton_and_stale_socket(self):
        _, _, socket, _, _ = self._mods
        # 先放一个无人监听的残留 socket 文件
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(self.keep_sock))
        stale.close()
        self.assertTrue(self.keep_sock.exists())

        p1 = subprocess.Popen([sys.executable, "-I", str(REPO / "keeper.py"), str(self.keep_sock)])
        p2 = subprocess.Popen([sys.executable, "-I", str(REPO / "keeper.py"), str(self.keep_sock)])
        self._extra_procs.extend([p1, p2])
        self.assertTrue(self._wait(lambda: p1.poll() is not None or p2.poll() is not None, timeout=3.0))
        time.sleep(0.15)
        # 必须恰好一个退出（退出码 0），一个正常接单
        self.assertTrue(term._keeper.connect_existing())
        hello = term._keeper.call({"op": "hello"})
        self.assertTrue(hello.get("ok"))
        self.assertEqual(hello.get("proto"), 1)
        winner_pid = hello.get("pid")
        self.assertIn(winner_pid, (p1.pid, p2.pid))
        loser = p2 if winner_pid == p1.pid else p1
        self.assertTrue(self._wait(lambda: loser.poll() is not None, timeout=3.0))
        self.assertEqual(loser.returncode, 0)
        self.assertEqual(os.stat(self.keep_sock).st_mode & 0o777, 0o600)

    def test_04_keeper_killed_recovery(self):
        _, signal, _, _, _ = self._mods
        t = term.start("t-kill-1", str(self.tmp), ["/bin/cat"], "claude", True)
        self.assertTrue(t.alive)
        old_kpid = term._keeper.pid
        self.assertGreater(old_kpid, 0)

        def reap(pid=t.proc.pid):  # zsh 还在加载配置时托管进程没了，它会一直挂着，测试自己收
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
        self.addCleanup(reap)
        os.kill(old_kpid, signal.SIGKILL)

        # Term 立刻变为已结束，等待不卡住，写入抛 OSError
        self.assertTrue(self._wait(lambda: not t.alive, timeout=3.0))
        with self.assertRaises(OSError):
            t.write(b"abc\n")
        self.assertFalse(t.busy())

        # 下次再开新终端会自动重启 keeper
        t2 = term.start("t-kill-2", str(self.tmp), ["/bin/cat"], "claude", True)
        self.assertTrue(t2.alive)
        self.assertIsNotNone(t2.kid)
        self.assertNotEqual(term._keeper.pid, old_kpid)
        t2.write(b"ping\n")
        self.assertTrue(self._wait(lambda: b"ping" in t2.buf))
        t2.stop()

    def test_05_fallback_local_pty(self):
        term.KEEPER_SCRIPT = self.tmp / "missing_keeper.py"
        err_buf = []
        orig_stderr = sys.stderr
        import io
        cap = io.StringIO()
        sys.stderr = cap
        try:
            t = term.start("t-fb-1", str(self.tmp), ["/bin/cat"], "claude", True)
        finally:
            sys.stderr = orig_stderr
        self.assertIsNone(t.kid)
        self.assertGreaterEqual(t.fd, 0)
        self.assertIn("退回本地 pty", cap.getvalue())
        t.write(b"local_ok\n")
        self.assertTrue(self._wait(lambda: b"local_ok" in t.buf))
        t.stop()
        self.assertFalse(t.alive)

    def test_06_quit_vs_sigterm(self):
        _, signal, _, _, _ = self._mods
        # 用真子进程跑 server.Handler 的最小等价服务，分别测 SIGTERM 和 /api/quit
        mini = self.tmp / "mini_srv.py"
        mini.write_text(
            "import json, os, signal, sys, threading\n"
            "from http.server import ThreadingHTTPServer\n"
            "from pathlib import Path\n"
            f"sys.path.insert(0, {str(REPO)!r})\n"
            "os.environ['HOME'] = sys.argv[1]\n"
            "os.environ['CS_RULES_HOME'] = sys.argv[2]\n"
            "import server, term\n"
            "term.KEEP_SOCK = Path(sys.argv[3])\n"
            "term.DOOR = Path(sys.argv[4])\n"
            "mode = sys.argv[5]\n"
            "term.restore()\n"
            "if mode == 'start':\n"
            "    t = term.start('sid-q', sys.argv[1], ['/bin/cat'], 'claude', True)\n"
            "    child_pid = t.proc.pid\n"
            "else:\n"
            "    t = term.of('sid-q')\n"
            "    child_pid = t.proc.pid if t else 0\n"
            "httpd = ThreadingHTTPServer(('127.0.0.1', 0), server.Handler)\n"
            "port = httpd.server_address[1]\n"
            "server.HOSTS = {f'127.0.0.1:{port}', f'localhost:{port}'}\n"
            "signal.signal(signal.SIGTERM, lambda *a: threading.Thread(target=httpd.shutdown).start())\n"
            "print(json.dumps({'port': port, 'token': server.TOKEN, 'pid': child_pid, 'kpid': term._keeper.pid}), flush=True)\n"
            "httpd.serve_forever()\n",
            encoding="utf-8",
        )
        # 1. SIGTERM 不停对话、不停 keeper
        p1 = subprocess.Popen(
            [sys.executable, "-u", str(mini), str(self.tmp), str(RULES_HOME), str(self.keep_sock), str(self.door_sock), "start"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self._extra_procs.append(p1)
        info1 = json.loads(p1.stdout.readline())
        self.assertGreater(info1["pid"], 0)
        self.assertGreater(info1["kpid"], 0)
        os.kill(p1.pid, signal.SIGTERM)
        p1.wait(timeout=5)
        # 子进程和 keeper 都还在
        os.kill(info1["pid"], 0)
        os.kill(info1["kpid"], 0)

        # 2. 新服务接回，POST /api/quit 会结束对话并让 keeper 退出
        p2 = subprocess.Popen(
            [sys.executable, "-u", str(mini), str(self.tmp), str(RULES_HOME), str(self.keep_sock), str(self.door_sock), "restore"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self._extra_procs.append(p2)
        info2 = json.loads(p2.stdout.readline())
        self.assertEqual(info2["pid"], info1["pid"])
        conn = http.client.HTTPConnection("127.0.0.1", info2["port"], timeout=5)
        conn.request("POST", "/api/quit", body=b"{}", headers={"Host": f"127.0.0.1:{info2['port']}", "X-Token": info2["token"]})
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        conn.close()
        p2.wait(timeout=6)

        def dead(pid):
            try:
                os.kill(pid, 0)
                return False
            except OSError:
                return True

        self.assertTrue(self._wait(lambda: dead(info1["pid"]) and dead(info1["kpid"]), timeout=4.0))

    def test_07_later_only_once(self):
        echo_script = (
            "import sys, termios\n"
            "fd = sys.stdin.fileno()\n"
            "a = termios.tcgetattr(fd); a[0] &= ~termios.ICRNL; a[3] &= ~(termios.ICANON | termios.ECHO); termios.tcsetattr(fd, termios.TCSANOW, a)\n"
            "print('BOOT', flush=True)\n"
            "buf = b''\n"
            "while True:\n"
            "    c = sys.stdin.buffer.read1(4096)\n"
            "    if not c: break\n"
            "    buf += c\n"
            "    while b'\\r' in buf:\n"
            "        part, buf = buf.split(b'\\r', 1)\n"
            "        if b'HELLO_ONCE' in part:\n"
            "            print('IN:HELLO_ONCE', flush=True)\n"
        )
        run_dir = Path(agents.get("claude")["dir"]) / "sessions"
        run_dir.mkdir(parents=True, exist_ok=True)
        t = term.start("sid-later", str(self.tmp), [sys.executable, "-u", "-c", echo_script], "claude", True)
        self.assertTrue(self._wait(lambda: b"BOOT" in t.buf))
        sf = run_dir / f"{t.proc.pid}.json"
        try:
            sf.write_text(json.dumps({"sessionId": "sid-later", "status": "busy"}))
            t.later("HELLO_ONCE", [])
            time.sleep(0.15)
            # 还没开始打字时模拟 server 重启：断开连接、清空内存、restore
            t._close_sockets()
            term._keeper.close()
            term.terms.clear()

            self.assertEqual(term.restore(), 1)
            t2 = term.of("sid-later")
            self.assertIsNotNone(t2)
            self.assertTrue(t2.opening)
            self.assertIsNotNone(t2._pending)

            # 现在 Claude 就绪，应该只打一遍
            sf.write_text(json.dumps({"sessionId": "sid-later", "status": "idle"}))
            self.assertTrue(self._wait(lambda: b"HELLO_ONCE" in t2.buf, timeout=4.0))
            self.assertTrue(self._wait(lambda: not t2.opening, timeout=2.0))
            self.assertIsNone(t2._pending)

            # 打完后再模拟重启一次，不能再打第二遍
            t2._close_sockets()
            term._keeper.close()
            term.terms.clear()
            self.assertEqual(term.restore(), 1)
            t3 = term.of("sid-later")
            self.assertIsNotNone(t3)
            self.assertIsNone(t3._pending)
            time.sleep(0.3)
            hits = bytes(t3.buf).count(b"IN:")
            self.assertEqual(hits, 1, f"不应打第二遍，实际输出: {bytes(t3.buf)!r}")
            t3.stop()
        finally:
            try:
                sf.unlink()
            except OSError:
                pass

    def test_08_codex_born(self):
        root = self.tmp / "fake_codex"
        root.mkdir()
        cwd_a = self.tmp / "proj_a"
        cwd_b = self.tmp / "proj_b"
        cwd_a.mkdir()
        cwd_b.mkdir()
        orig_root = codex.ROOT
        codex.ROOT = root

        def make_dbs(has_first_col=True, threads_rows=(), hist_rows=()):
            s = root / "state_5.sqlite"
            h = root / "thread_history_1.sqlite"
            for p in (s, h):
                if p.exists():
                    p.unlink()
            c = sqlite3.connect(s)
            extra = ", first_user_message TEXT" if has_first_col else ""
            c.execute(f"""CREATE TABLE threads (
                id TEXT PRIMARY KEY, cwd TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'cli', thread_source TEXT,
                created_at INTEGER NOT NULL, created_at_ms INTEGER{extra})""")
            for r in threads_rows:
                if has_first_col:
                    c.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)", r)
                else:
                    c.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?)", r[:7])
            c.commit()
            c.close()
            hc = sqlite3.connect(h)
            hc.execute("""CREATE TABLE thread_items (
                thread_id TEXT NOT NULL, turn_id TEXT NOT NULL, item_id TEXT NOT NULL,
                rollout_ordinal INTEGER NOT NULL, item_type TEXT NOT NULL, item_json TEXT NOT NULL)""")
            for r in hist_rows:
                hc.execute("INSERT INTO thread_items VALUES (?,?,?,?,?,?)", r)
            hc.commit()
            hc.close()

        try:
            now = time.time()
            ms = int(now * 1000)

            # 1. 有 first_user_message 列：忽略空白、前 200 字互相前缀匹配、多候选取对上的最早一条
            long_prefix = "这是一段很长的提问" * 30  # > 200 字
            make_dbs(
                has_first_col=True,
                threads_rows=[
                    ("ext-1", str(cwd_a), 0, "cli", None, int(now), ms + 10, "外面终端开的别的话题"),
                    ("other-dir", str(cwd_b), 0, "cli", None, int(now), ms + 15, long_prefix),
                    ("web-1", str(cwd_a), 0, "cli", None, int(now), ms + 20, long_prefix[:210] + " 尾部不同"),
                    ("web-2", str(cwd_a), 0, "cli", None, int(now), ms + 30, long_prefix[:210] + " 更晚一条"),
                ],
            )
            self.assertEqual(codex.born(str(cwd_a), now, set(), long_prefix[:100] + "\n  " + long_prefix[100:]), "web-1")
            self.assertEqual(codex.born(str(cwd_a), now, {"web-1"}, long_prefix), "web-2")

            # 2. first_user_message 列不存在或为空：查 thread_items 第一条 userMessage（含附件路径）
            attach_txt = f"请分析这个文件\n{cwd_a}/notes.txt"
            make_dbs(
                has_first_col=False,
                threads_rows=[
                    ("h-1", str(cwd_a), 0, "cli", None, int(now), ms + 10),
                    ("h-2", str(cwd_a), 0, "cli", None, int(now), ms + 20),
                ],
                hist_rows=[
                    ("h-1", "t1", "i1", 1, "userMessage", json.dumps({"content": [{"type": "text", "text": "别的对话"}]})),
                    ("h-2", "t1", "i1", 1, "userMessage", json.dumps({"content": [{"type": "localImage", "path": "/tmp/a.png"}, {"type": "text", "text": attach_txt}]})),
                ],
            )
            self.assertEqual(codex.born(str(cwd_a), now, set(), attach_txt), "h-2")

            # 3. 都没对上：未满 20 秒不认；满 20 秒且仅 1 候选才认；满 20 秒有 2 候选继续不认
            old_t = now - 25
            old_ms = int(old_t * 1000)
            make_dbs(
                has_first_col=True,
                threads_rows=[("only-1", str(cwd_a), 0, "cli", None, int(now), ms + 10, "完全不同的话")],
            )
            self.assertEqual(codex.born(str(cwd_a), now - 5, set(), "我发的话"), "")
            make_dbs(
                has_first_col=True,
                threads_rows=[("only-1", str(cwd_a), 0, "cli", None, int(old_t), old_ms + 10, "完全不同的话")],
            )
            self.assertEqual(codex.born(str(cwd_a), old_t, set(), "我发的话"), "only-1")
            make_dbs(
                has_first_col=True,
                threads_rows=[
                    ("two-1", str(cwd_a), 0, "cli", None, int(old_t), old_ms + 10, "不同一"),
                    ("two-2", str(cwd_a), 0, "cli", None, int(old_t), old_ms + 20, "不同二"),
                ],
            )
            self.assertEqual(codex.born(str(cwd_a), old_t, set(), "我发的话"), "")

            # 4. 同一时刻两个新开第一句话完全相同：按启动时间依次认，即使先查晚开的也不抢早开的、不撞号
            make_dbs(
                has_first_col=True,
                threads_rows=[
                    ("same-1", str(cwd_a), 0, "cli", None, int(now), ms + 10, "相同问题"),
                    ("same-2", str(cwd_a), 0, "cli", None, int(now), ms + 20, "相同问题"),
                ],
            )
            t1 = term.start("ph-1", str(cwd_a), ["/bin/cat"], "codex", False, first="相同问题")
            t2 = term.start("ph-2", str(cwd_a), ["/bin/cat"], "codex", False, first="相同问题")
            t1.at, t2.at = now, now + 0.05
            t1.seen = t2.seen = (0, {})
            # 故意先查晚启动的 t2
            t2.other()
            t1.other()
            self.assertTrue(t1.known and t2.known)
            self.assertEqual(t1.sid, "same-1")
            self.assertEqual(t2.sid, "same-2")
            t1.stop()
            t2.stop()
        finally:
            codex.ROOT = orig_root

    def test_09_throughput_20mb_and_100kb_write(self):
        hashlib, _, _, _, _ = self._mods
        # Part A: 20 MB 输出不丢末尾、不卡住、keeper 内存不持续暴涨
        spam = (
            "import sys\n"
            "block = ('X' * 1023 + '\\n') * 64\n"  # 64 KB
            "for i in range(320):\n"              # 20 MB
            "    sys.stdout.write(block)\n"
            "sys.stdout.write('END_MARKER_20MB_OK\\n')\n"
            "sys.stdout.flush()\n"
        )
        t = term.start("t-20mb", str(self.tmp), [sys.executable, "-u", "-c", spam], "claude", True)
        self.assertTrue(self._wait(lambda: not t.alive, timeout=8.0))
        self.assertEqual(t.code, 0)
        self.assertIn(b"END_MARKER_20MB_OK", bytes(t.buf))
        self.assertLessEqual(len(t.buf), term.KEEP_BYTES)
        rss_bytes = term._keeper.call({"op": "hello"}).get("rss", 0)
        self.assertGreater(rss_bytes, 0)
        self.assertLess(rss_bytes, 60 * 1024 * 1024, f"keeper 峰值内存偏高: {rss_bytes} bytes")

        # Part B: 连续写入 100 KB 按键完整到达
        sink = (
            "import hashlib, sys, termios\n"
            "fd = sys.stdin.fileno()\n"
            "a = termios.tcgetattr(fd); a[3] &= ~(termios.ECHO | termios.ICANON); termios.tcsetattr(fd, termios.TCSANOW, a)\n"
            "print('SINK_RDY', flush=True)\n"
            "buf = bytearray()\n"
            "while b'\\nEND!' not in buf:\n"
            "    c = sys.stdin.buffer.read1(8192)\n"
            "    if not c: break\n"
            "    buf += c\n"
            "payload = bytes(buf.split(b'\\nEND!', 1)[0])\n"
            "print(f'HASH={len(payload)}:{hashlib.sha256(payload).hexdigest()}', flush=True)\n"
        )
        t2 = term.start("t-100k", str(self.tmp), [sys.executable, "-u", "-c", sink], "claude", True)
        self.assertTrue(self._wait(lambda: b"SINK_RDY" in t2.buf))
        payload = b"".join(f"{i:06d}_".encode() + b"a" * 95 + b"\n" for i in range(1024))  # 105,472 bytes > 100 KB
        expect = f"HASH={len(payload)}:{hashlib.sha256(payload).hexdigest()}".encode()
        t2.write(payload + b"\nEND!\n")
        self.assertTrue(self._wait(lambda: expect in t2.buf, timeout=8.0), f"100KB 写入校验失败: {bytes(t2.buf[-300:])!r}")
        self.assertTrue(self._wait(lambda: not t2.alive, timeout=3.0))

    def test_10_shells_restore_busy_limit(self):
        term.MOST_SHELLS = 2
        s1 = term.start_shell("sh-1", str(self.tmp))
        self.assertIsNotNone(s1)
        self.assertIn(s1, term.open_shells())
        self.assertNotIn(s1, term.alive())
        # 等 shell 提示符出来，此时 busy() 应为 False
        time.sleep(0.35)
        self.assertFalse(s1.busy())

        # 前台跑 sleep，busy() 应变为 True
        s1.write(b"sleep 5\n")
        self.assertTrue(self._wait(lambda: s1.busy(), timeout=3.0))

        # 模拟重启：restore 后仍在 shells（不在 terms），busy() 仍为 True
        s1._close_sockets()
        term._keeper.close()
        term.shells.clear()
        term.terms.clear()
        self.assertEqual(term.restore(), 1)
        self.assertEqual(len(term.alive()), 0)
        r1 = term.shell_of("sh-1")
        self.assertIsNotNone(r1)
        self.assertTrue(r1.busy())

        # 上限仍有效
        s2 = term.start_shell("sh-2", str(self.tmp))
        self.assertIsNotNone(s2)
        self.assertIsNone(term.start_shell("sh-3", str(self.tmp)))

        # 关闭正常且释放名额
        r1.stop()
        self.assertFalse(r1.alive)
        self.assertIsNone(term.shell_of("sh-1"))
        s3 = term.start_shell("sh-3", str(self.tmp))
        self.assertIsNotNone(s3)
        s2.stop()
        s3.stop()

    def test_11_keeper_fuzz_and_resilience(self):
        _, _, socket, struct, _ = self._mods
        self.assertTrue(term._keeper.ensure())
        # 1. 乱数据
        c1 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c1.connect(str(self.keep_sock))
        c1.sendall(b"\x00\x00\x00\x05X12345garbage")
        c1.settimeout(2.0)
        self.assertEqual(c1.recv(64), b"")
        c1.close()

        # 2. 超长消息头
        c2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c2.connect(str(self.keep_sock))
        c2.sendall(struct.pack(">IB", 50_000_000, ord("J")) + b"{}")
        c2.settimeout(2.0)
        self.assertEqual(c2.recv(64), b"")
        c2.close()

        # 3. 非法 JSON
        c3 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        c3.connect(str(self.keep_sock))
        c3.sendall(struct.pack(">IB", 4, ord("J")) + b"{bad")
        c3.settimeout(2.0)
        self.assertEqual(c3.recv(64), b"")
        c3.close()

        # 4. 连上不说话
        silent = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        silent.connect(str(self.keep_sock))
        try:
            # 此时正常开终端、读写完全不受影响
            t = term.start("t-ok", str(self.tmp), ["/bin/cat"], "claude", True)
            t.write(b"still_alive\n")
            self.assertTrue(self._wait(lambda: b"still_alive" in t.buf))
            t.stop()
        finally:
            silent.close()

    def test_12b_visit_old_server(self):
        """新的 term.py 已经放上去、后台还没重启：旧后台发原始画面，照样显示，断开就结束。"""
        _, _, socket, _, _ = self._mods
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(self.door_sock))
        srv.listen(1)
        m_fd, s_fd = os.openpty()
        code = (f"import sys; sys.path.insert(0, {str(REPO)!r}); from pathlib import Path; import term; "
                f"term.visit('x', door=Path({str(self.door_sock)!r}), retry_seconds=5)")
        vp = subprocess.Popen([sys.executable, "-u", "-c", code], stdin=s_fd, stdout=s_fd, stderr=s_fd, start_new_session=True)
        os.close(s_fd)
        self._extra_procs.append(vp)
        os.set_blocking(m_fd, False)
        out = bytearray()

        def drain():
            try:
                while x := os.read(m_fd, 65536):
                    out.extend(x)
            except OSError:
                pass
            return bytes(out)
        try:
            c, _ = srv.accept()
            c.recv(4096)
            c.sendall(b"done OLD-SCREEN")
            time.sleep(0.1)
            c.sendall(b"\x1b[1m MORE")
            self.assertTrue(self._wait(lambda: b"MORE" in drain(), timeout=4.0))
            c.close()
            self.assertTrue(self._wait(lambda: (drain(), vp.poll() is not None)[1], timeout=3.0))
            self.assertIn(b"done OLD-SCREEN", drain())
            self.assertNotIn("正在重新接上".encode(), bytes(out))
        finally:
            os.close(m_fd)
            srv.close()

    def test_12_guest_visit_reconnect(self):
        _, _, socket, struct, _ = self._mods
        # 用真实 pty 跑 visit()：区分“server 断开（重连）”与“对话结束（立即退出）”
        srv = term.serve_guests()
        t = term.start("sid-guest", str(self.tmp), ["/bin/cat"], "claude", True)
        t.write(b"BEFORE_REBOOT\n")
        self.assertTrue(self._wait(lambda: b"BEFORE_REBOOT" in t.buf))

        m_fd, s_fd = os.openpty()
        visit_code = (
            f"import sys; sys.path.insert(0, {str(REPO)!r}); from pathlib import Path; import term; "
            f"term.visit('sid-guest', door=Path({str(self.door_sock)!r}), retry_seconds=5)"
        )
        vp = subprocess.Popen([sys.executable, "-u", "-c", visit_code], stdin=s_fd, stdout=s_fd, stderr=s_fd, start_new_session=True)
        os.close(s_fd)
        self._extra_procs.append(vp)
        os.set_blocking(m_fd, False)
        out = bytearray()

        def drain():
            while True:
                try:
                    c = os.read(m_fd, 65536)
                    if not c:
                        break
                    out.extend(c)
                except OSError:
                    break
            return bytes(out)

        try:
            self.assertTrue(self._wait(lambda: b"BEFORE_REBOOT" in drain(), timeout=4.0))
            # 模拟 server 断开：关掉监听 socket 和 guest 连接（不发 b'e'）
            srv.close()
            # 模拟旧 server 进程退出导致 guest 断开：重开新 serve_guests 之前等提示出现
            # 先把当前 t 暂时从 guests 侧通过断开实现 -> 关闭旧 door 后新开 door 前需要断开已有连接
            # 通过子进程直接测更真实，这里用另一个 pty 验证：先关掉 t 确认正常结束不等待
            t.stop()
            self.assertTrue(self._wait(lambda: (drain(), vp.poll() is not None)[1], timeout=3.0))
            drain()
            self.assertIn("对话已结束".encode(), bytes(out))
            self.assertNotIn("正在重新接上".encode(), bytes(out))
        finally:
            os.close(m_fd)

        # 第二段：server 意外断开（不发 b'e'），visit 显示重连提示，新 server 起来后重连并收到“不在运行”立即退出
        srv2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.door_sock.unlink()
        except FileNotFoundError:
            pass
        srv2.bind(str(self.door_sock))
        srv2.listen(4)

        def fake_restart_server():
            c, _ = srv2.accept()
            c.recv(4096)
            c.sendall(b"d" + struct.pack(">I", 4) + b"HI_1")
            time.sleep(0.15)
            c.close()  # 模拟 server 突然崩溃断开（没有发 b'e'）
            time.sleep(0.25)
            c2, _ = srv2.accept()
            c2.recv(4096)
            msg = "这个对话已经不在网页里运行了。".encode()
            c2.sendall(b"n" + struct.pack(">I", len(msg)) + msg)
            c2.close()

        th = threading.Thread(target=fake_restart_server, daemon=True)
        th.start()
        m2, s2 = os.openpty()
        vp2 = subprocess.Popen([sys.executable, "-u", "-c", visit_code], stdin=s2, stdout=s2, stderr=s2, start_new_session=True)
        os.close(s2)
        self._extra_procs.append(vp2)
        os.set_blocking(m2, False)
        out2 = bytearray()
        try:
            def drain2():
                while True:
                    try:
                        c = os.read(m2, 65536)
                        if not c:
                            break
                        out2.extend(c)
                    except OSError:
                        break
                return bytes(out2)

            self.assertTrue(self._wait(lambda: (drain2(), vp2.poll() is not None)[1], timeout=5.0))
            drain2()
            text2 = bytes(out2).decode("utf-8", "replace")
            self.assertIn("HI_1", text2)
            self.assertIn("对话管理在重启，正在重新接上", text2)
            self.assertIn("这个对话已经不在网页里运行了", text2)
        finally:
            os.close(m2)
            srv2.close()
            th.join(timeout=2)

    def test_13_idle_exit_and_orphan_reap(self):
        # 用较短的环境变量验证：无终端无连接时自动退出；无连接超期时结束沉默对话，但保留前台在跑的普通终端
        env = dict(os.environ, CS_KEEP_IDLE_EXIT="0.4", CS_KEEP_ORPHAN_TTL="0.6", CS_KEEP_DEAD_TTL="0.3")
        kp = subprocess.Popen([sys.executable, "-I", str(REPO / "keeper.py"), str(self.keep_sock)], env=env)
        self._extra_procs.append(kp)
        self.assertTrue(self._wait(lambda: term._keeper.connect_existing(), timeout=3.0))

        # 1. 开一个沉默对话（cat）和一个前台在跑 sleep 的普通终端
        t = term.start("sid-orphan", str(self.tmp), ["/bin/cat"], "claude", True)
        sh = term.start_shell("sh-busy", str(self.tmp))
        time.sleep(0.25)
        sh.write(b"sleep 30\n")
        self.assertTrue(self._wait(lambda: sh.busy(), timeout=3.0))

        # 断开所有 server 连接，让 keeper 孤立超过 ORPHAN_TTL (0.6s)
        t._close_sockets()
        sh._close_sockets()
        term._keeper.close()
        term.terms.clear()
        term.shells.clear()
        time.sleep(1.7)  # 超期 0.6 秒 + 检查间隔 0.5 秒，留足余量

        # 重新连回：沉默的 cat 已被结束，但前台有 sleep 在跑的 shell 仍活着
        self.assertTrue(term._keeper.connect_existing())
        def listed():
            return {json.loads(x["meta"])["sid"]: x for x in term._keeper.call({"op": "list"}).get("terms") or []}
        # zsh 还在加载配置时不理 SIGTERM，要等 4 秒后的 SIGHUP
        self._wait(lambda: not listed().get("sid-orphan", {}).get("alive", False), timeout=8.0)
        by_id = listed()
        self.assertFalse(by_id.get("sid-orphan", {}).get("alive", False))
        self.assertTrue(by_id.get("sh-busy", {}).get("alive", False))

        # 关掉 shell 并断开 server，超过 IDLE_EXIT + DEAD_TTL 后 keeper 自己退出
        term.restore()
        term.stop_all(quit_keeper=False)
        term._keeper.close()
        self.assertTrue(self._wait(lambda: kp.poll() is not None, timeout=3.0))

    def test_trust_prompt_answered_only_when_skip(self):
        """选了“不用逐步确认”才替用户答“信任”，而且先移到“是”再回车；别的问法和“每步都要确认”都不碰。"""
        fake = self.tmp / "fake_claude.py"
        fake.write_text(
            "import os, sys, time, tty\n"
            "title, yes, out, slow = sys.argv[1:5]\n"
            "tty.setraw(0); at = 0; got = b''\n"
            "while True:\n"
            "    rows = ['Trust ' + title + '?', '', ('❯ ' if at == 0 else '  ') + 'No, exit', ('❯ ' if at else '  ') + yes]\n"
            "    sys.stdout.write('\\x1b[2J\\x1b[H' + '\\r\\n'.join(rows)); sys.stdout.flush()\n"
            "    k = os.read(0, 1); k += os.read(0, 2) if k == b'\\x1b' else b''; got += k\n"
            "    time.sleep(float(slow))\n"
            "    open(out, 'wb').write(got)\n"
            "    if k == b'\\r':\n"
            "        open(out + '.tmp', 'w').write('yes' if at else 'no'); os.replace(out + '.tmp', out + '.done')\n"
            "        print('\\x1b[2J', flush=True); sys.stdin.read()\n"
            "    at = 1 - at if k in (b'\\x1b[B', b'\\x1b[A') else at\n", encoding="utf-8")  # 到头会绕回去，多按一下就选错
        cases = {
            "folder": ("this folder", "Yes, I trust this folder", True),
            "slow": ("this folder", "Yes, I trust this folder", True),  # 电脑忙，按键后画面 0.7 秒才变
            "repo": ("this repository", "Yes, I trust this repository", True),
            "ask": ("this folder", "Yes, I trust this folder", False),
            "wide": ("this repository and your home folder", "Yes, I trust this repository and my home folder", True),
        }
        for name, (title, yes, skip) in cases.items():
            args = [sys.executable, str(fake), title, yes, str(self.tmp / name), "0.7" if name == "slow" else "0", *(["--dangerously-skip-permissions"] if skip else [])]
            term.start("t-trust-" + name, str(self.tmp), args, "claude", True)
        for name in ("folder", "repo", "slow"):
            done = self.tmp / (name + ".done")
            self.assertTrue(self._wait(done.exists, timeout=10), name)
            self.assertEqual(done.read_text(), "yes")
            self.assertEqual((self.tmp / name).read_bytes(), b"\x1b[B\r")
        time.sleep(1.5)
        for name in ("ask", "wide"):
            self.assertIn("No, exit", term.of("t-trust-" + name).look())
            self.assertFalse((self.tmp / name).exists(), name)
        self.assertEqual((self.tmp / "folder").read_bytes(), b"\x1b[B\r")  # 答完就不再发按键


class TestNap(unittest.TestCase):
    """闲置对话自动休眠 + 进程树内存占用 + Term.key + 端到端 keeper 休眠测试。"""

    def setUp(self):
        TMP_BASE.mkdir(exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="nap_", dir=TMP_BASE))
        self.proj = self.root / "proj"
        self.proj.mkdir()
        self.orig = (
            server.PROJECTS, server.RUNNING, server.MARKS, server.TRASH, server.WEBOPEN,
            server.CACHE, server.running, agy.running, codex.running, pi.running,
            nap.FILE, nap.table, list(term.terms), list(term.shells),
            term.RUNNING, agents.HOME,
        )
        server.PROJECTS = self.root / "projects"
        server.RUNNING = self.root / "sessions"
        term.RUNNING = self.root / "sessions"
        server.MARKS = self.root / "marks.json"
        server.TRASH = self.root / "trash"
        server.WEBOPEN = self.root / "webopen.json"
        server.CACHE = self.root / "cache.json"
        nap.FILE = self.root / "nap.json"
        nap._ps_cache.update(at=0.0, procs=None)
        server.cache.clear()
        server.agy_cache.clear()
        server.pi_cache.clear()
        server.dsh_cache.clear()
        server._live["at"] = 0
        server._list_last.clear()
        term.terms.clear()
        term.shells.clear()
        server.load_lost()
        server.running = lambda strict=False: {}
        agy.running = lambda strict=False: {}
        codex.running = lambda strict=False: {}
        pi.running = lambda strict=False: {}

    def tearDown(self):
        (
            server.PROJECTS, server.RUNNING, server.MARKS, server.TRASH, server.WEBOPEN,
            server.CACHE, server.running, agy.running, codex.running, pi.running,
            nap.FILE, nap.table, old_terms, old_shells,
            term.RUNNING, agents.HOME,
        ) = self.orig
        agents.invalidate()
        nap._ps_cache.update(at=0.0, procs=None)
        term.terms[:] = old_terms
        term.shells[:] = old_shells
        server.cache.clear()
        server._live["at"] = 0
        server._list_last.clear()
        server.load_lost()
        shutil.rmtree(self.root, ignore_errors=True)

    def _make_claude(self, sid, title, ts="2026-12-26T10:00:00Z", auto=False, extra_records=()):
        p = server.PROJECTS / "demo" / f"{sid}.jsonl"
        recs = [
            {"type": "user", "timestamp": ts, "cwd": str(self.proj),
             "message": {"role": "user", "content": ("<command-name>/cron</command-name>" if auto else "") + title}},
            {"type": "assistant", "timestamp": ts, "message": {"role": "assistant", "content": [{"type": "text", "text": "好的"}]}},
            *extra_records,
        ]
        write_jsonl(p, recs)
        return p

    def _fake_term(self, sid="11111111-1111-1111-1111-111111111111", kind="claude", pid=5000,
                   status="idle", at=1000.0, heard=1000.0, keyed=0.0, updated_ms=None,
                   alive=True, stopped=False, opening=False, pending=None, known=True,
                   guests=None, typed=False, parked=None):
        t = types.SimpleNamespace(
            sid=sid, cwd=str(self.proj), kind=kind, alive=alive, stopped=stopped,
            opening=opening, _pending=pending, known=known, guests=list(guests or []),
            typed=typed, keyed=keyed, at=at, heard=heard, old=set(), ready=True, code=0,
            proc=types.SimpleNamespace(pid=pid),
        )
        info_d = {"sessionId": sid, "status": status}
        if updated_ms is not None:
            info_d["statusUpdatedAt"] = updated_ms
        if parked is not None:
            info_d["parkedJobId"] = parked
        t._info = info_d
        t.info = lambda: dict(t._info)
        def _stop():
            t.stopped = True
            t.alive = False
        t.stop = _stop
        t.tail = lambda: ""
        return t

    def test_why_not_rules_1_to_4(self):
        now = 10000.0
        procs = {5000: {"ppid": 1, "rss": 500 * 1024 * 1024, "etime": 4000, "args": "claude"}}
        ok_t = self._fake_term(at=now - 3600, heard=now - 2, keyed=0.0, updated_ms=(now - 1800) * 1000)
        self.assertEqual(nap.why_not(ok_t, now, 30, procs), "")

        # 第 1 条：各种基本状态不允许
        self.assertTrue(nap.why_not(ok_t, now, 0, procs))
        self.assertTrue(nap.why_not(self._fake_term(kind="shell", at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))
        self.assertTrue(nap.why_not(self._fake_term(alive=False, at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))
        self.assertTrue(nap.why_not(self._fake_term(stopped=True, at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))
        self.assertTrue(nap.why_not(self._fake_term(opening=True, at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))
        self.assertTrue(nap.why_not(self._fake_term(pending={"text": "hi"}, at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))
        self.assertTrue(nap.why_not(self._fake_term(known=False, at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))
        self.assertTrue(nap.why_not(self._fake_term(guests=[{"tty": "/dev/ttys001"}], at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))

        # 第 2 条：非 idle 状态或 parkedJobId
        for st in ("busy", "waiting", "shell", "", None):
            self.assertTrue(nap.why_not(self._fake_term(status=st, at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs), f"status={st}")
        self.assertTrue(nap.why_not(self._fake_term(parked="job-1", at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))

        # 第 3 条：终端里打了字还没发
        self.assertTrue(nap.why_not(self._fake_term(typed=True, at=now - 3600, updated_ms=(now - 2000) * 1000), now, 30, procs))

        # 第 4 条：时间差 1 秒边界 + Claude 忽略 heard，其他工具使用 heard
        t_short = self._fake_term(at=now - 3600, updated_ms=(now - 1799) * 1000)
        self.assertTrue(nap.why_not(t_short, now, 30, procs))
        t_exact = self._fake_term(at=now - 3600, heard=now - 1, updated_ms=(now - 1800) * 1000)
        self.assertEqual(nap.why_not(t_exact, now, 30, procs), "")
        t_keyed = self._fake_term(at=now - 3600, keyed=now - 1799, updated_ms=(now - 3000) * 1000)
        self.assertTrue(nap.why_not(t_keyed, now, 30, procs))
        t_at = self._fake_term(at=now - 1799, updated_ms=(now - 3000) * 1000)
        self.assertTrue(nap.why_not(t_at, now, 30, procs))

        # Codex 没有 statusUpdatedAt，受 heard 影响
        t_codex_fresh = self._fake_term(kind="codex", at=now - 3600, heard=now - 1799)
        self.assertTrue(nap.why_not(t_codex_fresh, now, 30, procs))
        t_codex_old = self._fake_term(kind="codex", at=now - 3600, heard=now - 1800)
        self.assertEqual(nap.why_not(t_codex_old, now, 30, procs), "")

    def test_why_not_children_and_ps_fail(self):
        now = 10000.0
        t_cc = self._fake_term(kind="claude", pid=100, at=now - 3600, updated_ms=(now - 2000) * 1000)
        t_cx = self._fake_term(kind="codex", pid=200, at=now - 3600, heard=now - 2000)

        # ps 失败 → 不休眠
        self.assertTrue(nap.why_not(t_cc, now, 30, None))
        self.assertTrue(nap.why_not(t_cx, now, 30, None))

        # Claude 普通 MCP 子进程允许休眠；含 shell-snapshots/ 后代不允许
        procs_mcp = {
            100: {"ppid": 1, "rss": 100 * 1048576, "etime": 3600, "args": "claude"},
            101: {"ppid": 100, "rss": 50 * 1048576, "etime": 3590, "args": "node mcp-server.js"},
        }
        self.assertEqual(nap.why_not(t_cc, now, 30, procs_mcp), "")
        procs_bg = dict(procs_mcp)
        procs_bg[102] = {"ppid": 101, "rss": 10 * 1048576, "etime": 50, "args": "/bin/zsh -c source /Users/x/.claude/shell-snapshots/snap.sh && sleep 99"}
        self.assertTrue(nap.why_not(t_cc, now, 30, procs_bg))

        # Codex 后代晚启动 <60s 允许，>=60s 不允许
        procs_cx_ok = {
            200: {"ppid": 1, "rss": 100 * 1048576, "etime": 3600, "args": "codex"},
            201: {"ppid": 200, "rss": 50 * 1048576, "etime": 3541, "args": "node mcp.js"},
        }
        self.assertEqual(nap.why_not(t_cx, now, 30, procs_cx_ok), "")
        procs_cx_late = dict(procs_cx_ok)
        procs_cx_late[202] = {"ppid": 200, "rss": 20 * 1048576, "etime": 3540, "args": "pytest"}
        self.assertTrue(nap.why_not(t_cx, now, 30, procs_cx_late))

    def test_why_not_schedules_and_lazy_read(self):
        from datetime import datetime, timezone
        now = 1_766_800_000.0
        at = now - 3600
        iso = lambda ts: datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        procs = {100: {"ppid": 1, "rss": 100 * 1048576, "etime": 3600, "args": "claude"}}
        sid = "dddddddd-dddd-dddd-dddd-ddddddddddd1"

        # 前 5 条没通过时绝不调用 path_fn 读文件
        called = []
        t_busy = self._fake_term(sid=sid, pid=100, status="busy", at=at, updated_ms=(now - 2000) * 1000)
        self.assertTrue(nap.why_not(t_busy, now, 30, procs, path_fn=lambda s: called.append(s) or None))
        self.assertEqual(called, [])

        t_ok = self._fake_term(sid=sid, pid=100, at=at, updated_ms=(now - 2000) * 1000)
        self.assertEqual(nap.why_not(t_ok, now, 30, procs, path_fn=lambda s: None), "")

        def check_recs(recs):
            p = self.root / f"sched_{len(called)}.jsonl"
            called.append(1)
            write_jsonl(p, recs)
            return nap.why_not(t_ok, now, 30, procs, path_fn=lambda s: p)

        def tool_msg(ts, name, inp=None):
            return {"type": "assistant", "timestamp": iso(ts),
                    "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "tu1", "name": name, "input": inp or {}}]}}

        # 用户消息和 assistant 普通文本里出现 CronCreate/ScheduleWakeup/Monitor 不算
        self.assertEqual(check_recs([
            {"type": "user", "timestamp": iso(at + 10), "message": {"role": "user", "content": "请帮我用 CronCreate ScheduleWakeup Monitor"}},
            {"type": "assistant", "timestamp": iso(at + 20), "message": {"role": "assistant", "content": [{"type": "text", "text": "好的，CronCreate 和 Monitor 都讲完了"}]}},
        ]), "")

        # 接回对话时循环任务会恢复，所以启动之前建的也算；超过 7 天的已经失效
        self.assertTrue(check_recs([tool_msg(at - 10, "CronCreate")]))
        self.assertEqual(check_recs([tool_msg(now - 8 * 86400, "CronCreate")]), "")
        # 唤醒、监控跟着进程走，启动之前的不算
        self.assertEqual(check_recs([tool_msg(at - 10, "Monitor"), tool_msg(at - 5, "ScheduleWakeup", {"delaySeconds": 9999})]), "")

        # 记录没变就不重读，变了要重读
        p = self.root / "again.jsonl"
        write_jsonl(p, [tool_msg(at + 10, "CronCreate")])
        self.assertTrue(nap.why_not(t_ok, now, 30, procs, path_fn=lambda s: p))
        with mock.patch("builtins.open", side_effect=AssertionError("没变却重读了")):
            self.assertEqual(nap.why_not(t_ok, now, 30, procs, path_fn=lambda s: p), "有定时任务")
        write_jsonl(p, [tool_msg(at + 10, "CronCreate"), tool_msg(at + 20, "CronDelete")])
        self.assertEqual(nap.why_not(t_ok, now, 30, procs, path_fn=lambda s: p), "")

        # CronCreate > CronDelete → 不休眠；相等 → 可休眠
        self.assertTrue(check_recs([tool_msg(at + 10, "CronCreate")]))
        self.assertEqual(check_recs([tool_msg(at + 10, "CronCreate"), tool_msg(at + 20, "CronDelete")]), "")
        self.assertTrue(check_recs([tool_msg(at + 10, "CronCreate"), tool_msg(at + 20, "CronDelete"), tool_msg(at + 30, "CronCreate")]))

        # ScheduleWakeup：没 stop 且 时间+delay+10min 未过 → 不休眠；已过或最后一条 stop:true → 可休眠
        self.assertTrue(check_recs([tool_msg(now - 700, "ScheduleWakeup", {"delaySeconds": 200})]))  # -700+200+600 = +100 > 0
        self.assertEqual(check_recs([tool_msg(now - 900, "ScheduleWakeup", {"delaySeconds": 200})]), "")  # -900+200+600 = -100 <= 0
        self.assertEqual(check_recs([
            tool_msg(now - 100, "ScheduleWakeup", {"delaySeconds": 3600}),
            tool_msg(now - 50, "ScheduleWakeup", {"stop": True}),
        ]), "")

        # Monitor：之后无 TaskStop → 不休眠；有 TaskStop 在前仍不休眠；TaskStop 在后 → 可休眠
        self.assertTrue(check_recs([tool_msg(at + 10, "Monitor")]))
        self.assertTrue(check_recs([tool_msg(at + 5, "TaskStop"), tool_msg(at + 10, "Monitor")]))
        self.assertEqual(check_recs([tool_msg(at + 10, "Monitor"), tool_msg(at + 20, "TaskStop")]), "")

    def test_no_idle_stamp_uses_screen(self):
        """没登记闲置起点的（旧套壳）看画面动静，不能拿启动时间算，否则刚答完就被停。"""
        now = 100000.0
        procs = {100: {"ppid": 1, "rss": 1, "etime": 90000, "args": "claude"}}
        t = self._fake_term(pid=100, at=now - 90000, heard=now - 60)
        self.assertEqual(nap.why_not(t, now, 30, procs), "闲置时间不够")
        t.heard = now - 1801
        self.assertEqual(nap.why_not(t, now, 30, procs), "")

    def test_mark_survives_listing_while_stopping(self):
        """进程正在退出时列表刷新，不能把刚打的“已休眠”清掉；过一会儿还在跑才清。"""
        sid = "ffffffff-ffff-ffff-ffff-fffffffffff9"
        self._make_claude(sid, "正在退出")
        term.terms[:] = [self._fake_term(sid=sid, pid=6001)]
        nap.table = lambda fresh=False: {}
        nap.mark(sid)
        self.assertNotIn("nap", {r["id"]: r for r in server.listing("")["rows"]}[sid])
        self.assertIn(sid, nap.slept())
        term.terms.clear()
        server._live["at"] = 0
        self.assertIn("nap", {r["id"]: r for r in server.listing("")["rows"]}[sid])
        term.terms[:] = [self._fake_term(sid=sid, pid=6001)]
        nap.mark(sid, now=time.time() - 31)
        server.listing("")
        self.assertNotIn(sid, nap.slept())

    def test_nap_once_races_errors_and_limit(self):
        now = 20000.0
        procs = {p: {"ppid": 1, "rss": 200 * 1048576, "etime": 5000, "args": "claude"} for p in range(1001, 1010)}
        table_calls = []
        def fake_table(fresh=False):
            table_calls.append(fresh)
            return procs
        nap.table = fake_table

        # 1. 第一遍通过，拿锁后变忙 → 不停也不 mark
        s_race = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeee1"
        t_race = self._fake_term(sid=s_race, pid=1001, at=now - 3600, updated_ms=(now - 2000) * 1000)
        info_calls = [0]
        def race_info():
            info_calls[0] += 1
            return {"sessionId": s_race, "status": "idle" if info_calls[0] == 1 else "busy", "statusUpdatedAt": (now - 2000) * 1000}
        t_race.info = race_info
        term.terms[:] = [t_race]
        self.assertEqual(server.nap_once(now=now), [])
        self.assertTrue(t_race.alive)
        self.assertNotIn(s_race, nap.slept())
        self.assertIn(True, table_calls)  # 第二遍现查 ps（fresh=True）

        # 2. 单个抛异常不影响下一个；停不掉时 wake；一轮最多 3 个；不进 _lost 且 state 无 failed
        s_err = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeee2"
        s_stuck = "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeee3"
        t_err = self._fake_term(sid=s_err, pid=1002, at=now - 3600, updated_ms=(now - 2000) * 1000)
        t_err.stop = mock.Mock(side_effect=RuntimeError("boom"))
        t_stuck = self._fake_term(sid=s_stuck, pid=1003, at=now - 3600, updated_ms=(now - 2000) * 1000)
        t_stuck.stop = lambda: setattr(t_stuck, "stopped", True)  # alive 仍 True

        goods = [
            self._fake_term(sid=f"eeeeeeee-eeee-eeee-eeee-eeeeeeeeee1{i}", pid=1004 + i, at=now - 3600, updated_ms=(now - 2000) * 1000)
            for i in range(4)
        ]
        for t in goods:
            t.code = -15  # 模拟 SIGTERM 退出码，验证 stopped=True 不会报 failed
        term.terms[:] = [t_err, t_stuck, *goods]
        server._live["at"] = 9999999999.0

        done = server.nap_once(now=now)
        self.assertEqual(len(done), 3)
        self.assertEqual(done, [g.sid for g in goods[:3]])
        self.assertEqual(server._live["at"], 0)
        self.assertNotIn(s_err, nap.slept())
        self.assertNotIn(s_stuck, nap.slept())
        for g in goods[:3]:
            self.assertFalse(g.alive)
            self.assertTrue(g.stopped)
            self.assertIn(g.sid, nap.slept())
            self.assertNotIn(g.sid, server._lost)
            st = term.state(g.sid)
            self.assertEqual(st, {"on": False})
            self.assertNotIn("failed", st)
        self.assertTrue(goods[3].alive)  # 第 4 个留到下一轮

    def test_term_key_and_meta_restore(self):
        t = object.__new__(term.Term)
        t.sid, t.cwd, t.kind, t.known = "k-1", str(self.proj), "claude", True
        t.old, t.had, t.skip, t.at, t.first, t.ready, t.stopped = set(), set(), False, 100.0, "", True, False
        t.typed, t.keyed, t._in_paste, t._pending = False, 0.0, False, None
        t.kid = None
        written, saves = [], []
        t.write = lambda b: written.append(b)
        t._save_meta = lambda: saves.append((t.typed, t.keyed))
        st = {"status": "waiting"}
        t.info = lambda: st

        # 它在问权限时按的 1、y 是回答，不算没发出去的字
        t.key(b"1")
        self.assertFalse(t.typed)
        st["status"], t.keyed = "idle", 0.0

        # 终端自动应答不更新 keyed 也不算打字
        for seq in (b"\x1b[?1;2c", b"\x1b[12;1R", b"\x1b]10;rgb:ffff/ffff/ffff\x07", b"\x1b]10;rgb:0/0/0\x1b\\", b"\x1b[I", b"\x1b[O"):
            t.key(seq)
            self.assertEqual(t.keyed, 0.0, seq)
            self.assertFalse(t.typed, seq)
        self.assertEqual(saves, [])

        # 方向键更新 keyed，不改变 typed
        t.key(b"\x1b[A")
        self.assertGreater(t.keyed, 0.0)
        self.assertFalse(t.typed)
        self.assertEqual(saves, [])

        # 打字置 typed=True，只在变化时 _save_meta
        t.key(b"h")
        self.assertTrue(t.typed)
        self.assertEqual(len(saves), 1)
        t.key(b"ello")
        self.assertTrue(t.typed)
        self.assertEqual(len(saves), 1)

        # 回车清 typed=False 并保存
        t.key(b"\r")
        self.assertFalse(t.typed)
        self.assertEqual(len(saves), 2)

        # 粘贴里带换行不算回车，置 typed=True
        t.key(b"\x1b[200~line1\r\nline2\x1b[201~")
        self.assertTrue(t.typed)
        self.assertEqual(len(saves), 3)

        # Ctrl+C / Ctrl+U 清 typed=False
        t.key(b"\x03")
        self.assertFalse(t.typed)
        t.key("中文".encode())
        self.assertTrue(t.typed)
        t.key(b"\x15")
        self.assertFalse(t.typed)

        # 粘贴后跟回车 → 清 typed
        t.key(b"\x1b[200~abc\rdef\x1b[201~\r")
        self.assertFalse(t.typed)

        # say() 成功后清 typed=False 并更新 keyed
        t.typed, t.keyed = True, 1.0
        t.typing = threading.Lock()
        t.put = lambda b: written.append(b)
        t.turns = lambda: 0
        t.say("测试消息")
        self.assertFalse(t.typed)
        self.assertGreater(t.keyed, 1000.0)

        # 旧 meta 恢复（没有 typed/keyed）与新 meta 恢复
        meta_json = t._meta_json()
        parsed = json.loads(meta_json)
        self.assertIn("typed", parsed)
        self.assertIn("keyed", parsed)

        with mock.patch.object(term._keeper, "open_stream", return_value=(mock.MagicMock(), {"base": 0, "end": 0, "alive": True})), \
             mock.patch("threading.Thread"):
            t_old = term.Term("r-1", str(self.proj), [], "claude", _restore=(
                {"id": "k1", "pid": 123, "alive": True, "code": None, "cols": 80, "rows": 24, "heard": 500.0},
                {"sid": "r-1", "cwd": str(self.proj), "kind": "claude", "at": 400.0},
            ))
            self.assertFalse(t_old.typed)
            self.assertEqual(t_old.keyed, 0.0)

            t_new = term.Term("r-2", str(self.proj), [], "claude", _restore=(
                {"id": "k2", "pid": 124, "alive": True, "code": None, "cols": 80, "rows": 24, "heard": 500.0},
                {"sid": "r-2", "cwd": str(self.proj), "kind": "claude", "at": 400.0, "typed": True, "keyed": 456.5},
            ))
            self.assertTrue(t_new.typed)
            self.assertEqual(t_new.keyed, 456.5)

    def test_usage_and_table_cache_and_failure(self):
        mb = 1024 * 1024
        procs = {
            10: {"ppid": 1, "rss": 500 * mb, "etime": 100, "args": "claude"},
            11: {"ppid": 10, "rss": 314 * mb, "etime": 95, "args": "mcp1"},
            12: {"ppid": 11, "rss": 10 * mb, "etime": 90, "args": "mcp2"},
            99: {"ppid": 1, "rss": 999 * mb, "etime": 100, "args": "other"},
        }
        # 500 + 314 + 10 = 824 MB → 四舍五入到 820 MB
        self.assertEqual(nap.usage(10, procs), 820 * mb)
        procs[12]["rss"] = 12 * mb  # 826 MB → 830 MB
        self.assertEqual(nap.usage(10, procs), 830 * mb)
        self.assertIsNone(nap.usage(10, None))
        self.assertIsNone(nap.usage(777, procs))

        # 防环（互为父子 + 自环）
        cyc = {
            1: {"ppid": 2, "rss": 12 * mb, "etime": 10, "args": "a"},
            2: {"ppid": 1, "rss": 14 * mb, "etime": 10, "args": "b"},
            3: {"ppid": 3, "rss": 16 * mb, "etime": 10, "args": "c"},
        }
        self.assertEqual(nap.usage(1, cyc), 30 * mb)  # 26 MB -> 30 MB
        self.assertEqual(nap.usage(3, cyc), 20 * mb)  # 16 MB -> 20 MB

        # table() 解析、20s 缓存、fresh 绕过、失败返回 None
        sample = "  10     1 102400    01:02:03 claude --resume abc\n  11    10  51200 2-03:04:05 node mcp.js\n"
        ok_res = types.SimpleNamespace(returncode=0, stdout=sample, stderr="")
        with mock.patch("nap.subprocess.run", return_value=ok_res) as mrun:
            p1 = nap.table()
            p2 = nap.table()
            self.assertEqual(mrun.call_count, 1)
            self.assertIs(p1, p2)
            self.assertEqual(p1[10]["etime"], 3723)
            self.assertEqual(p1[11]["etime"], 2 * 86400 + 3 * 3600 + 4 * 60 + 5)
            self.assertEqual(nap.usage(10, p1), 150 * mb)
            nap.table(fresh=True)
            self.assertEqual(mrun.call_count, 2)

        with mock.patch("nap.subprocess.run", side_effect=subprocess.TimeoutExpired("ps", 5)):
            self.assertIsNone(nap.table(fresh=True))
        with mock.patch("nap.subprocess.run", return_value=types.SimpleNamespace(returncode=1, stdout="", stderr="err")):
            self.assertIsNone(nap.table(fresh=True))

    def test_store_http_api_and_listing(self):
        # 坏 nap.json 当成空的
        nap.FILE.write_text("{broken json", encoding="utf-8")
        self.assertEqual(nap.after(), 30)
        self.assertEqual(nap.slept(), {})

        # wake 没有时不写盘
        nap.FILE.unlink()
        self.assertFalse(nap.wake("nonexistent"))
        self.assertFalse(nap.FILE.exists())

        # mark 权限 0600 + 7 天过期 + 200 条上限
        now = time.time()
        nap.mark("old-sid", now=now - 8 * 86400)
        self.assertEqual(nap.FILE.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("old-sid", nap.slept(now=now))
        for i in range(205):
            nap.mark(f"sid-{i}", now=now + i * 0.01)
        sl = nap.slept(now=now + 5)
        self.assertEqual(len(sl), 200)
        self.assertNotIn("sid-0", sl)
        self.assertIn("sid-204", sl)

        # 重置 nap.json 测 /api/nap 与 listing
        nap.FILE.unlink()
        s_web = "ffffffff-ffff-ffff-ffff-fffffffffff1"
        s_tty = "ffffffff-ffff-ffff-ffff-fffffffffff2"
        s_nap = "ffffffff-ffff-ffff-ffff-fffffffffff3"
        s_auto = "ffffffff-ffff-ffff-ffff-fffffffffff4"
        self._make_claude(s_web, "网页运行")
        self._make_claude(s_tty, "终端运行")
        self._make_claude(s_nap, "休眠对话")
        self._make_claude(s_auto, "脚本休眠对话", auto=True)

        nap.mark(s_nap)
        nap.mark(s_auto)
        mb = 1024 * 1024
        procs = {
            6001: {"ppid": 1, "rss": 820 * mb, "etime": 100, "args": "claude"},
            6002: {"ppid": 6001, "rss": 100 * mb, "etime": 90, "args": "mcp"},
            6003: {"ppid": 1, "rss": 1270 * mb, "etime": 200, "args": "claude"},
        }
        nap.table = lambda fresh=False: procs
        tw = self._fake_term(sid=s_web, pid=6001, status="idle")
        term.terms[:] = [tw]
        server.running = lambda strict=False: {
            s_tty: {"pid": 6003, "tty": "ttys001", "since": 1000, "status": "idle", "name": "", "job": None}
        }
        server._live["at"] = 0

        data = server.listing("")
        self.assertEqual(data["nap"], {"after": 30, "choices": [15, 30, 60, 120, 240, 0]})
        rmap = {r["id"]: r for r in data["rows"]}
        lmap = {r["id"]: r for r in data["live"]}
        self.assertEqual(rmap[s_web]["mem"], 920 * mb)
        self.assertEqual(lmap[s_web]["mem"], 920 * mb)
        self.assertEqual(rmap[s_tty]["mem"], 1270 * mb)
        self.assertEqual(lmap[s_tty]["mem"], 1270 * mb)
        self.assertIn("nap", rmap[s_nap])
        self.assertNotIn("mem", rmap[s_nap])
        self.assertIn(s_auto, rmap)  # 被休眠的脚本对话也要能看到
        self.assertIn("nap", rmap[s_auto])

        # 重新运行后标记消失，之后停掉也不会回来
        nap.mark(s_nap, now=time.time() - 60)
        server.running = lambda strict=False: {
            s_nap: {"pid": 6003, "tty": "ttys001", "since": 1000, "status": "idle", "name": "", "job": None}
        }
        server._live["at"] = 0
        d2 = server.listing("")
        rmap2 = {r["id"]: r for r in d2["rows"]}
        self.assertNotIn("nap", rmap2[s_nap])
        self.assertNotIn(s_nap, nap.slept())

        # 删除对话时 wake
        server.running = lambda strict=False: {}
        term.terms.clear()
        server._live["at"] = 0
        server.delete(s_auto)
        self.assertNotIn(s_auto, nap.slept())

        # HTTP POST /api/nap
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        old_hosts = set(server.HOSTS)
        server.HOSTS.add(f"127.0.0.1:{port}")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            def post(body, token=server.TOKEN):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                hdrs = {"Host": f"127.0.0.1:{port}"}
                if token is not None:
                    hdrs["X-Token"] = token
                raw = json.dumps(body).encode()
                hdrs["Content-Length"] = str(len(raw))
                conn.request("POST", "/api/nap", body=raw, headers=hdrs)
                resp = conn.getresponse()
                txt = resp.read().decode("utf-8")
                conn.close()
                return resp.status, json.loads(txt)

            self.assertEqual(post({"after": 60}, token=None)[0], 403)
            st, res = post({"after": 60})
            self.assertEqual(st, 200)
            self.assertEqual(res, {"after": 60, "message": "闲置 60 分钟后自动休眠"})
            self.assertEqual(nap.after(), 60)

            st, res = post({"after": 0})
            self.assertEqual(st, 200)
            self.assertEqual(res, {"after": 0, "message": "已关闭自动休眠"})

            for bad in (45, -1, True, False, "30", None, 30.0):
                st, res = post({"after": bad})
                self.assertEqual(st, 400, f"bad={bad!r}")
                self.assertIn("没有这个选项", res["error"])
        finally:
            srv.shutdown()
            srv.server_close()
            server.HOSTS.clear()
            server.HOSTS.update(old_hosts)

        # 前端兼容与文案检查
        html = (REPO / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="napset" hidden', html)
        self.assertIn('id="napafter"', html)
        self.assertIn("已休眠，发消息会自动接上", html)
        self.assertIn("r.mem,r.nap", html)
        self.assertNotIn("一键休眠", html)

    def test_e2e_keeper_nap(self):
        """用真实 keeper 跑假 claude 脚本（含子进程 + 登记文件 idle）端到端休眠，确认主进程和子进程都没了。"""
        import zlib
        tag = zlib.crc32(str(self.root).encode())
        base = TMP_BASE
        ks = base / f"ccdesk-nap-{tag:08x}.keep"
        keep_sock = ks
        orig_keep, orig_script = term.KEEP_SOCK, term.KEEPER_SCRIPT
        term.KEEP_SOCK = keep_sock
        term.KEEPER_SCRIPT = REPO / "keeper.py"
        term._keeper.close()

        fake_home = self.root / "e2e_home"
        sess_dir = fake_home / ".claude/sessions"
        sess_dir.mkdir(parents=True)
        agents.HOME = fake_home
        agents.invalidate()
        server.RUNNING = sess_dir
        term.RUNNING = sess_dir

        sid = "99999999-9999-9999-9999-999999999991"
        child_pid_file = self.root / "child.pid"
        fake_claude = self.root / "fake_claude.py"
        fake_claude.write_text(
            "import json, os, subprocess, sys, time\n"
            "sess_dir, sid, child_file = sys.argv[1:4]\n"
            "ch = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            "open(child_file, 'w').write(str(ch.pid))\n"
            "old_ms = int((time.time() - 3600) * 1000)\n"
            "reg = {'pid': os.getpid(), 'sessionId': sid, 'status': 'idle', 'statusUpdatedAt': old_ms}\n"
            "p = os.path.join(sess_dir, f'{os.getpid()}.json')\n"
            "open(p + '.tmp', 'w').write(json.dumps(reg))\n"
            "os.replace(p + '.tmp', p)\n"
            "print('READY', flush=True)\n"
            "while True:\n"
            "    time.sleep(1)\n",
            encoding="utf-8",
        )
        try:
            t = term.start(sid, str(self.proj), [sys.executable, "-u", str(fake_claude), str(sess_dir), sid, str(child_pid_file)], "claude", True)
            self.assertIsNotNone(t.kid)
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if child_pid_file.exists() and t.info().get("status") == "idle":
                    break
                time.sleep(0.05)
            self.assertEqual(t.info().get("status"), "idle")
            self.assertTrue(child_pid_file.exists())
            main_pid = t.proc.pid
            child_pid = int(child_pid_file.read_text().strip())
            t.at = time.time() - 3600  # 模拟已启动 1 小时

            # 沙箱里 setuid /bin/ps 可能被禁；若真实 ps 可用则直接用真实 ps，否则注入真实主/子 PID
            real_procs = self.orig[11](fresh=True)
            if real_procs is not None:
                nap.table = self.orig[11]
            else:
                nap.table = lambda fresh=False: {
                    main_pid: {"ppid": 1, "rss": 500 * 1048576, "etime": 3600, "args": "python3 fake_claude.py"},
                    child_pid: {"ppid": main_pid, "rss": 50 * 1048576, "etime": 3599, "args": "python3 -c sleep"},
                }

            done = server.nap_once()
            self.assertEqual(done, [sid])
            self.assertFalse(t.alive)
            self.assertTrue(t.stopped)
            self.assertIn(sid, nap.slept())
            self.assertEqual(term.state(sid), {"on": False})
            self.assertNotIn(sid, server._lost)

            # 确认主进程和子进程都真正退出了
            def dead(pid):
                end = time.monotonic() + 3.0
                while time.monotonic() < end:
                    try:
                        os.kill(pid, 0)
                    except ProcessLookupError:
                        return True
                    time.sleep(0.05)
                return False

            self.assertTrue(dead(main_pid), f"main pid {main_pid} still alive")
            self.assertTrue(dead(child_pid), f"child pid {child_pid} still alive")
        finally:
            try:
                term.stop_all(quit_keeper=True)
            except Exception:
                pass
            term._keeper.close()
            for p in (keep_sock, Path(f"{keep_sock}.lock"), Path(f"{keep_sock}.log")):
                try:
                    p.unlink()
                except OSError:
                    pass
            term.KEEP_SOCK = orig_keep
            term.KEEPER_SCRIPT = orig_script


class TestAsks(unittest.TestCase):
    """从终端画面里认出“在等你选”的提问，和替用户选一项。"""
    R, D = "─" * 80, "╌" * 80

    def bash(self, cmd=" W=$PWD; touch $W/.t && rm $W/.t", on=1, extra="", top=True):
        opts = ["1. Yes", "2. Yes, and switch to auto mode · auto mode handles these prompts for you", "3. No"]
        return "\n".join(["⏺ Bash(x)", "", *([self.R, " Bash command", " 建一个临时文件", "", self.D] if top else []), cmd, self.D, "",
                          " A variable in this command can't be checked before it runs", "", " Do you want to proceed?",
                          *((" ❯ " if i + 1 == on else "   ") + o for i, o in enumerate(opts)), *([extra] if extra else []), "", " tab to amend · esc to cancel", "", ""])

    def test_bash(self):
        c = asks.parse(self.bash())
        self.assertEqual((c["title"], c["note"], c["body"], c["ask"], c["on"], c["more"]), ("Bash command", "建一个临时文件", "W=$PWD; touch $W/.t && rm $W/.t", "Do you want to proceed?", 0, 0))
        self.assertIn("can't be checked", c["why"])
        self.assertEqual([o["label"][:3] for o in c["options"]], ["Yes", "Yes", "No"])
        moved = asks.parse(self.bash(on=3))
        self.assertEqual((moved["sig"], moved["on"]), (c["sig"], 2))  # 光标挪动不算换了提问
        self.assertNotEqual(asks.parse(self.bash(" rm -rf x"))["sig"], c["sig"])
        self.assertEqual((asks.moves(c, 2), asks.moves(c, 0), asks.moves(moved, 0)), ("\x1b[B" * 2, "", "\x1b[A" * 2))

    def test_countdown_does_not_change_sig(self):
        def at(left):
            warn = f" Claude Code can't be sure it read this command the way the shell will, so it can't rule out a dangerous removal. ⚠ Claude Code will\n automatically block this request in {left}, to avoid holding up an unattended session"
            return asks.parse(self.bash().replace(" A variable in this command can't be checked before it runs", warn))
        a, b = at("1:14"), at("0:59")
        self.assertEqual((a["left"], b["left"], a["sig"]), ("1:14", "0:59", b["sig"]))  # 倒计时每秒变，点“允许”不能因此失效
        self.assertTrue(a["why"].endswith("a dangerous removal."))
        self.assertEqual((asks.parse(self.bash())["left"], a["sig"] != asks.parse(self.bash())["sig"]), ("", True))

    def test_cut_command_is_completed_from_record(self):
        c = asks.parse(self.bash(" │ row 9\n │ EOF", extra=" ↑ 65 more lines", top=False))
        self.assertEqual((c["more"], c["body"]), (65, "row 9\nEOF"))
        cmd = "cat <<EOF\nrow 8\nrow 9\nEOF"
        self.assertEqual((asks.whole(c, ["别的", cmd])["body"], asks.whole(c, [cmd])["more"]), (cmd, 0))
        self.assertEqual(asks.whole(c, ["别的"])["more"], 65)
        self.assertEqual(asks.whole(c, [cmd, "echo row 9\nEOF"])["more"], 65)  # 有两条都对得上，就不替换
        full = asks.parse(self.bash(" echo 很长的\n 命令"))
        self.assertEqual(asks.whole(full, ["echo 很长的命令"])["body"], "echo 很长的命令")
        self.assertEqual(asks.whole(full, ["rm x; echo 很长的命令"])["body"], "echo 很长的\n命令")  # 没说被截断，就要整条一样

    def test_question_and_multi(self):
        q = "\n".join([self.R, "  Ask · 晚饭", "", "  晚饭吃什么？", "  ❯ 1. 面条", "       十几分钟", "    2. 饺子", "       包的", "    3. Type something else", "", "  ↑/↓ to navigate · enter to select · esc to cancel"])
        c = asks.parse(q)
        self.assertEqual((c["title"], c["ask"], c["options"][1]), ("Ask · 晚饭", "晚饭吃什么？", {"label": "饺子", "note": "包的"}))
        self.assertTrue(c["options"][2]["write"])
        self.assertIsNone(asks.parse(q.replace("1. 面", "1. [ ] 面").replace("2. 饺", "2. [ ] 饺")))

    def test_codex_and_trust(self):
        c = asks.parse("\n".join(["  Would you like to run the following command?", "", "  Environment: local", "", "  Reason: 沙箱只读", "", "  $ touch a", "", "› 1. Yes, proceed (y)", "  2. Yes, and don't ask again for commands that start with `touch a` (p)", "  3. No, and tell Codex what to do differently (esc)", "", "  Press enter to confirm or esc to cancel"]))
        self.assertEqual((c["ask"], c["why"], c["body"], len(c["options"])), ("Would you like to run the following command?", "沙箱只读", "touch a", 3))
        c = asks.parse("\n".join([self.R, " Trust this folder?", "", " │ /tmp/x", "", " Files here can run code without asking.", "", " ❯ No, exit", "   Yes, I trust this folder", "", " enter to confirm · esc to cancel"]))
        self.assertEqual((c["ask"], c["body"], c["on"], [o["label"] for o in c["options"]]), ("Trust this folder?", "/tmp/x", 0, ["No, exit", "Yes, I trust this folder"]))

    def test_codex_folder(self):
        c = asks.parse("\n".join(["  Folder access", "  /tmp/x", "", "  Trust this folder? Codex can read, edit, and run files here. Folder", "  settings can run code.", "", "› 1. Trust and continue", "  2. Back to Agent Command Center", "", "  enter continue · esc back · ⌃c quit"]))
        self.assertEqual((c["ask"], c["why"], c["body"], len(c["options"])), ("Trust this folder?", "Codex can read, edit, and run files here. Folder settings can run code.", "/tmp/x", 2))

    def test_not_asking(self):
        for t in ("", "❯ 1. 第一件事\n  2. 第二件\n\n  ? for shortcuts", self.bash() + "\n⏺ 好了\n\n" + self.R + "\n❯\n" + self.R + "\n  ? for shortcuts",
                  "> 说点什么\n⣾ Loading...\n" + self.R + "\n>\n" + self.R + "\nesc to cancel"):
            self.assertIsNone(asks.parse(t), t)

    def test_answer(self):
        me, sent = self, []

        class T:
            kind, page = "claude", 1

            def look(self):
                return me.bash(on=self.page) if self.page else "❯\n? for shortcuts"

            def key(self, k):
                sent.append(k)
                self.page = 0 if k == "\r" else self.page + k.count("\x1b[B") - k.count("\x1b[A")
        t, sig = T(), asks.parse(self.bash())["sig"]
        with mock.patch.object(server.term, "of", lambda sid: t):
            with self.assertRaises(server.Fail):
                server.answer({"id": "x", "n": 0, "sig": "旧的"})
            with self.assertRaises(server.Fail):
                server.answer({"id": "x", "n": 3, "sig": sig})
            self.assertEqual(sent, [])  # 对不上就一个键也不按
            self.assertEqual(server.answer({"id": "x", "n": 2, "sig": sig}), "")
            self.assertEqual(sent, ["\x1b[B\x1b[B", "\r"])
        typed, page = [], [self.bash()]

        def osa(script, dev, *rest):
            if script == server.PEEK:
                return "ok" + page[0]
            typed.append((dev, *rest))
            page[0] = "❯"
            return "ok"
        runs = [{"x": {"tty": "ttys9", "status": "waiting"}}, {}, {}, {}, {}]
        with mock.patch.object(server.term, "of", lambda sid: None), mock.patch.object(server, "live_all", lambda: runs), mock.patch.object(server, "osa", osa):
            self.assertEqual(server.ask_card("x", {"on": False})["sig"], sig)
            self.assertEqual(server.answer({"id": "x", "n": 1, "sig": sig}), "")
            self.assertEqual(typed, [("/dev/ttys9", "\x1b[B")])
            page[0] = self.bash()
            with self.assertRaises(server.Fail):  # 手机上不能替你操作电脑终端里的窗口
                server.answer({"id": "x", "n": 1, "sig": sig}, True)
            self.assertEqual(len(typed), 1)
            runs[0]["x"]["status"] = "busy"
            with self.assertRaises(server.Fail):
                server.answer({"id": "x", "n": 1, "sig": sig})
def _decode_qr_matrix(rows):
    """独立的 ISO/IEC 18004 二维码解码校验器（支持版本 1–26 纠错等级 M 字节模式）。"""
    n = len(rows)
    assert n >= 21 and (n - 17) % 4 == 0 and all(len(r) == n for r in rows)
    ver = (n - 17) // 4
    assert 1 <= ver <= 26
    mat = [[1 if ch == "1" else 0 for ch in r] for r in rows]

    # 校验三个定位图案
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(7):
            for dc in range(7):
                want = 1 if (dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4)) else 0
                assert mat[r0 + dr][c0 + dc] == want, f"finder mismatch at {(r0 + dr, c0 + dc)}"
    # 校验时序图案与固定黑点
    for i in range(8, n - 8):
        assert mat[6][i] == ((i + 1) & 1)
        assert mat[i][6] == ((i + 1) & 1)
    assert mat[n - 8][8] == 1

    # 读取两份格式信息并做 BCH 校验
    f1 = 0
    for c in (0, 1, 2, 3, 4, 5, 7, 8):
        f1 = (f1 << 1) | mat[8][c]
    for r in (7, 5, 4, 3, 2, 1, 0):
        f1 = (f1 << 1) | mat[r][8]
    f2 = 0
    for i in range(7):
        f2 = (f2 << 1) | mat[n - 1 - i][8]
    for i in range(8):
        f2 = (f2 << 1) | mat[8][n - 8 + i]
    assert f1 == f2, f"format copies differ: {f1:#x} vs {f2:#x}"
    raw_fmt = f1 ^ 0x5412
    rem = raw_fmt
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= 0x537 << (i - 10)
    assert rem == 0, f"format BCH failed: {raw_fmt:#x}"
    ec_bits = (raw_fmt >> 13) & 3
    mask_id = (raw_fmt >> 10) & 7
    assert ec_bits == 0b00, f"expected level M (00), got {ec_bits:02b}"

    # 版本 >= 7 读取两份版本信息并做 BCH 校验
    if ver >= 7:
        v1 = v2 = 0
        for i in range(18):
            a, b = divmod(i, 3)
            v1 |= mat[n - 11 + b][a] << i
            v2 |= mat[a][n - 11 + b] << i
        assert v1 == v2 and (v1 >> 12) == ver
        vrem = v1
        for i in range(17, 11, -1):
            if vrem & (1 << i):
                vrem ^= 0x1F25 << (i - 12)
        assert vrem == 0, f"version BCH failed: {v1:#x}"

    # 标记功能区
    func = [[False] * n for _ in range(n)]
    for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                if 0 <= r0 + dr < n and 0 <= c0 + dc < n:
                    func[r0 + dr][c0 + dc] = True
    for i in range(n):
        func[6][i] = func[i][6] = True
    align = ((), (), (6, 18), (6, 22), (6, 26), (6, 30), (6, 34), (6, 22, 38), (6, 24, 42), (6, 26, 46), (6, 28, 50),
        (6, 30, 54),
        (6, 32, 58),
        (6, 34, 62),
        (6, 26, 46, 66),
        (6, 26, 48, 70),
        (6, 26, 50, 74),
        (6, 30, 54, 78),
        (6, 30, 56, 82),
        (6, 30, 58, 86),
        (6, 34, 62, 90),
        (6, 28, 50, 72, 94),
        (6, 26, 50, 74, 98),
        (6, 30, 54, 78, 102),
        (6, 28, 54, 80, 106),
        (6, 32, 58, 84, 110),
        (6, 30, 58, 86, 114),
    )[ver]
    for r0 in align:
        for c0 in align:
            if (r0, c0) not in ((6, 6), (6, n-7), (n-7, 6)):
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        func[r0 + dr][c0 + dc] = True
    for i in range(9):
        func[8][i] = func[i][8] = True
    for i in range(n - 8, n):
        func[8][i] = True
    for i in range(n - 7, n):
        func[i][8] = True
    func[n - 8][8] = True
    if ver >= 7:
        for a in range(6):
            for b in range(3):
                func[n - 11 + b][a] = func[a][n - 11 + b] = True

    mask_fns = (
        lambda r, c: (r + c) % 2 == 0,
        lambda r, c: r % 2 == 0,
        lambda r, c: c % 3 == 0,
        lambda r, c: (r + c) % 3 == 0,
        lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
        lambda r, c: ((r * c) % 2) + ((r * c) % 3) == 0,
        lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
        lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
    )
    mfn = mask_fns[mask_id]

    bits = []
    up = True
    col = n - 1
    while col > 0:
        if col == 6:
            col -= 1
        for r in (range(n - 1, -1, -1) if up else range(n)):
            for c in (col, col - 1):
                if not func[r][c]:
                    bits.append(mat[r][c] ^ (1 if mfn(r, c) else 0))
        up = not up
        col -= 2

    # 解析码字并拆块校验 Reed-Solomon 伴随式全部为 0
    spec = (
        None,
        (16, 10, 1, 16, 0, 0),
        (28, 16, 1, 28, 0, 0),
        (44, 26, 1, 44, 0, 0),
        (64, 18, 2, 32, 0, 0),
        (86, 24, 2, 43, 0, 0),
        (108, 16, 4, 27, 0, 0),
        (124, 18, 4, 31, 0, 0),
        (154, 22, 2, 38, 2, 39),
        (182, 22, 3, 36, 2, 37),
        (216, 26, 4, 43, 1, 44),
        (254, 30, 1, 50, 4, 51),  # V11
        (290, 22, 6, 36, 2, 37),  # V12
        (334, 22, 8, 37, 1, 38),  # V13
        (365, 24, 4, 40, 5, 41),  # V14
        (415, 24, 5, 41, 5, 42),  # V15
        (453, 28, 7, 45, 3, 46),  # V16
        (507, 28, 10, 46, 1, 47),  # V17
        (563, 26, 9, 43, 4, 44),  # V18
        (627, 26, 3, 44, 11, 45),  # V19
        (669, 26, 3, 41, 13, 42),  # V20
        (714, 26, 17, 42, 0, 0),  # V21
        (782, 28, 17, 46, 0, 0),  # V22
        (860, 28, 4, 47, 14, 48),  # V23
        (914, 28, 6, 45, 14, 46),  # V24
        (1000, 28, 8, 47, 13, 48),  # V25
        (1062, 28, 19, 46, 4, 47),  # V26
    )[ver]
    data_cw, ec_len, g1_n, g1_d, g2_n, g2_d = spec
    total_cw = data_cw + (g1_n + g2_n) * ec_len
    cws = []
    for i in range(total_cw):
        v = 0
        for b in bits[i * 8:(i + 1) * 8]:
            v = (v << 1) | b
        cws.append(v)

    sizes = [g1_d] * g1_n + [g2_d] * g2_n
    d_blocks = [[] for _ in sizes]
    pos = 0
    for i in range(max(sizes)):
        for bi, sz in enumerate(sizes):
            if i < sz:
                d_blocks[bi].append(cws[pos])
                pos += 1
    e_blocks = [[] for _ in sizes]
    for i in range(ec_len):
        for bi in range(len(sizes)):
            e_blocks[bi].append(cws[pos])
            pos += 1

    # 独立 GF(256) 验证每个码块在 alpha^0 .. alpha^(ec_len-1) 处的伴随式均为 0
    gf_exp = [1]
    for _ in range(255):
        nxt = gf_exp[-1] << 1
        gf_exp.append(nxt ^ 0x11D if nxt & 0x100 else nxt)
    gf_log = {v: i for i, v in enumerate(gf_exp[:255])}
    for db, eb in zip(d_blocks, e_blocks):
        full = db + eb
        for j in range(ec_len):
            val = 0
            root = gf_exp[j]
            for coef in full:
                if val:
                    val = gf_exp[(gf_log[val] + gf_log[root]) % 255]
                val ^= coef
            assert val == 0, f"RS syndrome non-zero for V{ver} root={j}"

    dbits = []
    for db in d_blocks:
        for byte in db:
            for i in range(7, -1, -1):
                dbits.append((byte >> i) & 1)
    mode = 0
    for b in dbits[:4]:
        mode = (mode << 1) | b
    assert mode == 0b0100, f"expected byte mode 0100, got {mode:04b}"
    lw = 8 if ver <= 9 else 16
    blen = 0
    for b in dbits[4:4 + lw]:
        blen = (blen << 1) | b
    out = bytearray()
    off = 4 + lw
    for i in range(blen):
        byte = 0
        for b in dbits[off + i * 8:off + (i + 1) * 8]:
            byte = (byte << 1) | b
        out.append(byte)
    return bytes(out).decode("utf-8")


class TestPhoneLan(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ccdesk_phone_", dir=TMP_BASE))
        self.orig_dir = phone.DIR
        self.orig_ifconfig = phone._ifconfig
        self.orig_default = phone._default_iface
        self.orig_local = phone._local_hostname
        self.orig_comp = phone._computer_name
        self.orig_env_port = os.environ.get("CS_PHONE_PORT")
        phone.stop()
        phone.DIR = self.root / "phone"
        phone.clear_pair_code()
        phone._clear_data_cache()
        phone._last_error = ""
        phone._online.clear()
        phone.invalidate_addrs()
        os.environ["CS_PHONE_PORT"] = "0"
        self.fake_ip = "192.168.50.10"
        self.fake_local = "test-mac.local"
        phone._ifconfig = lambda: (
            f"en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
            f"\tinet {self.fake_ip} netmask 0xffffff00 broadcast 192.168.50.255\n"
            f"\tstatus: active\n"
        )
        phone._default_iface = lambda: "en0"
        phone._local_hostname = lambda: self.fake_local
        phone._computer_name = lambda: "测试的 Mac"
        phone.configure(server.Handler, server.PORT)

    def tearDown(self):
        phone.stop()
        phone.clear_pair_code()
        phone.DIR = self.orig_dir
        phone._clear_data_cache()
        phone._ifconfig = self.orig_ifconfig
        phone._default_iface = self.orig_default
        phone._local_hostname = self.orig_local
        phone._computer_name = self.orig_comp
        phone.invalidate_addrs()
        if self.orig_env_port is None:
            os.environ.pop("CS_PHONE_PORT", None)
        else:
            os.environ["CS_PHONE_PORT"] = self.orig_env_port
        shutil.rmtree(self.root, ignore_errors=True)

    def _https(self, port, method, path, headers=None, body=None, host=None):
        import ssl as _ssl
        ctx = _ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = _ssl.CERT_NONE
        conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)
        hdrs = dict(headers or {})
        hdrs.setdefault("Host", host if host is not None else f"{self.fake_ip}:{port}")
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        if body is not None:
            hdrs.setdefault("Content-Length", str(len(body)))
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        data = resp.read()
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        set_cookies = resp.headers.get_all("Set-Cookie") or []
        conn.close()
        return resp.status, data, resp_hdrs, set_cookies

    def _approve_web(self, port, host, data):
        req = json.loads(data)
        hdrs = {"Origin": f"https://{host}"}
        def wait():
            return self._https(port, "POST", "/pair/wait", headers=hdrs, body=req)
        self.assertEqual(json.loads(wait()[1]), {"state": "waiting"})
        phone.action(dict(do="allow", id=req["id"], level="full"))
        c, data, _, cookies = wait()
        self.assertEqual((c, json.loads(data)), (200, {"state": "ok"}))
        self.assertEqual(json.loads(wait()[1]), {"state": "expired"})
        return cookies

    def _pair_device(self, port, ua="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"):
        st = phone.action({"do": "code"})
        code = st["code"]
        self.assertTrue(code)
        host = f"{self.fake_ip}:{port}"
        status, data, _, cookies = self._https(
            port, "POST", "/pair",
            headers={"Origin": f"https://{host}", "User-Agent": ua},
            body={"code": code},
        )
        self.assertEqual(status, 200, data)
        self.assertFalse(cookies)
        cookies = self._approve_web(port, host, data)
        self.assertTrue(cookies)
        cookie_val = cookies[0].split(";", 1)[0]
        # 访问首页取每台设备专属令牌
        s2, html, _, _ = self._https(port, "GET", "/", headers={"Cookie": cookie_val})
        self.assertEqual(s2, 200)
        text = html.decode("utf-8")
        m = re.search(r'const TOKEN="([^"]+)",THUMB="([^"]+)",PHONE="([^"]*)"==="1"', text)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(3), "1")
        dev_id = cookie_val.split("=", 1)[1].split(".", 1)[0]
        return dev_id, cookie_val, m.group(1), m.group(2)

    def test_qr_encoder_all_versions_and_decoding(self):
        samples = [
            "",
            "a",
            "hello world 12",
            "https://192.168.5.46:47822/pair#" + "A" * 32,
            "中文测试二维码内容😀",
            "x" * 14,
            "x" * 15,
            "x" * 26,
            "x" * 42,
            "x" * 62,
            "x" * 84,
            "x" * 106,
            "x" * 122,
            "x" * 152,
            "x" * 180,
            "x" * 181,
            "x" * 213,
        ]
        samples.extend("x" * (d - 3) for d, *_ in qr._VERSIONS[11:])
        seen_versions = set()
        for s in samples:
            mat = qr.encode(s)
            seen_versions.add((len(mat) - 17) // 4)
            decoded = _decode_qr_matrix(mat)
            self.assertEqual(decoded, s)
        self.assertEqual(seen_versions, set(range(1, 27)))
        with self.assertRaises(ValueError):
            qr.encode("x" * 1060)

    def test_ifconfig_parse_and_device_names(self):
        sample = (
            "lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384\n"
            "\tinet 127.0.0.1 netmask 0xff000000\n"
            "utun4: flags=8051<UP,POINTOPOINT,RUNNING,MULTICAST> mtu 9000\n"
            "\tinet 198.18.0.1 --> 198.18.0.1 netmask 0xfffffffc\n"
            "bridge0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
            "\tinet 192.168.2.1 netmask 0xffffff00\n"
            "en2: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
            "\tinet 172.16.0.5 netmask 0xffff0000\n"
            "\tstatus: inactive\n"
            "en1: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
            "\tinet 169.254.10.20 netmask 0xffff0000\n"
            "\tinet 8.8.8.8 netmask 0xffffff00\n"
            "\tinet 10.20.30.40 netmask 0xff000000\n"
            "\tstatus: active\n"
            "en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
            "\tinet 192.168.5.46 netmask 0xffffff00\n"
            "\tstatus: active\n"
        )
        self.assertEqual(phone.parse_ifconfig(sample, "en0"), ["192.168.5.46", "10.20.30.40"])
        self.assertEqual(phone.parse_ifconfig(sample, "en1"), ["10.20.30.40", "192.168.5.46"])
        self.assertEqual(phone.guess_device_name("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)"), "iPhone")
        self.assertEqual(phone.guess_device_name("Mozilla/5.0 (iPad; CPU OS 17_0)"), "iPad")
        self.assertEqual(phone.guess_device_name("Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/AP1A) AppleWebKit/537.36"), "Pixel 8")
        self.assertEqual(phone.guess_device_name("Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36"), "手机")
        self.assertEqual(phone.guess_device_name("curl/8.0"), "手机")
        long_ua = "Mozilla/5.0 (Linux; Android 14; " + ("VeryLongModelName" * 5) + "\r\n<script>)"
        guessed = phone.guess_device_name(long_ua)
        self.assertLessEqual(len(guessed), 40)
        self.assertNotIn("\n", guessed)

    def test_unpaired_blocks_every_route_and_bad_host(self):
        st = phone.action({"do": "on"})
        self.assertTrue(st["on"])
        port = st["port"]
        # 遍历 server.py 中 do_GET / do_POST 全部路径字面量
        src = (REPO / "server.py").read_text(encoding="utf-8")
        g_pos = src.index("def do_GET(self):")
        p_pos = src.index("def do_POST(self):")
        end_pos = src.index('if __name__ == "__main__":')
        get_paths = sorted(set(re.findall(r'"(/[^"]*)"', src[g_pos:p_pos])))
        post_paths = sorted(set(re.findall(r'"(/[^"]*)"', src[p_pos:end_pos])))
        get_paths.extend(["/vendor/xterm.js", "/vendor/xterm.css", "/file/nonexistent/a.png", "/lib-thumb/1", "/api/phone", "/unknown"])
        post_paths.extend(["/api/quit", "/api/phone", "/api/upload", "/unknown"])

        for path in dict.fromkeys(get_paths):
            if path in ("/", "/pair"):
                continue
            code, _, hdrs, _ = self._https(port, "GET", path)
            self.assertEqual(code, 403, f"unpaired GET {path} got {code}")
            self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
            self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")

        for path in dict.fromkeys(post_paths):
            if path == "/pair":
                continue
            code, _, hdrs, _ = self._https(port, "POST", path, body={})
            self.assertEqual(code, 403, f"unpaired POST {path} got {code}")
            self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
            self.assertEqual(hdrs.get("x-content-type-options"), "nosniff")

        # 没配对访问 / 返回引导小网页；/pair 返回配对小网页
        c_root, body_root, hdrs_root, _ = self._https(port, "GET", "/")
        self.assertEqual(c_root, 200)
        self.assertIn("设置 → 手机访问", body_root.decode("utf-8"))
        self.assertEqual(hdrs_root.get("referrer-policy"), "no-referrer")

        c_pair, body_pair, _, _ = self._https(port, "GET", "/pair")
        self.assertEqual(c_pair, 200)
        ptxt = body_pair.decode("utf-8")
        self.assertIn("连接这台电脑？", ptxt)
        self.assertIn("history.replaceState", ptxt)
        for bad_word in ("TLS", "token", "cookie", "证书指纹"):
            self.assertNotIn(bad_word.lower(), ptxt.lower())

        # 伪造 Host 一律 403
        for bad_host in (f"127.0.0.1:{port}", f"evil.com:{port}", f"192.168.99.99:{port}"):
            for p in ("/", "/pair", "/api/list", "/ping"):
                c, _, _, _ = self._https(port, "GET", p, host=bad_host)
                self.assertEqual(c, 403, f"fake host {bad_host} GET {p} got {c}")

    def test_pairing_lifecycle_limits_and_daily_seen(self):
        st = phone.action({"do": "on"})
        port = st["port"]
        host = f"{self.fake_ip}:{port}"
        st_code = phone.action({"do": "code"})
        code = st_code["code"]
        self.assertTrue(st_code["qr"])
        self.assertGreater(st_code["left"], 0)
        link = _decode_qr_matrix(st_code["qr"])
        self.assertEqual(link, st_code["link"])
        self.assertTrue(link.startswith(f"https://{host}/pair#{code}."))
        info = json.loads(base64.urlsafe_b64decode(link.split("#")[1].split(".")[1] + "==="))
        self.assertEqual(set(info), {"v", "a", "k", "n"})
        self.assertEqual(info["a"], [host])

        # 缺少 Origin / 错误 Origin -> 403
        c, _, _, _ = self._https(port, "POST", "/pair", body={"code": code})
        self.assertEqual(c, 403)
        c, _, _, _ = self._https(port, "POST", "/pair", headers={"Origin": f"http://{host}"}, body={"code": code})
        self.assertEqual(c, 403)
        c, _, _, _ = self._https(port, "POST", "/pair", headers={"Origin": "https://evil.com"}, body={"code": code})
        self.assertEqual(c, 403)
        # Content-Length > 1KB -> 400
        c, _, _, _ = self._https(port, "POST", "/pair", headers={"Origin": f"https://{host}"}, body="x" * 1025)
        self.assertEqual(c, 400)

        # 连续错 5 次让当前码作废
        for i in range(5):
            c, _, _, _ = self._https(port, "POST", "/pair", headers={"Origin": f"https://{host}"}, body={"code": f"wrong-{i}"})
            self.assertEqual(c, 400)
        c, _, _, _ = self._https(port, "POST", "/pair", headers={"Origin": f"https://{host}"}, body={"code": code})
        self.assertEqual(c, 400)

        # 过期失效
        code2 = phone.action({"do": "code"})["code"]
        phone._pair["exp"] = time.monotonic() - 1
        c, _, _, _ = self._https(port, "POST", "/pair", headers={"Origin": f"https://{host}"}, body={"code": code2})
        self.assertEqual(c, 400)

        # nocode 关闭弹窗作废
        code3 = phone.action({"do": "code"})["code"]
        phone.action({"do": "nocode"})
        c, _, _, _ = self._https(port, "POST", "/pair", headers={"Origin": f"https://{host}"}, body={"code": code3})
        self.assertEqual(c, 400)

        # 正常配对成功，且不可重复用
        code4 = phone.action({"do": "code"})["code"]
        c, data, _, cookies = self._https(
            port, "POST", "/pair",
            headers={"Origin": f"https://{host}", "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)"},
            body={"code": code4},
        )
        self.assertEqual(c, 200, data)
        self.assertFalse(cookies)
        cookies = self._approve_web(port, host, data)
        self.assertIn("__Host-ccphone=", cookies[0])
        for attr in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/"):
            self.assertIn(attr, cookies[0])
        # 第二次用同一个码被拒
        c2, _, _, _ = self._https(port, "POST", "/pair", headers={"Origin": f"https://{host}"}, body={"code": code4})
        self.assertEqual(c2, 400)

        # 检查权限、phone.json 不存明文 secret、GET 状态可见新设备且 code 清空
        self.assertEqual(phone.DIR.stat().st_mode & 0o777, 0o700)
        for fn in ("phone.json", "key.pem", "cert.pem"):
            self.assertEqual((phone.DIR / fn).stat().st_mode & 0o777, 0o600)
        raw_secret = cookies[0].split(";", 1)[0].split(".", 1)[1]
        self.assertNotIn(raw_secret, (phone.DIR / "phone.json").read_text(encoding="utf-8"))
        after = phone.status()
        self.assertEqual(after["code"], "")
        self.assertEqual(len(after["devices"]), 1)
        self.assertEqual(after["devices"][0]["name"], "iPhone")

        # 同一天访问不写盘，隔天访问更新 seen 并顺延 cookie
        cookie_kv = cookies[0].split(";", 1)[0]
        pfile = phone.DIR / "phone.json"
        mtime1 = pfile.stat().st_mtime_ns
        dev_id, refresh1 = phone.authenticate_cookie(cookie_kv, now=time.time())
        self.assertIsNotNone(dev_id)
        self.assertIsNone(refresh1)
        self.assertEqual(pfile.stat().st_mtime_ns, mtime1)
        dev_id2, refresh2 = phone.authenticate_cookie(cookie_kv, now=time.time() + 2 * 86400)
        self.assertEqual(dev_id2, dev_id)
        self.assertIsNotNone(refresh2)
        self.assertIn("Max-Age=34560000", refresh2)

    def test_per_device_tokens_and_phone_restrictions(self):
        st = phone.action({"do": "on"})
        port = st["port"]
        dev_a, ck_a, tok_a, _ = self._pair_device(port, "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)")
        dev_b, ck_b, tok_b, _ = self._pair_device(port, "Mozilla/5.0 (iPad; CPU OS 17_0)")
        self.assertNotEqual(tok_a, tok_b)
        self.assertNotEqual(tok_a, server.TOKEN)
        self.assertNotEqual(tok_b, server.TOKEN)

        # 自己令牌可用，别的设备令牌与本机 TOKEN 无效
        c, _, _, _ = self._https(port, "GET", "/api/list", headers={"Cookie": ck_a, "X-Token": tok_a})
        self.assertEqual(c, 200)
        for bad_tok in (tok_b, server.TOKEN, ""):
            c, _, _, _ = self._https(port, "GET", "/api/list", headers={"Cookie": ck_a, "X-Token": bad_tok})
            self.assertEqual(c, 403, f"expected 403 for tok={bad_tok!r}")
        # Origin 不对 -> 403
        c, _, _, _ = self._https(port, "GET", "/api/list", headers={"Cookie": ck_a, "X-Token": tok_a, "Origin": "https://evil.com"})
        self.assertEqual(c, 403)

        # 手机上禁止 /api/quit 与 /api/phone，必须返回 400（不能返回 403）
        for m, p in (("POST", "/api/quit"), ("GET", "/api/phone"), ("POST", "/api/phone")):
            c, data, _, _ = self._https(port, m, p, headers={"Cookie": ck_a, "X-Token": tok_a, "Origin": f"https://{self.fake_ip}:{port}"}, body={} if m == "POST" else None)
            self.assertEqual(c, 400, f"{m} {p} got {c}")
            self.assertIn("电脑", json.loads(data.decode("utf-8"))["error"])

    def test_drop_revokes_requests_and_active_stream(self):
        import ssl as _ssl
        st = phone.action({"do": "on"})
        port = st["port"]
        dev_a, ck_a, tok_a, _ = self._pair_device(port)

        fake_t = types.SimpleNamespace(
            more=threading.Condition(),
            alive=True,
            base=0,
            buf=bytearray(b"HELLO-TERM"),
            size=(80, 24),
        )
        orig_web_term = server.web_term
        server.web_term = lambda sid: fake_t
        try:
            ctx = _ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = _ssl.CERT_NONE
            conn = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)
            conn.request("GET", "/api/term?id=fake", headers={
                "Host": f"{self.fake_ip}:{port}",
                "Cookie": ck_a,
                "X-Token": tok_a,
            })
            resp = conn.getresponse()
            self.assertEqual(resp.status, 200)
            first = resp.read(10)
            self.assertEqual(first, b"HELLO-TERM")

            # 取消配对后 2 秒内推送必须断开
            t0 = time.monotonic()
            phone.action({"do": "drop", "id": dev_a})
            try:
                rest = resp.read()
                self.assertEqual(rest, b"")
            except OSError:
                pass
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 2.0, f"stream took {elapsed:.2f}s to close")
            conn.close()

            # 取消配对后普通请求立刻 403
            c, _, _, _ = self._https(port, "GET", "/api/list", headers={"Cookie": ck_a, "X-Token": tok_a})
            self.assertEqual(c, 403)
        finally:
            server.web_term = orig_web_term

    def test_http_redirect_and_stalled_handshake_isolation(self):
        import socket as _sock
        st = phone.action({"do": "on"})
        port = st["port"]
        host = f"{self.fake_ip}:{port}"

        # 明文 HTTP + 合法 Host -> 301 到 https
        with _sock.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(f"GET /pair HTTP/1.1\r\nHost: {host}\r\n\r\n".encode("latin-1"))
            raw = s.recv(4096).decode("latin-1")
        self.assertIn("301 Moved Permanently", raw)
        self.assertIn(f"Location: https://{host}/pair", raw)
        self.assertIn("Referrer-Policy: no-referrer", raw)

        # 明文 HTTP + 非法 Host -> 直接断开不回 301
        with _sock.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(b"GET / HTTP/1.1\r\nHost: evil.com:1234\r\n\r\n")
            raw_bad = s.recv(4096)
        self.assertEqual(raw_bad, b"")

        # 多个卡住不握手的连接 + 半个 TLS 握手都不影响正常请求
        stalled = []
        try:
            for _ in range(3):
                stalled.append(_sock.create_connection(("127.0.0.1", port), timeout=5))
            half = _sock.create_connection(("127.0.0.1", port), timeout=5)
            half.sendall(b"\x16\x03\x01\x00\x50")
            stalled.append(half)
            t0 = time.monotonic()
            c, _, _, _ = self._https(port, "GET", "/pair")
            self.assertEqual(c, 200)
            self.assertLess(time.monotonic() - t0, 2.0)
        finally:
            for s in stalled:
                try:
                    s.close()
                except OSError:
                    pass

    def test_ip_change_reloads_live_cert_with_same_key(self):
        import socket as _sock
        import ssl as _ssl
        st = phone.action({"do": "on"})
        port = st["port"]
        key_before = (phone.DIR / "key.pem").read_bytes()

        def peer_cert_text():
            ctx = _ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = _ssl.CERT_NONE
            with _sock.create_connection(("127.0.0.1", port), timeout=5) as raw:
                with ctx.wrap_socket(raw, server_hostname=self.fake_ip) as tls:
                    der = tls.getpeercert(binary_form=True)
            pem = _ssl.DER_cert_to_PEM_cert(der)
            r = subprocess.run([phone.OPENSSL, "x509", "-noout", "-text"], input=pem, text=True, capture_output=True, check=True)
            return r.stdout

        txt1 = peer_cert_text()
        self.assertIn("IP Address:192.168.50.10", txt1)
        self.assertIn("CA:FALSE", txt1)
        self.assertIn("TLS Web Server Authentication", txt1)

        # IP 变化后运行中的监听自动换用新证书且沿用原私钥
        self.fake_ip = "10.0.0.88"
        phone.invalidate_addrs()
        txt2 = peer_cert_text()
        self.assertIn("IP Address:10.0.0.88", txt2)
        self.assertNotIn("IP Address:192.168.50.10", txt2)
        self.assertEqual((phone.DIR / "key.pem").read_bytes(), key_before)

    def test_bad_json_toggle_off_closes_port_and_off_does_not_listen(self):
        import socket as _sock
        # 没开时不监听
        phone.auto_start(server.Handler, server.PORT)
        self.assertIsNone(phone._server)

        # 坏的 phone.json 当作关闭且无设备，不崩溃也不监听
        phone.DIR.mkdir(parents=True, exist_ok=True)
        (phone.DIR / "phone.json").write_text("{broken json", encoding="utf-8")
        self.assertEqual(phone._read(), {"on": False, "devices": []})
        phone.auto_start(server.Handler, server.PORT)
        self.assertIsNone(phone._server)

        # 打开 -> 配对 -> 关闭后端口真的不再监听 -> 设备名单保留
        st = phone.action({"do": "on"})
        port = st["port"]
        dev_id, ck, tok, _ = self._pair_device(port)
        phone.action({"do": "off"})
        self.assertIsNone(phone._server)
        with self.assertRaises(OSError):
            _sock.create_connection(("127.0.0.1", port), timeout=1).close()
        # 再打开后不用重新扫码
        os.environ["CS_PHONE_PORT"] = "0"
        st2 = phone.action({"do": "on"})
        self.assertEqual(len(st2["devices"]), 1)
        self.assertEqual(st2["devices"][0]["id"], dev_id)
        c, _, _, _ = self._https(st2["port"], "GET", "/api/list", headers={"Cookie": ck, "X-Token": tok})
        self.assertEqual(c, 200)

    def test_web_ticket_without_cookie_and_normal_ticket_blocked(self):
        st = phone.action({"do": "on"})
        port = st["port"]
        site = self.root / "site"
        site.mkdir()
        page = site / "demo.html"
        page.write_text("<html><body>hi</body></html>", encoding="utf-8")
        img = site / "pic.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)

        web_url = look.web_page(str(page))
        img_url = look.ticket(str(img), "image/png")

        # 没配对：web 取件号可取，且 CSP 里是 https://
        c_web, body_web, hdrs_web, _ = self._https(port, "GET", web_url)
        self.assertEqual(c_web, 200)
        self.assertIn(b"hi", body_web)
        self.assertIn(f"https://{self.fake_ip}:{port}/file/", hdrs_web.get("content-security-policy", ""))
        self.assertNotIn("http://", hdrs_web.get("content-security-policy", ""))

        # 没配对：普通取件号被 403 拒
        c_img, _, _, _ = self._https(port, "GET", img_url)
        self.assertEqual(c_img, 403)

        # 伪造 Host 访问 web 取件号 -> 403
        c_bad, _, _, _ = self._https(port, "GET", web_url, host=f"evil.com:{port}")
        self.assertEqual(c_bad, 403)

        # 配对后：普通取件号可取
        _, ck, _, _ = self._pair_device(port)
        c_ok, body_img, _, _ = self._https(port, "GET", img_url, headers={"Cookie": ck})
        self.assertEqual(c_ok, 200)
        self.assertTrue(body_img.startswith(b"\x89PNG"))

    def test_localhost_api_list_same_and_frontend_contract(self):
        # /api/list 包含 phone 字段且不破坏 same 判断
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        old_hosts = set(server.HOSTS)
        server.HOSTS.add(f"127.0.0.1:{port}")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            def req(method, path, body=None):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                hdrs = {"Host": f"127.0.0.1:{port}", "X-Token": server.TOKEN}
                raw = json.dumps(body).encode() if body is not None else None
                if raw is not None:
                    hdrs["Content-Length"] = str(len(raw))
                conn.request(method, path, body=raw, headers=hdrs)
                resp = conn.getresponse()
                txt = resp.read().decode("utf-8")
                conn.close()
                return resp.status, json.loads(txt) if resp.getheader("Content-Type", "").startswith("application/json") else txt

            c1, d1 = req("GET", "/api/list")
            self.assertEqual(c1, 200)
            self.assertEqual(d1["phone"], {"on": False, "n": 0})
            c2, d2 = req("GET", "/api/list?v=" + d1["v"])
            self.assertEqual(c2, 200)
            self.assertEqual(d2, {"same": True})

            c3, p1 = req("GET", "/api/phone")
            self.assertEqual(c3, 200)
            self.assertFalse(p1["on"])
            c4, p2 = req("POST", "/api/phone", {"do": "on"})
            self.assertEqual(c4, 200)
            self.assertTrue(p2["on"])
            c5, p3 = req("POST", "/api/phone", {"do": "off"})
            self.assertEqual(c5, 200)
            self.assertFalse(p3["on"])

            # 本机首页 __PHONE__ 替换为空串 -> PHONE 为 false
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/", headers={"Host": f"127.0.0.1:{port}"})
            html_local = conn.getresponse().read().decode("utf-8")
            conn.close()
            self.assertIn('PHONE=""==="1"', html_local)
        finally:
            srv.shutdown()
            srv.server_close()
            server.HOSTS.clear()
            server.HOSTS.update(old_hosts)

        # 前端源码约定与无技术词检查
        html = (REPO / "index.html").read_text(encoding="utf-8")
        self.assertIn('const TOKEN="__TOKEN__",THUMB="__THUMB__",PHONE="__PHONE__"==="1"', html)
        self.assertIn('id="phoneset" hidden', html)
        self.assertIn('id="phone"', html)
        m_dlg = re.search(r'<dialog id="phone".*?</dialog>', html, re.S)
        self.assertIsNotNone(m_dlg)
        dlg_text = re.sub(r"<[^>]+>", "", m_dlg.group(0))
        for bad_word in ("TLS", "token", "cookie", "证书指纹"):
            self.assertNotIn(bad_word.lower(), dlg_text.lower())

    def test_cert_renew_unauth_cap_and_error_handling(self):
        import socket as _sock
        # 证书 30 天内到期时沿用原私钥重签
        cert1, key1, _ = phone.ensure_cert([self.fake_ip], self.fake_local)
        key_bytes = key1.read_bytes()
        cert_bytes = cert1.read_bytes()
        with mock.patch("phone._cert_valid_for_renew", return_value=False):
            cert2, key2, _ = phone.ensure_cert([self.fake_ip], self.fake_local)
        self.assertEqual(key2.read_bytes(), key_bytes)
        self.assertNotEqual(cert2.read_bytes(), cert_bytes)

        # 未配对连接数超过上限时直接关闭新连接
        orig_cap = phone.MAX_UNAUTH
        phone.MAX_UNAUTH = 2
        stalled = []
        try:
            st = phone.action({"do": "on"})
            port = st["port"]
            for _ in range(2):
                stalled.append(_sock.create_connection(("127.0.0.1", port), timeout=5))
            deadline = time.monotonic() + 2.0
            while len(phone._server._unauth_sockets) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            extra = _sock.create_connection(("127.0.0.1", port), timeout=2)
            try:
                extra.settimeout(2)
                try:
                    data = extra.recv(16)
                    self.assertEqual(data, b"")
                except ConnectionResetError:
                    pass
            finally:
                extra.close()
        finally:
            for s in stalled:
                try:
                    s.close()
                except OSError:
                    pass
            phone.MAX_UNAUTH = orig_cap
            phone.action({"do": "off"})

        # 端口被占时不崩溃，错误留给弹窗展示
        busy = _sock.socket(_sock.AF_INET, _sock.SOCK_STREAM)
        busy.setsockopt(_sock.SOL_SOCKET, _sock.SO_REUSEADDR, 1)
        busy.bind(("127.0.0.1", 0))
        busy.listen(1)
        busy_port = busy.getsockname()[1]
        try:
            os.environ["CS_PHONE_PORT"] = str(busy_port)
            st_err = phone.action({"do": "on"})
            self.assertFalse(st_err["on"])
            self.assertIn("占用", st_err["error"])
        finally:
            busy.close()
            os.environ["CS_PHONE_PORT"] = "0"

        # openssl 失败时不崩溃
        phone.DIR = self.root / "phone_bad_ssl"
        with mock.patch("phone.OPENSSL", "/nonexistent/openssl"):
            st_ssl = phone.action({"do": "on"})
            self.assertFalse(st_ssl["on"])
            self.assertTrue(st_ssl["error"])

    def test_slow_drip_total_timeout_per_ip_cap_and_authed_exempt(self):
        import socket as _sock
        import ssl as _ssl
        orig_total = phone.UNAUTH_TOTAL_TIMEOUT
        orig_per_ip = phone.MAX_UNAUTH_PER_IP
        phone.UNAUTH_TOTAL_TIMEOUT = 0.35
        phone.MAX_UNAUTH_PER_IP = 2
        try:
            st = phone.action({"do": "on"})
            port = st["port"]
            reaper_th = phone._server._reaper_thread
            self.assertTrue(reaper_th.is_alive())

            # 1) 明文慢速逐字节发送：每次读都不超 10s，但总时长到 0.35s 必须被清理线程强关
            s_plain = _sock.create_connection(("127.0.0.1", port), timeout=2)
            t0 = time.monotonic()
            closed_plain = False
            try:
                s_plain.settimeout(0.2)
                for ch in b"GET / HTTP/1.1\r\nHost: 192.168.50.10\r\n" * 4:
                    try:
                        s_plain.sendall(bytes([ch]))
                    except OSError:
                        closed_plain = True
                        break
                    time.sleep(0.05)
                    try:
                        if s_plain.recv(1, _sock.MSG_DONTWAIT) == b"":
                            closed_plain = True
                            break
                    except BlockingIOError:
                        pass
                    except OSError:
                        closed_plain = True
                        break
                    if time.monotonic() - t0 > 2.0:
                        break
            finally:
                s_plain.close()
            self.assertTrue(closed_plain, "plain slow-drip socket was not closed")
            self.assertLess(time.monotonic() - t0, 1.5)

            # 2) TLS 握手后慢速逐字节发请求头：总时长到 0.35s 同样强关
            ctx = _ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = _ssl.CERT_NONE
            raw_s = _sock.create_connection(("127.0.0.1", port), timeout=2)
            tls_s = ctx.wrap_socket(raw_s, server_hostname=self.fake_ip)
            t1 = time.monotonic()
            closed_tls = False
            try:
                tls_s.settimeout(0.2)
                for ch in b"GET /pair HTTP/1.1\r\nHost: 192.168.50.10\r\n" * 4:
                    try:
                        tls_s.sendall(bytes([ch]))
                    except (OSError, _ssl.SSLError):
                        closed_tls = True
                        break
                    time.sleep(0.05)
                    try:
                        data = tls_s.recv(1)
                        if data == b"":
                            closed_tls = True
                            break
                    except (_sock.timeout, TimeoutError, _ssl.SSLWantReadError):
                        pass
                    except (OSError, _ssl.SSLError):
                        closed_tls = True
                        break
                    if time.monotonic() - t1 > 2.0:
                        break
            finally:
                tls_s.close()
            self.assertTrue(closed_tls, "TLS slow-drip socket was not closed")
            self.assertLess(time.monotonic() - t1, 1.5)

            # 3) 同 IP 未配对上限（MAX_UNAUTH_PER_IP=2，低于 MAX_UNAUTH=64）
            phone.UNAUTH_TOTAL_TIMEOUT = 5.0
            stalled = []
            try:
                for _ in range(2):
                    stalled.append(_sock.create_connection(("127.0.0.1", port), timeout=2))
                dl = time.monotonic() + 2.0
                while len(phone._server._unauth_sockets) < 2 and time.monotonic() < dl:
                    time.sleep(0.02)
                extra = _sock.create_connection(("127.0.0.1", port), timeout=2)
                try:
                    extra.settimeout(2)
                    try:
                        self.assertEqual(extra.recv(16), b"")
                    except ConnectionResetError:
                        pass
                finally:
                    extra.close()
            finally:
                for s in stalled:
                    try:
                        s.close()
                    except OSError:
                        pass
            dl = time.monotonic() + 2.0
            while phone._server._unauth_sockets and time.monotonic() < dl:
                time.sleep(0.02)

            # 4) 已配对连接不受总时长和同 IP 上限限制
            phone.UNAUTH_TOTAL_TIMEOUT = 0.35
            _, ck, tok, _ = self._pair_device(port)
            fake_t = types.SimpleNamespace(
                more=threading.Condition(),
                alive=True,
                base=0,
                buf=bytearray(b"INIT"),
                size=(80, 24),
            )
            orig_web_term = server.web_term
            server.web_term = lambda sid: fake_t
            conns = []
            resps = []
            try:
                for _ in range(3):  # 超过 MAX_UNAUTH_PER_IP=2
                    c = http.client.HTTPSConnection("127.0.0.1", port, context=ctx, timeout=5)
                    c.request("GET", "/api/term?id=fake", headers={
                        "Host": f"{self.fake_ip}:{port}",
                        "Cookie": ck,
                        "X-Token": tok,
                    })
                    r = c.getresponse()
                    self.assertEqual(r.status, 200)
                    self.assertEqual(r.read(4), b"INIT")
                    conns.append(c)
                    resps.append(r)

                # 3 个已配对长连接存活超过 UNAUTH_TOTAL_TIMEOUT(0.35s)，且不占未配对名额
                time.sleep(0.55)
                c_pair, _, _, _ = self._https(port, "GET", "/pair")
                self.assertEqual(c_pair, 200)
                with fake_t.more:
                    fake_t.buf.extend(b"MORE")
                    fake_t.more.notify_all()
                for r in resps:
                    self.assertEqual(r.read(4), b"MORE")
            finally:
                with fake_t.more:
                    fake_t.alive = False
                    fake_t.more.notify_all()
                for c in conns:
                    try:
                        c.close()
                    except OSError:
                        pass
                server.web_term = orig_web_term

            # 5) 停止监听时清理线程一并退出
            phone.action({"do": "off"})
            self.assertFalse(reaper_th.is_alive())
        finally:
            phone.UNAUTH_TOTAL_TIMEOUT = orig_total
            phone.MAX_UNAUTH_PER_IP = orig_per_ip
            phone.action({"do": "off"})

    def test_non_ascii_tokens_and_non_string_pair_code(self):
        st = phone.action({"do": "on"})
        port = st["port"]
        host = f"{self.fake_ip}:{port}"
        phone.action({"do": "code"})

        # 配对页 body 里非 ASCII 配对码和非字符串 code 均正常回 400
        for bad_body in (
            {"code": "中文配对码😀"},
            {"code": 12345},
            {"code": None},
            {"code": True},
            {"code": ["abc"]},
            {"code": {"k": "v"}},
            {},
        ):
            c, data, _, _ = self._https(port, "POST", "/pair", headers={"Origin": f"https://{host}"}, body=bad_body)
            self.assertEqual(c, 400, f"body={bad_body!r} got {c}")
            self.assertIn("error", json.loads(data.decode("utf-8")))

        # 配对后手机端非 ASCII X-Token 和 lib-thumb token -> 403（不抛 TypeError）
        _, ck, _, _ = self._pair_device(port)
        non_ascii_hdr = "中文".encode("utf-8").decode("latin-1")
        c1, _, _, _ = self._https(port, "GET", "/api/list", headers={"Cookie": ck, "X-Token": non_ascii_hdr})
        self.assertEqual(c1, 403)
        c2, _, _, _ = self._https(port, "GET", "/lib-thumb/1?token=%E4%B8%AD%E6%96%87", headers={"Cookie": ck})
        self.assertEqual(c2, 403)
        c3, _, _, _ = self._https(port, "GET", "/lib-thumb/1", headers={"Cookie": ck, "X-Token": non_ascii_hdr})
        self.assertEqual(c3, 403)

        # 本机 server.py 原有两处（X-Token 与 lib-thumb token）也兼容非 ASCII -> 403
        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        lport = srv.server_address[1]
        old_hosts = set(server.HOSTS)
        server.HOSTS.add(f"127.0.0.1:{lport}")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            for path, hdrs in (
                ("/api/list", {"Host": f"127.0.0.1:{lport}", "X-Token": non_ascii_hdr}),
                ("/lib-thumb/1?token=%E4%B8%AD%E6%96%87", {"Host": f"127.0.0.1:{lport}"}),
                ("/lib-thumb/1", {"Host": f"127.0.0.1:{lport}", "X-Token": non_ascii_hdr}),
            ):
                conn = http.client.HTTPConnection("127.0.0.1", lport, timeout=5)
                conn.request("GET", path, headers=hdrs)
                resp = conn.getresponse()
                resp.read()
                conn.close()
                self.assertEqual(resp.status, 403, f"local {path} got {resp.status}")
        finally:
            srv.shutdown()
            srv.server_close()
            server.HOSTS.clear()
            server.HOSTS.update(old_hosts)

    def test_read_memory_cache_invalidation_and_copy(self):
        dev = {"id": "d1", "name": "iPhone", "hash": "a" * 64, "added": 100, "seen": 100}
        phone._write({"on": True, "devices": [dev]})
        pfile = phone.DIR / "phone.json"

        orig_read_text = Path.read_text
        reads = []

        def spy_read_text(self_path, *args, **kwargs):
            if self_path == pfile:
                reads.append(1)
            return orig_read_text(self_path, *args, **kwargs)

        with mock.patch.object(Path, "read_text", spy_read_text):
            # 刚写入时已更新缓存，直接读不触发读盘
            d1 = phone._read()
            self.assertEqual(len(reads), 0)
            self.assertTrue(d1["on"])
            self.assertEqual(d1["devices"][0]["name"], "iPhone")

            # 修改返回副本不影响缓存
            d1["on"] = False
            d1["devices"][0]["name"] = "TAMPERED"
            d1["devices"].append({"id": "d2", "name": "x", "hash": "b" * 64, "added": 1, "seen": 1})
            d2 = phone._read()
            self.assertEqual(len(reads), 0)
            self.assertTrue(d2["on"])
            self.assertEqual(len(d2["devices"]), 1)
            self.assertEqual(d2["devices"][0]["name"], "iPhone")

            # 清缓存后首次读盘 1 次，后续命中缓存不重读
            phone._clear_data_cache()
            self.assertEqual(phone._read()["devices"][0]["name"], "iPhone")
            self.assertEqual(len(reads), 1)
            self.assertEqual(phone._read()["devices"][0]["name"], "iPhone")
            self.assertEqual(len(reads), 1)

            # 外部改写文件（size/mtime/ino 变化）自动重读
            pfile.write_text(json.dumps({
                "on": True,
                "devices": [{"id": "d1", "name": "iPad Pro", "hash": "a" * 64, "added": 100, "seen": 100}],
            }), encoding="utf-8")
            self.assertEqual(phone._read()["devices"][0]["name"], "iPad Pro")
            self.assertEqual(len(reads), 2)
            self.assertEqual(phone._read()["devices"][0]["name"], "iPad Pro")
            self.assertEqual(len(reads), 2)

            # 仅 mtime_ns 变化也会触发重读
            st = os.stat(pfile)
            os.utime(pfile, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
            self.assertEqual(phone._read()["devices"][0]["name"], "iPad Pro")
            self.assertEqual(len(reads), 3)

            # 文件删除后返回默认关闭状态且不读盘
            pfile.unlink()
            self.assertEqual(phone._read(), {"on": False, "devices": []})
            self.assertEqual(len(reads), 3)

    def test_pair_page_escaping_css_and_retry_behavior(self):
        evil_name = "My Mac </script><script>alert(1)</script>&\u2028\u2029"
        phone._computer_name = lambda: evil_name
        phone.invalidate_addrs()
        st = phone.action({"do": "on"})
        port = st["port"]
        c, body, _, _ = self._https(port, "GET", "/pair")
        self.assertEqual(c, 200)
        html = body.decode("utf-8")

        # 1) 电脑名写入 <script> 必须转义 < > & U+2028/2029，不能提前闭合 </script>
        self.assertEqual(html.lower().count("</script>"), 1)
        m = re.search(r"<script>(.*)</script>", html, re.S)
        self.assertIsNotNone(m)
        script = m.group(1)
        self.assertIn("\\u003c/script\\u003e", script)
        self.assertIn("\\u0026", script)
        self.assertIn("\\u2028", script)
        self.assertIn("\\u2029", script)
        self.assertNotIn("\u2028", script)
        self.assertNotIn("\u2029", script)

        # 2) CSS 不再用无效的 font:600 16px inherit
        self.assertNotIn("font:600 16px inherit", html)
        self.assertIn("font-family:inherit;font-size:16px;font-weight:600", html)

        # 3) 文案与交互状态（含点击中、网络失败恢复可点、码失效保持禁用、成功跳转）
        self.assertIn("正在连接…", script)
        self.assertIn("没连上电脑，再试一次", script)
        node = shutil.which("node")
        if node:
            harness = (
                "const assert = require('assert');\n"
                "function runCase(mode) {\n"
                "  const els = {\n"
                "    nm: { textContent: '' },\n"
                "    go: { style:{}, disabled: false, textContent: '连接', onclick: null },\n"
                "    msg: { style:{}, textContent: '' },\n"
                "  };\n"
                "  let replaced = null;\n"
                "  let duringFetch = null;\n"
                "  const document = { getElementById: (id) => els[id] };\n"
                "  const location = { hash: '#testcode', replace: (u) => { replaced = u; } };\n"
                "  const history = { replaceState: () => {} };\n"
                "  const fetch = async path => {\n"
                "    if(path==='/pair/wait')return {ok:true,json:async()=>({state:'ok'})};\n"
                "    duringFetch = { disabled: els.go.disabled, text: els.go.textContent };\n"
                "    if (mode === 'neterr') throw new TypeError('Failed to fetch');\n"
                "    if (mode === 'expired') return { ok: false, status: 400, json: async () => ({ error: '二维码过期了，在电脑上重新打开一个' }) };\n"
                "    return { ok: true, status: 200, json: async () => ({ ok: true }) };\n"
                "  };\n"
                "  const fn = new Function('document', 'location', 'history', 'fetch', process.env.PAIR_SCRIPT);\n"
                "  fn(document, location, history, fetch);\n"
                "  assert.strictEqual(els.nm.textContent, process.env.EVIL_NAME);\n"
                "  return els.go.onclick().then(() => ({ els, replaced, duringFetch }));\n"
                "}\n"
                "(async () => {\n"
                "  const c1 = await runCase('neterr');\n"
                "  assert.deepStrictEqual(c1.duringFetch, { disabled: true, text: '正在连接…' });\n"
                "  assert.strictEqual(c1.els.msg.textContent, '没连上电脑，再试一次');\n"
                "  assert.strictEqual(c1.els.go.disabled, false);\n"
                "  assert.strictEqual(c1.els.go.textContent, '连接');\n"
                "  const c2 = await runCase('expired');\n"
                "  assert.strictEqual(c2.els.msg.textContent, '二维码过期了，在电脑上重新打开一个');\n"
                "  assert.strictEqual(c2.els.go.disabled, true);\n"
                "  assert.strictEqual(c2.els.go.textContent, '连接');\n"
                "  const c3 = await runCase('ok');\n"
                "  assert.strictEqual(c3.replaced, '/');\n"
                "})().catch(e => { console.error(e); process.exit(1); });\n"
            )
            env = dict(os.environ, PAIR_SCRIPT=script, EVIL_NAME=evil_name)
            r = subprocess.run([node, "-e", harness], env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(r.returncode, 0, r.stderr)


class TestPrefs(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ccdesk_prefs_", dir=TMP_BASE))
        self.orig_file = prefs.FILE
        prefs.FILE = self.root / "prefs.json"

    def tearDown(self):
        prefs.FILE = self.orig_file
        shutil.rmtree(self.root, ignore_errors=True)

    def test_validation_atomic_write_and_corrupt_file(self):
        # 初始无文件
        self.assertEqual(prefs.snapshot(), {"v": 0, "set": {}})
        self.assertFalse(prefs.FILE.exists())

        # 白名单与合法格式全部通过
        res = prefs.update({
            "hideKinds": "codex,pi",
            "pinOrder": json.dumps(["sid-1", "sid-2"]),
            "pinColor": json.dumps({"/work/a": 0, "/work/b": 7}),
            "newDir": "~/work/alpha",
            "auto": "1",
            "full": "0",
            "skip": "1",
            "hidden": "0",
        })
        self.assertEqual(res["v"], 1)
        self.assertEqual(res["set"]["hideKinds"], "codex,pi")
        self.assertEqual(res["set"]["newDir"], "~/work/alpha")
        self.assertEqual(prefs.FILE.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(self.root.glob(".prefs.*")), [])

        # 空串默认值合法（hideKinds / newDir）
        res2 = prefs.update({"hideKinds": "", "newDir": ""})
        self.assertEqual(res2["v"], 2)
        self.assertEqual(res2["set"]["hideKinds"], "")
        self.assertEqual(res2["set"]["newDir"], "")

        # 写入相同内容不递增 v
        res3 = prefs.update({"hideKinds": "", "auto": "1"})
        self.assertEqual(res3["v"], 2)

        # null 清除已有键递增 v，清除不存在的键不递增 v
        res4 = prefs.update({"newDir": None})
        self.assertEqual(res4["v"], 3)
        self.assertNotIn("newDir", res4["set"])
        res5 = prefs.update({"newDir": None})
        self.assertEqual(res5["v"], 3)

        # 白名单外键拒绝（不同步的项绝不能写入）
        for bad_key in ("theme", "ping", "navw", "listw", "srcFold", "projFold", "lastKind", "draft.1", "unread"):
            with self.assertRaises(prefs.Problem, msg=f"bad_key={bad_key}"):
                prefs.update({bad_key: "1"})

        # 非字符串 / 超 64KB / 各类格式错误全部拒绝
        bad_cases = [
            {"auto": True},
            {"auto": 1},
            {"auto": "2"},
            {"auto": ""},
            {"full": "yes"},
            {"skip": "true"},
            {"hidden": "on"},
            {"hideKinds": "bad agent"},
            {"hideKinds": "claude,,codex"},
            {"hideKinds": ",claude"},
            {"hideKinds": "UPPER"},
            {"pinOrder": ""},
            {"pinOrder": "{bad"},
            {"pinOrder": "{}"},
            {"pinOrder": "[1,2]"},
            {"pinOrder": '["ok",""]'},
            {"pinColor": ""},
            {"pinColor": "[]"},
            {"pinColor": '{"a":-1}'},
            {"pinColor": '{"a":8}'},
            {"pinColor": '{"a":"red"}'},
            {"pinColor": '{"a":true}'},
            {"newDir": "relative/dir"},
            {"newDir": "/tmp/a\nb"},
            {"newDir": "/tmp/a\x00b"},
            {"newDir": "/" + "a" * (64 * 1024)},
        ]
        before = prefs.snapshot()
        for case in bad_cases:
            with self.assertRaises(prefs.Problem, msg=f"case={case!r}"):
                prefs.update(case)
        with self.assertRaises(prefs.Problem):
            prefs.update(["not", "a", "dict"])
        self.assertEqual(prefs.snapshot(), before)

        # 原子写失败时保留原文件并清理临时文件
        raw_before = prefs.FILE.read_text(encoding="utf-8")
        with mock.patch("prefs.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                prefs.update({"full": "1"})
        self.assertEqual(prefs.FILE.read_text(encoding="utf-8"), raw_before)
        self.assertEqual(list(self.root.glob(".prefs.*")), [])

        # 坏 prefs.json 当成空的不崩
        for broken in ("{not json", "[]", "null", "123"):
            prefs.FILE.write_text(broken, encoding="utf-8")
            self.assertEqual(prefs.snapshot(), {"v": 0, "set": {}})

        # 部分坏字段被过滤，合法字段保留
        prefs.FILE.write_text(json.dumps({
            "v": "bad",
            "set": {"auto": "1", "full": "bad", "theme": "dark", "skip": "0"},
        }), encoding="utf-8")
        self.assertEqual(prefs.snapshot(), {"v": 0, "set": {"auto": "1", "skip": "0"}})

    def test_seed_same_http_and_phone_seed_ignored(self):
        # seed=True 只写不存在的键，不覆盖已有的
        r1 = prefs.update({"hideKinds": "codex", "auto": "1"}, seed=True)
        self.assertEqual(r1, {"v": 1, "set": {"hideKinds": "codex", "auto": "1"}})
        r2 = prefs.update({"hideKinds": "pi", "auto": "0", "full": "1"}, seed=True)
        self.assertEqual(r2, {"v": 2, "set": {"hideKinds": "codex", "auto": "1", "full": "1"}})
        # 全部已存在时 seed 不递增 v
        r3 = prefs.update({"hideKinds": "", "auto": "0", "full": "0"}, seed=True)
        self.assertEqual(r3["v"], 2)

        # 重置 prefs.json 测 HTTP 接口（本机 + 手机）
        prefs.FILE.unlink()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = srv.server_address[1]
        old_hosts = set(server.HOSTS)
        server.HOSTS.add(f"127.0.0.1:{port}")
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()

        # 同时启一个隔离的手机 HTTPS 服务
        orig_phone_dir = phone.DIR
        orig_ifconfig = phone._ifconfig
        orig_default = phone._default_iface
        orig_local = phone._local_hostname
        orig_comp = phone._computer_name
        orig_env_port = os.environ.get("CS_PHONE_PORT")
        phone.stop()
        phone.DIR = self.root / "phone"
        phone.clear_pair_code()
        phone._clear_data_cache()
        phone._last_error = ""
        phone._online.clear()
        phone.invalidate_addrs()
        os.environ["CS_PHONE_PORT"] = "0"
        fake_ip = "192.168.50.20"
        phone._ifconfig = lambda: (
            f"en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
            f"\tinet {fake_ip} netmask 0xffffff00 broadcast 192.168.50.255\n"
            f"\tstatus: active\n"
        )
        phone._default_iface = lambda: "en0"
        phone._local_hostname = lambda: "prefs-mac.local"
        phone._computer_name = lambda: "测试 Mac"
        phone.configure(server.Handler, server.PORT)
        try:
            def local_req(method, path, body=None, token=server.TOKEN):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                hdrs = {"Host": f"127.0.0.1:{port}"}
                if token is not None:
                    hdrs["X-Token"] = token
                raw = json.dumps(body).encode("utf-8") if body is not None else None
                if raw is not None:
                    hdrs["Content-Length"] = str(len(raw))
                conn.request(method, path, body=raw, headers=hdrs)
                resp = conn.getresponse()
                txt = resp.read().decode("utf-8")
                conn.close()
                return resp.status, json.loads(txt)

            # 1) 本机无令牌 -> 403
            self.assertEqual(local_req("POST", "/api/prefs", {"set": {"auto": "1"}}, token=None)[0], 403)

            # 2) /api/list 带 prefs 且参与 same 判断
            c1, d1 = local_req("GET", "/api/list")
            self.assertEqual(c1, 200)
            self.assertEqual(d1["prefs"], {"v": 0, "set": {}})
            c2, d2 = local_req("GET", "/api/list?v=" + d1["v"])
            self.assertEqual(c2, 200)
            self.assertEqual(d2, {"same": True})

            # 3) 手机端：没配对进不来；配对后 seed 一律忽略；普通修改可读可写
            import ssl as _ssl
            st_ph = phone.action({"do": "on"})
            pport = st_ph["port"]
            phost = f"{fake_ip}:{pport}"

            def phone_req(method, path, body=None, headers=None):
                ctx = _ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = _ssl.CERT_NONE
                conn = http.client.HTTPSConnection("127.0.0.1", pport, context=ctx, timeout=5)
                hdrs = {"Host": phost}
                if headers:
                    hdrs.update(headers)
                raw = json.dumps(body).encode("utf-8") if body is not None else None
                if raw is not None:
                    hdrs["Content-Length"] = str(len(raw))
                conn.request(method, path, body=raw, headers=hdrs)
                resp = conn.getresponse()
                data = resp.read()
                cookies = resp.headers.get_all("Set-Cookie") or []
                conn.close()
                return resp.status, data, cookies

            # 未配对访问 /api/prefs -> 403
            s_unauth, _, _ = phone_req("POST", "/api/prefs", {"set": {"auto": "1"}})
            self.assertEqual(s_unauth, 403)

            # 配对拿 cookie 和设备令牌
            code = phone.action({"do": "code"})["code"]
            s_pair, req, cookies = phone_req("POST", "/pair", {"code": code}, headers={"Origin": f"https://{phost}", "User-Agent": "iPhone"})
            self.assertEqual(s_pair, 200)
            req = json.loads(req)
            phone.action(dict(do="allow", id=req["id"], level="full"))
            _, _, cookies = phone_req("POST", "/pair/wait", req, {"Origin": f"https://{phost}"})
            ck = cookies[0].split(";", 1)[0]
            s_idx, html_bytes, _ = phone_req("GET", "/", headers={"Cookie": ck})
            self.assertEqual(s_idx, 200)
            m = re.search(r'const TOKEN="([^"]+)"', html_bytes.decode("utf-8"))
            self.assertIsNotNone(m)
            ptok = m.group(1)

            # 配对但缺 X-Token -> 403
            s_notok, _, _ = phone_req("POST", "/api/prefs", {"set": {"auto": "1"}}, headers={"Cookie": ck})
            self.assertEqual(s_notok, 403)

            # 手机发 seed: true -> 一律忽略，不写盘、不改 v
            s_pseed, d_pseed, _ = phone_req("POST", "/api/prefs", {"set": {"hideKinds": "pi", "auto": "1"}, "seed": True}, headers={"Cookie": ck, "X-Token": ptok, "Origin": f"https://{phost}"})
            self.assertEqual(s_pseed, 200)
            self.assertEqual(json.loads(d_pseed.decode("utf-8")), {"v": 0, "set": {}})
            self.assertEqual(prefs.snapshot(), {"v": 0, "set": {}})

            # 电脑发 seed: true -> 写入成功，/api/list 的 same 立即失效并返回新 prefs
            c_dseed, d_dseed = local_req("POST", "/api/prefs", {"set": {"hideKinds": "codex", "auto": "0"}, "seed": True})
            self.assertEqual(c_dseed, 200)
            self.assertEqual(d_dseed, {"v": 1, "set": {"hideKinds": "codex", "auto": "0"}})

            c3, d3 = local_req("GET", "/api/list?v=" + d1["v"])
            self.assertEqual(c3, 200)
            self.assertNotIn("same", d3)
            self.assertEqual(d3["prefs"], {"v": 1, "set": {"hideKinds": "codex", "auto": "0"}})

            # 再次用新 v 请求 -> same: True
            c4, d4 = local_req("GET", "/api/list?v=" + d3["v"])
            self.assertEqual(c4, 200)
            self.assertEqual(d4, {"same": True})

            # 手机发普通修改（seed: false）-> 写入成功并被电脑读到
            s_pset, d_pset, _ = phone_req("POST", "/api/prefs", {"set": {"hideKinds": "pi"}, "seed": False}, headers={"Cookie": ck, "X-Token": ptok, "Origin": f"https://{phost}"})
            self.assertEqual(s_pset, 200)
            self.assertEqual(json.loads(d_pset.decode("utf-8")), {"v": 2, "set": {"hideKinds": "pi", "auto": "0"}})

            c5, d5 = local_req("GET", "/api/list?v=" + d3["v"])
            self.assertEqual(c5, 200)
            self.assertNotIn("same", d5)
            self.assertEqual(d5["prefs"], {"v": 2, "set": {"hideKinds": "pi", "auto": "0"}})

            # 非法值 -> 400
            c_bad, d_bad = local_req("POST", "/api/prefs", {"set": {"theme": "dark"}})
            self.assertEqual(c_bad, 400)
            self.assertIn("error", d_bad)
        finally:
            phone.stop()
            phone.clear_pair_code()
            phone.DIR = orig_phone_dir
            phone._clear_data_cache()
            phone._ifconfig = orig_ifconfig
            phone._default_iface = orig_default
            phone._local_hostname = orig_local
            phone._computer_name = orig_comp
            phone.invalidate_addrs()
            if orig_env_port is None:
                os.environ.pop("CS_PHONE_PORT", None)
            else:
                os.environ["CS_PHONE_PORT"] = orig_env_port
            srv.shutdown()
            srv.server_close()
            server.HOSTS.clear()
            server.HOSTS.update(old_hosts)


class TestUnread(unittest.TestCase):
    """未读角标后台 unread.py、巡检线程、过滤、清除与 /api/seen（含手机端）测试。"""

    def setUp(self):
        import unread
        self.unread = unread
        self.tmp = Path(tempfile.mkdtemp(prefix="ccdesk-unread-"))
        self.proj = self.tmp / "projects"
        self.proj.mkdir()
        self.workdir = self.tmp / "work"
        self.workdir.mkdir()
        self.orig = (
            server.PROJECTS, server.RUNNING, server.CACHE, server.MARKS, server.TRASH, server.WEBOPEN,
            server.running, agy.running, codex.running, pi.running, server.dsh.running,
            unread.FILE, nap.FILE, side.FILE, branch.FILE, tasks.FILE,
        )
        server.PROJECTS = self.proj
        server.RUNNING = self.tmp / "sessions"
        server.RUNNING.mkdir()
        server.CACHE = self.tmp / "cache.json"
        server.MARKS = self.tmp / "marks.json"
        server.TRASH = self.tmp / "trash"
        server.WEBOPEN = self.tmp / "webopen.json"
        unread.FILE = self.tmp / "unread.json"
        nap.FILE = self.tmp / "nap.json"
        side.FILE = self.tmp / "sides.json"
        branch.FILE = self.tmp / "branches.json"
        tasks.FILE = self.tmp / "tasks.json"
        server.cache.clear()
        server.agy_cache.clear()
        server.pi_cache.clear()
        server.dsh_cache.clear()
        server._live["at"] = 0
        server._live["value"] = None
        server._live["ok"] = None
        server._list_last.clear()
        server.running = lambda strict=False: {}
        agy.running = lambda strict=False: {}
        codex.running = lambda strict=False: {}
        pi.running = lambda strict=False: {}
        server.dsh.running = lambda strict=False: {}
        unread.reset()

    def tearDown(self):
        unread = self.unread
        (
            server.PROJECTS, server.RUNNING, server.CACHE, server.MARKS, server.TRASH, server.WEBOPEN,
            server.running, agy.running, codex.running, pi.running, server.dsh.running,
            unread.FILE, nap.FILE, side.FILE, branch.FILE, tasks.FILE,
        ) = self.orig
        server.cache.clear()
        server.agy_cache.clear()
        server.pi_cache.clear()
        server.dsh_cache.clear()
        server._live["at"] = 0
        server._live["value"] = None
        server._live["ok"] = None
        server._list_last.clear()
        unread.reset()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_chat(self, sid, user_msgs=("你好",), auto=False, extra_lines=()):
        enc = re.sub(r"[^a-zA-Z0-9]", "-", str(self.workdir))
        d = self.proj / enc
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{sid}.jsonl"
        lines = []
        ep = "sdk-cli" if auto else "cli"
        for i, m in enumerate(user_msgs):
            lines.append(json.dumps({
                "type": "user", "uuid": f"u{i}", "cwd": str(self.workdir),
                "entrypoint": ep, "timestamp": f"2026-12-27T10:0{i}:00Z",
                "message": {"role": "user", "content": m},
            }))
            lines.append(json.dumps({
                "type": "assistant", "uuid": f"a{i}", "cwd": str(self.workdir),
                "entrypoint": ep, "timestamp": f"2026-12-27T10:0{i}:30Z",
                "message": {"role": "assistant", "content": [{"type": "text", "text": f"回复 {i}"}]},
            }))
        for ex in extra_lines:
            lines.append(json.dumps(ex))
        p.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return p

    def test_storage_permissions_corrupt_prune_and_restart(self):
        import stat, uuid
        unread = self.unread
        s1 = str(uuid.uuid4())
        s2 = str(uuid.uuid4())
        # 1) 坏文件当空的
        unread.FILE.write_text("{broken json!!!", encoding="utf-8")
        self.assertEqual(unread.counts(), {})
        unread.FILE.write_text('["not-a-dict"]', encoding="utf-8")
        self.assertEqual(unread.counts(), {})

        # 2) 写入 0600、只存 {n, at, turns}、重启后数字还在
        now = 1_800_000_000.0
        unread.observe({s1: {"status": "busy", "web": True, "source": "web"}}, now=now)
        unread.observe({s1: {"status": "idle", "web": True, "source": "web", "turns": 2}}, now=now + 1)
        st = os.stat(unread.FILE)
        self.assertEqual(stat.S_IMODE(st.st_mode), 0o600)
        raw = json.loads(unread.FILE.read_text(encoding="utf-8"))
        self.assertEqual(set(raw[s1].keys()), {"n", "at", "turns"})
        self.assertEqual(raw[s1]["n"], 1)
        self.assertEqual(raw[s1]["turns"], 2)

        # 模拟重启（清内存态）后数字还在
        unread.reset()
        self.assertEqual(unread.counts(now=now + 5), {s1: 1})

        # 3) 过期 30 天与超过 500 条裁剪
        bulk = {}
        for i in range(510):
            sid = str(uuid.uuid4())
            bulk[sid] = {"n": 1, "at": now - 1000 + i, "turns": 1}
        old_sid = str(uuid.uuid4())
        bulk[old_sid] = {"n": 3, "at": now - 31 * 86400, "turns": 1}
        unread._write(bulk)
        unread.reset()
        got = unread.counts(now=now)
        self.assertNotIn(old_sid, got)
        self.assertEqual(len(got), 500)
        # 最新的应保留
        newest_ids = sorted(bulk.keys(), key=lambda k: bulk[k]["at"], reverse=True)[:500]
        self.assertEqual(set(got.keys()), set(newest_ids))

    def test_state_transitions_opening_glitch_and_ps_failure(self):
        import uuid
        unread = self.unread
        s1, s2, s3, s4, s5 = [str(uuid.uuid4()) for _ in range(5)]
        now = 1_800_000_000.0

        # 首次看到只当基线，不算完成
        changed = unread.observe({
            s1: {"status": "busy", "web": True, "source": "web"},
            s2: {"status": "idle", "web": False, "source": "claude"},
            s3: {"status": "busy", "web": True, "source": "web", "opening": True},
        }, now=now)
        self.assertFalse(changed)
        self.assertEqual(unread.counts(now=now), {})

        # t.opening -> idle 不算完成；busy -> waiting 不算完成
        unread.observe({
            s1: {"status": "waiting", "web": True, "source": "web"},
            s3: {"status": "idle", "web": True, "source": "web", "opening": False},
        }, now=now + 1)
        self.assertEqual(unread.counts(now=now + 1), {})

        # waiting -> busy -> idle 只算一次
        unread.observe({s1: {"status": "busy", "web": True, "source": "web"}}, now=now + 2)
        unread.observe({s1: {"status": "idle", "web": True, "source": "web", "turns": 1}}, now=now + 3)
        self.assertEqual(unread.counts(now=now + 3), {s1: 1})

        # busy -> shell 算完成，被后台任务叫醒 busy -> idle 再加 1
        unread.observe({s4: {"status": "busy", "web": True, "source": "web"}}, now=now + 4)
        unread.observe({s4: {"status": "shell", "web": True, "source": "web", "turns": 1}}, now=now + 5)
        self.assertEqual(unread.counts(now=now + 5)[s4], 1)
        unread.observe({s4: {"status": "busy", "web": True, "source": "web", "turns": 1}}, now=now + 6)
        unread.observe({s4: {"status": "idle", "web": True, "source": "web", "turns": 1}}, now=now + 7)
        self.assertEqual(unread.counts(now=now + 7)[s4], 2)

        # 状态偶尔抖动（一次读不到进程）不误加
        unread.observe({s5: {"status": "busy", "web": False, "source": "claude"}}, now=now + 8)
        unread.observe({}, ok_sources={"web", "claude"}, now=now + 9)  # 抖动 miss=1
        self.assertNotIn(s5, unread.counts(now=now + 9))
        unread.observe({s5: {"status": "busy", "web": False, "source": "claude"}}, now=now + 10)  # 恢复
        self.assertNotIn(s5, unread.counts(now=now + 10))

        # ps 失败/超时（ok_sources 不含 claude）连续多次返回空，不能把 busy 当完成、也不能把已有未读清掉
        unread.observe({
            s5: {"status": "busy", "web": False, "source": "claude"},
            s2: {"status": "idle", "web": False, "source": "claude"},
        }, ok_sources={"web", "claude"}, now=now + 11)
        # 先让 s2 有 1 条未读
        unread.observe({s2: {"status": "busy", "web": False, "source": "claude"}}, ok_sources={"web", "claude"}, now=now + 12)
        unread.observe({
            s5: {"status": "busy", "web": False, "source": "claude"},
            s2: {"status": "idle", "web": False, "source": "claude", "turns": 1},
        }, ok_sources={"web", "claude"}, now=now + 13)
        self.assertEqual(unread.counts(now=now + 13).get(s2), 1)
        for i in range(5):
            unread.observe({}, ok_sources={"web"}, now=now + 14 + i)
        self.assertNotIn(s5, unread.counts(now=now + 20))
        self.assertEqual(unread.counts(now=now + 20).get(s2), 1)

        # 真消失（ok_sources 含 claude，连续两次看不到）：busy 消失算完成且不立即被清；idle 终端正常退出被清
        unread.observe({}, ok_sources={"web", "claude"}, now=now + 21)  # miss=1
        self.assertNotIn(s5, unread.counts(now=now + 21))
        self.assertEqual(unread.counts(now=now + 21).get(s2), 1)
        unread.observe({}, ok_sources={"web", "claude"}, now=now + 22)  # miss=2
        self.assertEqual(unread.counts(now=now + 22).get(s5), 1)
        self.assertNotIn(s2, unread.counts(now=now + 22))
        unread.observe({}, ok_sources={"web", "claude"}, now=now + 23)  # 再轮一次，s5 保持 1
        self.assertEqual(unread.counts(now=now + 23).get(s5), 1)

    def test_ps_timeout_via_live_all_does_not_mark_done(self):
        import uuid
        unread = self.unread
        sid = str(uuid.uuid4())
        self._make_chat(sid, ("测试",))
        # 先看到它在终端 busy
        server.running = lambda strict=False: {sid: {"pid": 99991, "tty": "ttys001", "since": 1000, "status": "busy", "name": "", "job": None}}
        server._live["at"] = 0
        server.unread_once()
        # 模拟 ps 超时（strict=True 时抛 RuntimeError）
        def failing_running(strict=False):
            if strict:
                raise RuntimeError("ps timeout")
            return {}
        server.running = failing_running
        for _ in range(4):
            server._live["at"] = 0
            server.unread_once()
        self.assertEqual(unread.counts(), {})

    def test_idle_watch_is_light_and_skipped_sources_not_done(self):
        """没开网页时：只查 Claude，别的工具隔一段时间才查；没查的不能当成结束了，之后真做完要能记上。"""
        import uuid
        cx, cl = str(uuid.uuid4()), str(uuid.uuid4())
        calls, st = [], {"cx": "busy", "cl": "busy"}
        codex.running = lambda strict=False: calls.append(1) or {cx: {"pid": 1, "tty": "ttys001", "status": st["cx"], "name": ""}}
        server.running = lambda strict=False: {cl: {"pid": 2, "tty": "ttys002", "since": 1, "status": st["cl"], "name": "", "job": None}}
        server._live["at"] = 0
        server.unread_once()
        self.assertEqual(len(calls), 1)
        for _ in range(5):
            server.unread_once()
        self.assertEqual((len(calls), self.unread.counts()), (1, {}))
        st["cl"] = "idle"
        server.unread_once()
        self.assertEqual((len(calls), self.unread.counts()), (1, {cl: 1}))
        st["cx"] = "idle"
        server._live["at"] = server.time.time() - server.UNREAD_FULL_SEC - 1
        server.unread_once()
        self.assertEqual((len(calls), self.unread.counts()), (2, {cl: 1, cx: 1}))

    def test_strict_failure_still_lists_what_is_visible(self):
        def half(strict=False):
            if strict:
                raise RuntimeError("看不全")
            return {"a": {"status": "idle"}}
        self.assertEqual(server._probe_run(half), ({"a": {"status": "idle"}}, False))

    def test_turns_user_reply_task_notification_and_say_clear(self):
        import uuid
        unread = self.unread
        sid = str(uuid.uuid4())
        now = 1_800_000_000.0
        # 1) human_text 排除 <task-notification>，turns 不增加，连续完成累加
        p = self._make_chat(sid, ("第一句",), extra_lines=(
            {"type": "user", "uuid": "tn1", "cwd": str(self.workdir), "origin": {"kind": "task-notification"},
             "timestamp": "2026-12-27T10:05:00Z", "message": {"role": "user", "content": "<task-notification><status>completed</status></task-notification>"}},
        ))
        with server.lock:
            server.scan()
        self.assertEqual(server.cache[str(p)]["turns"], 1)

        unread.observe({sid: {"status": "busy", "web": True, "source": "web"}}, now=now)
        unread.observe({sid: {"status": "idle", "web": True, "source": "web", "turns": 1}}, now=now + 1)
        self.assertEqual(unread.counts(now=now + 1), {sid: 1})
        unread.observe({sid: {"status": "busy", "web": True, "source": "web", "turns": 1}}, now=now + 2)
        unread.observe({sid: {"status": "idle", "web": True, "source": "web", "turns": 1}}, now=now + 3)
        self.assertEqual(unread.counts(now=now + 3), {sid: 2})

        # 2) 用户在终端回了话：busy 且 turns 变多 -> 立即清零；随后完成 -> n=1
        unread.observe({sid: {"status": "busy", "web": False, "source": "claude", "turns": 2}}, now=now + 4)
        self.assertEqual(unread.counts(now=now + 4), {})
        unread.observe({sid: {"status": "idle", "web": False, "source": "claude", "turns": 2}}, now=now + 5)
        self.assertEqual(unread.counts(now=now + 5), {sid: 1})
        # 若未在 busy 时清掉，完成时 turns 变多也会重设为 1
        unread.observe({sid: {"status": "busy", "web": True, "source": "web", "turns": 2}}, now=now + 6)
        unread.observe({sid: {"status": "idle", "web": True, "source": "web", "turns": 3}}, now=now + 7)
        self.assertEqual(unread.counts(now=now + 7), {sid: 1})

        # 3) say() 发送成功后清掉未读
        fake_term = types.SimpleNamespace(
            sid=sid, kind="claude", opening=False, alive=True,
            info=lambda: {"status": "idle"}, say=lambda text, images: None,
        )
        with mock.patch.object(server.term, "of", return_value=fake_term):
            server.say(sid, "继续做", True)
        self.assertEqual(unread.counts(now=now + 8), {})

    def test_watcher_skips_after_listing_no_scan_when_idle_and_concurrency(self):
        import uuid
        unread = self.unread
        sid = str(uuid.uuid4())
        self._make_chat(sid, ("并发测试",))

        # 1) 空转巡检不调 scan()
        with mock.patch.object(server, "scan", side_effect=AssertionError("idle watch must not call scan")):
            server._live["at"] = 0
            server.unread_once()
            server._live["at"] = 0
            server.unread_once()

        # 2) listing 刚看过，unread_once 跳过
        server.listing("")
        with mock.patch.object(server, "live_all", side_effect=AssertionError("should skip right after listing")):
            self.assertFalse(server.unread_once())

        # 3) 并发：listing 与巡检线程同时看到同一次 busy -> idle 只记 1 次
        unread.reset()
        now = 1_800_000_000.0
        unread.observe({sid: {"status": "busy", "web": True, "source": "web"}}, now=now)
        barrier = threading.Barrier(2)
        errs = []

        def worker(from_listing):
            try:
                barrier.wait(timeout=5)
                unread.observe({sid: {"status": "idle", "web": True, "source": "web", "turns": 1}}, now=now + 1, from_listing=from_listing)
            except BaseException as e:
                errs.append(e)

        t1 = threading.Thread(target=worker, args=(True,))
        t2 = threading.Thread(target=worker, args=(False,))
        t1.start(); t2.start(); t1.join(); t2.join()
        self.assertEqual(errs, [])
        self.assertEqual(unread.counts(now=now + 2), {sid: 1})

    def test_listing_filters_delete_restore_nap_and_same(self):
        import uuid
        unread = self.unread
        s_ok = str(uuid.uuid4())
        s_auto = str(uuid.uuid4())
        s_auto_marked = str(uuid.uuid4())
        s_side = str(uuid.uuid4())
        s_by = str(uuid.uuid4())
        s_missing = str(uuid.uuid4())
        self._make_chat(s_ok, ("正常对话",))
        self._make_chat(s_auto, ("脚本对话",), auto=True)
        self._make_chat(s_auto_marked, ("改名脚本对话",), auto=True)
        self._make_chat(s_side, ("侧聊",))
        self._make_chat(s_by, ("派出子对话",))

        server.save_name(s_auto_marked, "已改名脚本")
        side.FILE.write_text(json.dumps({s_side: {"parent": s_ok, "title": "侧聊", "at": "2026-12-27T10:00:00Z"}}), encoding="utf-8")

        now = time.time()
        unread._write({
            s_ok: {"n": 2, "at": now, "turns": 1},
            s_auto: {"n": 1, "at": now, "turns": 1},
            s_auto_marked: {"n": 3, "at": now, "turns": 1},
            s_side: {"n": 1, "at": now, "turns": 1},
            s_by: {"n": 1, "at": now, "turns": 1},
            s_missing: {"n": 4, "at": now, "turns": 1},
        })
        unread.reset()

        with mock.patch.object(tasks, "list_info", return_value=({s_by: s_ok}, {})):
            d1, v1 = server.shared_listing("", False, None, "")
            self.assertEqual(d1["unread"], {s_ok: 2, s_auto_marked: 3})
            # 再次查询哈希一致（不含时间戳）
            server._list_last.clear()
            d2, v2 = server.shared_listing("", False, None, "")
            self.assertEqual(v1, v2)
            self.assertEqual(d2["unread"], {s_ok: 2, s_auto_marked: 3})

        # 网页开的对话休眠/退出后未读保留
        fake_web = types.SimpleNamespace(sid=s_ok, kind="claude", opening=False, alive=True, cwd=str(self.workdir), info=lambda: {"status": "idle"})
        with mock.patch.object(server.term, "alive", return_value=[fake_web]):
            server.listing("")
        nap.mark(s_ok)
        with mock.patch.object(server.term, "alive", return_value=[]):
            server.listing("")
            d_nap = server.listing("")
        self.assertEqual(d_nap["unread"].get(s_ok), 2)

        # 删除对话清掉未读，撤销恢复后不残留
        server.delete(s_ok)
        self.assertNotIn(s_ok, unread.counts())
        d_del = server.listing("")
        self.assertNotIn(s_ok, d_del["unread"])
        server.bring_back(s_ok)
        d_res = server.listing("")
        self.assertNotIn(s_ok, d_res["unread"])

    def test_api_seen_and_phone_handler(self):
        import ssl, uuid
        unread = self.unread
        s1, s2 = str(uuid.uuid4()), str(uuid.uuid4())
        self._make_chat(s1, ("对话一",))
        self._make_chat(s2, ("对话二",))
        now = time.time()
        unread._write({s1: {"n": 2, "at": now, "turns": 1}, s2: {"n": 5, "at": now, "turns": 1}})
        unread.reset()

        httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        orig_hosts = server.HOSTS
        server.HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()

        def req(method, path, body=None, token=server.TOKEN, origin=None):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            hdrs = {"Host": f"127.0.0.1:{port}"}
            if token is not None:
                hdrs["X-Token"] = token
            if origin is not None:
                hdrs["Origin"] = origin
            raw = None if body is None else json.dumps(body).encode("utf-8")
            if raw is not None:
                hdrs["Content-Type"] = "application/json"
            conn.request(method, path, body=raw, headers=hdrs)
            r = conn.getresponse()
            data = json.loads(r.read().decode("utf-8"))
            conn.close()
            return r.status, data

        try:
            # 鉴权与格式校验
            self.assertEqual(req("POST", "/api/seen", {"ids": [s1]}, token=None)[0], 403)
            self.assertEqual(req("POST", "/api/seen", {"ids": [s1]}, token="bad")[0], 403)
            self.assertEqual(req("POST", "/api/seen", {"ids": [s1]}, origin="http://evil.example")[0], 403)
            self.assertEqual(req("POST", "/api/seen", {"ids": "not-list"})[0], 400)
            self.assertEqual(req("POST", "/api/seen", {"ids": ["bad-uuid"]})[0], 400)
            self.assertEqual(req("POST", "/api/seen", {"ids": [s1 + ".agent-12345678"]})[0], 400)
            self.assertEqual(req("POST", "/api/seen", {"ids": [s1] * 501})[0], 400)

            # 列表返回 unread 且参与 same 判断
            st, d1 = req("GET", "/api/list")
            self.assertEqual(st, 200)
            self.assertEqual(d1["unread"], {s1: 2, s2: 5})
            st, d_same = req("GET", f"/api/list?v={d1['v']}")
            self.assertEqual(st, 200)
            self.assertEqual(d_same, {"same": True})

            # POST /api/seen 清掉 s1，列表立刻反映且 v 变化
            st, res = req("POST", "/api/seen", {"ids": [s1]})
            self.assertEqual(st, 200)
            self.assertIn("message", res)
            st, d2 = req("GET", f"/api/list?v={d1['v']}")
            self.assertEqual(st, 200)
            self.assertNotIn("same", d2)
            self.assertEqual(d2["unread"], {s2: 5})

            # 手机端 PhoneHandler：没配对 403，配对后可用 /api/seen 清掉 s2
            orig_p = (
                phone.DIR, phone._ifconfig, phone._default_iface, phone._local_hostname, phone._computer_name,
                os.environ.get("CS_PHONE_PORT"),
            )
            fake_ip = "192.168.55.10"
            phone.stop()
            phone.DIR = self.tmp / "phone"
            phone.clear_pair_code()
            phone._clear_data_cache()
            phone._last_error = ""
            phone._online.clear()
            os.environ["CS_PHONE_PORT"] = "0"
            phone._ifconfig = lambda: (
                f"en0: flags=8863<UP,BROADCAST,SMART,RUNNING,SIMPLEX,MULTICAST> mtu 1500\n"
                f"\tinet {fake_ip} netmask 0xffffff00 broadcast 192.168.55.255\n"
                f"\tstatus: active\n"
            )
            phone._default_iface = lambda: "en0"
            phone._local_hostname = lambda: "test-mac.local"
            phone._computer_name = lambda: "测试的 Mac"
            phone.invalidate_addrs()
            phone.configure(server.Handler, port)
            try:
                pst = phone.action({"do": "on"})
                self.assertTrue(pst["on"])
                pport = pst["port"]
                host = f"{fake_ip}:{pport}"
                ctx = ssl._create_unverified_context()

                def preq(method, path, body=None, headers=None):
                    conn = http.client.HTTPSConnection("127.0.0.1", pport, context=ctx, timeout=5)
                    h = {"Host": host}
                    if headers:
                        h.update(headers)
                    raw = None if body is None else json.dumps(body).encode("utf-8")
                    if raw is not None:
                        h["Content-Type"] = "application/json"
                    conn.request(method, path, body=raw, headers=h)
                    r = conn.getresponse()
                    b = r.read()
                    cookies = r.headers.get_all("Set-Cookie") or []
                    conn.close()
                    return r.status, b, cookies

                # 没配对进不来
                c, _, _ = preq("POST", "/api/seen", {"ids": [s2]})
                self.assertEqual(c, 403)
                # 配对成功
                code = phone.action({"do": "code"})["code"]
                c, req, cookies = preq("POST", "/pair", {"code": code}, headers={"Origin": f"https://{host}", "User-Agent": "iPhone"})
                self.assertEqual(c, 200)
                req = json.loads(req)
                phone.action(dict(do="allow", id=req["id"], level="full"))
                _, _, cookies = preq("POST", "/pair/wait", req, {"Origin": f"https://{host}"})
                cookie = cookies[0].split(";", 1)[0]
                c, html_b, _ = preq("GET", "/", headers={"Cookie": cookie})
                self.assertEqual(c, 200)
                m = re.search(r'TOKEN="([^"]+)"', html_b.decode("utf-8"))
                self.assertIsNotNone(m)
                ptok = m[1]
                # 配对后可清未读
                c, b, _ = preq("POST", "/api/seen", {"ids": [s2]}, headers={"Cookie": cookie, "X-Token": ptok, "Origin": f"https://{host}"})
                self.assertEqual(c, 200, b)
                self.assertEqual(unread.counts(), {})
            finally:
                phone.stop()
                phone.clear_pair_code()
                phone.DIR, phone._ifconfig, phone._default_iface, phone._local_hostname, phone._computer_name, orig_port_env = orig_p
                phone._clear_data_cache()
                phone.invalidate_addrs()
                if orig_port_env is None:
                    os.environ.pop("CS_PHONE_PORT", None)
                else:
                    os.environ["CS_PHONE_PORT"] = orig_port_env
        finally:
            httpd.shutdown()
            httpd.server_close()
            server.HOSTS = orig_hosts


class TestRelay(unittest.TestCase):
    _https = TestPhoneLan._https
    _pair_device = TestPhoneLan._pair_device
    _approve_web = TestPhoneLan._approve_web

    def setUp(self):
        TestPhoneLan.setUp(self)
        self.addCleanup(TestPhoneLan.tearDown, self)
        self.port = phone.action({"do": "on"})["port"]
        self.host = "127.0.0.1:47833"
        self.addr = f"{self.fake_ip}:{self.port}"

    def test_real_relay(self):
        go = os.environ.get("CCD_GO") or shutil.which("go")
        if not go or not Path(go).is_file():
            self.skipTest("无 Go 工具链，跳过真实 relay，保留 Python 转发协议测试")
        import relay_e2e
        relay_e2e.exercise(go)

    def _csr(self, curve="prime256v1", extra=()):
        key = appgate._run("ecparam", "-name", curve, "-genkey", "-noout")
        csr = appgate._run("req", "-new", "-key", "/dev/stdin", "-subj", "/CN=Impostor",
                           *extra, data=key).decode()
        return key, csr

    def _pair(self, code, csr, name="App"):
        return self._https(self.port, "POST", "/pair/app", body=dict(code=code, name=name, csr=csr))[:2]

    def _wait(self, req):
        c, raw, _, cookies = self._https(self.port, "POST", "/pair/app/wait", body=req)
        self.assertEqual(c, 200, raw)
        self.assertFalse(cookies)
        return json.loads(raw)

    def _context(self, key, cert):
        (self.root / "client.key").write_bytes(key)
        (self.root / "client.crt").write_text(cert)
        ctx = ssl._create_unverified_context()
        ctx.load_cert_chain(self.root / "client.crt", self.root / "client.key")
        return ctx

    def _app(self, level="full"):
        key, csr = self._csr(extra=("-addext", "basicConstraints=critical,CA:TRUE",
                                    "-addext", "subjectAltName=DNS:evil.com"))
        st = phone.action({"do": "code"})
        code = st["code"]
        c, raw = self._pair(code, csr, "M\x00\u202e<script>" + "x" * 60)
        self.assertEqual(c, 200, raw)
        req = json.loads(raw)
        self.assertEqual(len(remote._decode(req["wait"], 32)), 32)
        self.assertEqual(self._pair(code, csr)[0], 400)
        self.assertEqual(self._wait(dict(req, wait="wrong"))["state"], "expired")
        self.assertEqual(self._wait(req)["state"], "waiting")
        p = phone.status()["pending"][0]
        self.assertEqual(len(p["name"]), 40)
        self.assertNotRegex(p["name"], "[\x00\u202e]")
        qrinfo = json.loads(base64.urlsafe_b64decode(st["link"].split("#")[1].split(".")[1] + "==="))
        self.assertEqual(p["sas"], appgate.sas(code, qrinfo["k"], appgate.csr_pin(csr)))
        phone.action(dict(do="allow", id=req["id"], level=level))
        result = self._wait(req)
        self.assertEqual(self._wait(req), {"state": "expired"})
        self.assertEqual(result["state"], "ok")
        text = appgate._run("x509", "-text", "-noout", data=result["cert"].encode())
        for val in (b"CA:FALSE", b"CCDesk Device", b"TLS Web Client Authentication"):
            self.assertIn(val, text)
        for val in (b"CA:TRUE", b"Impostor", b"evil.com", b"TLS Web Server Authentication"):
            self.assertNotIn(val, text)
        self.app_port = result["app"]
        ctx = self._context(key, result["cert"])
        did = result["cookie"].split("=")[1].split(".")[0]
        return dict(ctx=ctx, id=did, cookie=result["cookie"], token=phone.device_token(did),
                    key=key, csr=csr, relay=result["relay"])

    def _request(self, dev, path="/api/list", body=None, host=None, headers=None):
        c = http.client.HTTPSConnection("127.0.0.1", self.app_port, context=dev["ctx"], timeout=3)
        h = {"Host": host or self.host, "Cookie": dev["cookie"], "X-Token": dev["token"]}
        if body is not None:
            h["Origin"] = "https://" + h["Host"]
        for k, v in (headers or {}).items():
            if v is None:
                h.pop(k, None)
            else:
                h[k] = v
        try:
            c.request("GET" if body is None else "POST", path, body=None if body is None else json.dumps(body), headers=h)
            resp = c.getresponse()
            self.access, self.far = resp.getheader("X-Access"), resp.getheader("X-Remote")
            return resp.status, resp.read()
        finally:
            c.close()

    def _outside(self):
        # 模拟转发端登记的来源，仍走真实的双向证书连接。
        self.enterContext(mock.patch.object(phone, "_notify"))
        return mock.patch.object(phone._gate, "sources", mock.Mock(get=lambda port: "192.0.2.8"))

    def _proof(self, dev, body=None):
        status, raw = self._request(dev, "/api/app/verify", body, headers={"X-Token": None, "Origin": None})
        return status, json.loads(raw)

    def _signed(self, dev, enroll=False, key=None, nonce=None):
        if nonce is None:
            status, info = self._proof(dev)
            self.assertEqual(status, 200)
            self.assertEqual(info["id"], dev["id"])
            nonce = info["nonce"]
            self.assertEqual(len(remote._decode(nonce, 32)), 32)
        purpose = "enroll" if enroll else "verify"
        msg = f"ccdesk-{purpose}|{dev['id']}|{nonce}".encode()
        key = key or self.sign_key
        with tempfile.NamedTemporaryFile() as f:
            f.write(key)
            f.flush()
            sig = appgate._run("dgst", "-sha256", "-sign", f.name, data=msg)
        body = dict(nonce=nonce, sig=remote.encode(sig))
        if enroll:
            body["enroll"] = remote.encode(appgate._run("pkey", "-pubout", "-outform", "DER", data=key))
        return body

    def _enroll(self, dev):
        self.sign_key = self._csr()[0]
        body = self._signed(dev, True)
        self.assertEqual(self._proof(dev, body)[0], 200)
        phone._clear_data_cache()
        self.assertIn(body["enroll"], phone._data_file().read_text())
        st = phone.status()
        self.assertNotIn(body["enroll"], json.dumps(st))
        d = next(x for x in st["devices"] if x["id"] == dev["id"])
        self.assertIs(d["enrolled"], True)
        self.assertIs(d["verified"], False)

    def test_verify_routes(self):
        dev = self._app()
        src = (REPO / "server.py").read_text()
        paths = set(re.findall(r'"(/api/[a-z-]+)"', src[src.index("def do_GET(self):"):]))
        paths.update(("/api/future", "/file/test/x", "/lib-thumb/1", "/ping", "/pair/app"))
        for access in ("enroll", "verify"):
            if access == "verify":
                self._enroll(dev)
            self.assertEqual(self._request(dev, "/api/seen", {"ids": []})[0], 200)
            with self._outside():
                for path in sorted(paths | phone.VIEW):
                    for body in ({}, None):
                        if body is None and path in phone.VIEW:
                            continue
                        status, _ = self._request(dev, path, body)
                        self.assertEqual((status, self.access), (403, access), (path, body))
                self.assertEqual(self._request(dev)[0], 200)
                self.assertEqual(self._request(dev, "/api/app/relay")[0], 200)
                self.assertEqual(self._proof(dev, self._signed(dev, True, self._csr()[0]))[0], 403)
        with self._outside():
            status, data = self._proof(dev, self._signed(dev))
            self.assertEqual(status, 200)
            self.assertTrue(data["ok"])
            self.assertAlmostEqual(data["until"], time.time()+3600, delta=2)
            self.assertTrue(self._proof(dev)[1]["ok"])
            self.assertEqual(self._request(dev, "/api/seen", {"ids": []})[0], 200)
            self.assertEqual(self._request(dev, "/api/phone", {})[0], 400)
            self.assertEqual(self._request(dev, headers={"X-Token": None})[0], 403)
            self.assertIsNone(self.access)

    def test_page_preview_files_by_cert(self):
        """App 里沙箱网页取图片带不上 Cookie：认手机证书，别的检查一样不少。"""
        site = self.root / "site"
        site.mkdir()
        (site / "demo.html").write_text("<html><body>hi<img src=二.png></body></html>", encoding="utf-8")
        (site / "二.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(range(100)))
        url = look.web_page(str(site / "demo.html"))
        img = url.rsplit("/", 1)[0] + "/" + quote("二.png")
        plain = look.ticket(str(site / "二.png"), "image/png")
        a, b = self._app(), self._app()
        bare = {"Cookie": None, "X-Token": None}

        def get(dev, path=img, **more):
            return self._request(dev, path, headers={**bare, **more})
        for path in (url, img, plain):
            self.assertEqual(get(a, path)[0], 200, path)
        self.assertEqual(get(a, Range="bytes=8-11"), (206, bytes(range(4))))
        # 只放行取文件：没有 Cookie 时别的都不给，带错 Cookie、猜取件号、外站来的也不行。
        for path in ("/", "/api/list", "/api/file?path=/etc/hosts", "/vendor/xterm.js", "/api/app/relay"):
            self.assertEqual(get(a, path)[0], 403, path)
        self.assertNotEqual(get(a, "/file/" + "A" * 24 + "/x.png")[0], 200)
        for more in ({"Cookie": b["cookie"]}, {"Cookie": "x=1"}, {"Origin": "null"}, {"Origin": "https://evil.com"}):
            self.assertEqual(get(a, **more)[0], 403, more)
        self.assertEqual(get(a, img.rsplit("/", 1)[0] + "/%2e%2e/phone/key.pem")[0], 404)
        # 只读设备、外网没验指纹：和带 Cookie 时一样拦住。
        phone.action(dict(do="level", id=a["id"], level="view"))
        self.assertEqual((get(a)[0], self.access), (403, "view"))
        phone.action(dict(do="level", id=a["id"], level="full"))
        with self._outside():
            self.assertEqual((get(a)[0], self.access), (403, "enroll"))
        self._enroll(a)
        with self._outside():
            self.assertEqual((get(a)[0], self.access), (403, "verify"))
            self.assertEqual(self._proof(a, self._signed(a))[0], 200)
            self.assertEqual(get(a)[0], 200)
            self.assertEqual(get(b)[0], 403)
        # 太久没用、已移除的手机，证书还在也不认。
        with mock.patch.object(phone, "EXPIRE", -1):
            self.assertEqual(get(b)[0], 403)
        phone.action(dict(do="drop", id=a["id"]))
        self.assertEqual(get(a)[0], 403)
        self.assertEqual(get(b)[0], 200)

    def test_verify_nonce_and_signature(self):
        a, b = self._app(), self._app()
        self._enroll(a)
        self._enroll(b)
        self.assertEqual(self._proof(b, self._signed(b, True, self._csr("secp384r1")[0]))[0], 403)
        self.assertEqual(self._proof(b, {"sig": "x"*2048})[0], 400)
        self.assertEqual(self._request(b, "/api/app/verify", headers={"Cookie": a["cookie"]})[0], 403)
        self.assertEqual(self._request(b, "/api/app/verify", {}, headers={"Origin": "https://elsewhere"})[0], 403)
        with self._outside():
            old = self._signed(b)
            self._proof(b)
            self.assertEqual(self._proof(b, old)[0], 403)
            self._proof(b)
            wrong = self._signed(b, nonce=self._proof(a)[1]["nonce"])
            self.assertEqual(self._proof(b, wrong)[0], 403)
            expired = self._signed(b)
            phone._proofs[b["id"]].expires -= 60
            self.assertEqual(self._proof(b, expired)[0], 403)
            self.assertEqual(self._proof(b, self._signed(b, key=b["key"]))[0], 403)
            signed = self._signed(b)
            with mock.patch.object(appgate, "_run", return_value=b"Verification Failure\n"):
                self.assertEqual(self._proof(b, signed)[0], 403)
            self.assertFalse(self._proof(b)[1]["ok"])
            signed = self._signed(b)
            self.assertEqual(self._proof(b, signed)[0], 200)
            self.assertEqual(self._proof(b, signed)[0], 403)

    def test_verify_limits_and_revocation(self):
        dev, other = self._app(), self._app()
        self._enroll(dev)
        did = dev["id"]
        with self._outside():
            for i in range(10):
                bad = self._signed(dev, key=dev["key"]) if i%2 else dict(nonce="bad")
                self.assertEqual(self._proof(dev, bad)[0], 403)
            self.assertEqual(self._proof(dev, self._signed(dev))[0], 429)
            self.assertEqual(self._proof(other, {})[0], 403)
            state = phone._proofs[did]
            state.attempts = {k:t-61 for k,t in state.attempts.items()}
            self.assertEqual(self._proof(dev, self._signed(dev))[0], 200)
            def write(status, header=None):
                self.assertEqual(self._request(dev, "/api/seen", {"ids": []})[0], status)
                self.assertEqual(self.access, header)
            state.until -= 1790
            idle = state.until
            self.assertEqual(self._request(dev)[0], 200)
            self.assertEqual(state.until, idle)
            write(200)
            self.assertGreater(state.until, idle+1780)
            state.until -= 3600
            write(403, "verify")
            self.assertEqual(self._proof(dev, self._signed(dev))[0], 200)
            state.limit -= 24*3600-10
            write(200)
            self.assertEqual(state.until, state.limit)
            state.until = state.limit = time.monotonic()-1
            write(403, "verify")
            self.assertEqual(self._proof(dev, self._signed(dev))[0], 200)
            pending = self._signed(dev)
            phone.action(dict(do="level", id=did, level="view"))
            write(403, "view")
            phone.action(dict(do="level", id=did, level="full"))
            write(403, "verify")
            self.assertEqual(self._proof(dev, pending)[0], 403)
            self.assertEqual(self._proof(dev, self._signed(dev))[0], 200)
            phone.action(dict(do="drop", id=did))
            self.assertNotIn(did, phone._proofs)
            self.assertEqual(self._request(dev)[0], 403)

    def test_verify_race(self):
        dev = self._app()
        self._enroll(dev)
        body = self._signed(dev)
        def change(*args):
            self.assertFalse(phone._state_lock._is_owned())
            for level in ("view", "full"):
                phone.action(dict(do="level", id=dev["id"], level=level))
        with mock.patch.object(appgate, "verify", side_effect=change):
            self.assertEqual(phone._verify(dev["id"], "外网", body)[0], 403)
        self.assertFalse(self._proof(dev)[1]["ok"])

    def test_verify_rekey_and_restart(self):
        dev = self._app()
        self._enroll(dev)
        old = self.sign_key
        self.assertEqual(self._proof(dev, self._signed(dev))[0], 200)
        self._enroll(dev)
        self.assertEqual(self._proof(dev, self._signed(dev, key=old))[0], 403)
        self.assertEqual(self._proof(dev, self._signed(dev))[0], 200)
        phone.stop()
        phone._clear_data_cache()
        phone.auto_start(server.Handler, 0)
        self.app_port = phone._gate.server_address[1]
        self.assertEqual(self._request(dev, "/")[0], 200)
        self.assertEqual(self.far, "0")
        with self._outside():
            self.assertEqual(self._request(dev, "/")[0], 200)
            self.assertEqual(self.far, "1")
            self.assertEqual(self._request(dev, "/api/seen", {"ids":[]})[0], 403)
            self.assertEqual(self.access, "verify")
            self.assertEqual(self._proof(dev, self._signed(dev))[0], 200)

    def test_remote_notice(self):
        name = '-" & do shell script "echo x" & "'
        ip = "192.0.2.8"
        with mock.patch.object(phone.subprocess, "run") as run:
            phone._notify(name, ip)
            args = run.call_args.args[0]
            self.assertEqual(args, ["/usr/bin/osascript", "-", name+" 从外网连上了", "来源 IP："+ip])
            self.assertNotIn(name, run.call_args.kwargs["input"])
            self.assertNotIn(ip, run.call_args.kwargs["input"])
        dev = self._app()
        sent = threading.Event()
        with mock.patch.object(phone._gate, "sources", mock.Mock(get=lambda port: ip)), \
                mock.patch.object(phone.sys, "platform", "darwin"), \
                mock.patch.object(phone, "_notify", side_effect=lambda *a: sent.set()) as notify:
            self.assertEqual(self._request(dev, headers={"Cookie": ""})[0], 403)
            notify.assert_not_called()
            self.assertEqual(self._request(dev)[0], 200)
            self.assertTrue(sent.wait(1))
            phone._leave()
            phone._clear_data_cache()
            self._request(dev)
            data = phone._read()
            data["devices"][0]["notified"] -= 601
            phone._write(data)
            phone.action(dict(do="relay", notify=False))
            phone._leave()
            self._request(dev)
            notify.assert_called_once()
            self.assertFalse(phone.status()["relay"]["notify"])
            phone.action(dict(do="relay", notify=True))
            phone._leave()
            sent.clear()
            self._request(dev)
            self.assertTrue(sent.wait(1))
            self.assertEqual(notify.call_count, 2)

    def test_remote_auto_close(self):
        line, _ = self._fake()
        phone.action(dict(do="relay", line=json.dumps(line), on=True))
        dev = self._app()
        def age(days):
            phone._leave()
            data = phone._read()
            data["last_remote"] -= days*86400
            phone._write(data)
            phone._clear_data_cache()
        age(6)
        with self._outside():
            self.assertEqual(self._request(dev)[0], 200)
        age(2)
        self.assertTrue(phone.status()["relay"]["on"])
        age(5)
        phone.stop()
        phone.auto_start(server.Handler, 0)
        self.app_port = phone._gate.server_address[1]
        st = phone.status()
        self.assertFalse(st["relay"]["on"])
        self.assertEqual(st["relay"]["closed_days"], 7)
        self.assertEqual(st["devices"][0]["id"], dev["id"])
        self.assertEqual(remote.read(phone.DIR)["tok"], line["t"])
        self.assertIsNone(remote._client)
        self.assertEqual(self._request(dev)[0], 200)
        r = phone.action(dict(do="relay", on=True))["relay"]
        self.assertTrue(r["on"])
        self.assertFalse(r["closed_days"])
        self.assertAlmostEqual(phone._read()["last_remote"], time.time(), delta=2)
        phone.action(dict(do="relay", days=30))
        age(29)
        self._request(dev)
        self.assertTrue(phone.status()["relay"]["on"])
        age(1)
        phone._expire()
        self.assertEqual(phone.status()["relay"]["closed_days"], 30)
        phone.action(dict(do="relay", days=0, on=True))
        age(100)
        phone._expire()
        self.assertTrue(phone.status()["relay"]["on"])
        with self.assertRaises(phone.Problem):
            phone.action(dict(do="relay", days=True))

    def test_cert_auth_and_origin(self):
        self.assertIsNone(phone._gate)
        a, b = self._app(), self._app()
        self.assertEqual(self._request(a)[0], 200)
        for host in ("127.0.0.1.evil.com:47833", "localhost:47833", "127.0.0.1:0", "127.0.0.1:65536", self.addr):
            self.assertEqual(self._request(a, host=host)[0], 403)
        for h in ({"Cookie": b["cookie"]}, {"Cookie": ""}, {"X-Token": "wrong"}, {"X-Token": None}):
            self.assertEqual(self._request(a, headers=h)[0], 403)
        for origin in (None, "https://evil.com", "http://" + self.host, "https://127.0.0.1:9000"):
            self.assertEqual(self._request(a, "/api/prefs", {"set": {}}, headers={"Origin": origin})[0], 403)
        self.assertEqual(self._https(self.port, "GET", "/api/list",
                                     {"Cookie": a["cookie"], "X-Token": a["token"]})[0], 403)
        wrong = self.root / "unrelated"
        wrong.mkdir()
        appgate.identity(wrong)
        other = appgate.issue(wrong, a["csr"])
        signed = appgate._run("req", "-new", "-x509", "-key", "/dev/stdin",
                              "-subj", "/CN=untrusted", data=a["key"]).decode()
        # 用同一份可信 CA 签一个已过期证书。
        run = appgate._run
        def old(*args, **kwargs):
            return run(*args, "-startdate", "200101000000Z", "-enddate", "200102000000Z", **kwargs)
        with mock.patch.object(appgate, "_run", old):
            expired = appgate.issue(phone.DIR, a["csr"])
        for ctx in (ssl._create_unverified_context(), self._context(a["key"], signed),
                    self._context(a["key"], other), self._context(a["key"], expired)):
            with self.assertRaises((ssl.SSLError, ConnectionError, http.client.RemoteDisconnected)):
                self._request(dict(a, ctx=ctx))
        phone.action(dict(do="drop", id=a["id"]))
        self.assertEqual(self._request(a)[0], 403)
        self.assertEqual(self._request(b)[0], 200)
        phone.action(dict(do="drop", id=b["id"]))
        self.assertIsNone(phone._gate)

    def test_app_static_cache(self):
        a, b = self._app(), self._app()
        c = http.client.HTTPSConnection("127.0.0.1", self.app_port, context=a["ctx"], timeout=4)
        self.addCleanup(c.close)
        c.connect()
        sock = c.sock

        def get(path, tag=""):
            c.request("GET", path, headers={"Host": self.host, "Cookie": a["cookie"],
                      "If-None-Match": tag, "Accept-Encoding": "gzip"})
            r = c.getresponse()
            raw = r.read()
            self.assertIs(c.sock, sock)
            self.assertEqual(r.getheader("Cache-Control"), "private, no-cache")
            return r, raw

        tags = {}
        for path in ("/", *server.VENDOR):
            r, raw = get(path)
            self.assertEqual(r.status, 200)
            tag = tags[path] = r.getheader("ETag")
            body = gzip.decompress(raw) if r.getheader("Content-Encoding") else raw
            self.assertIn(hashlib.sha256(body).hexdigest(), tag)
            r, raw = get(path, '"other", ' + tag)
            self.assertEqual((r.status, raw, r.getheader("ETag")), (304, b"", tag))
            self.assertIsNone(r.getheader("Content-Encoding"))
            self.assertEqual(self._request(a, path, headers={"Cookie": "", "If-None-Match": tag})[0], 403)
        self.assertEqual(self._request(b, "/", headers={"If-None-Match": tags["/"]})[0], 200)
        with mock.patch.object(phone, "_TOKEN_KEY", os.urandom(32)):
            self.assertEqual(get("/", tags["/"])[0].status, 200)
        phone.action(dict(do="drop", id=a["id"]))
        for path, tag in tags.items():
            self.assertEqual(self._request(a, path, headers={"If-None-Match": tag})[0], 403)

    def test_phone_list_pages_and_delta(self):
        a = self._app()
        def fetch(query):
            code, raw = self._request(a, "/api/list?d=1&" + query)
            self.assertEqual(code, 200)
            return json.loads(raw)

        rows = [dict(id=str(i), title="标题", project="项目", cwd="~/p", intro="开头"*200,
                     reply="回答"*500+"深处", prompt="提问"*400, running=False, pin=int(i == 63),
                     size=i, start=str(i), ctx=[i, 100]) for i in range(70)]
        source = dict(rows=rows, trash=[rows[-1]], unread={"68": 3}, lost=["66"], phone={"pending": ["秘密"]})
        with mock.patch.object(server, "listing", return_value=source):
            head = fetch("first=1")
            self.assertEqual((len(head["rows"]), len(head["tail"])), (60, 10))
            self.assertNotIn("pending", head["phone"])
            for r in head["rows"] + head["trash"]:
                self.assertLessEqual(len(r["reply"]), 36)
                self.assertNotIn("intro", r)
                self.assertNotIn("prompt", r)
            self.assertNotIn("reply", head["tail"][0])
            for i in (3, 6, 8):
                self.assertTrue(head["tail"][i]["reply"])
            self.assertEqual(sum(r["size"] for r in head["rows"]+head["tail"]), sum(range(70)))
            v = head["v"]
            full = fetch("v=unknown")
            self.assertEqual(fetch("v="+v), {"same": True})
            self.assertEqual(fetch("detail=5")["detail"]["5"]["reply"], rows[5]["reply"])
            self.assertEqual(len(fetch("ref="+quote("深处"))["rows"]), 70)
            self.assertTrue(rows[0]["intro"])
            self.assertIn("pending", source["phone"])
            rows[62] = dict(rows[62], reply="新的")
            rows.pop(2)
            more = fetch("more="+v)["more"]
            self.assertEqual(head["rows"]+[dict(r, **m) for r, m in zip(head["tail"], more)], full["rows"])
            delta = fetch("v="+v)
            self.assertEqual((delta["delta"], delta["drop"]), (v, ["2"]))
            self.assertEqual(delta["put"], [[61, fetch("v=unknown")["rows"][61]]])
            self.assertIsNone(fetch("more=unknown")["more"])

    def test_phone_poll_and_large_block(self):
        a = self._app()
        with mock.patch.object(usage, "current", return_value={"tools": [{"busy": False}]}):
            def poll(stamp):
                code, raw = self._request(a, "/api/usage", headers={"X-Poll": stamp})
                self.assertEqual(code, 200)
                return json.loads(raw)
            self.assertEqual(poll(poll("-")["stamp"]), {"same": True})
        b = dict(k="text", text=secrets.token_hex(80000), i=0, rev=1)
        data = dict(epoch="a", rev=1, blocks=[b], live=dict(on=True, age=1, quiet=1))
        d = server.phone_chat(dict(data), {})
        self.assertEqual(d["before"], 1)
        self.assertTrue(d["preview"].endswith(b["text"][-100:]))
        self.assertLess(len(gzip.compress(json.dumps(d).encode())), 50*1024)
        self.assertEqual(server.phone_chat(dict(data), dict(epoch="a", before="1"))["blocks"], [b])
        data["live"]["age"] = 2
        same = server.phone_chat(dict(data, blocks=[]), dict(epoch="a", since="1", stamp=d["stamp"]))
        self.assertEqual(same, dict(same=True, age=2, quiet=1))

    def test_phone_chat_pages(self):
        a = self._app()
        def fetch(query):
            code, raw = self._request(a, "/api/chat?id=test&" + query, headers={"Accept-Encoding": "gzip"})
            self.assertEqual(code, 200)
            self.assertLess(len(raw), 50*1024)
            return json.loads(gzip.decompress(raw) if raw.startswith(b"\x1f\x8b") else raw)

        c = server.Chat("")
        for _ in range(150):
            c.add(k="text", text=secrets.token_hex(900))
        with mock.patch.object(server, "get_chat", return_value=c), mock.patch.object(server, "path_of", return_value="test"), \
                mock.patch.object(server, "ask_card", return_value=None):
            d = fetch("epoch=&since=0")
            self.assertGreater(d["before"], 0)
            self.assertEqual(d["blocks"], c.blocks[d["before"]:])
            poll = f'epoch={c.epoch}&since={d["rev"]}&stamp={d["stamp"]}'
            self.assertEqual(fetch(poll), {"same": True})
            c.add(k="text", text="新回复")
            self.assertEqual(fetch(poll)["blocks"], [c.blocks[-1]])
            out = d["blocks"]
            while d["before"]:
                d = fetch(f'epoch={c.epoch}&before={d["before"]}')
                self.assertTrue(d["blocks"])
                out = d["blocks"] + out
            self.assertEqual(out, c.blocks[:-1])
            self.assertEqual(fetch("epoch=expired&before=1")["blocks"][-1], c.blocks[-1])

    def test_app_reuse(self):
        a, b = self._app(), self._app()
        def ask(c, path="/api/list", body=None, **h):
            head = {"Host": self.host, "Cookie": a["cookie"], "X-Token": a["token"], "Origin": "https://" + self.host}
            c.request("GET" if body is None else "POST", path, body, dict(head, **h))
            r = c.getresponse()
            return r.status, r.getheader("Connection"), r.read()
        def conn():
            c = http.client.HTTPSConnection("127.0.0.1", self.app_port, context=a["ctx"], timeout=3)
            c.connect()
            self.addCleanup(c.close)
            return c
        c = conn()
        sock = c.sock
        for path in ("/", "/api/list", "/api/agents", "/api/app/relay"):
            self.assertEqual(ask(c, path)[:2], (200, "keep-alive"), path)
        self.assertEqual(ask(c, "/api/seen", '{"ids": []}')[1], "keep-alive")
        self.assertIs(c.sock, sock)
        plain = ask(c, "/")[2]
        c.request("GET", "/", headers={"Host": self.host, "Cookie": a["cookie"], "Accept-Encoding": "gzip"})
        r = c.getresponse()
        self.assertEqual((r.getheader("Content-Encoding"), r.getheader("Content-Type")), ("gzip", "text/html; charset=utf-8"))
        self.assertEqual(gzip.decompress(r.read()), plain)
        self.assertEqual(ask(c, "/api/app/relay", **{"Accept-Encoding": "gzip"})[2], b'{"relay": null}')
        # 每个请求都重新验身份，不沿用上一个的。
        for bad in ({"Cookie": b["cookie"]}, {"Cookie": ""}, {"X-Token": "x"}, {"Host": "evil.com"},
                    {"Origin": "https://evil.com"}):
            c = conn()
            self.assertEqual(ask(c)[:2], (200, "keep-alive"))
            self.assertEqual(ask(c, **bad)[:2], (403, "close"), bad)
        # 正文没被读走的请求，后面夹带的内容不能当成下一个请求。
        inner = f"GET /api/list HTTP/1.1\r\nHost: {self.host}\r\nCookie: {a['cookie']}\r\nX-Token: {a['token']}\r\n\r\n"
        for method, path in (("POST", "/api/quit"), ("GET", "/api/list")):
            c = conn()
            c.sock.sendall((f"{method} {path} HTTP/1.1\r\nHost: {self.host}\r\nOrigin: https://{self.host}\r\n"
                            f"Cookie: {a['cookie']}\r\nX-Token: {a['token']}\r\nContent-Length: {len(inner)}\r\n\r\n{inner}").encode())
            self.assertEqual(len(re.findall(rb"(?m)^HTTP/", c.sock.makefile("rb").read())), 1, path)
        # 降权和取消对留着的连接立刻有效。
        c = conn()
        self.assertEqual(ask(c)[0], 200)
        phone.action(dict(do="level", id=a["id"], level="view"))
        c = conn()
        self.assertEqual(ask(c)[0], 200)
        self.assertEqual(ask(c, "/api/seen", '{"ids": []}')[:2], (403, "close"))
        c = conn()
        self.assertEqual(ask(c)[0], 200)
        phone.action(dict(do="drop", id=a["id"]))
        self._closed(c.sock)
        # 来回这么多次，只记开始和结束。
        log = [e["event"] for e in phone.recent()]
        self.assertLessEqual(log.count("连上"), 3)
        self.assertEqual(log.count("连上"), log.count("断开"))

    def test_relay_token_reissue(self):
        dev = self._app()
        ask = lambda path: json.loads(self._request(dev, path, headers={"X-Token": None})[1])["relay"]
        self.assertIsNone(dev["relay"])
        self.assertIsNone(ask("/api/app/relay?need=1"))
        line, accept = self._fake()
        phone.action(dict(do="relay", line=json.dumps(line), on=True))
        self.assertNotIn("t", ask("/api/app/relay"))
        first, second = ask("/api/app/relay?need=1")["t"], ask("/api/app/relay?need=1")["t"]
        self.assertNotEqual(first, second)
        saved = (phone.DIR / "phone.json").read_text()
        self.assertIn(remote.encode(hashlib.sha256(remote._decode(second, 32)).digest()), saved)
        self.assertNotIn(remote.encode(hashlib.sha256(remote._decode(first, 32)).digest()), saved)
        self.assertNotIn(second, saved)

    def test_app_handshake_limits_and_self_approval(self):
        a = self._app()
        req = json.loads(self._pair(phone.new_pair_code(), a["csr"])[1])
        self.assertEqual(self._request(a, "/api/phone", dict(do="allow", id=req["id"], level="full"))[0], 400)
        self.assertEqual(self._wait(req), {"state": "waiting"})
        with mock.patch.object(phone, "UNAUTH_TOTAL_TIMEOUT", 1.5):
            half = []
            for _ in range(22):
                s = self.enterContext(socket.create_connection(("127.0.0.1", self.app_port), timeout=4))
                s.sendall(b"\x16\x03\x01\x00\x50")
                half.append(s)
            self.assertEqual(self._request(a)[0], 200)
            for s in half:
                self._closed(s)
        self.assertEqual(self._request(a)[0], 200)
        self.assertEqual(phone._gate.ssl_ctx.num_tickets, 0)
        self.assertEqual(phone._gate.ssl_ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertEqual(phone._gate.ssl_ctx.minimum_version, ssl.TLSVersion.TLSv1_3)
        self.assertEqual(phone._gate.ssl_ctx.cert_store_stats()["x509_ca"], 1)

    def test_fixed_sas(self):
        self.assertEqual(appgate.sas("test-code", "q6V_NhJfg0AQkjEzANR3OJTC8UCNTKyJormhL5ZoHVg",
                                      "tD-cIV340sXPnPj4vDIMeGmWK0BADNS-qYgrdBdtg0k"), "630527")

    def test_request_framing_and_boundaries(self):
        a = self._app()
        _, cookie, token, _ = self._pair_device(self.port)
        h = {"Cookie": cookie, "X-Token": token, "Origin": "https://" + self.addr}
        for port, ctx, host in ((self.port, ssl._create_unverified_context(), self.addr),
                                (self.app_port, a["ctx"], self.host)):
            for framing in ("Content-Length: 2", "Transfer-Encoding: chunked", "Content-Length: 0"):
                with socket.create_connection(("127.0.0.1", port), timeout=3) as raw, ctx.wrap_socket(raw) as s:
                    s.sendall((f"POST /api/phone HTTP/1.1\r\nHost: {host}\r\nContent-Length: 2\r\n"
                               f"{framing}\r\n\r\n{{}}GET / HTTP/1.0\r\n\r\n").encode())
                    reply = s.makefile("rb").read()
                    self.assertIn(b" 400 ", reply)
                    self.assertEqual(len(re.findall(rb"(?m)^HTTP/", reply)), 1)
        for path, actions in (("/api/phone", ["allow", "relay", "log", "panic", "level", "deny"]),
                              ("/api/agents", ["edit", "remove", "add"]), ("/api/quit", ["quit"])):
            for action in actions:
                body = dict(do=action, id=a["id"], level="full", on=True)
                self.assertEqual(self._request(a, path, body)[0], 400)
                self.assertEqual(self._https(self.port, "POST", path, h, body)[0], 400)
        self.assertEqual(self._request(a, "/api/agents")[0], 200)
        self.assertEqual(self._request(a, "/api/phone")[0], 400)
        for name in ("ca.key", "phone.json", "app.key", "relay.json", "access.jsonl"):
            self.assertEqual(self._request(a, "/api/file?path=" + quote(str(phone.DIR / name)))[0], 403)
        code = phone.action({"do": "code"})["code"]
        with mock.patch.object(phone, "_lan_source", phone._is_private_v4):
            self.assertEqual(self._pair(code, a["csr"])[0], 403)
            self.assertEqual(self._https(self.port, "POST", "/pair", h, dict(code=code))[0], 403)
            self.assertEqual(self._https(self.port, "POST", "/pair/app/wait", body={})[0], 403)
        self.assertEqual(self._request(a, "/pair/app", dict(code=code, csr=a["csr"]))[0], 403)
        self.assertEqual(self._request(a, "/pair", dict(code=code))[0], 403)
        self.assertEqual(phone.status()["code"], code)

    def test_view_all_routes(self):
        dev = self._app("view")
        src = (REPO / "server.py").read_text()
        paths = set(re.findall(r'"(/api/[a-z-]+)"', src[src.index("def do_GET(self):"):]))
        paths.update(("/api/app/relay", "/api/future", "/file/test/x", "/lib-thumb/1", "/ping"))
        allowed = {"/api/" + k for k in "list chat term tasks search agents doc doc-image image studio version changelog app/relay".split()}
        for path in sorted(paths):
            self.assertEqual(self._request(dev, path, {})[0], 403, path)
            status, _ = self._request(dev, path)
            if path in allowed:
                self.assertIn(status, (200, 400), path)
            else:
                self.assertEqual(status, 403, path)
        phone.action(dict(do="level", id=dev["id"], level="full"))
        self.assertEqual(self._request(dev, "/api/agents", {"do": "edit"})[0], 400)
        did, cookie, token, _ = self._pair_device(self.port)
        phone.action(dict(do="level", id=did, level="view"))
        h = {"Cookie": cookie, "X-Token": token, "Origin": "https://" + self.addr}
        self.assertEqual(self._https(self.port, "POST", "/api/seen", h, {"ids": []})[0], 403)

    def test_pair_validation_pending_expiry(self):
        key, csr = self._csr()
        raw = bytearray(base64.b64decode("".join(csr.splitlines()[1:-1])))
        raw[-1] ^= 1
        bad = csr.splitlines()[0] + "\n" + base64.b64encode(raw).decode() + "\n" + csr.splitlines()[-1]
        for invalid in (bad, self._csr("secp384r1")[1], csr + " " * 2050, "bogus", None):
            code = phone.new_pair_code()
            self.assertEqual(self._pair(code, invalid)[0], 400)
            self.assertEqual(self._pair(code, csr)[0], 400)
        reqs = [json.loads(self._pair(phone.new_pair_code(), csr)[1]) for _ in range(3)]
        self.assertEqual(self._pair(phone.new_pair_code(), csr)[0], 400)
        phone.action(dict(do="deny", id=reqs[0]["id"]))
        self.assertEqual(self._wait(reqs[0])["state"], "denied")
        phone._pending[reqs[1]["id"]]["expires"] -= 121
        self.assertEqual(self._wait(reqs[1])["state"], "expired")
        with self.assertRaises(phone.Problem):
            phone.action(dict(do="allow", id=reqs[1]["id"], level="full"))
        self.assertFalse(phone.status()["devices"])

    def test_invalid_device_record_and_log_failure(self):
        dev = self._app()
        record = phone._read()["devices"][0]
        for bad in (dict(record, cert=10**63), dict(record, level="admin"),
                    dict(record, cert=None), dict(record, cert="")):
            phone._write(dict(on=True, devices=[bad]))
            self.assertEqual(self._request(dev)[0], 403)
            headers = {"Cookie": dev["cookie"], "X-Token": dev["token"]}
            self.assertEqual(self._https(self.port, "GET", "/api/list", headers)[0], 403)
        phone._write(dict(on=True, devices=[record]))
        # 记录文件不可写时，鉴权和撤销仍可用。
        path = phone.DIR / "access.jsonl"
        path.rename(phone.DIR / "saved.log")
        path.mkdir()
        self.assertEqual(self._request(dev)[0], 200)
        self.assertEqual(self._request(dev, headers={"Cookie": ""})[0], 403)
        phone.action(dict(do="drop", id=dev["id"]))
        self.assertIsNone(phone._gate)

    def test_old_device_and_panic(self):
        secret = secrets.token_urlsafe(32)
        old = dict(id="old", name="old phone", hash=hashlib.sha256(secret.encode()).hexdigest(),
                   added=time.time(), seen=time.time())
        (phone.DIR / "phone.json").write_text(json.dumps(dict(on=True, devices=[old])))
        h = {"Cookie": phone.COOKIE_NAME + "=old." + secret, "X-Token": phone.device_token("old")}
        self.assertEqual(self._https(self.port, "GET", "/api/list", h)[0], 200)
        dev = self._app()
        self.assertEqual(self._request(dev, headers=h)[0], 403)
        old["seen"] -= 61 * 86400
        phone._write(dict(on=True, devices=[old, phone._read()["devices"][-1]]))
        self.assertEqual(self._https(self.port, "GET", "/api/list", h)[0], 403)
        phone._expire()
        self.assertEqual(len(phone.status()["devices"]), 1)
        for i in range(2010):
            phone.record("被拒", "", "127.0.0.1")
        self.assertLessEqual(len((phone.DIR / "access.jsonl").read_bytes().splitlines()), 2000)
        st = phone.action(dict(do="panic"))
        self.assertFalse(st["on"] or st["devices"] or st["relay"]["on"])
        self.assertIsNone(phone._gate)
        self.assertIsNone(remote._client)

    def _fake(self):
        listener = self.enterContext(socket.socket())
        listener.settimeout(5)
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_3
        ctx.load_cert_chain(phone._cert_file(), phone._key_file())
        pin = remote.encode(hashlib.sha256(ssl.PEM_cert_to_DER_cert(phone._cert_file().read_text())).digest())
        line = dict(r="127.0.0.1:%d" % listener.getsockname()[1], rk=pin,
                    m=secrets.token_urlsafe(16), t=secrets.token_urlsafe(32))

        def accept():
            raw = listener.accept()[0]
            raw.settimeout(4)
            return self.enterContext(ctx.wrap_socket(raw, server_side=True))
        return line, accept

    def _readline(self, s):
        return remote._line(s, time.monotonic() + 3)

    def _closed(self, s):
        s.settimeout(3)
        try:
            self.assertEqual(s.recv(1), b"")
        except (ConnectionError, ssl.SSLEOFError):
            pass

    def test_fake_relay_and_malicious_control(self):
        line, accept = self._fake()
        phone.action(dict(do="relay", line=json.dumps(line), on=True, notify=False))
        self.assertIsNone(remote._client)
        a = self._app()
        def control():
            s = accept()
            self.assertEqual(self._readline(s), dict(role="host", room=line["m"], tok=line["t"]))
            s.sendall(b'{"ok":true}\n')
            return s, self._readline(s)["allow"]

        s, hashes = control()
        self.assertEqual(hashes, [remote.encode(hashlib.sha256(remote._decode(a["relay"]["t"], 32)).digest())])
        b = self._app()
        self.assertEqual(len(self._readline(s)["allow"]), 2)
        phone.action(dict(do="drop", id=b["id"]))
        self.assertEqual(self._readline(s)["allow"], hashes)
        cfg = phone.DIR / "relay.json"
        for f in phone.DIR.iterdir():
            self.assertEqual(f.stat().st_mode & 0o777, 0o600, f.name)
        public = json.dumps([phone.action(dict(do="code")), phone.action(dict(do="log"))])
        for k in (line["t"], a["relay"]["t"], a["cookie"], "PRIVATE KEY"):
            self.assertNotIn(k, public)
        cfg.chmod(0o644)
        self.assertFalse(remote.read(phone.DIR))
        cfg.chmod(0o600)
        # 把两个 data 端接在一起。两边都是 TLS 服务端，不能完成握手。
        peers = []
        self.enterContext(mock.patch.object(phone, "HANDSHAKE_TIMEOUT", 1.5))
        for _ in range(2):
            cid = secrets.token_urlsafe(16)
            remote._send(s, dict(open=cid, ip="192.0.2.9"))
            peer = accept()
            self.assertEqual(self._readline(peer), dict(role="data", room=line["m"], tok=line["t"], cid=cid))
            peer.sendall(b'{"ok":true}\n')
            peers.append(peer)
        received = []
        def reverse(src, dst):
            try:
                while chunk := src.recv(1024):
                    received.append(len(chunk))
                    dst.sendall(chunk)
            except (ConnectionError, ssl.SSLError):
                pass
        # 双向转接并确认没有一边给出应用数据。
        for peer in peers:
            peer.settimeout(12)
        threads = [threading.Thread(target=reverse, args=(peers[i], peers[1-i]), daemon=True) for i in range(2)]
        for th in threads:
            th.start()
        for th in threads:
            th.join(12)
            self.assertFalse(th.is_alive())
        self.assertFalse(received)
        for peer in peers:
            self._closed(peer)
        cid = secrets.token_urlsafe(16)
        remote._send(s, dict(open=cid, ip="192.0.2.9"))
        peer = accept()
        self.assertEqual(self._readline(peer)["cid"], cid)
        peer.sendall(b'{"ok":true}\n')
        peer.sendall(b"GET /pair HTTP/1.0\r\nHost: " + self.addr.encode() + b"\r\n\r\n")
        self._closed(peer)
        # 另开连接验证带证书的真实隧道也不能配对。
        cid = secrets.token_urlsafe(16)
        remote._send(s, dict(open=cid, ip="192.0.2.10"))
        peer = accept()
        self.assertEqual(self._readline(peer)["cid"], cid)
        peer.sendall(b'{"ok":true}\n')
        with socket.socket() as proxy:
            proxy.bind(("127.0.0.1", 0))
            proxy.listen()
            def pump():
                with proxy.accept()[0] as raw:
                    try:
                        remote._bridge(peer, raw)
                    except OSError:
                        pass
            th = threading.Thread(target=pump, daemon=True)
            th.start()
            port, self.app_port = self.app_port, proxy.getsockname()[1]
            code = phone.new_pair_code()
            self.assertEqual(self._request(a, "/pair/app", dict(code=code, csr=a["csr"]))[0], 403)
            self.assertEqual(phone.status()["code"], code)
            self.app_port = port
            th.join(3)
        for bad in (b'{"open":"x","ip":"bad"}\n', b"x"*8192,
                    b'{"ping":1}\n'*100, b'{"open":"AAAAAAAAAAAAAAAAAAAAAA","ip":"127.0.0.1","port":80}\n'):
            s.sendall(bad)
            self._closed(s)
            phone.action(dict(do="relay", on=False))
            phone.action(dict(do="relay", on=True))
            s, _ = control()
        phone.action(dict(do="relay", line=json.dumps(dict(line, rk=secrets.token_urlsafe(32))), on=True))
        self._closed(accept())
        self.assertEqual(self._request(a)[0], 200)
        phone.action(dict(do="relay", line=json.dumps(line), on=True))
        s, _ = control()
        phone.action(dict(do="drop", id=a["id"]))
        self.assertEqual(self._readline(s), {"allow": []})
        phone.action(dict(do="relayclear"))
        self.assertFalse(cfg.exists())
        self.assertIsNone(remote._client)


if __name__ == "__main__":
    unittest.main()
