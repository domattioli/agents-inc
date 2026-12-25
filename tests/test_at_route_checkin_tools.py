"""Issue #257: the check-in card route runs its Claude call with every tool off.

A fake `claude` on PATH records its arguments, so no model runs and nothing leaves the machine.
"""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "skills" / "codex-bridge" / "scripts" / "at_route.sh"
READ_TOOLS = "Read,Grep,Glob"
FAKE_CLAUDE = '#!/bin/sh\nfor arg in "$@"; do printf \'%s\\0\' "$arg"; done >"$ARGV_FILE"\necho ANSWER\n'
FAKE_STATE = '#!/bin/sh\necho "repo: FACT-FROM-SCRIPT"\n'
TRANSCRIPT = {"type": "assistant", "message": {"content": [{"type": "text", "text": "RECENT-REPLY"}]}}


@unittest.skipIf(os.name == "nt", "at_route.sh is a bash hook")
@unittest.skipUnless(all(shutil.which(tool) for tool in ("bash", "jq", "perl")), "at_route.sh needs bash, jq and perl")
class CheckInToolsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, text in (("claude", FAKE_CLAUDE), ("state.sh", FAKE_STATE)):
            path = self.root / name
            path.write_text(text, encoding="utf-8")
            path.chmod(0o755)
        self.transcript = self.root / "session.jsonl"
        self.transcript.write_text(json.dumps(TRANSCRIPT) + "\n", encoding="utf-8")
        self.argv_file = self.root / "argv"

    def route(self, prompt):
        """Send one prompt event through the hook and return the arguments the fake `claude` received."""
        self.argv_file.unlink(missing_ok=True)
        event = {"prompt": prompt, "transcript_path": str(self.transcript), "session_id": "S1", "cwd": str(self.root)}
        clean = {k: v for k, v in os.environ.items() if not k.startswith("AT_ROUTE_")}
        clean.update(HOME=str(self.root), PATH=f"{self.root}{os.pathsep}{os.environ['PATH']}", ARGV_FILE=str(self.argv_file),
                     AT_ROUTE_LOG=str(self.root / "route.log"), AT_ROUTE_CHECKIN_SCRIPT=str(self.root / "state.sh"))
        self.result = subprocess.run(["bash", str(HOOK)], input=json.dumps(event), env=clean, text=True, encoding="utf-8",
                                     capture_output=True, timeout=60, check=False)
        self.assertTrue(self.argv_file.exists(), self.result.stderr)
        return self.argv_file.read_text(encoding="utf-8").split("\0")[:-1]

    @staticmethod
    def tools(argv):
        return argv[argv.index("--tools") + 1]

    def test_check_in_gets_no_tools(self):
        for prompt in ("@haiku /check-in", "@@haiku /check-in", "@haiku /check-in now please", "@opus /check-in"):
            with self.subTest(prompt=prompt):
                argv = self.route(prompt)
                self.assertEqual(self.tools(argv), "")
                self.assertIn("ANSWER", self.result.stdout + self.result.stderr)
                sent = "\n".join(argv)
                self.assertIn("FACT-FROM-SCRIPT", sent)
                self.assertIn("RECENT-REPLY", sent)
                self.assertIn("--strict-mcp-config", argv)

    def test_plain_question_keeps_the_three_read_tools(self):
        for alias in ("haiku", "sonnet", "opus", "fable"):
            with self.subTest(alias=alias):
                self.assertEqual(self.tools(self.route(f"@{alias} what does this flag do")), READ_TOOLS)

    def test_near_miss_prompts_are_not_check_ins(self):
        for question in ("/check-inbox", "/check-ins", "/check", "check-in", "please run /check-in", "/check-in: status"):
            with self.subTest(question=question):
                argv = self.route(f"@haiku {question}")
                self.assertEqual(self.tools(argv), READ_TOOLS)
                self.assertIn(question, argv)
                self.assertNotIn("FACT-FROM-SCRIPT", "\n".join(argv))

    def test_check_in_without_the_fact_script_stays_a_plain_question(self):
        (self.root / "state.sh").unlink()
        argv = self.route("@haiku /check-in")
        self.assertEqual(self.tools(argv), READ_TOOLS)
        self.assertIn("/check-in", argv)


if __name__ == "__main__":
    unittest.main()
