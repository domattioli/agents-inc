import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('quota_snapshot', Path(__file__).parents[1] / 'statusline.d/quota_snapshot.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class QuotaSnapshotTests(unittest.TestCase):
    def test_identical_render_preserves_observation(self):
        payload = {'rate_limits': {'five_hour': {'used_percentage': 42, 'resets_at': 500}}}
        first = module.merge({}, payload, 100)
        self.assertEqual(module.merge(first, payload, 200), first)
        self.assertEqual(first['five_hour']['observed_at'], 100)

    def test_windows_expire_independently(self):
        payload = {'rate_limits': {k: {'used_percentage': 0, 'resets_at': r} for k, r in [('five_hour', 150), ('seven_day', 500)]}}
        first = module.merge({}, payload, 100)
        self.assertEqual(set(module.merge(first, {}, 200)), {'seven_day'})
        self.assertEqual(module.merge(first, {}, 500), {})

    def test_invalid_evidence_does_not_replace_good(self):
        first = module.merge({}, {'rate_limits': {'five_hour': {'used_percentage': 20, 'resets_at': 500}}}, 100)
        for value in [True, -1, 101, float('nan'), '20']:
            self.assertEqual(module.merge(first, {'rate_limits': {'five_hour': {'used_percentage': value, 'resets_at': 600}}}, 200), first)

    def test_legacy_render_timestamp_not_trusted(self):
        self.assertEqual(module.merge({'written_at': 100, 'five_hour': {'used_percentage': 20, 'resets_at': 500}}, {}, 200), {})


class QuotaPresentationTests(unittest.TestCase):
    def test_cached_clock_shows_age_and_live_clock_uses_reset(self):
        import subprocess
        source = (Path(__file__).parents[1] / 'statusline.sh').read_text()
        functions = source[source.index('qclock(){'):source.index('tsum(){')]
        script = 'R=""; DIM=$\'\\033[2m\'; NOW=300; lrst(){ printf live; };\n' + functions  # DIM is a statusline.sh global, outside the extracted functions
        cached = subprocess.check_output(['bash', '-c', script + '\nQSTALE=1 QOBS=120 qclock 900 18000'], text=True)
        self.assertIn('~3m', cached)
        self.assertIn('\033[2m', cached)
        live = subprocess.check_output(['bash', '-c', script + '\nqclock 900 18000'], text=True)
        self.assertEqual(live, 'live')
