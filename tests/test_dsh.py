"""DeepSeek Harness (dsh) 完整单元测试：假 HOME + ctypes 生成 zstd + 假 ACP 服务，绝不启动真 dsh 或触碰真实数据。"""
import base64
import ctypes
import fcntl
import json
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
TMP_BASE = REPO / ".tmp"
TMP_BASE.mkdir(exist_ok=True)
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# 注意：unittest discover 可能先导入 test_all.py，所以每个测试类在 setUp/tearDown 中按需隔离，不破坏已有模块状态
import agents
import agy
import branch
import codex
import dsh
import fulltext
import library
import pi
import rules
import screen
import server
import share
import sizes
import skills
import spend
import tasks
import term


def _get_zstd_compressor():
    lib = dsh._load_zstd()
    if lib is None:
        raise unittest.SkipTest("libzstd 不可用")
    lib.ZSTD_compressBound.argtypes = [ctypes.c_size_t]
    lib.ZSTD_compressBound.restype = ctypes.c_size_t
    lib.ZSTD_compress.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
    lib.ZSTD_compress.restype = ctypes.c_size_t
    return lib


def zstd_compress(data: bytes, level: int = 3) -> bytes:
    lib = _get_zstd_compressor()
    bound = lib.ZSTD_compressBound(len(data))
    dst = ctypes.create_string_buffer(bound)
    n = lib.ZSTD_compress(dst, bound, data, len(data), level)
    assert not lib.ZSTD_isError(n), "ZSTD_compress failed"
    return dst.raw[:n]


def jsonl_bytes(records) -> bytes:
    return "".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n" for r in records).encode("utf-8")


FAKE_ACP_SCRIPT = r'''#!/usr/bin/env python3
import json, os, sys, time

trace_path = os.environ.get("FAKE_ACP_TRACE", "")
session_id = os.environ.get("FAKE_ACP_SID", "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
current_model = '["deepseek-official","deepseek-v4-flash"]'
current_effort = "medium"

def log_trace(obj):
    if not trace_path:
        return
    with open(trace_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()

def config_options():
    return [
        {
            "id": "model",
            "currentValue": current_model,
            "options": [
                {
                    "group": "deepseek-official",
                    "name": "DeepSeek",
                    "options": [
                        {"value": '["deepseek-official","deepseek-v4-flash"]', "name": "DeepSeek-V4-Flash", "description": "fast"},
                        {"value": '["deepseek-official","deepseek-v4-pro"]', "name": "DeepSeek-V4-Pro", "description": "pro"},
                    ],
                }
            ],
        },
        {
            "id": "reasoning_effort",
            "currentValue": current_effort,
            "options": [
                {"value": "low", "name": "低"},
                {"value": "medium", "name": "中"},
                {"value": "high", "name": "高"},
            ],
        },
    ]

perm_seq = 1000

def read_line_nonblock(timeout=0.05):
    import select
    r, _, _ = select.select([sys.stdin], [], [], timeout)
    if not r:
        return None
    line = sys.stdin.readline()
    return line

for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    log_trace({"in": msg, "perm_env": os.environ.get("DSH_PERMISSION_MODE", "")})
    method = msg.get("method")
    rid = msg.get("id")
    params = msg.get("params") or {}

    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": session_id, "configOptions": config_options()}})
    elif method == "session/resume":
        session_id = params.get("sessionId") or session_id
        send({"jsonrpc": "2.0", "id": rid, "result": {"configOptions": config_options()}})
    elif method == "session/set_config_option":
        if "broken" in str(params.get("value")):
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "no such model"}})
            continue
        if params.get("configId") == "model":
            current_model = params.get("value") or current_model
        elif params.get("configId") == "reasoning_effort":
            current_effort = params.get("value") or current_effort
        send({"jsonrpc": "2.0", "id": rid, "result": {"configOptions": config_options()}})
    elif method == "session/close":
        send({"jsonrpc": "2.0", "id": rid, "result": {}})
        sys.exit(0)
    elif method == "session/prompt":
        prompt_items = params.get("prompt") or []
        text = "\n".join(x.get("text", "") for x in prompt_items if isinstance(x, dict))
        if text == "CRASH_NOW":
            sys.stderr.write("fatal: auth error with key sk-1234567890abcdef and DEEPSEEK_API_KEY=secret999\n")
            sys.stderr.flush()
            sys.exit(2)
        if text == "PERM_TEST":
            tc_id = "tc-perm-1"
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "tool_call", "toolCallId": tc_id, "title": "bash", "status": "pending",
                           "rawInput": {"command": "rm -rf /tmp/demo", "justification": "清理临时目录"}}
            }})
            perm_seq += 1
            pid = perm_seq
            send({"jsonrpc": "2.0", "id": pid, "method": "session/request_permission", "params": {
                "toolCall": {"toolCallId": tc_id},
                "options": [
                    {"optionId": "allow-once", "kind": "allow_once"},
                    {"optionId": "reject-once", "kind": "reject_once"},
                ]
            }})
            outcome_str = "NONE"
            deadline = time.time() + 10
            while time.time() < deadline:
                ln = read_line_nonblock(0.05)
                if ln == "":
                    sys.exit(0)
                if ln is None:
                    continue
                sub = json.loads(ln)
                log_trace({"perm_reply": sub})
                if sub.get("id") == pid:
                    out = (sub.get("result") or {}).get("outcome") or {}
                    outcome_str = f"{out.get('outcome')}:{out.get('optionId', '')}"
                    break
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": f"PERM_RESULT={outcome_str}"}}
            }})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
            continue
        if text == "TWO_PERMS":
            for n in ("1", "2"):
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "tool_call", "toolCallId": "two-" + n, "title": "bash", "rawInput": {"command": "cmd-" + n}}}})
                send({"jsonrpc": "2.0", "id": 5000 + int(n), "method": "session/request_permission", "params": {"toolCall": {"toolCallId": "two-" + n}, "options": [
                    {"optionId": "allow-once", "kind": "allow_once"}, {"optionId": "reject-once", "kind": "reject_once"}]}})
            got = {}
            while len(got) < 2:
                sub = json.loads(sys.stdin.readline())
                if sub.get("id") in (5001, 5002):
                    got[sub["id"]] = sub["result"]["outcome"].get("optionId")
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "TWO=%s,%s" % (got[5001], got[5002])}}}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
            continue
        if text == "LONG_WORK":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "先说一句，后面没有换行"}}}})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"update": {"sessionUpdate": "tool_call", "toolCallId": "lw", "title": "bash", "rawInput": {"command": "这是一条特别长的命令" * 12}}}})
            time.sleep(1.6)
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
            continue
        if text == "SLOW_CANCEL":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "agent_thought_chunk", "content": {"text": "正在长思考..."}}
            }})
            cancelled = False
            deadline = time.time() + 5
            while time.time() < deadline:
                ln = read_line_nonblock(0.05)
                if ln == "":
                    sys.exit(0)
                if ln is None:
                    continue
                sub = json.loads(ln)
                log_trace({"during_slow": sub})
                if sub.get("method") == "session/cancel":
                    cancelled = True
                    break
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled" if cancelled else "end_turn"}})
            continue
        if text.startswith("SLOW_QUEUE:"):
            time.sleep(0.25)
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": f"QDONE[{text}]"}}
            }})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
            continue
        if text == "CTRL_TEST":
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "agent_thought_chunk", "content": {"text": "行1\n行2\n行3\n行4\n行5"}}
            }})
            send({"jsonrpc": "2.0", "method": "session/update", "params": {
                "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "SAFE\x1b]0;EVIL_OSC\x07\x1b[31mCLEAN\x07"}}
            }})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
            continue
        # 默认回显 + usage
        send({"jsonrpc": "2.0", "method": "session/update", "params": {
            "update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "read", "status": "running", "rawInput": {"file_path": "/tmp/a.py"}}
        }})
        send({"jsonrpc": "2.0", "method": "session/update", "params": {
            "update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed", "content": []}
        }})
        send({"jsonrpc": "2.0", "method": "session/update", "params": {
            "update": {"sessionUpdate": "agent_message_chunk", "content": {"text": "ECHO:" + json.dumps(text, ensure_ascii=False)}}
        }})
        send({"jsonrpc": "2.0", "method": "session/update", "params": {
            "update": {"sessionUpdate": "usage_update", "used": 1200, "size": 131072}
        }})
        send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
'''


class _IsolatedEnv:
    """在独立临时目录中隔离所有全局路径，测试结束完整还原。"""

    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="ccdesk_dsh_test_", dir=TMP_BASE))
        self.saved_attrs = []
        self.saved_env = {}

    def _set_attr(self, mod, name, val):
        self.saved_attrs.append((mod, name, getattr(mod, name)))
        setattr(mod, name, val)

    def _set_env(self, key, val):
        self.saved_env[key] = os.environ.get(key)
        if val is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = val

    def enter(self):
        self.dsh_home = self.root / ".dsh"
        self.mirror_dir = self.root / "dshlog"
        self.run_dir = self.mirror_dir / "run"
        self.rules_home = self.root / "rules_home"
        self.app_data = self.root / "app_data"
        self.proj_dir = self.root / "myproj"
        for d in (self.dsh_home, self.rules_home, self.app_data, self.proj_dir, self.root / ".local/bin"):
            d.mkdir(parents=True, exist_ok=True)
        # 放一个假的 dsh 可执行脚本（仅用于 agents.public() 的 PATH 检测，绝不执行真 dsh）
        fake_bin = self.root / ".local/bin/dsh"
        fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_bin.chmod(0o755)

        self._set_env("DSH_HOME", str(self.dsh_home))
        self._set_env("CS_RULES_HOME", str(self.rules_home))
        self._set_env("CCDESK_DSH_RUN", str(self.run_dir))

        self._set_attr(dsh, "HOME", self.root)
        self._set_attr(dsh, "ROOT", self.dsh_home)
        self._set_attr(dsh, "MIRROR_DIR", self.mirror_dir)
        self._set_attr(dsh, "RUN_DIR", self.run_dir)
        dsh._stat_cache.clear()
        dsh._source_map.clear()
        dsh._models_cache["stamp"] = None

        self._set_attr(agy, "HOME", self.root)
        self._set_attr(agy, "ROOT", self.root / ".gemini/antigravity-cli")
        self._set_attr(codex, "HOME", self.root)
        self._set_attr(codex, "ROOT", self.root / ".codex")
        self._set_attr(pi, "HOME", self.root)
        self._set_attr(pi, "ROOT", self.root / ".pi/agent")
        self._set_attr(skills, "HOME", self.root)
        self._set_attr(skills, "CLAUDE", self.root / ".claude")
        self._set_attr(term, "RUNNING", self.root / ".claude/sessions")

        self._set_attr(agents, "HOME", self.root)
        self._set_attr(agents, "FILE", self.app_data / "agents.json")
        self._set_attr(agents, "BIN_DIRS", (self.root / ".local/bin",))
        agents.invalidate()

        self._set_attr(rules, "HOME", self.rules_home)
        self._set_attr(rules, "SAVED", self.app_data / "rules.json")
        self._set_attr(rules, "OLD", self.app_data / "rules-backup")

        self._set_attr(server, "HOME", self.root)
        self._set_attr(server, "PROJECTS", self.root / ".claude/projects")
        self._set_attr(server, "CACHE", self.app_data / "cache.json")
        self._set_attr(server, "MARKS", self.app_data / "marks.json")
        self._set_attr(server, "WEBOPEN", self.app_data / "webopen.json")
        self._set_attr(server, "TRASH", self.app_data / "trash")
        self._set_attr(server, "FILES", self.app_data / "files")

        self._set_attr(spend, "DB", self.app_data / "spend.db")
        self._set_attr(spend, "CLAUDE_DIR", self.root / ".claude/projects")
        self._set_attr(spend, "TRASH_DIR", self.app_data / "trash")
        self._set_attr(spend, "CODEX_DIR", self.root / ".codex")
        self._set_attr(spend, "AGY_DIR", self.root / ".gemini/antigravity-cli")
        self._set_attr(spend, "PI_DIR", self.root / ".pi/agent")

        self._set_attr(library, "DB", self.app_data / "library.db")
        self._set_attr(library, "CLAUDE_DIR", self.root / ".claude/projects")
        self._set_attr(library, "CODEX_DIR", self.root / ".codex")
        self._set_attr(library, "AGY_DIR", self.root / ".gemini/antigravity-cli")
        self._set_attr(library, "PI_DIR", self.root / ".pi/agent")

        server.cache.clear()
        server.agy_cache.clear()
        server.pi_cache.clear()
        server.dsh_cache.clear()
        server.wanted.clear()
        server.swapped.clear()
        with server.chat_lock:
            server.chats.clear()
        return self

    def exit(self):
        for mod, name, val in reversed(self.saved_attrs):
            setattr(mod, name, val)
        for k, v in self.saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        dsh._stat_cache.clear()
        dsh._source_map.clear()
        dsh._models_cache["stamp"] = None
        dsh.reset_zstd_cache()
        agents.invalidate()
        shutil.rmtree(self.root, ignore_errors=True)


def _make_dsh_session_dir(dsh_home: Path, cwd: str, dir_name: str) -> Path:
    esc = re.sub(r"[^a-zA-Z0-9]", "-", cwd)
    p = dsh_home / "sessions" / f"--{esc}--" / dir_name
    p.mkdir(parents=True, exist_ok=True)
    return p


class TestDshZstdAndMirror(unittest.TestCase):
    def setUp(self):
        self.env = _IsolatedEnv().enter()

    def tearDown(self):
        self.env.exit()

    def test_multiframe_incremental_truncated_tail_and_crash_recovery(self):
        sid = "10000000-1111-2222-3333-444444444401"
        sdir = _make_dsh_session_dir(self.env.dsh_home, str(self.env.proj_dir), sid)
        zpath = sdir / "session.v4.jsonl.zstd"

        f1 = zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": sid, "createdAt": 1700000000000, "cwd": str(self.env.proj_dir), "delegationDepth": 0}
        ]))
        f2 = zstd_compress(jsonl_bytes([
            {"type": "system/message", "seq": 1, "time": 1700000001000, "data": {"content": "HUGE_SYSTEM"}},
            {"type": "user/message", "seq": 2, "time": 1700000002000, "data": {"source": {"kind": "runtime-context"}, "content": [{"type": "text", "text": "SYS_INJECT"}]}},
            {"type": "user/message", "seq": 3, "time": 1700000003000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "第一句提问"}]}},
            {"type": "assistant/message", "seq": 4, "time": 1700000004000, "data": {
                "stream": [{"chunk": "x" * 5000}],
                "replayState": {"big": True},
                "message": {"source": {"model": "deepseek-v4-flash"}, "content": [{"type": "text", "text": "第一轮回答"}]},
                "usage": {"inputTokens": 100, "outputTokens": 50, "cacheReadTokens": 20, "cacheWriteTokens": 10, "totalTokens": 180},
            }},
        ]))
        f3 = zstd_compress(jsonl_bytes([
            {"type": "session/title", "seq": 5, "time": 1700000005000, "data": {"title": "初始标题", "source": {"kind": "fallback"}}},
            {"type": "session/title", "seq": 6, "time": 1700000006000, "data": {"title": "最终标题", "source": {"kind": "provider"}}},
        ]))

        # 先写入 f1 + f2 + 残缺的 f3（截掉末尾 4 字节）
        zpath.write_bytes(f1 + f2 + f3[:-4])
        files = dict(dsh.session_files())
        self.assertIn(sid, files)
        mirror_p = files[sid]
        state = json.loads((self.env.mirror_dir / f"{sid}.json").read_text())
        self.assertEqual(state["off"], len(f1) + len(f2))
        self.assertFalse(state["broken"])

        # 验证精简规则：system/message、stream、replayState、非用户正文均被剥离
        raw_mirror = mirror_p.read_text(encoding="utf-8")
        self.assertNotIn("HUGE_SYSTEM", raw_mirror)
        self.assertNotIn("SYS_INJECT", raw_mirror)
        self.assertNotIn("replayState", raw_mirror)
        self.assertNotIn('"stream"', raw_mirror)
        self.assertIn("第一句提问", raw_mirror)
        self.assertIn("第一轮回答", raw_mirror)
        self.assertNotIn("最终标题", raw_mirror)

        # 模拟崩溃导致镜像多写了半截脏数据，然后补全 f3
        with open(mirror_p, "ab") as mf:
            mf.write(b'{"type":"garbage_crash_line"}\n')
        zpath.write_bytes(f1 + f2 + f3)
        dsh.sync_sid(sid)
        raw_mirror2 = mirror_p.read_text(encoding="utf-8")
        self.assertNotIn("garbage_crash_line", raw_mirror2)
        self.assertIn("最终标题", raw_mirror2)
        self.assertEqual(raw_mirror2.count("第一句提问"), 1)
        state2 = json.loads((self.env.mirror_dir / f"{sid}.json").read_text())
        self.assertEqual(state2["off"], len(f1) + len(f2) + len(f3))

    def test_rebuild_on_truncate_and_version_bump(self):
        sid = "10000000-1111-2222-3333-444444444402"
        sdir = _make_dsh_session_dir(self.env.dsh_home, str(self.env.proj_dir), sid)
        zpath = sdir / "session.v4.jsonl.zstd"

        # 用不易压缩的随机样本文本确保旧文件明显大于新文件
        long_text = " ".join(f"item-{i}-{hex(i * 7919)}" for i in range(120))
        f1 = zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": sid, "createdAt": 1700000000000, "cwd": str(self.env.proj_dir)},
            {"type": "user/message", "seq": 1, "time": 1700000001000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "旧内容A " + long_text}]}},
        ]))
        zpath.write_bytes(f1)
        mp = dsh.sync_sid(sid)
        self.assertIn("旧内容A", mp.read_text())

        # 源文件变短 -> 触发重建
        f_short = zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": sid, "createdAt": 1700000000000, "cwd": str(self.env.proj_dir)},
            {"type": "user/message", "seq": 1, "time": 1700000002000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "新短内容"}]}},
        ]))
        self.assertLess(len(f_short), len(f1))
        zpath.write_bytes(f_short)
        dsh._stat_cache.clear()
        dsh.sync_sid(sid)
        txt = mp.read_text()
        self.assertIn("新短内容", txt)
        self.assertNotIn("旧内容A", txt)

        # 状态文件版本变了 -> 触发重建
        st_p = self.env.mirror_dir / f"{sid}.json"
        st = json.loads(st_p.read_text())
        st["v"] = 0
        st_p.write_text(json.dumps(st))
        dsh._stat_cache.clear()
        dsh.sync_sid(sid)
        self.assertEqual(json.loads(st_p.read_text())["v"], dsh.MIRROR_VERSION)

    def test_corrupted_frame_oversized_frame_and_concurrent_reads(self):
        sid_bad = "10000000-1111-2222-3333-444444444403"
        sdir = _make_dsh_session_dir(self.env.dsh_home, str(self.env.proj_dir), sid_bad)
        f1 = zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": sid_bad, "createdAt": 1700000000000, "cwd": str(self.env.proj_dir)},
            {"type": "user/message", "seq": 1, "time": 1700000001000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "好帧内容"}]}},
        ]))
        # 接一段无效魔数的损坏帧
        (sdir / "session.v4.jsonl.zstd").write_bytes(f1 + b"NOT_VALID_ZSTD_FRAME_BYTES")
        mp = dsh.sync_sid(sid_bad)
        self.assertIsNotNone(mp)
        self.assertIn("好帧内容", mp.read_text())
        st = json.loads((self.env.mirror_dir / f"{sid_bad}.json").read_text())
        self.assertTrue(st["broken"])

        # 单帧解压上限保护（用小 max_out 验证触发停下并标记 broken，不崩溃）
        sid_big = "10000000-1111-2222-3333-444444444404"
        sdir2 = _make_dsh_session_dir(self.env.dsh_home, str(self.env.proj_dir), sid_big)
        big_z = sdir2 / "session.v4.jsonl.zstd"
        big_z.write_bytes(zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": sid_big, "createdAt": 1700000000000, "cwd": str(self.env.proj_dir)},
            {"type": "user/message", "seq": 1, "time": 1700000001000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "A" * 50000}]}},
        ])))
        dsh._sync_one(sid_big, sid_big, big_z, max_out=4096)
        st_big = json.loads((self.env.mirror_dir / f"{sid_big}.json").read_text())
        self.assertTrue(st_big["broken"])

        # 多线程并发同步同一对话不出错不重复
        sid_con = "10000000-1111-2222-3333-444444444405"
        sdir3 = _make_dsh_session_dir(self.env.dsh_home, str(self.env.proj_dir), sid_con)
        (sdir3 / "session.v4.jsonl.zstd").write_bytes(zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": sid_con, "createdAt": 1700000000000, "cwd": str(self.env.proj_dir)},
            {"type": "user/message", "seq": 1, "time": 1700000001000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "并发测试消息"}]}},
        ])))
        errs = []
        def worker():
            try:
                for _ in range(5):
                    p = dsh.sync_sid(sid_con)
                    assert p and "并发测试消息" in p.read_text()
            except Exception as e:
                errs.append(e)
        threads = [threading.Thread(target=worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errs, [])
        self.assertEqual((self.env.mirror_dir / f"{sid_con}.jsonl").read_text().count("并发测试消息"), 1)

    def test_missing_zstd_library_and_uncompressed_and_version_pick(self):
        # 1. 缺 libzstd 时不列对话，agents.public().why 有提示，其他工具不受影响
        with mock.patch.object(dsh, "_load_zstd", return_value=None):
            self.assertEqual(dsh.session_files(), [])
            pub = {a["id"]: a for a in agents.public()}
            self.assertFalse(pub["dsh"]["ok"])
            self.assertIn("缺少 zstd，运行 brew install zstd", pub["dsh"]["why"])
            self.assertIn("claude", pub)

        # 2. 未压缩 session.v5.jsonl 与旧版 session.v4.jsonl.zstd 共存时选版本最大的 v5
        sid = "10000000-1111-2222-3333-444444444406"
        sdir = _make_dsh_session_dir(self.env.dsh_home, str(self.env.proj_dir), f"session-{sid}")
        (sdir / "session.v4.jsonl.zstd").write_bytes(zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": f"session-{sid}", "createdAt": 1700000000000, "cwd": str(self.env.proj_dir)},
            {"type": "user/message", "seq": 1, "time": 1700000001000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "旧版v4"}]}},
        ])))
        (sdir / "session.v5.jsonl").write_bytes(jsonl_bytes([
            {"type": "session", "version": 5, "id": f"session-{sid}", "createdAt": 1700000000000, "cwd": str(self.env.proj_dir)},
            {"type": "user/message", "seq": 1, "time": 1700000002000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "新版v5明文"}]}},
        ]))
        files = dict(dsh.session_files())
        self.assertIn(sid, files)
        self.assertEqual(dsh.real_id(sid), f"session-{sid}")
        txt = files[sid].read_text()
        self.assertIn("新版v5明文", txt)
        self.assertNotIn("旧版v4", txt)


class TestDshBackendIntegration(unittest.TestCase):
    def setUp(self):
        self.env = _IsolatedEnv().enter()
        self.sid = "20000000-1111-2222-3333-444444444401"
        self.sub_sid = "20000000-1111-2222-3333-444444444402"
        self.cwd = str(self.env.proj_dir)

        # 附件图片
        att_dir = self.env.dsh_home / "attachments"
        att_dir.mkdir(parents=True, exist_ok=True)
        # 最小有效 1x1 PNG
        self.png_bytes = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        )
        (att_dir / "att1.png").write_bytes(self.png_bytes)

        # 主对话（使用 session-<uuid> 前缀）
        sdir = _make_dsh_session_dir(self.env.dsh_home, self.cwd, f"session-{self.sid}")
        long_result = "R" * (210 * 1024)
        (sdir / "session.v4.jsonl.zstd").write_bytes(zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": f"session-{self.sid}", "createdAt": 1700000000000, "cwd": self.cwd, "delegationDepth": 0},
            {"type": "request/context", "seq": 1, "time": 1700000001000, "data": {"model": "deepseek-v4-pro", "contextWindow": 131072, "tools": [{"name": "huge"}]}},
            {"type": "user/message", "seq": 2, "time": 1700000002000, "data": {"source": {"kind": "skill-catalog"}, "content": [{"type": "text", "text": "SYSTEM_HIDDEN_KEYWORD"}]}},
            {"type": "turn/start", "seq": 3, "time": 1700000003000, "data": {}},
            {"type": "user/message", "seq": 4, "time": 1700000004000, "data": {"source": {"kind": "user"}, "content": [
                {"type": "text", "text": "帮我看下 DshUniqueQuery 这个问题"},
                {"type": "image", "attachmentId": "att1.png"},
                {"type": "image", "attachmentId": "missing_att.png"},
            ]}},
            {"type": "assistant/message", "seq": 5, "time": 1700000005000, "data": {
                "stream": [{"t": "s" * 2000}],
                "message": {"source": {"model": "deepseek-v4-pro"}, "content": [
                    {"type": "reasoning", "text": "先检查文件"},
                    {"type": "tool-call", "id": "call-1", "name": "read", "arguments": json.dumps({"file_path": self.cwd + "/main.py"})},
                ]},
                "usage": {"inputTokens": 200, "outputTokens": 40, "cacheReadTokens": 50, "cacheWriteTokens": 30, "totalTokens": 320},
            }},
            # tool/call 与 assistant 里的 tool-call 重复，不能显示两遍
            {"type": "tool/call", "seq": 6, "time": 1700000005500, "data": {"id": "call-1", "name": "read", "arguments": "{}"}},
            {"type": "tool/result", "seq": 7, "time": 1700000006000, "data": {"message": {"toolCallId": "call-1", "isError": False, "content": [{"type": "text", "text": long_result}]}}},
            {"type": "assistant/message", "seq": 8, "time": 1700000008000, "data": {
                "message": {"source": {"model": "deepseek-v4-pro"}, "content": [
                    {"type": "text", "text": "这是最终回复 DshAnswerMarker"},
                ]},
                "usage": {"inputTokens": 300, "outputTokens": 80, "cacheReadTokens": 100, "cacheWriteTokens": 20, "totalTokens": 500},
            }},
            {"type": "turn/end", "seq": 9, "time": 1700000009000, "data": {"reason": {"kind": "completed"}}},
            {"type": "session/title", "seq": 10, "time": 1700000010000, "data": {"title": "回退标题", "source": {"kind": "fallback"}}},
            {"type": "session/title", "seq": 11, "time": 1700000011000, "data": {"title": "正式对话标题", "source": {"kind": "provider"}}},
        ])))

        # 子 Agent 对话（不应进列表）
        sub_dir = _make_dsh_session_dir(self.env.dsh_home, self.cwd, self.sub_sid)
        (sub_dir / "session.v4.jsonl.zstd").write_bytes(zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": self.sub_sid, "createdAt": 1700000000000, "cwd": self.cwd, "delegationDepth": 1, "origin": "subagent"},
            {"type": "user/message", "seq": 1, "time": 1700000001000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "SUBAGENT_SECRET_TEXT"}]}},
        ])))

    def tearDown(self):
        self.env.exit()

    def test_list_chat_search_attachments_and_subagent_filter(self):
        with mock.patch.object(server, "live_all", return_value=[{}, {}, {}, {}, {}]):
            data = server.listing("")
        rows = {r["id"]: r for r in data["rows"]}
        self.assertIn(self.sid, rows)
        self.assertNotIn(self.sub_sid, rows)
        r = rows[self.sid]
        self.assertEqual(r["kind"], "dsh")
        self.assertEqual(r["title"], "正式对话标题")
        self.assertEqual(r["turns"], 1)
        self.assertEqual(r["model"], "deepseek-v4-pro")
        self.assertEqual(r["ctx"], [500, 131072])
        self.assertTrue(len(data["dsh_models"]) >= 3)

        # 聊天详情
        ch = server.chat(self.sid, "", 0)
        blocks = ch["blocks"]
        u_blocks = [b for b in blocks if b["k"] == "user"]
        self.assertEqual(len(u_blocks), 1)
        self.assertIn("DshUniqueQuery", u_blocks[0]["text"])
        self.assertIn("[图片]", u_blocks[0]["text"])  # 缺失附件显示占位符不报错
        self.assertEqual(len(u_blocks[0]["images"]), 1)  # 存在的附件有可取图偏移
        at_off, img_n = u_blocks[0]["images"][0]
        mime, raw = server.image(self.sid, at_off, img_n)
        self.assertEqual(mime, "image/png")
        self.assertEqual(raw, self.png_bytes)

        # 工具调用不重复
        step_blocks = [b for b in blocks if b["k"] == "steps"]
        self.assertEqual(len(step_blocks), 1)
        tool_items = [it for it in step_blocks[0]["items"] if it[0] == "tool"]
        self.assertEqual(len(tool_items), 1)
        self.assertEqual(tool_items[0][1], "读取")

        # 正式回复与合并 usage
        t_blocks = [b for b in blocks if b["k"] == "text"]
        self.assertEqual(len(t_blocks), 1)
        self.assertIn("DshAnswerMarker", t_blocks[0]["text"])
        self.assertEqual(t_blocks[0]["usage"], {"in": 550, "out": 120, "cache": 150})

        # tool/result 超过 200KB 已截断
        mirror_txt = dsh.path_of(self.sid).read_text(encoding="utf-8")
        self.assertIn("…（已截断）", mirror_txt)

        # 全文搜索：命中用户/助手消息，忽略系统注入与子 Agent
        res_hit = server.fulltext_search("DshUniqueQuery", who="t1")
        self.assertIn(self.sid, res_hit["hits"])
        res_ans = server.fulltext_search("DshAnswerMarker", who="t1")
        self.assertIn(self.sid, res_ans["hits"])
        res_sys = server.fulltext_search("SYSTEM_HIDDEN_KEYWORD", who="t1")
        self.assertNotIn(self.sid, res_sys["hits"])
        res_sub = server.fulltext_search("SUBAGENT_SECRET_TEXT", who="t1")
        self.assertEqual(res_sub["hits"], {})

        # 状态检测
        self.assertEqual(dsh.status(self.sid), "idle")

    def test_spend_dedup_and_token_口径(self):
        r1 = spend.scan_sync(db_path=self.env.app_data / "spend.db")
        self.assertEqual(r1["failed"], [])
        s1 = spend.summary("all")
        dsh_row = next((t for t in s1["tools"] if t["kind"] == "dsh"), None)
        self.assertIsNotNone(dsh_row)
        # 两条 assistant/message: fresh=200+300=500, write=30+20=50, cached=50+100=150, out=40+80=120
        self.assertEqual(dsh_row["total"]["fresh"], 500)
        self.assertEqual(dsh_row["total"]["write"], 50)
        self.assertEqual(dsh_row["total"]["cached"], 150)
        self.assertEqual(dsh_row["total"]["out"], 120)

        # 强制重建镜像（模拟 inode 变化）并重复扫描，验证 <uuid>|<seq> 不重复计数
        dsh.remove_mirror(self.sid)
        dsh.session_files()
        spend.scan_sync(db_path=self.env.app_data / "spend.db")
        s2 = spend.summary("all")
        dsh_row2 = next(t for t in s2["tools"] if t["kind"] == "dsh")
        self.assertEqual(dsh_row2["total"], dsh_row["total"])

    def test_delete_restore_and_session_lock_protection(self):
        src_dir = dsh.source_of(self.sid)
        self.assertIsNotNone(src_dir)
        self.assertTrue(src_dir.is_dir())

        # session.lock 被其他进程打开时拒绝接着聊和删除
        lock_p = src_dir / "session.lock"
        lock_p.write_text("locked")
        holder = subprocess.Popen(
            [sys.executable, "-c", "import sys,time; f=open(sys.argv[1],'r'); time.sleep(30)", str(lock_p)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(0.15)
            self.assertTrue(dsh.is_locked(self.sid))
            with self.assertRaises(server.Fail) as cm:
                server.say(self.sid, "试试硬接", False)
            self.assertIn("这个对话正在 DeepSeek Harness 里打开", str(cm.exception))
        finally:
            holder.terminate()
            holder.wait(timeout=3)
        self.assertFalse(dsh.is_locked(self.sid))

        # 删除到废纸篓（移走真实目录 + 清掉镜像）
        with mock.patch.object(dsh, "running", return_value={}):
            msg = server.delete(self.sid)
        self.assertIn("废纸篓", msg)
        self.assertFalse(src_dir.exists())
        self.assertFalse((self.env.mirror_dir / f"{self.sid}.jsonl").exists())
        self.assertTrue((self.env.app_data / "trash" / self.sid / "session").is_dir())

        # 恢复（放回原位 + 重新可扫）
        msg2 = server.bring_back(self.sid)
        self.assertEqual(msg2, "已恢复")
        self.assertTrue(src_dir.is_dir())
        self.assertFalse((self.env.app_data / "trash" / self.sid).exists())
        self.assertIn(self.sid, dict(dsh.session_files()))

    def test_rules_skills_agents_proxy_and_tasks_headless(self):
        # agents.argv 保留 python -I dshcli.py，但带上代理前缀
        agents.edit({"id": "dsh", "proxy": "http://127.0.0.1:7890"})
        cmd = agents.argv("dsh", dsh.args(None, True, "hi", new=True))
        self.assertEqual(cmd[0], "/usr/bin/env")
        self.assertIn("HTTP_PROXY=http://127.0.0.1:7890", cmd)
        self.assertIn(sys.executable, cmd)
        self.assertTrue(any(x.endswith("dshcli.py") for x in cmd))

        # 公共规则写入 DSH_HOME/AGENTS.md
        msg = rules.save({"all": "统一用中文", "dsh": "dsh 专属规则"})
        self.assertIn("已保存", msg)
        dsh_rule_file = self.env.rules_home / ".dsh/AGENTS.md"
        self.assertTrue(dsh_rule_file.is_file())
        content = dsh_rule_file.read_text(encoding="utf-8")
        self.assertIn("统一用中文", content)
        self.assertIn("dsh 专属规则", content)

        # 技能列表
        sk_dir = self.env.dsh_home / "skills" / "demo-skill"
        sk_dir.mkdir(parents=True, exist_ok=True)
        (sk_dir / "SKILL.md").write_text("---\ndescription: 示例技能说明\n---\n内容\n", encoding="utf-8")
        sks = {s["name"]: s for s in skills.listing(self.cwd, "dsh")}
        self.assertIn("demo-skill", sks)
        self.assertIn("model", sks)

        # 子任务命令识别
        self.assertIn("dsh", tasks._bash_command_kinds("dsh headless 'hello'"))
        self.assertIn("dsh", tasks._bash_command_kinds("~/.local/bin/dsh --profile headless 'hello'"))
        self.assertIn("dsh", tasks._bash_command_kinds("dsh --profile=headless 'hello'"))
        self.assertNotIn("dsh", tasks._bash_command_kinds("dsh --profile acp"))

        # 占用空间统计真实目录
        sizes._known.clear()
        sizes.measure_all(self.env.app_data / "trash")
        self.assertIsNotNone(sizes.get(self.sid))
        self.assertGreater(sizes.get(self.sid), 0)

        # 导出 Markdown 与分支（carry 模式）
        exp = server.export_chat(self.sid)
        self.assertIn("DS Harness", exp["text"])
        self.assertIn("DshUniqueQuery", exp["text"])
        br = server.branch_chat(self.sid, "seq-4", "new")
        self.assertIn("carry", br)
        self.assertEqual(br["carry"]["kind"], "dsh")

    def test_status_turn_notes_and_old_v3_cache_compat(self):
        sid = "20000000-1111-2222-3333-444444444499"
        sdir = _make_dsh_session_dir(self.env.dsh_home, self.cwd, sid)
        zpath = sdir / "session.v4.jsonl.zstd"
        f_head = zstd_compress(jsonl_bytes([
            {"type": "session", "version": 4, "id": sid, "createdAt": 1700000000000, "cwd": self.cwd},
            {"type": "turn/start", "seq": 1, "time": 1700000001000, "data": {}},
            {"type": "user/message", "seq": 2, "time": 1700000002000, "data": {"source": {"kind": "user"}, "content": [{"type": "text", "text": "执行命令"}]}},
        ]))
        zpath.write_bytes(f_head)
        dsh.sync_sid(sid)
        self.assertEqual(dsh.status(sid), "busy")

        f_ask = zstd_compress(jsonl_bytes([
            {"type": "approval/asked", "seq": 3, "time": 1700000003000, "data": {"id": "ap-1", "toolName": "bash", "callId": "c1", "reason": "需要确认"}},
        ]))
        zpath.write_bytes(f_head + f_ask)
        dsh.sync_sid(sid)
        self.assertEqual(dsh.status(sid), "waiting")

        f_end = zstd_compress(jsonl_bytes([
            {"type": "approval/decided", "seq": 4, "time": 1700000004000, "data": {"id": "ap-1", "outcome": "rejected"}},
            {"type": "turn/end", "seq": 5, "time": 1700000005000, "data": {"reason": {"kind": "aborted"}}},
        ]))
        zpath.write_bytes(f_head + f_ask + f_end)
        mp = dsh.sync_sid(sid)
        self.assertEqual(dsh.status(sid), "idle")
        c = dsh.DshChat(mp, mp.stat().st_ino)
        c.update()
        notes = [b["text"] for b in c.blocks if b["k"] == "note"]
        self.assertIn("你中断了这次执行", notes)

        # 旧版 v3 cache.json（没有 dsh 键）兼容读取
        old_cache = {"version": 3, "files": {}, "agy": {}, "pi": {}}
        self.env.app_data.joinpath("cache.json").write_text(json.dumps(old_cache), encoding="utf-8")
        saved = json.loads(server.CACHE.read_text(encoding="utf-8"))
        self.assertIn(saved.get("version"), (3, server.CACHE_VERSION))
        self.assertEqual(saved.get("dsh") or {}, {})


class _PtyRunner:
    """在真实 PTY 里运行 dshcli.py，方便端到端测试按键、粘贴、确认、信号和子进程清理。"""

    def __init__(self, cwd, extra_args, env):
        self.master, slave = os.openpty()
        cmd = [sys.executable, "-I", str(REPO / "dshcli.py"), *extra_args]
        self.proc = subprocess.Popen(
            cmd,
            stdin=slave, stdout=slave, stderr=slave,
            cwd=str(cwd), env=env, start_new_session=True, close_fds=True,
        )
        os.close(slave)
        os.set_blocking(self.master, False)
        self.out = bytearray()

    def read_some(self, timeout=0.1):
        r, _, _ = select.select([self.master], [], [], timeout)
        if not r:
            return b""
        try:
            chunk = os.read(self.master, 65536)
        except OSError:
            return b""
        if chunk:
            self.out.extend(chunk)
        return chunk

    def wait_text(self, needle, timeout=5.0):
        nb = needle.encode("utf-8") if isinstance(needle, str) else needle
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if nb in self.out:
                return True
            self.read_some(0.05)
        return nb in self.out

    def send(self, data):
        raw = data.encode("utf-8") if isinstance(data, str) else data
        os.write(self.master, raw)

    def close(self):
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except OSError:
                pass
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except OSError:
                    pass
                self.proc.wait(timeout=2)
        try:
            os.close(self.master)
        except OSError:
            pass


class TestDshCliPty(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ccdesk_dshcli_test_", dir=TMP_BASE))
        self.cwd = self.tmp / "work"
        self.cwd.mkdir()
        self.run_dir = self.tmp / "run"
        self.models_file = self.tmp / "models.json"
        self.trace_file = self.tmp / "trace.jsonl"
        self.fake_acp = self.tmp / "fake_acp.py"
        self.fake_acp.write_text(FAKE_ACP_SCRIPT, encoding="utf-8")
        self.fake_acp.chmod(0o755)
        self.base_env = dict(os.environ)
        self.base_env.update({
            "HOME": str(self.tmp),
            "CCDESK_DSH_CMD": json.dumps([sys.executable, str(self.fake_acp)]),
            "CCDESK_DSH_RUN": str(self.run_dir),
            "CCDESK_DSH_MODELS": str(self.models_file),
            "FAKE_ACP_TRACE": str(self.trace_file),
            "FAKE_ACP_SID": "30000000-1111-2222-3333-444444444401",
            "TERM": "xterm-256color",
        })

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _read_trace(self):
        if not self.trace_file.exists():
            return []
        return [json.loads(ln) for ln in self.trace_file.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def _wait_reg(self, pid, pred, timeout=5.0):
        p = self.run_dir / f"{pid}.json"
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            if p.is_file():
                try:
                    last = json.loads(p.read_text(encoding="utf-8"))
                    if pred(last):
                        return last
                except (OSError, ValueError):
                    pass
            time.sleep(0.05)
        self.fail(f"等待登记状态超时，最后值：{last}")

    def test_new_queue_cancel_model_sigterm_and_resume(self):
        r = _PtyRunner(self.cwd, [], self.base_env)
        try:
            reg = self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle" and d.get("sessionId"))
            self.assertEqual(reg["sessionId"], "30000000-1111-2222-3333-444444444401")
            self.assertTrue(self.models_file.is_file())
            models_data = json.loads(self.models_file.read_text())
            self.assertEqual(len(models_data["models"]), 2)

            # 1. 排队：忙的时候发第二句，做完第一句自动发第二句
            r.send("SLOW_QUEUE:first\r")
            time.sleep(0.08)
            r.send("SLOW_QUEUE:second\r")
            self.assertTrue(r.wait_text("QDONE[SLOW_QUEUE:first]"))
            self.assertTrue(r.wait_text("QDONE[SLOW_QUEUE:second]"))
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")

            # 2. 中断：Esc 发送 session/cancel 并清空排队
            r.send("SLOW_CANCEL\r")
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "busy")
            r.send("SHOULD_BE_DROPPED\r")
            time.sleep(0.05)
            r.send("\x1b")
            self.assertTrue(r.wait_text("已中断"))
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            self.assertNotIn(b"SHOULD_BE_DROPPED_ECHO", r.out)

            # 3. 换模型 /model
            r.send('/model deepseek-v4-pro\r')
            self.assertTrue(r.wait_text("已切换模型：DeepSeek-V4-Pro"))
            self._wait_reg(r.proc.pid, lambda d: "deepseek-v4-pro" in (d.get("model") or ""))

            # 4. SIGTERM 干净退出，无残留子进程，登记文件已删除
            child_pids = []
            try:
                ps = subprocess.run(["pgrep", "-P", str(r.proc.pid)], capture_output=True, text=True, timeout=3)
                child_pids = [int(x) for x in (ps.stdout or "").split() if x.isdigit()]
            except OSError:
                pass
            os.kill(r.proc.pid, signal.SIGTERM)
            rc = r.proc.wait(timeout=4)
            self.assertEqual(rc, 0)
            self.assertFalse((self.run_dir / f"{r.proc.pid}.json").exists())
            for cpid in child_pids:
                with self.assertRaises(ProcessLookupError):
                    os.kill(cpid, 0)
            methods = [t["in"]["method"] for t in self._read_trace() if "in" in t and "method" in t["in"]]
            self.assertIn("session/close", methods)
        finally:
            r.close()

        # 5. 恢复 --resume
        r2 = _PtyRunner(self.cwd, ["--resume", "session-30000000-1111-2222-3333-444444444401"], self.base_env)
        try:
            reg2 = self._wait_reg(r2.proc.pid, lambda d: d.get("status") == "idle")
            self.assertEqual(reg2["sessionId"], "30000000-1111-2222-3333-444444444401")
            self.assertEqual(reg2["realId"], "session-30000000-1111-2222-3333-444444444401")
            r2.send("/exit\r")
            self.assertEqual(r2.proc.wait(timeout=4), 0)
        finally:
            r2.close()

    def _seen(self, r, cols=80, rows=24):
        """把输出放进画面模拟器，得到人真正看到的画面。"""
        while r.read_some(0.15) and len(r.out) < 1_000_000:
            pass
        v = screen.Screen(cols, rows)
        v.feed(bytes(r.out).decode("utf-8", "replace"))
        return v.text()

    def test_screen_keeps_reply_and_status_stays_on_one_line(self):
        r = _PtyRunner(self.cwd, [], self.base_env)
        try:
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            r.send("LONG_WORK\r")
            self._wait_reg(r.proc.pid, lambda d: "运行命令" in (d.get("now") or ""))
            time.sleep(1.2)
            busy = self._seen(r)
            self.assertIn("先说一句，后面没有换行", busy)
            self.assertEqual(busy.count("Esc 中断"), 1, busy)
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            time.sleep(0.2)
            done = self._seen(r)
            self.assertIn("先说一句，后面没有换行", done)
            self.assertNotIn("Esc 中断", done)
        finally:
            r.close()

    def test_two_permissions_at_once_are_asked_in_turn(self):
        r = _PtyRunner(self.cwd, [], self.base_env)
        try:
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            r.send("TWO_PERMS\r")
            self._wait_reg(r.proc.pid, lambda d: "cmd-1" in str(d.get("ask")))
            r.send("y")
            self._wait_reg(r.proc.pid, lambda d: "cmd-2" in str(d.get("ask")))
            r.send("n")
            self.assertTrue(r.wait_text("TWO=allow-once,reject-once"))
        finally:
            r.close()

    def test_bad_model_does_not_hang_and_default_is_kept(self):
        r = _PtyRunner(self.cwd, ["--model", '["x","broken"]'], self.base_env)
        try:
            d = self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            self.assertIn("v4-flash", d["model"])
            r.send('/model ["x","broken"]\r')
            self.assertTrue(r.wait_text("no such model"))
            time.sleep(0.1)
            r.send("/model deepseek-v4-pro\r")
            self._wait_reg(r.proc.pid, lambda d: "v4-pro" in d["model"])
            self.assertIn("v4-flash", json.loads(self.models_file.read_text())["default"])
        finally:
            r.close()

    def test_text_sent_after_disconnect_is_not_lost(self):
        r = _PtyRunner(self.cwd, [], self.base_env)
        try:
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            r.send("CRASH_NOW\r")
            self.assertTrue(r.wait_text("按回车重连"))
            r.send("\x05\x15")
            r.send("\x1b[200~断开后发的\x1b[201~")
            time.sleep(0.1)
            r.send("\r")
            self.assertTrue(r.wait_text('ECHO:"断开后发的"'))
        finally:
            r.close()

    def test_permissions_allow_reject_paste_guard_and_skip(self):
        # 允许、拒绝、粘贴不能触发 y
        r = _PtyRunner(self.cwd, [], self.base_env)
        try:
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            r.send("PERM_TEST\r")
            reg = self._wait_reg(r.proc.pid, lambda d: d.get("status") == "waiting")
            self.assertIn("rm -rf /tmp/demo", reg["ask"]["title"])
            self.assertIn("清理临时目录", reg["ask"]["detail"])

            # 确认期间粘贴 y 必须被忽略
            r.send("\x1b[200~y\x1b[201~")
            time.sleep(0.15)
            reg_still = json.loads((self.run_dir / f"{r.proc.pid}.json").read_text())
            self.assertEqual(reg_still["status"], "waiting")

            # 真正按 y -> allow-once
            r.send("y")
            self.assertTrue(r.wait_text("PERM_RESULT=selected:allow-once"))
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")

            # 第二次按 n -> reject-once
            r.send("PERM_TEST\r")
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "waiting")
            r.send("n")
            self.assertTrue(r.wait_text("PERM_RESULT=selected:reject-once"))
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            r.send("/exit\r")
            r.proc.wait(timeout=4)
        finally:
            r.close()

        # --skip 自动允许且子进程环境带 DSH_PERMISSION_MODE=danger-full-access
        self.trace_file.unlink(missing_ok=True)
        r_skip = _PtyRunner(self.cwd, ["--skip"], self.base_env)
        try:
            self._wait_reg(r_skip.proc.pid, lambda d: d.get("status") == "idle")
            r_skip.send("PERM_TEST\r")
            self.assertTrue(r_skip.wait_text("PERM_RESULT=selected:allow-once"))
            traces = self._read_trace()
            self.assertTrue(any(t.get("perm_env") == "danger-full-access" for t in traces))
            r_skip.send("/exit\r")
            r_skip.proc.wait(timeout=4)
        finally:
            r_skip.close()

    def test_crash_reconnect_secret_redaction_chinese_paste_and_control_filter(self):
        r = _PtyRunner(self.cwd, [], self.base_env)
        try:
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")

            # 1. 中文输入与退格
            r.send("你好世界")
            r.send("\x7f\x7f\r")
            self.assertTrue(r.wait_text('ECHO:"你好"'))
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")

            # 2. 粘贴多行不提前发送，回车后整段发送
            r.send("\x1b[200~第一行\n第二行\x1b[201~")
            time.sleep(0.1)
            self.assertEqual(json.loads((self.run_dir / f"{r.proc.pid}.json").read_text())["status"], "idle")
            r.send("\r")
            self.assertTrue(r.wait_text('ECHO:"第一行\\n第二行"'))
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")

            # 3. 控制字符和转义序列过滤 + 思考最多 3 行
            r.send("CTRL_TEST\r")
            self.assertTrue(r.wait_text("SAFECLEAN"))
            self.assertNotIn(b"\x1b]0;EVIL_OSC\x07", r.out)
            self.assertNotIn("行5".encode("utf-8"), r.out)
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")

            # 4. 子进程崩溃 -> 脱敏 sk- 密钥 + 按回车重连（session/resume）
            r.send("CRASH_NOW\r")
            self.assertTrue(r.wait_text("按回车重连"))
            self.assertIn(b"sk-***", r.out)
            self.assertNotIn(b"sk-1234567890abcdef", r.out)
            self.assertNotIn(b"secret999", r.out)
            r.send("\r")
            self.assertTrue(r.wait_text("已重新连接"))
            self._wait_reg(r.proc.pid, lambda d: d.get("status") == "idle")
            methods = [t["in"]["method"] for t in self._read_trace() if "in" in t and "method" in t["in"]]
            self.assertIn("session/resume", methods)

            r.send("/exit\r")
            r.proc.wait(timeout=4)
        finally:
            r.close()

    def test_term_claim_say_waiting_and_live_model_switch(self):
        # 通过 term.Term 托管 dshcli（关闭 keeper 走本地 pty，不碰系统 keeper）
        env_backup = {k: os.environ.get(k) for k in ("HOME", "CCDESK_DSH_CMD", "CCDESK_DSH_RUN", "CCDESK_DSH_MODELS", "FAKE_ACP_TRACE", "FAKE_ACP_SID")}
        old_run_dir = dsh.RUN_DIR
        old_terms = list(term.terms)
        try:
            os.environ["HOME"] = str(self.tmp)
            for k in ("CCDESK_DSH_CMD", "CCDESK_DSH_RUN", "CCDESK_DSH_MODELS", "FAKE_ACP_TRACE", "FAKE_ACP_SID"):
                os.environ[k] = self.base_env[k]
            dsh.RUN_DIR = self.run_dir
            term.tools["dsh"] = dsh
            placeholder = "40000000-1111-2222-3333-444444444401"
            cmd = [sys.executable, "-I", str(REPO / "dshcli.py")]
            with mock.patch.object(term._keeper, "ensure", return_value=False):
                t = term.start(placeholder, str(self.cwd), cmd, kind="dsh", known=False)
            try:
                # 认领新会话编号（known: False -> True）
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    t.seen = (0, {})
                    info = t.info()
                    if t.known and info.get("status") == "idle":
                        break
                    time.sleep(0.08)
                self.assertTrue(t.known)
                self.assertEqual(t.sid, "30000000-1111-2222-3333-444444444401")
                self.assertIn(placeholder, t.old)

                # term.say 走粘贴模式 + 回车，多行一次送出
                t.say("第一行\n第二行")
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if b'ECHO:"' in t.buf:
                        break
                    time.sleep(0.05)
                self.assertIn("第一行\\n第二行".encode("utf-8"), bytes(t.buf))

                # waiting 状态直接来自登记文件
                t.say("PERM_TEST")
                deadline = time.monotonic() + 5.0
                got_wait = False
                while time.monotonic() < deadline:
                    t.seen = (0, {})
                    if t.info().get("status") == "waiting":
                        got_wait = True
                        break
                    time.sleep(0.05)
                self.assertTrue(got_wait)
                # 通过写 y 完成确认
                t.write(b"y")
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    t.seen = (0, {})
                    if t.info().get("status") == "idle":
                        break
                    time.sleep(0.05)
                self.assertEqual(t.info().get("status"), "idle")

                # live 换模型
                msg = server.set_model(t.sid, '["deepseek-official","deepseek-v4-pro"]')
                self.assertIn("已切换模型", msg)
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    t.seen = (0, {})
                    if "deepseek-v4-pro" in (t.info().get("model") or ""):
                        break
                    time.sleep(0.05)
                self.assertIn("deepseek-v4-pro", t.info().get("model") or "")
            finally:
                t.stop()
        finally:
            term.terms[:] = old_terms
            dsh.RUN_DIR = old_run_dir
            for k, v in env_backup.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v


if __name__ == "__main__":
    unittest.main()
