"""Offline Gemini panel projection; optional bounded CLI quota refresh, never inference."""
import datetime
import json
import math
import os
from pathlib import Path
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
    """One row per family: add up its -low/-medium/-high variants. Unknown stays unknown."""
    def total(values):
        known = [v for v in values if valid_number(v)]
        return sum(known) if known else None
    merged = dict(rows[0])
    merged['tokens'] = total([r.get('tokens') for r in rows])
    for key in WINDOWS:
        cells = [r.get(key) or {} for r in rows]
        merged[key] = {f: total([c.get(f) for c in cells]) for f in ('tokens', 'cost', 'equiv_cost')}
    return merged


def project(cache, quota, now):
    rows = cache.get('gemini_rows') or cache.get('free_top4_d7', [])
    selected = []
    for family in ('neon', 'carbon', 'hydrogen', 'argon'):
        found = [row for row in rows if str(row.get('model', '')).startswith('gemini-4-' + family + '-')]
        if found:
            selected.append(merge_variants(found))
        else:
            # Argon is a display-only unavailable marker, NEVER a callable model ID.
            model = 'argon-unavailable' if family == 'argon' else 'gemini-4-' + family + '-medium'
            # A model never used is a real zero once the collector has Gemini totals; Argon stays unknown.
            zero = 0 if family != 'argon' and isinstance(cache.get('gemini_windows'), dict) else None
            empty = {'tokens': zero, 'cost': zero, 'equiv_cost': zero}
            selected.append({'model': model, 'tokens': zero, **{key: dict(empty) for key in WINDOWS}})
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
