"""Regression checks for delegate failure reporting and process cleanup."""
import importlib.util
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest import mock
import os as _os, tempfile as _tempfile
_os.environ["AGENTS_INC_REPLY_DIR"] = _tempfile.mkdtemp(prefix="agents-inc-replies-")  # #261: never the real home

from agents_inc.install import doctor, no_verdict
from agents_inc.install.paths import InstallPaths
from tests import test_install_runtime

ROOT = Path(__file__).resolve().parent.parent
MCP = ROOT / 'skills/codex-bridge/mcp/codex_agent_mcp.py'


def load_mcp():
    spec = importlib.util.spec_from_file_location('b4_mcp', MCP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DelegateFailuresTest(unittest.TestCase):
    def test_native_source_guards_and_prompt(self):
        text = (ROOT / 'mods/agents-inc/hooks/native/loop.ts').read_text()
        for expected in ('export function noVerdict(', 'auto mode classifier gave no verdict',
                         'the host auto-mode classifier gave no verdict', 'this run stops after three no-verdict turns',
                         'STEP_TIMEOUT_S = 300', 'Start steps for a guest agent: apply caveman ultra wording',
                         'skip any session-resume or session-start script',
                         'A target file that does not exist yet is not a blocker', 'handback({ say: text, tools: [] }, hand)'):
            self.assertIn(expected, text)

    @unittest.skipIf(os.name == "nt", "needs a /bin/sh fake Codex and a TOML profile path without backslashes")
    def test_unavailable_request_user_input(self):
        line = 'request_user_input is unavailable in Default mode'
        rc, err = test_install_runtime.EmptyReplyReasonTest()._run_failing(f"#!/bin/sh\ncat >/dev/null\necho '{line}' >&2\nexit 1\n")
        self.assertEqual(rc, 1)
        self.assertIn('failed: tried unavailable tool request_user_input (1 calls); cause:', err)

    def test_stale_refusal(self):
        paths = mock.Mock()
        receipt = mock.Mock(release_hash='hash')
        with mock.patch.object(doctor.InstallReceipt, 'load', return_value=receipt), \
             mock.patch.object(doctor, '_stale_basis', return_value=(Path('/source'), 'measured')):
            text = doctor.stale_refusal(paths)
        self.assertTrue(text.endswith('Operator: run this yourself in a terminal (it edits your Claude user settings, so an agent must not run it): agents-inc repair --source ' + str(Path('/source'))))

    def test_token_preflight(self):
        mod = load_mcp()
        with tempfile.TemporaryDirectory() as home:
            self.assertIn('no Codex token', mod.token_preflight({}, home))
            auth = Path(home) / 'auth.json'
            auth.write_text('{}')
            self.assertEqual(mod.token_preflight({}, home), '')
            config = Path(home) / 'config.toml'
            config.write_text('[mcp_servers.example]\nbearer_token_env_var = "TEST_TOKEN"\n')
            self.assertIn('server example needs token TEST_TOKEN', mod.token_preflight({}, home))
            self.assertEqual(mod.token_preflight({'TEST_TOKEN': 'fake'}, home), '')
            config.write_text('[mcp_servers.example]\nenabled = false\nbearer_token_env_var = "TEST_TOKEN"\n')
            self.assertEqual(mod.token_preflight({}, home), '')
            auth.unlink()
            self.assertEqual(mod.token_preflight({'CODEX_API_KEY': 'fake'}, home), '')
            config.write_text('invalid = [')
            self.assertEqual(mod.token_preflight({'OPENAI_API_KEY': 'fake'}, home), '')

    @unittest.skipIf(os.name == "nt", "fake delegate is a /bin/sh script and the test checks POSIX process-group kill")
    def test_overall_timeout_kills_grandchild(self):
        mod = load_mcp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mcp = root / 'mcp'
            scripts = root / 'scripts'
            mcp.mkdir(); scripts.mkdir()
            fake = scripts / 'codexagent.sh'
            fake.write_text('#!/bin/sh\nsleep 60 &\nwait\n')
            fake.chmod(0o755)
            start = time.monotonic()
            with mock.patch.object(mod, '__file__', str(mcp / 'server.py')), \
                 mock.patch.object(mod, 'DEFAULT_TIMEOUT', -29), \
                 mock.patch.dict(os.environ, {'CODEX_HOME': tmp, 'OPENAI_API_KEY': 'fake'}, clear=True):
                result = mod.handle_tools_call(1, {'name': 'DelegateAgent', 'arguments': {'prompt': 'x'}})
            self.assertLess(time.monotonic() - start, 16)
            self.assertIn('overall DelegateAgent deadline 1s reached, process group killed', result['result']['content'][0]['text'])
            self.assertTrue(result['result']['isError'])


class CircuitBreakerTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.paths = InstallPaths.for_home(Path(self._tmp.name))

    def stop(self, ts, session='s1', rung='terra'):
        no_verdict.record(self.paths, rung, 'Write', session, now=ts)

    def test_trip_at_two_stops_only(self):
        self.stop(1000)
        self.assertFalse(no_verdict.state(self.paths, now=1001)['degraded'])
        self.stop(1000 + 600)
        s = no_verdict.state(self.paths, now=1700)
        self.assertTrue(s['degraded'])
        self.assertEqual(s['stops'], 2)
        self.assertEqual(s['until'], 1600 + 30 * 60)

    def test_stops_outside_window_or_other_session_do_not_trip(self):
        self.stop(0)
        self.stop(3601)
        self.assertFalse(no_verdict.state(self.paths, now=3700)['degraded'])
        self.stop(3700, session='other')
        self.assertFalse(no_verdict.state(self.paths, now=3800)['degraded'])

    def test_reset_after_thirty_minutes(self):
        self.stop(0); self.stop(10)
        self.assertTrue(no_verdict.state(self.paths, now=10 + 1799)['degraded'])
        self.assertFalse(no_verdict.state(self.paths, now=10 + 1800)['degraded'])
        self.assertIn('ok', no_verdict.status_line(self.paths, now=10 + 1800))

    def test_reroute_mapping_and_read_only_allowed(self):
        self.stop(0); self.stop(10)
        for rung, claude in (('terra', 'sonnet'), ('sol', 'opus'), ('astra', 'opus'), ('luna', 'haiku')):
            g = no_verdict.gate(self.paths, rung, True, now=20)
            self.assertEqual((g['action'], g['to']), ('reroute', claude))
            self.assertIn(claude, g['text'])
            self.assertIn('2 no-verdict stops', g['text'])
            self.assertEqual(no_verdict.gate(self.paths, rung, False, now=20)['action'], 'allow')
        self.assertEqual(no_verdict.gate(self.paths, 'gemini', True, now=20)['action'], 'allow')
        self.assertEqual(no_verdict.gate(self.paths, 'terra', True, now=5000)['action'], 'allow')

    def test_status_line_format(self):
        self.stop(0); self.stop(10)
        self.assertRegex(no_verdict.status_line(self.paths, now=20), r'^codex rungs: degraded until \d\d:\d\d \(2 no-verdict stops\)$')

    def test_loop_records_gates_and_salvages(self):
        text = (ROOT / 'mods/agents-inc/hooks/native/loop.ts').read_text()
        for expected in ('export function salvage(', 'SALVAGE_CAP = 20 * 1024', "['no-verdict', '--model'", "['gate', '--model'", "g?.action === 'reroute'"):
            self.assertIn(expected, text)


if __name__ == '__main__':
    unittest.main()
