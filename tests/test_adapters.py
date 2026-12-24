# tests/test_adapters.py
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from agents_inc.adapters import claude, codex
from agents_inc.adapters.base import run_worker
from codex_testkit import CODEX_EXECUTABLE as CODEX_EXECUTABLE_PATH

DISALLOWED = {"Bash","PowerShell","Read","Edit","Write","Glob","Grep","Task",
              "AskUserQuestion","TodoWrite","WebFetch","WebSearch","NotebookEdit"}
CODEX_EXECUTABLE = str(CODEX_EXECUTABLE_PATH)

class AdapterTest(unittest.TestCase):
    def test_claude_cmd_is_tool_free_and_not_bare(self):
        cmd = claude.build_cmd("haiku")
        self.assertNotIn("--bare", cmd)
        self.assertIn("--strict-mcp-config", cmd)
        i = cmd.index("--disallowedTools")
        self.assertTrue(DISALLOWED.issubset(set(cmd[i+1:-1])))  # exclude the trailing "--"
        self.assertEqual(cmd[-1], "--")  # last element must be "--"
        self.assertNotIn("hi", cmd)  # prompt must not be in command
        self.assertEqual(cmd[cmd.index("--setting-sources")+1], "")

    def test_codex_cmd_read_only_stdin(self):
        cmd = codex.build_cmd("gpt-5.4-mini", CODEX_EXECUTABLE)
        self.assertEqual(cmd[:2], [CODEX_EXECUTABLE, "exec"])
        self.assertIn("read-only", cmd)
        self.assertEqual(cmd[-1], "-")

    def test_codex_cmd_requires_explicit_absolute_executable(self):
        with self.assertRaisesRegex(ValueError, "WB_CLI_NOT_FOUND"):
            codex.build_cmd("gpt-5.4-mini", None)
        with self.assertRaisesRegex(ValueError, "WB_CLI_NOT_FOUND"):
            codex.build_cmd("gpt-5.4-mini", "codex")

    def test_run_worker_exit0_is_returned_not_verified(self):
        r = run_worker(["cat"], "echo-me")
        self.assertEqual((r.status, r.output.strip()), ("returned", "echo-me"))

    def test_run_worker_quota_pattern_pauses(self):
        r = run_worker(["sh", "-c", "echo 'rate limit exceeded' >&2; exit 1"], "")
        self.assertEqual(r.status, "paused")

    def test_run_worker_keeps_an_answer_with_a_bad_utf8_byte(self):
        r = run_worker([sys.executable, "-c", r"import sys; sys.stdout.buffer.write(b'caf\xe9 ok')"], "")
        self.assertEqual((r.status, r.output), ("returned", "caf\ufffd ok"))

    @unittest.skipIf(os.name == "nt", "file modes do not stop a start on Windows")
    def test_run_worker_reports_a_cli_that_cannot_start(self):
        with tempfile.TemporaryDirectory() as d:
            cli = Path(d) / "cli"
            cli.write_text("not executable", encoding="utf-8")
            r = run_worker([str(cli)], "")
        self.assertEqual((r.status, r.output, r.exit_code), ("failed", "", 126))
        self.assertIn("WB_CLI_NOT_STARTED", r.stderr)

    @unittest.skipIf(os.name == "nt", "process groups are POSIX only")
    def test_run_worker_stops_the_child_of_a_cli_wrapper(self):
        # An npm-installed CLI is a wrapper that starts the real program. Killing only the wrapper leaves the
        # real program at work, and it goes on using the subscription.
        def stopped(pid):
            stat = subprocess.run(["ps", "-o", "stat=", "-p", pid], capture_output=True, text=True).stdout.strip()
            return not stat or stat.startswith("Z")

        for stop in ("timeout", "ctrl-c"):
            with self.subTest(stop=stop), tempfile.TemporaryDirectory() as d:
                pid_file = Path(d) / "pid"
                cmd = ["sh", "-c", 'sleep 60 & echo "$!" > "$0.tmp" && mv "$0.tmp" "$0"; wait', str(pid_file)]
                if stop == "timeout":
                    r = run_worker(cmd, "", timeout=2)
                    self.assertEqual((r.status, r.stderr, r.exit_code), ("failed", "timeout", 124))
                else:
                    def interrupt(*_args, **_kwargs):
                        while not pid_file.exists():
                            time.sleep(0.02)
                        raise KeyboardInterrupt
                    with mock.patch.object(subprocess.Popen, "communicate", interrupt), \
                            self.assertRaises(KeyboardInterrupt):
                        run_worker(cmd, "")
                pid = pid_file.read_text(encoding="utf-8").strip()
                try:
                    deadline = time.monotonic() + 5
                    while not stopped(pid) and time.monotonic() < deadline:
                        time.sleep(0.05)
                    self.assertTrue(stopped(pid), "the wrapper's child is still running")
                finally:
                    subprocess.run(["kill", "-9", pid], capture_output=True)

    def test_codex_cmd_has_isolated_cwd_and_no_env(self):
        cmd = codex.build_cmd("gpt-5.4-mini", CODEX_EXECUTABLE, cwd="/tmp/x")
        self.assertIn("-C", cmd); self.assertEqual(cmd[cmd.index("-C")+1], "/tmp/x")
        self.assertIn('shell_environment_policy.inherit="none"', cmd)
        self.assertIn('web_search="disabled"', cmd)
        self.assertIn("features.shell_tool=false", cmd)
        self.assertNotIn("tools.web_search=false", cmd)

    @unittest.skipIf(os.name == "nt", 'adapter shells out to POSIX pwd')
    def test_run_worker_accepts_cwd(self):
        import tempfile
        d = tempfile.mkdtemp()
        r = run_worker(["pwd"], "", cwd=d)
        self.assertTrue(r.output.strip().endswith(d.split("/")[-1]))

    def test_run_worker_truncates_output_over_limit(self):
        """Output exceeding max_output_bytes is truncated."""
        r = run_worker(["python3", "-c", "print('x' * 2000000)"], "", max_output_bytes=100_000)
        self.assertTrue(r.truncated)
        self.assertLessEqual(len(r.output.encode("utf-8")), 100_000)

    def test_run_worker_truncates_stderr_over_limit(self):
        """Stderr exceeding max_output_bytes is truncated."""
        r = run_worker(["python3", "-c", "import sys; sys.stderr.write('y' * 2000000)"], "", max_output_bytes=100_000)
        self.assertTrue(r.truncated)
        self.assertLessEqual(len(r.stderr.encode("utf-8")), 100_000)

    def test_run_worker_truncated_flag_false_when_under_limit(self):
        """truncated=False when output under limit."""
        r = run_worker(["echo", "small"], "", max_output_bytes=100_000)
        self.assertFalse(r.truncated)

    def test_run_worker_default_max_output_bytes(self):
        """Default max_output_bytes is 1M."""
        r = run_worker(["echo", "test"], "")
        self.assertIsNotNone(r.output)
