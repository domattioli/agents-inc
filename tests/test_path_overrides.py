"""D99: each home-relative default has one environment override."""
import importlib.util
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc import keys
from agents_inc.install import native_http

ROOT = Path(__file__).resolve().parent.parent


class KeyStoreOverrideTest(unittest.TestCase):
    def test_defaults_stay_per_user(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AGENTS_INC_KEY_STORE", None); os.environ.pop("AGENTS_INC_PROJECTS_ENV", None)
            self.assertEqual(keys.key_store_path(), Path.home() / ".config" / "workerbees" / ".env")
            self.assertEqual(keys.projects_env_path(), Path.home() / "Projects" / ".env")
            self.assertEqual(native_http.key_store(Path("/h")), Path("/h/.config/workerbees/.env"))
            self.assertEqual(native_http.projects_env(Path("/h")), Path("/h/Projects/.env"))

    def test_env_overrides_keys_module(self):
        with mock.patch.dict(os.environ, {"AGENTS_INC_KEY_STORE": "/x/store.env", "AGENTS_INC_PROJECTS_ENV": "/x/p.env"}):
            self.assertEqual(keys.key_store_path(), Path("/x/store.env"))
            self.assertEqual(keys.projects_env_path(), Path("/x/p.env"))

    def test_env_overrides_native_http(self):
        with mock.patch.dict(os.environ, {"AGENTS_INC_KEY_STORE": "/x/store.env", "AGENTS_INC_PROJECTS_ENV": "/x/p.env"}):
            self.assertEqual(native_http.key_store(Path("/h")), Path("/x/store.env"))
            self.assertEqual(native_http.projects_env(Path("/h")), Path("/x/p.env"))
            self.assertEqual(native_http.key_places("gemini")[0], str(Path("/x/store.env")))
            self.assertEqual(native_http.key_places("gemini")[-1], str(Path("/x/p.env")))

    def test_read_key_uses_override_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            override = Path(tmp) / "custom.env"
            override.write_text("GEMINI_API_KEY=" + "k" * 24 + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AGENTS_INC_PROJECTS_ENV": str(override)}):
                os.environ.pop("AGENTS_INC_KEY_STORE", None)
                self.assertEqual(native_http.read_key(Path(tmp) / "emptyhome", "gemini"), "k" * 24)

    def test_available_providers_reads_override_projects_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            override = Path(tmp) / "custom.env"
            override.write_text("MISTRAL_API_KEY=" + "m" * 24 + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"AGENTS_INC_PROJECTS_ENV": str(override)}):
                got = keys.available_providers(Path(tmp) / "none.env")
        self.assertIn("mistral", got)


class StatuslineOverrideTest(unittest.TestCase):
    def load(self):
        spec = importlib.util.spec_from_file_location("collect_usage", ROOT / "scripts/statusline.d/collect_usage.py")
        mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod

    def test_config_path_order(self):
        mod = self.load()
        self.assertTrue(mod.resolve_config_path("", {}).replace(os.sep, "/").endswith("statusline.d/config.json"))
        self.assertEqual(mod.resolve_config_path("", {"AGENTS_INC_STATUSLINE_CONFIG": "/y/c.json"}), "/y/c.json")
        self.assertEqual(mod.resolve_config_path("/z/a.json", {"AGENTS_INC_STATUSLINE_CONFIG": "/y/c.json"}), "/z/a.json")


class WrapperOverrideTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "wrapper scripts are bash; bash -n is not available or path-compatible on Windows")
    def test_wrappers_name_the_override_and_parse(self):
        for name in ("gask", "mask", "oask"):
            path = ROOT / "skills/codex-bridge/scripts" / f"{name}.sh"
            text = path.read_text(encoding="utf-8")
            self.assertIn("${AGENTS_INC_PROJECTS_ENV:-$HOME/Projects/.env}", text, name)
            self.assertNotIn('"$HOME/Projects/.env"', text, name)
            self.assertIn('PROJECTS_ENV_FILE="${HOME}/Projects/.env"', text, name)  # blank override falls back
            self.assertEqual(subprocess.run(["bash", "-n", str(path)]).returncode, 0, name)


if __name__ == "__main__":
    unittest.main()
