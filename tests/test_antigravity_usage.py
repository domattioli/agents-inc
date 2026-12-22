import contextlib
import tempfile
import sqlite3
import unittest
from pathlib import Path
from agents_inc.install.antigravity_usage import record

class UsageTests(unittest.TestCase):
    def test_metadata_only_idempotent_cache_counted_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            result={'provider':'antigravity','status':'returned','conversation_id':'id','model':'gemini-4-neon-medium','response':'PRIVATE REPLY','usage':{'input_tokens':100,'cache_read_tokens':80,'output_tokens':10}}
            self.assertTrue(record(result,Path(tmp),100))
            self.assertFalse(record(result,Path(tmp),200))
            with contextlib.closing(sqlite3.connect(Path(tmp)/'.codex-bridge/usage.db')) as db:
                row=db.execute('SELECT input_tokens,cache_read,output_tokens FROM usage').fetchone()
                self.assertEqual(row,(20,80,10))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM usage').fetchone()[0],1)
            self.assertNotIn(b'PRIVATE REPLY',(Path(tmp)/'.codex-bridge/usage.db').read_bytes())
    def test_unknown_usage_not_fake_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            result={'provider':'antigravity','status':'returned','conversation_id':'id','model':'gemini-4-neon-medium','usage':{'input_tokens':None,'output_tokens':10}}
            self.assertFalse(record(result,Path(tmp)))
            self.assertFalse((Path(tmp)/'.codex-bridge/usage.db').exists())
