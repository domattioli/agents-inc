"""Spec 053 US1 scenario 5: the pipeline receipt names the reviewing model only when a review completed."""
from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agents_inc import pipeline
from agents_inc.adapters.base import WorkerResult
from agents_inc.pipeline import brief

FIX = Path(__file__).resolve().parent.parent / "fixtures"
CODEX = str(Path(tempfile.gettempdir()) / "codex-stand-in")  # never run: the runner is a fake


def fake_runner_factory(payload):
    return lambda cmd, stdin_text, timeout=300: WorkerResult("returned", json.dumps(payload), "", 0)


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(tempfile.mkdtemp())
        exp = json.loads((FIX / "sample-b" / "expected.json").read_text(encoding="utf-8"))
        self.payload = {"claims": [dict(text="t", **c) for c in exp["required_claims"]], "draft": "Brief. (p2)"}

    def run_brief(self, **kw):
        return brief(FIX / "sample-b" / "matter.md", "sample-b", "lawyer", self.ws, available={"claude", "codex"},
                     runner=fake_runner_factory(self.payload), codex_executable=CODEX, **kw)

    def review(self, status):
        return SimpleNamespace(status=status, verdicts=[], omissions=[], raw="")

    def test_completed_review_names_the_model(self):
        with mock.patch("agents_inc.reviewer.review", return_value=self.review("ok")):
            r = self.run_brief(review_enabled=True)
        self.assertIsNotNone(r.receipt["reviewer"]["model"])
        self.assertEqual(r.receipt["accepted"], "not-recorded")

    def test_blocked_review_has_null_model(self):
        with mock.patch("agents_inc.reviewer.review", return_value=self.review("blocked")):
            r = self.run_brief(review_enabled=True)
        self.assertIsNone(r.receipt["reviewer"]["model"])

    def test_unreviewed_corrected_draft_does_not_keep_the_old_review(self):
        replies = iter([WorkerResult("returned", json.dumps(self.payload), "", 0), WorkerResult("returned", "not json", "", 0)])
        issues = SimpleNamespace(status="issues", verdicts=[{"claim": "t", "ok": False}], omissions=[], raw="")
        with mock.patch("agents_inc.reviewer.review", return_value=issues):
            r = brief(FIX / "sample-b" / "matter.md", "sample-b", "lawyer", self.ws, available={"claude", "codex"},
                      runner=lambda cmd, stdin_text, timeout=300: next(replies), codex_executable=CODEX,
                      review_enabled=True, max_corrections=1)
        self.assertEqual(r.receipt["corrections"], 1)
        self.assertEqual(r.receipt["reviewer"], {"model": None})

    def test_disabled_review_has_null_model(self):
        r = self.run_brief(review_enabled=False)
        self.assertEqual(r.receipt["content_review"], "disabled")
        self.assertIsNone(r.receipt["reviewer"]["model"])
        self.assertEqual(r.receipt["accepted"], "not-recorded")


if __name__ == "__main__":
    unittest.main()
