"""Read only this Freehand session's bounded, metadata-only usage journal."""
import json
import math
from pathlib import Path


def usage(root):
    path = Path(root) / 'log/journal.jsonl'
    try:
        if path.stat().st_size > 16 * 1024 * 1024:
            return {}
        raw = path.read_bytes()
        if len(raw) > 16 * 1024 * 1024:
            return {}
        models = {}
        for line in raw.splitlines():
            event = json.loads(line)
            if event.get('kind') != 'model_call':
                continue
            model = event.get('request_model')
            if not isinstance(model, str) or not model:
                return {}
            counts = [event.get(k) for k in ('input_tokens', 'output_tokens', 'cached_tokens')]
            if any(type(v) is not int or v < 0 for v in counts) or counts[2] > counts[0]:
                return {}
            item = models.setdefault(model, {'tokens': 0, 'tokens_noncache': 0, 'cost': 0.0})
            item['tokens'] += counts[0] + counts[1]  # input already includes cache reads/writes
            item['tokens_noncache'] += counts[0] + counts[1] - counts[2]
            cost = event.get('cost_usd')
            if not isinstance(cost, (int, float)) or isinstance(cost, bool) or not math.isfinite(cost) or cost < 0:
                item['cost'] = None
            elif item['cost'] is not None:
                item['cost'] += cost
        return models
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def cache_metrics(root):
    unknown = dict.fromkeys(('hit', 'avg', 'read', 'new'))
    try:
        path = Path(root) / 'log/journal.jsonl'
        if path.stat().st_size > 16 * 1024 * 1024:
            return unknown
        raw = path.read_bytes()
        if len(raw) > 16 * 1024 * 1024:
            return unknown
        total = read = fresh = 0
        write_known = True
        last = None
        for line in raw.splitlines():
            event = json.loads(line)
            if event.get('kind') != 'model_call':
                continue
            inp, cached, written = (event.get(k) for k in ('input_tokens','cached_tokens','cache_write_tokens'))
            if type(inp) is not int or type(cached) is not int or not 0 <= cached <= inp:
                return unknown
            total += inp
            read += cached
            last = 100 * cached / inp if inp else None
            if type(written) is not int or not 0 <= written <= inp - cached:
                write_known = False
            else:
                fresh += inp - cached - written
        return {'hit': last, 'avg': 100 * read / total if total else None,
                'read': read if total else None, 'new': fresh if total and write_known else None}
    except (OSError, ValueError, TypeError, AttributeError):
        return unknown
