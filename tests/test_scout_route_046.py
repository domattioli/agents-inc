"""Scout requests and supervisor decisions through the DelegateAgent route."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest import mock

from agents_inc import host_ledger


MCP = Path(__file__).resolve().parents[1] / "skills/codex-bridge/mcp/codex_agent_mcp.py"
spec = importlib.util.spec_from_file_location("scout_mcp", MCP)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class ScoutRouteTests(unittest.TestCase):
    def call(self, stdout="answer", **args):
        proc = mock.Mock(returncode=0)
        proc.communicate.return_value = (stdout, "CONVERSATION_ID=T-1\n")
        with mock.patch.object(mod, "token_preflight", return_value=""), \
             mock.patch.object(mod.subprocess, "Popen", return_value=proc) as launch:
            result = mod.handle_tools_call(1, {"name": "DelegateAgent", "arguments": {"prompt": "Do work", **args}})
        return launch.call_args.args[0][-1], result["result"]["content"]

    def test_note_by_model(self):
        terra, _ = self.call(model="terra")
        luna, _ = self.call(model="luna")
        self.assertEqual(terra, "Do work\n\n" + mod.SCOUT_NOTE)
        self.assertEqual(luna, "Do work")

    def test_requests(self):
        _, content = self.call(stdout="Answer\nSCOUT REQUEST: First?  \nSCOUT REQUEST: \n"
                                      " SCOUT REQUEST: ignored\nSCOUT REQUEST: Second?\n", model="terra")
        self.assertEqual(json.loads(content[-1]["text"].split("): ", 1)[1]), ["First?", "Second?"])
        self.assertEqual(content[1]["text"], "conversation_id: T-1")
        _, no_requests = self.call(stdout="No requests")
        self.assertEqual(len(no_requests), 2)

    def test_decisions_and_schema(self):
        decisions = [{"request": "Inspect tests?", "decision": "trimmed", "note": "Only unit tests"}]
        prompt, _ = self.call(model="terra", scout_decisions=decisions)
        self.assertTrue(prompt.startswith("Supervisor scout decisions:\ntrimmed: Inspect tests? -- Only unit tests\n\nDo work"))
        prop = mod.handle_tools_list(1)["result"]["tools"][0]["inputSchema"]["properties"]["scout_decisions"]
        self.assertEqual(prop["items"]["properties"]["decision"]["enum"], ["granted", "trimmed", "refused"])

    def test_ledger(self):
        payload = {"tool_name": "mcp__x__DelegateAgent", "tool_use_id": "1", "tool_input": {"prompt": "task"}}
        with mock.patch.object(host_ledger.ledger, "_now_iso", return_value="now"):
            base = host_ledger.dispatch_row(payload)
            unchanged = host_ledger.dispatch_row({**payload, "tool_response": {"content": [{"text": "answer"}]}})
            self.assertEqual(base, unchanged)
            data = {**payload, "tool_input": {**payload["tool_input"], "scout_decisions": [
                {"request": "x" * 100, "decision": "granted", "note": "private"}, {"request": 2}, None]},
                "tool_response": {"content": [{"text": "scout_requests (supervisor decides): [\"a\", \"b\"]"}]}}
            row = host_ledger.dispatch_row(data)
            self.assertEqual(row["scout_decisions"], [{"request": "x" * 80, "decision": "granted"}])
            self.assertEqual(row["scout_requests"], 2)
            data["tool_response"] = "scout_requests: [broken"
            self.assertEqual(host_ledger.dispatch_row(data)["scout_requests"], 0)


if __name__ == "__main__":
    unittest.main()
