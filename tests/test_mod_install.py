"""Spec 027 FR-028: install, repair and uninstall register the agents-inc mod with the Claude CLI; doctor warns when it
is missing. Every run uses a temp HOME and a fake `claude` first on PATH that records its argv."""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
os.environ.setdefault("AGENTS_INC_NO_UPDATE_CHECK", "1")  # no PyPI request from tests

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = "agents-inc@agents-inc-local"
FAKE_CLAUDE = """#!/bin/sh
echo "$@" >> "$HOME/claude.log"
if [ "$1 $2" = "plugin list" ]; then cat "$HOME/claude.plugins" 2>/dev/null; fi
if [ "$1 $2 $3" = "plugin install %(plugin)s" ] && [ -z "$FAKE_CLAUDE_FAIL" ]; then echo %(plugin)s > "$HOME/claude.plugins"; fi
if [ "$1 $2" = "plugin uninstall" ]; then rm -f "$HOME/claude.plugins"; fi
if [ -n "$FAKE_CLAUDE_FAIL" ]; then printf 'first\n\nboom: marketplace unreachable\n\n' >&2; exit 1; fi
exit 0
""" % {"plugin": PLUGIN}


def _rmtree(path):
    for dirpath, dirnames, _ in os.walk(path):
        for d in dirnames:
            os.chmod(os.path.join(dirpath, d), 0o700)
    shutil.rmtree(path, onerror=lambda func, p, _: (os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC), func(p)))


@unittest.skipIf(os.name == "nt", "requires a Unix shell executable fixture")
class ModInstallTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(_rmtree, self.home)
        self.src = self.home / "src"
        ignore = shutil.ignore_patterns("__pycache__", "*.bak", "node_modules", "types")
        for item in ("agents_inc", "skills/workerbee", "skills/codex-bridge", "mods/agents-inc"):
            shutil.copytree(ROOT / item, self.src / item, ignore=ignore)
        self.bin = self.home / "fakebin"
        self.bin.mkdir()
        claude = self.bin / "claude"
        claude.write_text(FAKE_CLAUDE, encoding="utf-8")
        claude.chmod(0o700)
        self.log = self.home / "claude.log"

    def _cli(self, *argv, claude=True, **env):
        path = (str(self.bin) + os.pathsep if claude else "") + "/usr/bin:/bin"
        e = dict(os.environ, HOME=str(self.home), PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1", PATH=path, **env)
        return subprocess.run([sys.executable, "-m", "agents_inc.install.cli", *argv],
                              cwd=self.home, env=e, capture_output=True, text=True, encoding="utf-8")

    def _install(self, command="install", *extra, **kw):
        return self._cli(command, "--source", str(self.src), "--without-codex", "--no-host-wiring", *extra, **kw)

    def _calls(self):
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def test_bundle_carries_the_mod(self):
        self.assertEqual(self._install().returncode, 0)
        current = self.home / ".local/share/agents-inc/current"
        self.assertTrue((current / "mods/agents-inc/.claude-plugin/plugin.json").is_file())
        self.assertTrue((current / "mods/agents-inc/.codex-plugin/plugin.json").is_file())

    def test_bundle_carries_the_luna_type(self):
        """Spec 028 FR-019: the bundle holds luna.ts, and the one module hooks.json lists is the entry that loads it."""
        self.assertEqual(self._install().returncode, 0)
        hooks = self.home / ".local/share/agents-inc/current/mods/agents-inc/hooks"
        self.assertGreater((hooks / "luna.ts").stat().st_size, 0)
        self.assertEqual(json.loads((hooks / "hooks.json").read_text(encoding="utf-8"))["modules"], ["mod.ts"])
        self.assertIn("./luna", (hooks / "mod.ts").read_text(encoding="utf-8"))

    def test_install_adds_the_marketplace_then_installs_the_plugin(self):
        r = self._install()
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = [c for c in self._calls() if not c.startswith("plugin list")]
        self.assertEqual(len(calls), 2, calls)
        self.assertTrue(calls[0].startswith("plugin marketplace add "), calls)
        self.assertIn("/mods/agents-inc", calls[0])
        self.assertEqual(calls[1], f"plugin install {PLUGIN}")

    def test_repair_refreshes_an_installed_plugin(self):
        """Spec 031 FR-014: an installed plugin gets a marketplace update and a plugin update, nothing else."""
        self._install()
        self.log.unlink()
        self.assertEqual(self._install("repair").returncode, 0)
        self.assertEqual([c for c in self._calls() if not c.startswith("plugin list")],
                         ["plugin marketplace update agents-inc-local", f"plugin update {PLUGIN}"])

    def test_failed_refresh_is_a_warning_only(self):
        self._install()
        r = self._install("repair", FAKE_CLAUDE_FAIL="1")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bundled_manifest_declares_the_delegate_agent_server(self):
        """Spec 031 FR-013: the plugin manifest ships the DelegateAgent MCP server through a shim."""
        manifest = json.loads((ROOT / "mods/agents-inc/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
        server = manifest["mcpServers"]["delegate-agent"]
        self.assertEqual(server["command"], "sh")
        self.assertEqual(server["args"], ["${CLAUDE_PLUGIN_ROOT}/mcp/delegate_agent.sh"])
        self.assertTrue((ROOT / "mods/agents-inc/mcp/delegate_agent.sh").is_file())
        self.assertGreater(tuple(int(x) for x in manifest["version"].split(".")), (0, 1, 0))

    def test_shim_without_a_release_exits_1_with_a_message(self):
        r = subprocess.run(["sh", str(ROOT / "mods/agents-inc/mcp/delegate_agent.sh")], capture_output=True, text=True,
                           env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, encoding="utf-8")
        self.assertEqual(r.returncode, 1)
        self.assertIn("agents-inc release not installed", r.stderr)

    def _doctor_out(self, mcp_list):
        shutil.copy(ROOT / "tests/fixtures/fake_claude/claude", self.bin / "claude")
        self._install("install", "--no-mod")
        return self._cli("doctor", FAKE_CLAUDE_PLUGIN_LIST=PLUGIN, FAKE_CLAUDE_MCP_LIST=mcp_list).stdout

    def test_doctor_warns_on_a_user_scope_delegate_agent(self):
        out = self._doctor_out("delegate-agent: python3 /x/codex_agent_mcp.py - Connected")
        self.assertIn("claude mcp remove --scope user delegate-agent", out)

    def test_doctor_is_quiet_for_the_plugin_server_only(self):
        out = self._doctor_out("plugin:agents-inc:delegate-agent: sh /x/delegate_agent.sh - Connected")
        self.assertNotIn("claude mcp remove", out)

    def test_no_mod_skips_every_claude_call(self):
        self.assertEqual(self._install("install", "--no-mod").returncode, 0)
        self.assertEqual(self._calls(), [])

    def test_missing_claude_cli_is_not_an_error(self):
        r = self._install(claude=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self._calls(), [])

    def test_failing_claude_cli_warns_and_stays_green(self):
        r = self._install(FAKE_CLAUDE_FAIL="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("warning: mod install failed", r.stdout + r.stderr)
        self.assertIn("(1: boom: marketplace unreachable)", r.stdout + r.stderr)

    def test_uninstall_removes_the_plugin_and_the_marketplace(self):
        self._install()
        self.log.unlink()
        r = self._cli("uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"plugin uninstall {PLUGIN}", self._calls())
        self.assertIn("plugin marketplace remove agents-inc-local", self._calls())

    def test_doctor_warns_until_the_mod_is_installed(self):
        self._install("install", "--no-mod")
        self.assertIn("MOD_NOT_INSTALLED", self._cli("doctor").stdout)
        self._install()
        self.assertNotIn("MOD_NOT_INSTALLED", self._cli("doctor").stdout)


class ModHomeTest(unittest.TestCase):
    """The claude CLI runs with the install's HOME, never the caller's: an in-process install into a temp home once
    registered the mod in the operator's real Claude config (spec 027 slice 2 review)."""

    def test_every_claude_call_gets_the_install_home(self):
        from unittest import mock
        from agents_inc.install import cli
        home = Path(tempfile.mkdtemp())
        self.addCleanup(_rmtree, home)
        (home / "current/mods/agents-inc/.claude-plugin").mkdir(parents=True)
        (home / "current/mods/agents-inc/.claude-plugin/plugin.json").write_text("{}", encoding="utf-8")
        paths = mock.Mock(home=home, current=home / "current")
        done = subprocess.CompletedProcess([], 0, "", "")
        with mock.patch.object(cli.shutil, "which", return_value=str(home / "fake-claude")), \
                mock.patch.object(cli.subprocess, "run", return_value=done) as run:
            cli.install_mod(paths, [])
            cli.uninstall_mod(paths)
        self.assertGreaterEqual(run.call_count, 4)
        for call in run.call_args_list:
            self.assertEqual(call.kwargs["env"]["HOME"], str(home))


class PaneModsTest(unittest.TestCase):
    """Pane mods (delegate-pane) install by default and are skipped when the release does not ship them."""

    def _paths(self, shipped):
        from unittest import mock
        home = Path(tempfile.mkdtemp())
        self.addCleanup(_rmtree, home)
        for name in shipped:
            (home / "current/mods" / name / ".claude-plugin").mkdir(parents=True)
            (home / "current/mods" / name / ".claude-plugin/plugin.json").write_text("{}", encoding="utf-8")
        return mock.Mock(home=home, current=home / "current")

    def _run(self, paths, listed=""):
        from unittest import mock
        from agents_inc.install import cli
        def fake(argv, **kw):
            return subprocess.CompletedProcess(argv, 0, listed if argv[1:3] == ["plugin", "list"] else "", "")
        notices = []
        with mock.patch.object(cli.shutil, "which", return_value="claude"), mock.patch.object(cli.subprocess, "run", side_effect=fake) as run:
            cli.install_pane_mods(paths, notices)
        return [list(c.args[0][1:]) for c in run.call_args_list], notices

    WRITES = ("install", "uninstall", "update", "add", "remove")

    def _writes(self, calls):
        return [c for c in calls if c[:2] != ["plugin", "list"]]

    def _market(self, paths, *names):
        plugins = paths.home / ".claude/plugins"
        plugins.mkdir(parents=True, exist_ok=True)
        (plugins / "known_marketplaces.json").write_text(json.dumps({n: {"source": {"path": "/x"}} for n in names}), encoding="utf-8")

    def test_clean_machine_installs_only_delegate_pane(self):
        calls, notices = self._run(self._paths(["delegate-pane", "agents-manager"]))
        self.assertIn(["plugin", "install", "delegate-pane@delegate-pane-local"], calls)
        self.assertFalse(any("agents-manager" in " ".join(c) or "luna-pane" in " ".join(c) for c in calls))
        self.assertEqual(notices, [])

    def test_retired_listed_plugins_are_uninstalled(self):
        paths = self._paths(["delegate-pane"])
        calls, notices = self._run(paths, listed="agents-manager@agents-manager-local luna-pane@luna-pane-local")
        self.assertIn(["plugin", "uninstall", "agents-manager@agents-manager-local"], calls)
        self.assertIn(["plugin", "uninstall", "luna-pane@luna-pane-local"], calls)
        self.assertEqual(notices, [])

    def test_retired_marketplace_in_known_file_is_removed(self):
        paths = self._paths(["delegate-pane"])
        self._market(paths, "luna-pane-local")
        calls, _ = self._run(paths)
        self.assertIn(["plugin", "marketplace", "remove", "luna-pane-local"], calls)
        self.assertNotIn(["plugin", "marketplace", "remove", "agents-manager-local"], calls)
        self.assertFalse(any(c[:2] == ["plugin", "uninstall"] for c in calls))

    def test_second_run_makes_no_retirement_calls(self):
        paths = self._paths([])
        calls, _ = self._run(paths)
        self.assertEqual(self._writes(calls), [])

    def test_failed_retired_uninstall_is_a_notice(self):
        from unittest import mock
        from agents_inc.install import cli
        paths = self._paths([])
        def fake(argv, **kw):
            if argv[1:3] == ["plugin", "list"]: return subprocess.CompletedProcess(argv, 0, "luna-pane@luna-pane-local", "")
            return subprocess.CompletedProcess(argv, 1, "", "boom")
        notices = []
        with mock.patch.object(cli.shutil, "which", return_value="claude"), mock.patch.object(cli.subprocess, "run", side_effect=fake):
            cli.install_pane_mods(paths, notices)
        self.assertEqual(len(notices), 1)
        self.assertIn("luna-pane@luna-pane-local", notices[0])

    def test_agents_manager_not_in_bundle_allowlist(self):
        from agents_inc.install import bundle
        self.assertNotIn("mods/agents-manager", bundle.OPTIONAL_ALLOWLIST)
        self.assertIn("mods/delegate-pane", bundle.OPTIONAL_ALLOWLIST)

    def test_unshipped_pane_skipped_and_no_write_call(self):
        calls, _ = self._run(self._paths([]))
        self.assertEqual(self._writes(calls), [])

    def test_installed_pane_is_refreshed_not_readded(self):
        calls, _ = self._run(self._paths(["delegate-pane"]), listed="delegate-pane@delegate-pane-local")
        self.assertIn(["plugin", "update", "delegate-pane@delegate-pane-local"], calls)
        self.assertFalse(any(c[:2] == ["plugin", "install"] for c in calls))

    def test_repair_repoints_a_marketplace_pinned_to_an_old_release(self):
        """MOD_VERSION_MISMATCH after repair: the marketplace is a directory source pinned to the old release dir, so
        `marketplace update` re-read the old plugin.json. A path that differs from the current release is re-added."""
        paths = self._paths(["delegate-pane"])
        plugins = paths.home / ".claude/plugins"
        plugins.mkdir(parents=True)
        (plugins / "known_marketplaces.json").write_text(json.dumps(
            {"delegate-pane-local": {"source": {"source": "directory", "path": "/old/release/mods/delegate-pane"}}}), encoding="utf-8")
        calls, notices = self._run(paths, listed="delegate-pane@delegate-pane-local")
        target = str((paths.current / "mods/delegate-pane").resolve())
        self.assertEqual([c for c in calls if c[:2] != ["plugin", "list"]],
                         [["plugin", "marketplace", "remove", "delegate-pane-local"], ["plugin", "marketplace", "add", target],
                          ["plugin", "install", "delegate-pane@delegate-pane-local"]])
        self.assertEqual(notices, [])

    def test_repair_on_the_current_release_only_refreshes(self):
        paths = self._paths(["delegate-pane"])
        plugins = paths.home / ".claude/plugins"
        plugins.mkdir(parents=True)
        target = str((paths.current / "mods/delegate-pane").resolve())
        (plugins / "known_marketplaces.json").write_text(json.dumps({"delegate-pane-local": {"source": {"path": target}}}), encoding="utf-8")
        calls, _ = self._run(paths, listed="delegate-pane@delegate-pane-local")
        self.assertNotIn(["plugin", "marketplace", "remove", "delegate-pane-local"], calls)
        self.assertIn(["plugin", "update", "delegate-pane@delegate-pane-local"], calls)

    def test_uninstall_covers_pane_mods(self):
        from agents_inc.install import cli
        flat = [" ".join(a) for a in cli.MOD_UNINSTALL_ARGVS]
        self.assertIn("plugin uninstall delegate-pane@delegate-pane-local", flat)
        self.assertIn("plugin marketplace remove agents-manager-local", flat)


if __name__ == "__main__":
    unittest.main()
