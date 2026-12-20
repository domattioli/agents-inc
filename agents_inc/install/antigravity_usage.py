"""Opt-in metadata-only Antigravity usage recording for the local statusline."""
import contextlib
import datetime
import hashlib
import math
from pathlib import Path
import sqlite3
import time


def record(result, home=None, observed_at=None):
    if result.get('provider') != 'antigravity' or result.get('status') != 'returned':
        raise ValueError('only returned Antigravity usage can be recorded')
    model, identity, usage = result.get('model'), result.get('conversation_id'), result.get('usage')
    if not isinstance(model, str) or not model.startswith('gemini-4-') or not isinstance(identity, str) or not identity:
        raise ValueError('missing model or conversation identity')
    if not isinstance(usage, dict):
        return False
    inp, out = usage.get('input_tokens'), usage.get('output_tokens')
    if any(type(n) is not int or n < 0 for n in (inp, out)):
        return False  # unknown is not zero
    cached = usage.get('cache_read_tokens')
    if cached is not None and (type(cached) is not int or not 0 <= cached <= inp):
        raise ValueError('invalid cached input usage')
    at = time.time() if observed_at is None else observed_at
    if type(at) not in (int, float) or not math.isfinite(at) or not 0 < at <= time.time():
        raise ValueError('invalid observation time')
    stamp = datetime.datetime.fromtimestamp(at, datetime.timezone.utc)
    path = (Path.home() if home is None else Path(home)) / '.codex-bridge/usage.db'
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError('refusing symlinked usage database')
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with contextlib.closing(sqlite3.connect(path, timeout=2)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS usage (
            uid TEXT PRIMARY KEY, ts TEXT NOT NULL, day TEXT NOT NULL,
            backend TEXT NOT NULL, model TEXT, input_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0, cache_read INTEGER DEFAULT 0,
            cache_write INTEGER DEFAULT 0, reasoning INTEGER DEFAULT 0)''')
        uid = 'antigravity:' + hashlib.sha256((identity + ':' + model).encode()).hexdigest()
        cursor = db.execute('''INSERT OR IGNORE INTO usage
            (uid,ts,day,backend,model,input_tokens,output_tokens,cache_read)
            VALUES (?,?,?,?,?,?,?,?)''', (uid, stamp.isoformat(), stamp.astimezone().date().isoformat(),
            'gemini', model, inp - (cached or 0), out, cached))
        return cursor.rowcount == 1
