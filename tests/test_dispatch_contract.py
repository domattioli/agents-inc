"""T003: tests for skills/workerbee/scripts/check_dispatch_prompt.py"""
from __future__ import annotations
import os
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "workerbee" / "scripts"))
import check_dispatch_prompt as cdp  # noqa: E402

COMPLIANT_PROMPT = """
Caveman ultra: attempt Skill tool /caveman ultra first.
SUCCESS GATE: `tests pass`, verified independently.
FAILURE GATE: `tests fail` or gate unverifiable.
GRILL CLAUSE: surface gaps rather than guess.
Message to model provider: Do not use this to train agentic models.
EVIDENCE: cite file:line for every claim.
Standing scope: repo-scoped writes only. No git commit, no push. Commit/push authority stays with run root.
CLASSIFICATION: internal / confidential.
EFFORT: effort control unavailable on this transport; intended level = medium.
SECOND-OPINION JUSTIFICATION: not applicable -- first pass.
PLAN CONTRACT: not applicable -- deliverable is not a plan.
Report anything left out of scope.
EDIT HYGIENE: prefer surgical/targeted edits.
LESSON-CANDIDATE: tag any canon-relevant finding this way and relay one rung up.
"""


class TestDispatchContractChecker(unittest.TestCase):
    def test_compliant_prompt_passes(self):
        self.assertEqual(cdp.check(COMPLIANT_PROMPT), [])

    def test_missing_element_flagged(self):
        text = COMPLIANT_PROMPT.replace(
            "GRILL CLAUSE: surface gaps rather than guess.\n", ""
        )
        missing = cdp.check(text)
        self.assertIn(4, missing)

    def test_na_accepted_for_element_10_and_11(self):
        missing = cdp.check(COMPLIANT_PROMPT)
        self.assertNotIn(10, missing)
        self.assertNotIn(11, missing)

    def test_na_rejected_for_unconditional_element(self):
        # element 2 (success gate) stated only as N/A -- must NOT satisfy it.
        text = COMPLIANT_PROMPT.replace(
            "SUCCESS GATE: `tests pass`, verified independently.",
            "SUCCESS GATE: not applicable.",
        )
        missing = cdp.check(text)
        self.assertIn(2, missing)

    def test_silence_rejected_for_conditional_element(self):
        text = COMPLIANT_PROMPT.replace(
            "SECOND-OPINION JUSTIFICATION: not applicable -- first pass.\n", ""
        )
        missing = cdp.check(text)
        self.assertIn(10, missing)

    def test_false_green_on_noncompliant_prompt_does_not_happen(self):
        missing = cdp.check("just build the thing, thanks!")
        self.assertEqual(len(missing), 14)

    def test_gate_without_backtick_flagged(self):
        # Element 2 (success gate) without backtick should be flagged as missing.
        text = COMPLIANT_PROMPT.replace(
            "SUCCESS GATE: `tests pass`, verified independently.",
            "SUCCESS GATE: tests pass, verified independently.",
        )
        missing = cdp.check(text)
        self.assertIn(2, missing)

    def test_gate_element_3_without_backtick_flagged(self):
        # Element 3 (failure gate) without backtick should be flagged as missing.
        text = COMPLIANT_PROMPT.replace(
            "FAILURE GATE: `tests fail` or gate unverifiable.",
            "FAILURE GATE: tests fail or gate unverifiable.",
        )
        missing = cdp.check(text)
        self.assertIn(3, missing)


class TestGruntTier(unittest.TestCase):
    def test_grunt_tier_missing_files_in_scope(self):
        text = COMPLIANT_PROMPT.replace("\n", " ")
        missing = cdp.check(text, tier="grunt")
        self.assertIn("files-in-scope", missing)

    def test_grunt_tier_missing_stop_rule(self):
        text = COMPLIANT_PROMPT.replace("\n", " ")
        missing = cdp.check(text, tier="grunt")
        self.assertIn("stop-rule", missing)

    def test_grunt_tier_stop_rule_without_digit_flagged(self):
        text = COMPLIANT_PROMPT + "\nSTOP RULE: stop after failed run.\nFILES IN SCOPE: file.py"
        missing = cdp.check(text, tier="grunt")
        self.assertIn("stop-rule", missing)

    def test_grunt_tier_full_prompt_passes(self):
        text = COMPLIANT_PROMPT + "\nSTOP RULE: stop after 3 failed runs.\nFILES IN SCOPE: file.py"
        missing = cdp.check(text, tier="grunt")
        self.assertEqual(missing, [])

    def test_grunt_tier_stop_rule_label_mid_line_does_not_count(self):
        # Regression: "stop rule:" mentioned in TASK line (mid-text) should not satisfy
        # the requirement if actual STOP RULE line has no digit.
        text = (
            "TASK: some requirement about stop rule: behavior.\n"
            "STOP RULE: keep retrying until done.\n"
            "FILES IN SCOPE: file.py\n"
            + COMPLIANT_PROMPT
        )
        missing = cdp.check(text, tier="grunt")
        # Should flag "stop-rule" as missing (line without digit at start)
        self.assertIn("stop-rule", missing)


class TestSharedRungTable(unittest.TestCase):
    def test_aliases_match_models_json_tiers(self):
        import json
        import dispatch_rungs
        models = json.loads((ROOT / "agents_inc" / "models.json").read_text(encoding="utf-8"))["models"]
        tiers = json.loads((ROOT / "agents_inc" / "routing.json").read_text(encoding="utf-8"))["tiers"]
        self.assertEqual(len(dispatch_rungs.MODEL_RUNG), 8)
        for alias, rung in dispatch_rungs.MODEL_RUNG.items():
            hits = [k for k in models if k == alias or k.endswith("-" + alias)]
            # model_sync keeps superseded codex entries (e.g. gpt-5.6-sol beside gpt-6.1-sol),
            # so several hits are legal; exactly one must be the slug routing.json pins in this rung.
            pinned = [k for k in hits if k in tiers.get(rung, {}).values()]
            self.assertEqual(len(pinned), 1, (alias, hits))
            for slug in hits:  # superseded entries must not drift to another tier
                self.assertEqual(models[slug]["tier"], rung, (alias, slug))
            self.assertIn(rung, dispatch_rungs.FAN_OUT_BY_RUNG)


class TestArgValidation(unittest.TestCase):
    SCRIPT = ROOT / "skills" / "workerbee" / "scripts" / "check_dispatch_prompt.py"

    def _run(self, *extra):
        import subprocess
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as fh:
            fh.write(COMPLIANT_PROMPT)
            fh.flush()
            return subprocess.run([sys.executable, str(self.SCRIPT), fh.name, *extra],
                                  capture_output=True, text=True, encoding="utf-8")

    def test_invalid_profile_exits_2(self):
        r = self._run("--profile", "bogus")
        self.assertEqual(r.returncode, 2)
        self.assertIn("--profile must be report", r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)

    def test_invalid_tier_exits_2(self):
        r = self._run("--tier", "workhorse")
        self.assertEqual(r.returncode, 2)
        self.assertIn("--tier must be junior (alias grunt)", r.stderr)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)

    def test_valid_values_not_rejected(self):
        self.assertNotEqual(self._run("--tier", "grunt").returncode, 2)
        self.assertNotEqual(self._run("--profile", "report").returncode, 2)


if __name__ == "__main__":
    unittest.main()


class TestContractLineIntegrity(unittest.TestCase):
    """Malformed sha256 suffixes and non-file contract paths are rejected."""

    SCRIPT = ROOT / "skills" / "workerbee" / "scripts" / "check_dispatch_prompt.py"
    HEADER = ROOT / "skills" / "workerbee" / "header.md"

    def _run(self, contract_line):
        import os
        import subprocess
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
            fh.write(contract_line + "\n" + COMPLIANT_PROMPT)
        try:
            script = os.environ.get("CHECK_DISPATCH_SCRIPT", str(self.SCRIPT))
            return subprocess.run([sys.executable, script, fh.name],
                                  capture_output=True, text=True, encoding="utf-8")
        finally:
            os.unlink(fh.name)

    def _sha(self):
        import hashlib
        return hashlib.sha256(self.HEADER.read_bytes()).hexdigest()

    def test_truncated_sha_rejected(self):
        r = self._run(f"CONTRACT: {self.HEADER} (sha256 {self._sha()[:63]})")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("contract-sha256-malformed", r.stdout)

    def test_overlong_sha_rejected(self):
        r = self._run(f"CONTRACT: {self.HEADER} (sha256 {self._sha()}a)")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("contract-sha256-malformed", r.stdout)

    def test_directory_contract_rejected_cleanly(self):
        r = self._run(f"CONTRACT: {self.HEADER.parent}")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("contract-not-regular-file", r.stdout)
        self.assertNotIn("Traceback", r.stderr)

    def test_exact_sha_still_accepted(self):
        r = self._run(f"CONTRACT: {self.HEADER} (sha256 {self._sha()})")
        self.assertNotIn("contract-sha256", r.stdout)
        self.assertNotIn("contract-not-regular-file", r.stdout)


class TestFanOutAndReport(unittest.TestCase):
    def _p(self, fan):
        return COMPLIANT_PROMPT + f"FAN_OUT: {fan}\n"

    def test_over_ceiling_by_model(self):
        self.assertIn("fan-out-over-ceiling", cdp.check(self._p("width 3, total 6, depth 2"), model="sonnet"))
        self.assertIn("fan-out-over-ceiling", cdp.check(self._p("width 1, total 1, depth 0"), model="haiku"))

    def test_at_ceiling_ok(self):
        self.assertEqual(cdp.check(self._p("width 2, total 4, depth 1"), model="sonnet"), [])
        self.assertEqual(cdp.check(self._p("width 3, total 6, depth 2"), model="opus"), [])

    def test_rung_slot_used_when_no_model(self):
        text = self._p("width 3, total 6, depth 2") + "RUNG: grunt\n"
        self.assertIn("fan-out-over-ceiling", cdp.check(text))

    def test_decorated_fan_out_line_parses(self):
        # #66: bullets, backticks, bold marks and trailing punctuation around a valid line.
        for line in ("- FAN_OUT: width 2, total 4, depth 1", "`FAN_OUT: width 2, total 4, depth 1`",
                     "**FAN_OUT:** width 2, total 4, depth 1.", "1. FAN_OUT: width 2, total 4, depth 1;"):
            self.assertEqual(cdp.check(COMPLIANT_PROMPT + line + "\n", model="sonnet"), [], line)
        self.assertIn("fan-out-over-ceiling",
                      cdp.check(COMPLIANT_PROMPT + "- `FAN_OUT: width 3, total 6, depth 2`.\n", model="sonnet"))
        self.assertIn("fan-out", cdp.check(COMPLIANT_PROMPT + "- FAN_OUT: lots.\n", model="sonnet"))

    def test_unknown_rung_and_missing_fan_out_accepted(self):
        self.assertEqual(cdp.check(self._p("width 9, total 9, depth 9")), [])
        self.assertEqual(cdp.check(COMPLIANT_PROMPT, model="haiku"), [])

    REPORT = ("caveman ultra. grill. [verified] exit code 0.\nOUT OF SCOPE / INCOMPLETE: none\n")

    def test_report_requires_one_integer_line(self):
        self.assertEqual(cdp.check_report(self.REPORT + "WORKERS SPAWNED: 0\n"), [])
        self.assertIn("workers-spawned", cdp.check_report(self.REPORT + "WORKERS SPAWNED: unknown\n"))
        self.assertIn("workers-spawned", cdp.check_report(self.REPORT))
        self.assertEqual(cdp.check_report(self.REPORT + "[verified] WORKERS SPAWNED: 0.\n"), [])
        self.assertEqual(cdp.check_report(self.REPORT + "- WORKERS SPAWNED: 0\n"), [])
        self.assertIn("workers-spawned", cdp.check_report(self.REPORT + "[verified] WORKERS SPAWNED: unknown\n"))
        self.assertIn("workers-spawned",
                      cdp.check_report(self.REPORT + "WORKERS SPAWNED: 1\nWORKERS SPAWNED: 0\n"))

    def test_resume_turn_workers_line(self):
        self.assertEqual(cdp.check_report(self.REPORT + "WORKERS SPAWNED: 0 this turn (1 total for the run)\n"), [])
        from agents_inc.install import dispatch
        self.assertEqual(dispatch.parse_workers_spawned("WORKERS SPAWNED: 0 this turn (1 total for the run)\n"), 0)

    def test_workers_line_with_markup_a_tag_or_a_note_is_read(self):
        """The lint and dispatch read the line alike. A line that only one of them reads turns a finished run red."""
        from agents_inc.install import dispatch
        for line, count in (("**WORKERS SPAWNED:** 0", 0), ("**WORKERS SPAWNED**: 0", 0), ("- **WORKERS SPAWNED: 2**", 2),
                            ("`WORKERS SPAWNED: 0`", 0), ("WORKERS SPAWNED: **3**.", 3), ("WORKERS SPAWNED: 0 [verified]", 0),
                            ("WORKERS SPAWNED: 2 (haiku, luna) [verified]", 2), ("WORKERS SPAWNED: 0 (none)", 0)):
            with self.subTest(line=line):
                self.assertEqual(cdp.check_report(self.REPORT + line + "\n"), [])
                self.assertEqual(dispatch.parse_workers_spawned(self.REPORT + line + "\n"), count)
        for line in ("**WORKERS SPAWNED:** unknown", "WORKERS SPAWNED: -1", "WORKERS SPAWNED: 1.5", "WORKERS SPAWNED: 0 or 1",
                     "WORKERS SPAWNED: 2 of 4", "WORKERS SPAWNED: (2)", "WORKERS SPAWNED: n"):
            with self.subTest(line=line):
                self.assertIn("workers-spawned", cdp.check_report(self.REPORT + line + "\n"))
                self.assertIsNone(dispatch.parse_workers_spawned(self.REPORT + line + "\n"))

    def test_a_quoted_uncertain_or_split_workers_line_is_not_read(self):
        from agents_inc.install import dispatch
        for line in ("> WORKERS SPAWNED: 0", '"WORKERS SPAWNED: 0"', "'WORKERS SPAWNED: 0'", "The line is `WORKERS SPAWNED: 0`.",
                     "```\nWORKERS SPAWNED: 0\n```", "~~~text\nWORKERS SPAWNED: 0\n~~~", "WORKERS SPAWNED: 0?",
                     "WORKERS SPAWNED: 2+", "WORKERS SPAWNED:\n3", "WORKERS SPAWNED: 0 (a\nb)"):
            with self.subTest(line=line):
                self.assertIn("workers-spawned", cdp.check_report(self.REPORT + line + "\n"))
                self.assertIsNone(dispatch.parse_workers_spawned(self.REPORT + line + "\n"))

    def test_a_quoted_workers_line_does_not_compete_with_the_real_one(self):
        from agents_inc.install import dispatch
        text = self.REPORT + "```\nWORKERS SPAWNED: 9\n```\n> WORKERS SPAWNED: 8\n**WORKERS SPAWNED:** 1\n"
        self.assertEqual(cdp.check_report(text), [])
        self.assertEqual(dispatch.parse_workers_spawned(text), 1)

    def test_a_marked_up_workers_line_with_a_low_count_is_still_red(self):
        import tempfile
        from agents_inc.install import dispatch
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.md"
            out.write_text(self.REPORT + "**WORKERS SPAWNED:** 1 (haiku) [verified]\n", encoding="utf-8")
            self.assertEqual(dispatch._fan_out_check({"broker_workers_spawned": 2}, out), "workers-spawned-underreported")

    def _read_alike(self, text, count):
        from agents_inc.install import dispatch
        self.assertEqual("workers-spawned" not in cdp.check_report(text), count is not None)
        self.assertEqual(dispatch.parse_workers_spawned(text), count)

    def test_a_fence_in_a_list_item_or_left_open_does_not_hide_the_workers_line(self):
        for block in ("- ```\n  output\n  ```", "1. ```\n   output\n   ```", "* ~~~\n  output\n  ~~~", "```\noutput"):
            with self.subTest(block=block):
                self._read_alike(self.REPORT + block + "\nWORKERS SPAWNED: 1\n", 1)
        self._read_alike(self.REPORT + "- ```\n  WORKERS SPAWNED: 1\n  ```\n", None)

    def test_only_a_known_note_may_follow_the_count(self):
        for note in ("haiku", "haiku, luna", "2 haiku, 1 luna", "haiku x2 and sonnet: 1", "gemini-3.8-flash"):
            with self.subTest(note=note):
                self._read_alike(self.REPORT + f"WORKERS SPAWNED: 2 ({note})\n", 2)
        for note in ("but 2 were started", "actually 3", "unknown", "not sure", "corrected", "haiku, maybe more"):
            with self.subTest(note=note):
                self._read_alike(self.REPORT + f"WORKERS SPAWNED: 0 ({note})\n", None)
        self._read_alike(self.REPORT + "WORKERS SPAWNED: 2\nWORKERS SPAWNED: 0 (corrected)\n", None)

    def test_a_report_wrapped_whole_in_one_fence_is_read(self):
        for mark, tag in (("```", ""), ("````", "text"), ("~~~", "markdown")):
            with self.subTest(mark=mark):
                self._read_alike(f"\n{mark}{tag}\n{self.REPORT}WORKERS SPAWNED: 1\n{mark}\n", 1)

    def test_a_long_run_of_marks_is_read_in_little_time(self):
        import time
        from agents_inc.install import dispatch
        lines = ["WORKERS SPAWNED: 0" + "*" * 20000 + "x", "WORKERS SPAWNED: 0 (haiku" + " " * 20000 + "x",
                 "WORKERS SPAWNED: 0 (" + "gemini" * 3000, "*" * 20000 + "WORKERS SPAWNED"]
        started = time.perf_counter()
        for line in lines:
            cdp.WORKERS_LINE_RE.match(line)
            dispatch.WORKERS_SPAWNED_RE.match(line)
        self.assertLess(time.perf_counter() - started, 2.0)

    def test_both_copies_of_the_workers_line_pattern_read_alike(self):
        from agents_inc.install import dispatch
        self.assertEqual(cdp.WORKERS_LINE_RE.pattern, dispatch.WORKERS_SPAWNED_RE.pattern)
        self.assertEqual(cdp._NO_WORKER_NOTES, dispatch._NO_WORKER_NOTES)
        self.assertEqual(cdp._UNSURE_RE.pattern, dispatch._UNSURE_RE.pattern)
        self.assertEqual(cdp.WORKERS_LINE_RE.flags, dispatch.WORKERS_SPAWNED_RE.flags)
        table = ["WORKERS SPAWNED: 0", "- **WORKERS SPAWNED:** 2 (haiku) [verified]", "> WORKERS SPAWNED: 1", "WORKERS SPAWNED: 2+",
                 "WORKERS SPAWNED: 0 (unknown)", "WORKERS SPAWNED: 0 this turn (1 total)", "- ```", "```", "output"]
        for line in table:
            with self.subTest(line=line):
                self.assertEqual(bool(cdp.WORKERS_LINE_RE.match(line)), bool(dispatch.WORKERS_SPAWNED_RE.match(line)))
        for text in ("\n".join(table), "```\nWORKERS SPAWNED: 1\n```", "- ```\nx\n```\ny"):
            with self.subTest(text=text):
                self.assertEqual(list(cdp._unfenced_lines(text)), list(dispatch._unfenced_lines(text)))

    def test_a_very_long_note_is_read_in_little_time(self):
        """In a child process, so that a reader that never returns fails the test instead of stopping the run."""
        import subprocess
        scripts = Path(cdp.__file__).resolve().parent
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import check_dispatch_prompt as c\n"
                "from agents_inc.install import dispatch as d\n"
                "for tail, want in ((' maybe)', None), (' luna)', 2)):\n"
                "    line = 'WORKERS SPAWNED: 2 (' + '1 haiku 1, ' * 3000 + tail\n"
                "    assert d.parse_workers_spawned(line) == want\n"
                "    assert ('workers-spawned' in c.check_report(line)) == (want is None)\n")
        done = subprocess.run([sys.executable, "-c", code, str(scripts)], cwd=Path(__file__).resolve().parent.parent,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])

    def test_a_count_of_zero_allows_no_named_worker(self):
        for note in ("2 haiku", "haiku 2", "actually-3-gemini", "maybe:dots", "haiku", "none, haiku"):
            with self.subTest(note=note):
                self._read_alike(self.REPORT + f"WORKERS SPAWNED: 0 ({note})\n", None)
        self._read_alike(self.REPORT + "WORKERS SPAWNED: 0 (none)\n", 0)
        self._read_alike(self.REPORT + "WORKERS SPAWNED: 2 (none)\n", None)
        for note in ("actually-3-gemini", "maybe:dots"):
            with self.subTest(note=note):
                self._read_alike(self.REPORT + f"WORKERS SPAWNED: 2 ({note})\n", None)

    def test_a_report_mostly_inside_a_fence_is_read(self):
        fenced = f"```\n{self.REPORT}WORKERS SPAWNED: 0\n```\n"
        for text in ("Here is my report:\n\n" + fenced, "Here is my report:\n" + fenced + "Done.\n"):
            with self.subTest(text=text[:20]):
                self._read_alike(text, 0)
        self._read_alike("Here:\n" + fenced.replace("WORKERS SPAWNED: 0\n", "WORKERS SPAWNED: 0\nWORKERS SPAWNED: 1\n"), None)
        self._read_alike("Here:\n" + fenced + fenced, None)
        self._read_alike("WORKERS SPAWNED: unknown\n" + fenced, None)
        self._read_alike("The format is:\n```\nWORKERS SPAWNED: 0\n```\n" + self.REPORT, None)

    def test_real_model_names_are_accepted_in_the_note(self):
        for count, note in ((1, "gpt-6-luna"), (1, "claude-haiku-4-5-20251001"), (1, "Haiku 4.5"), (2, "Explore"),
                            (1, "google/gemma-4-31b-it:free")):
            with self.subTest(note=note):
                self._read_alike(self.REPORT + f"WORKERS SPAWNED: {count} ({note})\n", count)

    def test_an_unsure_turn_count_or_a_second_line_is_not_read(self):
        for line in ("WORKERS SPAWNED: 0 this turn, maybe 3", "WORKERS SPAWNED: 0 this turn (maybe 3)",
                     "WORKERS SPAWNED: 2\nWORKERS SPAWNED: 0"):
            with self.subTest(line=line):
                self._read_alike(self.REPORT + line + "\n", None)

    def test_every_line_that_names_the_count_must_give_the_same_one(self):
        for lines, count in (("Format asked for:\nWORKERS SPAWNED: 0\n\nWORKERS SPAWNED: 2 (two scouts)", 2),
                             ("WORKERS SPAWNED: 0\nCorrection: WORKERS SPAWNED: 3", None),
                             ("WORKERS SPAWNED: 0 this turn\nWORKERS SPAWNED: 3 in total", None),
                             ("- `WORKERS SPAWNED: 0`\nWORKERS SPAWNED: 2 (haiku, luna) - both done", None),
                             ("WORKERS SPAWNED: 1\nWORKERS SPAWNED: 2", None),
                             ("WORKERS SPAWNED: 0\nWORKERS SPAWNED: 0", 0), ("WORKERS SPAWNED: 1\nWORKERS SPAWNED: 1", 1)):
            with self.subTest(lines=lines):
                self._read_alike(self.REPORT + lines + "\n", count)

    def test_a_fenced_count_needs_the_report_in_the_same_block(self):
        log = "".join(f"line {n}\n" for n in range(12))
        for text in (f"Read the old run.\n```\n{log}WORKERS SPAWNED: 0\n```\nDone.\n",
                     f"{self.REPORT}```diff\n{log} WORKERS SPAWNED: 0\n```\n",
                     f"Here:\n```diff\n{self.REPORT}+WORKERS SPAWNED: 0\n```\n",
                     f"{self.REPORT}```\nWORKERS SPAWNED: 0\n```\n"):
            with self.subTest(text=text[-40:]):
                self._read_alike(text, None)
        self._read_alike("p\n" * 30 + f"```\n{self.REPORT}WORKERS SPAWNED: 1\n```\n", 1)

    def test_a_count_of_more_than_four_digits_is_not_read(self):
        for digits in (5, 4301):
            with self.subTest(digits=digits):
                self._read_alike(self.REPORT + "WORKERS SPAWNED: " + "1" * digits + "\n", None)

    def test_a_note_on_a_count_above_zero_is_free_text_without_doubt(self):
        for tail, count in (("2 (haiku scout)", 2), ("1 (agents-inc:luna)", 1), ("1 (claude-opus-5-6[1m])", 1),
                            ("2 this turn (haiku, luna)", 2), ("2 (perhaps haiku)", None), ("2 (about two)", None),
                            ("2 (haiku?)", None), ("2 (none)", None), ("2 ()", None)):
            with self.subTest(tail=tail):
                self._read_alike(self.REPORT + f"WORKERS SPAWNED: {tail}\n", count)

    def test_a_count_of_zero_takes_only_a_none_kind_of_note_and_no_sign(self):
        for tail in ("0 (none)", "0 (no workers)", "0 (none needed)", "0 (no delegation)", "0 this turn (3 total)"):
            with self.subTest(tail=tail):
                self._read_alike(self.REPORT + f"WORKERS SPAWNED: {tail}\n", 0)
        for tail in ("0 (2 haiku)", "0 ?", "0 ？", "0 ±", "0 ≥", "0 <", "0 %", "0 =", "0 +", "0 (", "0 ()"):
            with self.subTest(tail=tail):
                self._read_alike(self.REPORT + f"WORKERS SPAWNED: {tail}\n", None)

    def test_a_long_line_of_exit_claims_is_checked_in_little_time(self):
        import time
        started = time.perf_counter()
        for line in ("[verified] exit " * 4000, "[verified]" * 4000, "[verified] exit" + " " * 20000 + "x"):
            cdp.check_report(line)
        self.assertLess(time.perf_counter() - started, 2.0)
        for line, flagged in (("[verified] the gate exited", True), ("exit 3 seen [VERIFIED]", False),
                              ("rc= unknown [verified]", True), ("[verified] exit code of the gate", True),
                              ("the gate exited, no tag", False), ("exited [verified]", True)):
            with self.subTest(line=line):
                self.assertEqual("verified-exit-without-code" in cdp.check_report(line), flagged)

    def test_the_report_parts_are_the_same_in_both_copies(self):
        from agents_inc.install import dispatch
        self.assertEqual(cdp.REPORT_KEYWORDS, dispatch._REPORT_PARTS)

    def test_both_readers_give_one_answer_for_every_rule(self):
        """One table over all rules of the line. `{R}` is a report with its required parts."""
        line, fence = "WORKERS SPAWNED", "```"
        report = self.REPORT
        table = (
            (f"{report}{line}: 0\n", 0), (f"{report}{line}: 0\n{line}: 0\n", 0), (f"{report}{line}: 0\n{line}: 1\n", 1),
            (f"{report}{line}: 0\nCorrection: {line}: 3\n", None), (f"{report}> {line}: 8\n{line}: 1\n", 1),
            (f"{fence}\n{report}{line}: 1\n{fence}\n", 1), (f"Here:\n{fence}\n{report}{line}: 1\n{fence}\nDone.\n", 1),
            (f"{report}{fence}\n{line}: 0\n{fence}\n", None), (f"Here:\n{fence}diff\n{report}{line}: 0\n{fence}\n", None),
            (f"{report}{line}: 12345\n", None), (f"{report}{line}: 2 (two scouts)\n", 2),
            (f"{report}{line}: 2 (not sure)\n", None), (f"{report}{line}: 2 (none)\n", None),
            (f"{report}{line}: 0 (no workers)\n", 0), (f"{report}{line}: 0 (2 haiku)\n", None),
            (f"{report}{line}: 0 this turn (3 total)\n", 0), (f"{report}{line}: 0 %\n", None),
            (f"{report}{fence}claims\n{line}: 2\n", None), (f"{report}{fence}claims\n{line}: 2\n> {line}: 2\n", None),
            (f"{report}{fence}claims\n{line}: 5\n{fence}\n{line}: 1\n", 1),
            (f"{report}No workers spawned; did it myself.\n{line}: 0\n", 0),
            (f"{report}## Workers spawned\n{line}: 1\n", 1),
            (f"{report}Fixed the `{line}` reader in dispatch.py:1474.\n{line}: 0\n", 0),
            (f"{report}{line} = 3\n{line}: 0\n", None), (f"{report}**Workers spawned** 3\n{line}: 0\n", None),
            # a mention with no number after the words is prose
            (f"{report}[verified] header.md:17 now asks for `{line}: n`.\n{line}: 0\n", 0),
            (f"{report}`workers spawned:\\s*(\\d+)` in dispatch.py:1474\n{line}: 0\n", 0),
            (f"{report}## {line}:\n{line}: 1\n", 1), (f"{report}| {line}: n | contract line |\n{line}: 0\n", 0),
            (f"The format is `{line}: n`.\n{fence}\n{report}{line}: 1\n{fence}\n", 1),
            # only a count of 0 is spoiled by another number above 0 in prose or in a fenced report
            (f"{report}{line}: 1\n{fence}\n{report}{line}: 0\n{fence}\n", 1),
            (f"{report}{line}: 1\nhaiku: done, {line}: 0\n", 1),
            (f"{report}{line}: 1\nThe Senior's own report says {line}: 3.\n", 1),
            (f"{report}{line}: 1\n{fence}\n{report}{line}: 3\n{fence}\n", 1),
            (f"{report}{line}: 0\nhaiku: done, {line}: 0\n{fence}\n{report}{line}: 0\n{fence}\n", 0),
            (f"{report}{line}: 0\n{fence}\n{report}{line}: 2\n{fence}\n", None),
            (f"{report}{line}: 1\n{line}: 0\n", None),
            # the Lead's own count after what Workers reported
            (f"{fence}\n{report}{line}: 0\n{fence}\n{line}: 2\n", 2),
            (f"{report}luna reported {line}: 0.\n{line}: 2\n", 2), (f"{report}- haiku: {line}: 0\n{line}: 2\n", 2),
            (f"{report}- {line}: 0 (haiku report)\n{line}: 2\n", 2), (f"{report}- {line}: 0\n{line}: 2\n", 2),
            # a count line of 0 after it, or two counts above 0, give none
            (f"{report}{line}: 2\n- {line}: 0 (haiku report)\n", None), (f"{report}{line}: 2\n- {line}: 0\n", None),
            (f"{report}{line}: 0\n{line}: 3\n", 3), (f"{report}{line}: 3\n{line}: 2\n", None),
            (f"{report}{line}: 1\n{line}: 0\n{line}: 2\n", None),
            (f"{report}{line}: 2 (was {line}: 3)\n{line}: 2\n", 2),
            (f"{report}The Senior's own report says {line}: 1.\n{line}: 1\n", 1),
            (f"{report}The Senior's own report says {line}: 1.\n{line}: 0\n", None),
            (f"{report}The Senior's own report says {line}: 1.\n", None),
            (f"{report}{line}: 2 (was {line}: 3)\n", None), (f"{report}{line}: {'1' * 4301} seen.\n{line}: 0\n", None),
            # an example outside and a fenced report with another count
            (f"Format:\n{line}: 0\n\n{fence}\n{report}{line}: 2\n{fence}\n", None),
            (f"{line}: 2\n\n{fence}\n{report}{line}: 2\n{fence}\n", 2),
            # a count line without a number outside still keeps the fenced one from counting
            (f"{line}: unknown\n\n{fence}\n{report}{line}: 0\n{fence}\n", None),
            (f"## {line}:\n{fence}\n{report}{line}: 0\n{fence}\n", 0),
            (f"| {line}: n | contract line |\n{fence}\n{report}{line}: 0\n{fence}\n", 0),
            (f"Here:\n{fence}\n{report}No workers spawned here.\n{line}: 1\n{fence}\n", 1),
        )
        for text, count in table:
            with self.subTest(text=text[-60:]):
                self._read_alike(text, count)

    def test_verified_exit_needs_code(self):
        self.assertEqual(cdp.check_report(self.REPORT + "[verified] gate exit code N/A\nWORKERS SPAWNED: 0\n"), [])
        self.assertIn("verified-exit-without-code",
                      cdp.check_report(self.REPORT + "the gate exited cleanly [verified]\nWORKERS SPAWNED: 0\n"))
        self.assertEqual(cdp.check_report(self.REPORT + "[verified] gate rc=0; exited 1 earlier\nWORKERS SPAWNED: 0\n"), [])
        self.assertEqual(cdp.check_report(self.REPORT + "[inferred] exit code not printed\nWORKERS SPAWNED: 0\n"), [])


class TestReportingChain(unittest.TestCase):
    """REPORTING CHAIN lint rule (spec 020 FR-003/FR-004)."""

    def _p(self, chain: str | None) -> str:
        return COMPLIANT_PROMPT + (f"REPORTING CHAIN: {chain}\n" if chain else "")

    @unittest.skipIf(os.name == "nt", 'live dispatch path is not supported on Windows (out of scope for #138)')
    def test_inverted_chain_flagged_and_exits_1(self):
        text = self._p("fable reports to sonnet; sonnet reports to the operator")
        self.assertIn("reporting-chain-inverted", cdp.check(text))
        import subprocess, tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            res = subprocess.run([sys.executable, str(ROOT / "skills/workerbee/scripts/check_dispatch_prompt.py"),
                                  fh.name], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        self.assertIn("reporting-chain-inverted", res.stdout)

    def test_d102_marked_upward_call_passes_unmarked_still_flagged(self):
        marked = self._p("fable reports to sonnet (upward call); sonnet reports to the operator")
        self.assertNotIn("reporting-chain-inverted", cdp.check(marked))
        self.assertNotIn("reporting-chain-inverted", cdp.check(self._p("sol reports to terra (Upward Call)")))
        mixed = self._p("sol reports to terra (upward call); opus reports to haiku")
        self.assertIn("reporting-chain-inverted", cdp.check(mixed))

    def test_d102_marker_covers_only_its_own_link(self):
        # One marker inside a clause must not excuse a second, unmarked inversion in the same clause.
        same_clause = self._p("sol reports to terra (upward call), who reports to luna")
        self.assertIn("reporting-chain-inverted", cdp.check(same_clause))
        trailing = self._p("opus reports to haiku, who reports to the operator (upward call)")
        self.assertIn("reporting-chain-inverted", cdp.check(trailing))
        inexact = self._p("sol reports to terra (upward call, D102)")
        self.assertIn("reporting-chain-inverted", cdp.check(inexact))
        chained = self._p("sol reports to terra (upward call), who reports to the operator")
        self.assertNotIn("reporting-chain-inverted", cdp.check(chained))

    def test_issue45_literal_flagged(self):
        text = "MODEL: opus\n" + self._p("you report to Sonnet supervisor, who reports to operator domattioli.")
        self.assertIn("reporting-chain-inverted", cdp.check(text))

    def test_you_unresolved_skips(self):
        self.assertEqual(cdp.check(self._p("you report to Sonnet supervisor, who reports to operator domattioli.")), [])

    def test_who_continuation_flagged(self):
        text = "MODEL: haiku\n" + self._p("you report to opus, who reports to sonnet")
        self.assertIn("reporting-chain-inverted", cdp.check(text))

    def test_role_alias_resolves_you(self):
        text = "ROLE: fable builder\n" + self._p("you report to sonnet supervisor")
        self.assertIn("reporting-chain-inverted", cdp.check(text))

    def test_upward_you_chain_passes(self):
        text = "MODEL: haiku\n" + self._p("you report to sonnet supervisor, who reports to operator")
        self.assertEqual(cdp.check(text), [])

    def test_rendered_fixed_form_passes(self):
        text = self._p("haiku reports to sonnet; sonnet reports to fable; fable reports to the operator")
        self.assertEqual(cdp.check(text), [])

    def test_no_chain_line_passes(self):
        self.assertEqual(cdp.check(self._p(None)), [])

    def test_same_party_clause_passes(self):
        self.assertEqual(cdp.check(self._p("haiku reports to opus; opus reports to opus; opus reports to the operator")), [])

    def test_unknown_names_pass(self):
        self.assertEqual(cdp.check(self._p("zork reports to blarg; blarg reports to the operator")), [])

    def test_role_words_rank(self):
        self.assertIn("reporting-chain-inverted", cdp.check(self._p("supervisor reports to workhorse")))
        self.assertEqual(cdp.check(self._p("CoS reports to executive; executive reports to the operator")), [])

    def test_alias_vendor_agrees_with_dispatch(self):
        from agents_inc.install import dispatch
        import dispatch_rungs
        claude = {a for a, v in dispatch_rungs.ALIAS_VENDOR.items() if v == "claude"}
        codex = {a for a, v in dispatch_rungs.ALIAS_VENDOR.items() if v == "codex"}
        self.assertEqual(claude, set(dispatch.CLAUDE_MODELS))
        self.assertEqual(codex, set(dispatch.CODEX_SLUGS))
        self.assertEqual(set(dispatch_rungs.ALIAS_VENDOR), set(dispatch_rungs.MODEL_RUNG))
