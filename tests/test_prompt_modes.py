import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'skills/workerbee/scripts/render_dispatch.py'
FIXTURE = ROOT / 'skills/workerbee/tests/fixtures/example_slots.json'
LINT = ROOT / 'skills/workerbee/scripts/check_dispatch_prompt.py'


class PromptModeTests(unittest.TestCase):
    def render(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), '--slots', str(FIXTURE), *args], capture_output=True, text=True, encoding="utf-8")

    def test_default_remains_extensive(self):
        a, b = self.render(), self.render('--prompt-mode', 'extensive')
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(a.stdout, b.stdout)
        self.assertIn('SCOPE BOILERPLATE:', a.stdout)

    def test_reference_keeps_task_and_requires_read(self):
        full, ref = self.render(), self.render('--prompt-mode', 'reference')
        self.assertEqual(ref.returncode, 0, ref.stderr)
        for line in full.stdout.splitlines():
            if line.startswith(('ROLE:', 'TASK:', 'STOP ON BLOCK:', 'CLAIMS BLOCK:', 'FAILURE GATE:')):
                self.assertIn(line, ref.stdout)
        self.assertIn('Read the full CONTRACT file before work', ref.stdout)
        self.assertLess(len(ref.stdout), len(full.stdout))

    def test_invalid_mode_refused(self):
        self.assertEqual(self.render('--prompt-mode', 'unsafe').returncode, 2)

    def test_reference_rejected_for_bare_api(self):
        ref = self.render('--prompt-mode', 'reference')
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'prompt.md'
            p.write_text(ref.stdout, encoding="utf-8")
            result = subprocess.run([sys.executable, str(LINT), str(p), '--transport', 'bare'], capture_output=True, text=True, encoding="utf-8")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('contract-reference-on-bare-transport', result.stdout + result.stderr)

    def test_compact_preserves_labels_and_protected_clauses(self):
        import re
        original = (ROOT / 'skills/workerbee/header.md').read_text(encoding="utf-8")
        compact = (ROOT / 'skills/workerbee/header-compact.md').read_text(encoding="utf-8")
        labels = lambda text: re.findall(r'^([A-Z][A-Z -]+):', text, re.M)
        self.assertEqual(labels(original), labels(compact))
        for label in ('REPORT SHAPE:', 'FAN-OUT CAP:'):
            self.assertIn(next(line for line in original.splitlines() if line.startswith(label)), compact)
        for token in ('~/.claude/**', '~/.codex/**', '~/.local/**', '~/.codex-bridge/**', 'credentials', '.env', 'key files', 'SUB-DELEGATE MODEL ALLOWLIST'):
            self.assertIn(token, compact)
        full, small = self.render(), self.render('--prompt-mode', 'compact')
        self.assertEqual(small.returncode, 0, small.stderr)
        self.assertLess(len(small.stdout), len(full.stdout))
        self.assertNotIn('CONTRACT: /', small.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / 'prompt.md'
            p.write_text(small.stdout, encoding="utf-8")
            lint = subprocess.run([sys.executable, str(LINT), str(p)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(lint.returncode, 0, lint.stdout + lint.stderr)
