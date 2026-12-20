import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

module = runpy.run_path(str(Path(__file__).parents[1]/'statusline.d/antigravity_panel.py'))

class PanelTests(unittest.TestCase):
    def test_observation_and_independent_expiry(self):
        payload={'status':'SUCCESS','command':{'data':{'groups':[{'name':'Gemini Models','buckets':[{'window':'5h','remaining_fraction':.75,'reset_time':'1970-01-01T00:03:20Z'},{'window':'weekly','remaining_fraction':.5,'reset_time':'1970-01-01T00:08:20Z'}]}]}}}
        quota=module['parse_quota'](payload,100)
        self.assertEqual(quota['five_hour']['used_percentage'],25)
        self.assertEqual(quota['five_hour']['observed_at'],100)
        projected=module['project']({},quota,201)
        self.assertEqual(set(projected['gemini_quota']),{'seven_day'})
        self.assertEqual(projected['gemini_quota']['seven_day']['observed_at'],100)
    def test_hydrogen_unknown_argon_unavailable_no_fake_usage(self):
        cache=module['project']({}, {},100)
        rows=cache['free_top4_d7']
        self.assertEqual(len(rows),4)
        self.assertEqual(rows[2]['model'],'gemini-4-hydrogen-medium')
        self.assertEqual(rows[3]['model'],'argon-unavailable')
        self.assertTrue(all(r['all']['tokens'] is None for r in rows))
        self.assertEqual(cache['provider_windows']['free'],{})

PANEL = Path(__file__).parents[1]/'statusline.d/antigravity_panel.py'


class PanelFixes(unittest.TestCase):
    # T3: a numeric reset that has passed since observation drops the window (percent is stale).
    def test_passed_numeric_reset_drops_window(self):
        q = {'five_hour': {'used_percentage': 40, 'resets_at': 150, 'observed_at': 100},
             'seven_day': {'used_percentage': 10, 'resets_at': 900, 'observed_at': 100}}
        got = module['project']({}, q, 200)['gemini_quota']
        self.assertNotIn('five_hour', got)
        self.assertEqual(got['seven_day']['used_percentage'], 10)

    # T3: null reset at observation keeps the percent.
    def test_null_reset_at_observation_keeps_percent(self):
        q = {'five_hour': {'used_percentage': 40, 'resets_at': None, 'observed_at': 100}}
        got = module['project']({}, q, 200)['gemini_quota']
        self.assertEqual(got['five_hour']['used_percentage'], 40)
        self.assertIsNone(got['five_hour']['resets_at'])

    # T4: replacement for test_keeps_actual_model_usage (merge_variants now fills every window).
    def test_keeps_actual_model_usage(self):
        row = {'model': 'gemini-4-neon-low', 'all': {'tokens': 123}}
        out = module['project']({'free_top4_d7': [row]}, {}, 100)['free_top4_d7'][0]
        self.assertEqual(out['model'], 'gemini-4-neon-low')
        self.assertEqual(out['all']['tokens'], 123)

    # T4/T5 panel side: variants of one family are summed.
    def test_variants_summed(self):
        rows = [{'model': 'gemini-4-neon-low', 'd7': {'tokens': 5}}, {'model': 'gemini-4-neon-high', 'd7': {'tokens': 7}}]
        out = module['project']({'free_top4_d7': rows, 'gemini_windows': {}}, {}, 100)['free_top4_d7'][0]
        self.assertEqual(out['d7']['tokens'], 12)

    # T10d: cold or corrupt usage cache on stdin must still emit gemini_quota.
    def test_corrupt_stdin_still_emits_quota(self):
        with tempfile.TemporaryDirectory() as home:
            p = Path(home)/'.claude'; p.mkdir()
            import time
            (p/'statusline-antigravity-quota.json').write_text(json.dumps(
                {'seven_day': {'used_percentage': 30, 'resets_at': time.time()+3600, 'observed_at': time.time()-5}}))
            for stdin in ('', '{not json', 'null'):
                r = subprocess.run([sys.executable, str(PANEL)], input=stdin, capture_output=True, text=True, env={'HOME': home, 'PATH': '/usr/bin:/bin'})
                self.assertEqual(r.returncode, 0, stdin)
                self.assertEqual(json.loads(r.stdout)['gemini_quota']['seven_day']['used_percentage'], 30, stdin)


if __name__ == '__main__':
    unittest.main()
