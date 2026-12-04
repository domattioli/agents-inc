import tempfile, unittest
from pathlib import Path
from agents_inc.hosts.gen_stubs import generate

CANON = Path(__file__).resolve().parent.parent / "skills" / "doc-analysis" / "SKILL.md"

class StubTest(unittest.TestCase):
    def test_both_hosts_get_identical_body(self):
        root = Path(tempfile.mkdtemp())
        out = generate(CANON, root)
        self.assertEqual({p.relative_to(root).as_posix() for p in out},
                         {".claude/skills/doc-analysis/SKILL.md", ".agents/skills/doc-analysis/SKILL.md"})
        bodies = [p.read_text(encoding="utf-8").split("---", 2)[2] for p in out]
        self.assertEqual(bodies[0], bodies[1])

    def test_canonical_under_180_tokens_approx(self):
        words = len(CANON.read_text(encoding="utf-8").split())
        self.assertLessEqual(words, 140, "entry skill must stay ≤180 tokens (~140 words)")
