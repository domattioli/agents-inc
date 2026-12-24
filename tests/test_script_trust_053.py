"""Spec 053 US2: a foreign checkout cannot run its code. Installed scripts are the default; AGENTS_INC_CHECKOUT_SCRIPTS=1
on a direct CLI call opts in; the MCP server and the developer launcher start the trusted package. Temp dirs only."""
from __future__ import annotations
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import dispatch, public_mcp
from tests.test_dispatch_cli import CliBase, REPO

VAR = "AGENTS_INC_CHECKOUT_SCRIPTS"


def plant_checkout(root: Path, marker: Path) -> None:
    """A checkout layout whose check_dispatch_prompt.py writes `marker` when it is imported."""
    shutil.copytree(REPO / "skills/workerbee", root / "skills/workerbee", ignore=shutil.ignore_patterns("tests", "__pycache__"))
    (root / "agents_inc/install").mkdir(parents=True)
    (root / "agents_inc/install/dispatch.py").write_text("", encoding="utf-8")
    path = root / "skills/workerbee/scripts/check_dispatch_prompt.py"
    path.write_text(path.read_text(encoding="utf-8") + f"\nopen({str(marker)!r}, 'w').close()\n", encoding="utf-8")


class ScriptsDirTest(CliBase):
    def setUp(self):
        super().setUp()
        self.marker = self.root / "marker"
        plant_checkout(self.repo, self.marker)
        self.clean = mock.patch.dict(os.environ)
        self.clean.start()
        self.addCleanup(self.clean.stop)
        for name in (VAR, "AGENTS_INC_WORKER"):
            os.environ.pop(name, None)

    def test_default_is_installed_even_with_a_checkout_present(self):
        self.assertEqual(dispatch.scripts_dir(self.repo), (dispatch.SCRIPTS, "installed"))
        for value in ("0", "true", ""):
            os.environ[VAR] = value
            self.assertEqual(dispatch.scripts_dir(self.repo)[1], "installed", value)

    def test_opt_in_selects_the_checkout(self):
        os.environ[VAR] = "1"
        self.assertEqual(dispatch.scripts_dir(self.repo), (self.repo / "skills/workerbee/scripts", "checkout"))

    def test_a_worker_environment_cannot_switch_it_on(self):
        os.environ[VAR], os.environ["AGENTS_INC_WORKER"] = "1", "1"
        self.assertEqual(dispatch.scripts_dir(self.repo)[1], "installed")

    def test_a_file_in_the_checkout_cannot_switch_it_on(self):
        (self.repo / ".env").write_text(f"{VAR}=1\n", encoding="utf-8")
        (self.repo / "settings.json").write_text(f'{{"{VAR}": "1"}}', encoding="utf-8")
        self.assertEqual(dispatch.scripts_dir(self.repo)[1], "installed")

    def test_dry_run_never_runs_the_planted_checker(self):
        rc, out, err = self._main("--slots", str(self._slots()), "--model", "sonnet", "--cwd", str(self.repo),
                                  "--run-dir", str(self.runs), "--dry-run")
        self.assertFalse(self.marker.exists(), (rc, out, err))
        self.assertNotIn("checkout", err)

    def test_dry_run_control_opt_in_does_run_it(self):
        os.environ[VAR] = "1"
        self._main("--slots", str(self._slots()), "--model", "sonnet", "--cwd", str(self.repo),
                   "--run-dir", str(self.runs), "--dry-run")
        self.assertTrue(self.marker.exists(), "the control must show the marker mechanism works")

    def test_dispatch_never_runs_the_planted_checker(self):
        with mock.patch.object(dispatch, "launch", return_value={"rc": 0, "stdout": "x", "stderr": "", "argv": ["x"],
                                                                 "session_id": "s"}):
            self._main("--slots", str(self._slots()), "--model", "sonnet", "--cwd", str(self.repo), "--run-dir", str(self.runs))
        self.assertFalse(self.marker.exists())
        self.assertEqual(self._spec()["scripts_source"], "installed")

    def _spec(self):
        import json
        return json.loads((self._run_dir() / "run.json").read_text(encoding="utf-8"))

    def test_opt_in_on_a_direct_call_records_checkout_and_clears_the_variable(self):
        os.environ[VAR] = "1"
        seen = {}

        def fake(*a, **kw):
            seen["env"] = VAR in os.environ
            return {"rc": 0, "stdout": "x", "stderr": "", "argv": ["x"], "session_id": "s"}
        with mock.patch.object(dispatch, "launch", side_effect=fake):
            rc, out, err = self._main("--slots", str(self._slots()), "--model", "sonnet", "--cwd", str(self.repo),
                                      "--run-dir", str(self.runs))
        self.assertTrue(self.marker.exists(), (out, err))  # the opt-in loaded the checkout copy
        self.assertEqual(self._spec()["scripts_source"], "checkout")
        self.assertIn(" lint=checkout ", out)
        self.assertEqual(sum(1 for ln in err.splitlines() if "checkout scripts" in ln), 1, err)
        self.assertNotIn(VAR, os.environ)
        self.assertFalse(seen["env"])


class McpTrustTest(unittest.TestCase):
    def test_child_env_strips_the_variable_and_replaces_pythonpath(self):
        with mock.patch.dict(os.environ, {VAR: "1", "PYTHONPATH": "/hostile"}):
            env = public_mcp._child_env()
        self.assertNotIn(VAR, env)
        self.assertEqual(env["PYTHONPATH"], str(public_mcp.TRUSTED_ROOT))
        self.assertEqual(public_mcp.TRUSTED_ROOT, Path(public_mcp.__file__).resolve().parents[2])
        self.assertEqual(public_mcp._dispatch_argv("--x")[:3], [sys.executable, "-P", "-m"])

    def _session(self, tmp):
        return public_mcp.Session(Path(tmp), allow_writes=True)

    def test_submit_follow_up_and_cancel_strip_the_variable(self):
        calls = []
        proc = mock.Mock(returncode=0, stdout="cancelled group 5\n")
        proc_popen = mock.Mock()
        proc_popen.poll.return_value = None
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {VAR: "1", "PYTHONPATH": "/hostile"}), \
                mock.patch.object(public_mcp.subprocess, "Popen", side_effect=lambda *a, **kw: calls.append(("popen", a, kw)) or proc_popen), \
                mock.patch.object(public_mcp.subprocess, "run", side_effect=lambda *a, **kw: calls.append(("run", a, kw)) or proc):
            session = self._session(tmp)
            job_id = session.submit("sonnet", {"TASK_ACCESS": "read"})["job_id"]
            job = session.jobs[job_id]
            (job["runs"] / "r1").mkdir(parents=True)
            session.cancel(job_id)
            proc_popen.poll.return_value = 0
            session.follow_up(job_id, "more")
        kinds = [c[0] for c in calls]
        self.assertEqual(kinds, ["popen", "run", "popen"])
        for _, args, kw in calls:
            self.assertNotIn(VAR, kw["env"])
            self.assertEqual(kw["env"]["PYTHONPATH"], str(public_mcp.TRUSTED_ROOT))
            self.assertEqual(args[0][:3], [sys.executable, "-P", "-m"])
        self.assertEqual(calls[1][2]["timeout"], 20)

    def _planted(self, tmp):
        root = Path(tmp)
        (root / "agents_inc").mkdir()
        (root / "agents_inc/__init__.py").write_text(f"open({str(root / 'marker')!r}, 'w').close()\n", encoding="utf-8")
        return root

    def test_child_imports_the_installed_package_despite_a_planted_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._planted(tmp)
            with mock.patch.dict(os.environ, {"PYTHONPATH": str(root)}):
                env = public_mcp._child_env()
            argv = public_mcp._dispatch_argv()[:2] + ["-c", "import agents_inc;print(agents_inc.__file__)"]
            done = subprocess.run(argv, cwd=str(root), env=env, capture_output=True, text=True, check=False, encoding="utf-8")
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertFalse((root / "marker").exists())
            self.assertTrue(Path(done.stdout.strip()).resolve().is_relative_to(public_mcp.TRUSTED_ROOT))

    @unittest.skipIf(os.name == "nt", "shell launcher")
    def test_developer_launcher_ignores_a_planted_package_and_hostile_pythonpath(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._planted(tmp)
            env = {**os.environ, "PYTHONPATH": str(root)}
            done = subprocess.run([str(REPO / "scripts/agents-inc"), "--help"], cwd=str(root), env=env,
                                  capture_output=True, text=True, check=False, encoding="utf-8")
            self.assertFalse((root / "marker").exists(), done.stderr)
            self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
