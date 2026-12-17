"""Spec 053 FR-012, FR-013, SC-003 (P4 T025): size budget for the governed contract text.

The governed contract text is the header body (from the CAVEMAN line, as the
renderer keeps it) plus the slot labels (the first text block of slots.md with
the {{SLOT}} marks removed). Baseline measured before the trim: header body
3,935, slot labels 664, total 4,599. Budget: 30% cut, 3,219.

Supervisor-owned acceptance test. Reads repository files only; writes nothing.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WB = ROOT / "skills" / "workerbee"
sys.path.insert(0, str(WB / "scripts"))

import render_dispatch  # noqa: E402

HEADER = WB / "header.md"
SLOTS = WB / "slots.md"

# Measured on the unchanged files (spec 053 FR-013): header body 3,935 + slot labels 664.
BASELINE = 4599
BUDGET = 3219

MARK_RE = re.compile(r"\{\{[A-Z_]+\}\}")


def measure():
    """Return (total, header_body_len, slot_labels_len) for the rendered governed contract text."""
    header_body = render_dispatch.header_body(HEADER.read_text(encoding="utf-8"))
    template = render_dispatch.extract_template(SLOTS)
    labels = MARK_RE.sub("", template)
    return len(header_body) + len(labels), len(header_body), len(labels)


class PromptBudgetTest(unittest.TestCase):
    def test_governed_contract_within_budget(self):
        total, header_len, labels_len = measure()
        self.assertLessEqual(
            total,
            BUDGET,
            f"governed contract text is {total} chars, budget {BUDGET} "
            f"(header body {header_len} chars, slot labels {labels_len} chars; "
            f"baseline {BASELINE})",
        )



if __name__ == "__main__":
    unittest.main()
