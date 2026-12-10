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
        self.assertEqual(dispatch.slot_effort({"EFFORT": "xhigh -- hard refactor"}), "xhigh")
        self.assertIsNone(dispatch.slot_effort({}))
        self.assertIsNone(dispatch.slot_effort({"EFFORT": 3}))

    def test_default_text_leaves_it_to_the_transport(self):
        spec = importlib.util.spec_from_file_location("rd264", ROOT / "skills/workerbee/scripts/render_dispatch.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.assertEqual(mod.SLOT_DEFAULTS["EFFORT"], dispatch.DEFAULT_EFFORT_SLOT)
        self.assertIsNone(dispatch.slot_effort({"EFFORT": dispatch.DEFAULT_EFFORT_SLOT}))

    def test_model_prompt_drops_only_the_effort_line(self):
        prompt = "ROLE: x\nCLASSIFICATION: internal\nEFFORT: high\nSECOND-OPINION JUSTIFICATION: n/a\nmore effort words stay\n"
        out = dispatch.model_prompt(prompt)
        self.assertNotIn("EFFORT: high", out)
        self.assertIn("CLASSIFICATION: internal\nSECOND-OPINION", out)
        self.assertIn("more effort words stay", out)


if __name__ == "__main__":
    unittest.main()
