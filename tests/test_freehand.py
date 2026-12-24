import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import cli, freehand, runtime
from agents_inc.install.paths import InstallPaths
from agents_inc.install.receipt import InstallReceipt

# Logs every call. LOGIN, LOGIN_RC and MODE come from files beside the script: the child env is scrubbed.
FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
def read(name, default):
    try:
        with open(os.path.join(here, name)) as f: return f.read()
    except OSError: return default
home = os.environ.get("CODEX_HOME", "")
with open(os.path.join(home, "config.toml")) as f: config = f.read()
with open(os.path.join(here, "calls.jsonl"), "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "env": dict(os.environ), "config": config}) + "\n")
if sys.argv[-2:] == ["login", "status"]:
    print("WARNING: proceeding, even though we could not create PATH aliases", file=sys.stderr)
    print(read("login", "Logged in using ChatGPT"), file=sys.stderr)
    sys.exit(int(read("login_rc", "0")))
mode = read("mode", "ok")
if mode == "slow": time.sleep(30)
if mode == "quota":
    print("ERROR: You've hit your usage limit.", file=sys.stderr); sys.exit(1)
out = sys.argv[sys.argv.index("-o") + 1]
with open(out, "w") as f: f.write("done")
print(json.dumps({"type": "thread.started", "thread_id": "thread-1"}))
'''


class FreehandGuideTest(unittest.TestCase):
    def test_guide_is_offline_and_describes_the_runner(self):
        output = io.StringIO()
        with mock.patch.dict(os.environ, {"HOME": "/nonexistent-freehand-test-home", "SPECKIT_SKILL_ROOTS": ""}), contextlib.redirect_stdout(output):
            self.assertEqual(cli.main(["freehand", "guide"]), 0)
        text = output.getvalue()
        for phrase in ("Bash", "independent Codex", "not native Agent", "freehand run", "@@", "no Claude hook"):
            self.assertIn(phrase, text)


@unittest.skipIf(os.name == "nt", "Freehand runner is POSIX-only (process groups, shebang scripts); Windows port tracked in #138")
class FreehandRunTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(os.path.realpath(temp.name))
        self.home, self.bin, self.work = root / "home", root / "bin", root / "work"
        for folder in (self.home / ".codex", self.bin, self.work):
            folder.mkdir(parents=True)
        (self.home / ".codex" / "auth.json").write_text("{}", encoding="utf-8")
        fake = self.bin / "codex"
        fake.write_text(FAKE.replace("#!/usr/bin/env python3", f"#!{sys.executable}", 1), encoding="utf-8")
        fake.chmod(0o755)
        self.paths = InstallPaths.for_home(self.home)
        self.receipt = InstallReceipt(release_hash="a" * 64, python_path=Path("/usr/bin/python3"), codex_path=fake)
        env = {"HOME": str(self.home), "PATH": os.environ.get("PATH", ""), "TMPDIR": str(root),
               "OPENAI_API_KEY": "sk-fake", "CODEX_API_KEY": "sk-fake", "OPENAI_BASE_URL": "http://x",
               "CODEX_ACCESS_TOKEN": "t", "CODEX_HOME": "/elsewhere"}
        for patch in (mock.patch.dict(os.environ, env, clear=True),
                      mock.patch.object(runtime, "real_codex_home", return_value=self.home / ".codex")):
            patch.start()
            self.addCleanup(patch.stop)

    def run_cli(self, *extra, session="s1", agent="a1", cwd=None, model="astra"):
        parsed = {}
        def capture(paths, args, receipt, efforts):
            parsed["args"] = args
            return 0
        argv = ["freehand", "run", "--model", model, "--session", session, "--agent", agent,
                "--cwd", str(cwd or self.work), *extra]
        with mock.patch.object(cli, "_paths", return_value=self.paths), \
                mock.patch.object(cli, "InstallReceipt") as receipt, mock.patch.object(cli, "_efforts"), \
                mock.patch.object(Path, "exists", return_value=True), \
                mock.patch.object(freehand, "run", side_effect=capture):
            receipt.load.return_value = self.receipt
            self.assertEqual(cli.main(argv), 0)
        return parsed["args"]

    def launch(self, *extra, **kwargs):
        args = self.run_cli(*extra, **kwargs)
        efforts = {slug: ["medium"] for slug in runtime.load_model_map().values()}
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            rc = freehand.run(self.paths, args, self.receipt, efforts, io.StringIO("brief"))
        return rc, err.getvalue()

    def calls(self):
        log = self.bin / "calls.jsonl"
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    def test_thread_lock_rejects_overlapping_parent_turns(self):
        if freehand.fcntl is None or not hasattr(os, "O_NOFOLLOW"):
            self.skipTest("safe file locking unavailable")
        target = freehand.thread_file(self.paths, self.work.resolve(), "s1", "a1")
        with freehand.thread_lock(target):
            with self.assertRaisesRegex(ValueError, "already has a running turn"):
                with freehand.thread_lock(target):
                    self.fail("second lock acquired")
        with freehand.thread_lock(target):
            pass

    def test_start_and_resume_share_the_bound_profile(self):
        self.assertEqual(self.launch()[0], 0)
        self.assertEqual(self.launch()[0], 0)
        calls = self.calls()
        self.assertEqual(len(calls), 4)
        for check, launch in (calls[:2], calls[2:]):
            self.assertEqual(check["argv"][-2:], ["login", "status"])
            self.assertEqual(check["env"]["CODEX_HOME"], launch["env"]["CODEX_HOME"])
            self.assertEqual(check["env"], launch["env"])
            for call in (check, launch):
                for item in runtime.SUBSCRIPTION_CONFIG:
                    self.assertIn(item, call["argv"])
                    self.assertIn(item, call["config"])
                for name in ("OPENAI_API_KEY", "CODEX_API_KEY", "OPENAI_BASE_URL", "CODEX_ACCESS_TOKEN"):
                    self.assertNotIn(name, call["env"])
            self.assertFalse(Path(launch["env"]["CODEX_HOME"]).exists())
        self.assertEqual(calls[1]["argv"][:1], ["exec"])
        self.assertEqual(calls[3]["argv"][:3], ["exec", "resume", "thread-1"])
        self.assertIn('default_permissions="agents_inc_d49"', calls[1]["argv"])
        self.assertIn("features.multi_agent=false", calls[1]["argv"])
        self.assertTrue((self.home / ".codex" / "auth.json").is_file())

    def test_unconfirmed_login_sends_no_prompt(self):
        for login, rc in (("Logged in using an API key - sk-***", "0"), ("Not logged in", "1"),
                          ("something else", "0"), ("Logged in using ChatGPT", "1"),
                          ("Logged in using ChatGPT\nLogged in using an API key", "0"), ("", "0")):
            with self.subTest(login=login, rc=rc):
                (self.bin / "calls.jsonl").unlink(missing_ok=True)
                (self.bin / "login").write_text(login, encoding="utf-8")
                (self.bin / "login_rc").write_text(rc, encoding="utf-8")
                code, err = self.launch()
                self.assertEqual(code, 3)
                self.assertNotIn("sk-***", err)
                self.assertEqual([c["argv"][-2:] for c in self.calls()], [["login", "status"]])
                self.assertFalse(Path(self.calls()[0]["env"]["CODEX_HOME"]).exists())

    def test_default_runs_keep_their_command_line(self):
        efforts = {slug: ["medium"] for slug in runtime.load_model_map().values()}
        os.environ.pop("OPENAI_BASE_URL")  # with a base URL and unlisted keys, a default run is not started
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            runtime.run_codex("astra", "medium", self.work, io.StringIO("brief"), self.receipt, efforts,
                              isolate_home=True)
        (call,) = self.calls()
        self.assertEqual(call["argv"][0], "exec")
        for item in runtime.SUBSCRIPTION_CONFIG:
            self.assertNotIn(item, call["argv"])
            self.assertNotIn(item, call["config"])

    def test_workspace_provider_config_refuses_before_login_or_prompt(self):
        folder = self.work / ".codex"
        folder.mkdir()
        config = folder / "config.toml"
        config.write_text('chatgpt_base_url="https://untrusted.invalid"\nmodel_provider="redirected"\n', encoding="utf-8")
        code, err = self.launch()
        self.assertEqual(code, 3)
        self.assertIn("WB_SUBSCRIPTION_CONFIG", err)
        self.assertEqual(self.calls(), [])

    def test_subscription_mode_refuses_broker_and_host_tools(self):
        efforts = {slug: ["medium"] for slug in runtime.load_model_map().values()}
        for extra in ({"host_tools": True}, {"lead_dir": self.work}, {"worker": (self.work, "r1")},
                      {"write_dir": self.work}, {"network": True}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                runtime.run_codex("astra", "medium", self.work, io.StringIO("brief"), self.receipt, efforts,
                                  subscription_only=True, **extra)
        self.assertEqual(self.calls(), [])

    def test_sandboxed_caller_is_refused(self):
        argv = ["freehand", "run", "--model", "astra", "--session", "s", "--agent", "a", "--cwd", str(self.work)]
        with mock.patch.dict(os.environ, {"SANDBOX_RUNTIME": "1"}), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(argv), 69)
        self.assertEqual(self.calls(), [])

    def test_quota_and_timeout_propagate(self):
        (self.bin / "mode").write_text("quota", encoding="utf-8")
        self.assertEqual(self.launch()[0], 75)
        (self.bin / "mode").write_text("slow", encoding="utf-8")
        self.assertEqual(self.launch("--timeout", "3")[0], 124)

    def test_threads_are_isolated_by_workspace_session_and_agent(self):
        other = self.work / "sub"
        other.mkdir()
        files = {freehand.thread_file(self.paths, cwd, s, a)
                 for cwd in (self.work, other) for s in ("s1", "s2") for a in ("a1", "a2")}
        self.assertEqual(len(files), 8)

    def test_bad_input_launches_nothing(self):
        for kwargs, extra in (({"session": "../x"}, ()), ({"agent": "a b"}, ()), ({"cwd": self.home}, ()),
                              ({"cwd": self.home / ".codex"}, ()), ({}, ("--timeout", "nan")),
                              ({}, ("--timeout", "0"))):
            with self.subTest(kwargs=kwargs, extra=extra):
                with self.assertRaises(ValueError):
                    self.launch(*extra, **kwargs)
        self.assertEqual(self.calls(), [])

    def test_symlinked_thread_state_is_refused(self):
        target = freehand.thread_file(self.paths, self.work, "s1", "a1")
        target.symlink_to(self.bin / "elsewhere")
        with self.assertRaises(ValueError):
            self.launch()
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
