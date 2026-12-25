"""D118: the carbon, neon and hydrogen guest types. No agy, no provider request: `antigravity.execute` is a fake."""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import antigravity, cli, native
from agents_inc.install.paths import InstallPaths

QUOTA = json.dumps({"status": "SUCCESS", "command": {"data": {"groups": [{"name": "Gemini Models", "buckets": [
    {"window": "5h", "remaining_fraction": .5}, {"window": "weekly", "remaining_fraction": .9}]}]}}})
REPLY = '{"say": "", "tools": [{"name": "Read", "input": {"file_path": "a.txt"}}]}'


def stream(model, *steps):
    events = [{"event": "init", "init": {"model": model}},
              *({"event": "step_update", "step_update": s} for s in steps),
              {"event": "result", "result": {"conversation_id": "c", "status": "SUCCESS", "response": REPLY,
                                             "usage": {"input_tokens": 30, "cache_read_tokens": 10, "output_tokens": 7}}}]
    return "\n".join(map(json.dumps, events))


class Agy:
    def __init__(self, *steps):
        self.steps, self.calls = steps, []

    def __call__(self, argv, cwd, env, timeout, payload=b""):
        self.calls.append((argv, payload))
        if argv[1] == "login": return 0, "Signed in as a@b.c (Google OAuth).\n", ""
        if argv[1] == "usage": return 0, QUOTA, ""
        return 0, stream(argv[argv.index("--model") + 1], *self.steps), ""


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
        self.assertEqual(argv[argv.index("--mode") + 1], "plan")
        self.assertNotIn("--dangerously-skip-permissions", argv)
        permissions = json.loads(argv[argv.index("--settings") + 1])["permissions"]
        self.assertEqual(set(permissions), {"deny"})
        self.assertEqual(set(permissions["deny"]), {f"{a}(*)" for a in (
            "command", "read_file", "write_file", "read_url", "execute_url", "download_url", "mcp")})
        self.assertEqual(json.loads(payload)["message"]["content"], "the prompt")
        usage = next(json.loads(line.split(" ", 3)[3]) for line in err.splitlines() if " usage " in line)
        self.assertEqual(usage, {"input_tokens": 40, "cached_input_tokens": 10, "output_tokens": 7})
        self.assertEqual(self.step(agy, effort="high")[0], 0)
        self.assertIn("gemini-4-neon-high", agy.calls[-1][0])

    def test_reply_is_discarded_when_agy_used_its_own_tool(self):
        native.allow(self.paths, "antigravity", str(self.ws))
        for used in ({"step_type": "tool", "tool_name": "run_command"}, {"step_type": "other", "subagent_info": {}}):
            code, out, err = self.step(Agy(used))
            self.assertEqual((code, out), (77, ""))
            self.assertIn("WB_NATIVE_OWN_TOOL", err)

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
