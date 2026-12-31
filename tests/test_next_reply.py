"""Offline routing checks for the CCDesk composer."""
import unittest
from unittest.mock import patch
import next_reply as n


class TestPrediction(unittest.TestCase):
    def setUp(self):
        n._states.clear()
        self.data = {"history": [{"role":"user", "text":"写三个标题"},
                                 {"role":"assistant", "text":"先给两个"}]}

    def test_routing_and_cache(self):
        with patch.object(n, "other_prediction", side_effect=lambda a,m,c: "建议"+a["id"]+m) as other, \
                patch.object(n, "predict", return_value="再补一个") as gpt:
            for _ in range(2):
                for kind in ("claude", "agy", "dsh", "pi"):
                    self.assertEqual(n.suggest(dict(self.data, kind=kind)), "建议"+kind)
                self.assertEqual(n.suggest(dict(self.data, kind="codex")), "再补一个")
            self.assertEqual(other.call_count, 4)
            gpt.assert_called_once()
            self.assertEqual(n.suggest(dict(self.data, kind="pi", model="a/b")), "建议pia/b")

    def test_no_cross_provider_retry(self):
        with patch.object(n, "other_prediction", side_effect=OSError()), patch.object(n, "predict") as gpt:
            for kind in ("pi", "agy", "dsh", "claude", "missing", None):
                self.assertEqual(n.suggest(dict(self.data, kind=kind)), "")
            gpt.assert_not_called()

    def test_skip_busy_or_sensitive(self):
        with patch.object(n, "sample_source", return_value=False), patch.object(n, "predict") as gpt:
            self.assertEqual(n.suggest(dict(self.data, kind="codex")), "")
            gpt.assert_not_called()
        with patch.object(n, "other_prediction") as other:
            self.data["history"][0]["text"]="password=example"
            self.assertEqual(n.suggest(dict(self.data, kind="agy")), "")
            other.assert_not_called()

    def test_native_sample(self):
        with patch.object(n, "sample_source", return_value="turn"), patch.object(n,"sample",return_value="第三个呢") as native:
            self.assertEqual(n.suggest(dict(self.data, codexId="sid")), "第三个呢")
            native.assert_called_once_with("sid", "turn")

    def test_codex_predictions_use_luna(self):
        with patch("codex.ask_daemon", return_value={"sourceTurnId":"turn", "text":"继续"}) as rpc:
            self.assertEqual(n.sample("sid", "turn"), "继续")
            self.assertEqual(rpc.call_args.args[0], "thread/sample")
            self.assertEqual(rpc.call_args.args[1]["model"], "gpt-6-luna")
        with patch.object(n.subprocess, "run", return_value=n.subprocess.CompletedProcess([],0,"继续")) as cli, \
                patch.object(n.shutil, "which", return_value="codex"):
            self.assertEqual(n.predict("[]"), "继续")
            cmd = cli.call_args.args[0]
            self.assertEqual(cmd[cmd.index("-m")+1], "gpt-6-luna")

    def test_skipped_prediction_can_recover_on_reopen(self):
        with patch.object(n, "sample_source", return_value="turn"), \
                patch.object(n, "sample", side_effect=["NONE", "第三个呢"]) as rpc:
            data = dict(self.data, kind="codex", codexId="sid")
            self.assertEqual(n.suggest(data), "")
            self.assertEqual(n.suggest(data), "第三个呢")
            self.assertEqual(n.suggest(data), "第三个呢")
            self.assertEqual(rpc.call_count, 2)
