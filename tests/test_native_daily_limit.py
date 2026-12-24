"""OpenRouter daily quota persistence and preflight checks with a fake HOME."""
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import native, native_http
from agents_inc.install.paths import InstallPaths

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "fixtures"))
from fake_provider import FakeProvider, Reply  # noqa: E402


class NativeDailyLimit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.ws = Path(self.tmp.name) / "ws"
        self.ws.mkdir()
        self.paths = InstallPaths.for_home(self.home)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        key = mock.patch.object(native_http, "read_key", return_value="fake-test-value")
        key.start()
        self.addCleanup(key.stop)
        native.allow(self.paths, "openrouter", str(self.ws))
        native._write_json(self.paths.state / native.PROBE_FILE,
                           {"gemma-31b": {"result": "pass", "at_epoch": time.time()}})

    def test_exhausted_response_records_limit_and_blocks_next_request(self):
        reset = int(time.time()) + 3600
        with FakeProvider([Reply(429, {"error": "free-models-per-day"},
                                 {"X-RateLimit-Reset": str(reset * 1000)})]) as srv:
            env = {native_http.URL_ENV["openrouter"]: srv.url}
            first = io.StringIO()
            self.assertEqual(native.step(self.paths, "gemma-31b", str(self.ws), "prompt", 5,
                                         out=io.StringIO(), err=first, env=env), 75)
            path = self.paths.state / native.DAILY_FILE
            record = json.loads(path.read_text(encoding="utf-8"))["openrouter"]
            self.assertAlmostEqual(record["reset_epoch"], reset, places=3)
            if os.name != "nt":  # Windows has no POSIX mode bits
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            second = io.StringIO()
            self.assertEqual(native.step(self.paths, "gemma-31b", str(self.ws), "prompt", 5,
                                         out=io.StringIO(), err=second, env=env), 75)
            self.assertIn("resets", second.getvalue())
            self.assertEqual(len(srv.requests), 1)
            status = native.status_one(self.paths, "gemma-31b", str(self.ws))
            self.assertTrue(status["offered"])
            self.assertIn(native._utc_iso(reset), status["reason"])

    def test_expired_record_is_ignored(self):
        native.record_daily_limit(self.paths, "openrouter", 999, 900)
        self.assertIsNone(native.daily_limit(self.paths, "openrouter", now=1000))
        self.assertEqual(native.status_one(self.paths, "gemma-31b", str(self.ws))["reason"].split(" ")[0], "ready")

    def test_epoch_milliseconds(self):
        self.assertEqual(native_http._seconds("1700003600000", 1700000000), 3600)

    def test_missing_header_uses_next_utc_midnight(self):
        err = native_http.StepError(native_http.EXIT_QUOTA, "daily limit")
        retry = native_http._Retryable(err, {}, True)
        with mock.patch.object(native_http, "_ask_once", side_effect=retry), mock.patch.object(native.time, "time", return_value=1700000000):
            code = native.step(self.paths, "gemma-31b", str(self.ws), "prompt", 5,
                               out=io.StringIO(), err=io.StringIO(), env={})
        self.assertEqual(code, 75)
        self.assertEqual(native.daily_limit(self.paths, "openrouter", now=1700000000), 1700006400)


if __name__ == "__main__":
    unittest.main()
