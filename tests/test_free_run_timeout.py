"""A free run that hits its deadline or a cancel signal stops the whole wrapper, not only its first process."""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import free_launch

ROOT = Path(__file__).resolve().parents[1]
MODEL = "codestral-latest"  # runs mask.sh
# Like the real wrappers: bash starts one program for the provider call and waits for it.
WRAPPER = '''#!/usr/bin/env bash
cat > /dev/null
echo "partial reply"
echo "partial note" >&2
sleep 60 &
echo $! > "$HOME/call.pid"
wait
'''


def running(pid):
    """True when the process exists and is no zombie (an unreaped, finished process)."""
    stat = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, encoding="utf-8",
                          check=False).stdout.strip()
    return bool(stat) and not stat.startswith("Z")


@unittest.skipIf(os.name == "nt", "wrappers need bash and process groups")
class FreeRunTimeoutTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "mask.sh").write_text(WRAPPER, encoding="utf-8")
        self.addCleanup(self._stop_call)

    def _call_pid(self):
        return int((self.home / "call.pid").read_text(encoding="utf-8"))

    def _stop_call(self):
        try:
            os.kill(self._call_pid(), signal.SIGKILL)
        except (OSError, ValueError):
            pass

    def _assert_call_stopped(self):
        deadline = time.monotonic() + 5
        while running(self._call_pid()) and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertFalse(running(self._call_pid()), "the provider call still runs")

    def test_timeout_stops_the_provider_call(self):
        old = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)
        try:
            result = free_launch.run_free({"model": MODEL}, "hi", self.home, self.home, scripts=self.home, timeout=2)
        finally:
            os.environ.pop("HOME") if old is None else os.environ.update(HOME=old)
        self.assertEqual(result["rc"], 124)
        self.assertEqual(result["stdout"], "partial reply\n")
        self.assertEqual(result["stderr"], "partial note\n\nturn timeout after 2s\n")
        self.assertEqual(free_launch.classify_rc(124, "", result["stderr"], MODEL), free_launch.Classification(None))
        self.assertEqual((self.home / "stderr.txt").read_text(encoding="utf-8"), result["stderr"])
        self._assert_call_stopped()

    def test_without_process_groups_a_timeout_still_ends_the_run(self):
        (self.home / "mask.sh").write_text("#!/usr/bin/env bash\ncat > /dev/null\nexec sleep 60\n", encoding="utf-8")
        with mock.patch.object(free_launch, "_PROCESS_GROUPS", False), \
                mock.patch.object(free_launch, "_stream_run", side_effect=AssertionError("needs process groups")):
            result = free_launch.run_free({"model": MODEL}, "hi", self.home, self.home, scripts=self.home, timeout=1)
        self.assertEqual(result["rc"], 124)
        self.assertIn("turn timeout after 1s", result["stderr"])

    def test_interrupt_stops_the_provider_call(self):
        code = ("import sys; from pathlib import Path; from agents_inc.install import free_launch; h = Path(sys.argv[1]); "
                "free_launch.run_free({'model': sys.argv[2]}, 'hi', h, h, scripts=h, timeout=60)")
        proc = subprocess.Popen([sys.executable, "-c", code, str(self.home), MODEL], cwd=ROOT, start_new_session=True,
                                env=dict(os.environ, HOME=str(self.home)), stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 30
        while not (self.home / "call.pid").exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        proc.send_signal(signal.SIGINT)
        self.assertNotEqual(proc.wait(timeout=30), 0)
        self._assert_call_stopped()


if __name__ == "__main__":
    unittest.main()
