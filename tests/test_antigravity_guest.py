"""D118: the carbon, neon and hydrogen guest types. No agy, no provider request: `antigravity.execute` is a fake."""
import contextlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import antigravity, cli, native, no_verdict
from agents_inc.install.paths import InstallPaths

QUOTA = json.dumps({"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [
    {"window": "5h", "remaining_fraction": .5}, {"window": "weekly", "remaining_fraction": .9}]}]}}})
REPLY = '{"say": "", "tools": [{"name": "Read", "input": {"file_path": "a.txt"}}]}'


def stream(model, *steps, mode="strict", tools=("run_command", "view_file")):
    events = [{"event": "init", "init": {"model": model, "permission_mode": mode, "tools": list(tools)}},
              *({"event": "step_update", "step_update": s} for s in steps),
              {"event": "result", "result": {"conversation_id": "c", "status": "SUCCESS", "response": REPLY,
                                             "usage": {"input_tokens": 30, "cache_read_tokens": 10, "output_tokens": 7}}}]
    return "\n".join(map(json.dumps, events))


class Agy:
    def __init__(self, *steps, rc=0, stderr="", **init):
        self.steps, self.calls, self.rc, self.stderr, self.init, self.seen = steps, [], rc, stderr, init, 0

    def __call__(self, argv, cwd, env, timeout, payload=b"", on_line=None):
        self.calls.append((argv, payload))
        if argv[1] == "login": return 0, "Signed in as a@b.c (Google OAuth).\n", ""
        if argv[1] == "usage": return 0, QUOTA, ""
        out = stream(argv[argv.index("--model") + 1], *self.steps, **self.init)
        for line in out.splitlines():
            self.seen += 1
            if on_line: on_line(line)
        return self.rc, out, self.stderr


@unittest.skipIf(os.name == "nt", "fake-home setup is POSIX-only")
class AntigravityGuest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        home = Path(tmp.name) / "home"; home.mkdir()
        self.ws = Path(tmp.name) / "ws"; self.ws.mkdir()
        self.paths = InstallPaths.for_home(home)
        for p in (mock.patch.dict(os.environ, {"HOME": str(home)}),
                  mock.patch("shutil.which", side_effect=lambda name, *a, **k: "/fake/agy" if name == "agy" else None)):
            p.start(); self.addCleanup(p.stop)

    def step(self, agy, prompt="the prompt", nick="neon", effort=None):
        out, err = io.StringIO(), io.StringIO()
        argv = ["native", "step", "--model", nick, "--cwd", str(self.ws)] + (["--effort", effort] if effort else [])
        with mock.patch.object(antigravity, "execute", agy), mock.patch("sys.stdin", io.StringIO(prompt)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_offer_needs_agy_switch_and_workspace_record_and_starts_nothing(self):
        with mock.patch.object(antigravity, "execute", side_effect=AssertionError("status started a process")):
            for nick in native.ANTIGRAVITY_NICKS:
                self.assertFalse(native.status_one(self.paths, nick, str(self.ws))["offered"])
            native.allow(self.paths, "antigravity", str(self.ws))
            for nick in native.ANTIGRAVITY_NICKS:
                row = native.status_one(self.paths, nick, str(self.ws))
                self.assertEqual((row["offered"], row["slug"], row["tools"], row["max_input_chars"]),
                                 (True, f"gemini-4-{nick}", True, antigravity.MAX_BRIEF))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["native", "off", "neon"]), 0)
            self.assertFalse(native.status_one(self.paths, "neon", str(self.ws))["offered"])
            with mock.patch("shutil.which", return_value=None):
                self.assertEqual(native.status_one(self.paths, "carbon", str(self.ws))["reason"],
                                 "Antigravity agy is not installed")

    def test_no_machine_default_stands_in_for_the_record(self):
        native.write_default(self.paths, "gemini", "all")
        self.assertEqual(native.effective_authorization(self.paths, "antigravity", str(self.ws)), (None, "ask"))
        with self.assertRaises(ValueError):
            native.write_default(self.paths, "antigravity", "all")
        with self.assertRaises(ValueError):
            native.allow(self.paths, "antigravity", str(self.ws), write_dirs=["out"])
        self.assertNotIn("write_dirs", native.allow(self.paths, "antigravity", str(self.ws)))
        native.deny(self.paths, "antigravity", str(self.ws))
        self.assertFalse(native.status_one(self.paths, "carbon", str(self.ws))["offered"])

    def test_step_without_record_starts_nothing(self):
        agy = Agy()
        code, out, err = self.step(agy)
        self.assertEqual((code, out, agy.calls), (3, "", []))
        self.assertIn("WB_NATIVE_NEEDS_AUTHORIZATION", err)

    def test_step_denies_every_agy_tool_and_returns_the_reply(self):
        native.allow(self.paths, "antigravity", str(self.ws))
        agy = Agy()
        code, out, err = self.step(agy)
        self.assertEqual((code, out), (0, REPLY))
        argv, payload = agy.calls[-1]
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-neon-medium")
        self.assertIn("--sandbox", argv)
        self.assertNotIn("--mode", argv)
        self.assertIn("--no-server", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        settings = json.loads(argv[argv.index("--settings") + 1])
        self.assertEqual(settings["toolPermission"], "strict")
        permissions = settings["permissions"]
        self.assertEqual(set(permissions), {"deny"})
        self.assertEqual(set(permissions["deny"]), {f"{a}(*)" for a in (
            "command", "read_file", "write_file", "read_url", "execute_url", "download_url", "mcp")})
        self.assertEqual(json.loads(payload)["message"]["content"], "the prompt")
        usage = next(json.loads(line.split(" ", 3)[3]) for line in err.splitlines() if " usage " in line)
        self.assertEqual(usage, {"input_tokens": 40, "cached_input_tokens": 10, "output_tokens": 7})
        self.assertEqual(self.step(agy, effort="high")[0], 0)
        self.assertIn("gemini-4-neon-high", agy.calls[-1][0])

    def test_first_step_that_is_not_plain_text_stops_the_run(self):
        native.allow(self.paths, "antigravity", str(self.ws))
        for used in ({"step_type": "tool", "tool_name": "run_command"}, {"step_type": "other"},
                     {"step_type": "agent_response", "subagent_info": {}}, {}):
            agy = Agy(used, {"step_type": "agent_response"})
            code, out, err = self.step(agy)
            self.assertEqual((code, out, agy.seen), (77, "", 2), used)
            self.assertIn("WB_NATIVE_OWN_TOOL", err)
        ok = Agy({"step_type": "user_input"}, {"step_type": "agent_response"}, {"step_type": "checkpoint"})
        self.assertEqual(self.step(ok)[:2], (0, REPLY))

    def test_init_must_report_strict_mode_and_only_denied_tools(self):
        native.allow(self.paths, "antigravity", str(self.ws))
        for init in ({"mode": "request-review"}, {"tools": ("run_command", "search_web")},
                     {"tools": ("invoke_subagent",)}):
            agy = Agy(**init)
            code, out, err = self.step(agy)
            self.assertEqual((code, out, agy.seen), (78, "", 1), init)
            self.assertIn("WB_NATIVE_AGY_SETUP", err)

    def test_global_hooks_plugins_or_mcp_stop_offer_and_step(self):
        native.allow(self.paths, "antigravity", str(self.ws))
        base = self.paths.home / ".gemini"
        (base / "config").mkdir(parents=True)
        (base / "config" / "mcp_config.json").write_text("", encoding="utf-8")  # an empty file configures nothing
        (base / "config" / "config.json").write_text(json.dumps({"plugins": {"a": {"enabled": False}}}), encoding="utf-8")
        self.assertTrue(native.status_one(self.paths, "neon", str(self.ws))["offered"])
        for name, text in (("config/hooks.json", '{"h": {}}'), ("antigravity-cli/hooks.json", "not json"),
                           ("config/mcp_config.json", '{"mcpServers": {"s": {}}}'),
                           ("config/plugins/p/plugin.json", "{}"), ("config/plugins.json", '{"entries": [{}]}'),
                           ("config/config.json", '{"plugins": {"a": {"enabled": true}}}'),
                           ("antigravity-cli/settings.json", '{"mcpServers": {"s": {}}}')):
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            old = path.read_text(encoding="utf-8") if path.exists() else None
            path.write_text(text, encoding="utf-8")
            agy = Agy()
            code, _, err = self.step(agy)
            self.assertEqual((code, agy.calls), (78, []), name)
            self.assertIn("nothing was sent", err)
            self.assertFalse(native.status_one(self.paths, "neon", str(self.ws))["offered"], name)
            if old is None:
                path.unlink()
                if path.parent.name == "p": path.parent.rmdir()
            else:
                path.write_text(old, encoding="utf-8")

    def test_exit_three_and_print_timeout_are_not_a_reply(self):
        native.allow(self.paths, "antigravity", str(self.ws))
        code, out, err = self.step(Agy(rc=3, stderr="AGY_ERROR: x"))
        self.assertEqual((code, out), (3, ""))
        self.assertIn("exit 3", err)
        code, out, _ = self.step(Agy(stderr="[agy] print timeout after 5s with turn in progress; returning partial output"))
        self.assertEqual((code, out), (124, ""))

    def test_windows_is_not_offered_and_the_allow_command_is_quoted(self):
        spaced = self.ws / "a b"; spaced.mkdir()
        self.assertIn(f"--workspace '{os.path.realpath(spaced)}'",
                      native.needs_authorization("neon", "antigravity", str(spaced))["allow"])
        native.allow(self.paths, "antigravity", str(self.ws))
        with mock.patch.object(antigravity, "unsupported_platform", return_value=True):
            self.assertFalse(native.status_one(self.paths, "neon", str(self.ws))["offered"])
            agy = Agy()
            self.assertEqual((self.step(agy)[0], agy.calls), (78, []))

    def test_execute_kills_the_child_on_the_first_rejected_line(self):
        def reject(line): raise antigravity.DelegateError("stop", 77)
        script = "import time; print('x', flush=True); time.sleep(30)"
        start = time.monotonic()
        with self.assertRaises(antigravity.DelegateError):
            antigravity.execute([sys.executable, "-c", script], ".", dict(os.environ), 20, on_line=reject)
        self.assertLess(time.monotonic() - start, 10)

    def test_bash_refusal_breaker_covers_the_new_types(self):
        for nick in native.ANTIGRAVITY_NICKS:
            no_verdict.record(self.paths, nick, "Bash", f"s-{nick}")
            self.assertEqual(no_verdict.gate(self.paths, nick, True, f"s-{nick}")["to"], "sonnet")

    def test_over_size_prompt_and_unknown_effort_start_nothing(self):
        native.allow(self.paths, "antigravity", str(self.ws))
        agy = Agy()
        code, _, err = self.step(agy, "x" * (antigravity.MAX_BRIEF + 1))
        self.assertEqual((code, agy.calls), (2, []))
        self.assertIn("WB_NATIVE_CONTEXT_OVER", err)
        code, _, _ = self.step(agy, nick="carbon", effort="xhigh")  # carbon has no xhigh
        self.assertEqual(agy.calls, [])
        self.assertNotEqual(code, 0)

    def test_begin_refuses_without_record(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(native.begin(self.paths, "carbon", "s1", "a1", str(self.ws), "task")[0], 3)
            native.allow(self.paths, "antigravity", str(self.ws))
            self.assertEqual(native.begin(self.paths, "carbon", "s1", "a1", str(self.ws), "task")[0], 0)
            self.assertEqual(native.end(self.paths, "carbon", "s1", "a1", "done", str(self.ws), None), {"snapshot": "no-repo", "changed": []})
        self.assertNotIn("antigravity", native.FREE_PROVIDERS)


if __name__ == "__main__":
    unittest.main()
