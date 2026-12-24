"""Native workspace records and registry flags are read strictly: only JSON booleans, and a damaged record file grants
nothing."""
import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import native
from agents_inc.install.paths import InstallPaths
from agents_inc.registry import Registry, RegistryError

PROVIDER = "gemini"
DEEP = "[" * 100000 + "]" * 100000


class NativeRecordTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        patch = mock.patch.dict("os.environ", {"HOME": str(self.home), "USERPROFILE": str(self.home)}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.paths = InstallPaths.for_home(self.home)
        self.ws = self.home / "ws"
        self.ws.mkdir()
        self.file = self.paths.state / native.ALLOW_FILE
        self.file.parent.mkdir(parents=True, exist_ok=True)
        native.write_default(self.paths, PROVIDER, "all")

    def granted(self):
        record, source = native.effective_authorization(self.paths, PROVIDER, str(self.ws))
        return record is not None, source, native.authorization(self.paths, PROVIDER, str(self.ws)) is not None

    def row(self, **extra):
        return {"workspace": native._canon(self.ws), "provider": PROVIDER, **extra}

    def test_deny_key_grants_only_when_false(self):
        for value in (True, "true", "false", 1, 0, None, [], {}):
            with self.subTest(value=value):
                self.file.write_text(json.dumps({"records": [self.row(deny=value)]}))
                self.assertEqual(self.granted(), (False, "workspace-deny", False))
        for extra in ({"deny": False}, {}):
            with self.subTest(extra=extra):
                self.file.write_text(json.dumps({"records": [self.row(**extra)]}))
                self.assertEqual(self.granted(), (True, "workspace-record", True))

    def test_missing_file_keeps_the_install_default(self):
        self.assertEqual(self.granted(), (True, "install-default", False))

    def test_damaged_file_grants_nothing_and_is_not_overwritten(self):
        texts = ["", "{", "[]", "null", "{}", DEEP, '{"records": %s}' % DEEP]
        texts += [json.dumps({"records": v}) for v in (None, 5, "x", {}, [5], [{"deny": True}],
                                                      [{"workspace": 5, "provider": PROVIDER, "deny": True}])]
        for text in texts:
            with self.subTest(text=text[:60]):
                self.file.write_text(text)
                self.assertEqual(self.granted(), (False, "records-damaged", False))
                for write in (native.deny, native.allow):
                    with self.assertRaisesRegex(ValueError, "records-damaged"):
                        write(self.paths, PROVIDER, str(self.ws))
                self.assertEqual(self.file.read_text(), text)

    def test_unreadable_file_grants_nothing(self):
        self.file.mkdir()
        self.assertEqual(self.granted(), (False, "records-damaged", False))

    def test_refusal_names_the_reason(self):
        self.file.write_text("{")
        ask = native.needs_authorization("x", PROVIDER, str(self.ws), "records-damaged")
        self.assertEqual((ask["reason"], ask["denied"]), ("records-damaged", True))
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            nick = native.nick_for_provider(PROVIDER)
            self.assertIn("records-damaged", native.status_one(self.paths, nick, str(self.ws))["reason"]
                          + native.status_one(self.paths, nick, str(self.ws))["auth_source"])

    def test_write_dirs_that_are_not_a_list_of_paths_give_no_write_folder(self):
        for value in (5, "/", [5]):
            with self.subTest(value=value):
                self.file.write_text(json.dumps({"records": [self.row(write_dirs=value)]}))
                self.assertEqual(native.authorization(self.paths, PROVIDER, str(self.ws))["write_dirs"], [])


class RegistryFlagTest(unittest.TestCase):
    def load(self, key, value):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        source = Path(__file__).resolve().parent.parent / "agents_inc"
        for name in ("governance.json", "protocols.json", "routing.json"):
            shutil.copy(source / name, base / name)
        data = json.loads((base / "governance.json").read_text(encoding="utf-8"))
        row = data["agents"][0] if key == "enabled" else data["relationships"][0]
        row[key] = value
        (base / "governance.json").write_text(json.dumps(data), encoding="utf-8")
        return Registry.load(str(base))

    def test_flags_must_be_json_booleans(self):
        for key in ("enabled", "requires_approval"):
            for value in ("false", "true", 0, 1, None, []):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(RegistryError, key):
                    self.load(key, value)
            for value in (True, False):
                self.load(key, value)


if __name__ == "__main__":
    unittest.main()
