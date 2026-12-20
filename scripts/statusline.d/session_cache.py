#!/usr/bin/env python3
"""Claude Code entry point for the agents-inc status line (the settings.json statusLine command).

Layout "freehand" (the default) adds `_freehand_session` to the stdin payload: prompt-cache stats
from the session transcript and its subagent transcripts. Per-model session values are left to the
status line's own collector (a cache copy here would be one render behind). Layout "classic"
passes the payload through unchanged. The layout comes from the user file read by sections.py.
statusline.sh is found beside this directory, so a checkout and an installed copy both work.
"""
import glob
import json
import math
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "statusline.sh"
MEMO_DIR = Path.home() / ".claude/statusline-cache"
KEYS = ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def as_int(value):
    try:
        return max(int(float(value)), 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def scan(path, start, calls, order):
    """Read complete lines from byte offset start; last usage per message id wins. Returns the new offset."""
    with open(path, "rb") as stream:
        stream.seek(start)
        data = stream.read()
    end = data.rfind(b"\n") + 1  # a partly written last line is read again next time
    for line in data[:end].splitlines():
        try:
            row = json.loads(line.decode("utf-8", errors="replace"))
            if row.get("type") != "assistant":
                continue
            message = row.get("message") or {}
            use = message.get("usage")
            mid = message.get("id")
            if isinstance(use, dict) and isinstance(mid, str) and mid:
                if not str(message.get("model") or "claude").startswith("claude"):
                    continue  # cache cells describe Claude's prompt cache only
                inp, read, written = (as_int(use.get(k)) for k in KEYS)
                split = use.get("cache_creation")
                long = min(as_int(split.get("ephemeral_1h_input_tokens")), written) if isinstance(split, dict) else 0
                calls[mid] = [inp, read, written - long, long]
                if mid in order:
                    order.remove(mid)
                order.append(mid)
        except (ValueError, AttributeError, TypeError):
            continue
    return start + end


def cache_metrics(transcript, sid):
    files = []
    if transcript and os.path.isfile(transcript):
        if sid:
            files = sorted(glob.glob(os.path.join(os.path.dirname(transcript), sid, "**", "*.jsonl"), recursive=True))
        files.append(transcript)  # main transcript last: HIT is its latest call
    memo_path = MEMO_DIR / (os.path.basename(sid or "nosid") + ".freehand-cache")
    try:
        memo = json.loads(memo_path.read_text())
        if not isinstance(memo, dict):
            memo = {}
    except (OSError, ValueError):
        memo = {}
    changed = False
    merged = {}
    last = None
    for path in files:
        try:
            st = os.stat(path)
        except OSError:
            continue
        entry = memo.get(path)
        if not (isinstance(entry, dict) and entry.get("v") == 2 and entry.get("ino") == st.st_ino and isinstance(entry.get("offset"), int)
                and entry["offset"] <= st.st_size and isinstance(entry.get("calls"), dict)):
            entry = {"v": 2, "ino": st.st_ino, "offset": 0, "calls": {}, "order": []}
        if entry["offset"] < st.st_size:
            try:
                entry["offset"] = scan(path, entry["offset"], entry["calls"], entry.setdefault("order", []))
                entry["order"] = entry["order"][-1:]  # only the latest id is needed
                changed = True
            except OSError:
                continue
        memo[path] = entry
        merged.update(entry["calls"])  # dedupe message ids across files
        if path == transcript and entry.get("order"):
            last = entry["calls"].get(entry["order"][-1])
    if changed:
        try:
            MEMO_DIR.mkdir(parents=True, exist_ok=True)
            tmp = memo_path.with_name(memo_path.name + "." + str(os.getpid()))
            tmp.write_text(json.dumps({k: v for k, v in memo.items() if k in files}))
            tmp.replace(memo_path)
        except OSError:
            pass
    total = read = w5 = w1 = fresh = 0
    for inp, hit, short, long in merged.values():
        total += inp + hit + short + long
        fresh += inp
        read += hit
        w5 += short
        w1 += long
    now = 100 * last[1] / sum(last) if last and sum(last) else None
    # SAVE: prompt cost saved against no caching (read 0.1x, 5-minute write 1.25x, 1-hour write 2x).
    cost = fresh + 0.1 * read + 1.25 * w5 + 2 * w1
    return {"now": now, "hit": 100 * read / total if total else None,
            "save": 100 * (1 - cost / total) if total else None,
            "writ": w5 + w1 if total else None}


def cache_expiry(transcript):
    """(expiry epoch, lifetime seconds, prompt tokens to write again once it expires) of the main session's prompt cache, from the transcript tail.

    The latest Claude call starts the clock; the latest call that wrote cache sets 5 minutes or 1 hour.
    """
    try:
        with open(transcript, "rb") as stream:
            stream.seek(max(os.path.getsize(transcript) - 1_000_000, 0))
            lines = stream.read().splitlines()
    except (OSError, TypeError):
        return None, None, None
    called = size = None
    for line in reversed(lines):
        try:
            row = json.loads(line.decode("utf-8", errors="replace"))
            message = row.get("message") or {}
            use = message.get("usage")
            if row.get("type") != "assistant" or not str(message.get("model", "")).startswith("claude") or not isinstance(use, dict):
                continue
            if called is None:
                called = datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")).timestamp()
                size = sum(as_int(use.get(k)) for k in KEYS)  # the latest call's whole prompt
            if as_int(use.get("cache_creation_input_tokens")):
                split = use.get("cache_creation") or {}
                ttl = 3600 if as_int(split.get("ephemeral_1h_input_tokens")) else 300
                return called + ttl, ttl, size
        except (ValueError, KeyError, AttributeError, TypeError):
            continue
    return (called + 300, 300, size) if called else (None, None, None)


def miss_permille(hit):
    """Colour position by log miss rate: 5% miss is mid-ramp, each doubling adds 250."""
    value = 500 + 250 * math.log2(max(100 - hit, 1e-9) / 5)
    return int(round(min(max(value, 0), 1000)))


def layout():
    """The user's layout choice; "freehand" when unset or unreadable."""
    try:
        sys.path.insert(0, str(HERE))
        import sections
        return sections.resolve()[0] or "freehand"
    except Exception:
        return "freehand"
    finally:
        if sys.path and sys.path[0] == str(HERE):
            sys.path.pop(0)


def main():
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    if layout() == "classic":
        sys.exit(subprocess.run(["bash", str(SCRIPT)], input=raw, text=True).returncode)
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    sid = payload.get("session_id")
    sid = "" if sid is None or isinstance(sid, (dict, list)) else str(sid)
    if sid:
        payload["session_id"] = sid
    transcript = payload.get("transcript_path")
    transcript = transcript if isinstance(transcript, str) else ""
    try:
        metrics = cache_metrics(transcript, sid)
    except Exception:  # the status line must render whatever the transcript holds
        metrics = {"now": None, "hit": None, "save": None, "writ": None}
    for key in ("now", "hit"):
        if metrics[key] is not None:
            metrics[key + "_pm"] = miss_permille(metrics[key])
    if metrics.get("save") is not None:
        metrics["save_pm"] = int(min(max((80 - metrics["save"]) / 80 * 1000, 0), 1000))
    if metrics.get("writ") is not None and metrics.get("hit") is not None:
        metrics["writ_pm"] = miss_permille(metrics["hit"])  # uncached share of the prompt, nearly all of it writes
    cold_at, ttl, redo = cache_expiry(transcript)
    if cold_at:
        metrics["cold_at"], metrics["ttl"] = int(cold_at), ttl
    if redo:
        metrics["redo"] = redo  # colour: cyan up to 20k, magenta from 200k, log scale
        metrics["redo_pm"] = int(min(max(math.log10(redo / 20000) * 1000, 0), 1000))
    payload["_freehand_session"] = {"cache": metrics}
    out = json.dumps(payload)
    sys.exit(subprocess.run(["bash", str(SCRIPT)], input=out, text=True).returncode)


if __name__ == "__main__":
    main()
