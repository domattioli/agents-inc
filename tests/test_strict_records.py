"""Native workspace records and registry flags are read strictly: only JSON booleans, and a damaged record file grants
nothing."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import threading
import types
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
                self.file.write_text(json.dumps({"records": [self.row(deny=value)]}), encoding="utf-8")
                self.assertEqual(self.granted(), (False, "workspace-deny", False))
        for extra in ({"deny": False}, {}):
            with self.subTest(extra=extra):
                self.file.write_text(json.dumps({"records": [self.row(**extra)]}), encoding="utf-8")
                self.assertEqual(self.granted(), (True, "workspace-record", True))

    def test_missing_file_keeps_the_install_default(self):
        self.assertEqual(self.granted(), (True, "install-default", False))

    def test_damaged_file_grants_nothing_and_is_not_overwritten(self):
        texts = ["", "{", "[]", "null", "{}", DEEP, '{"records": %s}' % DEEP]
        texts += [json.dumps({"records": v}) for v in (None, 5, "x", {}, [5], [{"deny": True}],
                                                      [{"workspace": 5, "provider": PROVIDER, "deny": True}])]
        for text in texts:
            with self.subTest(text=text[:60]):
                self.file.write_text(text, encoding="utf-8")
                self.assertEqual(self.granted(), (False, "records-damaged", False))
                for write in (native.deny, native.allow):
                    with self.assertRaisesRegex(ValueError, "records-damaged"):
                        write(self.paths, PROVIDER, str(self.ws))
                self.assertEqual(self.file.read_text(encoding="utf-8"), text)

    def test_unreadable_file_grants_nothing(self):
        self.file.mkdir()
        self.assertEqual(self.granted(), (False, "records-damaged", False))

    def test_refusal_names_the_reason(self):
        self.file.write_text("{", encoding="utf-8")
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
                self.file.write_text(json.dumps({"records": [self.row(write_dirs=value)]}), encoding="utf-8")
                self.assertEqual(native.authorization(self.paths, PROVIDER, str(self.ws))["write_dirs"], [])

    def test_one_read_decides(self):
        self.file.write_text(json.dumps({"records": [self.row(deny=True)]}), encoding="utf-8")
        real = native._allow_rows(self.paths)
        for later in (None, []):
            with self.subTest(later=later), mock.patch.object(native, "_allow_rows", side_effect=[real, later, later]):
                self.assertEqual(native.effective_authorization(self.paths, PROVIDER, str(self.ws)), (None, "workspace-deny"))

    def test_duplicate_keys_are_damage(self):
        ws = json.dumps(native._canon(self.ws))
        row = '{"workspace": %s, "provider": "gemini", "deny": true%s}'
        for text in ('{"records": [%s]}' % (row % (ws, ', "deny": false')),
                     '{"records": [%s], "records": []}' % (row % (ws, ""))):
            with self.subTest(text=text):
                self.file.write_text(text, encoding="utf-8")
                self.assertEqual(self.granted(), (False, "records-damaged", False))

    def test_a_deny_row_that_can_never_match_is_damage(self):
        good = self.row(deny=True)
        for bad in ({**good, "provider": "Gemini"}, {**good, "provider": "gemini "}, {**good, "workspace": "~/ws"},
                    {**good, "workspace": ""}, self.row(Deny=True), self.row(**{"deny ": True})):
            with self.subTest(bad=bad):
                self.file.write_text(json.dumps({"records": [self.row(), bad]}), encoding="utf-8")
                self.assertEqual(self.granted(), (False, "records-damaged", False))

    def test_an_old_allow_row_for_a_dropped_provider_does_not_block(self):
        self.file.write_text(json.dumps({"records": [{**self.row(), "provider": "gone"}, self.row()]}), encoding="utf-8")
        self.assertEqual(self.granted(), (True, "workspace-record", True))

    def test_the_repair_text_names_the_file_the_row_and_the_denies(self):
        self.file.write_text(json.dumps({"records": [self.row(), 5]}), encoding="utf-8")
        ask = native.needs_authorization("x", PROVIDER, str(self.ws), "records-damaged", self.paths)
        self.assertNotIn("allow", ask)
        nick = native.nick_for_provider(PROVIDER)
        with self.assertRaises(ValueError) as refused:
            native.deny(self.paths, PROVIDER, str(self.ws))
        with mock.patch.object(native.native_http, "read_key", return_value="stub"), \
                mock.patch.object(native, "probe_state", return_value=("pass", "")):
            status = native.status_one(self.paths, nick, str(self.ws))["reason"]
        for text in (ask["repair"], str(refused.exception), status):
            for part in (str(self.file), "row 2", "record each deny again"):
                self.assertIn(part, text)
        folder = native.write_refused_run(nick, str(self.ws), ask)
        self.assertIn("record each deny again", json.loads((folder / "run.json").read_text(encoding="utf-8"))["reason"])

    def test_parallel_writes_keep_the_deny(self):
        other = self.home / "other"
        other.mkdir()
        write = native._write_json
        started = []

        def slow(path, data):
            if not started:
                thread = threading.Thread(target=native.deny, args=(self.paths, PROVIDER, str(self.ws)))
                started.append(thread)
                thread.start()
                thread.join(0.5)  # with the lock the deny waits here; without it, it finishes and is then overwritten
            write(path, data)

        with mock.patch.object(native, "_write_json", slow):
            native.allow(self.paths, PROVIDER, str(other))
        started[0].join()
        self.assertEqual(self.granted(), (False, "workspace-deny", False))

    @contextlib.contextmanager
    def windows_lock(self, busy=0):
        """A system without fcntl whose msvcrt refuses the lock `busy` times. Yields the (mode, position, size) calls."""
        calls = []

        def locking(fd, mode, size):
            calls.append((mode, os.lseek(fd, 0, os.SEEK_CUR), size))
            if mode == "lock" and len(calls) <= busy:
                raise OSError("locked")

        fake = types.SimpleNamespace(LK_NBLCK="lock", LK_UNLCK="unlock", locking=locking)
        with mock.patch.dict("sys.modules", {"fcntl": None, "msvcrt": fake}):
            yield calls

    def test_without_fcntl_a_write_waits_for_the_lock_and_releases_it(self):
        with self.windows_lock(busy=3) as calls:
            native.deny(self.paths, PROVIDER, str(self.ws))
        self.assertEqual(calls, [("lock", 0, 1)] * 4 + [("unlock", 0, 1)])
        self.assertEqual(self.granted(), (False, "workspace-deny", False))

    def test_without_fcntl_a_failed_write_releases_the_lock(self):
        with self.windows_lock() as calls, \
                mock.patch.object(native, "_write_json", side_effect=OSError("disk full")), self.assertRaises(OSError):
            native.deny(self.paths, PROVIDER, str(self.ws))
        self.assertEqual(calls, [("lock", 0, 1), ("unlock", 0, 1)])

    def test_a_lock_that_stays_held_writes_nothing_and_reports_no_deny(self):
        args = types.SimpleNamespace(verb="deny", target=PROVIDER, provider=None, workspace=str(self.ws), cwd=str(self.ws))
        out, err = io.StringIO(), io.StringIO()
        with self.windows_lock(busy=10 ** 9) as calls, mock.patch.object(native, "_LOCK_WAIT_S", 0.1, create=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = native.run_cli(self.paths, args)
        self.assertEqual((code, out.getvalue(), self.file.exists()), (2, "", False))
        self.assertIn("nothing was written", err.getvalue())
        self.assertNotIn("unlock", [mode for mode, _, _ in calls])

    def test_without_any_lock_module_nothing_is_written(self):
        with mock.patch.dict("sys.modules", {"fcntl": None, "msvcrt": None}), self.assertRaises(RuntimeError):
            native.deny(self.paths, PROVIDER, str(self.ws))
        self.assertFalse(self.file.exists())

    def test_writers_do_not_share_a_temp_name(self):
        target = self.home / "x.json"
        (self.home / "x.json.tmp").mkdir()
        native._write_json(target, {})
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {})

    def test_a_failed_write_removes_only_its_own_temp_file(self):
        target = self.home / "failed" / "x.json"
        target.parent.mkdir()
        (target.parent / "x.json.other.tmp").write_text("keep", encoding="utf-8")
        for step in ("os.replace", "os.chmod", "json.dumps"):
            with self.subTest(step=step):
                with mock.patch(step, side_effect=OSError("disk full")), self.assertRaises(OSError):
                    native._write_json(target, {})
                self.assertEqual([p.name for p in target.parent.iterdir()], ["x.json.other.tmp"])

    def test_write_dirs_must_be_absolute(self):
        for value in ([""], ["."], [".."], ["~"], ["../other"], [str(self.ws), "rel"]):
            with self.subTest(value=value):
                self.file.write_text(json.dumps({"records": [self.row(write_dirs=value)]}), encoding="utf-8")
                self.assertEqual(native.authorization(self.paths, PROVIDER, str(self.ws))["write_dirs"], [])

    def test_a_dangling_link_is_damage(self):
        try:
            self.file.symlink_to(self.home / "gone" / "x.json")
        except OSError:
            self.skipTest("this system cannot make symlinks")
        self.assertEqual(self.granted(), (False, "records-damaged", False))

    def test_a_byte_order_mark_is_accepted(self):
        self.file.write_text(json.dumps({"records": [self.row(deny=True)]}), encoding="utf-8-sig")
        self.assertEqual(self.granted(), (False, "workspace-deny", False))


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

    def test_the_error_names_the_file_and_the_entry(self):
        with self.assertRaisesRegex(RegistryError, r"governance\.json: agent \S+: enabled"):
            self.load("enabled", "no")
        with self.assertRaisesRegex(RegistryError, r"governance\.json: relationship \S+ -> \S+: requires_approval"):
            self.load("requires_approval", "no")


if __name__ == "__main__":
    unittest.main()
