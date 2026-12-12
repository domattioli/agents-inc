"""Codex-rung circuit breaker for host no-verdict outages (DomI introspect cb448ff6).

The native loop (mods/agents-inc/hooks/native/loop.ts) stops a run after three no-verdict turns and records one line per
stop here. Two stops in one session within 60 minutes mark the Codex rungs degraded for 30 minutes. While degraded a
write dispatch to a Codex rung is rerouted to the matching Claude rung (the loop cannot swap the model of a running
agent, so it refuses with that mapping); a read-only task still runs. Files only; never raises into a caller.
"""
from __future__ import annotations
import json
import time
from datetime import datetime
from pathlib import Path

from .. import native_names
from .paths import InstallPaths

FILE = "no-verdict.jsonl"
TRIP_STOPS = 2
TRIP_WINDOW_S = 60 * 60
DEGRADED_S = 30 * 60
REROUTE = {"terra": "sonnet", "sol": "opus", "astra": "opus", "luna": "haiku"}


def path(paths: InstallPaths) -> Path:
    return paths.state / FILE


def record(paths: InstallPaths, rung: str, tool: str, session: str, now: float | None = None) -> dict:
    row = {"ts": time.time() if now is None else now, "rung": rung, "tool": tool, "session": session}
    p = path(paths)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(row) + "\n")
    return row


def _rows(paths: InstallPaths) -> list[dict]:
    try: lines = path(paths).read_text(encoding="utf-8").splitlines()
    except OSError: return []
    rows = []
    for line in lines:
        try: row = json.loads(line)
        except ValueError: continue
        if isinstance(row, dict) and isinstance(row.get("ts"), (int, float)) and isinstance(row.get("session"), str):
            rows.append(row)
    return rows


def state(paths: InstallPaths, now: float | None = None) -> dict:
    """{degraded, until, stops}. Degraded when some session has TRIP_STOPS stops within TRIP_WINDOW_S and the latest of
    them is under DEGRADED_S old. `stops` counts that session's stops in the window; `until` is epoch seconds."""
    now = time.time() if now is None else now
    by: dict[str, list[float]] = {}
    for row in _rows(paths): by.setdefault(row["session"], []).append(float(row["ts"]))
    best = {"degraded": False, "until": None, "stops": 0}
    for stamps in by.values():
        stamps.sort()
        for i, t in enumerate(stamps):
            if t > now: continue
            n = sum(1 for s in stamps if t - TRIP_WINDOW_S < s <= t)
            if n >= TRIP_STOPS and t + DEGRADED_S > now and (not best["degraded"] or t + DEGRADED_S > best["until"]):
                best = {"degraded": True, "until": t + DEGRADED_S, "stops": n}
    return best


def status_line(paths: InstallPaths, now: float | None = None) -> str:
    s = state(paths, now)
    if not s["degraded"]: return "codex rungs: ok"
    return f"codex rungs: degraded until {datetime.fromtimestamp(s['until']).strftime('%H:%M')} ({s['stops']} no-verdict stops)"


def gate(paths: InstallPaths, rung: str, write: bool, now: float | None = None) -> dict:
    """Decision for one dispatch. allow: not degraded, not a Codex rung or read-only. reroute: the Claude rung to use."""
    s = state(paths, now)
    if rung not in native_names.CODEX_NICKS or not s["degraded"]:
        return {"action": "allow", "rung": rung, "text": ""}
    if not write:
        return {"action": "allow", "rung": rung, "text": f"{status_line(paths, now)}; read-only task allowed on {rung}."}
    claude = REROUTE[rung]
    text = (f"{status_line(paths, now)}. Write dispatch to {rung} refused: use the Claude rung {claude} "
            f"(terra to sonnet, sol and astra to opus, luna to haiku). Read-only tasks may still use {rung}.")
    return {"action": "reroute", "rung": rung, "to": claude, "text": text}

