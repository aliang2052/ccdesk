"""谁派的活都一样：Claude、Codex、agy、DS Harness 互相派活的归属。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tasks

A, B, C, D, S, S2 = (f"{x}aaa1111-1111-1111-1111-111111111111" for x in "abcdef")


class AnyParent(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old, tasks.FILE = tasks.FILE, Path(self.tmp.name) / "tasks.json"
        tasks.reset_caches()

    def tearDown(self):
        tasks.reset_caches()
        tasks.FILE = self.old
        self.tmp.cleanup()

    def see(self, live, env, own=None, excluded=()):
        pids = {sid: n for n, sid in enumerate((s for m in live.values() for s in m), 100)}
        lm = {k: {s: {"pid": pids[s]} for s in m} for k, m in live.items()}
        with mock.patch.object(tasks, "read_env_parents", return_value={pids[s]: v for s, v in env.items()}):
            tasks.observe(lm, {A, B, C, D}, excluded, own_subs=own)
        return {k: v["parent"] for k, v in tasks.load().items()}

    def test_every_pair(self):
        for up in ("claude", "codex", "agy", "dsh"):
            for down in ("claude", "codex", "agy", "dsh"):
                tasks.reset_caches()
                tasks.FILE.unlink(missing_ok=True)
                live = {up: [A], down: [B]} if up != down else {up: [A, B]}
                self.assertEqual(self.see(live, {B: (A,)}), {B: A}, (up, down))

    def test_layers_hang_under_direct_parent(self):
        got = self.see({"claude": [A], "agy": [B], "codex": [C], "dsh": [D]}, {B: (A,), C: (A, B), D: (C, A, B)})
        self.assertEqual(got, {B: A, C: B, D: C})

    def test_subagent_dispatch_goes_to_its_conversation(self):
        own = {B: [S], S: [S2]}
        # S 和 B 在同一个进程里，S 本身不能被当成 A 派的
        got = self.see({"claude": [A], "codex": [B, S], "agy": [C]}, {B: (A,), S: (A,), C: (A, S2)}, own)
        self.assertEqual(got, {B: A, C: B})
        _, counts = tasks.list_info({A, B, C}, {A, B, C}, {A, B, C}, existing_ids={A, B, C}, codex_subs_cached=own, busy={S2})
        self.assertEqual(counts, {A: [1, 1], B: [3, 2]})

    def test_web_and_side_excluded(self):
        self.assertEqual(self.see({"claude": [A], "agy": [B], "dsh": [C]}, {B: (A,), C: (A,)}, excluded={B, C}), {})

    def test_env_names_and_daemon(self):
        out = (f"  1 codex exec hi CLAUDE_CODE_SESSION_ID={A} SECRET=x ANTIGRAVITY_CONVERSATION_ID={B}\n"
               f"  2 dsh headless CODEX_THREAD_ID={C} DSH_SESSION_ID=session-{D}\n"
               f"  3 /x/bin/codex app-server --listen unix:// CLAUDE_CODE_SESSION_ID={A}\n")
        with mock.patch.object(tasks.subprocess, "run", return_value=mock.Mock(stdout=out)):
            self.assertEqual(tasks._ps_env_session_ids([1, 2, 3]), {1: (A, B), 2: (C, D), 3: None})

    def test_bare_info(self):
        f = tasks._bare_info
        self.assertEqual(f("/x/codex exec -m gpt --effort medium --ephemeral -C /a -o /b/worker_a.md -"), ("codex", "worker_a"))
        self.assertEqual(f("codex exec -c a=b --ephemeral 检查 一下"), ("codex", "检查 一下"))
        self.assertEqual(f("claude --no-session-persistence --allowedTools Read,Edit -p 你是\\012验收员"), ("claude", "你是 验收员"))
        self.assertIsNone(f("codex exec 说说 --ephemeral 是什么"))
        self.assertIsNone(f("zsh -c codex exec --ephemeral hi"))
        self.assertIsNone(f("claude -p hi"))

    def test_bare_lifecycle(self):
        procs = [(7, "t", 1000.0, "codex exec --ephemeral 甲"), (8, "t", 1001.0, "claude --no-session-persistence -p 乙"),
                 (9, "t", 1002.0, "codex exec --ephemeral 丙")]
        live = {"claude": {C: {"pid": 8}}}
        with mock.patch.object(tasks, "_all_procs", side_effect=lambda: procs), \
             mock.patch.object(tasks, "read_env_parents", return_value={7: (B,), 8: (B,), 9: (C, B)}):
            tasks.scan_bare(live, {A, B})
            run = tasks.bare_running()
            self.assertEqual([(x["title"], x["by"]) for x in run], [("甲", B), ("乙", B), ("丙", B)])  # 丙是乙派的，乙没有自己的对话
            self.assertEqual(run[1]["id"], C)
            self.assertEqual(tasks.list_info({B}, {B}, {B})[1], {B: [3, 3]})
            procs, tasks._bare_at = procs[:1], 0
            tasks.scan_bare({}, {A, B})
        self.assertEqual(tasks.list_info({B}, {B}, {B})[1], {B: [3, 1]})
        self.assertEqual(sorted(t["state"] for t in tasks._bare_items(B)), ["done", "done", "run"])

    def test_history_commands(self):
        import json
        ts, cmd = "2026-12-26T10:00:00Z", 'agy -p "检查后端代码里有没有漏洞"'
        t0 = tasks.parse_iso(ts)
        rows = {
            "codex": {"timestamp": ts, "payload": {"type": "function_call", "arguments": json.dumps({"cmd": cmd})}},
            "agy": {"created_at": ts, "tool_calls": [{"name": "run_command", "args": {"CommandLine": cmd}}]},
            "dsh": {"time": t0 * 1000, "type": "tool/x", "data": {"name": "bash", "arguments": {"command": cmd}}},
        }
        for fam, d in rows.items():
            p = Path(self.tmp.name) / f"{fam}.jsonl"
            p.write_text(json.dumps(d, ensure_ascii=False) + "\n", encoding="utf-8")
            cand = [(B, "agy", "2026-12-26T10:00:20Z", "检查后端代码里有没有漏洞"), (C, "agy", "2026-12-26T11:00:00Z", "检查后端代码里有没有漏洞")]
            self.assertEqual(tasks.match_history(A, p, cand, {}, fam=fam), {B: "agy"}, fam)

    def test_codex_subagent_done_while_still_open(self):
        """Codex 干完活不会马上关掉子 Agent：还开着也要算已完成。"""
        info = {"first": "", "start": "2026-01-01T00:00:00Z", "at": "2026-01-01T00:00:09Z", "now": "", "last": "42", "lines": [], "interrupted": False}
        for status, live, want in (("idle", {S: {}}, "done"), ("busy", {S: {}}, "run"), ("busy", {}, "run"), ("idle", {}, "done"), ("", {S: {}}, "run")):
            with mock.patch.object(tasks.codex, "subagents", side_effect=lambda p: [{"id": S}] if p == A else []), \
                    mock.patch.object(tasks.codex, "status", return_value=status), \
                    mock.patch.object(tasks, "_get_cached_chat"), mock.patch.object(tasks, "_extract_from_chat", return_value=info):
                got = tasks._codex_subagent_items(A, True, live, None, None, 0)
            self.assertEqual([x["state"] for x in got], [want], (status, bool(live)))


if __name__ == "__main__":
    unittest.main()
