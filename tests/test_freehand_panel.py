import json
import os
from pathlib import Path
import tempfile
import unittest
from agents_inc.install.freehand_panel import ANCHOR, install, remove


class PanelInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        self.package = Path(self.temp.name) / 'package'
        self.package.mkdir()
        self.original = 'def f():\n    if True:\n        return [\n' + ANCHOR + '\n                filter=Condition(lambda: True)),\n        ]\n'
        (self.package / 'tui.py').write_text(self.original, encoding="utf-8")
        self.source = Path(__file__).resolve().parents[1]

    def test_round_trip_restores_bytes_and_absent_config(self):
        state = install(self.home, self.package, self.source)
        self.assertTrue((state / 'statusline.d/quota_snapshot.py').exists())
        compile((self.package / 'tui.py').read_text(encoding="utf-8"), 'tui', 'exec')
        self.assertIn('statusline_command', json.loads((self.home / '.freehand/config.json').read_text(encoding="utf-8")))
        remove(self.home)
        self.assertEqual((self.package / 'tui.py').read_text(encoding="utf-8"), self.original)
        self.assertFalse((self.home / '.freehand/config.json').exists())
        self.assertFalse((self.package / 'local_statusline.py').exists())

    def test_preserves_existing_settings_and_helper(self):
        root = self.home / '.freehand'
        root.mkdir(parents=True)
        before = '{"model":"test", "custom": true}\n'
        (root / 'config.json').write_text(before, encoding="utf-8")
        (self.package / 'local_statusline.py').write_text('# original\n', encoding="utf-8")
        install(self.home, self.package, self.source)
        remove(self.home)
        self.assertEqual((root / 'config.json').read_text(encoding="utf-8"), before)
        self.assertEqual((self.package / 'local_statusline.py').read_text(encoding="utf-8"), '# original\n')

    def test_changed_files_refuse_removal(self):
        install(self.home, self.package, self.source)
        (self.package / 'tui.py').write_text('# user edit\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, 'changed'):
            remove(self.home)
        self.assertEqual((self.package / 'tui.py').read_text(encoding="utf-8"), '# user edit\n')

    def test_unknown_layout_leaves_no_state(self):
        (self.package / 'tui.py').write_text('# unknown\n', encoding="utf-8")
        with self.assertRaises(ValueError):
            install(self.home, self.package, self.source)
        self.assertFalse((self.home / '.freehand/agents-inc-panel').exists())

    def test_existing_command_not_overwritten(self):
        root = self.home / '.freehand'
        root.mkdir(parents=True)
        (root / 'config.json').write_text('{"statusline_command":"custom"}', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, 'existing statusline'):
            install(self.home, self.package, self.source)

    def test_first_package_write_failure_cleans_state_without_restoring_untouched_files(self):
        from unittest import mock
        with mock.patch('agents_inc.install.freehand_panel.replace_bytes', side_effect=PermissionError('read-only')):
            with self.assertRaises(PermissionError):
                install(self.home, self.package, self.source)
        self.assertEqual((self.package / 'tui.py').read_text(encoding="utf-8"), self.original)
        self.assertFalse((self.home / '.freehand/agents-inc-panel').exists())

    def test_duplicate_install_refused(self):
        install(self.home, self.package, self.source)
        with self.assertRaises(ValueError):
            install(self.home, self.package, self.source)


class SessionUsageTests(unittest.TestCase):
    def test_per_model_tokens_include_cache_only_once(self):
        import runpy
        usage = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/freehand/local_statusline_data.py'))['usage']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'log').mkdir()
            event = {'kind': 'model_call', 'request_model': 'gpt-example', 'input_tokens': 100, 'cached_tokens': 80, 'output_tokens': 10, 'cost_usd': 0.2}
            path = root / 'log/journal.jsonl'
            path.write_text(json.dumps(event) + '\n', encoding="utf-8")
            self.assertEqual(usage(root)['gpt-example'], {'tokens': 110, 'tokens_noncache': 30, 'cost': 0.2})
            path.write_text(json.dumps(event) + '\ninvalid\n', encoding="utf-8")
            self.assertEqual(usage(root), {})
            self.assertEqual(usage(root / 'other-session'), {})


class PanelSettingsTests(unittest.TestCase):
    setUp = PanelInstallTests.setUp
    def test_normal_settings_edit_preserved_on_remove(self):
        install(self.home, self.package, self.source)
        config = self.home / '.freehand/config.json'
        value = json.loads(config.read_text(encoding="utf-8"))
        value['model'] = 'new-model'
        config.write_text(json.dumps(value), encoding="utf-8")
        remove(self.home)
        self.assertEqual(json.loads(config.read_text(encoding="utf-8")), {'model': 'new-model'})


class RendererSessionTests(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'statusline renderer is a bash script; Windows port tracked in #138')
    def test_native_session_overrides_cached_workspace_totals(self):
        import os
        import re
        import subprocess
        import time
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            cache = home / '.claude/statusline-cache'
            cache.mkdir(parents=True)
            model = {'session': {'tokens': 999999, 'cost': 99}, 'd1': {}, 'd7': {}, 'd28': {}, 'all': {}}
            (cache / 'fixture.json').write_text(json.dumps({'session_id': 'fixture', 'generated_at': int(time.time()), 'models': {'gpt-6.2-sol': model}, 'free_top4_d7': [{'model':'gemini-4-neon-medium','session':{'tokens':None},'h5':{'tokens':12345},'d1':{'tokens':20000},'d7':{'tokens':30000},'d28':{'tokens':40000},'all':{'tokens':50000}}], 'cache_pct': {'claude': 25, 'openai': 80}}), encoding="utf-8")
            payload = {'cwd': tmp, 'session_id': 'fixture', 'model': {'id': 'gpt-6.2-sol'}, '_freehand_session': {'cache': {'hit':100,'avg':80,'read':10000,'new':1000}, 'models': {'gpt-6.2-sol': {'tokens': 110, 'tokens_noncache': 30, 'cost': 0.2}}}}
            result = subprocess.run(['bash', str(root / 'scripts/statusline.sh')], input=json.dumps(payload), capture_output=True, text=True, env=dict(os.environ, HOME=tmp), timeout=15, encoding="utf-8")
            self.assertEqual(result.returncode, 0, result.stderr)
            text = re.sub(r'\x1b\[[0-9;]*m', '', result.stdout)
            self.assertIn('110', text)
            self.assertIn('OPENAI',text)
            token_color = re.search(r'\x1b\[(38;2;[0-9;]+)m *12k',result.stdout)
            self.assertIsNotNone(token_color)
            self.assertNotEqual(token_color.group(1),'38;2;128;128;136')
            self.assertNotIn('1.0M', text)
            for label in ('WARM', 'RISK', 'LAST', 'SESS', 'SAVE', 'WRIT', 'CPU', 'GPU'):
                self.assertIn(label, text)
            self.assertEqual(len(set(len(line) for line in text.splitlines())), 1, repr([(len(line), line) for line in text.splitlines()]))


class CacheMetricTests(unittest.TestCase):
    def test_weighted_session_average_latest_call_and_uncached_input(self):
        import runpy
        metrics = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/freehand/local_statusline_data.py'))['cache_metrics']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'log').mkdir()
            events = [{'kind':'model_call','input_tokens':100,'cached_tokens':80,'cache_write_tokens':0}, {'kind':'model_call','input_tokens':900,'cached_tokens':450,'cache_write_tokens':50}]
            path = root/'log/journal.jsonl'
            path.write_text('\n'.join(json.dumps(e) for e in events), encoding="utf-8")
            self.assertEqual(metrics(root), {'hit':50,'avg':53,'read':530,'new':420})
            del events[1]['cache_write_tokens']
            path.write_text('\n'.join(json.dumps(e) for e in events), encoding="utf-8")
            self.assertIsNone(metrics(root)['new'])
            self.assertEqual(metrics(root)['avg'],53)
            self.assertEqual(metrics(root/'missing'),dict.fromkeys(('hit','avg','read','new')))
