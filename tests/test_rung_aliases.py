"""D110: the rungs are named Principal, Senior, Associate and Junior; the old words stay readable as aliases.

Stored tokens (models.json, ledger tier column, run records) keep the old words. Each reader of a rung word accepts both sets.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "skills" / "workerbee" / "scripts"
SPECKIT = ROOT / "skills" / "speckit-pipeline" / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(SPECKIT))
sys.path.insert(0, str(ROOT))

import dispatch_rungs  # noqa: E402
import check_dispatch_prompt  # noqa: E402
import render_dispatch  # noqa: E402

PAIRS = (("Principal", "executive"), ("Senior", "orchestrator"), ("Associate", "workhorse"), ("Junior", "grunt"))


class NormalizeRung(unittest.TestCase):
    def test_new_and_old_words_give_the_stored_token(self):
        for new, old in PAIRS:
            for word in (new, new.lower(), new.upper(), old, old.capitalize(), f"  {old} "):
                with self.subTest(word=word):
                    self.assertEqual(dispatch_rungs.normalize_rung(word), old)

    def test_unknown_and_non_text_give_none(self):
        for word in ("lead", "worker", "", None, 3):
            self.assertIsNone(dispatch_rungs.normalize_rung(word))

    def test_display_names_cover_every_ladder_rung(self):
        self.assertEqual({new: old for new, old in PAIRS}, {n: o for o, n in dispatch_rungs.RUNG_DISPLAY.items()})
        self.assertEqual(set(dispatch_rungs.RUNG_DISPLAY), set(dispatch_rungs.LADDER))


class Readers(unittest.TestCase):
    def test_rung_slot_sets_the_fan_out_default(self):
        for word, expect in (("Junior", "width 0, total 0, depth 0"), ("grunt", "width 0, total 0, depth 0"),
                             ("Associate", "width 2, total 4, depth 1"), ("workhorse", "width 2, total 4, depth 1"),
                             ("Principal", "width 3, total 6, depth 2")):
            with self.subTest(word=word):
                self.assertEqual(render_dispatch.default_fan_out({"RUNG": word}), expect)

    def test_rung_line_in_a_prompt_is_read_in_both_vocabularies(self):
        self.assertEqual(check_dispatch_prompt.known_rung("RUNG: Junior\n"), "grunt")
        self.assertEqual(check_dispatch_prompt.known_rung("rung: workhorse\n"), "workhorse")

    def test_role_words_rank_the_same_in_both_vocabularies(self):
        rank = check_dispatch_prompt._seat_rank
        for new, old in PAIRS:
            self.assertEqual(rank(new), rank(old), new)
            self.assertIsNotNone(rank(new))

    def test_check_dispatch_prompt_tier_flag_takes_junior_and_grunt(self):
        with tempfile.TemporaryDirectory() as tmp:
            prompt = Path(tmp) / "p.md"
            prompt.write_text("x\n", encoding="utf-8")
            for word, code in (("junior", 2), ("grunt", 2), ("workhorse", 2)):
                r = subprocess.run([sys.executable, str(SCRIPTS / "check_dispatch_prompt.py"), str(prompt), "--tier", word],
                                   capture_output=True, text=True, encoding="utf-8")
                if word == "workhorse":
                    self.assertEqual(r.returncode, 2)
                    self.assertIn("--tier must be junior (alias grunt)", r.stderr)
                else:  # accepted: the prompt itself is not compliant, but the flag is not refused
                    self.assertNotIn("--tier must be", r.stderr, word)

    def test_resolve_rung_finds_the_same_row_by_either_word(self):
        out = {}
        for word in ("Associate", "Workhorse", "senior", "Orchestrator", "Principal", "Executive", "Junior", "Grunt"):
            r = subprocess.run([sys.executable, str(SPECKIT / "resolve_rung.py"), word], capture_output=True, text=True,
                               encoding="utf-8", cwd=ROOT)
            self.assertEqual(r.returncode, 0, (word, r.stderr))
            out[word] = json.loads(r.stdout)["default"]
        self.assertEqual(out["Associate"], out["Workhorse"])
        self.assertEqual(out["senior"], out["Orchestrator"])
        self.assertEqual(out["Principal"], out["Executive"])
        self.assertEqual(out["Junior"], out["Grunt"])

    def test_ledger_bridge_maps_new_words_to_stored_tokens(self):
        import ledger_bridge
        for new, old in PAIRS:
            self.assertEqual(ledger_bridge._schema_tier(new), old)
            self.assertEqual(ledger_bridge._schema_tier(old), old)
        self.assertEqual(ledger_bridge._schema_tier("Supervisor"), "orchestrator")  # old ledger rows still load (D83 exception)
        with self.assertRaises(ValueError):
            ledger_bridge._schema_tier("lead")


if __name__ == "__main__":
    unittest.main()
