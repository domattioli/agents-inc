"""Independent observed quota windows; rendering never refreshes identical evidence."""
import json
import math
import os
from pathlib import Path
import sys
import time

WINDOWS = ('five_hour', 'seven_day')


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def merge(previous, payload, now):
    result = {}
    rates = payload.get('rate_limits', {})
    if not isinstance(rates, dict):
        rates = {}
    for key in WINDOWS:
        old = previous.get(key)
        fresh = rates.get(key)
        if isinstance(fresh, dict):
            pct, reset = fresh.get('used_percentage'), fresh.get('resets_at')
            if number(pct) and 0 <= pct <= 100 and number(reset) and reset > now:
                same = isinstance(old, dict) and old.get('used_percentage') == pct and old.get('resets_at') == reset
                old = dict(old) if same else {'used_percentage': pct, 'resets_at': reset, 'observed_at': now}
        if isinstance(old, dict) and number(old.get('resets_at')) and old['resets_at'] > now and number(old.get('observed_at')) and 0 <= old['observed_at'] <= now and number(old.get('used_percentage')) and 0 <= old['used_percentage'] <= 100:
            result[key] = old
    return result


def main():
    path = Path(sys.argv[1])
    try:
        previous = json.loads(path.read_text())
        if not isinstance(previous, dict):
            previous = {}
    except (OSError, ValueError):
        previous = {}
    payload = json.load(sys.stdin)
    if not isinstance(payload, dict):
        payload = {}
    result = merge(previous, payload, time.time())
    # A legacy written_at is not an observation timestamp: deliberately ignored.
    if result != previous:
        temporary = path.with_name(path.name + '.' + str(os.getpid()))
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(result))
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
