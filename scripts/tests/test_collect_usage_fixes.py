"""Collector fixes T5-T8. Place at scripts/tests/test_collect_usage_fixes.py (reuses fixtures).
Run: python3 -m pytest -q tests/test_collect_usage_fixes.py   (pytest is NOT installed on this Mac: pip install pytest first)
Every test is written to fail on the current code."""
import json
import os
import sqlite3
import time
import datetime as dt

from test_collect_usage import run_collector, temp_dir, usage_db, prices_file, codex_dir, config_file  # noqa: F401


def iso(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()


def add_rows(db, rows):
    con = sqlite3.connect(db)
    for uid, ts, backend, model, i in rows:
        day = dt.datetime.fromtimestamp(ts).strftime('%Y-%m-%d')
        con.execute("INSERT INTO usage(uid,ts,day,backend,model,input_tokens,output_tokens,cache_read,cache_write,reasoning)"
                    " VALUES (?,?,?,?,?,?,0,0,0,0)", (uid, iso(ts), day, backend, model, i))
    con.commit(); con.close()


def run(temp_dir, config_file, *extra):
    out = temp_dir / 'out.json'
    r = run_collector(['--session-id', 's', '--config', str(config_file), '--out', str(out), '--force', *extra])
    assert r.returncode == 0, r.stderr
    return json.loads(out.read_text())


def rollout(codex_dir, name, ts, primary, secondary, mtime=None):
    p = codex_dir / 'sessions' / 'a' / 'b' / 'c' / name
    rl = {'limit_id': 'codex', 'primary': primary, 'secondary': secondary}
    p.write_text(json.dumps({'timestamp': iso(ts), 'type': 'event_msg', 'payload': {'type': 'token_count', 'rate_limits': rl}}) + '\n')
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


# T5: every gemini variant reaches the panel; non-gemini backends excluded; no LIMIT 4 before grouping.
def test_free_rows_all_gemini_variants(temp_dir, config_file, usage_db):
    now = time.time()
    add_rows(usage_db, [(f'g{k}', now - 60, 'gemini', f'gemini-4-{f}-{v}', 10)
                        for k, (f, v) in enumerate([('neon', 'low'), ('neon', 'high'), ('carbon', 'low'),
                                                    ('carbon', 'medium'), ('hydrogen', 'low')])]
             + [('mx', now - 60, 'mistral', 'mistral-large', 10**9)])
    data = run(temp_dir, config_file)
    models = {r['model'] for r in data['free_top4_d7']}
    assert {'gemini-4-hydrogen-low', 'gemini-4-neon-low', 'gemini-4-neon-high'} <= models
    assert 'mistral-large' not in models


# agy-served Claude (backend gemini) is Gemini-table usage: no native Claude cell, total or dollar figure may move.
def test_agy_claude_stays_out_of_the_claude_figures(temp_dir, config_file, usage_db, codex_dir):
    now = time.time()
    add_rows(usage_db, [('n1', now - 60, 'claude', 'claude-opus-5-5', 100)])
    arg = ('--claude-h5-resets-at', str(now + 3600), '--session-start', str(int(now - 600)))
    before = run(temp_dir, config_file, *arg)
    add_rows(usage_db, [('antigravity:a', now - 30, 'gemini', 'claude-opus-5-5-low', 7000),
                        ('antigravity:b', now - 30, 'gemini', 'claude-sonnet-5-5', 500),
                        ('antigravity:c', now - 30, 'gemini', 'gemini-helium-high', 30)])
    after = run(temp_dir, config_file, *arg)
    for key in ('claude_today', 'claude_h5', 'claude_d7', 'claude_all'):
        assert before.get(key) == after.get(key), key
    assert before['provider_windows']['claude'] == after['provider_windows']['claude']
    for model, cells in before['models'].items():
        if model.startswith('claude-'):
            assert {w: cells[w] for w in ('h5', 'd1', 'd7', 'd28', 'all', 'pace')} == {w: after['models'][model][w] for w in ('h5', 'd1', 'd7', 'd28', 'all', 'pace')}, model
    rows = {r['model']: r for r in after['gemini_rows']}
    assert set(rows) == {'claude-opus-5-5-low', 'claude-sonnet-5-5', 'gemini-helium-high'}
    for window in ('all', 'session'):
        assert after['gemini_windows'][window]['tokens'] - before['gemini_windows'][window]['tokens'] == 7530, window
    # priced as Opus despite the effort suffix, not at the free-tier estimate
    price = after['models']['claude-opus-5-5']['all']['cost'] / 100
    assert abs(rows['claude-opus-5-5-low']['all']['equiv_cost'] - 7000 * price) < 1e-9


# T6: a codex-backend row carrying a Claude model id must not change the Claude 5H cell (shared h5_models_data).
def test_codex_rows_do_not_leak_into_claude_h5(temp_dir, config_file, usage_db, codex_dir):
    now = time.time()
    rollout(codex_dir, 'live.jsonl', now - 10, {'used_percent': 5, 'resets_at': iso(now + 3600)},
            {'used_percent': 5, 'resets_at': iso(now + 86400)}, mtime=now + 5)
    claude = 'claude-haiku-4-5'
    arg = ('--claude-h5-resets-at', str(now + 3600))
    before = run(temp_dir, config_file, *arg)['models'].get(claude, {}).get('h5', {}).get('tokens')
    add_rows(usage_db, [('cx', now - 60, 'codex', claude, 7777)])
    after = run(temp_dir, config_file, *arg)['models'].get(claude, {}).get('h5', {}).get('tokens')
    assert before == after, (before, after)


# T7: two raw aliases of one Codex model: lifetime cost counted once (equal to one alias holding all tokens).
def _threads(temp_dir, config_file, rows):
    st = temp_dir / 'state_5.sqlite'
    if st.exists():
        st.unlink()
    con = sqlite3.connect(st)
    con.execute("CREATE TABLE threads(id TEXT, model TEXT, created_at INTEGER, updated_at INTEGER, tokens_used INTEGER, rollout_path TEXT, cwd TEXT, title TEXT)")
    now = int(time.time())
    for i, (model, tok) in enumerate(rows):
        con.execute("INSERT INTO threads VALUES(?,?,?,?,?,'','/x','')", (str(i), model, now - 100, now, tok))
    con.commit(); con.close()
    cfg = json.loads(config_file.read_text()); cfg['codex_state_db'] = str(st); config_file.write_text(json.dumps(cfg))
    return run(temp_dir, config_file)['openai_all']['cost']


def test_codex_alias_cost_once(temp_dir, config_file):
    single = _threads(temp_dir, config_file, [('gpt-5.6-sol', 2_000_000)])
    split = _threads(temp_dir, config_file, [('gpt-5.6-sol', 1_000_000), ('gpt-5.6-sol-20261101', 1_000_000)])
    assert single and abs(split - single) < 1e-6, (single, split)


# T8a: newest observation by timestamp wins, not newest file mtime.
def test_codex_quota_newest_observation(temp_dir, config_file, codex_dir):
    now = time.time()
    rollout(codex_dir, 'new_obs.jsonl', now - 10, {'used_percent': 44, 'resets_at': iso(now + 3600)}, {'used_percent': 1, 'resets_at': iso(now + 9e4)}, mtime=now - 50)
    rollout(codex_dir, 'old_obs.jsonl', now - 900, {'used_percent': 11, 'resets_at': iso(now + 3600)}, {'used_percent': 1, 'resets_at': iso(now + 9e4)}, mtime=now)
    assert run(temp_dir, config_file)['codex']['h5']['used_pct'] == 44


# T8b: secondary null keeps primary.
def test_codex_quota_secondary_null(temp_dir, config_file, codex_dir):
    now = time.time()
    rollout(codex_dir, 'only_primary.jsonl', now - 10, {'used_percent': 33, 'resets_at': iso(now + 3600)}, None, mtime=now + 5)
    c = run(temp_dir, config_file)['codex']
    assert c['h5']['used_pct'] == 33 and c['d7']['used_pct'] is None
