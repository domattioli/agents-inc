"""D101 item 5: an entry that amends Dx leaves an "Amended by Dnn (...)" back-note on Dx; entry numbers stay unique and ascending.

Full ids are used throughout (D49 and D49.1 are different entries), duplicate `## Dnn` headings fail, and amendments
declared in an entry body ("Amends Dx:" at line start) are checked as well as those in the header.
"""
import re
import unittest
from pathlib import Path

TEXT = (Path(__file__).resolve().parent.parent / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
VERBS = r"(?:amends|extends|narrows|refines|qualifies|supersedes)"
NOTE = r"(?:Amended|Superseded|Narrowed|Extended|Qualified|Refined)[^\n]*"
ID = r"D\d+(?:\.\d+)?"
PENDING = set()


def heads():
    return list(re.finditer(r"^## (%s)\b[^\n]*\n" % ID, TEXT, re.M))


def sections():
    out = {}
    hs = heads()
    for i, m in enumerate(hs):
        end = hs[i + 1].start() if i + 1 < len(hs) else len(TEXT)
        out.setdefault(m.group(1), (m.group(0), TEXT[m.start():end]))
    return out


def bullet(ident):
    m = re.search(r"^- %s:[^\n]*\n(?:  [^\n]*\n)*" % re.escape(ident), TEXT, re.M)
    return m.group(0) if m else None


def cites(seg, ident):
    """True when a back-note line in seg names exactly `ident` (D49 does not match D49.1, D9 does not match D91)."""
    return re.search(NOTE + r"(?<![\w.])%s(?![\w]|\.\d)" % re.escape(ident), seg) is not None


def declared(secs):
    """Yield (source id, target text) for header amendments and for body lines that start with `Amends Dx`."""
    for ident, (head, body) in secs.items():
        for v in re.finditer(VERBS + r"\b([^;)]*)", head):
            yield ident, v.group(1)
        for v in re.finditer(r"^Amends (%s)\b" % ID, body, re.M):
            yield ident, v.group(1)


class BackNoteTest(unittest.TestCase):
    def test_every_declared_amendment_has_a_back_note(self):
        secs = sections()
        missing = []
        for ident, text in declared(secs):
            for target in re.findall(r"(?<![\w.])%s(?![\w]|\.\d)" % ID, re.split(r"\b(?:keeps|leaves)\b", text)[0]):
                base = target if target in secs else target.split(".")[0]
                if base == ident.split(".")[0] or (ident, base) in PENDING:
                    continue
                seg = secs[base][1] if base in secs else bullet(base)
                self.assertIsNotNone(seg, f"{ident} amends {target}: no entry for {base}")
                if not cites(seg, ident):
                    missing.append(f"{ident} -> {base}")
        self.assertEqual(sorted(set(missing)), [])

    def test_source_ids_are_exact(self):
        self.assertTrue(cites("Amended by D49.1 (x)", "D49.1"))
        self.assertFalse(cites("Amended by D49.1 (x)", "D49"))
        self.assertFalse(cites("Amended by D910 (x)", "D91"))
        self.assertTrue(cites("Superseded by D91 (x)", "D91"))

    def test_entry_numbers_are_unique_and_ascending(self):
        ids = [m.group(1) for m in heads()]
        self.assertEqual(len(ids), len(set(ids)), "duplicate entry heading")
        nums = [int(m.group(1)) for m in re.finditer(r"^## D(\d+) —", TEXT, re.M)]
        self.assertEqual(nums, sorted(nums), "D numbers out of order")

    def test_dotted_entry_follows_its_parent(self):
        ids = [m.group(1) for m in heads()]
        for ident in ids:
            if "." in ident:
                parent = ident.split(".")[0]
                self.assertIn(parent, ids, f"{ident} has no parent entry")
                self.assertLess(ids.index(parent), ids.index(ident))
                nxt = ids[ids.index(ident) + 1: ids.index(ident) + 2]
                self.assertTrue(not nxt or int(re.match(r"D(\d+)", nxt[0]).group(1)) > int(parent[1:]),
                                f"{ident} sits away from {parent}")


if __name__ == "__main__":
    unittest.main()
