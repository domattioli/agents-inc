"""Read-only, bounded dispatch metadata viewer. Run with python -m."""
from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BYTES = 2_000_000
MAX_RUNS = 200


def clean(value):
    return ''.join(c for c in str(value) if c.isprintable())[:160]


# Windows has no O_NOFOLLOW and no O_NONBLOCK; there the is_symlink check in read_metadata is the only symlink guard.
OPEN_FLAGS = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)


def read_metadata(path):
    # Never follow a symlink, including any directory component.
    if any(p.is_symlink() for p in (path, *path.parents)):
        return None
    try:
        fd = os.open(path, OPEN_FLAGS)
        with os.fdopen(fd, 'rb') as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                return None
            data = f.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return None
        return json.loads(data)
    except (OSError, ValueError):
        return None


def inventory(roots):
    """Roots contain immediate run directories; no recursive home scanning."""
    rows, seen = [], set()
    for root in roots:
        root = Path(root).absolute()
        if any(p.is_symlink() for p in (root, *root.parents)):
            continue
        try:
            candidates = [root] if (root / 'run.json').exists() else []
            with os.scandir(root) as entries:
                for entry in entries:
                    if len(candidates) >= MAX_RUNS:
                        break
                    if entry.is_dir(follow_symlinks=False):
                        candidates.append(Path(entry.path))
        except OSError:
            continue
        for folder in candidates:
            if folder in seen:
                continue
            seen.add(folder)
            d = read_metadata(folder / 'run.json')
            if not isinstance(d, dict):
                continue
            rc = d.get('rc', d.get('exit_code'))
            # Do not infer running/completed from a PID or file age.
            row = {k: clean(d[k]) for k in ('run_id', 'model', 'kind', 'session_id', 'accepted') if k in d}
            row['state'] = 'finished' if type(rc) is int else 'unknown'
            row['exit_code'] = rc if type(rc) is int else None
            row['verification'] = clean(d.get('outcome', 'unknown'))
            row['activity'] = 'unavailable'
            row['usage'] = None
            gates = d.get('gate_results', [])
            row['gates'] = [{'id': clean(g.get('id', '')), 'state': clean(g.get('state', 'unknown'))}
                            for g in gates[:100] if isinstance(g, dict)] if isinstance(gates, list) else []
            rows.append(row)
            if len(rows) >= MAX_RUNS:
                return rows
    return rows


PAGE = b'''<!doctype html><meta charset="utf-8"><title>agents-inc watch</title>
<style>body{font:16px system-ui;background:#15171b;color:#eee;margin:2em}button{display:block;width:100%;text-align:left;padding:12px;background:#242932;color:inherit;border:1px solid #444;cursor:pointer}pre{white-space:pre-wrap}small{color:#bbb}</style>
<h1>agents-inc watch</h1><small>Read-only dispatch metadata. Unknown state does not mean stopped. Completion is separate from verification. Refreshes every 3 seconds.</small>
<div id="runs"></div><h2>Selected agent</h2><pre id="detail">Select a row</pre>
<script>let selected=null;async function refresh(){try{const r=await fetch('/api/runs');const rows=await r.json();const list=document.getElementById('runs');list.replaceChildren();for(const x of rows){const b=document.createElement('button');b.textContent=[x.run_id,x.kind,x.model,x.state,'verification: '+x.verification].join(' | ');b.onclick=()=>{selected=x.run_id;document.getElementById('detail').textContent=JSON.stringify(x,null,2)};list.appendChild(b);if(selected===x.run_id)document.getElementById('detail').textContent=JSON.stringify(x,null,2)}if(!rows.length)list.textContent='No runs found in configured roots.'}catch(e){document.getElementById('runs').textContent='Refresh failed; data unavailable.'}}refresh();setInterval(refresh,3000)</script>'''


def handler(roots):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == '/':
                body, kind = PAGE, 'text/html; charset=utf-8'
            elif self.path == '/api/runs':
                body, kind = json.dumps(inventory(roots)).encode(), 'application/json'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass
    return Handler


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', action='append', required=True, help='Run directory or parent of run directories; repeatable')
    p.add_argument('--once', action='store_true')
    p.add_argument('--json', action='store_true')
    p.add_argument('--port', type=int, default=8765)
    a = p.parse_args(argv)
    if a.once or a.json:
        rows = inventory(a.root)
        if a.json:
            print(json.dumps(rows, indent=2))
        else:
            for r in rows:
                print(' | '.join(str(r.get(k, '?')) for k in ('run_id', 'kind', 'model', 'state', 'verification')))
        return 0
    server = ThreadingHTTPServer(('127.0.0.1', a.port), handler(a.root))
    print(f'Watch: http://127.0.0.1:{server.server_port}', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
