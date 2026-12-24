"""Issue #267, second symptom: the SessionStart hook ends before the hosts stop it.

Claude Code and Codex stop the hook after 10 s and drop its text. It used to run `claude mcp list`, which starts every MCP
server of the user and waits 30 s for one that never answers."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
os.environ.setdefault("AGENTS_INC_NO_UPDATE_CHECK", "1")  # no PyPI request from tests

from agents_inc.install import budget, hook, host_wiring, update_check
from agents_inc.install.paths import InstallPaths

ROOT = Path(__file__).resolve().parent.parent
# Every command hangs, and the child it started would live on: both process ids are written down.
HANGING_CLAUDE = """#!/bin/sh
sleep 300 &
echo "$$ $! $*" >> "$HOME/claude.pids"
wait
"""


class Clock:
    def __init__(self): self.now = 100.0
    def __call__(self): return self.now


def _alive(pid):
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class BudgetTest(unittest.TestCase):
    def test_hung_checks_share_one_budget_and_never_finish(self):
        clock, asked = Clock(), []
        def hang(argv, *, timeout, **_):
            asked.append(timeout)
            clock.now += timeout
            raise subprocess.TimeoutExpired(argv, timeout)
        b = budget.Budget(6.0, clock, hang)
        def probe():
            try: b.run(["x"], timeout=60)
            except subprocess.TimeoutExpired: pass  # a check may swallow the timeout and answer as if all is well
            return "healthy"
        for _ in range(12): self.assertEqual(b.call(probe, "late"), ("late", False))
        self.assertEqual(asked[:3], [3.0, 1.5, 0.75])
        self.assertLessEqual(clock.now - 100.0, 6.0)

    def test_a_check_keeps_its_own_shorter_timeout_and_its_error(self):
        b = budget.Budget(6.0, Clock(), lambda argv, *, timeout, **_: timeout)
        self.assertEqual(b.call(lambda: b.run(["x"], timeout=1)), (1, True))
        with self.assertRaises(KeyError): b.call(lambda: {}["missing"])

    def test_a_check_that_cannot_be_interrupted_is_left_behind(self):
        b = budget.Budget(0.4)
        started = time.monotonic()
        self.assertEqual(b.call(lambda: time.sleep(30), "late"), ("late", False))
        self.assertLess(time.monotonic() - started, 5)

    def test_the_budget_leaves_room_inside_the_registered_timeout(self):
        paths = InstallPaths.for_home(Path(tempfile.gettempdir()).resolve() / "no-home")
        for host in host_wiring.HOSTS:
            if not host.hooks_file: continue
            for group in host_wiring.add_hooks({}, paths, host)["hooks"]["SessionStart"]:
                self.assertLessEqual(hook.SESSION_START_BUDGET_S + budget.KILL_S + 3, group["hooks"][0]["timeout"], host.name)


class UpdateRecordTest(unittest.TestCase):
    def test_a_session_that_reads_the_record_keeps_a_whole_one(self):
        state = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, state)
        update_check.latest_version(state, now=1.0, fetch=lambda t: "1.0.0")
        with (state / "update-check.json").open(encoding="utf-8") as reader:
            update_check.latest_version(state, now=1.0 + 2 * update_check.TTL_S, fetch=lambda t: "2.0.0")
            self.assertEqual(json.loads(reader.read())["latest"], "1.0.0")
        self.assertEqual(update_check.latest_version(state, now=2.0 + 2 * update_check.TTL_S, fetch=None), "2.0.0")
        self.assertEqual([p.name for p in state.iterdir()], ["update-check.json"])


@unittest.skipIf(os.name == "nt", "requires a Unix shell executable fixture and process groups")
class HungClaudeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = Path(tempfile.mkdtemp()).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.home, ignore_errors=True)
        cls.bin = cls.home / "fakebin"; cls.bin.mkdir()
        claude = cls.bin / "claude"
        claude.write_text(HANGING_CLAUDE, encoding="utf-8"); claude.chmod(0o700)
        for host in (".claude", ".codex"): (cls.home / host).mkdir()
        done = cls.cli("install", "--source", str(ROOT), "--without-codex", "--yes", "--no-mod")
        assert done.returncode == 0, done.stderr

    @classmethod
    def cli(cls, *argv):
        env = dict(os.environ, HOME=str(cls.home), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1",
                   PATH=str(cls.bin) + os.pathsep + "/usr/bin:/bin")
        return subprocess.run([sys.executable, "-m", "agents_inc.install.cli", *argv], cwd=cls.home, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8", timeout=120)

    def _text(self, host, out):
        return json.loads(out)["hookSpecificOutput"]["additionalContext"] if host == "claude" else out

    def test_real_hook_ends_in_time_and_leaves_no_process(self):
        for host in ("claude", "codex"):
            with self.subTest(host=host):
                pids = self.home / "claude.pids"; pids.unlink(missing_ok=True)
                started = time.monotonic()
                done = self.cli("hook", "session-start", "--host", host)
                took = time.monotonic() - started
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertLess(took, 10, "the hosts stop the hook after 10 s")
                text = self._text(host, done.stdout)
                self.assertTrue(text.startswith("agents-inc is installed"), text)
                self.assertRegex(text, r"Not tested at session start: claude-login, .*mod-version, mcp-duplicates")
                calls = [line.split(" ", 2) for line in pids.read_text(encoding="utf-8").splitlines()]
                self.assertEqual([c[2] for c in calls], ["auth status", "plugin list"])  # never `mcp list`
                self.assertEqual([p for c in calls for p in c[:2] if _alive(p)], [])

    def test_fake_clock_run_reports_every_check_that_did_not_finish(self):
        clock, calls = Clock(), []
        def hang(argv, *, timeout, **_):
            calls.append(argv); clock.now += timeout
            raise subprocess.TimeoutExpired(argv, timeout)
        paths = InstallPaths.for_home(self.home)
        for host in ("claude", "codex"):
            clock.now, calls[:] = 100.0, []
            with mock.patch.object(hook, "Budget", lambda seconds: budget.Budget(seconds, clock, hang)), \
                    mock.patch("agents_inc.install.doctor.dispatch_path_probe", return_value=True), \
                    mock.patch.dict(os.environ, {"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "")}):
                text = self._text(host, hook.session_start(paths, host))
            with self.subTest(host=host):
                self.assertLessEqual(clock.now - 100.0, hook.SESSION_START_BUDGET_S)
                self.assertFalse([c for c in calls if "mcp" in c])
                for name in ("claude-login", "mod-version", "mcp-duplicates", "dispatch-child"): self.assertIn(name, text)

    def test_a_required_check_out_of_time_is_not_ready(self):
        real = budget.Budget
        class NoTime(real):
            def call(self, probe, late=None): return late, False
        with mock.patch.object(hook, "Budget", NoTime), mock.patch.dict(os.environ, {"PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", "")}):
            text = hook.session_start(InstallPaths.for_home(self.home), "codex")
        self.assertNotIn("doctor: READY", text)
        self.assertIn("could not test dispatch-path", text)

    def test_an_update_check_out_of_time_is_reported_unless_switched_off(self):
        class NoTime(budget.Budget):
            def call(self, probe, late=None): return late, False
        paths, said = InstallPaths.for_home(self.home), "update check did not finish"
        for value, expected in (("0", True), ("1", False)):
            with self.subTest(opt_out=value), mock.patch.object(hook, "Budget", NoTime), mock.patch.dict(os.environ, {update_check.OPT_OUT: value}):
                self.assertEqual(said in hook.session_start(paths, "codex"), expected)


if __name__ == "__main__":
    unittest.main()
