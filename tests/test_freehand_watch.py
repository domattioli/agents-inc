import json
import os
import tempfile
import unittest
from pathlib import Path
from agents_inc.install.freehand_watch import inventory, read_metadata


@unittest.skipIf(os.name == "nt", "Freehand watch uses O_NOFOLLOW; POSIX-only (process groups, shebang scripts); Windows port tracked in #138")
class WatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        # macOS /var is a symlink; use the physical temp root.
        self.root = Path(self.tmp.name).resolve()
        self.addCleanup(self.tmp.cleanup)

    def write_run(self, **kw):
        p = self.root / 'one'
        p.mkdir(exist_ok=True)
        (p / 'run.json').write_text(json.dumps(kw), encoding="utf-8")
        return p

    def test_allowlist(self):
        self.write_run(run_id='one', model='terra', rc=0, outcome='red', prompt='SECRET', response='SECRET')
        rows = inventory([self.root])
        self.assertEqual(rows[0]['state'], 'finished')
        self.assertEqual(rows[0]['verification'], 'red')
        self.assertNotIn('SECRET', json.dumps(rows))

    def test_unknown_is_not_running(self):
        self.write_run(run_id='one', delegate_pgid=123)
        self.assertEqual(inventory([self.root])[0]['state'], 'unknown')

    def test_symlink_refused(self):
        p = self.write_run(run_id='one')
        (self.root / 'linked.json').symlink_to(p / 'run.json')
        self.assertIsNone(read_metadata(self.root / 'linked.json'))

    def test_bad_json(self):
        (self.root / 'run.json').write_text('{', encoding="utf-8")
        self.assertEqual(inventory([self.root]), [])

    def test_controls_removed(self):
        self.write_run(run_id='one\n\x1b', model='x')
        self.assertEqual(inventory([self.root])[0]['run_id'], 'one')

    def test_dedup(self):
        self.write_run(run_id='one')
        self.assertEqual(len(inventory([self.root, self.root])), 1)
