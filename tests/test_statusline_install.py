"""`agents-inc statusline install|remove|set|show|list` in a temporary HOME (never the real settings.json)."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from agents_inc.install import cli, statusline  # noqa: E402


@unittest.skipIf(os.name == "nt", "statusline installer needs bash and HOME-relative paths; Windows port tracked in #138")
class StatuslineInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / ".claude").mkdir()
        self.settings = self.home / ".claude/settings.json"
        self.settings.write_text(json.dumps({"model": "opus", "statusLine": {"type": "command", "command": "echo old"},
                                             "hooks": {"Stop": []}}, indent=2), encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if k not in ("AGENTS_INC_STATUSLINE_SECTIONS", "AGENTS_INC_STATUSLINE_CONFIG")}
        env["HOME"] = str(self.home)
        self.env = mock.patch.dict(os.environ, env, clear=True)
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch("sys.stdout", out), mock.patch("sys.stderr", err):
            code = cli.main(["statusline", *argv])
        return code, out.getvalue() + err.getvalue()

    def data(self):
        return json.loads(self.settings.read_text(encoding="utf-8"))

    def test_install_keeps_other_keys_backs_up_and_remove_restores(self):
        code, out = self.cli("install")
        self.assertEqual(code, 0, out)
        data = self.data()
        dest = self.home / ".local/share/agents-inc/statusline"
        self.assertEqual(data["model"], "opus")
        self.assertEqual(data["hooks"], {"Stop": []})
        self.assertIn(str(dest / "scripts/statusline.d/session_cache.py"), data["statusLine"]["command"])
        for rel in ("scripts/statusline.sh", "scripts/statusline.d/session_cache.py", "scripts/statusline.d/sections.py",
                    "scripts/statusline.d/collect_usage.py", "skills/codex-bridge/reference/prices.json"):
            self.assertTrue((dest / rel).is_file(), rel)
        self.assertFalse(list(dest.rglob("__pycache__")))
        backups = list(self.settings.parent.glob("settings.json.agents-inc-statusline.*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(json.loads(backups[0].read_text(encoding="utf-8"))["statusLine"]["command"], "echo old")
        receipt = json.loads((self.home / ".config/agents-inc/statusline-receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["previous"], {"type": "command", "command": "echo old"})
        # A second install keeps the first receipt's previous value.
        self.assertEqual(self.cli("install")[0], 0)
        code, out = self.cli("remove")
        self.assertEqual(code, 0, out)
        data = self.data()
        self.assertEqual(data["statusLine"], {"type": "command", "command": "echo old"})
        self.assertEqual(data["model"], "opus")
        self.assertFalse(dest.exists())
        self.assertFalse((self.home / ".config/agents-inc/statusline-receipt.json").exists())

    def test_reinstall_after_own_install_keeps_original_previous(self):
        self.cli("install")
        os.utime(self.settings)  # no change: the second install must not record its own value as previous
        data = self.data(); data["statusLine"]["padding"] = 0; self.settings.write_text(json.dumps(data), encoding="utf-8")
        self.cli("install")
        receipt = json.loads((self.home / ".config/agents-inc/statusline-receipt.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["previous"]["command"], "echo old")

    def test_remove_leaves_a_changed_statusline(self):
        self.cli("install")
        data = self.data(); data["statusLine"] = {"type": "command", "command": "mine"}; self.settings.write_text(json.dumps(data), encoding="utf-8")
        code, out = self.cli("remove")
        self.assertEqual(code, 0)
        self.assertEqual(self.data()["statusLine"]["command"], "mine")
        self.assertIn("left as it is", out)

    def test_install_without_settings_file_and_remove_drops_key(self):
        self.settings.unlink()
        self.assertEqual(self.cli("install")[0], 0)
        self.assertEqual(set(self.data()), {"statusLine"})
        self.cli("remove")
        self.assertEqual(self.data(), {})

    def test_bad_settings_json_is_refused_untouched(self):
        self.settings.write_text("{not json", encoding="utf-8")
        code, out = self.cli("install")
        self.assertEqual(code, 1)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{not json")

    def test_symlinked_settings_written_through(self):
        real = self.home / "dotfiles/settings.json"; real.parent.mkdir()
        real.write_text(self.settings.read_text(encoding="utf-8"), encoding="utf-8"); self.settings.unlink(); self.settings.symlink_to(real)
        self.assertEqual(self.cli("install")[0], 0)
        self.assertTrue(self.settings.is_symlink())
        self.assertIn("session_cache.py", json.loads(real.read_text(encoding="utf-8"))["statusLine"]["command"])
        self.cli("remove")
        self.assertTrue(self.settings.is_symlink())
        self.assertEqual(json.loads(real.read_text(encoding="utf-8"))["statusLine"]["command"], "echo old")

    def test_non_ascii_kept_verbatim(self):
        data = self.data(); data["note"] = "café ✓"; self.settings.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.cli("install")
        self.assertIn("café ✓", self.settings.read_text(encoding="utf-8"))

    def test_bad_settings_copies_nothing(self):
        self.settings.write_text("{not json", encoding="utf-8")
        self.cli("install")
        self.assertFalse((self.home / ".local/share/agents-inc/statusline").exists())

    def test_set_show_list(self):
        code, out = self.cli("set", "anthropic", "gemini", "--layout", "classic")
        self.assertEqual(code, 0, out)
        user = json.loads((self.home / ".config/agents-inc/statusline.json").read_text(encoding="utf-8"))
        self.assertEqual(user, {"sections": ["anthropic", "gemini"], "layout": "classic"})
        self.assertEqual(self.cli("set", "free", "gemini")[0], 2)
        self.assertEqual(self.cli("set", "nope")[0], 2)
        self.assertEqual(self.cli("set", "a", "b", "c", "d")[0], 2)
        code, out = self.cli("set", "--reset-sections")
        self.assertEqual(json.loads((self.home / ".config/agents-inc/statusline.json").read_text(encoding="utf-8")), {"layout": "classic"})
        code, out = self.cli("show")
        self.assertIn("layout: classic", out)
        self.assertIn("installed: no", out)
        code, out = self.cli("list")
        for name in ("anthropic", "openai", "free", "gemini", "custom", "session"):
            self.assertIn(name, out)

    def test_set_titles(self):
        user = self.home / ".config/agents-inc/statusline.json"
        code, out = self.cli("set", "--title", "anthropic=WORK", "--title", "openai=GPT")
        self.assertEqual(code, 0, out)
        self.assertEqual(json.loads(user.read_text(encoding="utf-8")), {"titles": {"anthropic": "WORK", "openai": "GPT"}})
        self.assertIn("anthropic=WORK", out)
        self.assertEqual(self.cli("set", "--title", "anthropic=WAY-TOO-LONG-NAME")[0], 2)
        self.assertEqual(self.cli("set", "--title", "nope=X")[0], 2)
        self.cli("set", "--title", "anthropic=")
        self.assertEqual(json.loads(user.read_text(encoding="utf-8")), {"titles": {"openai": "GPT"}})
        self.cli("set", "--reset-titles")
        self.assertEqual(json.loads(user.read_text(encoding="utf-8")), {})

    def test_sections_env_var_names_the_user_file(self):
        other = self.home / "elsewhere.json"
        with mock.patch.dict(os.environ, {"AGENTS_INC_STATUSLINE_SECTIONS": str(other)}):
            self.cli("set", "openai")
        self.assertEqual(json.loads(other.read_text(encoding="utf-8")), {"sections": ["openai"]})
        self.assertFalse((self.home / ".config/agents-inc/statusline.json").exists())

    def test_installed_copy_renders(self):
        self.cli("install")
        command = self.data()["statusLine"]["command"]
        done = subprocess.run(["bash", "-c", command], input='{"session_id":"t1"}', capture_output=True, text=True,
                              env=dict(os.environ), timeout=60, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = done.stdout.splitlines()
        self.assertEqual(len(lines), 8)
        self.assertIn("CLAUDE", lines[0])

    def test_offer_default_no(self):
        out = io.StringIO()
        statusline.offer(self.home, stdin=io.StringIO("\n"), out=out)
        self.assertIn("skipped", out.getvalue())
        self.assertEqual(self.data()["statusLine"]["command"], "echo old")
        statusline.offer(self.home, stdin=io.StringIO("y\n"), out=out)
        self.assertTrue(statusline.installed(self.home))


class ShippedConfig(unittest.TestCase):
    def test_no_operator_values_in_shipped_collector_config(self):
        text = (ROOT / "scripts/statusline.d/config.json").read_text(encoding="utf-8")
        data = json.loads(text)
        self.assertNotIn("subscriptions", data)
        self.assertNotIn("/Projects/", text)
        self.assertNotIn("/Users/", text)

    def test_pyproject_ships_statusline_package_data(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"agents_inc._statusline" = "scripts"', text)
        self.assertIn('"agents_inc._statusline" = ["statusline.sh", "statusline.d/*.py"', text)


if __name__ == "__main__":
    unittest.main()
