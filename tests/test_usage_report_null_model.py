"""usage_report.sh reports usage rows without a model name: bridge.py writes model null for its default model."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "codex-bridge" / "scripts" / "usage_report.sh"


@unittest.skipIf(os.name == "nt", "bash script cannot run on Windows")
class NullModelTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / ".codex-bridge").mkdir()
        rows = [{"ts": "2026-12-01T00:00:00Z", "backend": "codex", "model": model, "input_tokens": 7, "output_tokens": 3}
                for model in ("gpt-test", None)]
        (self.home / ".codex-bridge" / "usage.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows),
                                                                 encoding="utf-8")

    def _report(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        r = subprocess.run(["bash", str(SCRIPT), *args], env=env, cwd=self.home, capture_output=True, text=True,
                           encoding="utf-8", timeout=60, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def test_json_holds_the_row_with_and_without_a_model(self):
        usage = json.loads(self._report("--json"))["usage_by_model"]
        self.assertEqual([row["input_tokens"] for row in usage.values()], [7, 7])

    def test_table_and_wildcard_plan(self):
        prices = self.home / "prices.json"
        prices.write_text(json.dumps({"models": {}, "subscriptions": {"plan": {"monthly_usd": 1, "covers": ["gpt-*"]}}}),
                          encoding="utf-8")
        out = self._report("--prices", str(prices))
        self.assertIn("records: 2", out)
        self.assertEqual(sum(line.startswith("codex") for line in out.splitlines()), 2, out)


if __name__ == "__main__":
    unittest.main()
