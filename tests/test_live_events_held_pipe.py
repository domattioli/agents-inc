"""A grandchild that left the process group and keeps the pipes open must not keep the turn open."""
from __future__ import annotations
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

from agents_inc.install import live_events

HOLD_S = 25  # backstop: the grandchild ends by itself even if the test cannot stop it
SKIP = "dispatch lifecycle, process groups, or POSIX file modes required"


@unittest.skipIf(os.name == "nt", SKIP)
class HeldPipeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.pids = []  # pid files of the grandchildren this test started
        self.addCleanup(self._stop_grandchildren)

    def _stop_grandchildren(self):
        for path in self.pids:
            try:
                os.kill(int(path.read_text()), signal.SIGKILL)
            except (OSError, ValueError):
                pass

    def _spawn(self, after: str, holder: str = f"time.sleep({HOLD_S})", own_group: bool = True) -> subprocess.Popen:
        """A leader that starts a grandchild on the same pipes, records its pid, then runs `after`."""
        path = self.dir / f"pid{len(self.pids)}"
        self.pids.append(path)
        code = ("import subprocess,sys,time\n"
                f"g = subprocess.Popen([sys.executable, '-u', '-c', {'import sys,time;' + holder!r}],"
                f" start_new_session={own_group})\n"
                f"open({str(path)!r}, 'w').write(str(g.pid))\n"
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
        self.assertEqual((rc, out, err), (124, "early\n", "warn\nturn timeout after 1.5 s"))
        os.kill(int(self.pids[0].read_text()), 0)  # outside the group: left alone

    def test_leader_exit_returns_its_code_and_output(self):
        for limit in (30, None, 30):
            proc = self._spawn("print('a'); sys.stdout.write('tail'); raise SystemExit(3)")
            self.assertEqual(self._run(proc, limit), (3, "a\ntail", ""))

    def test_holder_that_keeps_writing_does_not_keep_the_turn_open(self):
        seen = []
        proc = self._spawn("print('a')", holder=f"end=time.time()+{HOLD_S}\nwhile time.time()<end: print('x'); time.sleep(0.1)")
        with mock.patch.object(live_events, "DRAIN_CAP_S", 1.5):
            rc, out, _ = self._run(proc, 30, on_line=seen.append)
        self.assertEqual(rc, 0)
        self.assertIn("a\n", out)
        count = len(seen)
        time.sleep(0.4)
        self.assertEqual(len(seen), count, "no line may be delivered after the run returned")

    def test_unread_prompt_does_not_keep_the_turn_open(self):
        proc = self._spawn("print('a')")
        self.assertEqual(self._run(proc, 30, prompt="p" * 1_000_000), (0, "a\n", ""))

    def test_member_of_the_group_is_stopped_when_it_holds_the_pipes(self):
        proc = self._spawn("print('a')", own_group=False)
        self.assertEqual(self._run(proc, 30), (0, "a\n", ""))
        pid, end = int(self.pids[0].read_text()), time.monotonic() + 5
        while time.monotonic() < end:  # killed; its new parent reaps it shortly
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            time.sleep(0.05)
        self.fail("group member still alive")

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


@unittest.skipIf(os.name == "nt", SKIP)
class PipeTextTest(unittest.TestCase):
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
