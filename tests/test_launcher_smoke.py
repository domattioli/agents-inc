"""Smoke test for issue #35: bootstrap launcher, not-installed message, install self-check.

Every case runs with HOME pointed at a temp dir, so the real user install is never touched.
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
os.environ.setdefault("AGENTS_INC_NO_UPDATE_CHECK", "1")  # no PyPI request from tests

REPO = Path(__file__).resolve().parents[1]
LAUNCHER = REPO / "scripts" / "agents-inc"


def _run(args, home, cwd, stdin="", path_prefix=None):
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["HOME"] = str(home)
    if path_prefix: env["PATH"] = str(path_prefix) + os.pathsep + env.get("PATH", "")
    return subprocess.run(args, cwd=cwd, env=env, input=stdin, text=True, capture_output=True, timeout=120, encoding="utf-8")


@unittest.skipIf(os.name == "nt", 'bash wrapper script cannot run on Windows (out of scope for #138)')
class LauncherSmokeTest(unittest.TestCase):
    def test_bootstrap_works_from_any_cwd(self):
        with tempfile.TemporaryDirectory() as raw:
            result = _run([str(LAUNCHER), "--help"], Path(raw), cwd=raw)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("doctor", result.stdout)

    def test_run_without_install_names_the_fix(self):
        with tempfile.TemporaryDirectory() as raw:
            result = _run([str(LAUNCHER), "run", "--model", "astra", "--effort", "low", "--cwd", raw], Path(raw), cwd=raw, stdin="hi")
            self.assertEqual(result.returncode, 1)
            self.assertIn("WB_NOT_INSTALLED", result.stderr)
            self.assertNotIn("Errno", result.stderr)
            doctor = _run([str(LAUNCHER), "doctor"], Path(raw), cwd=raw)
            self.assertEqual(doctor.returncode, 1)
            self.assertIn("WB_NOT_INSTALLED", doctor.stdout)

    def test_install_then_installed_launcher_is_ready(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            stub_bin = home / "stub-bin"; stub_bin.mkdir()
            (stub_bin / "claude").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8"); (stub_bin / "claude").chmod(0o755)  # doctor needs a claude CLI; CI has none
            result = _run([str(LAUNCHER), "install", "--source", str(REPO), "--without-codex"], home, cwd=raw)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((home / ".config/agents-inc/install.json").is_file())
            installed = home / ".local/bin/agents-inc"
            self.assertTrue(installed.resolve().is_file())
            doctor = _run([str(installed), "doctor"], home, cwd=raw, path_prefix=stub_bin)
            self.assertEqual(doctor.returncode, 0, doctor.stdout + doctor.stderr)
            self.assertIn("READY", doctor.stdout)


if __name__ == "__main__":
    unittest.main()
