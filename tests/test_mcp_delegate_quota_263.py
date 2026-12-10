"""#263: DelegateAgent reports a Codex usage limit ahead of MCP server startup noise."""
import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

MCP = Path(__file__).resolve().parent.parent / "skills/codex-bridge/mcp/codex_agent_mcp.py"
NOISE = ('ERROR rmcp::transport::worker: worker quit with fatal: Transport channel closed, when '
         'AuthRequired(AuthRequiredError { www_authenticate_header: "No access token was provided" })')


def load():
    spec = importlib.util.spec_from_file_location("codex_agent_mcp_263", MCP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class QuotaFirst(unittest.TestCase):
    def call(self, mod, stderr, home):
        proc = mock.Mock(returncode=1)
        proc.communicate.return_value = ("", stderr)
        with mock.patch.object(mod, "token_preflight", return_value=""), \
             mock.patch.object(mod.subprocess, "Popen", return_value=proc), \
             mock.patch.dict(os.environ, {"CODEX_HOME": home}):
            res = mod.handle_tools_call(1, {"name": "DelegateAgent", "arguments": {"prompt": "x", "model": "astra"}})
        return res["result"]

    def test_usage_limit_in_stderr_beats_trailing_mcp_noise(self):
        mod = load()
        with tempfile.TemporaryDirectory() as home:
            res = self.call(mod, "ERROR: You've hit your usage limit. Try again later.\n" + NOISE + "\n", home)
        text = res["content"][0]["text"]
        self.assertTrue(res["isError"])
        self.assertTrue(text.startswith("WB_QUOTA_PAUSED"), text)
        self.assertIn("hit your usage limit", text)
        self.assertIn("quota pause", text)
        self.assertNotIn("codex login", text)

    def test_usage_limit_only_in_session_log(self):
        mod = load()
        tid = "0199aaaa-bbbb-cccc-dddd-eeeeffff0000"
        with tempfile.TemporaryDirectory() as home:
            day = Path(home, "sessions", "2026", "12", "09"); day.mkdir(parents=True)
            event = {"type": "event_msg", "payload": {"type": "task_complete",
                     "error": {"message": "You've hit your usage limit. Upgrade or try again later."}}}
            (day / f"rollout-2026-12-09T10-00-00-{tid}.jsonl").write_text(
                json.dumps({"type": "session_meta"}) + "\n" + json.dumps(event) + "\n", encoding="utf-8")
            res = self.call(mod, f"CONVERSATION_ID={tid}\n{NOISE}\n", home)
        text = res["content"][0]["text"]
        self.assertTrue(text.startswith("WB_QUOTA_PAUSED"), text)
        self.assertIn("hit your usage limit", text)

    def test_last_line_skips_mcp_noise(self):
        mod = load()
        self.assertEqual(mod._last_line("real failure\n" + NOISE + "\nCONVERSATION_ID=T\n"), "real failure")
        self.assertEqual(mod._last_line(NOISE), NOISE.strip())  # noise alone is still shown

    def test_mcp_noise_alone_is_no_quota(self):
        mod = load()
        with tempfile.TemporaryDirectory() as home:
            res = self.call(mod, NOISE + "\n", home)
        self.assertNotIn("WB_QUOTA_PAUSED", res["content"][0]["text"])

    def test_bad_thread_id_reads_no_file(self):
        mod = load()
        self.assertEqual(mod._session_error("/nonexistent", "../../etc"), "")


if __name__ == "__main__":
    unittest.main()
