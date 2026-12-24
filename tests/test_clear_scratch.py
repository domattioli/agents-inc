import json
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts.clear_scratch import main, plan

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'clear_scratch.py'


class ClearScratchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root = self.base / 'scratch'
        self.root.mkdir()
        self.env = os.environ.copy()
        self.env.update(HOME=str(self.base), GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_SYSTEM=os.devnull, GIT_TERMINAL_PROMPT='0',
                        GIT_CONFIG_NOSYSTEM='1')
        env_patch = patch.dict(os.environ, self.env, clear=True)
        env_patch.start()
        self.addCleanup(env_patch.stop)

    def git(self, directory, *args):
        return subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', *args],
                              cwd=directory, env=self.env, check=True, capture_output=True, text=True, encoding="utf-8")

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), '--repo', str(self.base), '--root', str(self.root), *args],
                              cwd=self.base, env=self.env, capture_output=True, text=True, check=True, encoding="utf-8")

    def old(self, path):
        timestamp = time.time() - 10 * 86400
        nofollow = {'follow_symlinks': False} if os.utime in os.supports_follow_symlinks else {}
        if path.is_dir() and not path.is_symlink():
            for directory, dirs, files in os.walk(path, followlinks=False):
                for name in dirs + files:
                    try:
                        os.utime(Path(directory) / name, (timestamp, timestamp), **nofollow)
                    except FileNotFoundError:
                        continue  # git can delete its own temp files between os.walk and utime
        os.utime(path, (timestamp, timestamp), **nofollow)

    def repo(self):
        repo = self.root / 'outer' / 'repo'
        repo.mkdir(parents=True)
        self.git(repo, 'init')
        (repo / 'tracked').write_text('initial', encoding="utf-8")
        self.git(repo, 'add', 'tracked')
        self.git(repo, 'commit', '-m', 'initial')
        return repo

    def verdict(self):
        return plan(self.root, 7, [])[0]

    def test_dry_run_then_delete(self):
        file = self.root / 'old'
        file.write_text('x', encoding="utf-8")
        self.old(file)
        data = json.loads(self.run_script('--json').stdout)
        self.assertEqual(data['entries'][0]['verdict'], 'DELETE')
        self.assertTrue(file.exists())
        self.assertIn('Deleted: old', self.run_script('--delete').stdout)
        self.assertFalse(file.exists())

    def test_nested_recent_file(self):
        folder = self.root / 'folder'
        folder.mkdir()
        (folder / 'old').write_text('old', encoding="utf-8")
        self.old(folder)
        (folder / 'new').write_text('new', encoding="utf-8")
        self.assertEqual(self.verdict()['verdict'], 'KEEP')

    def test_unreadable_file_refused_and_not_deleted(self):
        folder = self.root / 'folder'
        folder.mkdir()
        file = folder / 'unreadable'
        file.write_text('data', encoding="utf-8")
        self.old(folder)
        original_lstat = Path.lstat

        def failing_lstat(path, *args, **kwargs):
            if path == file:
                raise PermissionError('unreadable')
            return original_lstat(path, *args, **kwargs)

        with patch.object(Path, 'lstat', failing_lstat), \
                patch('sys.argv', [str(SCRIPT), '--repo', str(self.base), '--root', str(self.root),
                                   '--delete', '--json']), \
                patch('scripts.clear_scratch.git_check', return_value=('', True)), \
                patch('sys.stdout', new_callable=io.StringIO) as output:
            self.assertEqual(main(), 0)
        entry = json.loads(output.getvalue())['entries'][0]
        self.assertEqual(entry['verdict'], 'REFUSE')
        self.assertEqual(entry['reason'], 'unreadable:folder/unreadable')
        self.assertTrue(file.exists())

    def test_keep_list(self):
        file = self.root / 'bench-one'
        file.touch()
        self.old(file)
        keep = self.base / 'keep'
        keep.write_text('# comment\n\nbench-*\n', encoding="utf-8")
        result = json.loads(self.run_script('--keep-file', str(keep), '--delete', '--json').stdout)
        self.assertEqual(result['entries'][0]['reason'], 'keep-list:bench-*')
        self.assertTrue(file.exists())

    def test_runs_individually(self):
        parent = self.root / 'agents-inc-runs'
        parent.mkdir()
        old = parent / 'old'
        recent = parent / 'recent'
        old.mkdir()
        recent.mkdir()
        self.old(old)
        self.run_script('--delete')
        self.assertFalse(old.exists())
        self.assertTrue(recent.exists())
        self.assertTrue(parent.exists())

    def test_git_uncommitted(self):
        repo = self.repo()
        (repo / 'untracked').write_text('work', encoding="utf-8")
        self.old(repo.parent)
        item = self.verdict()
        self.assertEqual(item['verdict'], 'REFUSE')
        self.assertIn('repo:status', item['reason'])

    def test_git_stash(self):
        repo = self.repo()
        (repo / 'tracked').write_text('changed', encoding="utf-8")
        self.git(repo, 'stash')
        self.old(repo.parent)
        item = self.verdict()
        self.assertEqual(item['verdict'], 'REFUSE')
        self.assertIn('repo:stash', item['reason'])

    def test_git_unpushed(self):
        repo = self.repo()
        self.old(repo.parent)
        item = self.verdict()
        self.assertEqual(item['verdict'], 'REFUSE')
        self.assertIn('repo:unpushed', item['reason'])

    def test_git_pushed_clean(self):
        repo = self.repo()
        remote = self.base / 'remote.git'
        self.git(self.base, 'init', '--bare', str(remote))
        self.git(repo, 'remote', 'add', 'origin', str(remote))
        self.git(repo, 'push', 'origin', 'HEAD:refs/heads/main')
        self.old(repo.parent)
        self.assertEqual(self.verdict()['verdict'], 'DELETE')

    @unittest.skipIf(os.name == "nt", "symlink creation needs privileges and utime cannot age a link on Windows")
    def test_symlink_unlinked(self):
        target = self.base / 'target'
        target.mkdir()
        (target / 'safe').write_text('safe', encoding="utf-8")
        link = self.root / 'link'
        link.symlink_to(target, target_is_directory=True)
        self.old(link)
        self.run_script('--delete')
        self.assertFalse(link.is_symlink())
        self.assertTrue((target / 'safe').exists())

    def test_missing_root(self):
        self.root.rmdir()
        self.assertIn('Root missing', self.run_script().stdout)


if __name__ == '__main__':
    unittest.main()
