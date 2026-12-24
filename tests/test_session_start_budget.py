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

from agents_inc.install import budget, bundle, doctor, hook, host_wiring, update_check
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
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8").stdout.strip()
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
        if os.name == "nt":  # Windows does not replace an open file: the old record stays whole, the next session asks
            self.assertEqual(json.loads((state / "update-check.json").read_text(encoding="utf-8"))["latest"], "1.0.0")
            self.assertEqual([p.name for p in state.iterdir()], ["update-check.json"])
            update_check.latest_version(state, now=1.0 + 2 * update_check.TTL_S, fetch=lambda t: "2.0.0")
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
        self.assertIn("could not test install, dispatch-path", text)

    def test_an_update_check_out_of_time_is_reported_unless_switched_off(self):
        class NoTime(budget.Budget):
            def call(self, probe, late=None): return late, False
        paths, said = InstallPaths.for_home(self.home), "update check did not finish"
        for value, expected in (("0", True), ("1", False)):
            with self.subTest(opt_out=value), mock.patch.object(hook, "Budget", NoTime), mock.patch.dict(os.environ, {update_check.OPT_OUT: value}):
                self.assertEqual(said in hook.session_start(paths, "codex"), expected)


# git that hangs on `status` (both process ids are written down) and says HEAD moved away from the installed commit.
HANGING_GIT = """#!/bin/sh
case "$4 $*" in
  "status "*) sleep 300 & echo "$$ $!" >> "$HOME/git.pids"; wait ;;
  "rev-parse "*HEAD^*) echo bbbb ;;
  "diff-tree "*) exit 1 ;;
esac
exit 0
"""


@unittest.skipIf(os.name == "nt", "requires a Unix shell executable fixture and process groups")
class SlowChecksTest(unittest.TestCase):
    """One slow check at a time, in this process. Only git starts a program, and it is a stub."""

    cli = HungClaudeTest.__dict__["cli"]

    @classmethod
    def setUpClass(cls):
        HungClaudeTest.setUpClass.__func__(cls)
        git = cls.bin / "git"
        git.write_text(HANGING_GIT, encoding="utf-8"); git.chmod(0o700)
        cls.paths = InstallPaths.for_home(cls.home)
        cls.release = json.loads(cls.paths.receipt.read_text(encoding="utf-8"))["release_hash"]

    def setUp(self):
        source = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, source)
        (source / ".git").mkdir()
        self.record(source, {"head": "aaaa", "clean": True, "release": self.release})
        env = {"HOME": str(self.home), "PATH": str(self.bin) + os.pathsep + "/usr/bin:/bin"}
        patches = (mock.patch.dict(os.environ, env),
                   mock.patch("agents_inc.install.dispatch._caller_sandbox_refusal", return_value=None))
        for patch in patches:
            patch.start(); self.addCleanup(patch.stop)

    def record(self, source, git):
        (self.paths.state / "source-checkout").write_text(str(source) + "\n", encoding="utf-8")
        record = self.paths.state / "source-git.json"
        if git is None: record.unlink(missing_ok=True)
        else: record.write_text(json.dumps(git), encoding="utf-8")

    def check(self, seconds=3.0, budget_type=budget.Budget):
        def run(argv, **kw):
            if argv[0] == "git": return budget.run_group(argv, **kw)
            return subprocess.CompletedProcess(argv, 0, "{}", "")
        started = time.monotonic()
        report = doctor.check_install(self.paths, budget=budget_type(seconds, run=run), which=lambda *a, **k: "/nowhere/claude",
                                      sandbox_probe=lambda: True, net_probe=lambda: True)
        self.assertLess(time.monotonic() - started, seconds + 2)
        return report, {item.name: item for item in report.items}

    def test_stale_install_is_still_said_when_git_status_hangs(self):
        pids = self.home / "git.pids"; pids.unlink(missing_ok=True)
        report, items = self.check()
        self.assertIn("INSTALL_STALE", report.warnings)
        self.assertEqual(items["install-match"].result, "warn")
        self.assertEqual(items["source-uncommitted"].tested, "not-tested")
        time.sleep(0.2)
        started = pids.read_text(encoding="utf-8").split()
        self.assertEqual([p for p in started if _alive(p)], [])

    def test_dispatch_path_is_the_first_check(self):
        class OneCheck(budget.Budget):
            ran = False
            def call(self, probe, late=None):
                if self.ran: return late, False
                self.ran = True
                return super().call(probe, late)
        _, items = self.check(budget_type=OneCheck)
        self.assertEqual((items["dispatch-path"].tested, items["dispatch-path"].result), ("now", "pass"))

    def test_a_slow_release_check_is_left_behind(self):
        with mock.patch.object(doctor, "verify_bundle", side_effect=lambda *a: time.sleep(8) or True):
            report, items = self.check(1.5)
        self.assertEqual((items["install"].tested, items["install"].required), ("not-tested", True))
        self.assertIn("install", report.untested)
        self.assertFalse(report.ready)
        self.assertNotIn("WB_RELEASE_UNTRUSTED", report.codes)

    def test_a_skipped_required_check_is_named_beside_a_failure(self):
        class NoTime(budget.Budget):
            def call(self, probe, late=None): return late, False
        with mock.patch.object(hook, "Budget", NoTime), mock.patch.object(doctor, "wiring_problems", return_value=["x"]):
            text = hook.session_start(self.paths, "codex")
        self.assertIn("WB_HOST_UNWIRED", text)
        self.assertRegex(text, r"Not tested at session start: [^.]*dispatch-path")
        self.assertRegex(text, r"Not tested at session start: (?:[^.]*, )?install,")

    def session_text(self, changed):
        """A whole session start in which nothing runs out of time; `changed` stands for the git comparison."""
        def run(argv, **kw): return subprocess.CompletedProcess(argv, 0, "{}", "")
        with mock.patch.object(hook, "Budget", lambda seconds: budget.Budget(seconds, run=run)), \
                mock.patch.object(doctor, "dispatch_path_probe", return_value=True), \
                mock.patch("agents_inc.install.dispatch.sandbox_available", return_value=True), \
                mock.patch.object(doctor.source_git, "bundle_changed_since", **changed), \
                mock.patch.object(doctor.source_git, "source_state", return_value={"head": "a", "clean": True}):
            return hook.session_start(self.paths, "codex")

    def test_a_session_with_nothing_skipped_names_no_skipped_check(self):
        self.assertNotIn("Not tested at session start", self.session_text({"return_value": False}))

    def test_a_git_failure_is_named_only_with_a_source_checkout(self):
        failed = {"side_effect": RuntimeError("git rev-parse failed (128)")}
        self.assertRegex(self.session_text(failed), r"Not tested at session start: [^.]*install-match, ?[^.]*mcp-duplicates|"
                                                    r"Not tested at session start: [^.]*mcp-duplicates, ?[^.]*install-match")
        (self.paths.state / "source-checkout").unlink()
        self.assertNotIn("Not tested at session start", self.session_text(failed))

    def test_an_unfinished_staging_leaves_no_folder(self):
        self.record(ROOT, None)  # no git record: the check stages the checkout to compare
        temp = Path(tempfile.mkdtemp()).resolve(); self.addCleanup(shutil.rmtree, temp, ignore_errors=True)
        other = temp / "agents-inc-stale-other"; other.mkdir()
        copy = shutil.copy2
        def slow(*args, **kw):
            time.sleep(0.05)
            return copy(*args, **kw)
        with mock.patch.object(tempfile, "tempdir", str(temp)), mock.patch.object(bundle.shutil, "copy2", slow):
            _, items = self.check(1.0)
            time.sleep(0.5)
            self.assertEqual(items["install-match"].tested, "not-tested")
            self.assertEqual(sorted(temp.glob("agents-inc-stale-*")), [other])


if __name__ == "__main__":
    unittest.main()
