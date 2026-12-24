"""Issue #138: library code that Windows runs must not need Unix-only names. Each test removes those names, so Linux and
macOS prove the guard too. Live dispatch, cancel and the sandbox stay macOS and Linux only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import bare_run, freehand_watch, native_http

ROOT = Path(__file__).resolve().parents[1]
UNIX_MODULES = ("fcntl", "grp", "pty", "pwd", "resource", "termios", "tty")
UNIX_OS = ("O_NOFOLLOW", "O_NONBLOCK", "fchmod", "fork", "getpgid", "getuid", "geteuid", "killpg", "pread", "pwrite",
           "setsid", "uname")
UNIX_SIGNALS = ("SIGHUP", "SIGKILL", "SIGUSR1", "SIGUSR2", "SIGALRM", "SIGCHLD")
IMPORT_ALL = f"""
import importlib, os, pkgutil, signal, sys
import concurrent.futures, getpass, http.server, shutil, sqlite3, subprocess, tempfile, urllib.request, webbrowser
for name in {UNIX_MODULES!r}: sys.modules[name] = None
for module, names in ((os, {UNIX_OS!r}), (signal, {UNIX_SIGNALS!r})):
    for name in names:
        if hasattr(module, name): delattr(module, name)
import agents_inc, workerbees
count = 0
for package in (agents_inc, workerbees):
    for item in pkgutil.walk_packages(package.__path__, package.__name__ + "."):
        if item.name.endswith(".__main__"): continue
        try: importlib.import_module(item.name); count += 1
        except Exception as exc: print(f"{{item.name}}: {{type(exc).__name__}}: {{exc}}")
print("imported", count)
"""


class UnixNamesGoneTest(unittest.TestCase):
    def remove(self, module, *names):
        for name in names:
            if hasattr(module, name):
                self.addCleanup(setattr, module, name, getattr(module, name))
                delattr(module, name)

    def folder(self) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name).resolve()

    def test_every_module_imports_without_unix_names(self):
        home = str(self.folder())
        done = subprocess.run([sys.executable, "-c", IMPORT_ALL], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                              env=dict(os.environ, HOME=home, USERPROFILE=home, PYTHONPATH=str(ROOT)), timeout=120, check=False)
        lines = done.stdout.splitlines()
        self.assertEqual((done.returncode, lines[:-1]), (0, []), done.stderr)
        self.assertGreater(int(lines[-1].split()[1]), 60)  # "imported N": the walk found the package

    def test_run_writes_its_usage_record_without_fchmod(self):
        self.remove(os, "fchmod")
        target = self.folder() / "usage.json"
        bare_run._write_json_file(target, {"outcome": "ok"})
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"outcome": "ok"})

    def test_pacing_still_waits_without_fcntl(self):
        folder, slept, now = self.folder(), [], [100.0]
        with mock.patch.dict(sys.modules, {"fcntl": None}):
            native_http.pace("mistral", folder, 1.1, slept.append, lambda: now[0])
            now[0] += 0.4
            native_http.pace("mistral", folder, 1.1, slept.append, lambda: now[0])
        self.assertEqual([round(s, 3) for s in slept], [0.7])

    def test_freehand_watch_reads_metadata_without_the_unix_open_flags(self):
        run = self.folder() / "one"
        run.mkdir()
        (run / "run.json").write_text('{"run_id": "one", "rc": 0}', encoding="utf-8")
        code = ("import os, sys\nfor n in ('O_NOFOLLOW', 'O_NONBLOCK'):\n    if hasattr(os, n): delattr(os, n)\n"
                "from agents_inc.install.freehand_watch import main\nsys.exit(main(['--root', sys.argv[1], '--json']))")
        done = subprocess.run([sys.executable, "-c", code, str(run)], cwd=ROOT, capture_output=True, text=True,
                              encoding="utf-8", timeout=60, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([(r["run_id"], r["state"]) for r in json.loads(done.stdout)], [("one", "finished")])

    def test_freehand_watch_keeps_the_symlink_guard_where_the_platform_has_one(self):
        for name in ("O_NOFOLLOW", "O_NONBLOCK"):
            with self.subTest(name):
                flag = getattr(os, name, 0)
                self.assertEqual(freehand_watch.OPEN_FLAGS & flag, flag)


if __name__ == "__main__":
    unittest.main()
