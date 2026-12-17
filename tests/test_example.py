"""Spec 053 US5: `agents-inc example` catches one planted defect offline, writes nothing under HOME, leaves no workspace
and no ledger row, and exits 1 for any other result. The sandbox probe is patched, so both branches run anywhere."""
from __future__ import annotations
import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import cli, dispatch, example


class ExampleTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        env = mock.patch.dict(os.environ, {"HOME": self.home.name, "USERPROFILE": self.home.name})
        env.start(); self.addCleanup(env.stop)
        self.made = []
        real = tempfile.mkdtemp
        def spy(*a, **k):
            d = real(*a, **k)
            if k.get("prefix") == "agents-inc-example-": self.made.append(d)
            return d
        spy_patch = mock.patch.object(tempfile, "mkdtemp", spy); spy_patch.start(); self.addCleanup(spy_patch.stop)

    def run_example(self, sandbox=False, argv=None):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(dispatch, "sandbox_available", return_value=sandbox), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["example"] if argv is None else argv)
        return code, out.getvalue(), err.getvalue()

    def test_catches_planted_defect_without_sandbox(self):
        code, out, _ = self.run_example(False)
        self.assertEqual(code, 0, out)
        for label in ("defect:", "check:", "sandbox:", "outcome: red reason=gate-failed", "review: none", "accepted: not-recorded"):
            self.assertIn(label, out)
        self.assertIn("total: 31", out)
        self.assertIn("expected success", out)
        self.assertIn("sandbox: unavailable", out)

    def test_real_sandbox_when_it_works(self):
        if not dispatch.sandbox_available():
            self.skipTest("sandbox-exec cannot start here")
        code, out, _ = self.run_example(True)
        self.assertEqual(code, 0, out)
        self.assertIn("sandbox: sandbox-exec", out)

    def test_nothing_written_under_home_and_workspace_removed(self):
        self.run_example(False)
        self.assertEqual(list(Path(self.home.name).rglob("*")), [])
        self.assertEqual(len(self.made), 1)
        self.assertFalse(Path(self.made[0]).exists())

    def test_workspace_removed_on_error(self):
        with mock.patch.object(dispatch, "_run_gates", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                example.run()
        self.assertFalse(Path(self.made[0]).exists())

    def test_gate_that_cannot_start_exits_1(self):
        with mock.patch.object(example, "_gate_argv", return_value=["agents-inc-no-such-gate"]):
            code, out, err = self.run_example(False)
        self.assertEqual(code, 1)
        self.assertIn("FAILED", err)
        self.assertNotIn("expected success", out)

    def test_gate_failing_for_another_reason_exits_1(self):
        with mock.patch.object(example, "_gate_argv", return_value=["false"]):
            code, out, err = self.run_example(False)
        self.assertEqual(code, 1)
        self.assertIn("FAILED", err)

    def test_works_before_install_receipt(self):
        self.assertFalse((Path(self.home.name) / ".local").exists())
        self.assertEqual(self.run_example(False)[0], 0)


if __name__ == "__main__":
    unittest.main()
