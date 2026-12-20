"""Freehand adapter: independent, subscription-only Codex delegates started through Bash."""
from __future__ import annotations

import hashlib
import contextlib
import json
import math
import os
import re
import runpy
import sys
import stat
from pathlib import Path

try:
    import fcntl
except ImportError:
    fcntl = None

from .paths import InstallPaths, codex_home
from .runtime import run_codex_thread

MODELS = ("astra", "sol", "terra", "luna")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
THREAD_DIR = "freehand-threads"


def guide() -> int:
    print("""Freehand delegation

Freehand delegates are independent Codex processes started through Bash,
not native Agent tools. Send the brief on stdin:

  agents-inc freehand run --model astra|sol|terra|luna --session ID \\
      --agent ID --cwd DIR [--write] [--timeout SECONDS] < brief.txt

Runs are read-only unless --write is given. Each workspace, session and agent
keeps its own Codex thread; run the same command again to continue it.
ChatGPT subscription login only: no prompt is sent when `codex login status`
does not confirm it (exit 3). Exit 75 means a usage or rate limit; do not
retry on an API key. Exit 124 means the timeout expired.
There is no @@ prompt routing and no Claude hook compatibility.
""")
    resolver = Path(__file__).resolve().parents[2] / "skills/speckit-pipeline/scripts/resolve_skill.py"
    if resolver.is_file():
        try:
            resolve = runpy.run_path(str(resolver))["resolve"]
            missing = [phase for phase in ("constitution", "specify", "clarify", "plan", "tasks", "analyze", "implement") if not resolve(phase)]
            print("Spec Kit phase skill files: " + ("missing " + ", ".join(missing) if missing else "available"))
            print("Freehand does not provide native Skill calls; follow available phase instructions manually.")
        except (OSError, KeyError):
            print("Spec Kit phase skill discovery unavailable.")
    else:
        print("Spec Kit phase skill discovery unavailable in this installation.")
    return 0


def _contains(parent: Path, child: Path) -> bool:
    return child == parent or parent in child.parents


def thread_file(paths: InstallPaths, cwd: Path, session: str, agent: str) -> Path:
    """The thread-id file for (resolved cwd, session, agent); refuses symlinked or non-regular state."""
    key = hashlib.sha256(json.dumps([str(cwd), session, agent]).encode()).hexdigest()
    folder = paths.state / THREAD_DIR
    target = folder / key
    if folder.is_symlink() or target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError(f"unsafe Freehand thread state: {target}")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return target


@contextlib.contextmanager
def thread_lock(target: Path):
    """Serialize launches for one thread; leave the lock inode in place."""
    if fcntl is None or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("Freehand thread locking is unavailable on this platform")
    fd = os.open(str(target) + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("unsafe Freehand thread lock")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("Freehand thread already has a running turn") from exc
        yield
    finally:
        os.close(fd)


def run(paths: InstallPaths, args, receipt, supported_efforts: dict[str, list[str]], stream=None) -> int:
    for name, value in (("--session", args.session), ("--agent", args.agent)):
        if not ID_RE.fullmatch(value):
            raise ValueError(f"{name} must be 1-128 letters, digits, '.', '_' or '-', starting with a letter or digit")
    if args.timeout is not None and not (math.isfinite(args.timeout) and args.timeout > 0):
        raise ValueError("--timeout must be a finite number of seconds above 0")
    cwd = Path(os.path.realpath(args.cwd))
    if not cwd.is_dir():
        raise ValueError(f"--cwd is not a directory: {args.cwd}")
    # A workspace that holds, or sits inside, credentials or thread state would expose it to the delegate.
    home = Path(os.path.realpath(paths.home))
    private = (Path(os.path.realpath(codex_home(home))), Path(os.path.realpath(paths.state)))
    if _contains(cwd, home) or any(_contains(cwd, p) or _contains(p, cwd) for p in private):
        raise ValueError(f"--cwd must not contain or sit inside the home, Codex or agents-inc state directory: {cwd}")
    target = thread_file(paths, cwd, args.session, args.agent)
    with thread_lock(target):
        return run_codex_thread(target, args.model, "medium", cwd,
                                stream or sys.stdin, receipt, supported_efforts, write=args.write, tools=True,
                                timeout_s=args.timeout, no_extensions=True, subscription_only=True)
