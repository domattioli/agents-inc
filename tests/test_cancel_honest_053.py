"""Spec 053 US3: `dispatch --cancel` says what it proved. Leader identity and group liveness are separate; success is
printed only when the group is confirmed gone; denied and unknown exit 1. Real process groups in temp dirs."""
from __future__ import annotations
import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import dispatch, live_events
from tests.test_dispatch_grants import setUpModule, tearDownModule  # noqa: F401
from tests.test_dispatch_verdicts import VerdictBase


def _run(run_dir: Path) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = dispatch.cancel_run(run_dir)
    return code, out.getvalue().strip()


@unittest.skipIf(os.name == "nt", "process groups are POSIX-only")
class CancelHonestTest(unittest.TestCase):
    def setUp(self):
        if not dispatch._process_start(os.getpid()):
            self.skipTest("ps unavailable here")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.procs: list = []
        self.addCleanup(self._reap)
        self.waits = [mock.patch.object(dispatch, "CANCEL_GRACE_S", 0.3), mock.patch.object(dispatch, "CANCEL_KILL_WAIT_S", 0.3)]
        for p in self.waits:
            p.start()
            self.addCleanup(p.stop)

    def _reap(self):
        for proc in self.procs:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(Exception):
                proc.wait(timeout=5)

    def _leader(self, script="sleep 60") -> subprocess.Popen:
        proc = subprocess.Popen(["sh", "-c", script], start_new_session=True, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.procs.append(proc)
        time.sleep(0.2)
        return proc

    def _record(self, pgid, start, **extra):
        (self.dir / "run.json").write_text(json.dumps({"run_id": "r", "model": "m", "outcome": None,
                                                       "delegate_pgid": pgid, "delegate_start": start, **extra}), encoding="utf-8")

    def _signals_sent(self, killpg):
        return [c for c in killpg.call_args_list if c.args[1] != 0]

    def test_live_leader_is_stopped_and_confirmed(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid))
        threading_reaper = lambda: proc.wait(timeout=5)  # noqa: E731 - reap so the group is truly gone
        with mock.patch.object(dispatch.os, "killpg", wraps=os.killpg):
            import threading
            t = threading.Thread(target=threading_reaper, daemon=True)
            t.start()
            code, line = _run(self.dir)
            t.join(5)
        self.assertEqual((code, line), (0, f"cancelled group {proc.pid}"))

    def test_sigkill_path_says_killed(self):
        proc = self._leader("trap '' TERM; sleep 60")
        self._record(proc.pid, dispatch._process_start(proc.pid))
        import threading
        t = threading.Thread(target=lambda: proc.wait(timeout=10), daemon=True)
        t.start()
        code, line = _run(self.dir)
        t.join(5)
        self.assertEqual((code, line), (0, f"cancelled group {proc.pid} (killed)"))

    def test_permission_error_with_live_leader_is_denied(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid))

        def killpg(pgid, sig):
            if sig != 0:
                raise PermissionError
        with mock.patch.object(dispatch.os, "killpg", side_effect=killpg):
            code, line = _run(self.dir)
        self.assertEqual((code, line), (1, f"cancel-denied group {proc.pid}"))

    def test_zombie_leader_after_permission_error_keeps_waiting_then_unknown(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid))

        def killpg(pgid, sig):
            if sig != 0:
                raise PermissionError
        with mock.patch.object(dispatch.os, "killpg", side_effect=killpg), \
                mock.patch.object(dispatch, "_process_zombie", return_value=True):
            code, line = _run(self.dir)
        self.assertEqual((code, line), (1, f"cancel-unknown group {proc.pid}"))

    def test_leader_gone_but_child_survives_is_unknown_and_sends_no_signal(self):
        proc = self._leader("sleep 60 & exit 0")
        started = dispatch._process_start(proc.pid) or "Thu Jan  1 00:00:00 2026"
        proc.wait(timeout=5)  # the leader is reaped; its child keeps the group alive
        self._record(proc.pid, started)
        with mock.patch.object(dispatch.os, "killpg", wraps=os.killpg) as killpg:
            code, line = _run(self.dir)
        self.assertEqual((code, line), (1, f"cancel-unknown group {proc.pid}"))
        self.assertEqual(self._signals_sent(killpg), [])
        os.killpg(proc.pid, 0)  # the survivor is still there

    def test_other_start_time_with_live_group_is_unknown_no_signal(self):
        proc = self._leader()
        self._record(proc.pid, "Mon Jan  1 00:00:00 2001")
        with mock.patch.object(dispatch.os, "killpg", wraps=os.killpg) as killpg:
            code, line = _run(self.dir)
        self.assertEqual((code, line), (1, f"cancel-unknown group {proc.pid}"))
        self.assertEqual(self._signals_sent(killpg), [])

    def test_unreadable_ps_is_unknown_no_signal(self):
        proc = self._leader()
        for recorded in (dispatch._process_start(proc.pid), ""):
            self._record(proc.pid, recorded)
            with mock.patch.object(dispatch, "_process_start", return_value=""), \
                    mock.patch.object(dispatch.os, "killpg", wraps=os.killpg) as killpg:
                code, line = _run(self.dir)
            self.assertEqual((code, line), (1, f"cancel-unknown group {proc.pid}"))
            self.assertEqual(self._signals_sent(killpg), [])

    def test_empty_recorded_start_with_live_group_is_unknown(self):
        proc = self._leader()
        self._record(proc.pid, "")
        self.assertEqual(_run(self.dir), (1, f"cancel-unknown group {proc.pid}"))

    def test_leader_and_group_gone_is_nothing_to_cancel(self):
        proc = self._leader("exit 0")
        started = dispatch._process_start(proc.pid) or "Thu Jan  1 00:00:00 2026"
        proc.wait(timeout=5)
        self._record(proc.pid, started)
        self.assertEqual(_run(self.dir), (0, "nothing to cancel"))

    def test_group_not_confirmed_gone_after_sigkill_is_unknown(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid))
        with mock.patch.object(dispatch.os, "killpg", side_effect=lambda pgid, sig: None):
            code, line = _run(self.dir)
        self.assertEqual((code, line), (1, f"cancel-unknown group {proc.pid}"))

    def test_run_with_an_outcome_or_no_group_is_nothing_to_cancel(self):
        self._record(None, None, outcome="green")
        self.assertEqual(_run(self.dir), (0, "nothing to cancel"))
        (self.dir / "run.json").write_text("{}", encoding="utf-8")
        self.assertEqual(_run(self.dir), (0, "nothing to cancel"))

    def test_process_start_values(self):
        self.assertTrue(dispatch._process_start(os.getpid()))
        gone = subprocess.Popen(["true"])
        gone.wait()
        self.assertIsNone(dispatch._process_start(gone.pid))
        with mock.patch.object(dispatch.subprocess, "run", side_effect=OSError):
            self.assertEqual(dispatch._process_start(os.getpid()), "")

    def test_run_record_is_marked_cancelled_only_on_confirmed_absence(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid))
        out = io.StringIO()
        with mock.patch.object(dispatch, "CANCEL_KILL_WAIT_S", 0.2), contextlib.redirect_stdout(out):
            dispatch._mark_cancelled(self.dir, "r", "m")
        self.assertIn(f"cancel-unknown group {proc.pid}", out.getvalue())
        self.assertIsNone(json.loads((self.dir / "run.json").read_text(encoding="utf-8"))["outcome"])
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(timeout=5)
        with contextlib.redirect_stdout(io.StringIO()):
            dispatch._mark_cancelled(self.dir, "r", "m")
        self.assertEqual(json.loads((self.dir / "run.json").read_text(encoding="utf-8"))["outcome"], "cancelled")

    def test_live_resume_with_older_outcome_is_cancellable_and_keeps_it(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid), outcome="red", active_turn=1)
        import threading
        threading.Thread(target=lambda: proc.wait(timeout=10), daemon=True).start()
        code, line = _run(self.dir)
        self.assertEqual((code, line), (0, f"cancelled group {proc.pid}"))
        spec = json.loads((self.dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((spec["outcome"], spec["active_turn"]), ("red", 1))

    def test_stale_active_turn_with_group_gone_is_nothing_to_cancel(self):
        proc = self._leader("exit 0")
        started = dispatch._process_start(proc.pid) or "Thu Jan  1 00:00:00 2026"
        proc.wait(timeout=5)
        self._record(proc.pid, started, outcome="red", active_turn=1)
        self.assertEqual(_run(self.dir), (0, "nothing to cancel"))

    def test_stale_active_turn_with_another_leader_is_unknown(self):
        proc = self._leader()
        self._record(proc.pid, "Mon Jan  1 00:00:00 2001", outcome="red", active_turn=1)
        self.assertEqual(_run(self.dir), (1, f"cancel-unknown group {proc.pid}"))

    def test_leader_replaced_before_sigkill_is_unknown(self):
        proc = self._leader("trap '' TERM; sleep 60")
        started = dispatch._process_start(proc.pid)
        self._record(proc.pid, started)
        starts = iter([started, "Mon Jan  1 00:00:00 2001"])
        with mock.patch.object(dispatch, "_process_start", side_effect=lambda pid: next(starts)), \
                mock.patch.object(dispatch.os, "killpg", wraps=os.killpg) as killpg:
            code, line = _run(self.dir)
        self.assertEqual((code, line), (1, f"cancel-unknown group {proc.pid}"))
        self.assertNotIn(signal.SIGKILL, [c.args[1] for c in killpg.call_args_list])

    def test_d3_without_killpg_behaves_as_before(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid))
        with mock.patch.object(dispatch.os, "killpg"):
            del dispatch.os.killpg
            self.assertEqual(_run(self.dir), (0, "nothing to cancel"))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(dispatch._mark_cancelled(self.dir, "r", "m"))
        self.assertEqual(json.loads((self.dir / "run.json").read_text(encoding="utf-8"))["outcome"], "cancelled")

    def test_d6_permission_error_with_changed_leader_is_unknown_not_denied(self):
        proc = self._leader()
        started = dispatch._process_start(proc.pid)
        self._record(proc.pid, started)
        starts = iter([started, "Mon Jan  1 00:00:00 2001"])

        def killpg(pgid, sig):
            if sig != 0:
                raise PermissionError
        with mock.patch.object(dispatch.os, "killpg", side_effect=killpg), \
                mock.patch.object(dispatch, "_process_start", side_effect=lambda pid: next(starts)), \
                mock.patch.object(dispatch, "_process_zombie", return_value=False):
            self.assertEqual(_run(self.dir), (1, f"cancel-unknown group {proc.pid}"))

    def test_d4_proven_end_finalizes_run_json(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid))
        import threading
        threading.Thread(target=lambda: proc.wait(timeout=10), daemon=True).start()
        self.assertEqual(_run(self.dir)[0], 0)
        self.assertEqual(json.loads((self.dir / "run.json").read_text(encoding="utf-8"))["outcome"], "cancelled")

    def test_d4_unproven_cancel_writes_return_row_reason_unknown(self):
        proc = self._leader()
        self._record(proc.pid, dispatch._process_start(proc.pid), run_id="r", kind="claude", model="sonnet")
        rows = []
        with mock.patch.object(dispatch, "CANCEL_KILL_WAIT_S", 0.2), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(dispatch, "_record_ledger_return",
                                  side_effect=lambda row, code=None: rows.append(dict(row)) or row.update(ledger_returned=True)):
            self.assertFalse(dispatch._mark_cancelled(self.dir, "r", "sonnet"))
        self.assertEqual([(r["outcome"], r["reason"]) for r in rows], [("cancelled", "cancel-unknown")])
        self.assertIsNone(json.loads((self.dir / "run.json").read_text(encoding="utf-8"))["outcome"])


# A stand-in for a PID 1 that never reaps: it takes over the orphans of argv[1] (PR_SET_CHILD_SUBREAPER) and waits for none.
_NEVER_REAPS = """
import ctypes, subprocess, sys
assert ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0) == 0
leader = subprocess.Popen(["sh", "-c", sys.argv[1]], start_new_session=True, stdout=subprocess.DEVNULL)
print(leader.pid, flush=True)  # the name keeps the object: its finalizer would reap the leader
sys.stdin.read()
"""
# The main thread ends and a second thread runs on: the kernel shows the process in state Z although it is alive.
_MAIN_THREAD_ENDED = """
import ctypes, threading, time
threading.Thread(target=time.sleep, args=(60,)).start()
ctypes.CDLL(None).pthread_exit(None)
"""


@unittest.skipUnless(sys.platform == "linux" and os.path.exists("/proc/self/stat"), "zombies are read from the Linux /proc")
class ZombieGroupTest(unittest.TestCase):
    """killpg(pgid, 0) succeeds for a group of zombies. The cancel worked, so it must not be reported as unknown."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for name in ("CANCEL_GRACE_S", "CANCEL_KILL_WAIT_S"):
            p = mock.patch.object(dispatch, name, 0.3)
            p.start()
            self.addCleanup(p.stop)

    def _group(self, script: str) -> int:
        parent = subprocess.Popen([sys.executable, "-c", _NEVER_REAPS, script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  text=True, encoding="utf-8")
        pgid = int(parent.stdout.readline())

        def end():
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(pgid, signal.SIGKILL)
            parent.communicate(timeout=10)
        self.addCleanup(end)
        return pgid

    def _wait(self, ready) -> None:
        deadline = time.monotonic() + 10
        while not ready():
            self.assertLess(time.monotonic(), deadline, "the process group did not reach the wanted state")
            time.sleep(0.02)

    @staticmethod
    def _states(pgid: int) -> str:
        """The state letters of the group's members, sorted."""
        out = subprocess.run(["ps", "-eo", "pgid=,stat="], capture_output=True, text=True, encoding="utf-8",
                             check=True).stdout
        return "".join(sorted(ln.split()[1][0] for ln in out.splitlines() if ln.split()[0] == str(pgid)))

    def _record(self, pgid: int) -> None:
        (self.dir / "run.json").write_text(json.dumps({"run_id": "r", "model": "m", "outcome": None, "delegate_pgid": pgid,
                                                       "delegate_start": dispatch._process_start(pgid)}), encoding="utf-8")

    def test_cancel_of_a_group_nobody_reaps_is_confirmed_and_closes_run_json(self):
        pgid = self._group("sleep 60 & sleep 60 & wait")
        self._wait(lambda: len(self._states(pgid)) == 3)
        self._record(pgid)
        self.assertEqual(_run(self.dir), (0, f"cancelled group {pgid}"))
        self.assertEqual(self._states(pgid), "ZZZ")
        spec = json.loads((self.dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((spec["outcome"], spec["rc"]), ("cancelled", 130))

    def test_a_live_member_beside_a_zombie_leader_keeps_the_group(self):
        pgid = self._group("sleep 60 & exit 0")
        self._wait(lambda: "Z" in self._states(pgid))
        self.assertEqual(len(self._states(pgid)), 2)
        self.assertFalse(dispatch._group_gone(pgid, 0.2))
        self._record(pgid)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(dispatch._mark_cancelled(self.dir, "r", "m"))
        self.assertIsNone(json.loads((self.dir / "run.json").read_text(encoding="utf-8"))["outcome"])

    def test_a_process_whose_main_thread_ended_is_alive(self):
        (self.dir / "p.py").write_text(_MAIN_THREAD_ENDED, encoding="utf-8")
        pgid = self._group(f"exec {sys.executable} {self.dir / 'p.py'}")
        self._wait(lambda: self._states(pgid) == "Z")
        self.assertFalse(dispatch._group_gone(pgid, 0.2))

    def test_a_child_forked_during_the_first_scan_keeps_the_group(self):
        pgid = self._group("exit 0")
        self._wait(lambda: self._states(pgid) == "Z")
        with mock.patch.object(dispatch, "_zombie_group", side_effect=[frozenset({pgid}), frozenset()]):
            self.assertFalse(dispatch._group_gone(pgid))
        self.assertTrue(dispatch._group_gone(pgid))

    def test_a_proc_that_cannot_answer_proves_nothing(self):
        proc = self.dir / "proc"
        (proc / "77").mkdir(parents=True)
        (proc / str(os.getpid())).mkdir()
        (proc / "self").symlink_to(str(os.getpid()))
        (proc / "self/stat").write_text("1 (a) b) S 1 1 1 " + "0 " * 13 + "1 0\n", encoding="utf-8")
        stat, mounts = proc / "77/stat", proc / "self/mounts"
        stat.write_text("77 (sh) x) Z 1 77 77 " + "0 " * 13 + "1 0\n", encoding="utf-8")
        mounts.write_text(f"proc {proc} proc rw,relatime 0 0\n", encoding="utf-8")
        self.assertEqual(dispatch._zombie_group(77, proc), {77})
        self.assertEqual(dispatch._zombie_group(78, proc), frozenset())  # no member found
        for hidden in ("hidepid=invisible", "hidepid=1"):
            mounts.write_text(f"proc {proc} proc rw,{hidden} 0 0\n", encoding="utf-8")
            self.assertEqual(dispatch._zombie_group(77, proc), frozenset())
        mounts.write_text(f"proc {proc} proc rw 0 0\n", encoding="utf-8")
        (proc / "78").mkdir()
        (proc / "78/stat").mkdir()  # reading it raises an OSError that is not "no such process", also for root
        self.assertEqual(dispatch._zombie_group(77, proc), frozenset())
        (proc / "78/stat").rmdir()
        (proc / "77/mounts").write_text(mounts.read_text(encoding="utf-8"), encoding="utf-8")
        (proc / "self").unlink()
        (proc / "self").symlink_to("77")  # the /proc of another PID namespace
        self.assertEqual(dispatch._zombie_group(77, proc), frozenset())
        self.assertEqual(dispatch._zombie_group(77, self.dir / "none"), frozenset())  # macOS has no /proc


@unittest.skipIf(os.name == "nt", "process groups are POSIX-only")
class RunCancelTest(VerdictBase):
    def setUp(self):
        super().setUp()
        if not dispatch._process_start(os.getpid()):
            self.skipTest("ps unavailable here")
        self.procs: list = []
        self.addCleanup(lambda: [self._kill(p) for p in self.procs])
        for name in ("CANCEL_GRACE_S", "CANCEL_KILL_WAIT_S"):
            p = mock.patch.object(dispatch, name, 0.3)
            p.start()
            self.addCleanup(p.stop)
        sb = mock.patch.object(dispatch, "sandbox_available", return_value=True)
        sb.start()
        self.addCleanup(sb.stop)

    @staticmethod
    def _kill(proc):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            proc.wait(timeout=5)

    def _group(self, script="sleep 60 & wait"):
        proc = subprocess.Popen(["sh", "-c", script], start_new_session=True, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.procs.append(proc)
        time.sleep(0.2)
        return proc

    def _first_run(self):
        self._go([{"argv": [sys.executable, "-c", "pass"]}])
        return self._run_dir()

    def _resume_with(self, run_dir, fake):
        with mock.patch.object(dispatch, "launch", side_effect=fake):
            return self._main("--resume", str(run_dir), "--message", "again")

    def test_d1_resume_cancel_with_a_live_group_keeps_the_old_outcome(self):
        run_dir = self._first_run()
        before = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["outcome"]
        group = self._group()

        def fake(*a, **kw):
            live_events.CHILD_START(group.pid)  # the resume records its child like a first run
            os.kill(os.getpid(), signal.SIGTERM)  # a real signal; only the leader would be reaped by launch()
        rc, out, _ = self._resume_with(run_dir, fake)
        spec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rc, 130)
        self.assertIn(f"cancel-unknown group {group.pid}", out)
        self.assertNotIn(" cancelled", out)
        self.assertEqual(spec["outcome"], before)
        self.assertEqual(spec["delegate_pgid"], group.pid)

    def test_d1_resume_cancel_with_the_group_gone_is_cancelled(self):
        run_dir = self._first_run()
        group = self._group("exit 0")
        group.wait(timeout=5)

        def fake(*a, **kw):
            live_events.CHILD_START(group.pid)
            os.kill(os.getpid(), signal.SIGTERM)
        rc, out, _ = self._resume_with(run_dir, fake)
        self.assertEqual(rc, 130)
        self.assertIn("cancelled", out)
        self.assertEqual(json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["outcome"], "cancelled")

    def test_d4_real_signal_with_a_surviving_group_member_leaves_outcome_unset(self):
        group = self._group()

        def fake(*a, **kw):
            live_events.CHILD_START(group.pid)
            os.kill(os.getpid(), signal.SIGTERM)
        with mock.patch.object(dispatch, "CANCEL_KILL_WAIT_S", 0.2), mock.patch.object(dispatch, "launch", side_effect=fake):
            rc, out, _ = self._main("--slots", str(self._slots(GATES=[{"argv": [sys.executable, "-c", "pass"]}])),
                                    "--model", "sonnet", "--cwd", str(self.repo), "--run-dir", str(self.runs))
        spec = json.loads((self._run_dir() / "run.json").read_text(encoding="utf-8"))
        self.assertEqual(rc, 130)
        self.assertIn("cancel-unknown", out)
        self.assertIsNone(spec["outcome"])
        self.assertTrue(spec.get("ledger_returned"))

    def test_resume_records_active_turn_and_removes_it_at_the_end(self):
        run_dir = self._first_run()
        seen = {}

        def fake(*a, **kw):
            live_events.CHILD_START(os.getpid())
            seen["during"] = json.loads((run_dir / "run.json").read_text(encoding="utf-8")).get("active_turn")
            return {"rc": 0, "stdout": "x", "stderr": "", "argv": ["x"], "session_id": "sess-1"}
        self._resume_with(run_dir, fake)
        self.assertEqual(seen["during"], 1)
        self.assertNotIn("active_turn", json.loads((run_dir / "run.json").read_text(encoding="utf-8")))

    def test_unproven_first_run_cancel_event_says_cancel_unknown(self):
        group = self._group()

        def fake(*a, **kw):
            live_events.CHILD_START(group.pid)
            os.kill(os.getpid(), signal.SIGTERM)
        with mock.patch.object(dispatch, "CANCEL_KILL_WAIT_S", 0.2), mock.patch.object(dispatch, "launch", side_effect=fake):
            self._main("--slots", str(self._slots()), "--model", "sonnet", "--cwd", str(self.repo),
                       "--run-dir", str(self.runs))
        rows = [json.loads(ln) for ln in (self._run_dir() / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows[-1]["event"]["outcome"], "cancel-unknown")

    def test_d2_resume_ignores_forged_run_json_fields(self):
        run_dir = self._first_run()
        path = run_dir / "run.json"
        spec = json.loads(path.read_text(encoding="utf-8"))
        spec.update(review="approved-by-human", accepted="yes", gate_sandbox="sandbox-exec", gate_consent="settings")
        path.write_text(json.dumps(spec), encoding="utf-8")

        def fake(*a, **kw):
            return {"rc": 0, "stdout": "x", "stderr": "", "argv": ["x"], "session_id": "sess-1"}
        (Path(os.environ["HOME"]) / ".config/agents-inc/settings.json").unlink(missing_ok=True)  # GrantsBase stores consent
        with mock.patch.object(dispatch, "sandbox_available", return_value=False):  # the rerun gates measure it afresh
            rc, out, _ = self._resume_with(run_dir, fake)
        line = out.splitlines()[0]
        self.assertIn(" review=none accepted=not-recorded", line)
        self.assertNotIn("approved-by-human", out)
        self.assertIn(" sandbox=none review=none", line)  # not none(consented), not the forged sandbox-exec


if __name__ == "__main__":
    unittest.main()
