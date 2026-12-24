"""Issue #197: the Claude rungs as named agent types. One table of names (native_names.CLAUDE_RUNG_TYPES), models from
routing.json, and a Claude subagent like any other for the agent gate, the auto-mode warning and the host ledger."""
import contextlib
import io
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc import host_ledger, native_names
from agents_inc.install import cli, hook, native
from agents_inc.install.paths import InstallPaths

ROOT = Path(__file__).resolve().parents[1]
ROUTING = json.loads((ROOT / "agents_inc/routing.json").read_text(encoding="utf-8"))
MODELS = json.loads((ROOT / "agents_inc/models.json").read_text(encoding="utf-8"))["models"]


def types(): return [f"agents-inc:{name}" for name in native_names.CLAUDE_RUNG_TYPES]


class RungTableTest(unittest.TestCase):
    def test_model_and_rung_agree_with_the_repo_tables(self):
        rows = native_names.claude_rungs()
        self.assertEqual([r["name"] for r in rows], list(native_names.CLAUDE_RUNG_TYPES))
        for row in rows:
            tier = native_names.CLAUDE_RUNG_TYPES[row["name"]]["tier"]
            with self.subTest(name=row["name"]):
                self.assertEqual(row["model"], ROUTING["tiers"][tier]["claude"])
                self.assertEqual((MODELS[row["model"]]["provider"], MODELS[row["model"]]["tier"]), ("claude", tier))

    def test_a_changed_routing_table_changes_the_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "routing.json"
            tiers = {**ROUTING["tiers"], "orchestrator": {"claude": "next-opus"}, "workhorse": {"codex": "x"}}
            path.write_text(json.dumps({"tiers": tiers}), encoding="utf-8")
            with mock.patch.object(native_names, "_ROUTING_PATH", path):
                got = {r["name"]: r["model"] for r in native_names.claude_rungs()}
            by_tier = {spec["tier"]: name for name, spec in native_names.CLAUDE_RUNG_TYPES.items()}
            self.assertEqual(got[by_tier["orchestrator"]], "next-opus")
            self.assertNotIn(by_tier["workhorse"], got)  # no Claude model on that rung: no type
            for bad in ("{bad", "[]", '{"tiers": []}', '{"tiers": {"grunt": 3}}'):
                with self.subTest(bad=bad):
                    path.write_text(bad, encoding="utf-8")
                    with mock.patch.object(native_names, "_ROUTING_PATH", path):
                        self.assertEqual(native_names.claude_rungs(), [])

    def test_the_junior_rung_is_read_only(self):
        read_only = {spec["tier"]: spec["read_only"] for spec in native_names.CLAUDE_RUNG_TYPES.values()}
        self.assertEqual(read_only, {"orchestrator": False, "workhorse": False, "grunt": True})

    def test_names_are_valid_and_clash_with_no_guest_model_or_relay_name(self):
        taken = {*native_names.nicknames(), "relay", *MODELS, *(s.split(":")[0] for s in hook.NATIVE_TYPES)}
        for name in native_names.CLAUDE_RUNG_TYPES:
            self.assertRegex(name, r"^[a-z][a-z0-9-]{0,63}$")
            self.assertNotIn(name, taken)

    def test_the_mod_holds_no_second_copy_of_the_names(self):
        source = (ROOT / "mods/agents-inc/hooks/rungs.ts").read_text(encoding="utf-8")
        words = {*native_names.CLAUDE_RUNG_TYPES, *(r["model"] for r in native_names.claude_rungs())}
        self.assertEqual({w for w in words if re.search(rf"\b{re.escape(w)}\b", source, re.IGNORECASE)}, set())


class _Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.paths = InstallPaths.for_home(self.home)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home)}); env.start(); self.addCleanup(env.stop)
        os.environ.pop(hook.AGENT_GATE_ENV, None)


class StatusTest(_Home):
    def test_status_all_adds_one_key_and_changes_no_guest_row(self):
        report = native.status_all(self.paths)
        self.assertEqual(set(report), {"models", "legacy_routes", "claude_rungs"})
        self.assertEqual(report["claude_rungs"], native_names.claude_rungs())
        self.assertEqual(report["models"], [native.status_one(self.paths, nick) for nick in native.NATIVE_MODELS])
        with mock.patch.object(native_names, "claude_rungs", return_value=[]):
            without = native.status_all(self.paths)
        self.assertEqual({k: v for k, v in report.items() if k != "claude_rungs"},
                         {k: v for k, v in without.items() if k != "claude_rungs"})

    def test_the_call_the_mod_makes_prints_the_rungs(self):
        out = io.StringIO()
        with mock.patch.object(cli, "_paths", return_value=self.paths), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["luna", "status", "--json", "--all", "--cwd", str(self.home)]), 0)
        self.assertEqual(json.loads(out.getvalue())["claude_rungs"], native_names.claude_rungs())


class ClaudeSubagentTest(_Home):
    def payload(self, subagent, description="fix the parser", mode=None):
        data = {"session_id": "s1", "tool_name": "Agent", "tool_use_id": "t1",
                "tool_input": {"subagent_type": subagent, "description": description, "prompt": "do it"}}
        return {**data, "permission_mode": mode} if mode else data

    def test_the_gate_treats_a_rung_type_as_general_purpose(self):
        for subagent in ("general-purpose", *types()):
            with self.subTest(subagent=subagent):
                os.environ[hook.AGENT_GATE_ENV] = "enforce"
                self.assertIn('"deny"', hook.gate_deny(self.paths, self.payload(subagent)))
                for mode in ("advisory", "off"):
                    os.environ[hook.AGENT_GATE_ENV] = mode
                    self.assertEqual(hook.gate_deny(self.paths, self.payload(subagent)), "")

    def test_no_guest_warning_in_auto_mode_and_no_codex_persona(self):
        for subagent in types():
            with self.subTest(subagent=subagent):
                self.assertEqual(hook._guest_auto_warning(self.payload(subagent, mode="auto")), "")
                self.assertEqual(hook.persona_deny(self.payload(subagent)), "")
                self.assertIn('"deny"', hook.persona_deny(self.payload(subagent, "Terra: fix the parser")))

    def test_the_host_ledger_writes_one_claude_row(self):
        for subagent, row in zip(types(), native_names.claude_rungs()):
            with self.subTest(subagent=subagent):
                got = host_ledger.dispatch_row({**self.payload(subagent), "tool_response": {
                    "status": "async_launched", "agentId": "a1", "resolvedModel": row["model"]}})
                self.assertEqual((got["provider"], got["model"], got["agent_id"], got["status"]),
                                 ("claude", row["model"], "a1", "dispatched"))
                self.assertEqual(got["tier"], MODELS[row["model"]]["tier"])


if __name__ == "__main__":
    unittest.main()
