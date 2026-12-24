"""D101 item 5: an entry that amends Dx leaves an "Amended by Dnn (...)" back-note on Dx; entry numbers stay unique and ascending.

Every check is a function of the DECISIONS text, so tests can mutate the text in memory. Full ids are used throughout
(D49 and D49.1 are different entries). Order is checked on int tuples: D49.1 is (49, 1). An amendment that a header or
a body line (`Amends Dx`, `Supersedes Dx[.n]`) declares needs a back-note line: `Amended by Dnn` or `Superseded by Dnn`
at the start of a line inside the target entry (for Dx.n, inside the parent entry Dx). A mention inside a paragraph does
not count (#253). The bullet entries D16 to D19 have no heading; their back-note lines carry the indent of the bullet.
"""
import re
import unittest
from pathlib import Path

REAL = (Path(__file__).resolve().parent.parent / "docs" / "DECISIONS.md").read_text(encoding="utf-8")
VERBS = r"(?:amends|extends|narrows|refines|qualifies|supersedes)"
ID = r"D\d+(?:\.\d+)?"
PENDING = set()


def heads(text):
    return list(re.finditer(r"^## (%s)\b[^\n]*\n" % ID, text, re.M))


def key(ident):
    return tuple(int(p) for p in ident[1:].split("."))


def sections(text):
    out = {}
    hs = heads(text)
    for i, m in enumerate(hs):
        end = hs[i + 1].start() if i + 1 < len(hs) else len(text)
        out.setdefault(m.group(1), (m.group(0), text[m.start():end]))
    return out


def bullet(text, ident):
    m = re.search(r"^- %s:[^\n]*\n(?:  [^\n]*\n)*" % re.escape(ident), text, re.M)
    return m.group(0) if m else None


def cites(seg, ident):
    """True when a line of seg starts with a back-note that names exactly `ident` (D49 does not match D49.1, D9 does not
    match D91). Only a bullet entry may indent its back-note, by the two spaces of its continuation lines."""
    indent = "  " if seg.startswith("- ") else ""
    pat = rf"^{indent}(?:Amended|Superseded) by {re.escape(ident)}(?!\w|\.\d)"
    return re.search(pat, seg, re.MULTILINE) is not None


def declared(secs):
    """Yield (source id, target text) for header amendments and for body lines that start with `Amends Dx`."""
    for ident, (head, body) in secs.items():
        for v in re.finditer(VERBS + r"\b([^;)]*)", head):
            yield ident, v.group(1)
        for v in re.finditer(r"^Amends (%s)\b" % ID, body, re.M):
            yield ident, v.group(1)


def header_errors(text):
    secs = sections(text)
    errs = []
    for ident, t in declared(secs):
        for target in re.findall(r"(?<![\w.])%s(?![\w]|\.\d)" % ID, re.split(r"\b(?:keeps|leaves)\b", t)[0]):
            base = target if target in secs else target.split(".")[0]
            if base == ident.split(".")[0] or (ident, base) in PENDING:
                continue
            seg = secs[base][1] if base in secs else bullet(text, base)
            if seg is None:
                errs.append(f"{ident} amends {target}: no entry for {base}")
            elif not cites(seg, ident):
                errs.append(f"{ident} -> {base}")
    return sorted(set(errs))


def order_errors(text):
    ids = [m.group(1) for m in heads(text)]
    errs = []
    seen = set()
    for i in ids:
        if key(i) in seen:
            errs.append(f"duplicate heading {i}")
        seen.add(key(i))
    for a, b in zip(ids, ids[1:]):
        if key(b) <= key(a) and key(a) != key(b):
            errs.append(f"{b} follows {a}: not ascending")
    return errs


def has_backnote(text, source, target):
    """True when a line starting `Amended by <source>` or `Superseded by <source>` sits in target's entry
    (target Dx.n always resolves to the parent entry Dx)."""
    base = target.split(".")[0]
    secs = sections(text)
    if base not in secs:
        return False
    return cites(secs[base][1], source)


def body_declarations(text):
    for ident, (_, body) in sections(text).items():
        for m in re.finditer(r"^(?:Amends|Supersedes) (%s)\b" % ID, body, re.M):
            yield ident, m.group(1)


def backnote_errors(text):
    errs = []
    for source, target in body_declarations(text):
        if not has_backnote(text, source, target):
            errs.append(f"{source} declares {target}: no back-note under {target.split('.')[0]}")
    return errs


REQUIRED_PAIRS = [("D91", "D63"), ("D89", "D78")]


def pair_errors(text):
    return [f"{s} -> {t}: back-note missing" for s, t in REQUIRED_PAIRS if not has_backnote(text, s, t)]


def move_entry(text, ident, after):
    """Return text with the whole `ident` entry moved to just after the `after` entry."""
    hs = heads(text)
    ids = [m.group(1) for m in hs]
    i, a = ids.index(ident), ids.index(after)
    start = hs[i].start()
    end = hs[i + 1].start() if i + 1 < len(hs) else len(text)
    entry = text[start:end]
    rest = text[:start] + text[end:]
    hs2 = heads(rest)
    ids2 = [m.group(1) for m in hs2]
    j = ids2.index(after)
    pos = hs2[j + 1].start() if j + 1 < len(hs2) else len(rest)
    return rest[:pos] + entry + rest[pos:]


def drop_backnote(text, source, target):
    """Delete the back-note line(s) naming `source` inside `target`'s entry."""
    secs = sections(text)
    seg = secs[target][1]
    new = re.sub(r"^(?:Amended|Superseded) by %s(?![\w]|\.\d)[^\n]*\n" % re.escape(source), "", seg, flags=re.M)
    assert new != seg, f"no back-note {source} under {target}"
    return text.replace(seg, new, 1)


class BackNoteTest(unittest.TestCase):
    def test_every_declared_amendment_has_a_back_note(self):
        self.assertEqual(header_errors(REAL), [])

    def test_body_declarations_have_back_notes(self):
        self.assertEqual(backnote_errors(REAL), [])

    def test_source_ids_are_exact(self):
        self.assertTrue(cites("Amended by D49.1 (x)", "D49.1"))
        self.assertFalse(cites("Amended by D49.1 (x)", "D49"))
        self.assertFalse(cites("Amended by D910 (x)", "D91"))
        self.assertTrue(cites("Superseded by D91 (x)", "D91"))

    def test_a_mention_inside_a_line_is_not_a_back_note(self):
        self.assertFalse(cites("Origin: operator. Amended by D71 (2026-11-06): the check now probes.\n", "D71"))
        self.assertFalse(cites("Amended by D67 (a gate that writes is red, since retired by D84).\n", "D84"))
        self.assertFalse(cites("Superseded in part by D110 (x)\n", "D110"))
        self.assertFalse(cites("  Amended by D71 (x)\n", "D71"))
        self.assertTrue(cites("- D16: text\n  Amended by D75 (x)\n", "D75"))
        self.assertFalse(cites("- D16: text. Amended by D75 (x)\n", "D75"))

    def test_header_check_needs_the_back_note_line_itself(self):
        """D65 also says "Amended by D71" inside a paragraph; without its own line the header check must fail (#253)."""
        inline = drop_backnote(REAL, "D71", "D65")
        self.assertIn("Amended by D71", sections(inline)["D65"][1])
        self.assertEqual(header_errors(inline), ["D71 -> D65"])

    def test_entry_numbers_are_unique_and_ascending(self):
        self.assertEqual(order_errors(REAL), [])

    def test_moved_dotted_entry_fails_order(self):
        moved = move_entry(REAL, "D49.1", "D54")
        self.assertNotEqual(moved, REAL)
        self.assertEqual(len(moved), len(REAL))
        self.assertTrue(order_errors(moved), "moving D49.1 after D54 must fail the order check")

    def test_duplicate_heading_fails_order(self):
        dup = REAL.replace("## D50 —", "## D49 —", 1)
        self.assertTrue(order_errors(dup))

    def test_release_pairs_back_notes_are_required(self):
        self.assertEqual(pair_errors(REAL), [])
        no91 = drop_backnote(REAL, "D91", "D63")
        self.assertTrue(pair_errors(no91), "missing D91 back-note under D63 must fail")
        self.assertTrue(backnote_errors(no91), "body declaration D91 -> D63 must fail")
        no89 = drop_backnote(REAL, "D89", "D78")
        self.assertTrue(pair_errors(no89), "missing D89 back-note under D78 must fail")


if __name__ == "__main__":
    unittest.main()
