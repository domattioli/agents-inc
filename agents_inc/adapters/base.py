# agents_inc/adapters/base.py
"""Run one tool-free stdin worker. Exit 0 means Returned, never Verified."""
from __future__ import annotations
import os, re, signal, subprocess
from dataclasses import dataclass
from .. import worker_keys

# "hit your session limit" and "5-hour limit reached" are Claude Code texts. \b keeps "line 14291" out of 429.
_QUOTA = re.compile(r"rate.?limit|quota|usage limit|\b429\b|too many requests|hit your (?:\S+ )?limit|(?:hour|weekly) limit reached", re.I)

@dataclass
class WorkerResult:
    status: str   # returned | failed | paused
    output: str
    stderr: str
    exit_code: int
    truncated: bool = False
    note: str = ""  # the part of stderr that agents-inc added; it is not the worker's own text

def _run(cmd: list[str], stdin_text: str, timeout: int, cwd: str | None) -> subprocess.CompletedProcess:
    """subprocess.run, but a timeout or Ctrl-C stops the whole process group: a CLI can be a wrapper whose child
    would go on using the subscription."""
    env = worker_keys.env_for(getattr(cmd, "vendor", None))  # API keys only when the operator listed them
    env.pop("CODEX_HOME", None)  # D105: no inherited Codex profile
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                          errors="replace",
                          cwd=cwd, start_new_session=True,
                          env=env) as p:
        try:
            stdout, stderr = p.communicate(stdin_text, timeout=timeout)
        except BaseException:
            if hasattr(os, "killpg"):  # not on Windows
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            p.kill()
            raise
    return subprocess.CompletedProcess(cmd, p.returncode, stdout, stderr)

def run_worker(cmd: list[str], stdin_text: str, timeout: int = 300, cwd: str | None = None, max_output_bytes: int = 1_000_000) -> WorkerResult:
    vendor = getattr(cmd, "vendor", None)
    stop = worker_keys.blocked(vendor)
    if stop:
        note = (f"{worker_keys.note(stop)}. Not started: {worker_keys.BASE_URL[vendor]} is set "
                "and would receive the subscription login")
        return WorkerResult("failed", "", note, 126, note=note)
    try:
        p = _run(cmd, stdin_text, timeout, cwd)
    except FileNotFoundError as e:
        return WorkerResult("failed", "", f"WB_CLI_NOT_FOUND: {e}", 127)
    except OSError as e:  # no execute permission, wrong binary format, too many open files
        return WorkerResult("failed", "", f"WB_CLI_NOT_STARTED: {e}", 126)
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
    names = worker_keys.withheld(vendor)
    note = worker_keys.note(names) if names else ""
    if note:
        stderr = f"{stderr.rstrip()}\n{note}".lstrip()
    return WorkerResult("failed", stdout, stderr, p.returncode, truncated, note)
