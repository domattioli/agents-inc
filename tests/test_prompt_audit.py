import unittest
from agents_inc.install.prompt_audit import audit


class PromptAuditTests(unittest.TestCase):
    def test_sections_preserve_total(self):
        text = 'ROLE: reviewer\nTASK: inspect\ncontinuation\n'
        d = audit(text)
        self.assertEqual(sum(s['characters'] for s in d['sections']), len(text))
        self.assertEqual([s['name'] for s in d['sections']], ['ROLE', 'TASK'])

    def test_repetition_without_disclosure(self):
        secret = 'private task content ' * 5
        d = audit(secret + '\n' + secret + '\n')
        self.assertEqual(d['repeated_long_lines'], 1)
        self.assertNotIn(secret, str(d))
        self.assertIsNone(d['tokens'])

    def test_empty(self):
        self.assertEqual(audit('')['sections'], [])
