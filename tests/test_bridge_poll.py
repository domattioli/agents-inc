"""skills/codex-bridge/scripts/poll.sh tells a finished, dead and running job apart on Linux and macOS.

Before the fix a Linux run failed in two ways: `stat -f` printed file-system text instead of a number, and
`pgrep -f` matched poll.sh itself, so a job that had ended still counted as alive. Temp files only.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

POLL = Path(__file__).resolve().parents[1] / "skills" / "codex-bridge" / "scripts" / "poll.sh"


@unittest.skipIf(os.name == "nt" or not shutil.which("pgrep"), "needs bash, pgrep and ps")
class PollTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.log, self.out = self.dir / "log", self.dir / "out"
        self.log.write_text("started\n", encoding="utf-8")
        self.out.write_text("", encoding="utf-8")
        self.job = f"poll-test-{uuid.uuid4().hex}"

    def start_job(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", self.job])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)

    def poll(self, *extra, env=None):
        proc = subprocess.run(["bash", str(POLL), "--pid-match", self.job, "--log", str(self.log), "--out", str(self.out),
                               "--interval", "1", "--max", "3", *extra],
                              capture_output=True, text=True, timeout=30, encoding="utf-8", env=env)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""), proc.stdout)
        return proc.stdout

    def test_running_job(self):
        self.start_job()
        self.assertRegex(self.poll("--once"), r"^RUNNING — alive, last growth \d+s ago\n$")

    def test_quiet_job(self):
        self.start_job()
        os.utime(self.log, (1, 1))
        self.assertRegex(self.poll("--once"), r"^QUIET — alive, no log growth \d+s\n$")

    def test_finished_job_with_output(self):
        self.out.write_text("answer", encoding="utf-8")
        self.assertEqual(self.poll("--once"), "DONE — process gone, 6 bytes of output\n")
        self.assertIn("DONE — 6 bytes of output", self.poll())

    def test_dead_job_without_output(self):
        self.assertEqual(self.poll("--once"), "DIED — process gone, no output\n")
        self.assertIn("DIED — no output", self.poll())

    def test_shell_that_starts_the_poller_is_not_the_job(self):
        line = f'bash "{POLL}" --once --pid-match {self.job} --log "{self.log}" --out "{self.out}"; true'
        proc = subprocess.run(["bash", "-c", line], capture_output=True, text=True, timeout=30, encoding="utf-8")
        self.assertEqual(proc.stdout, "DIED — process gone, no output\n", proc.stderr)

    def test_macos_stat_is_the_fallback(self):
        stub = self.dir / "bin" / "stat"
        stub.parent.mkdir()
        stub.write_text('#!/bin/sh\n[ "$1" = -f ] || { echo "stat: illegal option" >&2; exit 1; }\necho 42\n', encoding="utf-8")
        stub.chmod(0o755)
        env = {**os.environ, "PATH": f"{stub.parent}{os.pathsep}{os.environ['PATH']}"}
        self.assertEqual(self.poll("--once", env=env), "DONE — process gone, 42 bytes of output\n")


if __name__ == "__main__":
    unittest.main()
