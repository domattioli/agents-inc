#!/usr/bin/env python3
"""Share token counts between machines through your own usage hub (scripts/usage_hub).

  setup --hub URL [--machine NAME]  make two keys, save this machine's config, print the hashes for the hub
  sync                              send this machine's new rows, fetch the other machines' rows (status line, background)
  push                              send only (cloud sessions, CI)
  hook                              push, started by a Claude Code hook in a cloud session; always silent, always exit 0
  add --backend B --model M --input N ...   send one row (a tool that has its own counter)
  report [--days N]                 tokens by model and place, from the local copy
  status                            config, last sync, last error

What is sent: a row id, time, backend, model name and five counts per call, plus a machine name (in the cloud: the
cloud session id). Never prompts, replies, paths or repository names; the hub refuses any other field.

Config ~/.config/agents-inc/usage-hub.json (AGENTS_INC_USAGE_HUB_CONFIG overrides the path), mode 600:
{"hub": URL, "key": ..., "machine": NAME, "since": "YYYY-MM-DD"}. Without that file, AGENTS_INC_USAGE_HUB=URL is
enough: a cloud environment adds the key itself (network secret). Neither: every command that sends does nothing.
Python 3 standard library only.
"""
import argparse
import contextlib
import datetime
import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ingest_usage  # noqa: E402

BATCH = 400
MAX_PER_RUN = 20000      # the free store takes 100,000 writes a day; one row costs two
BACKFILL_DAYS = 28
OVERLAP = 600 * 1000000  # read the last 10 minutes again: two senders can finish out of order
OPENAI_SQL = "(coalesce(backend,'') IN ('codex','openai') OR model LIKE 'gpt-%' OR model LIKE 'o1%' OR model LIKE 'o3%' OR model LIKE 'o4%')"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._/@\[\]-]{0,99}$")
COLUMNS = "uid, ts, backend, model, input_tokens, output_tokens, cache_read, cache_write, reasoning"


class HubError(Exception):
    pass


def config_path():
    env = os.environ.get("AGENTS_INC_USAGE_HUB_CONFIG", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".config/agents-inc/usage-hub.json"


def clean_name(text):
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text or "")).strip("-.")[:60]
    return name or "computer"


def load_config():
    """The config dict, or None when no hub is set."""
    cloud = os.environ.get("CLAUDE_CODE_REMOTE") == "true"
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        data = {}
    hub = str(data.get("hub") or os.environ.get("AGENTS_INC_USAGE_HUB", "")).strip().rstrip("/")
    if not hub:
        return None
    local = re.match(r"^http://(127\.0\.0\.1|localhost)(:\d+)?$", hub)
    if not (hub.startswith("https://") or local):
        return None  # a key never travels without TLS
    if cloud:
        machine = "cloud:" + clean_name(os.environ.get("CLAUDE_CODE_REMOTE_SESSION_ID") or socket.gethostname())
    else:
        machine = clean_name(data.get("machine") or socket.gethostname().split(".")[0])
    return {"hub": hub, "key": str(data.get("key") or os.environ.get("AGENTS_INC_USAGE_KEY", "")).strip(), "machine": machine,
            "kind": "cloud" if cloud else "ci" if os.environ.get("CI") == "true" else "local", "since": str(data.get("since") or "")}


def call(cfg, method, path, body=None, timeout=20):
    headers = {"User-Agent": "agents-inc-usage-sync/1", "Accept": "application/json"}
    if cfg["key"]:
        headers["Authorization"] = "Bearer " + cfg["key"]
    data = None
    if body is not None:
        data = json.dumps(body, separators=(",", ":")).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(cfg["hub"] + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310 - https or loopback only, checked in load_config
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            detail = str(json.loads(exc.read()).get("error", ""))[:80]
        except (ValueError, AttributeError, OSError):
            detail = ""
        raise HubError(f"hub said {exc.code} {detail}".strip()) from None
    except (OSError, ValueError) as exc:
        raise HubError(f"hub not reached ({type(exc).__name__})") from None


def open_db(path=None):
    path = ingest_usage.get_db_path(path)
    ingest_usage.init_db(path)
    conn = sqlite3.connect(path, timeout=20)
    ingest_usage.init_codex_table(conn)
    conn.execute("CREATE TABLE IF NOT EXISTS remote_usage(uid TEXT PRIMARY KEY, ts TEXT NOT NULL, day TEXT NOT NULL, backend TEXT NOT NULL,"
                 " model TEXT, input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER, reasoning INTEGER,"
                 " machine TEXT NOT NULL, kind TEXT NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS ix_remote_day ON remote_usage(day)")
    conn.execute("CREATE TABLE IF NOT EXISTS remote_rows(uid TEXT PRIMARY KEY, ts TEXT NOT NULL, day TEXT NOT NULL, backend TEXT NOT NULL,"
                 " model TEXT, input_tokens INTEGER, output_tokens INTEGER, cache_read INTEGER, cache_write INTEGER)")
    conn.execute("CREATE TABLE IF NOT EXISTS sync_sent(uid TEXT PRIMARY KEY, total INTEGER NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS sync_state(key TEXT PRIMARY KEY, value TEXT)")
    conn.commit()
    return conn


def get_state(conn, key, default=""):
    row = conn.execute("SELECT value FROM sync_state WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_state(conn, **values):
    conn.executemany("INSERT OR REPLACE INTO sync_state VALUES (?, ?)", [(k, str(v)) for k, v in values.items()])
    conn.commit()


def ingest(db_path):
    ingest_usage.ingest_claude_transcripts(db_path)
    ingest_usage.ingest_delegated_usage(db_path)
    ingest_usage.ingest_native_usage(db_path)
    ingest_usage.ingest_codex_rollouts(db_path)


def utc(ts):
    return datetime.datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(datetime.timezone.utc).isoformat(timespec="milliseconds")


def unsent(conn, since):
    """Rows the hub lacks, or holds with a smaller count. Oldest first.
    OpenAI calls can sit in two local places (Codex's own rollouts and the delegation log). Rollouts are complete, so
    the log counts only on a machine that has no rollouts."""
    has_rollouts = conn.execute("SELECT 1 FROM codex_usage LIMIT 1").fetchone() is not None
    skip = f" AND NOT {OPENAI_SQL}" if has_rollouts else ""
    total = "input_tokens + output_tokens + coalesce(cache_read,0) + coalesce(cache_write,0)"
    parts = [f"SELECT {COLUMNS}, {total} AS total FROM usage WHERE day >= ?{skip}", f"SELECT {COLUMNS}, {total} AS total FROM codex_usage WHERE day >= ?"]
    return conn.execute(f"SELECT u.* FROM ({' UNION ALL '.join(parts)}) u LEFT JOIN sync_sent s ON s.uid = u.uid"  # nosec B608 - fixed text, values are bound
                        " WHERE u.total > 0 AND (s.uid IS NULL OR u.total > s.total) ORDER BY u.ts LIMIT ?", (since, since, MAX_PER_RUN)).fetchall()


def wire(row):
    uid, ts, backend, model, i, o, cr, cw, r, _total = row
    if not re.match(r"^[A-Za-z0-9:_.-]{8,160}$", uid or ""):
        uid = "h:" + hashlib.sha256(str(uid).encode()).hexdigest()[:40]
    if model and not NAME.match(model):
        model = "other"  # an odd name could be free text
    counts = {k: min(int(v or 0), 10**9) for k, v in zip(("i", "o", "cr", "cw", "r"), (i, o, cr, cw, r))}
    return {"uid": uid, "ts": utc(ts), "backend": backend if NAME.match(backend or "") else "other", "model": model or None, **counts}


def push(cfg, conn, timeout=20):
    since = cfg["since"] or (datetime.date.today() - datetime.timedelta(days=BACKFILL_DAYS)).isoformat()
    rows = unsent(conn, since)
    for start in range(0, len(rows), BATCH):
        part = rows[start:start + BATCH]
        call(cfg, "POST", "/v1/rows", {"machine": cfg["machine"], "kind": cfg["kind"], "rows": [wire(r) for r in part]}, timeout)
        conn.executemany("INSERT OR REPLACE INTO sync_sent VALUES (?, ?)", [(r[0], r[9]) for r in part])
        conn.commit()
    set_state(conn, pushed_at=int(time.time()))
    return len(rows)


def rebuild_view_rows(conn):
    """remote_rows is what the status line's collector reads: single calls for today and yesterday (the 5-hour cell needs
    their times), one sum per day and model before that. It keeps the render as fast as with local rows alone."""
    conn.execute("DELETE FROM remote_usage WHERE uid IN (SELECT uid FROM usage) OR uid IN (SELECT uid FROM codex_usage)")  # moved with --teleport: own rows win
    recent = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
    conn.execute("DELETE FROM remote_rows")
    conn.execute("INSERT INTO remote_rows SELECT uid, ts, day, backend, model, input_tokens, output_tokens, cache_read, cache_write FROM remote_usage WHERE day >= ?", (recent,))
    conn.execute("INSERT INTO remote_rows SELECT 'sum:' || day || ':' || backend || ':' || coalesce(model,''), min(ts), day, backend, model, sum(input_tokens),"
                 " sum(output_tokens), sum(cache_read), sum(cache_write) FROM remote_usage WHERE day < ? GROUP BY day, backend, model", (recent,))
    conn.commit()


def pull(cfg, conn):
    cursor = int(get_state(conn, "cursor", "0") or 0)
    since, count = max(0, cursor - OVERLAP), 0
    while True:
        page = call(cfg, "GET", "/v1/rows?" + urllib.parse.urlencode({"since": since, "not": cfg["machine"]}))
        for r in page["rows"]:
            try:
                day = datetime.datetime.fromisoformat(r["ts"].replace("Z", "+00:00")).astimezone().date().isoformat()  # this machine's calendar day
                values = (r["uid"], r["ts"], day, r["backend"], r["model"], *(int(r[k]) for k in ("i", "o", "cr", "cw", "r")), str(r["machine"]), str(r["kind"]))
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
            count += conn.execute("INSERT OR REPLACE INTO remote_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", values).rowcount
        since = int(page["next"])
        cursor = max(cursor, since)
        set_state(conn, cursor=cursor)
        if not page["more"]:
            break
    rebuild_view_rows(conn)
    set_state(conn, pulled_at=int(time.time()))
    return count


@contextlib.contextmanager
def lock(db_path):
    """One sync at a time. Yields False when another one runs."""
    try:
        import fcntl
    except ImportError:  # Windows: SQLite's own locks are enough, a double send is harmless
        yield True
        return
    with open(db_path + ".sync-lock", "w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def run(db, fetch, timeout=20):
    """(sent, received). Raises HubError; the error and the time of the last good sync stay in the database."""
    cfg = load_config()
    if cfg is None:
        return None
    path = ingest_usage.get_db_path(db)
    conn = open_db(path)
    try:
        with lock(path) as mine:
            if not mine:
                return (0, 0)
            set_state(conn, machine=cfg["machine"], enabled=1)
            ingest(path)
            if fetch:
                rebuild_view_rows(conn)  # also when the hub is out of reach: the day changes without it
            try:
                got = pull(cfg, conn) if fetch else 0  # first: what the others did matters more than a long first send
                sent = push(cfg, conn, timeout)
            except HubError as exc:
                set_state(conn, error=str(exc))
                raise
            set_state(conn, error="")
            return (sent, got)
    finally:
        conn.close()


def setup(args):
    hub = args.hub.strip().rstrip("/")
    if not hub.startswith("https://"):
        print("FAIL: --hub needs an https address", file=sys.stderr)
        return 2
    path = config_path()
    old = {}
    if path.exists():
        with contextlib.suppress(ValueError):
            old = json.loads(path.read_text(encoding="utf-8"))
    # Running setup again keeps the keys, so the hub and the cloud environment stay valid.
    read_key = old.get("key") or "uhr_" + secrets.token_urlsafe(32)
    send_key = old.get("send_key") or "uhs_" + secrets.token_urlsafe(32)
    since = old.get("since") or (datetime.date.today() - datetime.timedelta(days=BACKFILL_DAYS)).isoformat()
    data = {"hub": hub, "key": read_key, "send_key": send_key, "machine": clean_name(args.machine or old.get("machine") or socket.gethostname().split(".")[0]), "since": since}
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".usage-hub-")  # mkstemp makes the file mode 600
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")
    os.replace(tmp, path)
    print(f"saved {path} (only you can read it), machine name {data['machine']}")
    print("Give these two lines to whoever sets up the hub. They are hashes, not keys:")
    print("SEND_KEY_SHA256=" + hashlib.sha256(send_key.encode()).hexdigest())
    print("READ_KEY_SHA256=" + hashlib.sha256(read_key.encode()).hexdigest())
    if not args.no_clipboard and sys.platform == "darwin":
        subprocess.run(["/usr/bin/pbcopy"], input=send_key.encode(), check=False)
        print("The send key is on your clipboard. Paste it only into the cloud environment's network secret.")
    else:
        print(f'The send key for the cloud environment is "send_key" in {path}.')
    return 0


def short(n):
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if n >= size:
            return f"{n / size:.1f}{unit}"
    return str(int(n))


def report(args):
    conn = open_db(args.db)
    since = (datetime.date.today() - datetime.timedelta(days=max(args.days, 1) - 1)).isoformat()
    has_rollouts = conn.execute("SELECT 1 FROM codex_usage LIMIT 1").fetchone() is not None
    skip = f" AND NOT {OPENAI_SQL}" if has_rollouts else ""
    sums = "sum(input_tokens), sum(output_tokens), sum(coalesce(cache_read,0)), sum(coalesce(cache_write,0))"
    rows = conn.execute(f"SELECT 'this machine', backend, coalesce(model,'unknown'), {sums} FROM (SELECT * FROM usage WHERE day >= ?1{skip}"  # nosec B608 - fixed text
                        " UNION ALL SELECT * FROM codex_usage WHERE day >= ?1) GROUP BY 2, 3 UNION ALL "
                        f"SELECT CASE kind WHEN 'cloud' THEN 'cloud' ELSE machine END, backend, coalesce(model,'unknown'), {sums} FROM remote_usage r"
                        " WHERE day >= ?1 AND NOT EXISTS (SELECT 1 FROM usage u WHERE u.uid = r.uid) GROUP BY 1, 2, 3", (since,)).fetchall()
    conn.close()
    print(f"{'WHERE':<14} {'MODEL':<26} {'NEW IN':>8} {'OUT':>8} {'CACHE WR':>9} {'CACHE RD':>9} {'TOTAL':>8}   since {since}")
    for where, _backend, model, i, o, cr, cw in sorted(rows, key=lambda r: -sum(r[3:])):
        print(f"{where[:14]:<14} {model[:26]:<26} {short(i):>8} {short(o):>8} {short(cw):>9} {short(cr):>9} {short(i + o + cr + cw):>8}")
    i, o, cr, cw = (sum(r[k] for r in rows) for k in (3, 4, 5, 6))
    print(f"{'ALL':<14} {'':<26} {short(i):>8} {short(o):>8} {short(cw):>9} {short(cr):>9} {short(i + o + cr + cw):>8}")
    return 0


def status(args):
    cfg = load_config()
    if cfg is None:
        print("no usage hub is set on this machine")
        return 0
    conn = open_db(args.db)
    now = int(time.time())
    print(f"hub {cfg['hub']}, this machine {cfg['machine']} ({cfg['kind']}), key {'saved' if cfg['key'] else 'not here (the cloud environment adds it)'}")
    for label, key in (("last send", "pushed_at"), ("last fetch", "pulled_at")):
        at = get_state(conn, key)
        print(f"{label}: {str((now - int(at)) // 60) + ' min ago' if at else 'never'}")
    for machine, n, last in conn.execute("SELECT CASE kind WHEN 'cloud' THEN 'cloud sessions' ELSE machine END, count(*), max(ts) FROM remote_usage GROUP BY 1"):
        print(f"{machine}: {n} calls here, newest {last}")
    print(f"last error: {get_state(conn, 'error') or 'none'}")
    conn.close()
    try:
        print(f"hub answers: yes, this key may {'send and read' if call(cfg, 'GET', '/v1/ping')['role'] == 'read' else 'only send'}")
    except HubError as exc:
        print(f"hub answers: no, {exc}")
        return 1
    return 0


def add(args):
    cfg = load_config()
    if cfg is None:
        print("no usage hub is set", file=sys.stderr)
        return 1
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    uid = f"{args.backend}:{args.uid}" if args.uid else f"{args.backend}:{secrets.token_hex(12)}"
    row = wire((uid, args.ts or now, args.backend, args.model, args.input, args.output, args.cache_read, args.cache_write, 0, 0))
    call(cfg, "POST", "/v1/rows", {"machine": cfg["machine"], "kind": cfg["kind"], "rows": [row]})
    return 0


def hook(args):
    """Cloud sessions only. On a computer the status line syncs, so an account plugin that also loads there does nothing."""
    with contextlib.suppress(Exception):
        if os.environ.get("CLAUDE_CODE_REMOTE") == "true":
            time.sleep(2)  # the transcript is written a moment after the event; run.sh starts this in the background
            run(args.db, fetch=False, timeout=10)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Share token counts between machines", formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    parser.add_argument("--db", help="usage database (default ~/.codex-bridge/usage.db)")
    subs = parser.add_subparsers(dest="verb", required=True)
    p = subs.add_parser("setup")
    p.add_argument("--hub", required=True)
    p.add_argument("--machine", default="")
    p.add_argument("--no-clipboard", action="store_true")
    for verb in ("sync", "push", "hook", "status"):
        subs.add_parser(verb)
    p = subs.add_parser("report")
    p.add_argument("--days", type=int, default=7)
    p = subs.add_parser("add")
    p.add_argument("--backend", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--uid", default="", help="an id of the call, so a repeated send counts once")
    p.add_argument("--ts", default="")
    for name in ("--input", "--output", "--cache-read", "--cache-write"):
        p.add_argument(name, type=int, default=0)
    args = parser.parse_args(argv)
    if args.verb in ("sync", "push"):
        try:
            result = run(args.db, fetch=args.verb == "sync")
        except HubError as exc:
            print(exc, file=sys.stderr)
            return 1
        print("no usage hub is set" if result is None else f"sent {result[0]} rows, received {result[1]}")
        return 0
    try:
        return {"setup": setup, "hook": hook, "status": status, "report": report, "add": add}[args.verb](args)
    except HubError as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
