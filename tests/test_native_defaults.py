import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents_inc import policy
from agents_inc.install import cli, free_launch, native
from agents_inc.install.paths import InstallPaths


class Defaults(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name) / 'home'
        self.home.mkdir()
        self.ws = Path(self.temp.name) / 'workspace'
        self.ws.mkdir()
        self.paths = InstallPaths.for_home(self.home)
        patch = mock.patch.dict(os.environ, {'HOME': str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)

    def test_defaults_and_permissions(self):
        self.assertEqual(native.read_default(self.paths, 'mistral'), 'ask')
        native.write_default(self.paths, 'mistral', 'all')
        self.assertEqual(native.read_default(self.paths, 'mistral'), 'all')
        if os.name != "nt":  # Windows has no POSIX mode bits
            self.assertEqual(stat.S_IMODE((self.paths.state / native.DEFAULTS_FILE).stat().st_mode), 0o600)
        for provider, scope in [('codex', 'all'), ('mistral', 'bad')]:
            with self.assertRaises(ValueError): native.write_default(self.paths, provider, scope)
        native._write_json(self.paths.state / native.DEFAULTS_FILE, {'mistral': 'bad'})
        self.assertEqual(native.read_default(self.paths, 'mistral'), 'ask')

    def test_resolution_and_begin(self):
        ws = str(self.ws)
        for scope in ('ask', 'none'):
            native.write_default(self.paths, 'mistral', scope)
            code, result = native.begin(self.paths, 'codestral', 's', scope, ws, 'task')
            self.assertEqual(code, 3)
            self.assertEqual(result.get('machine_default'), 'none' if scope == 'none' else None)
            self.assertEqual(native.effective_authorization(self.paths, 'mistral', ws)[1], scope)
        native.write_default(self.paths, 'mistral', 'all')
        self.assertEqual(native.begin(self.paths, 'codestral', 's', 'a', ws, 'task')[0], 0)
        self.assertFalse((self.paths.state / native.ALLOW_FILE).exists())
        ledger = self.paths.state / 'host-ledger' / '.workerbees' / 'ledger.jsonl'
        self.assertEqual(json.loads(ledger.read_text(encoding="utf-8").splitlines()[0])['provider'], 'mistral')
        child = self.ws / 'child'; child.mkdir()
        native.allow(self.paths, 'mistral', ws)
        native.deny(self.paths, 'mistral', str(child))
        self.assertEqual(native.effective_authorization(self.paths, 'mistral', str(child))[1], 'workspace-deny')
        self.assertIsNone(native.authorization(self.paths, 'mistral', str(child)))
        self.assertTrue(native.begin(self.paths, 'codestral', 's', 'd', str(child), 'task')[1]['denied'])
        native.allow(self.paths, 'mistral', str(child))
        self.assertEqual(native.effective_authorization(self.paths, 'mistral', str(child))[1], 'workspace-record')

    def test_confidential_grant_separate(self):
        native.write_default(self.paths, 'mistral', 'all')
        self.assertFalse(policy.is_authorized(self.ws))
        refusal = free_launch.pre_checks({'TASK_KIND': 'extract', 'CLASSIFICATION': 'confidential'}, cwd=self.ws)
        self.assertEqual(str(refusal), 'refused-classification')

    def test_install_flags_and_prompt(self):
        with mock.patch.object(cli, '_paths', return_value=self.paths), mock.patch.object(cli, 'install', return_value=0) as install:
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                cli.main(['install', '--allow-provider', 'mistral'])
            self.assertEqual(error.exception.code, 2)
            install.assert_not_called()
            with mock.patch.object(cli.sys.stdin, 'isatty', return_value=False):
                self.assertEqual(cli.main(['install', '--allow-provider', 'mistral', '--allow-scope', 'none']), 0)
            self.assertEqual(native.read_default(self.paths, 'mistral'), 'none')
            self.assertNotIn('gemini', native._read_json(self.paths.state / native.DEFAULTS_FILE))
            stdin = io.StringIO('all\nask\n'); stdin.isatty = lambda: True
            stdout = io.StringIO(); stdout.isatty = lambda: True
            with mock.patch.object(cli.sys, 'stdin', stdin), mock.patch.object(cli.sys, 'stdout', stdout):
                self.assertEqual(cli.main(['install']), 0)
            self.assertEqual(native.read_default(self.paths, 'gemini'), 'all')
            self.assertNotIn('Authorize mistral', stdout.getvalue())
            self.assertIn('A gemini guest agent sends', stdout.getvalue())
            self.assertIn('An openrouter guest agent sends', stdout.getvalue())
            self.assertIn('files the agent reads. It writes only in <workspace>/.scratch.', stdout.getvalue())
            self.assertEqual(cli._article('openrouter'), 'an'); self.assertEqual(cli._article('mistral'), 'a')
            self.assertEqual(native.read_default(self.paths, 'openrouter'), 'ask')

    def test_native_cli_status_and_default(self):
        with mock.patch.object(cli, '_paths', return_value=self.paths), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(['native', 'default', 'mistral', 'all']), 0)
            self.assertEqual(cli.main(['native', 'status', '--provider', 'mistral', '--cwd', str(self.ws), '--json']), 0)
        self.assertEqual(json.loads(out.getvalue())['auth_source'], 'install-default')
