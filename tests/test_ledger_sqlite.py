"""SQLite lint parity and cycle safety."""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc import ledger


class SQLiteLintTest(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(tempfile.mkdtemp())

    def _node(self, node_id, run_id, model, tier, provider, parent_id, edge_type,
              gate_reason=None):
        ledger.record_dispatch(
            self.workspace, node_id=node_id, run_id=run_id, model=model, tier=tier,
            task="review" if edge_type == "reviews" else "extract", provider=provider,
            parent_id=parent_id, edge_type=edge_type, gate_reason=gate_reason,
        )
        ledger.record_return(
            self.workspace, node_id=node_id, status="returned", seconds=1.0,
            subscription_calls=1,
        )

    def _fixture(self, name):
        os.environ["WORKERBEES_STORE"] = "jsonl"
        try:
            if name == "sample-b":
                self._node("tim-root", "tim-run", "opus", "grunt", "anthropic", None, None)
                self._node("tim-review", "tim-run", "sonnet", "workhorse", "anthropic",
                           "tim-root", "reviews")
            else:
                self._node("dom-root", "dom-run", "opus", "orchestrator", "anthropic", None, None)
                self._node("dom-correct", "dom-run", "sonnet", "workhorse", "anthropic",
                           "dom-root", "corrects")
                self._node("dom-review", "dom-run", "haiku", "grunt", "anthropic",
                           "dom-correct", "reviews")
        finally:
            os.environ.pop("WORKERBEES_STORE", None)
        subprocess.run(
            [sys.executable, "tools/migrate_to_3nf.py", str(self.workspace)],
            cwd=Path(__file__).parent.parent, check=True, capture_output=True, text=True, encoding="utf-8",
        )

    @staticmethod
    def _verdicts(findings):
        return sorted((f.rule, tuple(f.node_ids)) for f in findings)

    def test_tim_and_dom_jsonl_sqlite_verdicts_match(self):
        for name in ("sample-b", "sample-a"):
            with self.subTest(name=name):
                self._fixture(name)
                jsonl = ledger.lint(workspace=self.workspace)
                sqlite = ledger.lint(source="sqlite", workspace=self.workspace)
                self.assertEqual(self._verdicts(jsonl), self._verdicts(sqlite))
                self.tearDown()
                self.setUp()

    def test_jsonl_depth_cycle_terminates_and_fails(self):
        a = ledger.Node("a", "r", "m", "grunt", "t", "p", "b", "corrects",
                        "returned", 1, 1, None, "t")
        b = ledger.Node("b", "r", "m", "grunt", "t", "p", "a", "corrects",
                        "returned", 1, 1, None, "t")
        findings = ledger.lint(ledger.Ledger({"a": a, "b": b}, []))
        self.assertEqual(["depth", "depth"], [f.rule for f in findings])

    def test_sqlite_depth_cycle_terminates_and_fails(self):
        self._fixture("sample-a")
        db = self.workspace / ".workerbees" / "workerbees.db"
        with sqlite3.connect(db) as conn:
            conn.execute(
                "INSERT INTO lineage(child_id, parent_id) VALUES (?, ?)",
                ("dom-root", "dom-correct"),
            )
        findings = ledger.lint(source="sqlite", workspace=self.workspace)
        cycle_nodes = {f.node_ids[0] for f in findings if f.rule == "depth"}
        self.assertEqual({"dom-root", "dom-correct", "dom-review"}, cycle_nodes)

    def test_load_from_sqlite_keeps_the_gate_reason(self):
        """Without it, lint reports frontier_without_gate for a run that had a reason."""
        with mock.patch.dict(os.environ, {"WORKERBEES_STORE": "sqlite"}):
            self._node("gated", "r", "opus", "executive", "claude", None, None, gate_reason="irreversible ruling")
            self._node("open", "r", "opus", "executive", "claude", None, None)
            loaded = ledger.load(self.workspace)
        self.assertEqual({n.id: n.gate_reason for n in loaded.nodes.values()},
                         {"gated": "irreversible ruling", "open": None})
        self.assertEqual([(f.rule, f.node_ids) for f in ledger.lint(loaded)], [("frontier_without_gate", ["open"])])

    def test_source_validation(self):
        with self.assertRaisesRegex(ValueError, "Invalid lint source"):
            ledger.lint(source="bogus", workspace=self.workspace)
        with self.assertRaisesRegex(ValueError, "workspace is required"):
            ledger.lint(source="sqlite")


if __name__ == "__main__":
    unittest.main()
