import json, unittest
from pathlib import Path
from agents_inc.verifier import verify, passed

FIX = Path(__file__).resolve().parent.parent / "fixtures"

class FixtureTest(unittest.TestCase):
    def _check(self, name, src_file):
        src = (FIX / name / src_file).read_text(encoding="utf-8")
        exp = json.loads((FIX / name / "expected.json").read_text(encoding="utf-8"))
        faults = json.loads((FIX / name / "faults.json").read_text(encoding="utf-8"))
        good = [dict(text="", **c) for c in exp["required_claims"]]
        bad = [dict(text="", **c) for c in faults["forged"]]
        self.assertTrue(passed(verify(src, name, good)), "expected claims must verify")
        r = verify(src, name, bad)
        self.assertEqual(r.matched, 0, "every seeded fault must fail")
        self.assertGreaterEqual(len(bad), 3)

    def test_sample_b(self): self._check("sample-b", "matter.md")
    def test_sample_a(self): self._check("sample-a", "design.md")

    def test_fixture_omissions_valid(self):
        for name in ["sample-b", "sample-a"]:
            faults = json.loads((FIX / name / "faults.json").read_text(encoding="utf-8"))
            omissions = faults.get("omissions", [])
            self.assertGreater(len(omissions), 0, f"{name} must have ≥1 omission")
            for om in omissions:
                self.assertIn("anchor", om, f"{name} omission missing anchor")
                self.assertIn("why", om, f"{name} omission missing why")
                self.assertGreater(len(om["why"]), 0, f"{name} omission why must be nonempty")
