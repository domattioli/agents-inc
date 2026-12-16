"""Retroactive Jev rung check over past dispatch run directories (tools/jev_route_replay.py)."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("jev_route_replay", ROOT / "tools" / "jev_route_replay.py")
replay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(replay)


def run_dir(root, rid, model, usage=True, slots=None):
    d = Path(root) / rid
    d.mkdir()
    (d / "run.json").write_text(json.dumps({"run_id": rid, "model": model, "effort": None, "outcome": "green"}))
    (d / "slots.json").write_text(json.dumps(slots or {"TASK": "fix a typo in README.md"}))
    if usage:
        (d / "usage.json").write_text(json.dumps({"input_tokens": 1_000_000, "output_tokens": 0,
                                                 "cache_read": 0, "cache_write": 0}))
    return d


def to_haiku(state, questions):
    return {"answers": {"model": {"probabilities": {"haiku": .9, "sonnet": .1, "opus": 0}},
                        "effort": {"probabilities": {"low": 1}}}, "usage": {"input_tokens": 500}}


class Replay(unittest.TestCase):
    def test_reprices_at_pick_and_rolls_up(self):
        with tempfile.TemporaryDirectory() as t:
            rows = [replay.replay_one(run_dir(t, "r1", "opus"), asker=to_haiku),
                    replay.replay_one(run_dir(t, "r2", "haiku"), asker=to_haiku),
                    replay.replay_one(run_dir(t, "r3", "sonnet", slots={"TASK": "x", "RUNG": "workhorse"}), asker=to_haiku)]
            self.assertEqual((rows[0]["usd_actual"], rows[0]["usd_at_jev_pick_est"]), (5.0, 1.0))
            self.assertEqual(rows[1]["jev"]["source"], "not-routable")
            self.assertEqual(rows[2]["jev"]["source"], "pinned")
            out = Path(t) / "rows.jsonl"
            out.write_text("".join(json.dumps(r) + "\n" for r in rows))
            text = replay.rollup(out)
        self.assertIn("Jev would move down: 1 of 1 asked (opus -> haiku: 1)", text)
        self.assertIn("estimate, no quality check", text)

    def test_unreadable_run_is_skipped(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "bad"
            d.mkdir()
            (d / "run.json").write_text("{")
            self.assertIsNone(replay.replay_one(d, asker=to_haiku))


if __name__ == "__main__":
    unittest.main()
