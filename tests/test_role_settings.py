"""D80: the `roles` object in the agents-inc settings file overrides the D78 role and gate defaults."""
from __future__ import annotations
import contextlib
import io
import itertools
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("AGENTS_INC_NO_UPDATE_CHECK", "1")  # no PyPI request from tests

from agents_inc import role_defaults
from agents_inc.install import cli, hook
from agents_inc.install.doctor import DoctorReport
from agents_inc.install.host_wiring import BEGIN, END, block_text, install_host_wiring
from agents_inc.install.paths import InstallPaths
from agents_inc.install.receipt import InstallReceipt


class _Home(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"; self.home.mkdir()
        self.paths = InstallPaths.for_home(self.home)

    def tearDown(self): self.tmp.cleanup()

    def settings(self, data):
        self.paths.settings.parent.mkdir(parents=True, exist_ok=True)
        self.paths.settings.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")

    def roles(self, **items): self.settings({"agent_gate": "advisory", "roles": items})

    def body(self):
        lines = block_text(self.paths).splitlines()
        return lines[lines.index(BEGIN) + 1:lines.index(END)]

    def session(self):
        report = DoctorReport(True, (), None, ())
        with mock.patch.object(hook, "check_install", return_value=report), \
                mock.patch("agents_inc.install.update_check.notice", return_value=None):
            return json.loads(hook.session_start(self.paths, "claude"))["hookSpecificOutput"]["additionalContext"]

    def nudge(self):
        return hook._nudge_text(self.paths, {"session_id": "s1"})


class DefaultsTest(_Home):
    def test_no_file_gives_defaults_and_no_warning(self):
        roles = role_defaults.load(self.paths.settings)
        self.assertEqual(dict(roles), role_defaults.DEFAULTS)
        self.assertEqual(set(roles.sources.values()), {"default"})
        self.assertEqual(roles.warnings, [])
        self.assertEqual(self.body()[2:5], [f"- {role_defaults.EXECUTIVE_LINE}", f"- {role_defaults.ROLES_LINE}",
                                            f"- {role_defaults.GATE_LINE} {role_defaults.HOST_AUTHORITY_LINE}"])
        self.assertIn(hook.ROUTE_RULE, self.session())
        self.assertEqual(self.nudge(), hook.NUDGE)

    def test_file_without_roles_gives_defaults_and_no_warning(self):
        self.settings({"agent_gate": "enforce"})
        roles = role_defaults.load(self.paths.settings)
        self.assertEqual(dict(roles), role_defaults.DEFAULTS)
        self.assertEqual(roles.warnings, [])
        self.assertEqual(hook.agent_gate_mode(self.paths, env={})[0], "enforce")  # the agent gate still reads its key

    def test_constants_are_the_default_rendering(self):
        self.assertEqual(role_defaults.GATE_LINE, role_defaults.gate_line(role_defaults.DEFAULTS))
        self.assertEqual(hook.NUDGE, hook.nudge_text(None))
        self.assertEqual(hook.ROUTE_RULE, hook.route_rule(None))


class OverrideTest(_Home):
    def test_write_rung_orchestrator(self):
        self.roles(write_rung="orchestrator")
        self.assertIn("- Rungs: Senior (opus, sol) writes code, docs, git and PRs", "\n".join(self.body()))
        self.assertIn("writes", role_defaults.rung_roles(role_defaults.load(self.paths.settings))["orchestrator"])

    def test_write_rung_new_words_are_aliases_of_the_stored_tokens(self):
        """D110: settings may say `senior` or `associate`; the stored value stays the old token."""
        self.roles(write_rung="senior")
        roles = role_defaults.load(self.paths.settings)
        self.assertEqual((roles["write_rung"], roles.sources["write_rung"], roles.warnings), ("orchestrator", "settings", []))
        self.assertIn("- Rungs: Senior (opus, sol) writes code, docs, git and PRs", "\n".join(self.body()))
        self.assertEqual(role_defaults.parse_value("write_rung", "associate"), "workhorse")
        self.assertEqual(role_defaults.parse_value("write_rung", "workhorse"), "workhorse")
        self.assertIn('"senior"', "\n".join(role_defaults.show_lines(role_defaults.load(self.paths.settings))))

    def test_grunt_writes(self):
        self.roles(grunt_read_only=False)
        text = "\n".join(self.body())
        self.assertIn("Junior (haiku, luna) may write when authorized by the task and scoped permissions", text)
        self.assertNotIn("Junior (haiku, luna) is read-only", text)

    def test_executive_may_write_by_default(self):
        """D115: the session may write when a brief costs more than the edit."""
        self.assertIs(role_defaults.load(None)["executive_judgment_only"], False)
        text = "\n".join(self.body())
        self.assertIn("judgment first", text)
        self.assertIn("may write itself when a brief costs more than the edit", text)
        self.assertNotIn("judgment only", text)

    def test_setting_brings_back_judgment_only(self):
        self.roles(executive_judgment_only=True)
        text = "\n".join(self.body())
        self.assertIn("judgment only", text); self.assertIn("delegate all writing", text)
        self.assertNotIn("judgment first", text)
        self.assertEqual(role_defaults.rung_roles(role_defaults.load(self.paths.settings))["executive"], "judgment only")

    def test_no_native_small_edit_preserves_dispatch_preference(self):
        self.roles(native_small_edit=False)
        self.assertIn("For delegated edits, use authorized dispatch", "\n".join(self.body()))
        for text in (self.session(), self.nudge()):
            self.assertNotIn("native Associate subagent", text)
            self.assertIn("For delegated edits, use authorized dispatch", text)

    def test_native_edit_model_and_small_task_calls(self):
        self.roles(native_edit_model="opus", small_task_calls=5)
        self.assertIn("5 or fewer tool calls on a native Senior subagent (model opus)",
                      "\n".join(self.body()))
        for text in (self.session(), self.nudge()):
            self.assertIn("5 or fewer tool calls on a native Senior subagent (model opus)", text)

    def test_free_diff_lines_default_and_setting(self):
        """D96: the free-model small-diff limit is 50 lines by default and an operator setting changes it."""
        self.assertEqual(role_defaults.load(None)["free_diff_lines"], 50)
        self.assertIn("at most 50 changed lines per diff", self.nudge())
        self.roles(free_diff_lines=120)
        self.assertEqual(role_defaults.load(self.paths.settings)["free_diff_lines"], 120)
        self.assertIn("at most 120 changed lines per diff", hook._nudge_text(self.paths, {"session_id": "s2"}))
        self.assertIn("role free_diff_lines=120 (settings)", "\n".join(role_defaults.show_lines(role_defaults.load(self.paths.settings))))
        for bad in (0, 1001, "50", True):
            self.roles(free_diff_lines=bad)
            r = role_defaults.load(self.paths.settings)
            self.assertEqual(r["free_diff_lines"], 50)
            self.assertTrue(any("free_diff_lines" in w for w in r.warnings))

    def test_read_delegate_model_default_and_setting(self):
        """D108: read-only scouts and triage go to haiku by default; the operator may pick sonnet."""
        self.assertEqual(role_defaults.load(None)["read_delegate_model"], "haiku")
        self.assertIn("scouts over 3 tool calls and triage to a haiku subagent", self.nudge())
        self.roles(read_delegate_model="sonnet")
        roles = role_defaults.load(self.paths.settings)
        self.assertEqual((roles["read_delegate_model"], roles.sources["read_delegate_model"]), ("sonnet", "settings"))
        self.assertIn("triage to a sonnet subagent", hook._nudge_text(self.paths, {"session_id": "s2"}))
        self.assertIn('role read_delegate_model="sonnet" (settings)', "\n".join(role_defaults.show_lines(roles)))
        self.assertEqual(roles["native_edit_model"], "sonnet")  # the edit route is a separate item

    def test_read_delegate_model_does_not_move_the_edit_route(self):
        self.roles(read_delegate_model="sonnet", native_edit_model="opus")
        self.assertIn("native Senior subagent (model opus)", self.nudge())

    def test_haiku_edit_model_needs_grunt_writes(self):
        self.roles(native_edit_model="haiku", grunt_read_only=False)
        self.assertIn("native Junior subagent (model haiku)", self.nudge())

    def test_hook_text_changes_at_once(self):
        before = self.session()
        self.roles(small_task_calls=7)
        self.assertNotEqual(before, self.session())
        self.assertIn("7 or fewer tool calls", self.session())

    def test_install_renders_the_block_from_settings(self):
        (self.home / ".claude").mkdir()
        self.roles(small_task_calls=2)
        install_host_wiring(self.paths, InstallReceipt("a" * 64, Path("/usr/bin/python3").absolute(), None), claude_settings=False)
        self.assertIn("Keep routine reads of 2 or fewer tool calls", (self.home / ".claude/AGENTS.md").read_text(encoding="utf-8"))


class InvalidTest(_Home):
    CASES = (("unknown_item", 1), ("write_rung", "grunt"), ("grunt_read_only", "no"), ("native_small_edit", 0),
             ("native_edit_model", "gpt"), ("read_delegate_model", "fable"), ("read_delegate_model", 3), ("small_task_calls", 0), ("small_task_calls", 11),
             ("small_task_calls", True), ("small_task_calls", "3"), ("executive_judgment_only", None))

    def test_each_bad_item_falls_back_with_one_warning_naming_the_key(self):
        for key, value in self.CASES:
            with self.subTest(key=key, value=value):
                self.roles(**{key: value})
                roles = role_defaults.load(self.paths.settings)
                self.assertEqual(dict(roles), role_defaults.DEFAULTS)
                self.assertEqual(len(roles.warnings), 1, roles.warnings)
                self.assertIn(f"roles.{key}", roles.warnings[0])
                self.assertEqual(hook.route_rule(roles), hook.ROUTE_RULE)

    def test_good_item_kept_beside_a_bad_one(self):
        self.roles(small_task_calls=4, write_rung="intern")
        roles = role_defaults.load(self.paths.settings)
        self.assertEqual((roles["small_task_calls"], roles.sources["small_task_calls"]), (4, "settings"))
        self.assertEqual((roles["write_rung"], roles.sources["write_rung"]), ("workhorse", "default"))

    def test_haiku_with_read_only_grunt_falls_back(self):
        self.roles(native_edit_model="haiku", grunt_read_only=True)
        roles = role_defaults.load(self.paths.settings)
        self.assertEqual(roles["native_edit_model"], "sonnet")
        self.assertIn("roles.native_edit_model", roles.warnings[0])

    def test_loader_never_raises(self):
        for text in ("{not json", "[]", '{"roles": []}', '{"roles": "x"}', "\x00"):
            with self.subTest(text=text):
                self.settings(text)
                roles = role_defaults.load(self.paths.settings)
                self.assertEqual(dict(roles), role_defaults.DEFAULTS)
                self.assertIn(hook.ROUTE_RULE, self.session())
                self.assertEqual(self.nudge(), hook.NUDGE); (self.paths.state / "nudged/s1").unlink()

    def test_doctor_prints_values_sources_and_warning(self):
        self.roles(small_task_calls=4, write_rung="intern")
        out = self._doctor()
        self.assertIn("role small_task_calls=4 (settings)", out)
        self.assertIn('role native_edit_model="sonnet" (default)', out)
        warnings = [line for line in out.splitlines() if line.startswith("WARNING:") and "roles." in line]
        self.assertEqual(len(warnings), 1, out)
        self.assertIn("roles.write_rung", warnings[0])

    def test_doctor_with_no_file_has_no_role_warning(self):
        self.assertNotIn("roles.", self._doctor())

    def _doctor(self):
        out = io.StringIO()
        with mock.patch.object(cli, "_paths", return_value=self.paths), \
                mock.patch.object(cli, "check_install", return_value=DoctorReport(True, (), None, ())), \
                contextlib.redirect_stdout(out):
            cli.main(["doctor"])
        return out.getvalue()


class SetSurfaceTest(_Home):
    def setUp(self):
        super().setUp()
        self.paths.receipt.parent.mkdir(parents=True, exist_ok=True)  # repair runs only on an installed home
        InstallReceipt("a" * 64, Path("/usr/bin/python3").absolute(), None).save_atomic(self.paths.receipt)

    @unittest.skipIf(os.name == "nt", 'POSIX file modes are not enforced on Windows')
    def test_write_role_keeps_other_keys_and_reset_removes(self):
        self.settings({"agent_gate": "enforce", "legacy_routes": "off"})
        self.assertIn("role small_task_calls=5", hook.write_role(self.paths, "small_task_calls=5"))
        hook.write_role(self.paths, "grunt_read_only=false")
        data = json.loads(self.paths.settings.read_text(encoding="utf-8"))
        self.assertEqual(data["roles"], {"small_task_calls": 5, "grunt_read_only": False})
        self.assertEqual((data["agent_gate"], data["legacy_routes"]), ("enforce", "off"))
        self.assertEqual(oct(self.paths.settings.stat().st_mode & 0o777), "0o600")
        hook.write_role(self.paths, "small_task_calls=default")
        self.assertEqual(json.loads(self.paths.settings.read_text(encoding="utf-8"))["roles"], {"grunt_read_only": False})

    def test_write_role_rejects_bad_input_and_writes_nothing(self):
        for bad in ("small_task_calls=11", "write_rung=grunt", "nope=1", "small_task_calls"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                hook.write_role(self.paths, bad)
        self.assertFalse(self.paths.settings.exists())

    def test_write_role_refuses_a_malformed_file(self):
        self.settings("{not json")
        with self.assertRaises(RuntimeError): hook.write_role(self.paths, "small_task_calls=2")
        self.assertEqual(self.paths.settings.read_text(encoding="utf-8"), "{not json")

    def test_repair_role_stores_before_rendering(self):
        seen = {}
        def fake_install(args, source):
            seen["roles"] = role_defaults.load(self.paths.settings); return 0
        out = io.StringIO()
        with mock.patch.object(cli, "_paths", return_value=self.paths), \
                mock.patch.object(cli, "_install", side_effect=fake_install), contextlib.redirect_stdout(out):
            code = cli.main(["repair", "--source", self.tmp.name, "--no-host-wiring", "--role", "write_rung=orchestrator",
                             "--role", "small_task_calls=6"])
        self.assertEqual(code, 0)
        self.assertEqual((seen["roles"]["write_rung"], seen["roles"]["small_task_calls"]), ("orchestrator", 6))
        self.assertIn("re-renders the managed block", out.getvalue())

    def test_repair_bad_role_exits_2_without_installing(self):
        err = io.StringIO()
        with mock.patch.object(cli, "_paths", return_value=self.paths), \
                mock.patch.object(cli, "_install") as install, contextlib.redirect_stderr(err):
            code = cli.main(["repair", "--no-host-wiring", "--role", "small_task_calls=99"])
        self.assertEqual(code, 2)
        install.assert_not_called()
        self.assertIn("small_task_calls", err.getvalue())


class _ReadRoles:
    """Role values that note which items the block reads. Any other use than roles[key] fails."""
    def __init__(self, values): self.values, self.read = values, set()

    def __getitem__(self, key):
        self.read.add(key)
        return self.values[key]


class BlockSizeTest(unittest.TestCase):
    def test_heading_plus_at_most_five_lines_under_every_valid_setting(self):
        """Every combination is resolved. The block is rendered once per set of the values it reads: it is the same text
        for combinations that differ only in an item it does not read, such as the 1,000 values of free_diff_lines."""
        keys = list(role_defaults.DEFAULTS)
        grid = [list(role_defaults.CHOICES[k]) for k in keys]
        paths = InstallPaths.for_home(Path("/home/u").absolute())
        read, rendered = [], set()  # the items any render has read so far; the values of these items already rendered
        with mock.patch.object(role_defaults, "load") as load:  # one patch for the grid: patching costs more than a render
            for combo in itertools.product(*grid):
                roles = role_defaults.resolve({"roles": dict(zip(keys, combo))})
                if tuple([roles[k] for k in read]) in rendered:
                    continue
                load.return_value = seen = _ReadRoles(roles)
                lines = block_text(paths).splitlines()
                body = lines[lines.index(BEGIN) + 1:lines.index(END)]
                self.assertTrue(body[0].startswith("## agents-inc delegation"))
                self.assertLessEqual(len(body[1:]), 5, combo)
                self.assertNotIn("", body)
                self.assertTrue(all("\n" not in line for line in body))
                if not seen.read <= set(read):  # one more item matters: the values noted without it prove nothing
                    read, rendered = sorted(seen.read.union(read)), set()
                rendered.add(tuple([roles[k] for k in read]))
        self.assertTrue(rendered)


if __name__ == "__main__":
    unittest.main()
