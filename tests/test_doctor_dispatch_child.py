import json
import os
import subprocess
import unittest
from unittest import mock

from agents_inc.install import dispatch, doctor
from tests import test_install_doctor as fixtures


class ChildProbeTest(unittest.TestCase):
    def test_parses_child_output_and_uses_worker_environment(self):
        runner = mock.Mock(return_value=subprocess.CompletedProcess([], 0, json.dumps({"api.anthropic.com": True, "api.github.com": False}), ""))
        result = doctor.dispatch_child_probe(runner=runner, env={"HOME": "/tmp", "HTTPS_PROXY": "http://proxy:80", "SECRET_KEY": "secret"})
        self.assertEqual(result, {"api.anthropic.com": True, "api.github.com": False})
        env = runner.call_args.kwargs["env"]
        self.assertEqual(env["AGENTS_INC_WORKER"], "1")
        self.assertNotIn("HTTPS_PROXY", env)
        self.assertNotIn("SECRET_KEY", env)

    def test_bad_child_output(self):
        runner = mock.Mock(return_value=subprocess.CompletedProcess([], 0, "bad", ""))
        self.assertIsNone(doctor.dispatch_child_probe(runner=runner, env={}))


class DoctorSandboxTest(unittest.TestCase):
    setUp = fixtures.DoctorWarningsTest.setUp
    tearDown = fixtures.DoctorWarningsTest.tearDown
    def test_sandbox_codex_warning_and_claude_refusal(self):
        with mock.patch.dict(os.environ, {"SANDBOX_RUNTIME": "1"}, clear=True), \
             mock.patch.object(dispatch, "api_reachable", return_value=False), \
             mock.patch.object(doctor, "dispatch_child_probe", return_value={"api.anthropic.com": False, "api.github.com": False}):
            report = doctor.check_install(self.paths, models=self.models, **fixtures.HOST)
        self.assertTrue(any(w.startswith("WB_SANDBOX_CODEX_BLOCKED") for w in report.warnings))
        self.assertFalse(report.ready)
        item = next(i for i in report.items if i.name == "dispatch-path")
        self.assertEqual(item.result, "fail")
        self.assertIn(dispatch.SANDBOX_FIX, item.detail)

    def test_child_failure_does_not_affect_ready(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(doctor, "dispatch_child_probe", return_value=None):
            report = doctor.check_install(self.paths, models=self.models, **fixtures.HOST)
        self.assertTrue(report.ready)
        self.assertEqual(next(i for i in report.items if i.name == "dispatch-child").result, "could-not-test")
