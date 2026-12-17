"""Spec 053 US5: doctor reports Claude login through `claude auth status`, `loggedIn` only."""
from __future__ import annotations
import os
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("AGENTS_INC_NO_UPDATE_CHECK", "1")

from agents_inc.install.doctor import _claude_login_item, check_install
from tests.test_install_doctor import DoctorWarningsTest, HOST

HOME = Path("/fake/home")
WHICH = lambda name: "/stand-in/claude"  # noqa: E731


def runner_for(stdout="", returncode=0, exc=None, calls=None):
    def run(argv, **kw):
        if calls is not None: calls.append((argv, kw))
        if exc: raise exc
        return SimpleNamespace(stdout=stdout, stderr="", returncode=returncode)
    return run


class ClaudeLoginTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.dict(os.environ)
        patch.start(); self.addCleanup(patch.stop)
        os.environ.pop("SANDBOX_RUNTIME", None)

    def item(self, **kw):
        return _claude_login_item(HOME, runner_for(**kw), WHICH)

    def test_logged_in_passes(self):
        item = self.item(stdout='{"loggedIn": true, "email": "a@b.c"}')
        self.assertEqual((item.result, item.tested, item.required), ("pass", "now", False))
        self.assertNotIn("a@b.c", item.detail)

    def test_logged_out_warns(self):
        self.assertEqual(self.item(stdout='{"loggedIn": false}').result, "warn")

    def test_everything_else_is_not_tested(self):
        for kw in ({"stdout": "Logged in as x"}, {"stdout": ""}, {"stdout": '{"other": 1}'}, {"stdout": '{"loggedIn": "yes"}'},
                   {"stdout": '[true]'},                    {"exc": subprocess.TimeoutExpired("claude", 15)}, {"exc": OSError("gone")}):
            item = self.item(**kw)
            self.assertEqual((item.result, item.tested), ("could-not-test", "not-tested"), kw)
            self.assertNotIn("Logged in as x", item.detail)

    def test_exit_code_does_not_matter(self):
        self.assertEqual(self.item(stdout='{"loggedIn": false}', returncode=1).result, "warn")
        self.assertEqual(self.item(stdout='{"loggedIn": true}', returncode=1).result, "pass")

    def test_logged_out_inside_a_sandbox_is_not_tested(self):
        with mock.patch.dict(os.environ, {"SANDBOX_RUNTIME": "1"}):
            item = self.item(stdout='{"loggedIn": false}', returncode=1)
            self.assertEqual((item.result, item.tested), ("could-not-test", "not-tested"))
            self.assertEqual(item.detail, "login state not tested inside a sandbox")
            self.assertEqual(self.item(stdout='{"loggedIn": true}').result, "pass")
        with mock.patch.dict(os.environ):
            os.environ.pop("SANDBOX_RUNTIME", None)
            self.assertEqual(self.item(stdout='{"loggedIn": false}').result, "warn")

    def test_output_that_is_not_utf8_is_not_tested(self):
        item = self.item(exc=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"))
        self.assertEqual((item.result, item.tested), ("could-not-test", "not-tested"))

    def test_missing_cli_is_not_tested(self):
        item = _claude_login_item(HOME, runner_for(stdout='{"loggedIn": true}'), lambda name: None)
        self.assertEqual(item.result, "could-not-test")

    def test_command_is_auth_status_only(self):
        calls = []
        self.item(stdout='{"loggedIn": true}', calls=calls)
        self.assertEqual(calls[0][0], ["/stand-in/claude", "auth", "status"])
        self.assertEqual(calls[0][1]["env"]["HOME"], str(HOME))


class DoctorClaudeLoginTest(unittest.TestCase):
    def setUp(self):
        DoctorWarningsTest.setUp(self)
        patch = mock.patch.dict(os.environ)
        patch.start(); self.addCleanup(patch.stop)
        os.environ.pop("SANDBOX_RUNTIME", None)
    tearDown = DoctorWarningsTest.tearDown

    def test_item_in_report_and_never_required(self):
        report = check_install(self.paths, models=self.models, runner=runner_for(stdout='{"loggedIn": false}'), **HOST)
        item = [i for i in report.items if i.name == "claude-login"]
        self.assertEqual(len(item), 1)
        self.assertEqual(item[0].result, "warn")
        self.assertNotIn("claude-login", report.untested)


if __name__ == "__main__":
    unittest.main()
