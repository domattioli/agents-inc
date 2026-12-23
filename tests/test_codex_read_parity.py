"""Codex read parity and the shared secret-file wall."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from agents_inc.install.dispatch import SECRET_READ_GLOBS, worker_settings_arg
from agents_inc.install.runtime import codex_secret_denies, permission_args, permission_profile

NEW_GLOBS = (
    '**/.git-credentials', '**/*.jks', '**/*.keystore', '**/*.tfvars', '**/.kube/**',
    '**/.docker/config.json', '**/secrets.*', '**/service-account*.json', '**/.htpasswd',
    '**/.config/gh/hosts.yml', '**/.config/gcloud/**',
)
SAMPLES = (
    '.git-credentials', 'test.jks', 'test.keystore', 'test.tfvars', '.kube/test',
    '.docker/config.json', 'secrets.test', 'service-account-test.json', '.htpasswd',
    '.config/gh/hosts.yml', '.config/gcloud/test',
)


class ReadParityTest(unittest.TestCase):
    def test_relative_glob_anchor(self):
        self.assertEqual(codex_secret_denies(('*.jks', '**/.env')), ('/**/*.jks', '/**/.env'))

    @unittest.skipIf(os.name == "nt", "Codex permission profiles use POSIX paths (/opt/homebrew, /tmp); Windows realpath adds a drive and backslashes")
    def test_default_profile_unchanged(self):
        expected = {'":minimal"': 'read', '"/opt/homebrew"': 'read', '"/private/tmp"': 'read',
                    '"/System/Library/Perl"': 'read', '"/w"': 'write',
                    '"/h/.codex/generated_images"': 'read', '"/h/.codex/skills"': 'read'}
        expected.update({f'"/h/{name}"': 'none' for name in
                         ('.ssh', '.config', '.claude', '.codex-bridge', '.local', '.aws', '.gnupg', '.netrc')})
        with mock.patch('agents_inc.install.runtime.os.path.realpath', side_effect=lambda p: str(p)), \
             mock.patch.object(Path, 'is_file', return_value=False), mock.patch.object(Path, 'exists', return_value=False):
            expected['"/tmp"'] = 'read'
            self.assertEqual(permission_profile(Path('/w'), True, home=Path('/h'), read_parity=False), expected)

    @unittest.skipIf(os.name == "nt", "Codex permission profiles use POSIX paths (/opt/homebrew, /tmp); Windows realpath adds a drive and backslashes")
    def test_root_and_codex_home(self):
        profile = permission_profile(Path('/w'), False, home=Path('/h'), read_parity=True)
        self.assertEqual(profile['"/"'], 'read')
        self.assertEqual(profile['"/h/.codex"'], 'none')
        self.assertEqual(profile['"/h/.codex/skills"'], 'read')

    @unittest.skipUnless(sys.platform == 'darwin' and shutil.which('codex') and
                         os.environ.get('AGENTS_INC_LIVE_CODEX_SANDBOX') == '1', 'live sandbox disabled')
    def test_live_sandbox(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            for name in (*SAMPLES, 'ok.txt'):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('sample')
            args = permission_args(root, True, home=root / 'home', read_parity=True)
            for name in (*SAMPLES, 'ok.txt'):
                with self.subTest(name=name):
                    result = subprocess.run([shutil.which('codex'), 'sandbox', *args, '--', '/bin/cat', str(root / name)],
                                            cwd=root, capture_output=True, text=True, timeout=60)
                    if name == 'ok.txt':
                        self.assertEqual((result.returncode, result.stdout), (0, 'sample'))
                    else:
                        self.assertNotEqual(result.returncode, 0)


def _glob_test(glob, codex):
    def check(self):
        if codex:
            profile = permission_profile(Path('/w'), True, home=Path('/h'), read_parity=True)
            self.assertEqual(profile[f'"/{glob}"'], 'none')
        else:
            self.assertIn(glob, SECRET_READ_GLOBS)
            denies = json.loads(worker_settings_arg(False, True))['permissions']['deny']
            self.assertIn(f'Read({glob})', denies)
    return check


for index, glob in enumerate(NEW_GLOBS):
    setattr(ReadParityTest, f'test_claude_glob_{index}', _glob_test(glob, False))
    setattr(ReadParityTest, f'test_codex_glob_{index}',
            unittest.skipIf(os.name == "nt", "Codex permission profiles use POSIX paths (/opt/homebrew, /tmp); Windows realpath adds a drive and backslashes")(_glob_test(glob, True)))


@unittest.skipIf(os.name == "nt", "Codex permission profiles use POSIX paths (/opt/homebrew, /tmp); Windows realpath adds a drive and backslashes")
class ParityHomeWallTest(unittest.TestCase):
    """sol D93 review: credential stores under home stay unreadable once / is readable."""

    def test_each_home_store_denied(self):
        from agents_inc.install.runtime import PARITY_HOME_DENY
        env = {k: v for k, v in os.environ.items() if k != 'CODEX_HOME'}
        with mock.patch.dict(os.environ, env, clear=True):
            profile = permission_profile(Path('/w'), False, home=Path('/h'), read_parity=True)
        for name in ('.claude.json*', '.azure', 'Library/Keychains', 'Library/Cookies', '.docker'):
            self.assertIn(name, PARITY_HOME_DENY)
        for name in PARITY_HOME_DENY:
            with self.subTest(name=name):
                self.assertEqual(profile[f'"/h/{name}"'], 'none')

    def test_custom_codex_home_denied(self):
        with mock.patch.dict(os.environ, {'CODEX_HOME': '/elsewhere/codexhome'}):
            profile = permission_profile(Path('/w'), False, home=Path('/h'), read_parity=True)
        self.assertEqual(profile['"/elsewhere/codexhome"'], 'none')

    def test_codex_home_equal_to_cwd_still_denies_auth(self):
        with mock.patch.dict(os.environ, {'CODEX_HOME': '/w'}):
            profile = permission_profile(Path('/w'), True, home=Path('/h'), read_parity=True)
        self.assertEqual(profile['"/w/auth.json"'], 'none')
        self.assertEqual(profile['"/w"'], 'write')

    def test_tool_free_broker_profile_has_no_parity(self):
        from agents_inc.install.runtime import build_codex_argv
        argv = build_codex_argv(Path('/x/codex'), 'luna', 'medium', Path('/w'), {'gpt-5.6-luna': ['medium']},
                                {'luna': 'gpt-5.6-luna'}, tools=False,
                                extra_deny=(Path('/run'),), read_parity=True)
        self.assertNotIn('"/"="read"', ' '.join(argv))

    def test_no_home_wall_without_parity(self):
        with mock.patch.dict(os.environ, {'CODEX_HOME': '/elsewhere/codexhome'}):
            profile = permission_profile(Path('/w'), False, home=Path('/h'), read_parity=False)
        self.assertNotIn('"/elsewhere/codexhome"', profile)
        self.assertNotIn('"/h/Library/Keychains"', profile)


@unittest.skipIf(os.name == "nt", "Codex permission profiles use POSIX paths (/opt/homebrew, /tmp); Windows realpath adds a drive and backslashes")
class ExactDenyAfterGrantsTest(unittest.TestCase):
    """sol 0.9.0 #1, #2: exact credential denies survive every later grant; D99 override paths are denied."""

    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in ("AGENTS_INC_KEY_STORE", "AGENTS_INC_PROJECTS_ENV", "AGENTS_INC_DENY_PATHS", "CODEX_HOME"):
            os.environ.pop(name, None)

    def test_auth_json_denied_after_grants(self):
        with tempfile.TemporaryDirectory() as d:
            home, codex = Path(d) / 'h', Path(d) / 'ch'
            home.mkdir(); codex.mkdir()
            real_home, real_codex = os.path.realpath(home), os.path.realpath(codex)
            with mock.patch.dict(os.environ, {'CODEX_HOME': str(codex)}):
                profile = permission_profile(Path(d) / 'w', True, home=home, read_parity=True,
                                             extra_read=(codex,), extra_write=(codex, home / '.codex'))
            self.assertEqual(profile[f'"{real_codex}/auth.json"'], 'none')
            self.assertEqual(profile[f'"{real_home}/.codex/auth.json"'], 'none')

    def test_extra_read_grant_naming_auth_json_loses_to_deny(self):
        with tempfile.TemporaryDirectory() as d:
            home, codex = Path(d) / 'h', Path(d) / 'ch'
            home.mkdir(); codex.mkdir()
            auth = codex / 'auth.json'
            auth.write_text('synthetic\n')
            real_auth = os.path.realpath(auth)
            with mock.patch.dict(os.environ, {'CODEX_HOME': str(codex)}):
                profile = permission_profile(Path(d) / 'w', True, home=home, read_parity=True,
                                             extra_read=(auth,), extra_write=(auth,))
            self.assertEqual(profile[f'"{real_auth}"'], 'none')

    def test_override_paths_denied(self):
        with tempfile.TemporaryDirectory() as d:
            store, proj = Path(d) / 'ks' / 'keys.env', Path(d) / 'p' / 'shared.env'
            env = {'AGENTS_INC_KEY_STORE': str(store), 'AGENTS_INC_PROJECTS_ENV': str(proj)}
            with mock.patch.dict(os.environ, env):
                profile = permission_profile(Path(d), False, home=Path(d) / 'h', read_parity=True)
            self.assertEqual(profile[f'"{os.path.realpath(store)}"'], 'none')
            self.assertEqual(profile[f'"{os.path.realpath(proj)}"'], 'none')

    def test_denied_path_with_a_glob_character_is_refused(self):
        # Codex reads a "none" key with * ? [ ] as a glob, which does not match the folder of that very name: the deny
        # would silently cover nothing. No profile is safer than one with a hole.
        with tempfile.TemporaryDirectory() as d:
            for name in ('[id]', 'a*', 'b?'):
                folder = Path(d) / name
                with self.subTest(name=name):
                    with self.assertRaisesRegex(ValueError, 'not expressible in permission profile'):
                        permission_profile(Path(d), True, home=Path(d) / 'h', extra_deny=(folder / 'run',))
                    with mock.patch.dict(os.environ, {'AGENTS_INC_KEY_STORE': str(folder / 'store')}), \
                            self.assertRaisesRegex(ValueError, 'not expressible in permission profile'):
                        permission_profile(Path(d), False, home=Path(d) / 'h', read_parity=True)

    def test_carried_deny_paths_denied_without_override_vars(self):
        # A scrubbed broker env has no override variable; the resolved paths ride in AGENTS_INC_DENY_PATHS.
        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / 'ks' / 'keys.env'
            with mock.patch.dict(os.environ, {'AGENTS_INC_DENY_PATHS': json.dumps([str(store)])}):
                profile = permission_profile(Path(d), False, home=Path(d) / 'h', read_parity=True)
            self.assertEqual(profile[f'"{os.path.realpath(store)}"'], 'none')

    def test_broker_worker_scope_denies_carried_override(self):
        from agents_inc.install import dispatch
        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / 'ks' / 'keys.env'
            seen = {}
            with mock.patch.dict(os.environ, {'AGENTS_INC_DENY_PATHS': json.dumps([str(store)])}):
                with open(os.devnull, 'w') as devnull:
                    dispatch._in_worker_scope(Path(d) / 'run', 'r1', devnull,
                                              lambda: seen.setdefault('deny', dispatch._BROKER_DENY) and 0)
            self.assertIn(store, seen['deny'])
            profile = permission_profile(Path(d), False, home=Path(d) / 'h', extra_deny=seen['deny'], read_parity=True)
            self.assertEqual(profile[f'"{os.path.realpath(store)}"'], 'none')

    def test_lead_args_carry_resolved_override_paths(self):
        from agents_inc.install.runtime import lead_args
        with tempfile.TemporaryDirectory() as d:
            store = Path(d) / 'keys.env'
            home = Path(d) / 'fakehome'
            home.mkdir()
            with mock.patch.dict(os.environ, {'AGENTS_INC_KEY_STORE': str(store), 'HOME': str(home)}):
                args = lead_args('terra', Path(d))
            joined = ' '.join(args)
            self.assertIn('AGENTS_INC_DENY_PATHS=', joined)
            self.assertIn(os.path.realpath(store), joined)

    def test_colon_path_round_trips_lead_env_to_broker_worker(self):
        from agents_inc.install import dispatch
        from agents_inc.install.runtime import lead_env
        with tempfile.TemporaryDirectory() as d:
            weird = Path(d) / 'a:b' / 'keys.env'
            base = {'PATH': '/usr/bin', 'HOME': d, 'AGENTS_INC_KEY_STORE': str(weird)}
            env = lead_env(Path('/usr/bin/codex'), Path(d) / 'ch', base)
            self.assertIn(str(weird), json.loads(env['AGENTS_INC_DENY_PATHS']))
            seen = {}
            with mock.patch.dict(os.environ, {'AGENTS_INC_DENY_PATHS': env['AGENTS_INC_DENY_PATHS']}):
                with open(os.devnull, 'w') as devnull:
                    dispatch._in_worker_scope(Path(d) / 'run', 'r1', devnull,
                                              lambda: seen.setdefault('deny', dispatch._BROKER_DENY) and 0)
            self.assertIn(weird, seen['deny'])
            self.assertNotIn(Path(d) / 'a', seen['deny'])

    def test_malformed_deny_env_ignored(self):
        from agents_inc.install.read_denylist import carried_deny_paths
        self.assertEqual(carried_deny_paths({'AGENTS_INC_DENY_PATHS': '/x:/y'}), [])
        self.assertEqual(carried_deny_paths({'AGENTS_INC_DENY_PATHS': '{"a": 1}'}), [])
        self.assertEqual(carried_deny_paths({'AGENTS_INC_DENY_PATHS': '["/x", 3, ""]'}), ['/x'])

    def test_symlinked_override_denied_both_ways(self):
        with tempfile.TemporaryDirectory() as d:
            target = Path(d) / 'real' / 'keys.env'
            target.parent.mkdir()
            target.write_text('synthetic\n')
            link = Path(d) / 'link.env'
            link.symlink_to(target)
            with mock.patch.dict(os.environ, {'AGENTS_INC_KEY_STORE': str(link)}):
                profile = permission_profile(Path(d), False, home=Path(d) / 'h', read_parity=True)
            # _toml_key resolves symlinks, so the link path and its target share one key.
            self.assertEqual(profile[f'"{os.path.realpath(link)}"'], 'none')
            self.assertEqual(profile[f'"{os.path.realpath(target)}"'], 'none')
            self.assertEqual(os.path.realpath(link), os.path.realpath(target))
