"""D101 item 5: an entry that amends Dx leaves an "Amended by Dnn (...)" back-note on Dx; entry numbers stay unique and ascending."""
import re
import unittest
from pathlib import Path

TEXT = (Path(__file__).resolve().parent.parent / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
VERBS = r"(?:amends|extends|narrows|refines|qualifies|supersedes)"
NOTE = r"(?:Amended|Superseded|Narrowed|Extended|Qualified|Refined)[^\n]*"
# D91 amends D54 and D46 for the Board only; the back-notes wait on the operator's ruling on how the Board delivers a Memo.
PENDING = {("D91", "D54"), ("D91", "D46")}


def sections():
    out = {}
    heads = list(re.finditer(r"^## (D\d+(?:\.\d+)?)\b[^\n]*\n", TEXT, re.M))
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(TEXT)
        out[m.group(1)] = (m.group(0), TEXT[m.start():end])
    return out


def bullet(ident):
    m = re.search(r"^- %s:[^\n]*\n(?:  [^\n]*\n)*" % re.escape(ident), TEXT, re.M)
    return m.group(0) if m else None


class BackNoteTest(unittest.TestCase):
    def test_every_declared_amendment_has_a_back_note(self):
        secs = sections()
        missing = []
        for ident, (head, _) in secs.items():
            for v in re.finditer(VERBS + r"\b([^;)]*)", head):
                for target in re.findall(r"\bD\d+(?:\.\d+)?", re.split(r"\b(?:keeps|leaves)\b", v.group(1))[0]):
                    base = target if target in secs else target.split(".")[0]
                    if base == ident.split(".")[0] or (ident, base) in PENDING:
                        continue
                    seg = secs[base][1] if base in secs else bullet(base)
                    self.assertIsNotNone(seg, f"{ident} amends {target}: no entry for {base}")
                    if not re.search(NOTE + r"\b%s\b" % re.escape(ident), seg):
                        missing.append(f"{ident} -> {base}")
        self.assertEqual(sorted(set(missing)), [])

    def test_entry_numbers_are_unique_and_ascending(self):
        ids = [int(m.group(1)) for m in re.finditer(r"^## D(\d+) —", TEXT, re.M)]
        self.assertEqual(len(ids), len(set(ids)), "duplicate D number")
        self.assertEqual(ids, sorted(ids), "D numbers out of order")


if __name__ == "__main__":
    unittest.main()
