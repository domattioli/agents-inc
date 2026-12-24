"""Measure rendered agents-inc prompts offline without printing their contents."""
from __future__ import annotations
import argparse
from collections import Counter
import json
import re
from pathlib import Path


def audit(text):
    sections = []
    current = {'name': 'preamble', 'characters': 0, 'lines': 0}
    for line in text.splitlines(keepends=True):
        match = re.match(r'^([A-Z][A-Z /_-]{1,60}):', line)
        if match:
            if current['characters']:
                sections.append(current)
            current = {'name': match.group(1), 'characters': 0, 'lines': 0}
        current['characters'] += len(line)
        current['lines'] += 1
    if current['characters']:
        sections.append(current)
    # Report counts only: task text can contain private data.
    counts = Counter(line.strip() for line in text.splitlines() if len(line.strip()) >= 40)
    repeats = [n for n in counts.values() if n > 1]
    return {'characters': len(text), 'utf8_bytes': len(text.encode()),
            'lines': len(text.splitlines()), 'sections': sections,
            'repeated_long_lines': len(repeats),
            'duplicate_characters': sum(len(line) * (n - 1) for line, n in counts.items() if n > 1),
            'tokens': None,
            'note': 'Character counts are not token counts. No prompt content or repeated line text is emitted.'}


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('prompt', type=Path)
    a = p.parse_args(argv)
    print(json.dumps(audit(a.prompt.read_text(encoding="utf-8")), indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
