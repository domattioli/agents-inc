"""D113: `agents-inc repair` runs the host CLI updates that the D52.1 version check found, with stored consent.

`cli_updates` in settings.json is `ask` (default), `auto` or `off`. Only repair calls `run`: doctor, session start
and install update nothing and ask nothing. No shell and no sudo: each command is an argv list built here."""
from __future__ import annotations
import json
import os
import shutil
import subprocess
import sys
import time

from . import hook as host_hook
from . import host_cli
from .paths import InstallPaths

KEY = "cli_updates"
MODES = ("ask", "auto", "off")
TIMEOUT = 600  # one npm or brew update
CATALOG_TIMEOUT = 120
CATALOG_COMMAND = "codex debug models"  # rewrites Codex's models_cache.json; no model call
TAIL = 5  # output lines shown for a failed update


def load_mode(paths: InstallPaths) -> str:
    """The stored mode; `ask` when the file or the value is missing or invalid."""
    try:
        value = json.loads(paths.settings.read_text(encoding="utf-8")).get(KEY)
    except (OSError, ValueError, AttributeError):
        return "ask"
    return value if value in MODES else "ask"


def store_mode(paths: InstallPaths, mode: str) -> None:
    """Keeps every other key. A file that is not a JSON object is left as it is, with one warning."""
    try:
        host_hook.write_setting(paths, KEY, mode)
    except (OSError, RuntimeError) as exc:
        print(f"WARNING: {KEY}={mode} not stored: {exc}")


def update_argv(method: str, tool: str, pkg: str, brew_name: str) -> list[str]:
    """The argv of `host_cli.update_command` for method npm or brew; `tool` is the resolved npm or brew."""
    return [tool, "install", "-g", f"{pkg}@latest"] if method == "npm" else [tool, "upgrade", brew_name]


def run(paths: InstallPaths, flag: str | None = None, *, stdin=None, run=None, fetch=None, path: str | None = None,
        now: float | None = None, env: dict | None = None) -> None:
    """Store `flag` (--cli-updates) when given, then update outdated CLIs as the mode allows. `--yes` is not an input:
    it consents to ~/.claude/settings.json only."""
    stdin = sys.stdin if stdin is None else stdin
    run = subprocess.run if run is None else run
    env = os.environ if env is None else env
    if flag: store_mode(paths, flag)
    mode = flag or load_mode(paths)
    if mode == "off" or host_cli.opted_out(env): return
    if mode == "ask" and not (stdin.isatty() and sys.stdout.isatty()): return  # repair's warning line says it all

    def refresh() -> dict:
        return host_cli.refresh(paths.state, time.time() if now is None else now, fetch=fetch or host_cli._fetch,
                                path=path, run=run)

    ready = []  # (name, installed, latest, command text, argv)
    for name, rec in refresh().items():
        inst, latest = rec.get("installed"), rec.get("latest")
        if not host_cli.is_older(inst, latest): continue
        pkg, brew = host_cli.CLIS[name]
        method = host_cli.install_method(name, pkg, path=path)
        command = host_cli.update_command(method, pkg, brew)
        tool = shutil.which(method, path=path) if method in ("npm", "brew") else None
        if tool:
            ready.append((name, inst, latest, command, update_argv(method, tool, pkg, brew)))
            continue
        why = "" if method == "unknown" else f" ({method} is not on PATH)"  # an unknown method: `command` says so
        print(f"cannot update {name} {inst} < {latest} from here{why}; run by hand: {command}")
    if not ready: return

    if mode == "ask":
        print("Host CLI updates available:")
        for name, inst, latest, command, _argv in ready:
            print(f"  {name} {inst} < {latest}: {command}")
            if name == "codex":
                print(f"    then: {CATALOG_COMMAND} (refreshes the Codex model catalog; no model call)")
        print(f"Run these now? a = always (store cli_updates=auto: run now, and later repairs run codex and claude "
              f"updates without asking, with `{CATALOG_COMMAND}` after a codex one), o = once, N = no (default). "
              "`agents-inc repair --cli-updates off` stops this question. [a/o/N] ", end="", flush=True)
        answer = stdin.readline().strip().lower()
        if answer in ("a", "always"):
            store_mode(paths, "auto")
        elif answer not in ("o", "once"):
            return

    for name, inst, latest, command, argv in ready:
        print(f"running: {command}", flush=True)
        status, output = _execute(run, argv)
        found = (refresh().get(name) or {}).get("installed")  # also rewrites the stored version and binary identity
        if not found or host_cli.is_older(found, latest):
            print(f"WARNING: {name} not updated ({status}); version found: {found or 'unreadable'}, "
                  f"wanted {latest}. Run by hand: {command}")
            for line in output: print(f"    {line}")
            continue
        print(f"updated {name}: {inst} -> {found}")
        if name == "claude":
            print("open Claude Code sessions keep the old version until you restart them.")
        else:
            _refresh_catalog(paths, run, path, env)


def _execute(run, argv: list[str]) -> tuple[str, list[str]]:
    """(how it ended, last output lines). Never raises for a failed or hung process."""
    try:
        out = run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return f"timed out after {TIMEOUT}s", []
    except (OSError, subprocess.SubprocessError) as exc:
        return f"could not start: {exc}", []
    lines = [line for line in ((out.stdout or "") + "\n" + (out.stderr or "")).splitlines() if line.strip()]
    return f"exit {out.returncode}", lines[-TAIL:]


def _refresh_catalog(paths: InstallPaths, run, path: str | None, env) -> None:
    """A new Codex finds the old catalog foreign until it rewrites it. The child writes under the same
    <HOME>/.codex that doctor reads (CODEX_HOME is not followed, D105). Output is discarded."""
    child = {k: v for k, v in env.items() if k != "CODEX_HOME"}
    child["HOME"] = str(paths.home)
    exe = shutil.which("codex", path=path)
    print(f"running: {CATALOG_COMMAND}", flush=True)
    try:
        if exe is None: raise OSError("codex is not on PATH")
        code = run([exe, "debug", "models"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=CATALOG_TIMEOUT, env=child).returncode
        failed = f"exit {code}" if code else ""
    except subprocess.TimeoutExpired:
        failed = f"timed out after {CATALOG_TIMEOUT}s"
    except (OSError, subprocess.SubprocessError) as exc:
        failed = str(exc)
    if failed:
        print(f"WARNING: Codex model catalog not refreshed ({failed}). Run by hand: {CATALOG_COMMAND}")
