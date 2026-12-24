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
                path.write_text('sample', encoding="utf-8")
            args = permission_args(root, True, home=root / 'home', read_parity=True)
            for name in (*SAMPLES, 'ok.txt'):
                with self.subTest(name=name):
                    result = subprocess.run([shutil.which('codex'), 'sandbox', *args, '--', '/bin/cat', str(root / name)],
                                            cwd=root, capture_output=True, text=True, timeout=60, encoding="utf-8")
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
            auth.write_text('synthetic\n', encoding="utf-8")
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

    def test_working_folder_with_a_glob_character_is_refused(self):
        # Codex takes a glob key with "deny" only, so it cannot grant read or write on such a folder either.
        with tempfile.TemporaryDirectory() as d:
            for write in (False, True):
                with self.subTest(write=write), self.assertRaisesRegex(ValueError, r'\* \? \[ \]'):
                    permission_profile(Path(d) / '[slug]', write, home=Path(d) / 'h')

    def test_home_with_a_glob_character_is_refused(self):
        # The fixed deny entries under home are built from its path, also when CODEX_HOME points elsewhere.
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {'CODEX_HOME': str(Path(d) / 'ch')}):
            for parity in (False, True):
                with self.subTest(read_parity=parity), \
                        self.assertRaisesRegex(ValueError, 'not expressible in permission profile'):
                    permission_profile(Path(d), True, home=Path(d) / '[h]', read_parity=parity)

    def test_home_is_checked_when_its_readable_folders_resolve_elsewhere(self):
        with tempfile.TemporaryDirectory() as d:
            home, plain = Path(d) / '[h]', Path(d) / 'plain'
            plain.mkdir()
            (home / '.codex').mkdir(parents=True)
            for name in ('generated_images', 'skills'):
                (home / '.codex' / name).symlink_to(plain)
            with self.assertRaisesRegex(ValueError, 'not expressible in permission profile'):
                permission_profile(Path(d), False, home=home, read_parity=False)

    def test_brace_in_home_is_refused_only_where_a_key_under_it_is_a_glob(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d) / '{a,b}'
            with self.assertRaisesRegex(ValueError, 'not expressible in permission profile'):
                permission_profile(Path(d), False, home=home, read_parity=True)
            self.assertNotIn('.claude.json*', str(permission_profile(Path(d), False, home=home, read_parity=False)))
            work = Path(d) / '{{cookiecutter.name}}'
            profile = permission_profile(work, True, home=Path(d) / 'h', read_parity=True)
            self.assertEqual(profile[f'"{os.path.realpath(work)}"'], 'write')

    def test_refusal_names_the_characters_within_the_first_200(self):
        with tempfile.TemporaryDirectory() as d:
            for path, parity, named in ((Path(d) / ('x' * 200) / '[id]', False, '* ? [ ]'),
                                        (Path(d) / ('x' * 200) / '{a}', True, '{')):
                with self.subTest(named=named), self.assertRaises(ValueError) as caught:
                    permission_profile(Path(d), False, home=path if parity else Path(d) / 'h', read_parity=parity,
                                       extra_deny=() if parity else (path,))
                self.assertIn(named, f'ValueError: {caught.exception}'[:200])

    def test_braces_and_other_punctuation_stay_exact_paths(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ('{a,b}', '!x', '(group)', '@slot'):
                with self.subTest(name=name):
                    folder = Path(d) / name
                    profile = permission_profile(folder, True, home=Path(d) / 'h', extra_deny=(folder / 'run',))
                    self.assertEqual(profile[f'"{os.path.realpath(folder)}"'], 'write')
                    self.assertEqual(profile[f'"{os.path.realpath(folder / "run")}"'], 'none')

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
                with open(os.devnull, 'w', encoding="utf-8") as devnull:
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
                with open(os.devnull, 'w', encoding="utf-8") as devnull:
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
            target.write_text('synthetic\n', encoding="utf-8")
            link = Path(d) / 'link.env'
            link.symlink_to(target)
            with mock.patch.dict(os.environ, {'AGENTS_INC_KEY_STORE': str(link)}):
                profile = permission_profile(Path(d), False, home=Path(d) / 'h', read_parity=True)
            # _toml_key resolves symlinks, so the link path and its target share one key.
            self.assertEqual(profile[f'"{os.path.realpath(link)}"'], 'none')
            self.assertEqual(profile[f'"{os.path.realpath(target)}"'], 'none')
            self.assertEqual(os.path.realpath(link), os.path.realpath(target))


@unittest.skipIf(os.name == "nt", "Codex permission profiles use POSIX paths (/opt/homebrew, /tmp); Windows realpath adds a drive and backslashes")
class LinuxGrantsTest(unittest.TestCase):
    """The Linux sandbox of Codex refuses the D93 profile as a whole (#114): these are the shapes that stop it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(os.path.realpath(tmp.name))
        self.home, self.cwd = self.root / 'home', self.root / 'cwd'
        self.home.mkdir()
        self.cwd.mkdir()
        env = {k: v for k, v in os.environ.items() if k != 'CODEX_HOME' and not k.startswith('AGENTS_INC_')}
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _linux(self, cwd=None, write=True, executable=None, **kw):
        from agents_inc.install.runtime import linux_grants
        cwd = cwd or self.cwd
        grants = permission_profile(cwd, write, home=self.home, read_parity=kw.pop('read_parity', True), **kw)
        return linux_grants(grants, cwd, executable)

    def _walls(self, grants):
        return [Path(k.strip('"')) for k, v in grants.items() if v == 'none' and '*' not in k]

    def test_no_read_on_the_whole_disk_and_every_glob_guards_cwd(self):
        grants = self._linux()
        self.assertNotIn('"/"', grants)
        self.assertNotIn(f'"{os.path.realpath("/tmp")}"', grants)  # no glob can guard it, so it is not readable
        self.assertEqual([k for k in grants if k.startswith('"/**')], [])
        for glob in SECRET_READ_GLOBS:
            self.assertEqual(grants[f'"{self.cwd}/{glob}"'], 'none')
        self.assertEqual(grants[f'"{self.cwd}"'], 'write')

    def test_no_wall_sits_below_another_wall(self):
        for cwd in (self.cwd, self.root):  # home beside cwd, and home inside a writable cwd
            walls = self._walls(self._linux(cwd=cwd, extra_deny=(self.root / 'run', self.root / 'run' / 'workers')))
            self.assertEqual([(a, b) for a in walls for b in walls if a != b and a.is_relative_to(b)], [])
            self.assertIn(self.root / 'run', walls)

    def test_wall_stays_when_a_write_grant_opens_the_folder_between(self):
        run, inner = self.root / 'run', self.root / 'run' / 'open'
        inner.mkdir(parents=True)
        walls = self._walls(self._linux(cwd=self.root, extra_deny=(run, inner / 'secret'), extra_write=(inner,)))
        self.assertIn(run, walls)
        self.assertIn(inner / 'secret', walls)

    def test_wall_around_a_read_grant(self):
        run = self.root / 'run'
        run.mkdir()
        (run / 'snapshot.json').write_text('{}', encoding="utf-8")
        kw = {'extra_deny': (run,), 'extra_read': (run / 'snapshot.json',)}
        beside = self._linux(**kw)
        self.assertNotIn(run, self._walls(beside))  # no readable folder holds run, so it is invisible without a wall
        self.assertEqual(beside[f'"{run / "snapshot.json"}"'], 'read')
        self.assertIn(run, self._walls(self._linux(cwd=self.root, **kw)))  # cwd holds run, so the wall must stay

    def test_missing_folders_in_a_writable_cwd_give_one_wall(self):
        walls = self._walls(self._linux(cwd=self.root))
        self.assertIn(self.home / 'Library', walls)
        self.assertEqual(len(walls), len(set(walls)))

    def test_codex_program_is_readable_and_nothing_beside_it(self):
        scope = self.home / '.local' / 'lib' / 'node_modules' / '@openai'
        launcher = scope / 'codex' / 'bin' / 'codex.js'
        platform_package = self.home / 'store' / 'codex-linux-x64'
        launcher.parent.mkdir(parents=True)
        platform_package.mkdir(parents=True)
        launcher.write_text('', encoding="utf-8")
        (scope / 'codex-linux-x64').symlink_to(platform_package)  # the pnpm layout
        grants = self._linux(executable=launcher)
        self.assertEqual(grants[f'"{scope / "codex"}"'], 'read')
        self.assertEqual(grants[f'"{platform_package}"'], 'read')
        for closed in (scope, self.home / 'store', self.home / '.local', self.home):
            self.assertNotEqual(grants.get(f'"{closed}"'), 'read')
        self.assertNotIn(self.home / '.local', self._walls(grants))  # a wall here would hide the program
        single = self.home / 'bin' / 'codex'
        self.assertEqual(self._linux(executable=single)[f'"{single}"'], 'read')

    def test_run_route_keeps_its_own_read_set(self):
        grants = self._linux(read_parity=False)
        self.assertEqual(grants[f'"{os.path.realpath("/tmp")}"'], 'read')
        self.assertEqual([k for k in grants if '*' in k], [])

    def test_only_linux_uses_this_shape(self):
        for platform, whole_disk in (('linux', False), ('darwin', True)):
            with mock.patch.object(sys, 'platform', platform):
                body = ' '.join(permission_args(self.cwd, True, home=self.home, read_parity=True))
            self.assertEqual('"/"="read"' in body, whole_disk)
            self.assertEqual('"/**/.env"="none"' in body, whole_disk)
