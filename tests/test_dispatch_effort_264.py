"""#264: slot EFFORT drives the real --effort; a flag/slot conflict is refused; the model prompt drops the EFFORT line."""
import importlib.util
import unittest
from pathlib import Path

from agents_inc.install import dispatch

ROOT = Path(__file__).resolve().parent.parent


class SlotEffort(unittest.TestCase):
    def test_level_word_from_slot(self):
        self.assertEqual(dispatch.slot_effort({"EFFORT": "high"}), "high")
        self.assertEqual(dispatch.slot_effort({"EFFORT": "Medium."}), "medium")
        self.assertEqual(dispatch.slot_effort({"EFFORT": "max -- hard refactor"}), "max")
        self.assertEqual(dispatch.slot_effort({"EFFORT": "ultra"}), "ultra")

    def test_only_a_whole_value_level_counts(self):
        for text in ("not high; use low", "use low", "highest", "xhigh", "effort control unavailable; intended level = low"):
            self.assertIsNone(dispatch.slot_effort({"EFFORT": text}), text)
        self.assertIsNone(dispatch.slot_effort({}))
        self.assertIsNone(dispatch.slot_effort({"EFFORT": 3}))

    def test_default_text_leaves_it_to_the_transport(self):
        spec = importlib.util.spec_from_file_location("rd264", ROOT / "skills/workerbee/scripts/render_dispatch.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.SLOT_DEFAULTS["EFFORT"], dispatch.DEFAULT_EFFORT_SLOT)
        self.assertIsNone(dispatch.slot_effort({"EFFORT": dispatch.DEFAULT_EFFORT_SLOT}))

    def test_model_prompt_drops_only_the_slot_line(self):
        prompt = ("ROLE: x\nTASK: step 1\nEFFORT: keep this task line\nCLASSIFICATION: internal\nEFFORT: high\n"
                  "SECOND-OPINION JUSTIFICATION: n/a\nmore effort words stay\n")
        out = dispatch.model_prompt(prompt)
        self.assertNotIn("EFFORT: high", out)
        self.assertIn("EFFORT: keep this task line", out)
        self.assertIn("CLASSIFICATION: internal\nSECOND-OPINION", out)
        self.assertIn("more effort words stay", out)
        self.assertEqual(dispatch.model_prompt("TASK: x\nEFFORT: mine\n"), "TASK: x\nEFFORT: mine\n")

    def test_every_guest_level_is_accepted_by_build_codex_argv(self):
        import re, tempfile
        from agents_inc.install import runtime
        from agents_inc.install.cli import _efforts
        ts = (ROOT / "mods/agents-inc/hooks/native/codex.ts").read_text(encoding="utf-8")
        levels = set(re.findall(r"'(\w+)'", re.search(r"CODEX_LEVELS[^=]*= new Set\(\[([^\]]*)\]", ts).group(1)))
        rung = dict(re.findall(r"(\w+): '(\w+)'", re.search(r"RUNG_EFFORT[^=]*= \{([^}]*)\}", ts).group(1)))
        self.assertEqual(set(rung), {"luna", "terra", "sol", "astra"})
        efforts = _efforts(ROOT)
        model_map = runtime.load_model_map(env={})
        with tempfile.TemporaryDirectory() as cwd:
            for nick, default in rung.items():
                for level in levels | {default}:
                    argv = runtime.build_codex_argv(Path("/usr/bin/true"), nick, level, Path(cwd), efforts, model_map)
                    self.assertTrue(argv, (nick, level))


if __name__ == "__main__":
    unittest.main()
