"""#261: DelegateAgent saves each reply to a mode-0600 file outside the repository and returns its path."""
import importlib.util
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
MCP = ROOT / "skills/codex-bridge/mcp/codex_agent_mcp.py"


def load():
    spec = importlib.util.spec_from_file_location("codex_agent_mcp_261", MCP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ReplyFile(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.mod = load()

    def call(self, env):
        proc = mock.Mock(returncode=0)
        proc.communicate.return_value = ("the long answer\n", "CONVERSATION_ID=0199aaaa-bbbb\n")
        with mock.patch.object(self.mod, "token_preflight", return_value=""), \
             mock.patch.object(self.mod.subprocess, "Popen", return_value=proc), \
             mock.patch.dict(os.environ, env, clear=False):
            return self.mod.handle_tools_call(1, {"name": "DelegateAgent", "arguments": {"prompt": "x", "cwd": str(ROOT)}})["result"]

    def path_of(self, result):
        line = [c["text"] for c in result["content"] if c["text"].startswith("reply_file: ")]
        self.assertEqual(len(line), 1)
        return Path(line[0].split(": ", 1)[1])

    def test_default_dir_is_under_home_state_not_the_repo(self):
        home = Path(self.tmp.name)
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            os.environ.pop("AGENTS_INC_REPLY_DIR", None)
            result = self.call({"HOME": str(home)})
        path = self.path_of(result)
        self.assertEqual(path.parent, home / ".local/state/agents-inc/delegate-replies")
        self.assertEqual(path.read_text(encoding="utf-8"), "the long answer\n")
        self.assertIn("0199aaaa-bbbb", path.name)
        self.assertFalse(str(path).startswith(str(ROOT)))
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(result["content"][0]["text"], "the long answer\n")

    def test_each_reply_gets_its_own_file(self):
        env = {"AGENTS_INC_REPLY_DIR": self.tmp.name}
        a, b = self.path_of(self.call(env)), self.path_of(self.call(env))
        self.assertNotEqual(a, b)

    def test_write_failure_is_reported_not_raised(self):
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("x", encoding="utf-8")
        result = self.call({"AGENTS_INC_REPLY_DIR": str(blocker / "sub")})
        self.assertFalse(result.get("isError"))
        self.assertIn("reply_file: not saved", [c["text"] for c in result["content"]][-1])

    def test_conversation_id_is_sanitized_in_the_name(self):
        path = self.mod.save_reply("x", "../../evil", {"AGENTS_INC_REPLY_DIR": self.tmp.name})
        self.assertEqual(Path(path).parent, Path(self.tmp.name))
        self.assertNotIn("/", Path(path).name.replace(".md", ""))


if __name__ == "__main__":
    unittest.main()
