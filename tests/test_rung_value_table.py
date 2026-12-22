"""D111: the numeric values in the DELEGATION-MODEL rung table match the code that enforces them."""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "workerbee" / "scripts"))
sys.path.insert(0, str(ROOT))
import dispatch_rungs  # noqa: E402
from agents_inc import role_defaults  # noqa: E402
from agents_inc.install import dispatch  # noqa: E402

DOC = (ROOT / "docs" / "governance" / "DELEGATION-MODEL.md").read_text(encoding="utf-8")
TOKENS = ("executive", "orchestrator", "workhorse", "grunt")  # Principal, Senior, Associate, Junior
MODELS = dict(zip(TOKENS, ("fable", "opus", "sonnet", "haiku")))


def row(label):
    m = re.search(r"^\| %s[^|]*\|(.*)\|[^|]*\|$" % re.escape(label), DOC, re.M)
    assert m, label
    return [c.strip() for c in m.group(1).split("|")]


class TestRungValueTable(unittest.TestCase):
    def test_fan_out_matches_code(self):
        cells = row("Fan-out width / total / depth")
        for token, cell in zip(TOKENS, cells):
            self.assertEqual(tuple(map(int, cell.split("/"))), dispatch_rungs.FAN_OUT_BY_RUNG[token], token)

    def test_resume_cap_matches_code(self):
        for token, cell in zip(TOKENS, row("Resume cap per Worker")):
            self.assertEqual(int(cell), dispatch.resume_cap(MODELS[token]), token)

    def test_depth_and_write_defaults_match_code(self):
        self.assertEqual(set(row("Depth below CoS")), {"3"})
        self.assertEqual(role_defaults.DEFAULTS["write_rung"], "workhorse")
        self.assertEqual(row("Rung that writes (`write_rung`)")[2], "default")


if __name__ == "__main__":
    unittest.main()
