"""One time budget for the checks of a session start.

Claude Code and Codex stop the SessionStart hook after 10 s and then drop its whole text. A check that waits for another
program or for the network must therefore end in time, and must say that it did not finish."""
from __future__ import annotations
import os
import signal
import subprocess
import threading
import time

KILL_S = 0.5  # time a check gets to stop and clean up its child after its share is used
MIN_SHARE_S = 0.05


def _kill_group(proc: subprocess.Popen) -> None:
    """Kill the child and everything it started, then reap the child. Never waits for a pipe a stray process holds."""
    try:
        if hasattr(os, "killpg"): os.killpg(proc.pid, signal.SIGKILL)
        else: proc.kill()
    except OSError: pass
    try: proc.wait(timeout=KILL_S)
    except subprocess.TimeoutExpired: pass
    for pipe in (proc.stdout, proc.stderr):
        if pipe is not None: pipe.close()


def run_group(argv, *, timeout: float, env=None, stdin=subprocess.DEVNULL, **_) -> subprocess.CompletedProcess:
    """`subprocess.run` with captured text output, but the child leads its own process group. A timeout or any other
    exception kills the whole group, so no server the child started stays behind."""
    proc = subprocess.Popen(argv, env=env, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", start_new_session=True)
    try: out, err = proc.communicate(timeout=timeout)
    except BaseException:
        _kill_group(proc)
        raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


class Budget:
    """All checks share `seconds`. Each check gets at most half of what is left, so one hung check never starves the rest."""

    def __init__(self, seconds: float, clock=time.monotonic, run=run_group):
        self._clock, self._run = clock, run
        self._end = clock() + seconds
        self._check = threading.local()  # share end and late mark of the check that runs in this thread

    def run(self, argv, *, timeout: float | None = None, **kw) -> subprocess.CompletedProcess:
        """The runner for a check: its own timeout, cut to the share of the check."""
        left = getattr(self._check, "until", self._end) - self._clock()
        limit = left if timeout is None else min(timeout, left)
        try:
            if limit <= 0: raise subprocess.TimeoutExpired(argv, 0)
            return self._run(argv, timeout=limit, **kw)
        except subprocess.TimeoutExpired:
            self._check.late = True
            raise

    def tick(self) -> None:
        """For a check that works on local files: call between files. Raises once the share of the check is used, so
        that the check stops itself and cleans up."""
        if self._clock() >= getattr(self._check, "until", self._end):
            self._check.late = True
            raise TimeoutError("out of time")

    def call(self, probe, late=None) -> tuple:
        """(probe(), True), or (late, False) when the check did not finish in its share. The check runs in a daemon
        thread, because a name lookup or a hung disk cannot be interrupted."""
        now = self._clock()
        share = (self._end - now) / 2
        if share < MIN_SHARE_S: return late, False
        done = []

        def work():
            self._check.until, self._check.late = now + share, False
            try: result, error = probe(), None
            except BaseException as exc: result, error = None, exc
            done.append((result, error, self._check.late))

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        thread.join(share + KILL_S)
        if not done: return late, False
        result, error, was_late = done[0]
        if was_late: return late, False
        if error is not None: raise error
        return result, True
