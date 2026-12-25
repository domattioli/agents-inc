import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc.install import hook
from agents_inc.install.host_wiring import BEGIN, END, install_host_wiring, remove_host_wiring, remove_block, upsert_block, wiring_problems
from agents_inc.install.paths import InstallPaths
from agents_inc.install.receipt import InstallReceipt
from agents_inc.install.transaction import TransactionJournal


def _receipt():
    return InstallReceipt("a" * 64, Path("/usr/bin/python3").absolute(), None)


class ManagedBlockTextTest(unittest.TestCase):
    """D78 R4: heading plus at most 5 body lines; the rules come from role_defaults."""
    def setUp(self):
        from agents_inc.install.host_wiring import block_text
        self.text = block_text(InstallPaths.for_home(Path("/home/u").absolute()))
        lines = self.text.splitlines()
        self.body = lines[lines.index(BEGIN) + 1:lines.index(END)]

    def test_body_is_heading_plus_at_most_five_lines(self):
        self.assertTrue(self.body[0].startswith("## agents-inc delegation"))
        self.assertLessEqual(len(self.body[1:]), 5, self.body)
        self.assertNotIn("", self.body)

    def test_no_quickref_read_instruction_in_parenthesis_form(self):
        self.assertNotIn("QUICKREF.md` (", self.text)
        self.assertNotIn("Before the first dispatch in a session, read", self.text)

    def test_block_carries_each_ruling_from_role_defaults(self):
        from agents_inc import role_defaults
        for line in (role_defaults.ROUTE_LINE, role_defaults.EXECUTIVE_LINE, role_defaults.ROLES_LINE):
            self.assertIn(f"- {line}", self.body)
        self.assertIn(role_defaults.GATE_LINE, self.text)
        self.assertIn(role_defaults.HOST_AUTHORITY_LINE, self.text)
        self.assertNotIn("Launcher:", self.text)  # SessionStart prints launcher and health

    def test_block_is_smaller_than_before(self):
        from agents_inc.install.host_wiring import block_text
        text = block_text(InstallPaths.for_home(Path("/Users/domattioli").absolute()))
        self.assertLessEqual(len(text.encode()), 1300)  # 1466 bytes for this home before D78, 1153 after, 1280 with the grunt read hint

    def test_block_still_replaces_an_old_block(self):
        old = f"# mine\n\n{BEGIN}\nold rule\n{END}\n"
        self.assertEqual(upsert_block(old, self.text), "# mine\n\n" + self.text)


class RoleDefaultsTest(unittest.TestCase):
    def test_writing_defaults_to_workhorse_not_grunt(self):
        from agents_inc import role_defaults
        self.assertEqual(role_defaults.WRITE_RUNG, "workhorse")
        self.assertEqual(role_defaults.NATIVE_EDIT_MODEL, "sonnet")
        self.assertEqual(role_defaults.SMALL_TASK_CALLS, 3)
        self.assertIn("task-authorized edits", role_defaults.RUNG_ROLES["grunt"])
        self.assertIn("writes", role_defaults.RUNG_ROLES["workhorse"])
        self.assertIn("may write", role_defaults.RUNG_ROLES["executive"])  # D115

    def test_gate_line_guides_routine_reads_and_native_edits(self):
        from agents_inc import role_defaults
        gate = role_defaults.GATE_LINE
        self.assertIn("routine reads", gate)
        self.assertIn("native Associate subagent", gate)
        self.assertIn("Verify the result yourself", gate)

    def test_gate_line_sends_scouts_triage_and_test_runs_to_grunt_not_edits(self):
        from agents_inc import role_defaults
        gate = role_defaults.GATE_LINE
        self.assertIn("read-only scouts over 3 tool calls and triage to a haiku subagent", gate)
        self.assertIn("test runs with a failure digest to luna", gate)
        self.assertIn("native Associate subagent (model sonnet)", gate)  # D78: edits stay on the Associate
        self.assertNotIn("native Junior subagent", gate)


class HostWiringTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.home = Path(self.tmp.name) / "home"
        self.paths = InstallPaths.for_home(self.home)

    def tearDown(self): self.tmp.cleanup()

    def _hosts(self, *names):
        for name in names: (self.home / f".{name}").mkdir(parents=True, exist_ok=True)

    def test_block_upsert_is_idempotent_and_preserves_user_text(self):
        block = f"{BEGIN}\nrule\n{END}\n"
        once = upsert_block("# mine\n\nkeep me\n", block)
        self.assertEqual(upsert_block(once, block), once)
        self.assertIn("keep me", once)
        self.assertEqual(remove_block(once), "# mine\n\nkeep me\n")

    def test_block_upsert_replaces_stale_block_in_place(self):
        text = f"head\n\n{BEGIN}\nold\n{END}\n\ntail\n"
        updated = upsert_block(text, f"{BEGIN}\nnew\n{END}\n")
        self.assertEqual(updated, f"head\n\n{BEGIN}\nnew\n{END}\n\ntail\n")

    def test_only_detected_hosts_are_wired(self):
        self._hosts("claude")
        receipt = install_host_wiring(self.paths, _receipt())
        self.assertTrue((self.home / ".claude/AGENTS.md").exists())
        self.assertFalse((self.home / ".codex").exists())
        self.assertFalse((self.home / ".gemini").exists())
        self.assertEqual({item.kind for item in receipt.owned_paths}, {"block", "hooks"})

    def test_hooks_merge_with_foreign_hooks_and_reinstall_does_not_duplicate(self):
        self._hosts("claude", "codex")
        settings = self.home / ".claude/settings.json"
        settings.write_text(json.dumps({"model": "x", "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": "foreign.sh"}]}]}}), encoding="utf-8")
        install_host_wiring(self.paths, _receipt()); install_host_wiring(self.paths, _receipt())
        config = json.loads(settings.read_text(encoding="utf-8"))
        commands = [h["command"] for g in config["hooks"]["SessionStart"] for h in g["hooks"]]
        self.assertEqual(config["model"], "x")
        self.assertEqual(commands.count("foreign.sh"), 1)
        self.assertEqual(sum("hook session-start" in c for c in commands), 1)
        self.assertEqual(config["hooks"]["PreToolUse"][0]["matcher"], "Agent|Task")
        codex = json.loads((self.home / ".codex/hooks.json").read_text(encoding="utf-8"))
        self.assertNotIn("PreToolUse", codex["hooks"])  # nudge is Claude-only
        for event in ("SubagentStart", "SubagentStop"):
            self.assertEqual(len(codex["hooks"][event]), 1)
            self.assertIn("hook native-observed --host codex", codex["hooks"][event][0]["hooks"][0]["command"])
        self.assertNotIn("PermissionRequest", codex["hooks"])
        self.assertIn("Use Codex native subagents", (self.home / ".codex/AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("Send test runs and scouts to luna.", (self.home / ".codex/AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("Use Claude Code Agent", (self.home / ".claude/AGENTS.md").read_text(encoding="utf-8"))
        self.assertEqual(wiring_problems(self.paths), [])

    def test_gemini_reads_agents_md_and_keeps_existing_names(self):
        self._hosts("gemini")
        (self.home / ".gemini/settings.json").write_text(json.dumps({"context": {"fileName": "GEMINI.md"}, "security": {}}), encoding="utf-8")
        install_host_wiring(self.paths, _receipt())
        config = json.loads((self.home / ".gemini/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(config["context"]["fileName"], ["AGENTS.md", "GEMINI.md"])
        self.assertIn("security", config)
        self.assertIn(BEGIN, (self.home / ".gemini/AGENTS.md").read_text(encoding="utf-8"))

    def test_uninstall_removes_only_owned_content(self):
        self._hosts("claude", "codex")
        (self.home / ".claude/AGENTS.md").write_text("# user rules\n", encoding="utf-8")
        receipt = install_host_wiring(self.paths, _receipt())
        remove_host_wiring(self.paths, receipt)
        self.assertEqual((self.home / ".claude/AGENTS.md").read_text(encoding="utf-8"), "# user rules\n")
        self.assertFalse((self.home / ".codex/AGENTS.md").exists())  # block-only file created by us
        self.assertEqual(json.loads((self.home / ".claude/settings.json").read_text(encoding="utf-8")), {"hooks": {}})
        self.assertEqual(sorted(wiring_problems(self.paths)), ["claude:hooks", "claude:instructions", "codex:hooks", "codex:instructions"])

    def test_journal_recovery_restores_predecessor_bytes(self):
        self._hosts("claude")
        target = self.home / ".claude/AGENTS.md"; target.write_text("original\n", encoding="utf-8")
        journal = TransactionJournal(self.paths.journal).begin("install")
        install_host_wiring(self.paths, _receipt(), journal)
        self.assertIn(BEGIN, target.read_text(encoding="utf-8"))
        TransactionJournal.recover(self.paths.journal)  # uncommitted: roll back
        self.assertEqual(target.read_text(encoding="utf-8"), "original\n")
        self.assertFalse((self.home / ".claude/settings.json").exists())

    def test_claude_host_wires_quickref_matchers_and_strip_removes_them(self):
        from agents_inc.install.host_wiring import HOSTS, add_hooks, hook_command, strip_hooks
        claude = next(h for h in HOSTS if h.name == "claude")
        config = add_hooks({}, self.paths, claude)
        nudge = hook_command(self.paths, "agent-nudge")
        matchers = {g["matcher"] for g in config["hooks"]["PreToolUse"] if any(h["command"] == nudge for h in g["hooks"])}
        self.assertEqual(matchers, {"Agent|Task", "Bash", "mcp__.*__DelegateAgent"})
        self.assertIsNone(strip_hooks(config, self.paths).get("hooks", {}).get("PreToolUse"))

    def test_claude_host_gets_sandbox_exclusion_and_strip_removes_only_ours(self):
        from agents_inc.install.host_wiring import HOSTS, add_hooks, strip_hooks
        claude = next(h for h in HOSTS if h.name == "claude")
        config = add_hooks({"sandbox": {"excludedCommands": ["docker *"]}}, self.paths, claude)
        self.assertEqual(config["sandbox"]["excludedCommands"], ["docker *", "agents-inc dispatch *"])
        self.assertEqual(add_hooks(config, self.paths, claude)["sandbox"]["excludedCommands"], ["docker *", "agents-inc dispatch *"])
        self.assertEqual(strip_hooks(config, self.paths)["sandbox"], {"excludedCommands": ["docker *"]})
        codex = next(h for h in HOSTS if h.name == "codex")
        self.assertNotIn("sandbox", add_hooks({}, self.paths, codex))

    def test_unwire_reports_the_sandbox_exclusion(self):
        from agents_inc.install.host_wiring import unwire_hooks
        self._hosts("claude")
        install_host_wiring(self.paths, _receipt())
        removed = unwire_hooks(self.paths, "claude")
        self.assertIn('sandbox.excludedCommands: agents-inc dispatch *', removed)
        self.assertNotIn("sandbox", json.loads((self.home / ".claude/settings.json").read_text(encoding="utf-8")))

    # H (2026-11-11): narrow exclusion, migration of the legacy broad entry, unwire removes both forms.
    def test_repair_migrates_legacy_broad_entry(self):
        from agents_inc.install.host_wiring import HOSTS, add_hooks
        claude = next(h for h in HOSTS if h.name == "claude")
        config = add_hooks({"sandbox": {"excludedCommands": ["agents-inc *", "docker *"]}}, self.paths, claude)
        self.assertNotIn("agents-inc *", config["sandbox"]["excludedCommands"])
        self.assertIn("agents-inc dispatch *", config["sandbox"]["excludedCommands"])
        self.assertIn("docker *", config["sandbox"]["excludedCommands"])

    def test_unwire_removes_legacy_and_narrow_forms(self):
        from agents_inc.install.host_wiring import unwire_hooks
        self._hosts("claude")
        install_host_wiring(self.paths, _receipt())
        target = self.home / ".claude/settings.json"
        config = json.loads(target.read_text(encoding="utf-8")); config["sandbox"]["excludedCommands"].append("agents-inc *")
        target.write_text(json.dumps(config), encoding="utf-8")
        removed = unwire_hooks(self.paths, "claude")
        self.assertIn("sandbox.excludedCommands: agents-inc *", removed)
        self.assertNotIn("sandbox", json.loads(target.read_text(encoding="utf-8")))

    def test_written_set_is_exactly_dispatch_and_old_entries_are_removed(self):
        from agents_inc.install.host_wiring import HOSTS, add_hooks, unwire_hooks
        claude = next(h for h in HOSTS if h.name == "claude")
        old = ["agents-inc dispatch *", "agents-inc run *", "agents-inc repair *", "agents-inc install *", "agents-inc *"]
        config = add_hooks({"sandbox": {"excludedCommands": ["docker *"] + old}}, self.paths, claude)
        self.assertEqual(config["sandbox"]["excludedCommands"], ["docker *", "agents-inc dispatch *"])
        self.assertEqual(add_hooks({}, self.paths, claude)["sandbox"]["excludedCommands"], ["agents-inc dispatch *"])
        self._hosts("claude")
        install_host_wiring(self.paths, _receipt())
        target = self.home / ".claude/settings.json"
        data = json.loads(target.read_text(encoding="utf-8")); data["sandbox"]["excludedCommands"] += old[1:] + ["docker *"]
        target.write_text(json.dumps(data), encoding="utf-8")
        removed = unwire_hooks(self.paths, "claude")
        for e in old: self.assertIn(f"sandbox.excludedCommands: {e}", removed)
        self.assertEqual(json.loads(target.read_text(encoding="utf-8"))["sandbox"], {"excludedCommands": ["docker *"]})

    def test_no_sandbox_exclude_adds_no_entry(self):
        self._hosts("claude")
        install_host_wiring(self.paths, _receipt(), sandbox_exclude=False)
        self.assertNotIn("sandbox", json.loads((self.home / ".claude/settings.json").read_text(encoding="utf-8")))

    def test_no_consent_writes_no_claude_settings(self):
        self._hosts("claude")
        install_host_wiring(self.paths, _receipt(), claude_settings=False)
        self.assertFalse((self.home / ".claude/settings.json").exists())
        self.assertIn(BEGIN, (self.home / ".claude/AGENTS.md").read_text(encoding="utf-8"))

    def test_bash_nudge_handlers_carry_if_filters(self):
        from agents_inc.install.host_wiring import HOSTS, add_hooks, hook_command
        claude = next(h for h in HOSTS if h.name == "claude")
        config = add_hooks({}, self.paths, claude)
        nudge = hook_command(self.paths, "agent-nudge")
        bash = [g for g in config["hooks"]["PreToolUse"] if g["matcher"] == "Bash"]
        self.assertEqual(len(bash), 1)
        handlers = [h for h in bash[0]["hooks"] if h["command"] == nudge]
        self.assertEqual([h["if"] for h in handlers], ["Bash(*agents-inc*)", "Bash(*gask.sh*)", "Bash(*mask.sh*)", "Bash(*oask.sh*)", "Bash(*agent.sh*)", "Bash(*codex exec*)"])
        self.assertTrue(all(h["timeout"] == 5 for h in handlers))

    def test_agent_nudge_fires_once_per_session(self):
        first = hook.agent_nudge(self.paths, {"session_id": "s1"})
        self.assertIn("agents-inc", json.loads(first)["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(hook.agent_nudge(self.paths, {"session_id": "s1"}), "")
        self.assertNotEqual(hook.agent_nudge(self.paths, {"session_id": "s2"}), "")

    def test_hook_never_fails_on_bad_input(self):
        self.assertEqual(hook.run(self.paths, "agent-nudge", None, io.StringIO("not json")), 0)
        self.assertEqual(hook.run(self.paths, "session-start", "codex", io.StringIO("")), 0)


class OptOutMigratesTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("AGENTS_INC_KEY_STORE", "AGENTS_INC_PROJECTS_ENV", "AGENTS_INC_DENY_PATHS", "CODEX_HOME"):
            os.environ.pop(name, None)

    def test_opt_out_removes_obsolete_entries_only(self):
        from agents_inc.install.host_wiring import HOSTS, add_hooks
        claude = next(h for h in HOSTS if h.name == "claude")
        paths = mock.MagicMock()
        paths.current = Path("/x/current"); paths.launcher = Path("/x/launcher")
        cfg = {"sandbox": {"excludedCommands": ["agents-inc *", "agents-inc run *", "agents-inc repair *",
                                                "agents-inc install *", "docker *"]}}
        with mock.patch("agents_inc.install.host_wiring._legacy_routes", return_value=False):
            out = add_hooks(cfg, paths, claude, sandbox_exclude=False)
        self.assertEqual(out["sandbox"]["excludedCommands"], ["docker *"])

    def test_enforce_nudge_states_free_diff_limit(self):
        from agents_inc.install import hook
        self.assertIn("changed lines per diff", hook.nudge_text(None, enforce=True))


if __name__ == "__main__":
    unittest.main()

class FreehandWiringTest(unittest.TestCase):
    def test_install_repair_and_removal_preserve_foreign_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            paths = InstallPaths.for_home(home)
            root = home / '.freehand'
            root.mkdir()
            instructions = root / 'AGENTS.md'
            instructions.write_text('My instructions\n', encoding="utf-8")
            config = root / 'config.json'
            original = '{"hooks":{"pre_bash":[{"command":"foreign","timeout_s":3}]}}\n'
            config.write_text(original, encoding="utf-8")
            receipt = install_host_wiring(paths, _receipt())
            once = instructions.read_text(encoding="utf-8")
            receipt = install_host_wiring(paths, receipt)
            self.assertEqual(instructions.read_text(encoding="utf-8"), once)
            self.assertIn('freehand guide', once)
            self.assertEqual(config.read_text(encoding="utf-8"), original)
            self.assertNotIn('freehand:instructions', wiring_problems(paths))
            remove_host_wiring(paths, receipt)
            self.assertEqual(instructions.read_text(encoding="utf-8"), 'My instructions\n')
            self.assertEqual(config.read_text(encoding="utf-8"), original)
