"""Tasks T2 (cache cells) and T9 (wrapper row filter) for scripts/statusline.d/session_cache.py.
Run: python3 -m unittest tests/test_freehand_cache.py"""
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest

import importlib.util
_spec = importlib.util.spec_from_file_location('fh', str(Path(__file__).resolve().parents[1]/'statusline.d'/'session_cache.py'))
_mod = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(_mod)
_mod.MEMO_DIR = Path(tempfile.mkdtemp())  # keep memo files out of the real cache dir
FH = vars(_mod)


def a(mid, inp, rd, wr, w1h=0, typ='assistant'):
    u = {'input_tokens': inp, 'cache_read_input_tokens': rd, 'cache_creation_input_tokens': wr,
         'cache_creation': {'ephemeral_5m_input_tokens': wr - w1h, 'ephemeral_1h_input_tokens': w1h}, 'output_tokens': 1}
    return json.dumps({'type': typ, 'message': {'id': mid, 'usage': u}})


class FreehandCache(unittest.TestCase):
    def metrics(self, lines):
        d = tempfile.mkdtemp()
        t = Path(d)/'t.jsonl'; t.write_text('\n'.join(lines) + '\n')
        return FH['cache_metrics'](str(t), 'sid-' + os.path.basename(d))

    def test_new_keys(self):
        m = self.metrics([a('m1', 100, 0, 900), a('m2', 100, 900, 0)])
        self.assertEqual(set(m), {'now', 'hit', 'save', 'writ'})
        self.assertAlmostEqual(m['now'], 90.0)             # latest call 900/(100+900)
        self.assertAlmostEqual(m['hit'], 45.0)             # 900/2000
        self.assertEqual(m['writ'], 900)
        # SAVE = 1 - (200 + 0.1*900 + 1.25*900)/2000 = 1 - 1415/2000 = 29.25%
        self.assertAlmostEqual(m['save'], 29.25)

    def test_1h_write_weight_2(self):
        m = self.metrics([a('m1', 0, 0, 1000, w1h=1000), a('m2', 0, 1000, 0)])
        # 1 - (0.1*1000 + 2*1000)/2000 = -5%  (negative allowed: writes cost more than they saved so far)
        self.assertAlmostEqual(m['save'], -5.0)

    def test_non_assistant_rows_ignored(self):  # T9
        m = self.metrics([a('m1', 100, 900, 0), a('u1', 5000, 0, 0, typ='user')])
        self.assertAlmostEqual(m['hit'], 90.0)

    def test_last_line_per_id_wins(self):  # T9: same rule as collector
        m = self.metrics([a('m1', 100, 0, 0), a('m1', 100, 900, 0)])
        self.assertAlmostEqual(m['hit'], 90.0)


class MissColour(unittest.TestCase):
    """T2 colour rule; helper miss_permille(pct_hit) in session_cache.py."""
    def test_ramp(self):
        f = FH.get('miss_permille')
        self.assertIsNotNone(f, 'miss_permille helper missing')
        self.assertEqual(f(95.0), 500)     # miss 5%
        self.assertEqual(f(90.0), 750)     # miss 10%
        self.assertEqual(f(80.0), 1000)    # miss 20% -> clamp
        self.assertEqual(f(99.0), 0)       # miss 1% -> 500+250*log2(0.2) = -80 -> clamp 0
        self.assertEqual(f(100.0), 0)


if __name__ == '__main__':
    unittest.main()
