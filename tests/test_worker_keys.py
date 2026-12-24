"""Workers get an API key or token only when the worker_api_keys setting lists it.

The CLIs here are stubs that stand for an API-key-only setup: they work when their vendor's key is in the
environment and report "not logged in" otherwise. No real CLI, network or key is used.
"""
import contextlib, http.client, importlib.util, io, json, os, shutil, socket, subprocess, sys, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agents_inc import doctor, worker_keys
from agents_inc.adapters import claude as claude_adapter, codex as codex_adapter
from agents_inc.adapters.base import run_worker

CLAUDE_NAMES = ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"]
CODEX_NAMES = ["CODEX_API_KEY", "OPENAI_API_KEY"]
VALUES = {name: f"stub-value-{number}" for number, name in enumerate(CLAUDE_NAMES + CODEX_NAMES)}
KEPT = {"CLAUDE_CODE_OAUTH_TOKEN": "stub-oauth"}
URLS = {"claude": "ANTHROPIC_BASE_URL", "codex": "OPENAI_BASE_URL"}
NOTE = "WB_API_KEY_NOT_PASSED"
ENV_DUMP = "import json, os; print(json.dumps(dict(os.environ)))"


@unittest.skipIf(os.name == "nt", "the stub CLIs are shebang scripts")
class WorkerKeyTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.claude = self.stub("claude", self.login_body("ANTHROPIC_API_KEY"))
        self.codex = self.stub("codex", self.login_body("OPENAI_API_KEY"))
        # clear=True: a failed assertion prints the child environment, which must hold stub values only
        env = {"HOME": str(self.root), "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
               **VALUES, **KEPT}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stub(self, name, body, folder=None):
        folder = folder or self.bin
        folder.mkdir(exist_ok=True)
        path = folder / name
        path.write_text(f"#!{sys.executable}\nimport json, os, sys\n{body}\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    @staticmethod
    def login_body(var):
        return (f"if os.environ.get('{var}'):\n    print('PONG')\n    sys.exit(0)\n"
                "print('Not logged in. Please run /login', file=sys.stderr)\nsys.exit(1)")

    def settings(self, content):
        path = self.root / ".config" / "agents-inc" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else json.dumps(content).encode("utf-8"))

    @staticmethod
    def cmd(vendor, exe):
        return worker_keys.Command(vendor, [str(exe)])

    def child_env(self, name, filename=None):
        exe = self.stub(filename or name, ENV_DUMP, self.root / "dump")
        result = run_worker(self.cmd(None if name == "other" else name, exe), "")
        self.assertEqual(result.status, "returned", result.stderr)
        return json.loads(result.output)

    def probe(self, provider):
        return doctor.probe_cli(provider, codex_executable=str(self.codex))

    def test_api_key_only_setup_gets_a_clear_message_before_opt_in(self):
        for provider, var in (("claude", "ANTHROPIC_API_KEY"), ("codex", "OPENAI_API_KEY")):
            with self.subTest(provider=provider):
                record = self.probe(provider)
                self.assertEqual(record["status"], "WB_AUTH_REQUIRED")
                self.assertIn("Not logged in", record["detail"])
                self.assertIn(f"{NOTE}: {var}", record["detail"])
                self.assertIn("worker_api_keys", record["detail"])
                self.assertNotIn(VALUES[var], record["detail"])

    def test_api_key_only_setup_works_after_opt_in(self):
        self.settings({"worker_api_keys": ["ANTHROPIC_API_KEY", "OPENAI_API_KEY"]})
        for provider in ("claude", "codex"):
            with self.subTest(provider=provider):
                record = self.probe(provider)
                self.assertEqual(record["status"], "ok")
                self.assertNotIn(NOTE, record["detail"])

    def test_each_name_alone_is_named_before_opt_in_and_works_after(self):
        """One sign-in name set at a time."""
        for provider, names in (("claude", CLAUDE_NAMES), ("codex", CODEX_NAMES)):
            for name in names:
                with self.subTest(name=name), mock.patch.dict(os.environ):
                    for other in VALUES:
                        if other != name:
                            os.environ.pop(other)
                    self.stub(provider, self.login_body(name))
                    self.settings({})
                    record = self.probe(provider)
                    self.assertEqual(record["status"], "WB_AUTH_REQUIRED")
                    self.assertIn(f"{NOTE}: {name}", record["detail"])
                    self.assertEqual(record["detail"].count(NOTE), 1)
                    self.settings({"worker_api_keys": [name]})
                    self.assertEqual(self.probe(provider)["status"], "ok")

    def test_without_opt_in_no_listed_name_reaches_a_worker(self):
        for name in ("claude", "codex", "other"):
            with self.subTest(worker=name):
                env = self.child_env(name)
                self.assertFalse(set(VALUES) & set(env))
                self.assertEqual({k: env.get(k) for k in KEPT}, KEPT)

    def test_opt_in_passes_a_worker_only_its_own_vendor_key(self):
        self.settings({"worker_api_keys": sorted(VALUES)})
        for name, expected in (("claude", CLAUDE_NAMES), ("codex", CODEX_NAMES), ("other", [])):
            with self.subTest(worker=name):
                self.assertEqual(sorted(set(VALUES) & set(self.child_env(name))), expected)

    def test_opt_in_for_one_key_does_not_pass_the_other(self):
        self.settings({"worker_api_keys": ["OPENAI_API_KEY"]})
        self.assertNotIn("ANTHROPIC_API_KEY", self.child_env("claude"))
        self.assertIn("OPENAI_API_KEY", self.child_env("codex"))

    def test_unusable_setting_passes_nothing(self):
        for content in ({"worker_api_keys": "ANTHROPIC_API_KEY"}, {"worker_api_keys": True},
                        {"worker_api_keys": {"ANTHROPIC_API_KEY": True}}, {"worker_api_keys": [1, None, ["x"]]},
                        ["ANTHROPIC_API_KEY"], b"{", b"\xff\xfe\x00"):
            with self.subTest(content=content):
                self.settings(content)
                self.assertNotIn("ANTHROPIC_API_KEY", self.child_env("claude"))

    def test_message_keeps_stderr_and_only_follows_a_failure(self):
        cases = (("print('own stderr line', file=sys.stderr); sys.exit(1)", "failed", True),
                 ("print('429 rate limit', file=sys.stderr); sys.exit(1)", "paused", False),
                 ("print('PONG'); print('own stderr line', file=sys.stderr)", "returned", False))
        for body, status, noted in cases:
            with self.subTest(status=status):
                exe = self.stub("claude", body, self.root / status)
                result = run_worker(self.cmd("claude", exe), "")
                self.assertEqual(result.status, status)
                self.assertIn("429" if status == "paused" else "own stderr line", result.stderr)
                self.assertEqual(NOTE in result.stderr, noted)
                for value in VALUES.values():
                    self.assertNotIn(value, result.stderr)

    def test_no_message_when_no_key_was_withheld(self):
        exe = self.stub("claude", "sys.exit(1)", self.root / "unset")
        for name in CLAUDE_NAMES:
            os.environ.pop(name)
        self.assertNotIn(NOTE, run_worker(self.cmd("claude", exe), "").stderr)

    def test_the_adapter_names_the_vendor_whatever_the_program_is_called(self):
        self.assertEqual(claude_adapter.build_cmd("haiku").vendor, "claude")
        for filename in ("codex-aarch64-apple-darwin", "codex-0.179.0"):
            with self.subTest(filename=filename):
                exe = self.stub(filename, "sys.exit(1)", self.root / "renamed")
                built = codex_adapter.build_cmd("m", str(exe), str(self.root))
                self.assertIn(f"{NOTE}: ", run_worker(built, "").stderr)
        self.settings({"worker_api_keys": sorted(VALUES)})
        self.assertEqual(sorted(set(VALUES) & set(self.child_env("claude", "claude-wrapper"))), CLAUDE_NAMES)

    def test_the_note_does_not_turn_a_failure_into_a_login_failure(self):
        self.stub("claude", "print('model not found', file=sys.stderr); sys.exit(1)")
        record = self.probe("claude")
        self.assertEqual(record["status"], "WB_CLI_UNSUPPORTED")
        self.assertIn(f"{NOTE}: ", record["detail"])

    def test_a_base_url_with_a_withheld_name_starts_no_worker(self):
        for vendor, names in (("claude", CLAUDE_NAMES), ("codex", CODEX_NAMES)):
            mark = self.root / f"started-{vendor}"
            exe = self.stub(vendor, f"open({str(mark)!r}, 'w').close()\nprint('PONG')", self.root / vendor)
            for name in names:
                with self.subTest(name=name), mock.patch.dict(os.environ, {URLS[vendor]: "http://gateway.invalid"}):
                    for other in VALUES:
                        if other != name:
                            os.environ.pop(other)
                    self.settings({})
                    result = run_worker(self.cmd(vendor, exe), "")
                    self.assertFalse(mark.exists())
                    self.assertEqual(result.status, "failed")
                    for part in (NOTE, name, URLS[vendor], "worker_api_keys"):
                        self.assertIn(part, result.stderr)
                    self.assertNotIn(VALUES[name], result.stderr)
                    self.settings({"worker_api_keys": [name]})
                    self.assertEqual(run_worker(self.cmd(vendor, exe), "").status, "returned")
                    mark.unlink()

    def test_a_base_url_without_any_name_set_starts_the_worker(self):
        exe = self.stub("claude", "print('PONG')", self.root / "plain")
        with mock.patch.dict(os.environ, {URLS["claude"]: "http://gateway.invalid"}):
            for name in CLAUDE_NAMES:
                os.environ.pop(name)
            self.assertEqual(run_worker(self.cmd("claude", exe), "").status, "returned")

    def test_a_settings_file_with_a_byte_order_mark_is_read(self):
        self.settings(b"\xef\xbb\xbf" + json.dumps({"worker_api_keys": ["ANTHROPIC_API_KEY"]}).encode())
        self.assertIn("ANTHROPIC_API_KEY", self.child_env("claude"))

    def test_a_wrong_setting_is_named(self):
        secretish = "sk-stub-not-a-real-value"
        for content, part in (({"worker_api_keys": "ANTHROPIC_API_KEY"}, "must be a JSON list"),
                              ({"worker_api_keys": ["ANTHROPIC_APIKEY"]}, "ANTHROPIC_APIKEY"),
                              ({"worker_api_keys": [secretish]}, "not a variable name"),
                              ({"worker_api_key": ["ANTHROPIC_API_KEY"]}, "worker_api_key"),
                              (b"{", "cannot be read")):
            with self.subTest(part=part):
                self.settings(content)
                problems = " ".join(worker_keys.problems())
                self.assertIn(part, problems)
                self.assertNotIn(secretish, problems)
                record = self.probe("claude")
                self.assertIn(part, record["detail"])
        self.settings({"worker_api_keys": ["ANTHROPIC_API_KEY"], "other": 1})
        self.assertEqual(worker_keys.problems(), [])

    def test_openrouter_probe_gets_none_of_the_names(self):
        self.settings({"worker_api_keys": sorted(VALUES)})
        seen = []

        def runner(argv, **kwargs):
            seen.append(kwargs["env"])
            return SimpleNamespace(returncode=0, stdout="PONG\nPOSITIVE", stderr="")

        doctor.probe_openrouter_models(self.root, runner=runner)
        self.assertTrue(seen)
        for env in seen:
            self.assertFalse(set(VALUES) & set(env))


REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "skills" / "codex-bridge" / "scripts"
FREE = {"OPENROUTER_API_KEY": "stub-or", "MISTRAL_API_KEY": "stub-mi", "GEMINI_API_KEY": "stub-ge"}
WATCH = sorted([*VALUES, *KEPT, *FREE])
ALWAYS = sorted([*KEPT, *FREE])


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def names_of(env):
    """Watched names that an environment holds. Assertions compare names only, never an environment."""
    return sorted(set(WATCH) & set(env))


@unittest.skipIf(os.name == "nt", "the stub CLIs are shebang scripts and several routes are shell scripts")
class LaunchRouteTest(unittest.TestCase):
    """Each launch route, with every name set: what the started program gets."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.bin, self.work = self.root / "bin", self.root / "work"
        self.bin.mkdir()
        self.work.mkdir()
        self.seen = self.root / "seen"
        for name in ("claude", "codex"):
            self.stub(name)
        env = {"HOME": str(self.root), "USERPROFILE": str(self.root), "TMPDIR": str(self.root),
               "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""), "AGENTS_INC_ALLOW_SANDBOXED": "1",
               **VALUES, **KEPT, **FREE}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stub(self, name, rc=0, say="PONG"):
        """A CLI that writes the watched names it got, never their values."""
        path = self.bin / name
        path.write_text(
            f"#!{sys.executable}\nimport os, sys\n"
            f"got = ' '.join(n for n in {WATCH!r} if n in os.environ)\n"
            f"open({str(self.seen)!r} + ('.help' if '--help' in sys.argv else ''), 'w').write(got)\n"
            f"if '-o' in sys.argv:\n    open(sys.argv[sys.argv.index('-o') + 1], 'w').write({say!r})\n"
            f"print({say!r})\nsys.exit({rc})\n", encoding="utf-8")
        path.chmod(0o755)
        return path

    def got(self):
        return self.seen.read_text(encoding="utf-8").split()

    def opt_in(self, *names):
        path = self.root / ".config" / "agents-inc" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"worker_api_keys": list(names)}), encoding="utf-8")

    def expected(self, vendor):
        """The names a worker of this vendor gets when all four are listed."""
        own = {"claude": CLAUDE_NAMES, "codex": CODEX_NAMES, None: []}[vendor]
        return sorted([*own, *ALWAYS])

    def check(self, vendor, launch):
        """launch() returns the watched names its worker got: withheld by default, the vendor's own once listed."""
        self.opt_in()
        self.assertEqual(launch(), ALWAYS)
        self.opt_in(*VALUES)
        self.assertEqual(launch(), self.expected(vendor))

    def no_values(self, text):
        for value in VALUES.values():
            self.assertNotIn(value, text)

    def shell(self, script, *args):
        done = subprocess.run(["bash", str(script), *args], capture_output=True, text=True, encoding="utf-8", cwd=str(REPO),
                              stdin=subprocess.DEVNULL, timeout=60)
        self.no_values(done.stdout + done.stderr)
        return done

    def test_free_provider_wrappers(self):
        from agents_inc.install.free_launch import wrapper_env
        from agents_inc.install.free_launch import FREE_MODELS
        slug = next(iter(FREE_MODELS))
        self.check(None, lambda: names_of(wrapper_env(slug, None)))

    def test_dispatch_claude_delegate_and_lead(self):
        from agents_inc.install import dispatch
        seen, result = [], {"rc": 0}

        def popen(argv, **kwargs):
            seen.append(names_of(kwargs.get("env", os.environ)))
            proc = SimpleNamespace(pid=0, returncode=None)

            def communicate(input=None, timeout=None):
                proc.returncode = result["rc"]
                return "{}", "boom" if result["rc"] else ""
            proc.communicate = communicate
            return proc

        def launch(**extra):
            with mock.patch.object(dispatch.subprocess, "Popen", side_effect=popen):
                return dispatch.launch("claude", "haiku", "low", self.work, "p", self.root, **extra)

        for extra in ({}, {"lead_dir": self.root}):
            with self.subTest(lead=bool(extra)):
                self.check("claude", lambda: (launch(**extra), seen[-1])[1])
        result["rc"] = 1
        self.opt_in()
        stderr = launch()["stderr"]
        self.assertIn(NOTE, stderr)
        self.assertIn("worker_api_keys", stderr)
        self.no_values(stderr)
        with mock.patch.dict(os.environ, {URLS["claude"]: "http://gateway.invalid"}):
            count = len(seen)
            with self.assertRaisesRegex(RuntimeError, NOTE):
                launch()
            self.assertEqual(len(seen), count)

    def run_codex(self, **extra):
        from agents_inc.install import runtime
        from agents_inc.install.receipt import InstallReceipt
        receipt = InstallReceipt(release_hash="a" * 64, python_path=Path(sys.executable),
                                 codex_path=self.bin / "codex")
        efforts = {slug: ["medium"] for slug in runtime.load_model_map().values()}
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = runtime.run_codex("astra", "medium", self.work, io.StringIO("brief"), receipt, efforts, **extra)
        self.no_values(out.getvalue() + err.getvalue())
        return rc, err.getvalue()

    def test_run_codex_and_thread(self):
        for extra in ({}, {"resume_thread": "thread-1"}):
            with self.subTest(extra=extra):
                self.check("codex", lambda: (self.run_codex(**extra), self.got())[1])
        self.opt_in()
        self.stub("codex", rc=1)
        rc, err = self.run_codex()
        self.assertIn(NOTE, err)
        self.seen.write_text("not started", encoding="utf-8")
        with mock.patch.dict(os.environ, {URLS["codex"]: "http://gateway.invalid"}):
            rc, err = self.run_codex()
        self.assertEqual(rc, 126)
        self.assertIn(NOTE, err)
        # a dispatch status line shows the first line only, so a refused start leads with the reason
        self.assertTrue(worker_keys.add_note(err).startswith(NOTE))
        self.assertEqual(self.seen.read_text(encoding="utf-8"), "not started")

    def test_bridge_server_calls(self):
        import bridge

        def call(rc=0):
            seen = []

            def run(cmd, **kwargs):
                seen.append(names_of(kwargs.get("env", os.environ)))
                return subprocess.CompletedProcess(cmd, rc, "", "boom" if rc else "")

            with mock.patch.object(bridge.subprocess, "run", run):
                return seen, bridge.run_codex_cli(["codex", "exec"])

        self.check("codex", lambda: call()[0][-1])
        self.opt_in()
        stderr = call(rc=1)[1].stderr
        self.assertIn(NOTE, stderr)
        self.no_values(stderr)

    def test_bridge_server_does_not_start_with_a_base_url(self):
        import threading
        import bridge
        sock = socket.socket()
        try:
            sock.bind(("127.0.0.1", 0))
        except PermissionError:
            self.skipTest("local port binding refused (sandbox)")
        finally:
            sock.close()
        server = bridge.CodexBridgeServer(("127.0.0.1", 0), bridge.CodexBridgeHandler)
        server.thread_id = "kept-thread"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        with mock.patch.dict(os.environ, {URLS["codex"]: "http://gateway.invalid", "CODEX_BRIDGE_TOKEN": "tok"}), \
                mock.patch.object(bridge.subprocess, "run") as run:
            conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
            conn.request("POST", "/prompt", json.dumps({"prompt": "hi"}),
                         {"X-Auth-Token": "tok", "Content-Type": "application/json"})
            response = conn.getresponse()
            body = response.read().decode()
            conn.close()
        self.assertEqual(response.status, 502)
        self.assertIn(NOTE, body)
        self.no_values(body)
        self.assertEqual(server.thread_id, "kept-thread")
        run.assert_not_called()

    def test_job_runner(self):
        runner = load("keys_agent_runner", SCRIPTS / "agent_runner.py")

        class Started(BaseException):
            pass

        def detached():
            seen = []
            with mock.patch.object(runner.subprocess, "Popen",
                                   side_effect=lambda cmd, **kw: seen.append(names_of(kw.get("env", os.environ)))):
                runner.start_job({"id": "j1"})
            return seen[0]

        def attempt():
            seen = []

            def run(cmd, **kwargs):
                seen.append(names_of(kwargs.get("env", os.environ)))
                raise Started

            with mock.patch.object(runner, "read_job", return_value={"id": "j1", "status": "queued"}), \
                    mock.patch.object(runner, "save_job"), mock.patch.object(runner, "ensure_mode"), \
                    mock.patch.object(runner, "job_dir", return_value=self.root), \
                    mock.patch.object(runner, "make_command", return_value=["x"]), \
                    mock.patch.object(runner.subprocess, "run", run), self.assertRaises(Started):
                runner.run_worker("j1")
            return seen[0]

        for launch in (detached, attempt):
            with self.subTest(launch=launch.__name__):
                self.opt_in(*VALUES)
                self.assertEqual(launch(), ALWAYS)

    def test_codexagent_script(self):
        script = SCRIPTS / "codexagent.sh"
        self.check("codex", lambda: (self.assertEqual(self.shell(script, "--slug", "m", "hi").returncode, 0),
                                     self.got())[1])
        self.opt_in()
        self.stub("codex", rc=1)
        self.assertIn(NOTE, self.shell(script, "--slug", "m", "hi").stderr)
        self.seen.write_text("not started", encoding="utf-8")
        with mock.patch.dict(os.environ, {URLS["codex"]: "http://gateway.invalid"}):
            done = self.shell(script, "--slug", "m", "hi")
        self.assertEqual(done.returncode, 126)
        self.assertIn(NOTE, done.stderr)
        self.assertEqual(self.seen.read_text(encoding="utf-8"), "not started")

    def test_quota_probe_script(self):
        script = SCRIPTS / "quota_probe.sh"
        self.check("codex", lambda: (self.shell(script), self.got())[1])
        self.opt_in()
        self.shell(script)
        self.assertEqual(Path(f"{self.seen}.help").read_text(encoding="utf-8").split(), ALWAYS)  # the help calls too
        self.stub("codex", rc=1, say="Not logged in")
        self.assertIn(NOTE, self.shell(script).stderr)

    def test_at_route_script(self):
        script = SCRIPTS / "at_route.sh"
        self.check("claude", lambda: (self.shell(script, "haiku", "hi"), self.got())[1])
        self.opt_in()
        self.stub("claude", rc=1, say="Not logged in")
        done = self.shell(script, "haiku", "hi")
        self.assertIn(NOTE, done.stdout + done.stderr)

    def copy_tree(self, name, *folders):
        root = self.root / name
        for folder in folders:
            shutil.copytree(REPO / folder, root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        return root / "skills" / "codex-bridge" / "scripts"

    def test_at_route_free_provider_branches_get_none_of_the_names(self):
        scripts = self.copy_tree("release", "skills/codex-bridge", "agents_inc")
        for wrapper in ("gask.sh", "mask.sh", "oask.sh"):
            shutil.copy(self.bin / "codex", scripts / wrapper)  # the stub that writes the names it got
        self.opt_in(*VALUES)
        for alias in ("gemini", "mistral", "openrouter"):
            with self.subTest(alias=alias):
                self.seen.write_text("not-started", encoding="utf-8")
                self.shell(scripts / "at_route.sh", alias, "hi")
                self.assertEqual(self.got(), ALWAYS)

    def test_at_route_persistent_start_line_unsets_the_withheld_names(self):
        def start_line():
            done = subprocess.run(["bash", str(SCRIPTS / "at_route.sh")], input=json.dumps({"prompt": "@@haiku hi"}),
                                  capture_output=True, text=True, encoding="utf-8", cwd=str(self.root), timeout=60)
            self.no_values(done.stdout + done.stderr)
            return next((line for line in done.stdout.splitlines() if "claude --bg -n at-haiku" in line), "")

        self.opt_in("ANTHROPIC_API_KEY")
        line = start_line()
        self.assertIn("claude --bg -n at-haiku --model ", line)
        self.assertIn("env -u ANTHROPIC_AUTH_TOKEN", line)
        self.assertNotIn("-u ANTHROPIC_API_KEY", line)
        with mock.patch.dict(os.environ, {URLS["claude"]: "http://gateway.invalid"}):
            self.opt_in()
            self.seen.write_text("not-started", encoding="utf-8")
            self.assertEqual(start_line(), "")  # no side session when a worker must not start
            self.assertEqual(self.seen.read_text(encoding="utf-8"), "not-started")

    def test_mcp_login_hint_skips_the_key_note(self):
        mcp = load("keys_mcp_auth", REPO / "skills" / "codex-bridge" / "mcp" / "codex_agent_mcp.py")
        self.opt_in()
        note = worker_keys.note(["OPENAI_API_KEY"])
        for text in (f"could not write output\n{note}", worker_keys.blocked_message("codex", ["OPENAI_API_KEY"])):
            self.assertFalse(mcp._codex_auth_failed(text))
        self.assertTrue(mcp._codex_auth_failed(f"401 Unauthorized\n{note}"))

    def test_copied_skill_folder_without_agents_inc(self):
        scripts = self.copy_tree("copy", "skills/codex-bridge")
        runner = load("keys_copied_runner", scripts / "agent_runner.py")
        seen = []
        with mock.patch.object(runner.subprocess, "Popen",
                               side_effect=lambda cmd, **kw: seen.append(names_of(kw.get("env", os.environ)))):
            runner.start_job({"id": "j1"})
        self.assertEqual(seen, [ALWAYS])
        done = self.shell(scripts / "codexagent.sh", "--slug", "m", "hi")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.got(), ALWAYS)
        self.seen.write_text("not-started", encoding="utf-8")
        with mock.patch.dict(os.environ, {URLS["codex"]: "http://gateway.invalid"}):
            done = self.shell(scripts / "codexagent.sh", "--slug", "m", "hi")
        self.assertEqual(done.returncode, 126)
        self.assertIn(NOTE, done.stderr)
        self.assertEqual(self.seen.read_text(encoding="utf-8"), "not-started")

    def test_script_output_has_unix_line_ends(self):
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="utf-8", newline="\r\n")  # what a native Windows Python does
        with contextlib.redirect_stdout(out):
            self.assertEqual(worker_keys.main(["drop", "claude"]), 0)
            out.flush()
        self.assertIn(b"\n", raw.getvalue())
        self.assertNotIn(b"\r", raw.getvalue())

    def python3_that_prints(self, change):
        """A python3 on PATH that runs the real one and changes its output with `change`, an expression over `out`."""
        (self.bin / "python3").write_text(
            f"#!{sys.executable}\nimport subprocess, sys\n"
            f"done = subprocess.run([{sys.executable!r}, *sys.argv[1:]], stdout=subprocess.PIPE)\n"
            f"out = done.stdout\nsys.stdout.buffer.write({change})\nsys.exit(done.returncode)\n", encoding="utf-8")
        (self.bin / "python3").chmod(0o755)

    def each_shell_start(self, check):
        """For each script that drops names, check([what its worker got, what its help calls got])."""
        help_seen = self.seen.parent / "seen.help"
        for script, args in (("codexagent.sh", ("--slug", "m", "hi")), ("quota_probe.sh", ()),
                             ("at_route.sh", ("haiku", "hi"))):
            with self.subTest(script=script):
                self.seen.write_text("not-started", encoding="utf-8")
                help_seen.write_text("not-started", encoding="utf-8")
                self.shell(SCRIPTS / script, *args)
                check([path.read_text(encoding="utf-8") for path in (self.seen, help_seen)])

    def test_shell_routes_with_windows_line_ends_pass_none_of_the_names(self):
        self.python3_that_prints("out.replace(b'\\r\\n', b'\\n').replace(b'\\n', b'\\r\\n')")
        def none_of_the_names(starts):  # not started, or started without them
            for got in starts:
                self.assertFalse(set(got.split()) & set(VALUES))
        self.each_shell_start(none_of_the_names)

    def test_shell_routes_stop_at_a_name_they_do_not_know(self):
        self.python3_that_prints("b'NOT_A_KNOWN_NAME\\n' if 'drop' in sys.argv else out")
        self.each_shell_start(lambda starts: self.assertEqual(starts, ["not-started", "not-started"]))

    def test_refused_start_says_what_to_do(self):
        text = worker_keys.blocked_message("claude", ["ANTHROPIC_API_KEY"])
        self.assertTrue(text.startswith(f"{NOTE}: ANTHROPIC_API_KEY withheld from workers. Not started: "
                                        "ANTHROPIC_BASE_URL is set, so the subscription login would go to that address."))
        self.assertIn("To use that address with your key, list the name in worker_api_keys "
                      "(~/.config/agents-inc/settings.json).", text)
        self.assertTrue(text.endswith("To use the subscription, unset ANTHROPIC_BASE_URL."))

    def test_doctor_login_question_gets_no_unlisted_key(self):
        from agents_inc.install import doctor as install_doctor
        for listed, names in (((), []), (("ANTHROPIC_API_KEY",), ["ANTHROPIC_API_KEY"])):
            self.opt_in(*listed)
            seen = []

            def run(argv, **kw):
                seen.append(sorted(set(kw["env"]) & set(VALUES)))
                return SimpleNamespace(returncode=0, stdout='{"loggedIn": true}', stderr="")
            install_doctor._claude_login_item(self.root, run, lambda name: "/opt/x/claude")
            self.assertEqual(seen, [names])

    def test_antigravity_runner_script(self):
        agy = load("keys_agy_run", REPO / "scripts" / "agy_run.py")
        self.opt_in(*VALUES)
        rc, _ = agy.run([str(self.bin / "codex")], 30)
        self.assertEqual(rc, 0)
        self.assertEqual(self.got(), ALWAYS)

    def test_isolation_probe_script(self):
        script = REPO / "scripts" / "isolation_probe.sh"
        # Claude only: the script's codex branch builds its command without the executable the adapter requires.
        self.check("claude", lambda: (self.shell(script, "claude"), self.got())[1])

    def test_mcp_preflight_names_the_setting(self):
        mcp = load("keys_mcp", REPO / "skills" / "codex-bridge" / "mcp" / "codex_agent_mcp.py")
        self.opt_in()
        refused = mcp.token_preflight({"OPENAI_API_KEY": VALUES["OPENAI_API_KEY"]}, str(self.root))
        self.assertIn("worker_api_keys", refused)
        self.no_values(refused)
        self.opt_in("OPENAI_API_KEY")
        self.assertEqual(mcp.token_preflight({"OPENAI_API_KEY": VALUES["OPENAI_API_KEY"]}, str(self.root)), "")

    def test_doctor_line_and_live_probe_follow_the_setting(self):
        import dataclasses
        from agents_inc.install import doctor as install_doctor
        from test_install_doctor import HOST, DoctorWarningsTest
        fixture = DoctorWarningsTest()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        receipt = dataclasses.replace(install_doctor.InstallReceipt.load(fixture.paths.receipt),
                                      codex_path=self.bin / "codex")
        for listed, state in (((), "withheld"), (tuple(VALUES), "passed")):
            with self.subTest(state=state):
                self.opt_in(*listed)
                probed = []

                def runner(argv, **kwargs):
                    if kwargs.get("input") == "Reply PONG":
                        probed.append(names_of(kwargs["env"]))
                    return SimpleNamespace(returncode=0, stdout="PONG", stderr="")

                with mock.patch.object(install_doctor.InstallReceipt, "load", return_value=receipt), \
                        mock.patch.object(install_doctor, "build_codex_argv", return_value=["x"]):
                    report = install_doctor.check_install(fixture.paths, live_model="astra", runner=runner,
                                                          models=[], **HOST)
                line = next((item for item in report.items if item.name == "worker-keys"), None)
                self.assertIsNotNone(line)
                for name in VALUES:
                    self.assertIn(f"{name} {state}", line.detail)
                printed = install_doctor.item_line(line)
                self.assertIn(line.detail, printed)
                self.no_values(printed)
                self.assertEqual(probed, [CODEX_NAMES if listed else []])
        path = self.root / ".config" / "agents-inc" / "settings.json"
        path.write_text('{"worker_api_keys": "OPENAI_API_KEY"}', encoding="utf-8")
        with mock.patch.object(install_doctor.InstallReceipt, "load", return_value=receipt):
            report = install_doctor.check_install(
                fixture.paths, models=[], runner=lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""), **HOST)
        line = next(item for item in report.items if item.name == "worker-keys")
        self.assertEqual(line.result, "warn")
        self.assertIn("worker_api_keys must be a JSON list", install_doctor.item_line(line))


class ScrubbedPathsTest(unittest.TestCase):
    """The setting does not widen the launch paths that already build a minimal environment."""

    def test_opt_in_does_not_widen_broker_or_lead_env(self):
        from agents_inc.install.dispatch import worker_env
        from agents_inc.install.runtime import lead_env
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / ".config" / "agents-inc" / "settings.json"
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({"worker_api_keys": sorted(VALUES)}), encoding="utf-8")
            base = {"HOME": raw, **VALUES}
            with mock.patch.dict(os.environ, {"HOME": raw, "USERPROFILE": raw, **VALUES}, clear=True):
                for env in (worker_env("/x/claude", base), lead_env(Path("/x/codex"), Path(raw), base)):
                    self.assertFalse(set(VALUES) & set(env))


if __name__ == "__main__":
    unittest.main()
