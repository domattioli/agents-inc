import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from agents_inc.install import antigravity as a

MODEL = 'gemini-4-carbon-low'
QUOTA = json.dumps({'status': 'SUCCESS', 'command': {'data': {'groups': [{'name': 'Gemini Models', 'buckets': [{'window': '5h', 'remaining_fraction': .5}, {'window': 'weekly', 'remaining_fraction': .9}]}]}}})


def result(usage=None, model=MODEL):
    return '\n'.join(map(json.dumps, [{'event': 'init', 'init': {'model': model}}, {'event': 'result', 'result': {'conversation_id': 'test-id', 'status': 'SUCCESS', 'response': 'OK', **({'usage': usage} if usage is not None else {})}}]))


class NeverRead:
    def read(self, *args):
        raise AssertionError('brief read before refusal')


class AntigravityTests(unittest.TestCase):
    def setUp(self):
        lookup = patch.object(a.shutil, 'which', side_effect=lambda name: name)
        lookup.start()
        self.addCleanup(lookup.stop)

    def test_environment_allowlist(self):
        env = a.environment({'HOME': '/tmp/home', 'GEMINI_API_KEY': 'secret', 'AGY_ADC_AUTH': 'secret', 'GOOGLE_CLOUD_PROJECT': 'paid', 'HTTPS_PROXY': 'proxy', 'PATH': '/bin'})
        self.assertEqual(env, {'HOME': '/tmp/home', 'PATH': '/bin'})

    def test_model_refused_before_read(self):
        with self.assertRaises(a.DelegateError):
            a.delegate('claude-sonnet-5-5-low', '.', '.', NeverRead())

    def test_grant_refused_before_read(self):
        with self.assertRaises(a.DelegateError):
            a.delegate(MODEL, '.', None, NeverRead())

    def test_auth_refused_before_read(self):
        with patch.object(a, 'execute', return_value=(1, '', '')), self.assertRaises(a.DelegateError):
            a.delegate(MODEL, '.', '.', NeverRead(), executable='/fake/agy')

    def test_quota_refused_before_read(self):
        quota = QUOTA.replace('0.5', '0')
        with patch.object(a, 'execute', side_effect=[(0, 'Signed in as test (Google OAuth).', ''), (0, quota, '')]), self.assertRaises(a.DelegateError) as e:
            a.delegate(MODEL, '.', '.', NeverRead(), executable='/fake/agy')
        self.assertEqual(e.exception.code, 75)

    def test_unknown_quota(self):
        for text in ('{}', 'bad', QUOTA.replace('0.5', 'true'), QUOTA.replace('weekly', 'monthly')):
            with self.subTest(text=text), self.assertRaises(a.DelegateError):
                a.quota_available(text)

    def test_result_usage_unknown(self):
        self.assertIsNone(a.parse_result(result(), MODEL)['usage']['total_tokens'])

    def test_actual_usage(self):
        self.assertEqual(a.parse_result(result({'input_tokens': 42}), MODEL)['usage']['input_tokens'], 42)

    def test_malformed_result(self):
        for text in ('bad', result(model='claude'), result({'input_tokens': True}), result({'input_tokens': -1})):
            with self.subTest(text=text), self.assertRaises(a.DelegateError):
                a.parse_result(text, MODEL)

    def test_stdin_not_arguments_and_no_workspace_cwd(self):
        with patch.object(a, 'execute', side_effect=[(0, 'Signed in as test (Google OAuth).', ''), (0, QUOTA, ''), (0, result(), '')]) as run:
            self.assertEqual(a.delegate(MODEL, '.', '.', io.StringIO('PRIVATE TASK'), executable='/fake/agy')['response'], 'OK')
        args = run.call_args.args
        self.assertNotIn('PRIVATE TASK', str(args[0]))
        self.assertIn(b'PRIVATE TASK', args[4])
        self.assertNotEqual(Path(args[1]).resolve(), Path.cwd())
        self.assertIn('--sandbox', args[0])
        self.assertNotIn('--dangerously-skip-permissions', args[0])

    @unittest.skipIf(os.name == 'nt', 'Antigravity process control is POSIX-only (process groups, shebang scripts); Windows port tracked in #138')
    def test_timeout_kills_process(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(a.DelegateError) as e:
            a.execute([sys.executable, '-c', 'import time;time.sleep(10)'], d, a.environment(), .1)
        self.assertEqual(e.exception.code, 124)

    @unittest.skipIf(os.name == 'nt', 'Antigravity process control is POSIX-only (process groups, shebang scripts); Windows port tracked in #138')
    def test_output_limit(self):
        with tempfile.TemporaryDirectory() as d, patch.object(a, 'MAX_OUTPUT', 1000), self.assertRaises(a.DelegateError):
            a.execute([sys.executable, '-c', 'import sys;sys.stdout.write("x"*20000)'], d, a.environment(), 3)

    @unittest.skipIf(os.name == 'nt', 'Antigravity process control is POSIX-only (process groups, shebang scripts); Windows port tracked in #138')
    def test_fake_binary_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            binary = Path(d) / 'agy'
            binary.write_text('#!' + sys.executable + '\nimport sys,json\n' +
                'if sys.argv[1:]==["login","--status"]: print("Signed in as test (Google OAuth).")\n' +
                'elif sys.argv[1:]==["usage","--json"]: print(' + repr(QUOTA) + ')\n' +
                'else:\n p=json.loads(sys.stdin.readline());assert p["message"]["content"]=="hello"\n print(' + repr(result({'total_tokens': 7})) + ')\n', encoding="utf-8")
            binary.chmod(0o700)
            r = a.delegate(MODEL, d, d, io.StringIO('hello'), executable=str(binary))
            self.assertEqual(r['usage']['total_tokens'], 7)

    def test_duplicate_and_late_init_refused(self):
        lines = result().splitlines()
        for text in ('\n'.join([lines[0], lines[0], lines[1]]), '\n'.join(reversed(lines))):
            with self.assertRaises(a.DelegateError):
                a.parse_result(text, MODEL)

    def test_invalid_utf8(self):
        with patch.object(a, 'execute', side_effect=[(0, 'Signed in as test (Google OAuth).', ''), (0, QUOTA, '')]), self.assertRaises(a.DelegateError):
            a.delegate(MODEL, '.', '.', io.BytesIO(b'\xff'), executable='/fake/agy')

    def test_boolean_timeout_refused(self):
        with self.assertRaises(a.DelegateError):
            a.delegate(MODEL, '.', '.', NeverRead(), timeout=True)

    def test_negative_login_not_accepted(self):
        with patch.object(a, 'execute', return_value=(0, 'Google OAuth: not logged in', '')), self.assertRaises(a.DelegateError):
            a.delegate(MODEL, '.', '.', NeverRead(), executable='/fake/agy')

    def test_early_quota_failure_maps_to_pause(self):
        error = json.dumps({'event': 'result', 'result': {'status': 'ERROR', 'error': 'RESOURCE_EXHAUSTED'}})
        with patch.object(a, 'execute', side_effect=[(0, 'Signed in as test (Google OAuth).', ''), (0, QUOTA, ''), (1, error, '')]), self.assertRaises(a.DelegateError) as e:
            a.delegate(MODEL, '.', '.', io.StringIO('task'), executable='/fake/agy')
        self.assertEqual(e.exception.code, 75)
