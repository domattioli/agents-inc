"""Offline Gemini panel projection; optional bounded CLI quota refresh, never inference."""
import datetime
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time


def valid_number(x):
    return type(x) in (int, float) and math.isfinite(x)


def parse_quota(data, now):
    if not isinstance(data, dict) or data.get('status') != 'SUCCESS':
        raise ValueError('quota unavailable')
    group = next(g for g in data['command']['data']['groups'] if g['name'] == 'Gemini Models')
    result = {}
    for bucket in group['buckets']:
        key = {'5h': 'five_hour', 'weekly': 'seven_day'}.get(bucket.get('window'))
        fraction = bucket.get('remaining_fraction')
        if not key or not valid_number(fraction) or not 0 <= fraction <= 1:
            continue
        # An idle or just-reset window may carry no reset_time, or one already past: keep the
        # observed percent and store the reset as unknown (null) instead of dropping the window.
        try:
            reset = datetime.datetime.fromisoformat(bucket['reset_time'].replace('Z', '+00:00')).timestamp()
        except (KeyError, ValueError, TypeError, AttributeError):
            reset = None
        if reset is not None and (not valid_number(reset) or reset <= now):
            reset = None
        result[key] = {'used_percentage': 100 * (1 - fraction), 'resets_at': reset, 'observed_at': now}
    if not result:
        raise ValueError('quota windows unavailable')
    return result


def quota_window(v, now):
    """One stored window, or None. A reset that is missing or already past becomes null; the percent stays."""
    if not isinstance(v, dict) or not valid_number(v.get('observed_at')) or not 0 <= v['observed_at'] <= now:
        return None
    if not valid_number(v.get('used_percentage')) or not 0 <= v['used_percentage'] <= 100:
        return None
    reset = v.get('resets_at')
    if valid_number(reset) and reset <= now:
        return None  # the window ended after it was observed: its percent is no longer true
    return {'used_percentage': v['used_percentage'], 'observed_at': v['observed_at'],
            'resets_at': reset if valid_number(reset) and reset > now else None}


WINDOWS = ('session', 'h5', 'd1', 'd7', 'd28', 'all')


def merge_variants(rows):
    """One row per model and version: add up its effort variants. Unknown stays unknown."""
    def total(values):
        known = [v for v in values if valid_number(v)]
        return sum(known) if known else None
    merged = dict(rows[0])
    merged['tokens'] = total([r.get('tokens') for r in rows])
    for key in WINDOWS:
        cells = [r.get(key) or {} for r in rows]
        merged[key] = {f: total([c.get(f) for c in cells]) for f in ('tokens', 'cost', 'equiv_cost')}
    paces = [r['pace'] for r in rows if isinstance(r.get('pace'), dict)]
    if len(paces) > 1:  # the baseline has to cover the same variants as the cells
        pace = dict(paces[0])
        for f, pick in (('usd_per_day', sum), ('all_cost', sum), ('days', max), ('hist_days', max)):
            known = [p[f] for p in paces if valid_number(p.get(f))]
            pace[f] = pick(known) if known else None
        merged['pace'] = pace
    return merged


# The version is part of the id ("gemini-4-neon-low"); Helium ids carry none ("gemini-helium-high").
GEMINI_ID = re.compile(r'^gemini-(?:(\d+(?:\.\d+)?)-)?(neon|carbon|helium|hydrogen|argon)(?:-|$)')
CLAUDE_ID = re.compile(r'^(claude-[a-z]+-\d+(?:-\d+)?)(?:-|$)')
FILL = ('neon', 'carbon', 'helium', 'hydrogen')  # families that hold an empty slot; Argon needs real usage


def tokens_in(row, window):
    value = (row.get(window) or {}).get('tokens')
    return value if valid_number(value) else 0


def used(row):
    return any(tokens_in(row, w) for w in WINDOWS) or bool(row.get('tokens'))


def panel_rows(rows):
    """One candidate per Gemini family (its newest used version) and per agy-served Claude model, as merged rows
    with a canonical id. Older Gemini versions stay in the totals (gemini_windows) only."""
    gemini, claude = {}, {}
    for row in rows:
        if row.get('backend') not in (None, 'gemini'):
            continue
        model = str(row.get('model', ''))
        found = GEMINI_ID.match(model)
        if found:
            version, family = found.group(1) or '', found.group(2)
            gemini.setdefault(family, {}).setdefault(version, []).append(row)
        elif CLAUDE_ID.match(model):
            claude.setdefault(CLAUDE_ID.match(model).group(1), []).append(row)
    out = []
    for family, versions in gemini.items():
        merged = {v: merge_variants(group) for v, group in versions.items()}
        pool = [v for v in merged if used(merged[v])] or list(merged)
        newest = max(pool, key=lambda v: tuple(int(p) for p in v.split('.') if p))
        out.append(dict(merged[newest], model='gemini-' + (newest + '-' if newest else '') + family))
    out.extend(dict(merge_variants(group), model=name) for name, group in claude.items())
    return out


def project(cache, quota, now):
    candidates = panel_rows(cache.get('gemini_rows') or cache.get('free_top4_d7', []))
    # The same ranking as the other tables: 28-day tokens, then all-time tokens, then id.
    candidates = [c for c in candidates if used(c) or GEMINI_ID.match(c['model']) and GEMINI_ID.match(c['model']).group(2) != 'argon']
    selected = sorted(candidates, key=lambda r: (-tokens_in(r, 'd28'), -tokens_in(r, 'all'), r['model']))[:4]
    shown = {m.group(2) for m in (GEMINI_ID.match(r['model']) for r in selected) if m}
    for family in FILL:
        if len(selected) >= 4:
            break
        if family in shown:
            continue
        # A model never used is a real zero once the collector has Gemini totals. No id, so no version.
        zero = 0 if isinstance(cache.get('gemini_windows'), dict) else None
        empty = {'tokens': zero, 'cost': zero, 'equiv_cost': zero}
        selected.append({'model': 'gemini-' + family, 'tokens': zero, **{key: dict(empty) for key in WINDOWS}})
    # A window with no tokens costs nothing: show 0, not a dash.
    gw = cache.get('gemini_windows') if isinstance(cache.get('gemini_windows'), dict) else {}
    for cell in gw.values():
        if isinstance(cell, dict) and cell.get('tokens') == 0 and cell.get('cost') is None:
            cell['cost'] = 0
    for row in selected:
        for key in WINDOWS:
            cell = row.get(key)
            if isinstance(cell, dict) and cell.get('tokens') == 0 and cell.get('equiv_cost') is None:
                cell['equiv_cost'] = 0
    cache['free_top4_d7'] = selected
    # Σ/$ cover every backend=="gemini" row (collector gemini_windows), not only the 4 visible rows.
    cache.setdefault('provider_windows', {})['free'] = {w: gw[w] for w in ('h5', 'd1', 'd7', 'd28', 'all') if isinstance(gw.get(w), dict)}
    cache['gemini_quota'] = {k: quota_window(v, now) for k, v in quota.items() if k in ('five_hour', 'seven_day') and quota_window(v, now)}
    return cache


def refresh(path):
    import fcntl
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.with_suffix('.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        marker = path.with_suffix('.attempt')
        if marker.exists() and time.time() - marker.stat().st_mtime < 60:
            return
        marker.touch()
        binary = shutil.which('agy')
        if not binary:
            return
        env = {k: os.environ[k] for k in ('HOME','PATH','USER','LOGNAME','LANG','LC_ALL','TMPDIR','SSL_CERT_FILE','SSL_CERT_DIR') if k in os.environ}
        proc = subprocess.Popen([binary,'usage','--json'], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, start_new_session=True)
        try:
            output, _ = proc.communicate(timeout=4)
            if proc.returncode or len(output) > 128000:
                return
            now = time.time()
            fresh = parse_quota(json.loads(output), now)
            try:
                old = json.loads(path.read_text())
            except (OSError, ValueError):
                old = {}
            if isinstance(old, dict):
                old.update(fresh)  # independent windows; old observations retain their age
                fresh = old
            temporary = path.with_name(path.name + '.' + str(os.getpid()))
            temporary.write_text(json.dumps(fresh))
            temporary.replace(path)
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate(timeout=2)


def main():
    path = Path.home()/'.claude/statusline-antigravity-quota.json'
    if '--refresh' in sys.argv:
        try:
            refresh(path)
        except (OSError, ValueError, KeyError, TypeError, StopIteration, subprocess.TimeoutExpired):
            pass  # preserve the last observation; never invent fresh quota
        return
    try:
        quota = json.loads(path.read_text())
        if not isinstance(quota,dict):
            quota = {}
    except (OSError, ValueError):
        quota = {}
    try:
        cache = json.load(sys.stdin)
    except ValueError:
        cache = {}
    if not isinstance(cache, dict):
        cache = {}
    print(json.dumps(project(cache, quota, time.time())))


if __name__ == '__main__':
    main()
