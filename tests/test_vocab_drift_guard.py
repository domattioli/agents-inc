"""Over-engineering remediation (D37): D36 found agents_inc/models.json and
routing.json had silently drifted from docs/governance/ROUTING-RANKING.md's
rung table for an unknown period (opus unreachable, sol/luna cross-rung
mixed, terra missing) -- caught only by a manual audit, not by any test.
This guard makes that class of drift fail CI instead of waiting for the
next manual audit: every tier value in models.json/routing.json must be a
rung the live table of record actually names.
"""
import json
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "skills" / "speckit-pipeline" / "scripts"))
from resolve_rung import _RUNG_PAIRS, parse_rungs_table  # noqa: E402


def _valid_rungs() -> set[str]:
    md = (REPO_ROOT / "docs" / "governance" / "ROUTING-RANKING.md").read_text(encoding="utf-8")
    table = parse_rungs_table(md)
    names = {k.lower() for k in table}
    # D110: the table names the rungs Principal, Senior, Associate, Junior; the stored tokens in models.json and
    # routing.json keep the old words, which are aliases of the table names.
    return names | {_RUNG_PAIRS[n] for n in names if n in _RUNG_PAIRS}


class VocabDriftGuardTest(unittest.TestCase):
    def test_models_json_tiers_match_canon(self):
        valid = _valid_rungs()
        models = json.loads((REPO_ROOT / "agents_inc" / "models.json").read_text(encoding="utf-8"))["models"]
        bad = {name: m.get("tier") for name, m in models.items()
               if isinstance(m, dict) and m.get("tier") not in valid}
        self.assertEqual(bad, {}, f"models.json tier drifted from ROUTING-RANKING.md rungs {sorted(valid)}: {bad}")

    def test_routing_json_tier_keys_match_canon(self):
        valid = _valid_rungs()
        routing = json.loads((REPO_ROOT / "agents_inc" / "routing.json").read_text(encoding="utf-8"))
        tier_keys = set(routing.get("tiers", {}))
        self.assertTrue(tier_keys <= valid, f"routing.json tiers key drifted: {tier_keys - valid}")

    def test_routing_json_task_tier_values_match_canon(self):
        valid = _valid_rungs()
        routing = json.loads((REPO_ROOT / "agents_inc" / "routing.json").read_text(encoding="utf-8"))
        bad = {task: tier for task, tier in routing.get("task_tier", {}).items() if tier not in valid}
        self.assertEqual(bad, {}, f"routing.json task_tier drifted: {bad}")


if __name__ == "__main__":
    unittest.main()
