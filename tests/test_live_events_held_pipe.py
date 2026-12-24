"""A grandchild that left the process group and keeps the pipes open must not keep the turn open."""
from __future__ import annotations
import io
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

from agents_inc.install import dispatch, live_events, runtime
from agents_inc.install.receipt import InstallReceipt

HOLD_S = 25  # backstop: the grandchild ends by itself even if the test cannot stop it
SKIP = "dispatch lifecycle, process groups, or POSIX file modes required"
CUT = "agents-inc: output may be cut: a process still held a pipe open when reading stopped\n"
UNSEEN = "agents-inc: live view: lines not delivered\n"
BAD_BYTE = "import os; os.write(1, b'y' * 30000 + b'\\n\\xff\\nRESULT\\n')"
BAD_BYTE_TEXT = "y" * 30000 + "\n\ufffd\nRESULT\n"


@unittest.skipIf(os.name == "nt", SKIP)
class HeldPipeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.addCleanup(self._wait_for_threads, threading.active_count())  # runs last: the next test counts threads
        self.pids = []  # pid files of the grandchildren this test started
        self.addCleanup(self._stop_grandchildren)
        idle = mock.patch.object(live_events, "DRAIN_IDLE_S", 0.4)  # shorter wait, same behaviour
        idle.start()
        self.addCleanup(idle.stop)

    @staticmethod
    def _wait_for_threads(before: int):
        end = time.monotonic() + 5
        while threading.active_count() > before and time.monotonic() < end:
            time.sleep(0.05)

    def _stop_grandchildren(self):
        for path in self.pids:
            try:
                os.kill(int(path.read_text(encoding="utf-8")), signal.SIGKILL)
            except (OSError, ValueError):
                pass

    def _spawn(self, after: str, holder: str = f"time.sleep({HOLD_S})", own_group: bool = True) -> subprocess.Popen:
        """A leader that starts a grandchild on the same pipes, records its pid, then runs `after`."""
        path = self.dir / f"pid{len(self.pids)}"
        self.pids.append(path)
        code = ("import subprocess,sys,time\n"
                f"g = subprocess.Popen([sys.executable, '-u', '-c', {'import sys,time;' + holder!r}],"
                f" start_new_session={own_group})\n"
                f"open({str(path)!r}, 'w', encoding='utf-8').write(str(g.pid))\n"
                f"{after}\n")
        return subprocess.Popen([sys.executable, "-u", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", start_new_session=True)

    def _run(self, proc, limit, prompt="", on_line=None):
        started, before = time.monotonic(), threading.active_count()
        result = live_events._stream_run(proc, prompt, limit, on_line)
        self.assertLess(time.monotonic() - started, 9)
        self.assertEqual(threading.active_count(), before, "no pump thread may outlive the run")
        self.assertTrue(all(p.closed for p in (proc.stdin, proc.stdout, proc.stderr)))
        return result

    def test_limit_ends_the_turn_and_keeps_the_output(self):
        proc = self._spawn("print('early'); sys.stderr.write('warn\\n'); time.sleep(20)")
        rc, out, err = self._run(proc, 1.5)
        self.assertEqual((rc, out, err), (124, "early\n", "warn\n" + CUT + "turn timeout after 1.5 s"))
        os.kill(int(self.pids[0].read_text(encoding="utf-8")), 0)  # outside the group: left alone

    def test_leader_exit_returns_its_code_and_output(self):
        for limit in (30, None, 30):
            proc = self._spawn("print('a'); sys.stdout.write('tail'); raise SystemExit(3)")
            self.assertEqual(self._run(proc, limit), (3, "a\ntail", CUT))  # the holder still has the pipes

    def test_holder_that_keeps_writing_does_not_keep_the_turn_open(self):
        seen = []
        proc = self._spawn("print('a')", holder=f"end=time.time()+{HOLD_S}\nwhile time.time()<end: print('x'); time.sleep(0.1)")
        with mock.patch.object(live_events, "DRAIN_CAP_S", 1.5):
            rc, out, err = self._run(proc, 30, on_line=seen.append)
        self.assertEqual(rc, 0)
        self.assertIn("a\n", out)
        self.assertIn(CUT, err)
        count = len(seen)
        time.sleep(0.4)
        self.assertEqual(len(seen), count, "no line may be delivered after the run returned")

    def test_unread_prompt_does_not_keep_the_turn_open(self):
        proc = self._spawn("print('a')")
        self.assertEqual(self._run(proc, 30, prompt="p" * 1_000_000), (0, "a\n", CUT))

    def test_member_of_the_group_is_stopped_when_it_holds_the_pipes(self):
        proc = self._spawn("print('a')", own_group=False)
        rc, out, err = self._run(proc, 30)
        self.assertEqual((rc, out), (0, "a\n"))
        self.assertIn("agents-inc: stopped a process", err)
        pid, end = int(self.pids[0].read_text(encoding="utf-8")), time.monotonic() + 5
        while time.monotonic() < end:  # killed; its new parent reaps it shortly
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        self.fail("group member still alive")

    @unittest.skipIf(os.name == "nt", SKIP)
    def test_an_empty_group_is_not_signalled_after_the_leader_ended(self):
        proc = self._spawn("print('a')")  # the holder is outside the group, so the group ends with the leader
        real, sent = os.killpg, []

        def record(pid, sig):
            sent.append((pid, sig))
            real(pid, sig)

        with mock.patch.object(live_events.os, "killpg", record):
            self.assertEqual(self._run(proc, 30), (0, "a\n", CUT))
        self.assertEqual([s for s in sent if s[1] != 0], [])

    def test_a_slow_viewer_loses_no_output_and_what_it_missed_is_said(self):
        # The second write waits in the pipe while the viewer is busy with the first line.
        proc = self._spawn("print('first'); time.sleep(0.5); sys.stdout.write('line\\n' * 12000)")
        seen = []

        def slow(line):
            if not seen:
                time.sleep(2.5)
            seen.append(line)

        with mock.patch.object(live_events, "DRAIN_CAP_S", 1.5):
            rc, out, err = live_events._stream_run(proc, "", 30, slow)
        self.assertEqual((rc, len(out)), (0, 60006))
        self.assertIn(UNSEEN, err)
        time.sleep(1.5)  # the call that was running ends; no other one starts
        self.assertEqual(len(seen), 1)

    def test_late_output_of_a_silent_holder_is_reported_as_cut(self):
        proc = self._spawn("print('a')", holder="time.sleep(1.6); print('late')")
        self.assertEqual(self._run(proc, 30), (0, "a\n", CUT))

    def _spawn_member_that_leaves(self):
        """The grandchild keeps the pipes, is in the leader's group at first, and leaves it shortly after."""
        patch = mock.patch.object(live_events, "DRAIN_IDLE_S", 3.0)  # room for a slow start before reading stops
        patch.start()
        self.addCleanup(patch.stop)
        return self._spawn("print('a')", holder=f"import os; time.sleep(1.0); os.setsid(); time.sleep({HOLD_S})",
                           own_group=False)

    def _record_signals(self):
        real, sent = os.killpg, []

        def record(pid, sig):
            sent.append((pid, sig))
            real(pid, sig)

        patch = mock.patch.object(live_events.os, "killpg", record)
        patch.start()
        self.addCleanup(patch.stop)
        return sent

    def test_a_group_that_empties_while_reading_is_not_signalled(self):
        proc = self._spawn_member_that_leaves()
        sent = self._record_signals()
        result = self._run(proc, 30)
        self.assertEqual([s for s in sent if s[1] != 0], [])
        self.assertEqual(result, (0, "a\n", CUT))

    def test_an_error_after_the_group_emptied_does_not_signal_it(self):
        proc = self._spawn_member_that_leaves()
        sent = self._record_signals()
        real, calls = live_events._give_up_on_pipes, []

        def fail_once(*args):
            calls.append(1)
            if len(calls) == 1:
                raise KeyboardInterrupt
            real(*args)

        with mock.patch.object(live_events, "_give_up_on_pipes", fail_once):
            with self.assertRaises(KeyboardInterrupt):
                live_events._stream_run(proc, "", 30, None)
        self.assertEqual([s for s in sent if s[1] != 0], [])

    def test_the_callback_is_told_when_the_process_has_ended(self):
        watch = runtime.BurnWatch("tid", 0, 4, 1000)
        proc = self._spawn("print('a')")
        told = []

        def on_end():
            told.append((watch.pid, proc.returncode))
            watch.ended()

        live_events._stream_run(proc, "", 30, None, on_start=watch.on_start, on_end=on_end)
        self.assertEqual(told, [(proc.pid, 0)])
        self.assertIsNone(watch.pid)

    def test_a_watch_that_was_told_sends_no_signal(self):
        watch = runtime.BurnWatch("tid", 0, 4, 1000)
        watch.on_start(12345)
        watch.ended()
        watch.tripped = "cap"
        with mock.patch.object(runtime.os, "killpg") as killpg:
            self.assertFalse(watch.check())
        killpg.assert_not_called()

    def test_cancel_returns_while_the_pipes_are_held(self):
        proc = self._spawn("print('up'); time.sleep(20)")

        def boom(*_):
            raise KeyboardInterrupt

        old = signal.signal(signal.SIGALRM, boom)
        started = time.monotonic()
        signal.setitimer(signal.ITIMER_REAL, 1.0)
        try:
            with self.assertRaises(KeyboardInterrupt):
                live_events._stream_run(proc, "", 30, None)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, old)
        self.assertLess(time.monotonic() - started, 8)


class _StalledReader:
    """A stderr whose write of the first reply event blocks, as with a reader that is not reading yet."""

    def __init__(self, stall: float):
        self.stall, self.parts = stall, []

    def write(self, text: str) -> int:
        if "agent_message" in text:
            stall, self.stall = self.stall, 0
            time.sleep(stall)
        self.parts.append(text)
        return len(text)

    def flush(self) -> None:
        pass


@unittest.skipIf(os.name == "nt", SKIP)
class ThreadEventsTest(unittest.TestCase):
    """`run --thread` hands every reply event to its reader, or does not end with exit 0."""

    def _run_thread(self, stall: float, timeout_s):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".codex").mkdir()
            fake = home / "codex"
            fake.write_text(f"#!{sys.executable}\n"
                            "import json, sys\n"
                            "print(json.dumps({'type': 'thread.started', 'thread_id': 'tid-1'}))\n"
                            "for i in range(20):\n"
                            "    item = {'type': 'agent_message', 'text': 'x' * 4000}\n"
                            "    print(json.dumps({'type': 'item.completed', 'item': item}), flush=True)\n"
                            "a = sys.argv\n"
                            "open(a[a.index('-o') + 1] if '-o' in a else a[a.index('--output-last-message') + 1],\n"
                            "     'w', encoding='utf-8').write('final')\n", encoding="utf-8")
            fake.chmod(0o755)
            receipt = InstallReceipt(release_hash="a" * 64, python_path=Path(sys.executable).absolute(), codex_path=fake)
            reader = _StalledReader(stall)
            with mock.patch.dict(os.environ, {"HOME": tmp}), \
                    mock.patch.object(runtime, "real_codex_home", return_value=home / ".codex"), \
                    mock.patch.object(live_events, "DRAIN_CAP_S", 0.5), \
                    mock.patch.object(sys, "stderr", reader), mock.patch.object(sys, "stdout", io.StringIO()):
                rc = runtime.run_codex_thread(home / "t.thread", "astra", "medium", home, io.StringIO("go"), receipt,
                                              {"astra": ["medium"], "gpt-6.3-astra": ["medium"]}, timeout_s=timeout_s)
        return rc, "".join(reader.parts)

    def test_every_event_reaches_a_stalled_reader(self):
        rc, err = self._run_thread(2.5, None)
        self.assertEqual((rc, err.count('"kind": "agent_message"')), (0, 20), err[-300:])

    def test_events_missing_at_the_turn_limit_end_nonzero(self):
        rc, err = self._run_thread(6, 3)
        self.assertEqual(rc, 124, err[-300:])


@unittest.skipIf(os.name == "nt", SKIP)
class BadByteTest(unittest.TestCase):
    """A byte that is not UTF-8 costs one character, not the rest of the output."""

    def test_codex_runner_keeps_the_text_around_it(self):
        result = runtime._run_with_deadline([sys.executable, "-c", BAD_BYTE], "", dict(os.environ), 30, {})
        self.assertEqual((result.returncode, result.stdout), (0, BAD_BYTE_TEXT))

    def test_claude_launch_keeps_the_text_around_it(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(dispatch, "_BROKER_SAFE_WRITES", False), \
                mock.patch.object(dispatch, "_caller_sandbox_refusal", return_value=None), \
                mock.patch.object(dispatch, "caller_sandbox", return_value=False), \
                mock.patch.object(dispatch, "worker_settings_arg", return_value=None), \
                mock.patch.object(dispatch, "claude_argv", return_value=[sys.executable, "-c", BAD_BYTE]):
            result = dispatch.launch("claude", "model", None, Path(tmp), "", Path(tmp))
        self.assertEqual((result["rc"], result["stdout"]), (0, BAD_BYTE_TEXT))


@unittest.skipIf(os.name == "nt", SKIP)
class PipeTextTest(unittest.TestCase):
    def test_a_very_long_line_is_read_in_linear_time(self):
        size = 48_000_000
        proc = subprocess.Popen([sys.executable, "-c", f"import sys; sys.stdout.write('x' * {size} + '\\n')"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", start_new_session=True)
        started = time.monotonic()
        rc, out, _ = live_events._stream_run(proc, "", 60)
        self.assertEqual((rc, len(out)), (0, size + 1))
        self.assertLess(time.monotonic() - started, 30)

    def test_a_slow_viewer_with_no_held_pipe_loses_no_output(self):
        code = "import sys\nfor i in range(1000): sys.stdout.write('x' * 79 + '\\n')"
        proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", start_new_session=True)
        with mock.patch.object(live_events, "DRAIN_CAP_S", 1.0):
            rc, out, err = live_events._stream_run(proc, "", 30, lambda line: time.sleep(0.02))
        self.assertEqual((rc, len(out)), (0, 80_000))
        self.assertIn(UNSEEN, err)
        self.assertIsNone(dispatch.QUOTA_RE.search(err))

    def test_the_end_is_told_when_the_run_is_cancelled(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", start_new_session=True)

        def cancel(_pid):
            proc.wait()  # the child ends by itself
            raise KeyboardInterrupt

        told = []
        with self.assertRaises(KeyboardInterrupt):
            live_events._stream_run(proc, "", 30, None, on_start=cancel, on_end=lambda: told.append(proc.returncode))
        self.assertEqual(told, [0])

    def test_a_note_does_not_hide_the_login_confirmation(self):
        said = subprocess.CompletedProcess([], 0, runtime.CHATGPT_LOGIN_LINE + "\n", CUT)
        with mock.patch.object(runtime, "_run_with_deadline", return_value=said):
            self.assertIsNone(runtime.chatgpt_login_refusal(Path("codex"), {}, Path("."), 5))

    def test_the_status_detail_is_not_taken_from_a_note(self):
        self.assertEqual(dispatch._stderr_detail(CUT + UNSEEN + "real failure\n"), "real_failure")

    def test_line_ends_split_characters_and_a_slow_callback(self):
        code = ("import os,time\n"
                "os.write(1, b'a\\r\\nb\\rc\\n\\xc3'); time.sleep(0.2); os.write(1, b'\\xa9\\r'); time.sleep(0.2)\n"
                "os.write(1, b'\\nbad\\xff\\n' + b'n\\n' * 3000 + b'end')\n")
        proc = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                start_new_session=True)
        seen = []

        def slow(line):
            if not seen:
                time.sleep(1.5)
            seen.append(line)

        rc, out, _ = live_events._stream_run(proc, "", 30, slow)
        self.assertEqual((rc, out), (0, "a\nb\nc\né\nbad\ufffd\n" + "n\n" * 3000 + "end"))
        self.assertEqual(seen, out.split("\n"))


if __name__ == "__main__":
    unittest.main()
