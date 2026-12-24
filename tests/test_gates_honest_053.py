"""Spec 053 US1: the outcome line tells the truth about gates. No sandbox and no stored consent is `unverified`; the gate
environment is a fixed list; a settings file changed during unsandboxed gates is `consent-changed`. Temp dirs and a fake
HOME only; the sandbox probe is patched, so both values are covered inside another sandbox."""
from __future__ import annotations
import contextlib
import errno
import io
import json
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import dispatch
from tests.test_dispatch_grants import PASS, setUpModule, tearDownModule  # noqa: F401
from tests.test_dispatch_verdicts import VerdictBase

# PATH is left out: a Windows PATH alone exceeds the 2048 bytes a gate excerpt keeps, which cuts the JSON.
PRINT_ENV = [sys.executable, "-c", "import os,json;print(json.dumps({k: v for k, v in os.environ.items() if k != 'PATH'}))"]
NO_SANDBOX_PROFILE_ON_WINDOWS = "the sandbox-exec profile is macOS-only and rejects Windows paths"
SECRET_NAMES = ("MY_API_KEY", "GH_TOKEN", "DB_SECRET", "SVC_PASSWORD", "AWS_CREDENTIAL_FILE", "lower_token")


class GateBase(VerdictBase):
    def setUp(self):
        super().setUp()
        self.settings = Path(os.environ["HOME"]) / ".config/agents-inc/settings.json"
        self.settings.unlink(missing_ok=True)  # the shared fake HOME grants consent; these tests start with none

    def consent(self, value="allow"):
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        self.settings.write_text(json.dumps({"gates": {"unsandboxed": value}}), encoding="utf-8")

    def sandbox(self, on: bool):
        patch = mock.patch.object(dispatch, "sandbox_available", return_value=on)
        patch.start()
        self.addCleanup(patch.stop)
        if on:  # a stand-in that drops `-f profile` and runs the gate, so the sandboxed branch can run anywhere
            fake = self.root / "fake-sandbox-exec"
            fake.write_text('#!/bin/sh\nshift 2\nexec "$@"\n', encoding="utf-8")
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            p2 = mock.patch.object(dispatch, "SANDBOX_EXEC", str(fake))
            p2.start()
            self.addCleanup(p2.stop)

    def gate_spec(self, argv, **kw):
        return {"cwd": str(self.repo), "gate_commands": [{"argv": argv, "cwd": ".", "timeout_s": 20, "expect_rc": 0, **kw}]}

    def gate_env_seen(self, parent_env):
        dispatch._take_consent()
        with mock.patch.dict(os.environ, parent_env):
            results, reason = dispatch._run_gates(self.gate_spec(PRINT_ENV))
        self.assertIsNone(results[0]["reason"], results[0])
        return json.loads(results[0]["excerpt"]), reason


class ConsentTest(GateBase):
    def test_no_sandbox_no_consent_is_unverified_exit_4(self):
        self.sandbox(False)
        code, out, spec = self._go([{"argv": PASS}])
        self.assertEqual((code, spec["outcome"], spec["reason"]), (4, "unverified", "gates-unsandboxed"), out)
        self.assertEqual((spec["gate_sandbox"], spec["gate_consent"]), ("unavailable", None))
        self.assertIn(" sandbox=none review=none accepted=not-recorded (resume with", out)

    def test_consent_in_settings_allows_green_and_says_so(self):
        self.sandbox(False)
        self.consent()
        code, out, spec = self._go([{"argv": PASS}])
        self.assertEqual((code, spec["outcome"], spec["gate_consent"]), (0, "green", "settings"), out)
        self.assertIn(" sandbox=none(consented) review=none accepted=not-recorded (resume with", out)

    @unittest.skipIf(os.name == "nt", NO_SANDBOX_PROFILE_ON_WINDOWS)
    def test_sandboxed_gates_need_no_consent(self):
        self.sandbox(True)
        code, out, spec = self._go([{"argv": PASS}])
        self.assertEqual((code, spec["outcome"], spec["gate_consent"]), (0, "green", None), out)
        self.assertIn(" sandbox=sandbox-exec review=none accepted=not-recorded (resume with", out)

    def test_failed_gate_stays_red_with_or_without_consent(self):
        self.sandbox(False)
        code, out, spec = self._go([{"argv": [sys.executable, "-c", "raise SystemExit(3)"]}])
        self.assertEqual((code, spec["outcome"], spec["reason"]), (1, "red", "gate-failed"), out)

    def test_failed_gate_stays_red_with_consent(self):
        self.sandbox(False)
        self.consent()
        code, out, spec = self._go([{"argv": [sys.executable, "-c", "raise SystemExit(3)"]}])
        self.assertEqual((code, spec["outcome"], spec["reason"]), (1, "red", "gate-failed"), out)

    def test_status_when_no_gate_ran(self):
        code, out, spec = self._go(None)
        self.assertEqual(spec["reason"], "no-gates")
        self.assertIn(" sandbox=not-run review=none accepted=not-recorded (resume with", out)

    def test_run_record_fields_and_old_record(self):
        self.sandbox(False)
        _, _, spec = self._go([{"argv": PASS}])
        self.assertEqual((spec["review"], spec["accepted"]), ("none", "not-recorded"))
        old = {"run_id": "r", "model": "sonnet", "rc": 0, "outcome": "green"}
        line = dispatch._status(old, "COMPLIANT", "clean", Path("/x/stdout.md"))
        self.assertIn("sandbox=not-run review=none accepted=not-recorded", line)

    def test_invalid_consent_values_give_no_consent_and_one_stderr_line(self):
        for raw in ('{"gates": {"unsandboxed": "yes"}}', '{"gates": "allow"}', "not json", '{"gates": {"unsandboxed": true}}',
                    '{"gates": {"unsandboxed": null}}'):
            with self.subTest(raw=raw):
                self.settings.parent.mkdir(parents=True, exist_ok=True)
                self.settings.write_text(raw, encoding="utf-8")
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    consented, _ = dispatch._take_consent()
                self.assertFalse(consented)
                self.assertEqual(len(err.getvalue().splitlines()), 1, err.getvalue())

    def test_one_warning_over_a_full_run(self):
        self.sandbox(False)
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        self.settings.write_text('{"gates": {"unsandboxed": "yes"}}', encoding="utf-8")
        real, calls = dispatch.gates_consented, []
        with mock.patch.object(dispatch, "gates_consented", side_effect=lambda warn=False: calls.append(warn) or real(warn)):
            code, out, spec = self._go([{"argv": PASS}])
        self.assertEqual(spec["reason"], "gates-unsandboxed", out)
        self.assertEqual(calls.count(True), 1, calls)  # only the take before the launch may warn; the compare is silent
        self.assertGreaterEqual(len(calls), 2)

    def test_unreadable_file_warns_once_and_has_its_own_digest(self):
        """A file mode does not stop root, so the read fails in two ways that do."""
        self.consent()
        real = Path.read_bytes

        def denied(path):
            if path == self.settings:
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
            return real(path)

        def check():
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                consented, digest = dispatch._take_consent()
                dispatch.gates_consented()
            self.assertEqual((consented, digest), (False, "unreadable"))
            self.assertEqual(len(err.getvalue().splitlines()), 1, err.getvalue())
        with self.subTest("permission denied"), mock.patch.object(Path, "read_bytes", denied):
            check()
        self.settings.unlink()
        self.settings.mkdir()
        with self.subTest("a directory"):
            check()

    def test_missing_file_or_key_is_silent_no_consent(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertFalse(dispatch.gates_consented()[0])
            self.consent()
            self.settings.write_text("{}", encoding="utf-8")
            self.assertFalse(dispatch.gates_consented(warn=True)[0])
            self.settings.write_text('{"gates": {}}', encoding="utf-8")
            self.assertFalse(dispatch.gates_consented(warn=True)[0])
        self.assertEqual(err.getvalue(), "")

    def test_digest_differs_for_missing_and_present_file(self):
        missing = dispatch.gates_consented()[1]
        self.consent()
        self.assertNotEqual(missing, dispatch.gates_consented()[1])


class ConsentChangedTest(GateBase):
    def test_value_edited_during_run(self):
        self.sandbox(False)
        self.consent()
        code, out, spec = self._go([{"argv": PASS}], during=lambda cwd: self.consent("deny"))
        self.assertEqual((code, spec["outcome"], spec["reason"]), (4, "unverified", "consent-changed"), out)

    def test_file_created_during_run(self):
        self.sandbox(False)
        code, out, spec = self._go([{"argv": PASS}], during=lambda cwd: self.consent())
        self.assertEqual((code, spec["reason"]), (4, "consent-changed"), out)

    def test_red_stays_red(self):
        self.sandbox(False)
        self.consent()
        code, out, spec = self._go([{"argv": [sys.executable, "-c", "raise SystemExit(1)"]}],
                                   during=lambda cwd: self.consent("deny"))
        self.assertEqual((code, spec["reason"]), (1, "gate-failed"), out)

    def test_higher_ranked_reason_stays(self):
        self.sandbox(False)
        self.consent()
        script, vanish = self._vanishing_gate()
        code, out, spec = self._go([{"argv": [str(script)]}],
                                   during=lambda cwd: (vanish(cwd), self.consent("deny")))
        self.assertEqual((code, spec["reason"]), (4, "gate-not-runnable"), out)

    def test_unchanged_file_is_not_changed(self):
        self.sandbox(False)
        self.consent()
        _, _, spec = self._go([{"argv": PASS}])
        self.assertEqual(spec["outcome"], "green")

    def test_take_consent_refreshes_the_kept_value(self):
        self.consent()
        self.assertTrue(dispatch._take_consent()[0])
        self.consent("deny")
        self.assertFalse(dispatch._take_consent()[0])

    def test_outcome_ranks(self):
        spec = {}
        def out(gate_reason, **kw):
            return dispatch._outcome(spec, "COMPLIANT", 0, 0, None, gate_reason, True, **kw)
        self.assertEqual(out("gates-unsandboxed"), ("unverified", "gates-unsandboxed"))
        self.assertEqual(out("consent-changed"), ("unverified", "consent-changed"))
        self.assertEqual(out(None), ("green", None))
        self.assertEqual(out("gate-not-runnable"), ("unverified", "gate-not-runnable"))
        self.assertEqual(out("gate-failed"), ("red", "gate-failed"))
        self.assertEqual(out("consent-changed", stopped=True), ("unverified", "delegate-stopped"))
        self.assertEqual(out("gates-unsandboxed", no_changes=True), ("unverified", "no-changes"))
        self.assertEqual(out("consent-changed", no_changes=True), ("unverified", "no-changes"))
        self.assertEqual(dispatch._exit_code("unverified", "consent-changed", 0), 4)


class GateEnvTest(GateBase):
    PARENT = {**{n: "v" for n in SECRET_NAMES}, "LC_FOO": "x", "LC_ALL": "C", "LANG": "C", "PLAIN": "p",
              "TMPDIR": "/parent/tmp", "LANGUAGE": "en"}

    def test_secrets_and_unlisted_names_are_absent_in_both_branches(self):
        for on in (False, True):
            with self.subTest(sandbox=on):
                if on and os.name == "nt":
                    self.skipTest(NO_SANDBOX_PROFILE_ON_WINDOWS)
                self.sandbox(on)
                env, _ = self.gate_env_seen(self.PARENT)
                for name in SECRET_NAMES + ("LC_FOO", "PLAIN", "LANGUAGE"):
                    self.assertNotIn(name, env)
                self.assertEqual((env["LC_ALL"], env["LANG"]), ("C", "C"))

    def test_toolchain_names_pass_and_proxies_do_not(self):
        parent = {"CARGO_HOME": "/c", "GOPATH": "/g", "JAVA_HOME": "/j", "SYSTEMROOT": "C:/W", "HTTPS_PROXY": "http://u:p@h",
                  "http_proxy": "http://u:p@h"}
        with mock.patch.dict(os.environ, parent):
            env = dispatch.gate_env()
        self.assertEqual((env["CARGO_HOME"], env["GOPATH"], env["JAVA_HOME"], env["SYSTEMROOT"]), ("/c", "/g", "/j", "C:/W"))
        self.assertFalse({"HTTPS_PROXY", "http_proxy"} & set(env))

    def test_locale_list_is_fixed_no_wildcard(self):
        self.assertIn("LC_TIME", dispatch.GATE_ENV_NAMES)
        self.assertFalse([n for n in dispatch.GATE_ENV_NAMES if n.endswith("*")])
        with mock.patch.dict(os.environ, {"LC_PAPER": "x", "LC_TIME": "t"}):
            env = dispatch.gate_env()
        self.assertEqual((env.get("LC_TIME"), "LC_PAPER" in env), ("t", False))

    def test_credential_pattern_applies_last(self):
        with mock.patch.dict(os.environ, {"TMPDIR": "/p"}), mock.patch.object(dispatch, "GATE_ENV_NAMES", ("PATH", "SSH_KEY")):
            with mock.patch.dict(os.environ, {"SSH_KEY": "k"}):
                self.assertNotIn("SSH_KEY", dispatch.gate_env())

    @unittest.skipIf(os.name == "nt", NO_SANDBOX_PROFILE_ON_WINDOWS)
    def test_sandbox_tmpdir_wins(self):
        self.sandbox(True)
        env, _ = self.gate_env_seen(self.PARENT)
        self.assertNotEqual(env["TMPDIR"], "/parent/tmp")
        self.assertIn("agents-inc-gate-", env["TMPDIR"])

    def test_parent_tmpdir_without_sandbox(self):
        with mock.patch.dict(os.environ, {"TMPDIR": "/parent/tmp"}):
            self.assertEqual(dispatch.gate_env()["TMPDIR"], "/parent/tmp")
            self.assertEqual(dispatch.gate_env("/t")["TMPDIR"], "/t")

    def test_gate_sets_its_own_value_with_env_argv(self):
        self.sandbox(False)
        spec = self.gate_spec(["env", "FOO_VAL=bar", sys.executable, "-c", "import os;print(os.environ['FOO_VAL'])"])
        dispatch._take_consent()
        results, _ = dispatch._run_gates(spec)
        self.assertEqual(results[0]["excerpt"].strip(), "bar")


if __name__ == "__main__":
    unittest.main()
