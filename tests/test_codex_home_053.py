"""Spec 053 US3: one Codex profile, <home>/.codex. CODEX_HOME is not supported."""
from __future__ import annotations
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AGENTS_INC_NO_UPDATE_CHECK", "1")

from agents_inc import model_sync
from agents_inc.install import catalog, luna_native, runtime
from agents_inc.install.doctor import check_install
from agents_inc.install.receipt import InstallReceipt
from agents_inc.install.paths import InstallPaths, codex_home
from tests.test_install_doctor import DoctorWarningsTest, HOST


class CodexHomeTest(unittest.TestCase):
    def test_resolver(self):
        self.assertEqual(codex_home(Path("/h")), Path("/h/.codex"))
        self.assertEqual(codex_home("/h"), Path("/h/.codex"))

    def test_catalog_ignores_codex_home_whatever_its_value(self):
        for value in ("/other", "/does/not/exist", "~/x"):
            self.assertEqual(catalog.cache_path({"CODEX_HOME": value, "HOME": "/h"}), Path("/h/.codex/models_cache.json"))

    def test_runtime_and_model_sync_use_the_profile(self):
        with mock.patch.dict(os.environ, {"CODEX_HOME": "/other"}), mock.patch.object(Path, "home", return_value=Path("/h")):
            self.assertEqual(runtime.real_codex_home(), Path("/h/.codex"))
        self.assertEqual(Path(model_sync.DEFAULT_CACHE), codex_home(os.path.expanduser("~")) / "models_cache.json")

    def test_luna_native_reads_the_profile(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            (home / ".codex").mkdir()
            (home / ".codex" / "models_cache.json").write_text(json.dumps({"models": [{"slug": "gpt-6-luna"}]}), encoding="utf-8")
            (home / ".codex" / "auth.json").write_text("{}", encoding="utf-8")
            paths = InstallPaths.for_home(home)
            codex = home / "codex"; codex.write_text("#!/bin/sh\n", encoding="utf-8"); codex.chmod(0o755)
            paths.receipt.parent.mkdir(parents=True)
            InstallReceipt("a" * 64, Path(sys.executable), codex).save_atomic(paths.receipt)
            (home / "elsewhere").mkdir()  # CODEX_HOME points at an empty directory: following it would give missing / logged-out
            with mock.patch.dict(os.environ, {"CODEX_HOME": str(home / "elsewhere")}):
                self.assertEqual(luna_native.catalog_state(paths, "gpt-6-luna"), "ok")
                self.assertEqual(luna_native.codex_state(paths), "ready")

    @unittest.skipIf(os.name == "nt", "Codex permission profiles and TOML values use POSIX paths; Windows paths are not expressible")
    def test_secret_denies_for_a_custom_codex_home_stay(self):
        with tempfile.TemporaryDirectory() as raw, mock.patch.dict(os.environ, {"CODEX_HOME": raw}):
            grants = runtime.permission_profile(Path(raw) / "cwd", False, home=Path(raw) / "home", read_parity=True)
            custom = os.path.realpath(raw)
        self.assertEqual(grants.get(f'"{custom}/auth.json"'), "none")
        self.assertEqual(grants.get(f'"{os.path.realpath(raw)}/home/.codex/auth.json"'), "none")

    @unittest.skipIf(os.name == "nt", "Codex permission profiles and TOML values use POSIX paths; Windows paths are not expressible")
    def test_run_codex_drops_an_inherited_codex_home(self):
        seen = {}

        def fake_run(argv, **kw):
            seen["env"] = kw.get("env")
            return mock.Mock(stdout="ok", stderr="", returncode=0)
        with tempfile.TemporaryDirectory() as raw:
            exe = Path(raw) / "codex"; exe.write_text("#!/bin/sh\n", encoding="utf-8"); exe.chmod(0o755)
            receipt = mock.Mock(codex_path=exe)
            with mock.patch.dict(os.environ, {"CODEX_HOME": "/other"}), mock.patch.object(runtime.subprocess, "run", fake_run), \
                    mock.patch("sys.stdout", io.StringIO()), mock.patch("sys.stderr", io.StringIO()):
                runtime.run_codex("astra", "medium", Path(raw), io.StringIO("hi"), receipt, {"gpt-6.3-astra": ["medium"]})
        self.assertIsNotNone(seen.get("env"))
        self.assertNotIn("CODEX_HOME", seen["env"])


class WorkerEnvTest(unittest.TestCase):
    def test_run_worker_child_does_not_inherit_codex_home(self):
        from agents_inc.adapters import base
        with mock.patch.dict(os.environ, {"CODEX_HOME": "/other"}), mock.patch.object(base.subprocess, "run") as run:
            run.return_value = mock.Mock(stdout="x", stderr="", returncode=0)
            base.run_worker(["true"], "")
        self.assertNotIn("CODEX_HOME", run.call_args.kwargs["env"])


class DoctorCodexHomeTest(unittest.TestCase):
    setUp = DoctorWarningsTest.setUp  # same installed fixture, without re-running its tests
    tearDown = DoctorWarningsTest.tearDown

    def test_warning_names_profile_not_value(self):
        with mock.patch.dict(os.environ, {"CODEX_HOME": "/secret/place"}):
            report = check_install(self.paths, models=self.models, **HOST)
        hit = [w for w in report.warnings if w.startswith("CODEX_HOME_IGNORED")]
        self.assertEqual(len(hit), 1)
        self.assertIn(str(self.home / ".codex"), hit[0])
        self.assertNotIn("/secret/place", hit[0])

    def test_no_warning_when_unset(self):
        with mock.patch.dict(os.environ, clear=False):
            os.environ.pop("CODEX_HOME", None)
            report = check_install(self.paths, models=self.models, **HOST)
        self.assertFalse([w for w in report.warnings if w.startswith("CODEX_HOME_IGNORED")])


if __name__ == "__main__":
    unittest.main()
