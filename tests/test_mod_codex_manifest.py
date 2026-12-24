"""Issue #267: every mod in mods/ must load in Codex without a warning.

Codex can import the Claude Code plugins of a machine into its own plugin cache. A mod folder is then read by both hosts,
but `hooks/hooks.json` holds the Claude Code form `{"modules": [...]}`, which Codex rejects. The file cannot move, because
`claude plugin test` looks for the module list at that path only. So each mod carries `.codex-plugin/plugin.json`, the
manifest Codex reads first, with an empty hooks object inline.

The rules below were checked offline against Codex 0.177.3 and 0.179.0 with the app-server call `hooks/list`."""
import json
import unittest
from pathlib import Path

MODS = Path(__file__).resolve().parent.parent / "mods"
CODEX_HOOK_KEYS = {"description", "hooks"}  # the two fields the Codex parser accepts at the top level


def _json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _mods():
    return sorted(p.parent.parent for p in MODS.glob("*/.claude-plugin/plugin.json"))


def codex_manifest(mod):
    """The manifest Codex loads: its own one first, then the Claude Code one."""
    own = mod / ".codex-plugin/plugin.json"
    return _json(own if own.is_file() else mod / ".claude-plugin/plugin.json")


def codex_hook_configs(mod):
    """The hook configs Codex parses. A `hooks` value that is no path and no Codex hooks object is ignored, and Codex
    then reads `hooks/hooks.json`."""
    hooks = codex_manifest(mod).get("hooks")
    if isinstance(hooks, dict) and set(hooks) <= CODEX_HOOK_KEYS:
        return [hooks]
    paths = [hooks] if isinstance(hooks, str) else hooks if isinstance(hooks, list) else []
    files = [mod / p for p in paths if isinstance(p, str)] or [mod / "hooks/hooks.json"]
    return [_json(f) for f in files if f.is_file()]


class ModCodexManifestTest(unittest.TestCase):
    def test_mods_are_found(self):
        self.assertGreaterEqual({m.name for m in _mods()}, {"agents-inc", "delegate-pane"})

    def test_codex_never_parses_a_claude_only_hooks_file(self):
        for mod in _mods():
            for config in codex_hook_configs(mod):
                with self.subTest(mod=mod.name):
                    self.assertLessEqual(set(config), CODEX_HOOK_KEYS, "Codex rejects any other top-level field")

    def test_codex_gets_no_server_it_cannot_start(self):
        """Codex passes `${CLAUDE_PLUGIN_ROOT}` to the command unexpanded, so such a server fails at every start."""
        for mod in _mods():
            with self.subTest(mod=mod.name):
                self.assertNotIn("${CLAUDE_PLUGIN_ROOT}", json.dumps(codex_manifest(mod).get("mcpServers")))

    def test_both_manifests_name_the_same_release(self):
        for mod in _mods():
            claude, codex = _json(mod / ".claude-plugin/plugin.json"), codex_manifest(mod)
            with self.subTest(mod=mod.name):
                self.assertEqual((codex["name"], codex["version"]), (claude["name"], claude["version"]),
                                 "bump .codex-plugin/plugin.json together with .claude-plugin/plugin.json")

    def test_claude_code_still_finds_the_modules(self):
        for mod in _mods():
            modules = _json(mod / "hooks/hooks.json")["modules"]
            with self.subTest(mod=mod.name):
                self.assertTrue(modules)
                for module in modules:
                    self.assertTrue((mod / "hooks" / module).is_file(), module)


if __name__ == "__main__":
    unittest.main()
