# agents_inc/adapters/base.py
"""Run one tool-free stdin worker. Exit 0 means Returned, never Verified."""
from __future__ import annotations
import os, re, subprocess
from dataclasses import dataclass

# "hit your session limit" and "5-hour limit reached" are Claude Code texts. \b keeps "line 14291" out of 429.
_QUOTA = re.compile(r"rate.?limit|quota|usage limit|\b429\b|too many requests|hit your (?:\S+ )?limit|(?:hour|weekly) limit reached", re.I)

@dataclass
class WorkerResult:
    status: str   # returned | failed | paused
    output: str
    stderr: str
    exit_code: int
    truncated: bool = False

def run_worker(cmd: list[str], stdin_text: str, timeout: int = 300, cwd: str | None = None, max_output_bytes: int = 1_000_000) -> WorkerResult:
    try:
        p = subprocess.run(cmd, input=stdin_text, text=True, capture_output=True, timeout=timeout, cwd=cwd, check=False, encoding="utf-8",
                           env={k: v for k, v in os.environ.items() if k != "CODEX_HOME"})  # D105: no inherited Codex profile
    except FileNotFoundError as e:
        return WorkerResult("failed", "", f"WB_CLI_NOT_FOUND: {e}", 127)
    except subprocess.TimeoutExpired:
        return WorkerResult("failed", "", "timeout", 124)

    stdout, stderr = p.stdout, p.stderr
    truncated = False
    if len(stdout.encode("utf-8", errors="ignore")) > max_output_bytes:
        stdout = stdout.encode("utf-8", errors="ignore")[:max_output_bytes].decode("utf-8", errors="ignore")
        truncated = True
    if len(stderr.encode("utf-8", errors="ignore")) > max_output_bytes:
        stderr = stderr.encode("utf-8", errors="ignore")[:max_output_bytes].decode("utf-8", errors="ignore")
        truncated = True

    if p.returncode == 0:
        return WorkerResult("returned", stdout, stderr, 0, truncated)
    if _QUOTA.search(f"{stdout}\n{stderr}"):  # claude prints its limit on stdout, codex on stderr
        return WorkerResult("paused", stdout, stderr, p.returncode, truncated)
    return WorkerResult("failed", stdout, stderr, p.returncode, truncated)
