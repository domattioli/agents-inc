#!/usr/bin/env python3
"""
Ingest Claude, delegated, and native guest usage into a single SQLite database.
Incremental & idempotent via (mtime, size) tracking on source files.

Sources:
  A) ~/.claude/projects/**/*.jsonl — Claude API transcripts (backend='claude')
  B) ~/.codex-bridge/usage.jsonl — Delegated usage
  C) ~/.local/state/agents-inc/native-runs/**/events.jsonl — Native guest steps
  D) ~/.codex/sessions, ~/.codex/archived_sessions — Codex rollouts, only with --codex, into table codex_usage.
     The status line reads Codex from the thread store, so these rows stay out of `usage`; usage_sync.py sends them.

Schema: usage(uid, ts, day, backend, model, input/output/cache_read/cache_write/reasoning tokens)
CLI: python3 usage_db.py [--rebuild] [--db PATH]
"""
import sqlite3
import json
import glob
import os
import sys
import hashlib
import argparse
from datetime import datetime, timezone
from pathlib import Path

def get_db_path(custom_path=None):
    """Return path to usage.db, creating ~/.codex-bridge if needed."""
    if custom_path:
        return custom_path
    db_dir = Path.home() / '.codex-bridge'
    db_dir.mkdir(exist_ok=True, mode=0o700)
    return str(db_dir / 'usage.db')

def init_db(db_path):
    """Create schema if not exists."""
    conn = sqlite3.connect(db_path)
    conn.execute('''
        CREATE TABLE IF NOT EXISTS usage(
            uid TEXT PRIMARY KEY,
            ts TEXT NOT NULL,
            day TEXT NOT NULL,
            backend TEXT NOT NULL,
            model TEXT,
            input_tokens INTEGER DEFAULT 0,
            output_tokens INTEGER DEFAULT 0,
            cache_read INTEGER DEFAULT 0,
            cache_write INTEGER DEFAULT 0,
            reasoning INTEGER DEFAULT 0
        )
    ''')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_day ON usage(day)')
    conn.execute('CREATE INDEX IF NOT EXISTS ix_model ON usage(backend,model)')
    conn.execute('''
        CREATE TABLE IF NOT EXISTS ingest_state(
            path TEXT PRIMARY KEY,
            mtime REAL,
            size INTEGER
        )
    ''')
    conn.commit()
    conn.close()

def rebuild_db(db_path):
    """Drop all tables and rebuild."""
    if os.path.exists(db_path):
        os.remove(db_path)
    init_db(db_path)

def ingest_claude_transcripts(db_path):
    """Load Claude transcripts, dedupe by message.id, return count of new rows."""
    pattern = os.path.expanduser('~/.claude/projects/**/*.jsonl')
    conn = sqlite3.connect(db_path)
    conn.execute('PRAGMA journal_mode=WAL')
    count_new = 0

    for filepath in sorted(glob.glob(pattern, recursive=True)):
        try:
            stat = os.stat(filepath)
            mtime = stat.st_mtime
            size = stat.st_size

            # Check if already ingested
            row = conn.execute(
                'SELECT mtime, size FROM ingest_state WHERE path = ?',
                (filepath,)
            ).fetchone()
            if row and row[0] == mtime and row[1] == size:
                continue  # Already ingested, skip

            # Read and ingest
            with open(filepath, 'r') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                        if 'message' not in obj:
                            continue
                        msg = obj['message']
                        if 'usage' not in msg:
                            continue

                        ts_str = obj.get('timestamp', '')
                        model = msg.get('model')
                        usage = msg.get('usage', {})
                        message_id = msg.get('id')

                        # Skip synthetic or empty models
                        if not model or model == '<synthetic>' or model == '' or not usage:
                            continue

                        # Parse timestamp in UTC, convert to local time for day bucketing
                        try:
                            ts = datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
                            ts_iso = ts.isoformat()
                            # Convert UTC to local timezone to get the local calendar day
                            ts_local = ts.astimezone()
                            day = ts_local.date().isoformat()
                        except (ValueError, AttributeError):
                            continue

                        # Dedupe by message_id
                        if message_id:
                            uid = message_id
                        else:
                            # Fallback uid if no message_id
                            uid = hashlib.sha1(f"{ts_iso}|claude|{model}|{usage}".encode(), usedforsecurity=False).hexdigest()  # nosec B324 — non-security dedup uid

                        input_tok = usage.get('input_tokens', 0)
                        output_tok = usage.get('output_tokens', 0)
                        cache_read = usage.get('cache_read_input_tokens', 0)
                        cache_write = usage.get('cache_creation_input_tokens', 0)

                        # One message spans several lines and an early line can be a streaming partial: the
                        # larger output count wins, so two machines that read the same message agree.
                        cursor = conn.execute('''
                            INSERT INTO usage
                            (uid, ts, day, backend, model, input_tokens, output_tokens, cache_read, cache_write)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(uid) DO UPDATE SET output_tokens = excluded.output_tokens
                            WHERE excluded.output_tokens > usage.output_tokens
                        ''', (uid, ts_iso, day, 'claude', model, input_tok, output_tok, cache_read, cache_write))
                        count_new += cursor.rowcount
                    except (json.JSONDecodeError, KeyError, ValueError, TypeError, AttributeError, sqlite3.InterfaceError, sqlite3.ProgrammingError):
                        continue

            # Update ingest state
            conn.execute(
                'INSERT OR REPLACE INTO ingest_state (path, mtime, size) VALUES (?, ?, ?)',
                (filepath, mtime, size)
            )
            conn.commit()

        except (IOError, OSError):
            continue

    conn.close()
    return count_new

def ingest_delegated_usage(db_path):
    """Load ~/.codex-bridge/usage.jsonl, return count of new rows."""
    path = os.path.expanduser('~/.codex-bridge/usage.jsonl')
    if not os.path.exists(path):
        return 0

    conn = sqlite3.connect(db_path)
    conn.execute('PRAGMA journal_mode=WAL')
    count_new = 0

    try:
        stat = os.stat(path)
        mtime = stat.st_mtime
        size = stat.st_size

        # Check if already fully ingested
        row = conn.execute(
            'SELECT mtime, size FROM ingest_state WHERE path = ?',
            (path,)
        ).fetchone()
        if row and row[0] == mtime and row[1] == size:
            conn.close()
            return 0

        # Read and ingest
        with open(path, 'r') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                    ts_str = obj.get('ts')
                    backend = obj.get('backend')
                    model = obj.get('model')
                    input_tokens = obj.get('input_tokens', 0)
                    output_tokens = obj.get('output_tokens', 0)
                    reasoning_tokens = obj.get('reasoning_tokens', 0)

                    # Skip if no ts or backend
                    if not ts_str or not backend:
                        continue

                    # Skip if model is empty string (but allow null)
                    if model == '':
                        continue

                    try:
                        ts = datetime.fromisoformat(ts_str.replace('Z', '+00:00'))
                        ts_iso = ts.isoformat()
                        # Convert UTC to local timezone to get the local calendar day
                        ts_local = ts.astimezone()
                        day = ts_local.date().isoformat()
                    except (ValueError, AttributeError):
                        continue

                    # Generate uid: sha1(ts|backend|model|in|out)
                    uid = hashlib.sha1(
                        f"{ts_iso}|{backend}|{model}|{input_tokens}|{output_tokens}".encode(), usedforsecurity=False  # nosec B324 — non-security dedup uid
                    ).hexdigest()

                    cursor = conn.execute('''
                        INSERT OR IGNORE INTO usage
                        (uid, ts, day, backend, model, input_tokens, output_tokens, reasoning)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (uid, ts_iso, day, backend, model, input_tokens, output_tokens, reasoning_tokens))
                    count_new += cursor.rowcount
                except (json.JSONDecodeError, KeyError, ValueError, TypeError, AttributeError, sqlite3.InterfaceError, sqlite3.ProgrammingError):
                    continue

        # Update ingest state
        conn.execute(
            'INSERT OR REPLACE INTO ingest_state (path, mtime, size) VALUES (?, ?, ?)',
            (path, mtime, size)
        )
        conn.commit()

    except (IOError, OSError):
        pass

    conn.close()
    return count_new

def ingest_native_usage(db_path):
    """Ingest each guest step once; run.end totals repeat the same usage."""
    pattern = os.path.expanduser('~/.local/state/agents-inc/native-runs/*/*/*/events.jsonl')
    conn = sqlite3.connect(db_path)
    count = 0
    for path in sorted(glob.glob(pattern)):
        try:
            stat = os.stat(path)
            state = conn.execute('SELECT mtime, size FROM ingest_state WHERE path = ?', (path,)).fetchone()
            if state == (stat.st_mtime, stat.st_size):
                continue
            backend = model = None
            with open(path, encoding='utf-8') as stream:
                for index, line in enumerate(stream):
                    try:
                        envelope = json.loads(line)
                        event = envelope['event']
                        if event.get('type') == 'run.start':
                            backend, model = event.get('provider'), event.get('slug')
                        elif event.get('type') == 'step' and backend in ('gemini', 'mistral', 'openrouter') and model:
                            usage = event.get('usage')
                            if not isinstance(usage, dict):
                                continue
                            ts = datetime.fromisoformat(envelope['ts'].replace('Z', '+00:00'))
                            total = int(usage.get('input_tokens') or 0)
                            cached = int(usage.get('cached_input_tokens') or 0)
                            output = int(usage.get('output_tokens') or 0)
                            if min(total, cached, output) < 0 or cached > total:
                                continue
                            uid = 'native:' + hashlib.sha256(f'{path}|{index}'.encode()).hexdigest()
                            cursor = conn.execute(
                                'INSERT OR IGNORE INTO usage (uid, ts, day, backend, model, input_tokens, output_tokens, cache_read) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                                (uid, ts.isoformat(), ts.astimezone().date().isoformat(), backend, model, total - cached, output, cached))
                            count += cursor.rowcount
                    except (ValueError, TypeError, KeyError, AttributeError):
                        continue
            conn.execute('INSERT OR REPLACE INTO ingest_state (path, mtime, size) VALUES (?, ?, ?)',
                         (path, stat.st_mtime, stat.st_size))
            conn.commit()
        except OSError:
            continue
    conn.close()
    return count

CODEX_KEYS = ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_output_tokens", "total_tokens", "cache_write_input_tokens")


def init_codex_table(conn):
    conn.execute('''
        CREATE TABLE IF NOT EXISTS codex_usage(
            uid TEXT PRIMARY KEY, ts TEXT NOT NULL, day TEXT NOT NULL, backend TEXT NOT NULL, model TEXT,
            input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
            cache_read INTEGER DEFAULT 0, cache_write INTEGER DEFAULT 0, reasoning INTEGER DEFAULT 0)
    ''')
    conn.execute('CREATE TABLE IF NOT EXISTS codex_forks(thread TEXT PRIMARY KEY, parent TEXT NOT NULL)')


def _codex_counts(usage):
    return tuple(max(0, int(usage.get(k) or 0)) for k in CODEX_KEYS) if isinstance(usage, dict) else None


def codex_rollout_rows(path, inherited):
    """Rows of one Codex rollout: the step between two cumulative token_count totals.
    A repeated total is a step of 0 and is dropped. A forked rollout starts with a copy of its parent's events;
    inherited(thread, parent, mark) tells whether an ancestor already holds that total, and such an event only
    moves the baseline."""
    thread = parent = model = None
    previous = (0,) * len(CODEX_KEYS)
    rows = []
    with open(path, encoding='utf-8', errors='replace') as stream:
        for line in stream:
            if not any(k in line for k in ('"session_meta"', '"turn_context"', '"token_count"')):
                continue
            try:
                record = json.loads(line)
                payload = record.get('payload') or {}
                if record.get('type') == 'session_meta':
                    if thread is None:  # a fork repeats its parent's session_meta further down
                        thread = str(payload.get('id') or '') or None
                        parent = payload.get('forked_from_id') or payload.get('parent_thread_id') or None
                    continue
                if record.get('type') == 'turn_context':
                    model = payload.get('model') or model
                    continue
                if payload.get('type') != 'token_count':
                    continue
                info = payload.get('info') or {}
                total = _codex_counts(info.get('total_token_usage'))
                if total is None:
                    continue
                ts = datetime.fromisoformat(str(record.get('timestamp')).replace('Z', '+00:00'))
            except (ValueError, TypeError, AttributeError):
                continue
            mark = hashlib.sha256('|'.join(map(str, total[:5])).encode()).hexdigest()[:20]
            if parent and inherited(thread, parent, mark):
                previous = total
                continue
            if total[4] < previous[4]:  # the counter restarted: only the last call is known to be new
                step = _codex_counts(info.get('last_token_usage')) or total
            else:
                step = tuple(max(0, a - b) for a, b in zip(total, previous))
            previous = total
            cached = min(step[1], step[0])  # Codex counts cache reads and cache writes inside input
            written = min(step[5], step[0] - cached)
            if step[0] + step[2] <= 0:
                continue
            name = thread or hashlib.sha256(os.path.basename(path).encode()).hexdigest()[:20]
            rows.append((f'codex:{name}:{mark}', ts.isoformat(), ts.astimezone().date().isoformat(), 'codex', model,
                         step[0] - cached - written, step[2], cached, written, step[3]))
    return rows


def ingest_codex_rollouts(db_path, home=None):
    """Load Codex rollouts into codex_usage. Oldest first, so a parent is read before its forks."""
    root = Path(home) if home else Path.home() / '.codex'
    files = [str(p) for p in root.glob('sessions/**/*.jsonl')] + [str(p) for p in root.glob('archived_sessions/*.jsonl')]
    conn = sqlite3.connect(db_path)
    init_codex_table(conn)
    count = 0
    def inherited(thread, parent, mark):
        conn.execute('INSERT OR REPLACE INTO codex_forks VALUES (?, ?)', (thread, parent))
        for _ in range(20):
            if conn.execute('SELECT 1 FROM codex_usage WHERE uid = ?', (f'codex:{parent}:{mark}',)).fetchone():
                return True
            up = conn.execute('SELECT parent FROM codex_forks WHERE thread = ?', (parent,)).fetchone()
            if not up:
                return False
            parent = up[0]
        return False
    for path in sorted(files, key=os.path.basename):  # rollout-<date>-<id>.jsonl
        try:
            stat = os.stat(path)
            key = 'codex-rollout:' + path
            if conn.execute('SELECT mtime, size FROM ingest_state WHERE path = ?', (key,)).fetchone() == (stat.st_mtime, stat.st_size):
                continue
            for row in codex_rollout_rows(path, inherited):
                count += conn.execute('INSERT OR IGNORE INTO codex_usage VALUES (?,?,?,?,?,?,?,?,?,?)', row).rowcount
            conn.execute('INSERT OR REPLACE INTO ingest_state (path, mtime, size) VALUES (?, ?, ?)', (key, stat.st_mtime, stat.st_size))
            conn.commit()
        except OSError:
            continue
    conn.close()
    return count


def main():
    parser = argparse.ArgumentParser(description='Ingest usage data into SQLite')
    parser.add_argument('--rebuild', action='store_true', help='Drop and rebuild DB')
    parser.add_argument('--db', help='Custom DB path')
    parser.add_argument('--codex', action='store_true', help='Also read Codex rollouts into codex_usage')
    args = parser.parse_args()

    db_path = get_db_path(args.db)

    if args.rebuild:
        rebuild_db(db_path)
    else:
        init_db(db_path)

    # Ingest all sources
    count_claude = ingest_claude_transcripts(db_path)
    count_delegated = ingest_delegated_usage(db_path)
    count_new = count_claude + count_delegated + ingest_native_usage(db_path)
    if args.codex:
        count_new += ingest_codex_rollouts(db_path)

    # Count total rows and files
    conn = sqlite3.connect(db_path)
    total_rows = conn.execute('SELECT COUNT(*) FROM usage').fetchone()[0]
    total_files = conn.execute('SELECT COUNT(*) FROM ingest_state').fetchone()[0]
    conn.close()

    print(f"ingested {count_new} new rows, {total_files} files scanned, total rows {total_rows}")

if __name__ == '__main__':
    main()
