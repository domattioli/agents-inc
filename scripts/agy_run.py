#!/usr/bin/env python3
"""Run `agy` headless and record the token usage it reports, for the status line's GEMINI table.

Usage: agy_run.py --model <id> [--timeout S] [-p PROMPT]    (without -p the prompt is read from stdin)

Prints the response text only. agy's stderr, error message and exit code pass through (1 when agy reports
status ERROR with exit 0, 124 when the deadline here kills it). One row per call goes to the status line's
usage database: counts, model id, time and a unique id, never prompt or reply text. Unreported usage is not
estimated. No permission-approving flag is passed: agy's own settings decide what its tools may do, in the
current directory. agy gets the prompt as an argument, so `ps` on this machine shows it while the call runs.
"""
import argparse
import contextlib
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import uuid

sys.path.append(str(Path(__file__).resolve().parents[1]))
from agents_inc import worker_keys  # noqa: E402

STATUSLINE = Path(__file__).resolve().parent / "statusline.d"
GRACE_S = 30  # agy gets --print-timeout; it is killed only when it overruns that by this much


def say(text):
    print("agy_run: " + text, file=sys.stderr)


def counts(usage):
    """(input, output, cache_read, reasoning, note) from agy's usage object, or None when it is unusable.

    It is not documented whether input_tokens includes cache reads, or output_tokens includes thinking.
    A part larger than its supposed whole settles that, and so does total_tokens when only one reading adds up.
    Otherwise both are taken as included, which never counts a token twice (totals can then be low), and the
    note says so.
    """
    if not isinstance(usage, dict):
        return None
    values = [usage.get(k) for k in ("input_tokens", "output_tokens", "thinking_tokens",
                                     "cache_read_tokens", "total_tokens")]
    if any(v is not None and (type(v) is not int or v < 0) for v in values):
        return None
    inp, out, think, cache, total = values
    if inp is None or out is None:
        return None
    think, cache = think or 0, cache or 0
    # (cache reads are outside input, thinking is outside output)
    readings = [(c, t) for c in (False, True) for t in (False, True)
                if (c or cache <= inp) and (t or think <= out)]
    if total is not None:
        readings = [(c, t) for c, t in readings if inp + out + c * cache + t * think == total] or readings
    cache_out = all(c for c, _ in readings)
    think_out = all(t for _, t in readings)
    unclear = []
    if cache and len({c for c, _ in readings}) > 1:
        unclear.append("input_tokens includes cache reads")
    if think and len({t for _, t in readings}) > 1:
        unclear.append("output_tokens includes thinking")
    note = None
    if unclear:
        note = ("unclear whether %s; counted as included, so totals may be low "
                "(input %d, output %d, thinking %d, cache read %d, total %s)"
                % (" and whether ".join(unclear), inp, out, think, cache, total))
    return (inp if cache_out else inp - cache, out + think if think_out else out, cache, think, note)


def record(model, identity, row):
    """Write one row to the database the status line collector reads."""
    sys.path.insert(0, str(STATUSLINE))
    from collect_usage import DEFAULT_CONFIG, expand_path, resolve_config_path
    from ingest_usage import init_db

    path = DEFAULT_CONFIG["usage_db"]
    try:
        with open(resolve_config_path(), encoding="utf-8") as stream:
            path = json.load(stream).get("usage_db", path)
    except (OSError, ValueError, AttributeError):
        pass  # the collector falls back to its default the same way
    path = Path(expand_path(path))
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    init_db(str(path))
    now = datetime.datetime.now(datetime.timezone.utc)
    if not isinstance(identity, str) or not identity:
        identity = uuid.uuid4().hex
    # Same uid scheme as the agents-inc adapter, so one conversation is never counted by both.
    uid = "antigravity:" + hashlib.sha256((identity + ":" + model).encode()).hexdigest()
    inp, out, cache, think = row
    with contextlib.closing(sqlite3.connect(path, timeout=2)) as db, db:
        # backend "gemini" = served by Antigravity, whatever the model (see NATIVE_ONLY in the collector).
        db.execute("INSERT OR IGNORE INTO usage (uid, ts, day, backend, model, input_tokens, output_tokens,"
                   " cache_read, reasoning) VALUES (?, ?, ?, 'gemini', ?, ?, ?, ?, ?)",
                   (uid, now.isoformat(), now.astimezone().date().isoformat(), model, inp, out, cache, think))


def run(argv, timeout):
    """(exit code, stdout). stderr is inherited, so agy's own messages appear as they happen."""
    proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, start_new_session=True,
                            env=worker_keys.env_for(None))  # no Anthropic or OpenAI key

    def kill():
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)

    try:
        out, _ = proc.communicate(timeout=timeout + GRACE_S)
    except subprocess.TimeoutExpired:
        kill()
        out, _ = proc.communicate()
        say("agy did not finish within %gs; killed" % (timeout + GRACE_S))
        return 124, out
    except BaseException:  # Ctrl-C does not reach agy's own process group
        kill()
        proc.wait()
        raise
    return (proc.returncode if proc.returncode >= 0 else 128 - proc.returncode), out


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run agy headless and record its token usage.")
    parser.add_argument("--model", required=True)
    parser.add_argument("--timeout", type=float, default=600, help="seconds (default 600)")
    parser.add_argument("-p", "--prompt", help="prompt text; default: read stdin")
    args = parser.parse_args(argv)
    if not args.model or args.model.startswith("-"):
        parser.error("--model needs a model id")
    if not 0 < args.timeout <= 86400:
        parser.error("--timeout must be between 0 and 86400 seconds")
    prompt = args.prompt
    if prompt is None:
        if sys.stdin.isatty():
            parser.error("no prompt: use -p or pipe it on stdin")
        prompt = sys.stdin.read()
    if not prompt.strip():
        parser.error("empty prompt")

    binary = shutil.which("agy")
    if not binary:
        say("agy is not on PATH")
        return 127
    try:
        code, out = run([binary, "--model", args.model, "--output-format", "json",
                         "--print-timeout", "%ds" % math.ceil(args.timeout), "--print=" + prompt], args.timeout)
    except (OSError, ValueError) as exc:
        say("cannot start agy: %s" % (getattr(exc, "strerror", None) or exc))
        return 126

    text = out.decode("utf-8", "replace")
    try:
        result = json.loads(text)
        if not isinstance(result, dict):
            raise ValueError
    except ValueError:
        sys.stderr.write(text)  # not a result, so not a response: keep it visible, off stdout
        say("agy returned no JSON result; usage not recorded")
        return code or 1

    response = result.get("response")
    if isinstance(response, str) and response:
        sys.stdout.write(response if response.endswith("\n") else response + "\n")
        sys.stdout.flush()
    if result.get("error"):
        print("agy error: %s" % result["error"], file=sys.stderr)
    if not code and result.get("status") == "ERROR":
        code = 1

    found = counts(result.get("usage"))
    if found is None:
        say("agy reported no usable usage; nothing recorded")
    elif not any(found[:3]):
        say("agy reported no counted tokens; nothing recorded")
    else:
        if found[4]:
            say(found[4])
        try:
            record(args.model, result.get("conversation_id"), found[:4])
        except Exception as exc:  # the response is already out; a status line row is never worth losing it
            say("usage not recorded (%s: %s)" % (type(exc).__name__, exc))
    return code


if __name__ == "__main__":
    sys.exit(main())
