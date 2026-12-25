"""D113: repair updates outdated host CLIs with stored consent. Offline: the CLIs, npm and brew are files that are
never executed; every process goes to a fake `run` and every registry lookup to a fake `fetch`."""
import argparse
import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from agents_inc.install import cli, cli_update, doctor, host_cli
from agents_inc.install.paths import InstallPaths

CODEX = "@openai/codex"
CLAUDE = "@anthropic-ai/claude-code"
NPM_CODEX = "npm install -g @openai/codex@latest"
LATEST = {CODEX: "0.179.0", CLAUDE: "2.1.0"}


class Stdin(io.StringIO):
    def __init__(self, text="", tty=True):
        super().__init__(text)
        self.tty, self.reads = tty, 0

    def isatty(self):
        return self.tty

    def readline(self, *a):
        self.reads += 1
        return super().readline(*a)


class Stdout(io.StringIO):
    def __init__(self, tty=True):
        super().__init__()
        self.tty = tty

    def isatty(self):
        return self.tty


class Run:
    """Fake subprocess.run. `--version` prints the fake CLI file; an update rewrites it to `after`."""
    def __init__(self, test, after=None, code=0, output="", raises=None, catalog_code=0, catalog_raises=None):
        self.test, self.after, self.code, self.output = test, dict(LATEST) if after is None else after, code, output
        self.raises, self.catalog_code, self.catalog_raises = raises or {}, catalog_code, catalog_raises
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.test.assertIsInstance(argv, list)
        self.test.assertNotIn("shell", kwargs)
        self.test.assertNotIn("sudo", argv)
        self.test.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.test.assertTrue(kwargs["timeout"])
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, Path(argv[0]).read_text(encoding="utf-8"), "")
        self.calls.append((argv, kwargs))
        if argv[1:] == ["debug", "models"]:
            if self.catalog_raises: raise self.catalog_raises
            return subprocess.CompletedProcess(argv, self.catalog_code)
        pkg = CODEX if argv[-1] in (CODEX + "@latest", "codex") else CLAUDE
        if pkg in self.raises: raise self.raises[pkg]
        if pkg in self.after and pkg in self.test.binaries:
            self.test.binaries[pkg].write_text(f"new {self.after[pkg]}\n", encoding="utf-8")
        return subprocess.CompletedProcess(argv, self.code, "", self.output)

    def updates(self):
        return [[Path(argv[0]).name, *argv[1:]] for argv, _ in self.calls]


@unittest.skipIf(os.name == "nt", "requires Unix executable bits and symlinks")
class CliUpdateTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raw = Path(tmp.name).resolve()
        self.bin = self.raw / "bin"
        self.bin.mkdir()
        self.path = str(self.bin)
        self.home = self.raw / "home"
        self.home.mkdir()
        self.paths = InstallPaths.for_home(self.home)
        self.binaries = {}
        self.file(self.bin / "npm", "")
        self.file(self.bin / "brew", "")
        # Nothing here may start a real process or reach the network, even by a path the test did not inject.
        for patch in (mock.patch.object(subprocess, "run", side_effect=AssertionError("real process")),
                      mock.patch.object(host_cli, "_fetch")):
            fake = patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(fake.assert_not_called)  # lookup swallows fetch errors, so check the call itself

    def file(self, target, text):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        target.chmod(0o700)
        return target

    def cli(self, name="codex", method="npm", version="0.178.0"):
        pkg = host_cli.CLIS[name][0]
        where = {"npm": f"lib/node_modules/{pkg}/bin", "brew": f"Cellar/{name}/1/bin", "unknown": "plain"}[method]
        self.binaries[pkg] = self.file(self.raw / where / name, f"{name} {version}\n")
        (self.bin / name).symlink_to(self.binaries[pkg])

    def both(self):
        self.cli("codex")
        self.cli("claude", "brew", "2.0.0")

    def update(self, run=None, answer="", flag=None, tty=True, out_tty=True, env=None, latest=None):
        run = run or Run(self)
        stdin, out = Stdin(answer, tty), Stdout(out_tty)
        with redirect_stdout(out):
            cli_update.run(self.paths, flag, stdin=stdin, run=run, fetch=(latest or LATEST).get, path=self.path,
                           now=1000.0, env={} if env is None else env)
        return run, out.getvalue(), stdin

    def stored(self):
        return json.loads(self.paths.settings.read_text(encoding="utf-8"))

    def settings(self, text):
        self.paths.settings.parent.mkdir(parents=True, exist_ok=True)
        self.paths.settings.write_text(text, encoding="utf-8")

    def test_mode_defaults_to_ask_when_missing_or_invalid(self):
        self.assertEqual(cli_update.load_mode(self.paths), "ask")
        for text in ("{}", '{"cli_updates": "yes"}', "[]", "not json"):
            self.settings(text)
            self.assertEqual(cli_update.load_mode(self.paths), "ask", text)
        self.settings('{"cli_updates": "off"}')
        self.assertEqual(cli_update.load_mode(self.paths), "off")

    def test_prompt_lists_each_cli_command_and_the_catalog_step(self):
        self.both()
        run, out, stdin = self.update(answer="\n")
        self.assertIn(f"  codex 0.178.0 < 0.179.0: {NPM_CODEX}\n", out)
        self.assertIn("then: codex debug models", out)
        self.assertIn("  claude 2.0.0 < 2.1.0: brew upgrade claude-code\n", out)
        self.assertIn("agents-inc repair --cli-updates off", out)
        self.assertIn("with `codex debug models` after a codex one", out)
        self.assertEqual((out.count("[a/o/N]"), stdin.reads, run.calls), (1, 1, []))

    def test_default_no_runs_and_stores_nothing(self):
        self.cli()
        for answer in ("", "\n", "n\n", "yes\n"):
            run, _, _ = self.update(answer=answer)
            self.assertEqual(run.calls, [], answer)
        self.assertFalse(self.paths.settings.exists())

    def test_once_runs_and_stores_nothing(self):
        self.cli()
        run, out, _ = self.update(answer="o\n")
        self.assertEqual(run.updates(), [["npm", "install", "-g", "@openai/codex@latest"], ["codex", "debug", "models"]])
        self.assertIn("updated codex: 0.178.0 -> 0.179.0", out)
        self.assertNotIn("restart", out)
        self.assertEqual(run.calls[0][1]["timeout"], cli_update.TIMEOUT)
        self.assertFalse(self.paths.settings.exists())

    def test_always_stores_auto_and_keeps_other_keys(self):
        self.cli()
        self.settings('{"agent_gate": "enforce", "roles": {"a": 1}}')
        run, _, _ = self.update(answer="a\n")
        self.assertEqual(len(run.calls), 2)
        self.assertEqual(self.stored(), {"agent_gate": "enforce", "roles": {"a": 1}, "cli_updates": "auto"})

    def test_auto_runs_without_a_tty_or_a_question_and_leaves_no_warning(self):
        self.both()
        self.settings('{"cli_updates": "auto"}')
        run, out, stdin = self.update(tty=False, out_tty=False)
        self.assertEqual(run.updates(), [["npm", "install", "-g", "@openai/codex@latest"], ["codex", "debug", "models"],
                                         ["brew", "upgrade", "claude-code"]])
        self.assertIn(f"running: {NPM_CODEX}\n", out)
        self.assertIn("running: codex debug models\n", out)
        self.assertIn("running: brew upgrade claude-code\n", out)
        self.assertIn("open Claude Code sessions keep the old version until you restart them.", out)
        self.assertEqual(stdin.reads, 0)
        recs = host_cli.cached(self.paths.state, 1000.0, path=self.path)
        self.assertEqual([(r["installed"], r["stale"]) for r in recs.values()], [("0.179.0", False), ("2.1.0", False)])
        warnings = doctor.cli_warnings(self.paths, models=[], live=False, path=self.path, now=1000.0)
        self.assertFalse([w for w in warnings if w.startswith(("HOST_CLI_OUTDATED", "HOST_CLI_RECORD_STALE"))])

    def test_ask_needs_a_tty_on_both_ends(self):
        self.cli()
        for tty, out_tty in ((False, True), (True, False), (False, False)):
            run, out, stdin = self.update(answer="a\n", tty=tty, out_tty=out_tty)
            self.assertEqual((run.calls, out, stdin.reads), ([], "", 0))
        self.assertFalse(self.paths.settings.exists())

    def test_off_runs_nothing(self):
        self.cli()
        self.settings('{"cli_updates": "off"}')
        run, out, stdin = self.update(answer="a\n")
        self.assertEqual((run.calls, out, stdin.reads), ([], "", 0))

    def test_flag_is_stored_and_applied_in_the_same_run(self):
        self.cli()
        self.settings('{"cli_updates": "off", "agent_gate": "off"}')
        run, _, stdin = self.update(flag="auto", tty=False)
        self.assertEqual((len(run.calls), stdin.reads), (2, 0))
        self.assertEqual(self.stored(), {"cli_updates": "auto", "agent_gate": "off"})
        run, _, _ = self.update(flag="off")
        self.assertEqual((run.calls, self.stored()["cli_updates"]), ([], "off"))

    def test_corrupt_settings_file_is_untouched(self):
        self.cli()
        self.settings("{not json")
        _, out, _ = self.update(answer="a\n")
        self.assertIn("cli_updates=auto not stored", out)
        self.assertIn("updated codex", out)
        self.assertEqual(self.paths.settings.read_text(encoding="utf-8"), "{not json")
        self.binaries[CODEX].write_text("codex 0.178.0\n", encoding="utf-8")
        _, out, _ = self.update(flag="auto")
        self.assertIn("not stored", out)
        self.assertEqual(self.paths.settings.read_text(encoding="utf-8"), "{not json")

    def test_nothing_outdated_or_unknown_version_is_silent(self):
        self.cli(version="0.179.0")
        self.cli("claude", "brew", "unreadable")
        for flag in (None, "auto"):
            run, out, stdin = self.update(flag=flag)
            self.assertEqual((run.calls, out, stdin.reads), ([], "", 0))

    def test_opt_out_runs_nothing(self):
        self.cli()
        run, out, stdin = self.update(flag="auto", env={"AGENTS_INC_NO_UPDATE_CHECK": "1"})
        self.assertEqual((run.calls, out, stdin.reads), ([], "", 0))
        self.assertFalse((self.paths.state / host_cli.RECORD).exists())

    def test_exit_0_with_an_unchanged_version_is_not_reported_as_updated(self):
        self.cli()
        run, out, _ = self.update(Run(self, after={}), flag="auto")
        self.assertIn("WARNING: codex not updated (exit 0); version found: 0.178.0, wanted 0.179.0", out)
        self.assertIn(f"Run by hand: {NPM_CODEX}", out)
        self.assertNotIn("updated codex:", out)
        self.assertEqual(len(run.calls), 1)  # no catalog refresh without a verified update

    def test_one_failure_shows_the_output_tail_and_does_not_stop_the_other(self):
        self.both()
        run = Run(self, after={CLAUDE: "2.1.0"}, code=1, output="\n".join(f"line{i}" for i in range(9)))
        _, out, _ = self.update(run, flag="auto")
        self.assertIn("codex not updated (exit 1)", out)
        self.assertIn("    line8", out)
        self.assertNotIn("line3", out)
        self.assertIn("updated claude: 2.0.0 -> 2.1.0", out)  # the probed version decides, not the exit code
        self.assertNotIn("debug", [part for argv in run.updates() for part in argv])

    def test_timeout_and_start_failure_do_not_stop_the_other(self):
        for error, text in ((subprocess.TimeoutExpired("npm", cli_update.TIMEOUT), "timed out after 600s"),
                            (OSError("boom"), "could not start: boom")):
            self.setUp()
            self.both()
            _, out, _ = self.update(Run(self, raises={CODEX: error}), flag="auto")
            self.assertIn(f"codex not updated ({text})", out)
            self.assertIn("updated claude", out)

    def test_unknown_method_prints_the_command_and_runs_nothing(self):
        self.cli(method="unknown")
        run, out, stdin = self.update(flag="auto")
        self.assertIn("install method unknown", out)
        self.assertIn(NPM_CODEX, out)
        self.assertEqual((run.calls, stdin.reads), ([], 0))
        run, out, stdin = self.update(flag="ask", answer="a\n")
        self.assertEqual((run.calls, stdin.reads), ([], 0))

    def test_missing_npm_gives_a_clear_message(self):
        self.cli()
        (self.bin / "npm").unlink()
        run, out, _ = self.update(flag="auto")
        self.assertIn(f"(npm is not on PATH); run by hand: {NPM_CODEX}", out)
        self.assertEqual(run.calls, [])

    def test_argv_matches_the_printed_command(self):
        for method in ("npm", "brew"):
            for pkg, brew in host_cli.CLIS.values():
                argv = cli_update.update_argv(method, method, pkg, brew)
                self.assertEqual(" ".join(argv), host_cli.update_command(method, pkg, brew))

    def test_catalog_refresh_env_and_discarded_output(self):
        self.cli()
        run, _, _ = self.update(flag="auto", env={"CODEX_HOME": "/elsewhere", "KEEP": "1"})
        kwargs = run.calls[-1][1]
        self.assertEqual(kwargs["env"], {"KEEP": "1", "HOME": str(self.home)})
        self.assertEqual((kwargs["stdout"], kwargs["stderr"]), (subprocess.DEVNULL, subprocess.DEVNULL))
        self.assertEqual(kwargs["timeout"], cli_update.CATALOG_TIMEOUT)

    def test_catalog_refresh_failure_is_one_warning(self):
        cases = ({"catalog_code": 2}, {"catalog_raises": subprocess.TimeoutExpired("codex", 1)},
                 {"catalog_raises": OSError("boom")})
        for case in cases:
            self.setUp()
            self.cli()
            _, out, _ = self.update(Run(self, **case), flag="auto")
            self.assertIn("updated codex", out)
            warnings = [line for line in out.splitlines() if line.startswith("WARNING:")]
            self.assertEqual(len(warnings), 1, out)
            self.assertIn("Run by hand: codex debug models", warnings[0])

    def repair(self, run, answer="", **flags):
        """cli._repair end to end after a successful install, with PATH, process and registry all fake."""
        args = argparse.Namespace(command="repair", **flags)
        out = Stdout()
        refresh = host_cli.refresh  # its `run` default binds at import, so the warnings pass needs the fake injected
        with mock.patch.object(host_cli, "refresh", lambda *a, **k: refresh(*a, **{"run": run, **k})), \
             mock.patch.object(cli, "install", return_value=0), mock.patch.object(cli, "_paths", return_value=self.paths), \
             mock.patch.object(subprocess, "run", run), mock.patch.object(host_cli, "_fetch", LATEST.get), \
             mock.patch.dict(os.environ, {"PATH": self.path, "AGENTS_INC_NO_UPDATE_CHECK": "0"}), \
             mock.patch("sys.stdin", Stdin(answer)), redirect_stdout(out):
            code = cli._repair(args)
        return code, out.getvalue()

    def test_repair_yes_alone_does_not_update(self):
        self.cli()
        run = Run(self)
        code, out = self.repair(run, yes=True, cli_updates=None)
        self.assertEqual((code, run.calls), (0, []))
        self.assertIn("[a/o/N]", out)
        self.assertIn(f"WARNING: HOST_CLI_OUTDATED codex 0.178.0 < 0.179.0; update: {NPM_CODEX}", out)

    def test_repair_after_an_update_prints_no_outdated_warning(self):
        self.cli()
        code, out = self.repair(Run(self), answer="o\n", cli_updates=None)
        self.assertEqual(code, 0)
        self.assertIn("updated codex", out)
        self.assertNotIn("HOST_CLI_OUTDATED", out)

    def test_repair_keeps_exit_code_0_when_the_update_fails(self):
        self.cli()
        code, out = self.repair(Run(self, after={}, code=1), cli_updates="auto")
        self.assertEqual(code, 0)
        self.assertIn("codex not updated (exit 1)", out)
        self.assertIn("WARNING: HOST_CLI_OUTDATED codex", out)

    def test_repair_keeps_exit_code_0_when_the_step_itself_raises(self):
        with mock.patch.object(cli_update, "run", side_effect=ValueError("boom")):
            code, out = self.repair(Run(self), cli_updates=None)
        self.assertEqual(code, 0)
        self.assertIn("WARNING: host CLI update skipped: boom", out)

    def test_failed_install_runs_no_update(self):
        with mock.patch.object(cli, "install", return_value=1), mock.patch.object(cli_update, "run") as update:
            self.assertEqual(cli._repair(argparse.Namespace(cli_updates="auto")), 1)
        update.assert_not_called()

    def test_install_doctor_and_session_start_run_no_update(self):
        self.cli()
        self.settings('{"cli_updates": "auto"}')
        report = mock.Mock(codes=(), untested=(), items=[], warnings=[], ready=True)
        with mock.patch.object(cli_update, "run") as update, mock.patch.object(cli, "_paths", return_value=self.paths), \
             mock.patch.object(cli, "_install", return_value=0), mock.patch.object(cli, "_install_defaults"), \
             mock.patch.object(cli, "check_install", return_value=report), \
             mock.patch.dict(os.environ, {"PATH": self.path, "HOME": str(self.home),
                                          "AGENTS_INC_NO_UPDATE_CHECK": "1"}), \
             mock.patch("sys.stdin", Stdin("{}")), redirect_stdout(Stdout()):
            self.assertEqual(cli.main(["install", "--no-host-wiring"]), 0)
            self.assertEqual(cli.main(["doctor"]), 0)
            self.assertEqual(cli.main(["hook", "session-start", "--host", "claude"]), 0)
        update.assert_not_called()

    def test_only_repair_takes_the_flag(self):
        for argv in (["install", "--cli-updates", "auto"], ["doctor", "--cli-updates", "auto"]):
            with redirect_stdout(io.StringIO()), mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                cli.main(argv)


if __name__ == "__main__":
    unittest.main()
