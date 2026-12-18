"""Codex-rung breaker for host no-verdict refusals (DomI introspect cb448ff6).

Auto mode cannot review a guest agent's Bash, Write or Edit calls, so the host refuses them. This is how auto mode
works, not an outage. The native loop (mods/agents-inc/hooks/native/loop.ts) stops a run at the first refusal and
records one line per stop here. One stop makes a write dispatch to a Codex rung reroute to the matching Claude rung for
the rest of THAT session; other sessions are unaffected and nothing expires by time. A read-only task still runs.
Files only; never raises into a caller.
"""
from __future__ import annotations
import json
import time
from pathlib import Path

from .. import native_names
from .paths import InstallPaths

FILE = "no-verdict.jsonl"
REROUTE = {"terra": "sonnet", "sol": "opus", "astra": "opus", "luna": "haiku"}
MAPPING = "terra to sonnet, sol and astra to opus, luna to haiku"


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
        if isinstance(row, dict) and isinstance(row.get("session"), str) and isinstance(row.get("rung"), str):
            rows.append(row)
    return rows


def refused_rungs(paths: InstallPaths, session: str | None) -> list[str]:
    """Codex rungs whose writes auto mode refused in this session, in first-seen order. No session: none."""
    if not session: return []
    seen: list[str] = []
    for row in _rows(paths):
        if row["session"] == session and row["rung"] in native_names.CODEX_NICKS and row["rung"] not in seen: seen.append(row["rung"])
    return seen


def status_line(paths: InstallPaths, session: str | None = None) -> str:
    rungs = refused_rungs(paths, session)
    if not rungs: return "codex rungs: no auto-mode refusals recorded"
    return "; ".join(f"auto mode refused writes from {r} in this session; use {REROUTE[r]}" for r in rungs)


def gate(paths: InstallPaths, rung: str, write: bool, session: str | None = None) -> dict:
    """Decision for one dispatch. allow: a non-Codex rung, a read-only task, or no refusal in this session. reroute: the Claude rung to use."""
    if rung not in native_names.CODEX_NICKS or rung not in refused_rungs(paths, session) or not write:
        return {"action": "allow", "rung": rung, "text": ""}
    claude = REROUTE[rung]
    text = (f"Auto mode refused writes from {rung} in this session; use {claude} ({MAPPING}). "
            f"Write dispatch to {rung} refused. Read-only tasks may still use {rung}.")
    return {"action": "reroute", "rung": rung, "to": claude, "text": text}
