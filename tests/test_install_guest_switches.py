"""#260: Codex guest type switches are chosen at install; a stored switch is never overwritten; on/off name new sessions."""
import argparse
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import cli, luna_native, native
from agents_inc.install.paths import InstallPaths


class InstallGuestSwitches(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.paths = InstallPaths.for_home(self.home)

    def settings(self):
        try: return json.loads(self.paths.settings.read_text(encoding="utf-8"))
        except OSError: return {}

    def test_no_hard_coded_off_list(self):
        self.assertFalse(hasattr(native, "DEFAULT_OFF"))
        for nick in native.CODEX_NICKS: self.assertEqual(native.read_switch(self.paths, nick), "on")

    def test_non_interactive_writes_the_safe_default_for_every_codex_type(self):
        written = native.install_switches(self.paths, {}, None)
        self.assertEqual(written, {n: native.INSTALL_SWITCH_DEFAULT for n in native.CODEX_NICKS})
        self.assertEqual(self.settings()["native_type_sol"], native.INSTALL_SWITCH_DEFAULT)
        self.assertEqual(self.settings()[luna_native.SWITCH_KEY], native.INSTALL_SWITCH_DEFAULT)

    def test_flag_choice_wins_over_prompt_and_default(self):
        asked = []
        written = native.install_switches(self.paths, {"astra": "off"}, lambda n: asked.append(n) or "off")
        self.assertEqual(written["astra"], "off")
        self.assertNotIn("astra", asked)
        self.assertEqual(written["sol"], "off")  # the prompt answer

    def test_blank_or_bad_answer_takes_the_default(self):
        written = native.install_switches(self.paths, {}, lambda n: "maybe")
        self.assertTrue(all(v == native.INSTALL_SWITCH_DEFAULT for v in written.values()))

    def test_stored_switch_is_never_overwritten(self):
        native.write_switch(self.paths, "sol", "off")
        native.write_switch(self.paths, "luna", "off")
        written = native.install_switches(self.paths, {"sol": "on", "luna": "on"}, lambda n: "on")
        self.assertNotIn("sol", written); self.assertNotIn("luna", written)
        self.assertEqual(native.read_switch(self.paths, "sol"), "off")
        self.assertEqual(native.read_switch(self.paths, "luna"), "off")

    def test_install_defaults_reads_guest_type_flags_without_tty(self):
        args = argparse.Namespace(allow_provider=None, allow_scope=None, guest_type=["terra=off"])
        with mock.patch("sys.stdin", io.StringIO("")):
            cli._install_defaults(self.paths, args)
        self.assertEqual(native.read_switch(self.paths, "terra"), "off")
        self.assertEqual(native.read_switch(self.paths, "astra"), native.INSTALL_SWITCH_DEFAULT)

    def test_guest_type_flag_is_validated(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            cli.main(["install", "--guest-type", "gemini-flash=on"])
        self.assertIn("--guest-type", err.getvalue())

    def test_switch_output_says_new_sessions(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}), contextlib.redirect_stdout(out):
            native.write_switch(self.paths, "sol", "off")
            self.assertEqual(luna_native.run(self.paths, "off"), 0)
        self.assertIn(native.NEW_SESSIONS_NOTE, out.getvalue())


if __name__ == "__main__":
    unittest.main()
