"""Workers get an API key or token only when the worker_api_keys setting lists it.

The CLIs here are stubs that stand for an API-key-only setup: they work when their vendor's key is in the
environment and report "not logged in" otherwise. No real CLI, network or key is used.
"""
import json, os, sys, tempfile, unittest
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
