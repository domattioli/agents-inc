"""`agents-inc dispatch`: render, lint, snapshot, launch, and verify one delegation (D45, D46, D47).

Only the status line goes to stdout. Everything else lands in the run directory.
"""
from __future__ import annotations
import base64
import contextlib
import hashlib
import hmac
import importlib.util
import io
import json
import os
try:
    import pwd
except ImportError:
    pwd = None
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import stat
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from agents_inc.datafiles import repo_file, repo_root

from . import free_launch, live_events, rules
from .live_events import STDERR_NOTES, EventSink, _stream_run
from .runtime import LIMIT_PATTERN, QUOTA_PATTERN, kill_and_reap
from .read_denylist import SECRET_READ_GLOBS, carried_deny_paths

_LIVE_SINK: EventSink | None = None  # spec 027: events.jsonl writer of the dispatch run in progress
EXIT_CANCELLED = 130  # spec 027 FR-011: the shell's code for a run ended by SIGINT
CANCEL_SIGNALS = tuple(getattr(signal, name) for name in ("SIGTERM", "SIGHUP", "SIGINT") if hasattr(signal, name))
CANCEL_GRACE_S = 5.0  # `--cancel`: seconds between SIGTERM and SIGKILL


class Cancelled(BaseException):
    """A termination signal reached the dispatch run. BaseException: the launch-failed handler must not swallow it."""

REPO_ROOT = repo_root()
SCRIPTS = repo_file("skills/workerbee/scripts")

CODEX_SLUGS = ("astra", "sol", "terra", "luna")
# Exact Claude model ids passed to `claude -p --model`. Keep this the only table.
CLAUDE_MODELS = {"fable": "claude-fable-5-2", "opus": "claude-opus-5-6",
                 "sonnet": "claude-sonnet-5-6", "haiku": "claude-haiku-5-5"}
# Slot placeholder for the snapshot path; the wrapper fills it after capture.
SNAPSHOT_PLACEHOLDER = "<snapshot>"
FREE_SLUGS = ("gemini", "mistral", "openrouter")
DEFAULT_PERMISSION_MODE = "acceptEdits"
EXIT_OK, EXIT_RED, EXIT_USAGE, EXIT_REFUSED = 0, 1, 2, 3
EXIT_BLOCKED, EXIT_QUOTA = 69, 75  # sysexits EX_UNAVAILABLE; the Codex usage-limit code of runtime.run_codex
EXIT_UNVERIFIED = 4  # spec 042 FR-001a: the run measured nothing it could pass or fail (no gates, scope unchecked, gate unrunnable)


def _outcome_state(outcome: str | None) -> str:
    """Spec 042 FR-001: the three-valued verdict of an outcome word: passed, failed or not-checked."""
    if outcome == "green":
        return "passed"
    if outcome in ("red", "snapshot-failed"):
        return "failed"
    return "not-checked"


def _load(name: str, scripts: Path = SCRIPTS):
    path = Path(scripts) / f"{name}.py"
    if Path(scripts) != SCRIPTS:
        _check_pinned(path)
    spec = importlib.util.spec_from_file_location(f"_agents_inc_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# 025 (#104): a dispatch from an agents-inc checkout is judged by the checkout's workerbee scripts, pinned at launch.
PINNED_SCRIPTS = ("check_dispatch_prompt.py", "render_dispatch.py", "dispatch_rungs.py", "pre_dispatch_snapshot.py",
                  "dispatch_schema.py", "check_claims.py")
PINNED_TEMPLATES = ("header.md", "slots.md")  # render_dispatch.py reads these from the directory above its own


class ScriptsTampered(RuntimeError):
    """025 (#104): a trusted copy of a checkout script no longer matches the sha256 recorded at launch."""


CHECKOUT_SCRIPTS_VAR = "AGENTS_INC_CHECKOUT_SCRIPTS"


def scripts_dir(cwd: Path) -> tuple[Path, str]:
    """(<cwd>/skills/workerbee/scripts, "checkout") only when AGENTS_INC_CHECKOUT_SCRIPTS=1 is set on a direct CLI call
    (never in a Worker), cwd holds agents_inc/install/dispatch.py and the workerbee scripts as regular files (a symlink
    counts as missing) and is not inside the installed bundle; else (SCRIPTS, "installed")."""
    if os.environ.get(CHECKOUT_SCRIPTS_VAR) != "1" or os.environ.get("AGENTS_INC_WORKER") == "1":
        return SCRIPTS, "installed"
    scripts = Path(cwd) / "skills/workerbee/scripts"
    probes = [Path(cwd) / "agents_inc/install/dispatch.py"] + [scripts / n for n in PINNED_SCRIPTS]
    if (not Path(cwd).resolve().is_relative_to(REPO_ROOT.resolve())
            and all(p.is_file() and not p.is_symlink() for p in probes)):
        return scripts, "checkout"
    return SCRIPTS, "installed"


def _slot_str(name: str, value) -> str:
    """#131: the string form of a slot that may be structured (FILES_IN_SCOPE and ALLOWLIST arrays, FAN_OUT object)."""
    if isinstance(value, list):
        return "\n".join(str(v) for v in value) if name == "FILES_IN_SCOPE" else ", ".join(str(v) for v in value)
    if isinstance(value, dict):
        return f"width {value.get('width')}, total {value.get('total')}, depth {value.get('depth')}"
    return str(value)


def _pin_scripts(src: Path, run_id: str) -> Path:
    """Copy the checkout scripts (and the render templates) into the run's private trust folder, outside cwd, and
    record each file's sha256 in its trust.json. Return the trusted scripts directory. Raises OSError."""
    folder = _trust_path(run_id)
    dest = folder / "workerbee" / "scripts"
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(folder, 0o700)
    hashes = {}
    for name in PINNED_SCRIPTS + PINNED_TEMPLATES:
        origin = (src if name in PINNED_SCRIPTS else src.parent) / name
        if name in PINNED_TEMPLATES and not (origin.is_file() and not origin.is_symlink()):
            origin = SCRIPTS.parent / name
        data = origin.read_bytes()
        (dest if name in PINNED_SCRIPTS else dest.parent).joinpath(name).write_bytes(data)
        hashes[name] = _sha256_bytes(data)
    (folder / "trust.json").write_text(json.dumps({"schema_version": 1, "scripts_sha256": hashes}, indent=1) + "\n",
                                       encoding="utf-8")
    return dest


def _check_pinned(path: Path, folder: Path | None = None) -> None:
    """Raise ScriptsTampered unless path's sha256 matches scripts_sha256 in <folder>/trust.json; folder defaults to
    the trust folder of a script under <folder>/workerbee/scripts/."""
    try:
        record = json.loads(((folder or path.parent.parent.parent) / "trust.json").read_text(encoding="utf-8"))
        ok = _sha256_bytes(path.read_bytes()) == record["scripts_sha256"][path.name]
    except (OSError, ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise ScriptsTampered(f"{path.name} differs from its trusted record")


def _scripts(spec: dict | None) -> Path:
    """The directory a run loads workerbee scripts from: its trusted copy for a checkout run, else SCRIPTS."""
    if spec and spec.get("scripts_source") == "checkout" and spec.get("scripts_dir"):
        return Path(spec["scripts_dir"])
    return SCRIPTS


def _scripts_tampered(scripts: Path) -> str | None:
    """Why a trusted copy fails its hash check, else None (always None for the installed bundle)."""
    if Path(scripts) == SCRIPTS:
        return None
    try:
        for name in PINNED_SCRIPTS:
            _check_pinned(Path(scripts) / name)
        for name in PINNED_TEMPLATES:
            _check_pinned(Path(scripts).parent / name, Path(scripts).parent.parent)
    except ScriptsTampered as exc:
        return str(exc)
    return None


# Set by _in_worker_scope: (scripts_dir, scripts_source) of the Lead, which a broker Worker inherits and never probes.
_INHERITED_SCRIPTS: tuple | None = None


def default_parent(cwd: Path | None = None) -> Path:
    """<cwd>/.scratch/agents-inc-runs when git ignores <cwd>/.scratch: a delegate under acceptEdits can write
    there, never outside cwd. Else the session scratchpad, TMPDIR, or /tmp."""
    if cwd is not None and Path(cwd).is_dir():  # #154: .scratch need not exist yet; the pane lists it under cwd
        with contextlib.suppress(OSError):
            res = subprocess.run(["git", "-C", str(cwd), "check-ignore", "-q", ".scratch/"], capture_output=True)
            if res.returncode == 0:
                return Path(cwd) / ".scratch" / "agents-inc-runs"
    base = os.environ.get("CLAUDE_SCRATCHPAD") or os.environ.get("TMPDIR") or "/tmp"
    return Path(base) / "agents-inc-runs"


def _run_dir_ignored(parent: Path, cwd: Path) -> bool:
    """025 (#106): False only when parent sits inside cwd and git says it is not ignored. Outside cwd, no git,
    or cwd not a repo: True (the snapshot capture reports a missing repo)."""
    if not parent.is_relative_to(cwd):
        return True
    try:  # trailing slash: a not-yet-created directory still matches a `runs/` rule
        res = subprocess.run(["git", "-C", str(cwd), "check-ignore", "-q", str(parent.relative_to(cwd)) + "/"],
                             capture_output=True)
    except OSError:
        return True
    return res.returncode != 1


HOME_REPO_RE = re.compile(r"agents-inc home repo:\s*(\S+)", re.IGNORECASE)


def resolve_home_repo(home_repo: str | None, cwd: Path | None) -> str | None:
    """D46 ruling 8: --home-repo, then AGENTS_INC_HOME_REPO, then the first `agents-inc home repo: <path>` line
    in <cwd>/AGENTS.md (the path may start with ~)."""
    if home_repo:
        return home_repo
    if os.environ.get("AGENTS_INC_HOME_REPO"):
        return os.environ["AGENTS_INC_HOME_REPO"]
    try:
        text = (Path(cwd) / "AGENTS.md").read_text(encoding="utf-8") if cwd is not None else ""
    except (OSError, UnicodeDecodeError):
        return None
    m = HOME_REPO_RE.search(text)
    return str(Path(m.group(1).strip("`'\"")).expanduser()) if m else None


def new_run_id(model: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", model)  # spec 037: an OpenRouter slug holds `/` and `:`; a run id is one path part
    return f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{safe}-{secrets.token_hex(3)}"


def render(slots_path: Path, model: str | None = None, scripts: Path = SCRIPTS) -> tuple[int, str, str]:
    """Render via render_dispatch.main() in-process; return (rc, prompt, stderr)."""
    module = _load("render_dispatch", scripts)
    out, err = io.StringIO(), io.StringIO()
    saved = sys.argv
    sys.argv = ["render_dispatch.py", "--slots", str(slots_path)] + (["--model", model] if model else [])
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = module.main()
    finally:
        sys.argv = saved
    return rc, out.getvalue(), err.getvalue()


def _handoff_lint(module, path: Path, profile: str | None) -> tuple[int, str]:
    script = Path(os.environ.get("HOME", "")) / ".claude/skills/handoff-lint/scripts/handoff_lint.py"
    if not script.is_file():
        return 0, module.HANDOFF_WARNING + "\n"
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        rc = module.run_handoff_lint(str(path), profile)
    return rc, err.getvalue()


def lint_prompt(path: Path, tier: str | None, model: str | None = None, scripts: Path = SCRIPTS) -> tuple[list, str]:
    """Return (missing contract elements, log). handoff-lint findings are advisory:
    they go to the log (lint.txt) and never add to `missing`, so they never refuse."""
    module = _load("check_dispatch_prompt", scripts)
    missing = module.check(path.read_text(encoding="utf-8"), tier, model=model)
    rc, log = _handoff_lint(module, path, None)
    if rc:
        log = f"handoff-lint advisory (rc={rc}, not a refusal)\n" + log
    return missing, log


def inject_snapshot(prompt: str, snapshot_path: str) -> str:
    """Put the real snapshot path into the prompt: replace every placeholder,
    else append a `SNAPSHOT: <path>` line."""
    if SNAPSHOT_PLACEHOLDER in prompt:
        return prompt.replace(SNAPSHOT_PLACEHOLDER, snapshot_path)
    return prompt.rstrip("\n") + f"\nSNAPSHOT: {snapshot_path}\n"


_CLAIMS_OPEN_RE = re.compile(r"^```claims[ \t]*$")
_CLAIMS_CLOSE_RE = re.compile(r"^```[ \t]*$")


def strip_claims_fences(text: str) -> str:
    """Spec 042 (sol review F1): text inside a claims fence is data for the claim check, never a report control line
    (WORKERS SPAWNED, verdict, gates). One pass; an unclosed fence is dropped to the end of the text."""
    out, inside = [], False
    for line in (text or "").split("\n"):
        if not inside:
            if _CLAIMS_OPEN_RE.match(line):
                inside = True
            else:
                out.append(line)
        elif _CLAIMS_CLOSE_RE.match(line):
            inside = False
    return "\n".join(out)


def lint_report(path: Path, scripts: Path = SCRIPTS) -> tuple[list, str]:
    module = _load("check_dispatch_prompt", scripts)
    missing = module.check_report(strip_claims_fences(path.read_text(encoding="utf-8")))
    rc, log = _handoff_lint(module, path, "report")
    if rc:
        log = f"handoff-lint advisory (rc={rc}, not a refusal)\n" + log
    return missing, log


def snapshot(*args: str, cwd: Path, scripts: Path = SCRIPTS) -> tuple[int, str]:
    script = Path(scripts) / "pre_dispatch_snapshot.py"
    if Path(scripts) != SCRIPTS:
        _check_pinned(script)
    res = subprocess.run([sys.executable, str(script), *args],
                         cwd=str(cwd), capture_output=True, text=True, encoding="utf-8")
    return res.returncode, res.stdout + res.stderr


SNAPSHOT_SKIPPED = "skipped"  # run.json `snapshot` value when no capture ran
SNAPSHOT_SKIP_REASON = "non-git cwd, read-only delegate"
READ_ONLY_MODES = ("default", "plan")
READ_ONLY_TOOLS = ("Read", "Glob", "Grep")
# Deny rules win over any allow rule (user settings included), so a read-only Claude delegate cannot write or run shell.
READ_ONLY_DENY = ("Bash", "Edit", "Write", "MultiEdit", "NotebookEdit", "WebFetch", "WebSearch", "Agent", "Task")
NON_GIT_FIX = ("dispatch from a git repository and put the files to read in a git-ignored .scratch/<task>/ inside it")


_GIT_LOCATORS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_CEILING_DIRECTORIES")


def _git_rev_parse(cwd, strip: bool):
    env = {k: v for k, v in os.environ.items() if k != "LANGUAGE" and not (strip and k in _GIT_LOCATORS)}
    env["LC_ALL"] = "C"  # the "not a git repository" match below needs git's English message
    return subprocess.run(["git", "-C", str(cwd), "rev-parse", "--is-inside-work-tree"],
                          capture_output=True, text=True, env=env, encoding="utf-8")


def in_git_work_tree(cwd) -> bool | None:
    """True inside a git work tree (any subdirectory too); False only on a clear "not a git repository" answer; None
    for any other failure (git missing, dubious ownership, ...): the caller then keeps the base behaviour and captures.
    An exported GIT_DIR or GIT_WORK_TREE that makes git report a work tree counts as git (the capture inherits it too);
    otherwise the answer comes from git without GIT_DIR, GIT_WORK_TREE and GIT_CEILING_DIRECTORIES."""
    try:
        if any(k in os.environ for k in ("GIT_DIR", "GIT_WORK_TREE")):
            res = _git_rev_parse(cwd, strip=False)
            if res.returncode == 0 and res.stdout.strip() == "true":
                return True
        res = _git_rev_parse(cwd, strip=True)
    except OSError:
        return None
    if res.returncode == 0:
        return True if res.stdout.strip() == "true" else None  # inside .git itself: not a work tree, let capture decide
    if "not a git repository" not in res.stderr.lower():
        return None
    # A .git entry git cannot use (say a gitfile pointing to a missing gitdir) is a broken repository, not a plain
    # folder: keep the base path, whose capture fails as before. Only no .git entry on the way up counts as non-git.
    start = Path(os.path.abspath(cwd))
    if any(os.path.lexists(p / ".git") for p in (start, *start.parents)):
        return None
    return False


def _ident(path) -> tuple | None:
    """(st_dev, st_ino) of path after symlinks, or None: the same folder has one identity whatever its spelling."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_dev, st.st_ino)


def _chain(path) -> list[Path]:
    """path (symlinks resolved) and each of its ancestors, nearest first."""
    real = Path(os.path.realpath(path))
    return [real, *real.parents]


def broad_cwd(cwd) -> str | None:
    """Non-git skip path only: the refusal text when cwd must not be the delegate's working folder, else None.
    Folders are compared by identity (st_dev, st_ino), never by spelling, so case variants and symlinks match.
    Refused: the filesystem root; home and every ancestor of home; anything inside home whose first folder below home
    is hidden (a dot-directory) or is Library, or is a runtime.HARD_DENY entry; and a cwd that holds the real target of
    a protected folder (HARD_DENY, .codex, .claude) that is a symlink. Known limit: a copy of home on another volume."""
    from .runtime import HARD_DENY
    chain = _chain(cwd)
    ids = [_ident(p) for p in chain]
    here = ids[0]
    if here is None:
        return None  # a missing cwd fails later with its own error
    if here == _ident(chain[-1]):
        return f"cwd {chain[0]} is the filesystem root; a non-git dispatch never runs there"
    # macOS reports the Data volume (a firmlink target) as no mount point, so name the system volume folders too
    if os.path.ismount(chain[0]) or here in {_ident("/System/Volumes"), _ident("/System/Volumes/Data")}:
        return (f"cwd {chain[0]} is a mount point (a whole volume, such as /System/Volumes/Data or an external disk "
                "root); a non-git dispatch never runs there; pick a folder inside it")
    homes: list[Path] = []
    try:
        homes.append(Path(pwd.getpwuid(os.getuid()).pw_dir))
    except (AttributeError, KeyError, OSError):
        pass
    homes.append(Path.home())  # $HOME, which can differ from the account's home
    for home in dict.fromkeys(homes):
        why = _broad_for_home(home, chain, ids, here, HARD_DENY)
        if why:
            return why
    return None


def _broad_for_home(home: Path, chain, ids, here, hard_deny) -> str | None:
    if here in {_ident(p) for p in _chain(home)}:
        return (f"cwd {chain[0]} is the home directory or a parent of it, where credentials and agent config live; "
                "a non-git dispatch never runs there; pick a project folder")
    home_id = _ident(home)
    protected_names = dict.fromkeys((".codex", ".claude", "Library") + tuple(hard_deny))
    protected = {_ident(home / n) for n in protected_names} - {None}
    if home_id in ids[1:]:
        top = chain[ids.index(home_id) - 1]  # the first folder below home on cwd's real path
        if top.name.startswith(".") or _ident(top) in protected:
            return (f"cwd {chain[0]} is inside {top}, a hidden or system folder at the top of home that can hold "
                    "credentials; a non-git dispatch never runs there")
    try:
        dot_entries = [home / n for n in os.listdir(home) if n.startswith(".")]
    except OSError:
        dot_entries = []
    for entry in dict.fromkeys([home / n for n in protected_names] + dot_entries):
        target = _ident(entry)
        if target is not None and target in ids:  # cwd is at or under the real target of a hidden or protected folder
            return (f"cwd {chain[0]} is inside {os.path.realpath(entry)}, the real location of {entry}; a non-git "
                    "dispatch never runs there")
    for name in dict.fromkeys((".codex", ".claude") + tuple(hard_deny)):
        entry = home / name
        if entry.is_symlink() and here in {_ident(p) for p in _chain(entry)}:
            return (f"cwd {chain[0]} contains {os.path.realpath(entry)}, the real location of {entry}; a non-git "
                    "dispatch never runs in a folder that holds it; pick a folder that does not")
    return None


def broad_cwd_refusal(why: str) -> str:
    return why


def write_capability(kind: str | None, spec: dict, bash_allow=(), check_grants: bool = False) -> str | None:
    """None when the delegate provably cannot write (enforced by its sandbox or tool set), else why it can or why
    read-only cannot be established. check_grants (resume): also require the recorded Claude grants to be read-only."""
    if spec.get("gate_commands"):
        return "GATES run commands after the turn"
    if spec.get("lead_dir") or spec.get("lead_workers"):
        return "a Lead runs Workers"
    if kind == "free":
        return None  # the wrapper sends text to the provider; the provider has no file or shell access
    if kind == "codex":  # write False: the Codex permission profile grants no writes (reads: D93 read parity, runtime.permission_profile)
        return None if spec.get("codex_write") is False else "Codex write access is on (CODEX_WRITE, or PERMISSION_MODE acceptEdits/bypassPermissions)"
    if kind == "claude":
        mode = spec.get("permission_mode")
        if mode not in READ_ONLY_MODES:
            return f"PERMISSION_MODE {mode} lets it edit; use default or plan"
        if bash_allow:
            return "BASH_ALLOW grants shell commands"
        if check_grants:
            allowed, denied = spec.get("allowed_tools"), spec.get("disallowed_tools") or []
            if allowed is None or any(t not in READ_ONLY_TOOLS for t in allowed) or any(t not in denied for t in READ_ONLY_DENY):
                return "recorded tool grants are not the read-only set"
        return None
    return f"unknown delegate kind {kind!r}"


def non_git_refusal(cwd, why: str) -> str:
    return f"cwd {cwd} is not inside a git work tree and the delegate is not read-only ({why}); {NON_GIT_FIX}"


_VERIFY_CMD_RE = re.compile(r"`[^`]*pre_dispatch_snapshot\.py verify [^`]*`")


def strip_snapshot_skipped(prompt: str) -> str:
    """No snapshot exists: drop the placeholder text and verify command, and say plainly that no write check runs."""
    prompt = free_launch._SNAPSHOT_SPAN_RE.sub("none (cwd is not a git repository; no snapshot write check runs)", prompt)
    prompt = _VERIFY_CMD_RE.sub("the snapshot write check (skipped: no snapshot in a non-git cwd)", prompt)
    prompt = prompt.replace(SNAPSHOT_PLACEHOLDER, "none")
    return prompt.rstrip("\n") + f"\nSNAPSHOT: skipped ({SNAPSHOT_SKIP_REASON}); you have read-only tools and must not write.\n"


def allow_paths(files_in_scope: str) -> list[str]:
    """Paths named in the FILES_IN_SCOPE slot; prose such as "none (read-only)" yields nothing."""
    out = []
    for token in re.split(r"[\s,;]+", files_in_scope or ""):
        token = token.strip("`'\"()")
        if token and ("/" in token or "." in token) and not token.endswith((":", ".")):  # "Read:", "file." are prose
            out.append(token)
    return out


def outside_cwd_paths(text: str, cwd: Path) -> list[str]:
    """Tokens of `text` that start with /, ~/ or ../ and resolve outside `cwd` (a Codex delegate cannot read them)."""
    out = []
    for token in re.split(r"[\s,;]+", text or ""):
        token = token.strip("`'\"()[]<>").rstrip(":.")
        if len(token) < 2 or token.startswith("//") or not token.startswith(("/", "~/", "../")):
            continue
        try:
            path = Path(os.path.expanduser(token))
            path = (path if path.is_absolute() else Path(cwd) / path).resolve()
        except (OSError, RuntimeError):
            continue
        if path != Path(cwd).resolve() and Path(cwd).resolve() not in path.parents and token not in out:
            out.append(token)
    return out


def scope_globs(files_in_scope: str) -> list[str]:
    """Tokens of FILES_IN_SCOPE that hold a glob character. The scope gate compares exact paths, so a glob never matches."""
    tokens = (t.strip("`'\"()") for t in re.split(r"[\s,;]+", files_in_scope or ""))
    return [t for t in tokens if t and any(ch in t for ch in "*?[")]


def claude_argv(model: str, permission_mode: str, resume: str | None = None, effort: str | None = None,
                allowed: list | None = None, disallowed: list | None = None, read_only: bool = False) -> list[str]:
    exe = shutil.which("claude") or "claude"
    argv = [exe, "-p", "--model", CLAUDE_MODELS[model], "--permission-mode", permission_mode,
            "--output-format", "stream-json", "--verbose"]
    if effort:
        argv += ["--effort", effort]
    if resume:
        argv += ["--resume", resume]
    if allowed:
        argv += ["--allowedTools", *allowed]
    if disallowed:
        argv += ["--disallowedTools", *disallowed]
    # non-git skip path: only these built-in tools exist. --restricted (CLI-enforced) confines Read, Glob and Grep to
    # cwd after symlink resolution and ignores user, project and local settings files (so their hooks too).
    if read_only:
        argv += ["--tools", ",".join(READ_ONLY_TOOLS), "--setting-sources", "user", "--restricted"]
    return argv


def _bash(prefix: str) -> list[str]:
    """The two Bash rules for one command prefix: the bare command and the command with arguments."""
    return [f"Bash({prefix})", f"Bash({prefix} *)"]


# D60: (allowed, disallowed) of the Claude Lead whose broker runs this Worker, else None. Set by _in_worker_scope.
_GRANT_CEILING: tuple | None = None


def _verifier_rules(spec: dict, run_dir) -> list[str]:
    """The two snapshot-verifier Bash pairs of one run; their paths are run-specific."""
    snap = spec["snapshot"]
    return (_bash(f"python3 {run_dir}/pre_dispatch_snapshot.py verify {snap}")
            + _bash(f"python3 skills/workerbee/scripts/pre_dispatch_snapshot.py verify {snap}"))


def tool_grants(spec: dict, gates: list | None, bash_allow: list, run_dir, read_only: bool = False) -> tuple[list, list]:
    """Per-run Claude tool grants (D58): (allowed, disallowed), order-preserving and deduplicated. Test runners only
    when FILES_IN_SCOPE names paths. Never grants `agents-inc` Bash. Under a Lead's broker (D60, _GRANT_CEILING) a
    runner is kept only when the Lead has it, GATES argv is not granted (broker children skip gates), and the
    disallowed list gains the Lead's. read_only (non-git cwd, snapshot skipped): Read, Glob, Grep; writes and shell denied."""
    ceiling = _GRANT_CEILING
    if read_only:
        return list(READ_ONLY_TOOLS), list(dict.fromkeys(READ_ONLY_DENY + (tuple(ceiling[1]) if ceiling else ())))
    allowed = ["Read", "Glob", "Grep"]
    for prefix in ("git status", "git diff", "git log", "git show", "git ls-files", "git check-ignore"):
        allowed += _bash(prefix)
    allowed += ["Bash(claude --help)"]
    allowed += _verifier_rules(spec, run_dir)
    if spec["gates"]["allow"]:
        for prefix in ("python3 -m unittest", "python3 -m pytest", "pytest"):
            allowed += [r for r in _bash(prefix) if ceiling is None or r in ceiling[0]]
    if ceiling is None:
        allowed += [f"Bash({shlex.join(g['argv'])})" for g in gates or []]
    for prefix in bash_allow:
        allowed += _bash(prefix)
    disallowed = (_bash("git push") + _bash("git commit") + _bash("sudo") + ["WebFetch", "WebSearch", "Agent", "Task"]
                  + (list(ceiling[1]) if ceiling else []))
    return list(dict.fromkeys(allowed)), list(dict.fromkeys(disallowed))


def grants_section(allowed: list, disallowed: list, bash_allow: list, permission_mode: str | None = None,
                   read_only: bool = False, ask: bool = False) -> str:
    """The GRANTS block rendered into every Claude delegate prompt so a missing grant reads as one (#54)."""
    prefixes = ", ".join(f"`{p}`" for p in bash_allow) or "none"
    text = ("\nGRANTS (fixed by dispatch for this run; the harness allows exactly these tools):\n"
            f"ALLOWED: {', '.join(allowed) or 'none'}\n"
            f"BASH_ALLOW prefixes (each also allowed with arguments): {prefixes}\n"
            f"DENIED: {', '.join(disallowed) or 'none'}\n"
            "A call outside ALLOWED stops with a harness message such as \"This command requires approval\": that is a "
            "missing grant, not a policy refusal. Never route around it. If the task needs the call, stop, record the exact "
            "command, and hand back; if it is incidental, continue and report it. "
            "A refused command is reported by dispatch with the BASH_ALLOW prefix that would allow it. "
            + ((f"No shell: this run has Read, Glob and Grep{' and the ask_lead tool (' + ASK_TOOL + ')' if ask else ''} "
                "only.\n") if read_only else
               "One plain command per Bash call: no cd, &&, ;, pipes, loops, or shell variables; a compound command "
               "matches no grant.\n"))
    if permission_mode == "acceptEdits":
        text += "Edit and Write on files under --cwd come from PERMISSION_MODE acceptEdits: they work though ALLOWED does not list them.\n"
    return text


def ceiling_violation(allowed: list, own: list = ()) -> str | None:
    """D60: the first allowed rule the Lead does not hold, else None. own: this run's verifier rules (run-specific)."""
    if _GRANT_CEILING is None:
        return None
    return next((r for r in allowed if r not in _GRANT_CEILING[0] and r not in own), None)


# D51 Claude Worker confinement (mirrors D49), applied only under the broker.
WORKER_PATH = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"
# USER is required: without it `claude auth status` reports loggedIn false (keychain account lookup).
WORKER_ENV_KEYS = ("HOME", "USER", "TERM", "LANG", "TMPDIR")
SECRET_ENV_RE = re.compile(r"KEY|TOKEN|SECRET", re.IGNORECASE)
SANDBOX_EXEC = "/usr/bin/sandbox-exec"
# Same-vendor exception: ~/.claude stays readable and writable for the Claude Worker; ~/.codex is denied.
CLAUDE_WORKER_DENY = (".ssh", ".config", ".codex-bridge", ".codex", ".local", ".aws", ".gnupg", ".netrc")

# #94: a broker Claude Worker already runs under our seatbelt. Its own Claude Code Bash sandbox would nest sandbox-exec
# (rc 71, sandbox_apply: Operation not permitted), so the Worker turns that sandbox off for itself.
WORKER_SETTINGS = '{"sandbox": {"enabled": false}}'


def worker_settings_arg(base: bool, read_only: bool) -> str | None:
    """The single --settings JSON value: WORKER_SETTINGS when base, plus Read denies for secret files when read_only."""
    if not (base or read_only):
        return None
    settings = json.loads(WORKER_SETTINGS) if base else {}
    if read_only:
        deny = settings.setdefault("permissions", {}).setdefault("deny", [])
        deny += [f"Read({g})" for g in SECRET_READ_GLOBS]
    return json.dumps(settings)
# #94: AGENTS_INC_ALLOW_SANDBOXED=1 lets dispatch start inside another sandbox (tests, a caller that knows better).
ALLOW_SANDBOXED_ENV = "AGENTS_INC_ALLOW_SANDBOXED"
SANDBOX_FIX = ('do not retry unchanged; ask the operator to add {"sandbox": {"excludedCommands": ["agents-inc dispatch *"]}} to '
               '<project>/.claude/settings.local.json or the user-wide Claude Code settings file, then rerun '
               '`agents-inc dispatch` as one plain command: no cd, &&, ;, pipe, redirect, heredoc, $(...) or env prefix. '
               'The session never disables the sandbox (no dangerouslyDisableSandbox) and never edits settings files itself; '
               'hand the setting to the operator.')
CODEX_NESTED_FIX = "Codex nesting fails (rc 71); " + SANDBOX_FIX
# A caller inside Codex Desktop's own sandbox: excludedCommands is a Claude Code setting and does not apply there.
CODEX_DESKTOP_FIX = "Codex nesting fails (rc 71); use approved elevation or terminal; do not retry unchanged"
PROBE_HOST, PROBE_TIMEOUT = "api.anthropic.com", 2.0
_SANDBOX_NOTE: dict = {}  # run.json fields launch() sets when it proceeds inside a Claude Code sandbox


class CallerSandboxed(RuntimeError):
    """#94: dispatch itself runs inside another sandbox: the delegate would lose its network, so no child starts."""

    def __init__(self, where="", fix=None, code="caller-sandboxed"):
        super().__init__(where)
        self.fix, self.code = fix, code


def caller_sandbox(env=None, honor_override: bool = True) -> str | None:
    """#94: name the sandbox this dispatch process runs in, else None. ALLOW_SANDBOXED_ENV=1 skips the check unless
    honor_override is False (the operator-only refusal for run, repair and install never takes the override; sol 0.9.0 #12)."""
    env = os.environ if env is None else env
    if honor_override and env.get(ALLOW_SANDBOXED_ENV) == "1":
        return None
    if env.get("SANDBOX_RUNTIME"):
        return "SANDBOX_RUNTIME is set (Claude Code Bash sandbox)"
    if env.get("CODEX_SANDBOX"):
        return "CODEX_SANDBOX is set (Codex sandbox)"
    return None


def api_reachable(env=None, timeout: float = PROBE_TIMEOUT, target: str = PROBE_HOST, port: int = 443) -> bool:
    """HTTP CONNECT to target:port through HTTPS_PROXY. True only on a 200 status line; anything else is False."""
    import base64 as _b64, socket, urllib.parse
    env = os.environ if env is None else env
    raw = env.get("HTTPS_PROXY") or env.get("https_proxy")
    if not raw:
        return False
    try:
        u = urllib.parse.urlsplit(raw if "//" in raw else "//" + raw)
        host, pport = u.hostname, u.port
        if not host or not pport:
            return False
        head = f"CONNECT {target}:{port} HTTP/1.1\r\nHost: {target}:{port}\r\n"
        if u.username is not None:
            cred = f"{urllib.parse.unquote(u.username)}:{urllib.parse.unquote(u.password or '')}"
            head += "Proxy-Authorization: Basic " + _b64.b64encode(cred.encode()).decode() + "\r\n"
        with socket.create_connection((host, pport), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall((head + "\r\n").encode())
            buf = b""
            while b"\n" not in buf and len(buf) < 4096:
                chunk = sock.recv(1024)
                if not chunk:
                    break
                buf += chunk
        parts = buf.split(b"\n", 1)[0].decode("latin-1").split()
        return len(parts) >= 2 and parts[1] == "200"
    except Exception:
        return False


def worker_env(exe: str, base: dict | None = None) -> dict:
    """Explicit minimal env for a broker-launched Claude Worker: fixed PATH plus the claude directory,
    HOME, USER, TERM, LANG, TMPDIR. Nothing else passes, so no *KEY*/*TOKEN*/*SECRET* or bridge token."""
    base = os.environ if base is None else base
    env = {"PATH": WORKER_PATH + ":" + os.path.dirname(os.path.abspath(exe))}
    for key in WORKER_ENV_KEYS:
        if key in base:
            env[key] = base[key]
    env["AGENTS_INC_WORKER"] = "1"
    if env.get("TMPDIR"):
        tmp = env["TMPDIR"].rstrip("/")
        env["XDG_CACHE_HOME"] = tmp + "/cache"
        env["npm_config_cache"] = tmp + "/npm"
        env["PIP_CACHE_DIR"] = tmp + "/pip"
    return {k: v for k, v in env.items() if not SECRET_ENV_RE.search(k)}


def _sb(path) -> str:
    text = os.path.realpath(str(path))
    if any(ch in text for ch in ('"', "\\", "\n")):
        raise ValueError(f"path not expressible in sandbox profile: {text!r}")
    return text


# ~/.claude subpaths a Claude Worker may read and write; everything else under ~/.claude and
# ~/.claude.json* is denied (no credentials or api key cache in reports). Login comes from the keychain.
CLAUDE_HOME_ALLOW = ("projects", "todos", "statsig")
# Read-only: settings.json hooks run scripts from here; an unreadable hook fails closed and blocks tools.
# settings.json is read-only so a Worker cannot persist hooks for later unsandboxed sessions.
CLAUDE_HOME_READ = ("scripts", "settings.json")


_SANDBOX_OK: bool | None = None  # probe result, cached for the process


def sandbox_available() -> bool:
    """True when sandbox-exec exists and can start a process. Inside another sandbox it exists but fails."""
    global _SANDBOX_OK
    if sys.platform != "darwin" or not os.access(SANDBOX_EXEC, os.X_OK):
        return False
    if _SANDBOX_OK is None:
        try:
            probe = subprocess.run([SANDBOX_EXEC, "-p", "(version 1)(allow default)", "/usr/bin/true"],
                                   capture_output=True, timeout=10)
            _SANDBOX_OK = probe.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _SANDBOX_OK = False
    return _SANDBOX_OK


def _turn_timeout() -> float | None:
    """Per-turn deadline in seconds: AGENTS_INC_TURN_TIMEOUT_S, default 3600; 0 (or a bad value) means none."""
    raw = os.environ.get("AGENTS_INC_TURN_TIMEOUT_S", "3600")
    try:
        value = float(raw)
    except ValueError:
        value = 3600.0
    return value if value > 0 else None


def claude_scratch_dir() -> str:
    """Claude Code's Bash tool scratch root (/private/tmp/claude-<uid>); the only /private/tmp write grant."""
    return f"/private/tmp/claude-{os.getuid()}"


# #94: with the Worker's Bash sandbox off (WORKER_SETTINGS), Claude Code writes its shell cwd file to /tmp/claude-<hex>-cwd.
CLAUDE_CWD_FILE_RE = r"^/private/tmp/claude-[0-9a-f]+-cwd$"


def _ancestors_between(root: Path, leaf: Path) -> list[Path]:
    """Folders from `root` down to, not including, `leaf`. Empty when `leaf` is not strictly inside `root`."""
    if root == leaf or root not in leaf.parents:
        return []
    return [root] + [p for p in reversed(leaf.parents) if root in p.parents and p != leaf]


def claude_sandbox_profile(cwd: Path, home: Path, tmpdir: str, deny_paths: tuple = (), write_ok: tuple = (),
                           read_ok: tuple = ()) -> str:
    """sandbox-exec profile: writes only to cwd, the child tmpdir, claude_scratch_dir(), /dev, the login keychain,
    Claude Code's /tmp/claude-<hex>-cwd file, and the CLAUDE_HOME_ALLOW subpaths; reads and writes denied under the
    D49 home deny list, ~/.claude.json*,
    and ~/.claude outside CLAUDE_HOME_ALLOW. deny_paths (the broker run directory, the Lead's isolated CODEX_HOME) are
    unreadable and unwritable except the child's own tmpdir, even when they sit under a granted cwd.
    D54: write_ok (the ask_lead channel) is also readable and writable; read_ok files (the ask_lead server and its
    config) are readable only."""
    h = _sb(home)
    claude_ok = [f"{h}/.claude/{name}" for name in CLAUDE_HOME_ALLOW]
    writable = [_sb(cwd), _sb(tmpdir), claude_scratch_dir(), f"{h}/Library/Keychains", "/dev"] + claude_ok
    writable += [_sb(w) for w in write_ok]
    keep = " ".join(f'(require-not (subpath "{w}"))' for w in writable)
    keep += f' (require-not (regex #"{CLAUDE_CWD_FILE_RE}"))'
    deny = " ".join(f'(subpath "{h}/{name}")' for name in CLAUDE_WORKER_DENY)
    claude_read = claude_ok + [f"{h}/.claude/{name}" for name in CLAUDE_HOME_READ]
    claude_keep = " ".join(f'(require-not (subpath "{w}"))' for w in claude_read)
    holes = "".join(f' (require-not (subpath "{_sb(p)}"))' for p in (tmpdir,) + tuple(write_ok))
    holes += "".join(f' (require-not (literal "{_sb(p)}"))' for p in read_ok)
    broker_deny = "".join(
        f'(deny file-read* file-write* (require-all (subpath "{_sb(d)}"){holes}))\n'
        for d in deny_paths)
    claude_write_denies = " ".join(f'(subpath "{h}/.claude/{n}")' for n in CLAUDE_HOME_READ)
    # #103: a path walk (git's realpath) stats every folder above a hole; metadata only, no names or contents.
    holes_at = [Path(_sb(p)) for p in (tmpdir,) + tuple(write_ok) + tuple(read_ok)]
    meta = []
    for d in deny_paths:
        for hole in holes_at:
            for a in _ancestors_between(Path(_sb(d)), hole):
                if str(a) not in meta:
                    meta.append(str(a))
    meta_allow = "".join(f'(allow file-read-metadata (literal "{a}"))\n' for a in meta)
    read_ok_write_deny = "".join(f'(deny file-write* (literal "{_sb(p)}"))\n' for p in read_ok)  # D4: holes lift write denies
    return ("(version 1)\n(allow default)\n"
            f"(deny file-write* (require-all {keep}))\n"
            + broker_deny + meta_allow + read_ok_write_deny +
            f"(deny file-read* file-write* {deny})\n"
            f'(deny file-read* file-write* (regex #"^{re.escape(h)}/\\.claude\\.json"))\n'
            f'(deny file-read* file-write* (require-all (subpath "{h}/.claude") {claude_keep}))\n'
            f'(deny file-write* {claude_write_denies})\n')


def _child_tmp(run_dir: Path, resume_turn: bool = False) -> Path:
    """Broker-owned per-child temp dir; the Worker's only TMPDIR (never inherited /tmp)."""
    tmp = Path(run_dir) / "tmp"
    if resume_turn and tmp.is_dir() and not tmp.is_symlink():
        return tmp.resolve()  # a resumed turn reuses the child's TMPDIR
    tmp.mkdir(mode=0o700)
    return tmp.resolve()


# D54 ask_lead channel: <child>/ask is the only broker-side path a Worker may write; the server script and its
# Claude config sit beside it, read-only to the Worker.
ASK_DIR = "ask"
WORKER_MCP = Path(__file__).resolve().parent / "worker_mcp.py"
ASK_TOOL = "mcp__agents_inc__ask_lead"
ASK_LEAD_NOTE = ("\nLEAD CHANNEL: to ask your Lead a question while you work, call the `ask_lead` tool of the `agents_inc` "
                 "MCP server (Claude: `mcp__agents_inc__ask_lead`; Codex: first call `tool_search` with query "
                 "\"agents_inc\", then `mcp__agents_inc__ask_lead`). It waits up to 30 minutes for the answer. "
                 "The Lead cannot message you otherwise.\n")


def _ask_channel(run_dir: Path, rid: str) -> dict:
    """Create <child>/ask and refresh the server copy and its Claude config (rewritten on every turn, so a
    Worker edit never survives into the next one). Return the paths the launch needs."""
    from .runtime import MCP_TOOL_TIMEOUT_SEC
    child = Path(run_dir)
    ask = child / ASK_DIR
    if ask.is_symlink():
        raise RuntimeError("ask-channel-is-symlink")
    ask.mkdir(mode=0o700, exist_ok=True)
    script = child / "worker_mcp.py"
    _replace_text(script, WORKER_MCP.read_text(encoding="utf-8"))
    args = [str(script.resolve()), "--run-dir", str(ask.resolve()), "--request-id", rid]
    config = child / "worker_mcp.json"
    _replace_text(config, json.dumps({"mcpServers": {"agents_inc": {
        "type": "stdio", "command": sys.executable, "args": args, "timeout": MCP_TOOL_TIMEOUT_SEC * 1000}}}, indent=1) + "\n")
    return {"ask": ask.resolve(), "script": script.resolve(), "config": config.resolve(), "rid": rid}


CODEX_WRITE_MODES = ("acceptEdits", "bypassPermissions")


def codex_write(slots: dict) -> bool:
    """A Codex delegate gets what a Claude subagent gets: tools and write access to cwd whenever PERMISSION_MODE
    (default acceptEdits) lets a Claude delegate edit. Slot CODEX_WRITE: no (or false) opts out; yes forces it on."""
    explicit = str(slots.get("CODEX_WRITE", "")).strip().lower()
    if explicit in ("yes", "true"):
        return True
    if explicit in ("no", "false"):
        return False
    return (slots.get("PERMISSION_MODE") or DEFAULT_PERMISSION_MODE) in CODEX_WRITE_MODES


def codex_network(slots: dict) -> bool:
    """#66: slot CODEX_NETWORK: yes (or true) gives a Codex delegate's tool commands outbound network access.
    Off by default. It needs tools, so it takes effect only with codex_write."""
    return str(slots.get("CODEX_NETWORK", "")).strip().lower() in ("yes", "true")


LEAD_NOTE_CODEX = ("\nWORKERS (D57): you may run Workers ({roster}) with the `agents_inc` MCP server's `dispatch`, `wait`, "
                   "`status`, `resume` and `answer` tools (Codex: call `tool_search` with query \"agents_inc\" first if they "
                   "are not listed). The `dispatch` tool description lists every slot a Worker request needs. Skill files "
                   "under ~/.agents/skills and ~/.local are not readable in this sandbox and are not needed: this prompt and "
                   "the tool descriptions carry the contract.\n")
LEAD_NOTE_CLAUDE = ("\nWORKERS (D60): you may run Workers ({roster}) with the `agents_inc` MCP server's tools "
                    "`mcp__agents_inc__dispatch`, `mcp__agents_inc__wait`, `mcp__agents_inc__status`, "
                    "`mcp__agents_inc__resume` and `mcp__agents_inc__answer`. The `dispatch` tool description lists every "
                    "slot a Worker request needs. A Worker runs one at a time and never leads: send its FAN_OUT as "
                    "'width 0, total 0, depth 0'. The Agent tool is not a route (D59); `agents-inc` is not a Bash command "
                    "for you.\n")
LEAD_RUNGS = ("astra", "sol", "terra", "fable", "opus", "sonnet")  # models that may lead; luna and haiku never lead (D102 item 3)
LEAD_TOOLS = tuple(f"mcp__agents_inc__{t}" for t in ("dispatch", "status", "wait", "resume", "answer"))


def lead_roster(model: str, slots: dict, fan_out: dict | None, scripts: Path = SCRIPTS) -> list[str]:
    """#68 (D57, D60): a Codex or Claude delegate gets the broker on the same terms as a Claude delegate gets subagents: a FAN_OUT
    total above 0 (and, for Claude, depth above 0) and models named in SUB-DELEGATE MODEL ALLOWLIST. D102 (amends D46.3):
    affirmative allowlist entries only; higher rungs (upward call) plus D46.3 lower rungs (Associate: Junior only); never the
    Lead's own rung (a peer needs the operator's kickoff choice, D46.2). Empty list: no broker."""
    if model not in LEAD_RUNGS or not fan_out or fan_out.get("total", 0) <= 0:
        return []
    if _kind(model) == "claude" and fan_out.get("depth", 0) <= 0:
        return []
    rungs = _load("dispatch_rungs", scripts)
    text = _affirmative_allowlist(_slot_str("ALLOWLIST", slots.get("ALLOWLIST", "")))
    named = [m for m in (*CODEX_SLUGS, *CLAUDE_MODELS) if m in text]
    mine = rungs.LADDER.index(rungs.MODEL_RUNG[model])

    def allowed(m: str) -> bool:
        theirs = rungs.LADDER.index(rungs.MODEL_RUNG[m])
        if theirs > mine:  # D102 upward call
            return True
        # D46.3 downward; a same-rung peer is a kickoff choice for the operator (D46.2), never a nested grant
        return theirs < mine and (rungs.MODEL_RUNG[model] != "workhorse" or rungs.MODEL_RUNG[m] == "grunt")
    return [m for m in named if m in rungs.MODEL_RUNG and allowed(m)]


_ALLOWLIST_NEG_RE = re.compile(r"\b(?:never|not|no|none|nor|except|excluding|exclude[sd]?|forbid(?:den)?|without|avoid|"
                               r"den(?:y|ied)|disallow(?:ed)?|ban(?:ned)?|block(?:ed)?|prohibit(?:ed)?|don't|can't|cannot|mustn't)\b")
_ALLOWLIST_FILLER = {"only", "grunt", "workhorse", "orchestrator", "executive", "rung",
                     "junior", "associate", "senior", "principal"}  # D110: old and new rung labels


def _affirmative_allowlist(text: str) -> set[str]:
    """Fail-closed ALLOWLIST grammar: split into sentences (';', newline, sentence end); a sentence with any negation or
    forbid word grants nothing; split the rest into items (',', '/', 'and'); after dropping `only`, a rung label,
    parentheses, dashes and colons, every non-empty item must be exactly one model nickname, else the whole sentence grants
    nothing (so "skip opus and sol" never grants sol)."""
    granted = set()
    for sentence in re.split(r"[;\n]|\.(?:\s|$)", text.lower()):
        if _ALLOWLIST_NEG_RE.search(sentence):
            continue
        names = []
        for item in re.split(r",|/|\band\b", sentence):
            words = [w.strip("-") for w in re.split(r"[\s():]+", item)]
            words = [w for w in words if w and w not in _ALLOWLIST_FILLER]
            if not words:
                continue
            if len(words) != 1 or (words[0] not in CODEX_SLUGS and words[0] not in CLAUDE_MODELS):
                break
            names.append(words[0])
        else:
            granted.update(names)
    return granted


def lead_grants(lead_dir) -> tuple[list, list]:
    """D60: the (allow, deny) rules a Claude Lead adds: the five broker tools; no Agent/Task; no Read/Edit of any broker
    run directory (`agents-inc-lead-*` siblings of its own: older runs are never removed and hold lead_mcp.json and Worker
    reports; absolute paths take a leading `/`: Read(//abs/**))."""
    parent = Path(lead_dir).parent
    return list(LEAD_TOOLS), ["Agent", "Task", f"Read(/{parent}/agents-inc-lead-*/**)", f"Edit(/{parent}/agents-inc-lead-*/**)"]


def lead_skip_reason(spec: dict, roster: list) -> str | None:
    """D60: why a Claude Lead gets no broker (recorded as run.json `lead_skipped`), else None."""
    fan = spec.get("fan_out")
    if not fan or fan["total"] <= 0:
        return "total-zero"
    if fan["depth"] <= 0:
        return "depth-zero"
    if not roster:
        return "no-roster"
    if spec["permission_mode"] == "bypassPermissions":
        return "bypass-permissions"  # an allow list does not bind there, so a broker would cap nothing
    return None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def make_lead_dir(spec: dict, roster: list[str], parent: dict | None = None) -> tuple[Path, str | None]:
    """#68: the broker run directory for a Lead, created outside cwd so the Lead's write grant never covers it.
    D60: with parent (run_dir, allowed_tools, disallowed_tools, home_repo) it is a Claude Lead's: its run.json binds the
    parent run and the sha256 of a fresh token, and lead_mcp.json (0600) starts the broker with the token in its env.
    Return (lead_dir, token); token is None without parent. The token is never written to the parent run."""
    lead_dir = Path(tempfile.mkdtemp(prefix=f"agents-inc-lead-{spec['run_id']}-")).resolve()
    if lead_dir.is_relative_to(Path(spec["cwd"]).resolve()):
        shutil.rmtree(lead_dir, ignore_errors=True)
        raise ValueError("lead-dir-inside-cwd: TMPDIR sits inside the delegate's cwd")
    data = {"schema_version": 1, "run_id": spec["run_id"], "model": spec["model"], "effort": spec["effort"],
            "cwd": spec["cwd"], "chain": spec["chain"], "worker_models": roster, "fan_out": spec["fan_out"],
            "permission_mode": spec["permission_mode"],
            "scripts_dir": spec.get("scripts_dir") or str(SCRIPTS), "scripts_source": spec.get("scripts_source") or "installed"}
    token = None
    if parent is not None:
        from .runtime import MCP_BROKER, MCP_TOOL_TIMEOUT_SEC
        token = secrets.token_hex(32)
        run_dir = os.path.realpath(parent["run_dir"])
        data.update(lead_kind="claude", parent_run_id=spec["run_id"], parent_run_dir=run_dir,
                    parent_token_sha256=_sha256(token), parent_allowed_tools=parent["allowed_tools"],
                    parent_disallowed_tools=parent["disallowed_tools"])
        args = [str(MCP_BROKER), "--run-dir", str(lead_dir)] + (["--home-repo", str(parent["home_repo"])] if parent.get("home_repo") else [])
        _replace_text(lead_dir / "lead_mcp.json", json.dumps({"mcpServers": {"agents_inc": {
            "type": "stdio", "command": sys.executable, "args": args,
            "env": {"AGENTS_INC_PARENT_RUN": run_dir, "AGENTS_INC_PARENT_TOKEN": token},
            "timeout": MCP_TOOL_TIMEOUT_SEC * 1000}}}, indent=1) + "\n", 0o600)
    _write_json(lead_dir / "run.json", data)
    return lead_dir, token


class ParentRefused(Exception):
    """D60: the broker of a Claude Lead cannot prove its parent run. str(exc) is `<code>: <message>`."""

    @property
    def code(self) -> str:
        return str(self).split(":", 1)[0]


def check_parent(spec: dict, env, lead_dir) -> str | None:
    """D60: check a Claude Lead's parent run from the broker side. spec: the Lead run.json; env: the broker's environment;
    lead_dir: the broker run directory. Return `<code>: <message>` for the first failure, else None."""
    run, token = env.get("AGENTS_INC_PARENT_RUN") or "", env.get("AGENTS_INC_PARENT_TOKEN") or ""
    if not run or not token:
        return "parent-env-missing: AGENTS_INC_PARENT_RUN and AGENTS_INC_PARENT_TOKEN must both be set for a Claude Lead broker"
    missing = f"parent-run-missing: {run} is not a run directory with a regular run.json"
    path = Path(run)
    if not path.is_absolute() or path.is_symlink() or not path.is_dir() or (path / "run.json").is_symlink() or not (path / "run.json").is_file():
        return missing
    try:
        parent = json.loads((path / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return missing
    if not isinstance(parent, dict):
        return missing
    for field, left, right in (("parent_run_dir", os.path.realpath(run), spec.get("parent_run_dir")),
                               ("run_id", parent.get("run_id"), spec.get("parent_run_id")),
                               ("cwd", parent.get("cwd"), spec.get("cwd")),
                               ("lead_dir", parent.get("lead_dir"), os.path.realpath(lead_dir))):
        if not isinstance(left, str) or left != right:
            return f"parent-run-mismatch: {field} differs between the Lead run.json and the parent run"
    digest = _sha256(token)
    for want in (spec.get("parent_token_sha256"), parent.get("lead_token_sha256")):
        if not isinstance(want, str) or not hmac.compare_digest(digest.encode(), want.encode("utf-8", "replace")):
            return "parent-token-mismatch: the parent token does not match this run"
    return None


def _caller_sandbox_refusal(kind: str) -> "CallerSandboxed | None":
    """#94 decision of launch(), shared with the pre-pin check (045 FR-005, #207): the refusal launch() would raise, else None."""
    where = caller_sandbox()
    if not where:
        return None
    if where.startswith("CODEX_SANDBOX"):  # 662ddd7: Codex Desktop cannot nest the Codex sandbox, whatever the rung
        return CallerSandboxed(where, CODEX_DESKTOP_FIX, "caller-sandboxed-codex")
    if not where.startswith("SANDBOX_RUNTIME") or not api_reachable():
        return CallerSandboxed(where)
    if kind != "claude":
        return CallerSandboxed(where, CODEX_NESTED_FIX, "caller-sandboxed-codex")
    return None


def launch(kind: str, model: str, effort: str | None, cwd: Path, prompt: str, run_dir: Path,
           permission_mode: str = DEFAULT_PERMISSION_MODE, resume: str | None = None,
           codex_write: bool = False, codex_network: bool = False, lead_dir: Path | None = None,
           allowed_tools: list | None = None, disallowed_tools: list | None = None, read_only: bool = False,
           read_tools: bool = False) -> dict:
    """Run the delegate. Return {"rc", "stdout", "stderr", "argv", "session_id"}. resume: the Claude session id
    or the Codex thread id to continue. Under the broker, every Worker also gets the ask_lead server (D54).
    lead_dir (#68, D60): run a Codex or Claude delegate as a Lead with the broker MCP tools over that run directory."""
    if not _BROKER_SAFE_WRITES:
        _SANDBOX_NOTE.clear()
        refusal = _caller_sandbox_refusal(kind)
        if refusal:
            raise refusal
        if caller_sandbox():
            _SANDBOX_NOTE.update({"caller_sandbox": "claude-code", "api": "reachable"})
    if read_only and (why := broad_cwd(cwd)):  # the non-git path has no snapshot: re-check right before the start
        raise RuntimeError(f"refused-non-git: {why}")
    channel = _ask_channel(run_dir, _WORKER_ASK) if (_BROKER_SAFE_WRITES and _WORKER_ASK) else None
    if kind == "claude":
        if lead_dir is not None and channel is not None:
            raise RuntimeError("a Worker with an ask channel never leads")
        # allowed_tools None is a legacy run.json: keep the old argv. Else one --allowedTools flag carries ASK_TOOL too.
        granted = None if allowed_tools is None else list(allowed_tools) + ([ASK_TOOL] if channel is not None else [])
        argv = claude_argv(model, permission_mode, resume, effort, granted, disallowed_tools, read_only)
        extra = {}
        if channel is not None:
            argv += ["--mcp-config", str(channel["config"]), "--strict-mcp-config"]
            if allowed_tools is None:
                argv += ["--allowedTools", ASK_TOOL]
        elif read_only and lead_dir is None:  # snapshot skipped: load no MCP server that could write
            argv += ["--strict-mcp-config"]
        if lead_dir is not None:  # D60: the Lead's broker; a long Worker run needs a long MCP tool timeout
            from .runtime import MCP_TOOL_TIMEOUT_SEC
            argv += ["--mcp-config", str(Path(lead_dir) / "lead_mcp.json"), "--strict-mcp-config"]
            extra["env"] = dict(os.environ, MCP_TOOL_TIMEOUT=str(MCP_TOOL_TIMEOUT_SEC * 1000))
        from .. import worker_keys  # API keys reach a worker only when the settings file lists them
        withheld_keys = []
        if not _BROKER_SAFE_WRITES:  # a broker Worker's env, set below, holds no key at all
            base_env = extra.get("env", os.environ)
            if stop := worker_keys.blocked("claude", base_env):
                raise RuntimeError(worker_keys.blocked_message("claude", stop))
            withheld_keys = worker_keys.withheld("claude", base_env)
            if any(name in base_env for name in worker_keys.WITHHELD):  # else the launch keeps the parent's env
                extra["env"] = worker_keys.env_for("claude", base_env)
        if _BROKER_SAFE_WRITES:
            if not sandbox_available():
                raise RuntimeError("no-sandbox-backend")  # never run a broker Claude Worker unconfined
            env = worker_env(argv[0])
            env["TMPDIR"] = str(_child_tmp(run_dir, resume_turn=bool(resume)))
            extra["env"] = env
            profile = Path(run_dir) / ("sandbox.sb" if not resume else f"sandbox.{secrets.token_hex(3)}.sb")
            _wtext(profile, claude_sandbox_profile(
                Path(cwd), Path(env.get("HOME") or Path.home()), env["TMPDIR"], _BROKER_DENY,
                (channel["ask"],) if channel else (),
                (() if read_only else (Path(run_dir) / "pre_dispatch_snapshot.py", Path(run_dir) / "snapshot.json"))  # FR-011
                + ((channel["script"], channel["config"]) if channel else ())))
        if (value := worker_settings_arg(_BROKER_SAFE_WRITES or bool(_SANDBOX_NOTE), read_only)) is not None:
            argv += ["--settings", value]
        if _BROKER_SAFE_WRITES:
            argv = [SANDBOX_EXEC, "-f", str(profile)] + argv
        limit = _turn_timeout()
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=str(cwd), text=True, encoding="utf-8", errors="replace", start_new_session=True, **extra)
        sink = _LIVE_SINK  # spec 027: the run path installs it; None outside a dispatch run
        # kills the group at the deadline (rc 124, TIMEOUT_MARK) and on cancellation (KeyboardInterrupt included)
        rc, stdout, stderr = _stream_run(proc, prompt, limit, (lambda ln: sink.line("claude", ln)) if sink else None,
                                         mark=TIMEOUT_MARK)
        text, session, is_error, usage = parse_claude_output(stdout)
        if withheld_keys and (rc != 0 or is_error):
            stderr = worker_keys.add_note(stderr, worker_keys.note(withheld_keys), text)
        return {"rc": rc, "stdout": text, "stderr": stderr, "argv": argv, "session_id": session,
                "is_error": is_error, "usage": usage, "denied_commands": denied_bash_commands(claude_result_payload(stdout))}
    from .cli import _efforts, _paths
    from .receipt import InstallReceipt
    from .runtime import run_codex
    from .. import worker_keys
    paths = _paths()
    receipt = InstallReceipt.load(paths.receipt)
    env = None
    if _BROKER_SAFE_WRITES:
        env = worker_env(str(receipt.codex_path or "/usr/bin/false"))
        env["TMPDIR"] = str(_child_tmp(run_dir, resume_turn=bool(resume)))
    out, err = io.StringIO(), io.StringIO()
    thread: dict = {}
    worker = (channel["ask"], channel["rid"], channel["script"]) if channel else None
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), _auth_hint(read_only):
        rc = run_codex(model, effort, cwd, io.StringIO(prompt), receipt, _efforts(paths.current.resolve()), env=env,
                       extra_deny=_BROKER_DENY if _BROKER_SAFE_WRITES else (), isolate_home=_BROKER_SAFE_WRITES or read_only,
                       no_extensions=read_only, read_parity=True,
                       thread_out=None if lead_dir else thread, resume_thread=resume, worker=worker,
                       tools=codex_write or lead_dir is not None or read_tools, write=codex_write, lead_dir=lead_dir,
                       network=codex_write and codex_network and lead_dir is None, timeout_s=_turn_timeout(),
                       # json mode only (run_codex ignores it for Lead runs, which get lifecycle events only)
                       on_line=(lambda ln: _LIVE_SINK.line("codex", ln)) if _LIVE_SINK is not None else None,
                       # the prompt names snapshot.json; a run dir outside cwd (TMPDIR) is otherwise unreadable
                       # the verifier copy too, so the delegate can run its own FAILURE GATE check (#66)
                       extra_read=() if read_only else (Path(run_dir) / "pre_dispatch_snapshot.py",
                                                        Path(run_dir) / "snapshot.json"))
    return {"rc": rc, "stdout": out.getvalue(), "stderr": worker_keys.add_note(err.getvalue(), reply=out.getvalue()),
            "argv": ["run_codex", model, effort, str(cwd)] + (["resume", resume] if resume else []),
            "session_id": thread.get("thread_id") or resume, "is_error": False}


@contextlib.contextmanager
def _auth_hint(read_only: bool):
    """Non-git skip path only: a missing ~/.codex/auth.json (keyring login) keeps failing, with the reason added."""
    try:
        yield
    except FileNotFoundError as exc:
        if read_only and "WB_CODEX_AUTH_MISSING" in str(exc):
            raise FileNotFoundError(f"{exc}; a non-git dispatch runs Codex in an isolated home that needs a file-based "
                                    "Codex login (~/.codex/auth.json); a keyring login cannot be used there") from exc
        raise


# Wrappers that Claude Code strips before it matches a Bash rule, and words that never start a command of their own.
_STRIPPED_WRAPPERS = frozenset({"timeout", "time", "nice", "nohup", "stdbuf", "command", "builtin"})
_NEVER_A_PREFIX = frozenset({"cd", "for", "done", "fi", "case", "esac"})


def _grant_prefix(words: list) -> str:
    count = 2 if words[0] in ("python3", "python", "pip", "git", "npm", "uv", "/usr/bin/time") else 1
    return " ".join(words[:count])


def _denied_parts(command: str) -> tuple[list, list, list]:
    """(word lists of the simple commands, assignments before them, files an output redirect writes) of one Bash call."""
    from . import hook
    hook._REDIR_TARGETS.clear()
    try: (cmds, _, _), _ = hook._parse(command, 0, "")
    except ValueError: return [command.split()], [], []
    writes = [w.text for w in hook._REDIR_TARGETS  # op is empty for a target inside $( )
              if w.op in (">", ">>", ">|", "&>", "&>>") and w.text != "/dev/null"]
    parts, assigned = [], []
    for cmd in cmds:
        while cmd and cmd[0].text in hook._KEYWORD_HEADS: cmd = cmd[1:]
        while cmd and cmd[0].assign: assigned.append(cmd[0].text); cmd = cmd[1:]
        words = [w.text for w in cmd]
        while len(words) > 1 and words[0] in _STRIPPED_WRAPPERS:
            k = 1
            while k < len(words) - 1 and (words[k][:1] == "-" or words[k][:1].isdigit()):
                k += 2 if words[k] in hook._WRAP_OPT_ARG else 1
            words = words[k:]
        if words and words[0]: parts.append(words)
    return parts, assigned, writes


def _has_substitution(command: str) -> bool:
    from . import hook
    try: return bool(hook._parse(re.sub(r"\$\(\(.*?\)\)", "0", command), 0, "")[0][2])  # $(( )) is arithmetic
    except ValueError: return False


def denied_bash_commands(payload) -> list[dict]:
    """Extract denied Bash commands and their suggested allow prefixes."""
    out = []
    denials = payload.get("permission_denials", []) if isinstance(payload, dict) else []
    if not isinstance(denials, list): return out
    for denial in denials:
        if not isinstance(denial, dict) or denial.get("tool_name") != "Bash": continue
        inp = denial.get("tool_input")
        command = inp.get("command") if isinstance(inp, dict) else None
        if not isinstance(command, str) or not command.strip(): continue
        words = (_denied_parts(command)[0] or [command.split()])[0]
        out.append({"command": command, "prefix": _grant_prefix(words)})
    return out


def _denial_hint(command: str) -> str:
    """What would allow one denied Bash call (#135). A prefix that dispatch refuses before launch is never suggested, and
    a redirect target or a compound command is named, because a prefix alone does not allow it."""
    parts, assigned, writes = _denied_parts(command)
    rd = _load("render_dispatch")
    prefixes, refused = [], []
    for words in parts:
        prefix = _grant_prefix(words)
        if words[0] in _NEVER_A_PREFIX: continue
        # `git -C` or `/usr/bin/time git` as a prefix would allow every git command, a push too
        bad = re.search(r"(?:^|[ /])git(?: -\S*)?$", prefix) or rd.DANGER_RE.search(" ".join(words)) or rd.bash_allow_list([prefix])[1]
        (refused if bad else prefixes).append(prefix)
    text = (f"to allow it add BASH_ALLOW {json.dumps(list(dict.fromkeys(prefixes)))} to the slots (the default allowlist does not change)"
            if prefixes else "no BASH_ALLOW entry can allow it")
    if refused: text += "; dispatch never grants " + ", ".join(f"`{p}`" for p in dict.fromkeys(refused)) + " as used here"
    if assigned: text += "; run it without " + " ".join(f"`{a}`" for a in assigned)
    if len(parts) > 1 or any(words[0] in _NEVER_A_PREFIX for words in parts):
        text += "; the delegate must send one plain command per Bash call, without cd (it starts in --cwd)"
    if _has_substitution(command): text += "; the command inside $( ) or backticks is judged too: the delegate must run it as a call of its own"
    if writes:
        text += ("; BASH_ALLOW does not cover the redirect to " + ", ".join(f"`{w}`" for w in writes)
                 + ": that needs PERMISSION_MODE acceptEdits and a file under --cwd")
    return text


def record_denied_commands(spec: dict, result: dict) -> None:
    denied = result.get("denied_commands", [])
    spec["denied_commands"] = denied
    for entry in denied:
        print(f'denied: Bash `{entry["command"]}`; {_denial_hint(entry["command"])}', file=sys.stderr)


def claude_result_payload(stdout: str):
    for line in reversed((stdout or "").splitlines()):
        try: data = json.loads(line)
        except (ValueError, TypeError): continue
        if isinstance(data, dict) and data.get("type") == "result": return data
    try: data = json.loads(stdout)
    except (ValueError, TypeError): return None
    return data if isinstance(data, dict) and "result" in data else None


def parse_claude_output(stdout: str) -> tuple:
    """(text, session_id, is_error, usage) from Claude stdout (spec 027 R1).

    The last `type: "result"` line of a stream-json run wins; else the whole stdout as one legacy json payload
    (it must carry `result`); else the raw stdout. Never raises."""
    payload = claude_result_payload(stdout)
    if payload is None:
        return stdout, None, False, None
    return (str(payload.get("result", "")), payload.get("session_id"), bool(payload.get("is_error")),
            claude_usage(payload))


def claude_usage(data) -> dict | None:
    """Token usage from a `claude -p --output-format json` payload, else None. Never raises.

    Totals sum modelUsage across models (the session plus any subagents it ran); `models` keeps the
    per-model split. Unknown fields stay None, never zero."""
    try:
        per = data.get("modelUsage") if isinstance(data, dict) else None
        if not isinstance(per, dict) or not per:
            return None
        models = {}
        for name, u in per.items():
            if not isinstance(u, dict):
                continue
            models[name] = {"input_tokens": u.get("inputTokens"), "output_tokens": u.get("outputTokens"),
                            "cache_read": u.get("cacheReadInputTokens"),
                            "cache_write": u.get("cacheCreationInputTokens"), "cost_usd": u.get("costUSD")}
        def total(key):
            vals = [m[key] for m in models.values()]
            return sum(vals) if vals and all(isinstance(v, (int, float)) for v in vals) else None
        return {"input_tokens": total("input_tokens"), "output_tokens": total("output_tokens"),
                "cache_read": total("cache_read"), "cache_write": total("cache_write"),
                "cost_usd_list": data.get("total_cost_usd"), "num_turns": data.get("num_turns"),
                "duration_ms": data.get("duration_ms"), "models": models}
    except Exception:
        return None


def _kind(model: str) -> str | None:
    if model in CODEX_SLUGS:
        return "codex"
    if model in CLAUDE_MODELS:
        return "claude"
    if free_launch.is_free(model):
        return "free"
    return None


# D51: True while the broker runs a Worker. Artifact writes then never follow a
# planted link and never overwrite (run.json is replaced atomically instead).
_BROKER_SAFE_WRITES = False
_BROKER_DENY: tuple = ()  # D51: broker run directory (+ isolated CODEX_HOME) denied to Claude Workers
_LAUNCHES = 0  # Worker launches started by run(); the broker charges fan-out from this, not from disk
_WORKER_ASK: str | None = None  # D54: request id of the broker turn being launched; the Worker's ask_lead files use it


def _wtext(path: Path, text: str) -> None:
    if _BROKER_SAFE_WRITES:
        _write_new(path, text)
    else:
        path.write_text(text, encoding="utf-8")


def _replace_text(path: Path, text: str, mode: int = 0o644) -> None:
    """Atomic overwrite that never writes through a planted link (the link itself is replaced)."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.broker-tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(str(tmp), str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(str(tmp))
        raise


def _write_json(path: Path, data: dict) -> None:
    if _BROKER_SAFE_WRITES:
        _atomic_write_json(path, data, overwrite=True)
    else:
        path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def _trust_path(run_id: str) -> Path:
    """Trusted snapshot directory of one top-level run: derived from the run id only, outside cwd (022 FR-001)."""
    from .cli import _paths
    return _paths().state / "dispatch-runs" / Path(run_id).name


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _record_trust(spec: dict, run_dir: Path, prompt: str) -> bool:
    """Once, just before launch: keep the captured snapshot bytes and the launched prompt's hash where the delegate
    cannot write. A broker child already runs in a broker-owned run directory outside cwd, so it keeps trust.json there.
    Fails closed: on an OSError spec["trust_error"] says why and False is returned; the caller must not launch."""
    try:
        skipped = spec.get("snapshot") == SNAPSHOT_SKIPPED  # no capture ran; the record says so where the delegate cannot write
        data = None if skipped else (run_dir / "snapshot.json").read_bytes()
        record = json.dumps({"schema_version": 1, **({"snapshot": SNAPSHOT_SKIPPED} if skipped else
                                                      {"snapshot_sha256": _sha256_bytes(data)}),
                             "prompt_sha256": _sha256_bytes(prompt.encode("utf-8")),
                             "task_access": spec.get("task_access")}, indent=1) + "\n"
        if _BROKER_SAFE_WRITES:
            spec["snapshot_trust"] = "broker"
            _wtext(run_dir / "trust.json", record)
            return True
        spec["snapshot_trust"] = "private"
        trust = _trust_path(run_dir.name)
        trust.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(trust, 0o700)
        if data is not None:
            (trust / "snapshot.json").write_bytes(data)
        with contextlib.suppress(OSError, ValueError, AttributeError):  # keep the 025 scripts_sha256 written at pin time
            pinned = json.loads((trust / "trust.json").read_text(encoding="utf-8")).get("scripts_sha256")
            if pinned:
                record = json.dumps({**json.loads(record), "scripts_sha256": pinned}, indent=1) + "\n"
        (trust / "trust.json").write_text(record, encoding="utf-8")
        return True
    except OSError as exc:
        spec["trust_error"] = f"{type(exc).__name__}: {exc}"
        return False


def _trust_record(spec: dict, run_dir: Path) -> tuple[dict | None, Path | None]:
    """(trust.json content, directory holding it) for a run, located by the run directory's name (never by run.json's
    own run_id) and the run's trust mode."""
    mode = spec.get("snapshot_trust")
    if mode == "broker":
        folder = run_dir
    elif mode == "private":
        folder = _trust_path(run_dir.name)
    else:
        return None, None
    try:
        record = json.loads((folder / "trust.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, folder
    return (record if isinstance(record, dict) else None), folder


def _verify(spec: dict, run_dir: Path, out_path: Path, name: str = "verify.txt") -> tuple[str, str, int]:
    scripts = _scripts(spec)
    bad = _scripts_tampered(scripts)
    if bad:  # 025 (#104): a changed trusted copy judges nothing; the run is red snapshot-tampered
        _wtext(run_dir / name, f"lint source: {scripts}\nreport: none\nscripts: {bad}\nsnapshot rc=1\n")
        return "none", "TAMPERED", 1
    missing, log = lint_report(out_path, scripts=scripts)
    report = "COMPLIANT" if not missing else f"NON-COMPLIANT:{missing}"
    src, slog, snap = _snapshot_verify(spec, run_dir)
    spec["_verify_evidence"] = _verify_evidence(spec, src, slog)  # transient: _finish pops it
    _wtext(run_dir / name, f"lint source: {scripts}\nreport: {report}\n{log}\nsnapshot rc={src}\n{slog}")
    return report, snap, src


def _capture_snapshot(spec: dict, cwd: Path, scripts: Path) -> tuple[int, str]:
    """Capture the baseline. Declared scope paths ride along (`--allow`) so git-ignored deliverables get a baseline (F5);
    an older pinned script that predates `declared` is called without them and their claims stay not-checked."""
    args = ["capture", spec["snapshot"]]
    allow = list((spec.get("gates") or {}).get("allow") or [])
    try:
        newer = "declared" in (Path(scripts) / "pre_dispatch_snapshot.py").read_text(encoding="utf-8")
    except OSError:
        newer = False
    if allow and newer:
        args += ["--allow", *allow]
    return snapshot(*args, cwd=cwd, scripts=scripts)


def _snapshot_aware(spec: dict) -> bool:
    """True when the pinned snapshot script knows --scope-aware (042); an older one answers usage + exit 2."""
    try:
        return "--scope-aware" in (Path(_scripts(spec)) / "pre_dispatch_snapshot.py").read_text(encoding="utf-8")
    except OSError:
        return False


def _verify_evidence(spec: dict, src: int, slog: str) -> dict:
    """Spec 042 (sol review F2, F3, F5, F12): the structured result of one verify, kept as lists end to end. in_scope are
    changed paths inside the allow list, outside the changed paths beyond it, unreadable the allowed paths whose bytes
    could not be compared, unbaselined the declared git-ignored paths that had no baseline. The status token that joins
    paths with commas is rendering only."""
    lines = slog.splitlines()
    changed = [ln[8:] for ln in lines if ln.startswith("CHANGED ")]
    outside = [ln[8:] for ln in lines if ln.startswith("OUTSIDE ")]
    if outside:
        in_scope = changed
    elif src != 0:  # an older verify prints outside paths as CHANGED
        outside, in_scope = changed, []
    else:
        in_scope = changed
    aware = _snapshot_aware(spec)
    declared = {a.rstrip("/") for a in (spec.get("gates") or {}).get("allow") or []}
    unreadable = [ln[11:] for ln in lines if ln.startswith("UNREADABLE ")] if aware else []
    unbaselined = [ln[12:] for ln in lines if ln.startswith("UNBASELINED ")] if aware else []
    return {"in_scope": sorted(set(in_scope)), "outside": sorted(set(outside)), "unreadable": sorted(set(unreadable)),
            "unbaselined": sorted(p for p in set(unbaselined) if p.rstrip("/") in declared)}


def _snapshot_verify(spec: dict, run_dir: Path) -> tuple[int, str, str]:
    """(rc, log, snap) of one scope-gate verify against the trusted snapshot: snap is clean, CHANGED:<paths>,
    TAMPERED or ERROR:<why>. Shared by the verify after the turn and the one after the gates (025 #107)."""
    cwd = Path(spec["cwd"])
    if spec.get("snapshot") == SNAPSHOT_SKIPPED:  # run.json is delegate-writable: the trusted record and cwd must agree
        record, _ = _trust_record(spec, run_dir)
        if isinstance(record, dict) and record.get("snapshot") == SNAPSHOT_SKIPPED and in_git_work_tree(cwd) is False:
            return 0, f"snapshot skipped: {SNAPSHOT_SKIP_REASON}; no write check ran\n", SNAPSHOT_SKIPPED
        return 1, "snapshot skip not confirmed (no trusted skip record, or cwd is a git work tree)\n", "ERROR:skip-unconfirmed"
    allow = list(spec["gates"]["allow"])
    try:
        allow.append(str(run_dir.resolve().relative_to(cwd.resolve())))
    except ValueError:
        pass
    snap_file, verdict = spec["snapshot"], None
    if spec.get("snapshot_trust") in ("private", "broker"):
        record, folder = _trust_record(spec, run_dir)
        try:
            actual = _sha256_bytes(Path(spec["snapshot"]).read_bytes())
        except OSError:
            actual = None
        if record is None or not (folder / "snapshot.json").is_file() and spec["snapshot_trust"] == "private":
            verdict = (1, "trusted snapshot record missing\n", "ERROR:trust-missing")
        elif actual != record.get("snapshot_sha256"):
            verdict = (1, "run-dir snapshot.json differs from the trusted record\n", "TAMPERED")
        elif spec["snapshot_trust"] == "private":
            snap_file = str(folder / "snapshot.json")
    if verdict is not None:
        src, slog, snap = verdict
    else:
        aware = _snapshot_aware(spec)  # an older checkout or pinned trust copy may predate the flag
        args = ["verify", snap_file] + (["--scope-aware"] if aware else []) + ["--repo", str(cwd)]  # #92: never depend on the subprocess cwd
        for a in allow:
            args += ["--allow", a]
        try:
            src, slog = snapshot(*args, cwd=cwd, scripts=_scripts(spec))
        except ScriptsTampered as exc:
            return 1, f"{exc}\n", "TAMPERED"
        # 042: OUTSIDE lines are paths outside the allow list; a verify without them but with CHANGED lines is the old format
        changed = [ln[8:] for ln in slog.splitlines() if ln.startswith("OUTSIDE ")]
        changed = changed or ([ln[8:] for ln in slog.splitlines() if ln.startswith("CHANGED ")] if src != 0 else [])
        snap = "clean" if src == 0 else ("CHANGED:" + ",".join(changed) if changed else f"ERROR:rc={src}")
    return src, slog, snap


WORKERS_SPAWNED_RE = re.compile(  # reads the same lines as WORKERS_LINE_RE in check_dispatch_prompt.py
    r"""^[^\w>"'“”‘’]*(?:\[(?:verified|inferred|assumed)\]\s*)?workers spawned[*_`]*:[*_`\s]*(?P<count>\d{1,4})"""
    r"(?:[*_`]{1,3}(?![*_`]))?"
    r"(?P<turn>\s+this turn)?(?:\s*\((?P<note>[^()]*)\))?"
    r"(?:\s*\[(?:verified|inferred|assumed)\])?[^\w?？±≥≤<>%=+~/(-]*$", re.IGNORECASE)
_NO_WORKER_NOTES = ("none", "no workers", "none needed", "no delegation")
_UNSURE_RE = re.compile(r"(?<![a-z])(?:maybe|not|actually|unsure|unknown|perhaps|about)(?![a-z])|\?|？", re.IGNORECASE)
# The report's required parts, the same as REPORT_KEYWORDS in check_dispatch_prompt.py.
_REPORT_PARTS = {
    "caveman": ["caveman ultra", "caveman not installed", "caveman: ultra",
                "caveman: not installed", "caveman: unreadable", "caveman unreadable"],
    "grill": ["grill"],
    "provenance-tags": ["[verified]", "[inferred]", "[assumed]"],
    "out-of-scope-incomplete": ["out of scope / incomplete:"],
    "gate-exit-codes": ["exit code", "exit=", "rc=", "exit 0", "exit 1"],
}


def _line_count(line: str) -> int | None:
    """The count a line gives, else None. A note on a count above 0 is free text without doubt in it; a count of 0 takes
    a `none` kind of note, or any such text after `this turn`."""
    m = WORKERS_SPAWNED_RE.match(line.strip())
    if not m:
        return None
    count, note = int(m["count"]), m["note"]
    if note is None:
        return count
    note = " ".join(note.split()).lower()
    if not note or _UNSURE_RE.search(note):
        return None
    if count:
        return None if note in _NO_WORKER_NOTES else count
    return count if m["turn"] or note in _NO_WORKER_NOTES else None


_FENCE = r"\s*(`{3,}|~{3,})(.*)$"
_FENCE_OPEN = r"\s*(?:(?:[-*+]|\d{1,9}[.)])\s+)?(`{3,}|~{3,})(.*)$"  # a fence may open inside a list item


def _closes(line: str, fence: str) -> bool:
    mark = re.match(_FENCE, line)
    return bool(mark and mark[1].startswith(fence) and not mark[2].strip())


def _unfenced_lines(text: str, fenced: list | None = None):
    """The lines of `text` outside fenced code blocks: a line inside one quotes the report format. A fence that never
    closes hides nothing, and one fence around the whole report is only its wrapping. `fenced` collects the lines
    of each closed block as a list, claims and diff blocks excepted."""
    lines = text.strip().splitlines()
    whole = re.match(_FENCE_OPEN, lines[0]) if len(lines) > 1 else None
    if whole and _closes(lines[-1], whole[1]) and not any(_closes(line, whole[1]) for line in lines[1:-1]):
        lines = lines[1:-1]
    fence, held = "", []
    for line in lines:
        if fence:
            held.append(line)
            if _closes(line, fence):
                tag = re.match(_FENCE_OPEN, held[0])[2].split()[:1]
                if fenced is not None and held[0].rstrip() != "```claims" and tag not in (["diff"], ["patch"]):
                    fenced.append(held[1:-1])
                fence, held = "", []
            continue
        mark = re.match(_FENCE_OPEN, line)
        if mark and not (mark[1][0] == "`" and "`" in mark[2]):
            fence, held = mark[1], [line]
        else:
            yield line
    yield from held


def _workers_count(text: str) -> int | None:
    """The count of the last readable WORKERS SPAWNED line, else None; quoted `>` lines are not asked. Only a count of 0
    may stand before a higher one. A count of 0 also needs every other number after the words to be 0: on lines that are not readable and in a fenced block that holds
    the report's required parts. When no line outside fences names a count, the one line of the one fenced block that
    names it counts, if that block is such a report."""
    def numbers(line):
        # a line names the count only when a number follows the words; other mentions are prose
        return re.findall(r"workers spawned[\s*_`]*(?:[:=][\s*_`]*)?(\d+)", line, re.IGNORECASE)

    def naming(lines):
        return [line for line in lines if numbers(line)]

    fenced: list = []
    outside = list(_unfenced_lines(text, fenced))
    reports = [block for block in fenced
               if all(any(word in "\n".join(block).lower() for word in words) for words in _REPORT_PARTS.values())]
    found, others = naming(outside), []
    if found:
        lines = [line for line in found if not line.lstrip().startswith(">")]
        others = [line for block in reports for line in naming(block)]
    else:
        # a line that opens as the count line but holds no number stands outside all the same; headings and table
        # rows do not count as such a line
        if any(re.match(r"""[^\w>#|"'“”‘’]*(?:\[(?:verified|inferred|assumed)\]\s*)?workers spawned[*_`]*\s*[:=]""",
                        line.strip(), re.IGNORECASE) for line in outside):
            return None
        blocks = [block for block in fenced if naming(block)]
        if len(blocks) != 1 or len(naming(blocks[0])) != 1 or blocks[0] not in reports:
            return None
        lines = naming(blocks[0])
    # lines written as the count line, with one number; the last readable one gives the count
    shaped = [(line, int(m["count"])) for line in lines
              if (m := WORKERS_SPAWNED_RE.match(line.strip())) and len(set(numbers(line))) == 1]
    good = [(at, value) for at, (line, value) in enumerate(shaped) if _line_count(line) is not None]
    if not good:
        return None
    last, count = good[-1]
    if any(value not in (0, count) for _, value in good) or (count and any(not v for _, v in shaped[last + 1:])):
        return None
    # only a false 0 does harm; digits are stripped as text because int() refuses a very long run of them
    if count == 0 and any(digits.lstrip("0") for line in lines + others for digits in numbers(line)):
        return None
    return count


def parse_workers_spawned(text: str) -> int | None:
    """Return n from the one `WORKERS SPAWNED: <integer>` report line (D48), else None."""
    return _workers_count(strip_claims_fences(text or ""))


def parse_fan_out(prompt: str, scripts: Path = SCRIPTS) -> dict | None:
    """Return the D48 FAN_OUT budget from a rendered prompt as {width, total, depth}, else None."""
    found = _load("check_dispatch_prompt", scripts).parse_fan_out(prompt)
    return dict(zip(("width", "total", "depth"), found)) if found else None


def _fan_out_check(spec: dict, out_path: Path) -> str | None:
    """Record per-attempt `workers_spawned_attempts` and their sum in `workers_spawned`. Return a red reason
    (`workers-spawned-missing`, `fan-out-over-total`, `workers-spawned-underreported`: the broker's count (D60) is
    above the report's) or None."""
    n = parse_workers_spawned(out_path.read_text(encoding="utf-8"))
    attempts = spec.setdefault("workers_spawned_attempts", [])
    attempts.append(n)
    spec["workers_spawned"] = sum(a for a in attempts if a is not None)
    if n is None:
        return "workers-spawned-missing"
    budget = spec.get("fan_out")
    if budget and spec["workers_spawned"] > budget["total"]:
        return "fan-out-over-total"
    broker = spec.get("broker_workers_spawned")
    if type(broker) is int and broker > spec["workers_spawned"]:
        return "workers-spawned-underreported"
    return None


REPORT_TOKEN = "{report}"  # spec 037: in a free run's gate argv, the saved reply path


def gate_sandbox_profile(cwd: Path, home: Path, tmpdir: str, network: bool = False) -> str:
    """Gate profile: the delegate's Claude Worker profile (writes only to cwd, the gate tmpdir and the scratch roots;
    the D49 home deny list), plus no network unless the gate opts in with "network": true."""
    return claude_sandbox_profile(cwd, home, tmpdir) + ("" if network else "(deny network*)\n")


GATE_ENV_NAMES = ("PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "TZ", "VIRTUAL_ENV", "CONDA_PREFIX", "CI", "LANG",
                  "LC_ALL", "LC_CTYPE", "LC_COLLATE", "LC_MESSAGES", "LC_NUMERIC", "LC_TIME", "LC_MONETARY",
                  "CARGO_HOME", "RUSTUP_HOME", "GOPATH", "GOROOT", "JAVA_HOME", "NVM_DIR", "PYENV_ROOT", "LD_LIBRARY_PATH",
                  "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE")  # no proxy names: values can hold credentials
GATE_ENV_SECRET_RE = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL", re.IGNORECASE)
_CONSENT: tuple[bool, str] | None = None  # (consent, settings digest) taken before the launch in progress; never persisted


def gates_consented(warn: bool = False) -> tuple[bool, str]:
    """Spec 053 FR-001: (consent, content digest of the settings file). Consent is `gates.unsandboxed == "allow"` in the
    user's settings file; a missing file or key is no consent, any other value no consent plus one stderr line. A missing
    file has its own digest, so a file created later reads as changed, and so has an unreadable one. warn: print the one
    stderr line for an invalid or unreadable file (only _take_consent does)."""
    from .paths import InstallPaths
    path = InstallPaths.for_home(Path.home()).settings
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return False, "missing"
    except OSError:
        if warn:
            print(f"dispatch: cannot read {path}: no consent", file=sys.stderr)
        return False, "unreadable"
    digest = _sha256_bytes(raw)
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        data = None
    gates = data.get("gates") if isinstance(data, dict) else None
    value = gates.get("unsandboxed") if isinstance(gates, dict) else None
    if value == "allow":
        return True, digest
    explicit_null = isinstance(gates, dict) and "unsandboxed" in gates
    if warn and (value is not None or explicit_null or not isinstance(data, dict)
                 or ("gates" in data and not isinstance(gates, dict))):
        print(f"dispatch: ignoring invalid gates.unsandboxed in {path}: only \"allow\" gives consent", file=sys.stderr)
    return False, digest


def _take_consent() -> tuple[bool, str]:
    """Keep the consent and digest in memory before a launch (resume included)."""
    global _CONSENT
    _CONSENT = gates_consented(warn=True)
    return _CONSENT


def gate_env(tmp: str | None = None) -> dict:
    """Spec 053 FR-004: the environment of a gate, both branches. A fixed list of names; TMPDIR is the sandbox's private
    directory when one exists, else the parent's; a name with KEY, TOKEN, SECRET, PASSWORD or CREDENTIAL never passes."""
    env = {k: os.environ[k] for k in GATE_ENV_NAMES if k in os.environ}
    if tmp is not None:
        env["TMPDIR"] = tmp
    elif "TMPDIR" in os.environ:
        env["TMPDIR"] = os.environ["TMPDIR"]
    return {k: v for k, v in env.items() if not GATE_ENV_SECRET_RE.search(k)}


def _run_gates(spec: dict, report_path: Path | None = None) -> tuple[list, str | None]:
    """D58: run each structured gate with no shell after the delegate exits. Return (results, reason). Each row carries
    state (passed, failed, not-checked), reason and last_line (spec 042). The reason is the first that applies of
    gate-refused, gate-timeout, gate-failed, gate-not-runnable (a gate that could not start), else gates-unsandboxed (all
    passed, no sandbox, no consent), else consent-changed (the settings file changed during unsandboxed gates), else None.
    report_path (free runs only): `{report}` in a gate argv expands to it, after the screens in _grants_from_slots."""
    danger, results = _load("render_dispatch", _scripts(spec)).DANGER_RE, []
    # G (2026-11-11): `agents-inc *` runs outside the Claude Code sandbox, so each gate gets its own sandbox-exec
    # profile. Without a working sandbox-exec (non-macOS, nested sandbox) gates run as before and run.json says so.
    sandboxed = sandbox_available()
    spec["gate_sandbox"] = "sandbox-exec" if sandboxed else "unavailable"
    global _CONSENT
    consent, digest = _CONSENT if _CONSENT is not None else _take_consent()
    _CONSENT = None  # one launch's value; a later call takes its own
    spec["gate_consent"] = "settings" if consent and not sandboxed else None
    for n, g in enumerate(spec["gate_commands"], 1):
        row = {"id": f"g{n}", "argv": g["argv"], "cwd": g["cwd"], "expect_rc": g["expect_rc"], "rc": None, "excerpt": "",
               "network": bool(g.get("network")), "state": "not-checked", "reason": None, "last_line": ""}
        argv = [a.replace(REPORT_TOKEN, str(report_path)) for a in g["argv"]] if report_path is not None else g["argv"]
        joined = " ".join(argv)
        wd = (Path(spec["cwd"]) / g["cwd"]).resolve()  # re-checked here: the delegate may have planted a link
        if (danger.search(joined) or GATE_CREDENTIAL_RE.search(joined) or GATE_CREDENTIAL_RE.search(g["cwd"])
                or names_credential(argv)):
            row["error"], row["state"], row["reason"] = "refused", "failed", "gate-refused"
        elif not wd.is_relative_to(Path(spec["cwd"]).resolve()):
            row["error"], row["state"], row["reason"] = "cwd-outside", "failed", "gate-refused"
        else:
            tmp = None
            try:
                tmp = tempfile.mkdtemp(prefix="agents-inc-gate-") if sandboxed else None
                run_argv, env = argv, gate_env(tmp)
                if tmp is not None:
                    # sandbox-exec starts even when the gate binary is absent and exits non-zero, which would read as
                    # gate-failed; resolve first so a missing binary stays FileNotFoundError (gate-not-runnable).
                    exe = str(wd / argv[0]) if os.sep in argv[0] else argv[0]
                    if shutil.which(exe) is None:
                        raise FileNotFoundError(argv[0])
                if tmp is not None:
                    profile = Path(tmp) / "gate.sb"
                    profile.write_text(gate_sandbox_profile(Path(spec["cwd"]).resolve(), Path.home(), tmp,
                                                            bool(g.get("network"))), encoding="utf-8")
                    run_argv = [SANDBOX_EXEC, "-f", str(profile)] + list(argv)
                res = subprocess.run(run_argv, cwd=str(wd), shell=False, env=env,
                                     stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                                     timeout=g["timeout_s"], encoding="utf-8")
                tail = ((res.stdout or "") + (res.stderr or "")).encode()[-2048:].decode("utf-8", "ignore")
                row.update(rc=res.returncode, excerpt=screen_text(tail, 2048))
                row["last_line"] = _last_line(row["excerpt"])
                row["state"] = "passed" if res.returncode == g["expect_rc"] else "failed"
                row["reason"] = None if row["state"] == "passed" else "gate-failed"
            except subprocess.TimeoutExpired:
                row["error"], row["state"], row["reason"] = "timeout", "failed", "gate-timeout"
            except OSError as exc:  # could not start: the gate measured nothing
                row["error"], row["reason"] = type(exc).__name__, "gate-not-runnable"
            finally:
                if tmp is not None:
                    shutil.rmtree(tmp, ignore_errors=True)
        results.append(row)
    for reason in ("gate-refused", "gate-timeout", "gate-failed", "gate-not-runnable"):
        if any(r["reason"] == reason for r in results):
            return results, reason
    if sandboxed:
        return results, None
    if gates_consented()[1] != digest:  # endpoints only: edits in between are not seen
        return results, "consent-changed"
    return results, None if consent else "gates-unsandboxed"


def _last_line(text: str) -> str:
    """Last non-empty line of a gate's output, one line, at most 200 characters."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1][:200] if lines else ""


# The Claude phrases plus run_codex's own pattern (429, too many requests, usage/rate limit), shared from runtime.py.
_CLAUDE_QUOTA = r"hit your (?:session |usage )?limit|usage limit reached|rate limit exceeded|quota exceeded"
CLAUDE_QUOTA_RE = re.compile(_CLAUDE_QUOTA, re.I)
QUOTA_RE = re.compile(_CLAUDE_QUOTA + "|" + QUOTA_PATTERN, re.I)
LIMIT_RE = re.compile(_CLAUDE_QUOTA + "|" + LIMIT_PATTERN, re.IGNORECASE)  # D116: the same without "model is at capacity"


BLOCKED_RE = re.compile(r"Couldn't connect|ERR_PROXY_TUNNEL|API Error: Connection|ECONNREFUSED|ENOTFOUND", re.I)
TIMEOUT_MARK = "turn timeout after"  # launch() puts this in stderr with rc 124 when the turn deadline kills the child
# Reasons whose status line carries the first stderr line (022 FR-008).
FREE_WRAPPER_REASONS = frozenset({"redacted-reply", "provider-key-missing", "wrapper-refused"})  # spec 037 R6, free runs only
DETAIL_REASONS = frozenset({"rc-nonzero", "quota-paused", "blocked", "timeout", "launch-failed"}) | FREE_WRAPPER_REASONS


def _outcome(spec: dict, report: str, vrc: int, rc: int, fan_reason: str | None, gate_reason: str | None = None,
             gated: bool = False, quota: bool = False, snap: str = "", blocked: bool = False, is_error: bool = False,
             timed_out: bool = False, no_report: bool = False, stopped: bool = False,
             broker_skipped: bool = False, scope_unreadable: bool = False,
             no_changes: bool = False, pipe_left_open: bool = False) -> tuple[str, str | None]:
    """Return (outcome, reason), first match wins (spec 042, data-model.md "Run outcome"): launch-level reds (quota
    pause, blocked, timeout, rc-nonzero, fan-out, no report, snapshot tampered or error); a failed gate; a declared stop; a
    change outside the scope (unverified); a process that still holds an output pipe; a skipped snapshot; an unreadable allowed path (scope-unreadable); a broker child; no gates; a gate that could not start, gates without a sandbox or consent, a settings file changed during them (unverified); a report fault with no gate evidence;
    green only when gates ran and passed. The caller scopes quota and blocked to the text it may trust (see _finish)."""
    if quota:
        return "red", "quota-paused"
    if blocked:
        return "red", "blocked"
    if timed_out:
        return "red", "timeout"
    if rc != 0 or is_error:
        return "red", "rc-nonzero"
    if fan_reason:  # an empty reply of a Claude or Codex run already ends here as `workers-spawned-missing`
        return "red", fan_reason
    if no_report:  # operator ruling 2026-11-15: a missing or empty report is failed; a malformed one never is by itself
        return "red", "no-report"
    if report == "none" and snap == "TAMPERED":  # 025 (#104): the trusted script copy changed, nothing was judged
        return "red", "snapshot-tampered"
    advisory = report != "COMPLIANT"  # report wording alone never turns verified work red (see end of function)
    if snap == "TAMPERED":
        return "red", "snapshot-tampered"
    if snap.startswith("ERROR:"):
        return "red", "snapshot-error"
    if gate_reason in ("gate-refused", "gate-timeout", "gate-failed"):  # a failed gate beats every unverified reason
        return "red", gate_reason
    if stopped:  # 042 FR-008: the delegate declared a stop in its claims block; a failed gate above outranks it
        return "unverified", "delegate-stopped"
    if snap.startswith("CHANGED:") or vrc != 0:  # 042: a change outside the scope is not checked work, never red
        return "unverified", "scope-foreign-change"
    if pipe_left_open:  # it can write after the check: never green
        return "unverified", "output-pipe-left-open"
    if snap == SNAPSHOT_SKIPPED:  # never a pass: no write check ran
        return "unverified", "snapshot-skipped"
    if scope_unreadable:  # 042 G6: an allowed path could not be read, so the scope check is incomplete; never green
        return "unverified", "scope-unreadable"
    if broker_skipped:  # a broker child never runs commands for its Lead
        return "unverified", "gates-skipped-broker"
    if no_changes and gated and gate_reason in (None, "gates-unsandboxed", "consent-changed"):  # 045 FR-001 (#202): passing gates on an untouched scope prove nothing
        return "unverified", "no-changes"
    if not gated:
        return "unverified", "no-gates"
    if gate_reason in ("gate-not-runnable", "gates-unsandboxed", "consent-changed"):
        return "unverified", gate_reason
    return "green", "report-format-advisory" if advisory else None


_REPORT_BLOCKED_RE = re.compile(r"(?m)^\s*(?:STATUS:\s*)?BLOCKED\b")


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _report_empty(out_path: Path) -> bool:
    """True when the delegate's report file is missing, unreadable or only whitespace."""
    try:
        return not out_path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return True


def gate_has_run(spec: dict) -> bool:
    """True when at least one gate of the run measured something (its state is passed or failed)."""
    return any(r.get("state") in ("passed", "failed") for r in spec.get("gate_results") or [])


def _stderr_detail(stderr: str | None) -> str:
    """First non-empty stderr line, screened, at most 200 bytes, whitespace replaced by `_` (one status-line token)."""
    for line in (stderr or "").splitlines():
        if line.strip() and line not in STDERR_NOTES:  # notes of the runner are not the child's own words
            return re.sub(r"\s+", "_", screen_text(line.strip(), 200).strip())
    return ""


def _scope_record(source, snap: str) -> dict:
    """Spec 042: the scope check as measured by the FINAL verify. `source` is that verify's evidence dict (_verify_evidence)
    or, for a caller with only the log file, its path (the last verify section is read). in_scope are changed paths inside
    the allow list, foreign the paths outside it, unreadable the allowed paths no bytes could be compared for (the state is
    then not-checked, never passed), unbaselined the declared ignored paths with no baseline. Attribution is always unknown."""
    if isinstance(source, dict):
        ev = source
    else:
        try:
            text = Path(source).read_text(encoding="utf-8")
        except OSError:
            text = ""
        last = text.rpartition("\nsnapshot rc=")[2] if "\nsnapshot rc=" in text else ""
        if text.rstrip().endswith("after gates: clean"):
            last = ""
        lines = last.splitlines()
        ch = [ln[8:] for ln in lines if ln.startswith("CHANGED ")]
        ev = {"in_scope": ch, "outside": [], "unreadable": [], "unbaselined": []}
        if snap.startswith("CHANGED:"):
            ev["outside"] = [p for p in snap[len("CHANGED:"):].split(",") if p]
    foreign, unreadable = sorted(ev["outside"]), sorted(ev.get("unreadable") or [])
    state = ("not-checked" if snap == SNAPSHOT_SKIPPED or foreign or unreadable else
             "failed" if snap == "TAMPERED" or snap.startswith("ERROR") else "passed")
    return {"state": state,
            "in_scope": [{"path": p, "attribution": "unknown"} for p in sorted(ev["in_scope"])],
            "foreign": [{"path": p, "attribution": "unknown"} for p in foreign],
            "unreadable": unreadable, "unbaselined": sorted(ev.get("unbaselined") or [])}


def _gate_block(spec: dict) -> list[str]:
    """One `gate <state> rc=<rc|none> cmd=<argv> last=<last line>` line per gate: not passed first, then passed, in run order."""
    rows = spec.get("gate_results") or []
    lines = [(r.get("state") == "passed",
              f"gate {r.get('state')} rc={'none' if r.get('rc') is None else r['rc']} cmd={shlex.join(r['argv'])} "
              f"last={r.get('last_line') or ''}") for r in rows]
    return [ln for passed, ln in lines if not passed] + [ln for passed, ln in lines if passed]


def _gates_token(spec: dict) -> str:
    """`gates=<passed>/<total>` plus the not passed gates grouped by state, each `<program>:rc=<rc|none>`."""
    rows = spec.get("gate_results")
    if not rows:
        return ""
    groups = {"failed": [], "not-checked": []}
    for r in rows:
        if r.get("state") != "passed":
            groups.setdefault(r.get("state"), []).append(f"{Path(r['argv'][0]).name}:rc={'none' if r.get('rc') is None else r['rc']}")
    groups = {k: v for k, v in groups.items() if v}
    token = f" gates={sum(1 for r in rows if r.get('state') == 'passed')}/{len(rows)}"
    return token + "".join(f" {state}:{','.join(items)}" for state, items in groups.items())


def _claim_check(spec: dict, run_dir: Path, out_path: Path, free: bool) -> dict:
    """Spec 042 phase 2 (FR-012 to FR-016): compare the claims block of the report with the run. Advisory: the result goes to
    claims.json and run.json['claims'] and never changes the outcome. Returns the result plus `stopped`."""
    try:
        if free:  # a free reply is data, not a delegate report
            result = {"state": "not-checked", "reason": "free-run", "unsupported": 0, "items": [], "omitted": [],
                      "weak": [], "unclaimed": [], "stopped": False, "not_checked": []}
        else:
            scope = spec.get("scope") or {}
            changed = [f["path"] for f in (scope.get("in_scope") or []) + (scope.get("foreign") or [])]
            run = {"changed": changed, "gate_results": spec.get("gate_results") or [], "stop_rule": spec.get("stop_rule") or "",
                   "unreadable": scope.get("unreadable") or [], "unbaselined": scope.get("unbaselined") or []}
            result = _load("check_claims", _scripts(spec)).check(out_path.read_text(encoding="utf-8", errors="replace"), run)
    except (OSError, ScriptsTampered, ValueError, KeyError, TypeError, AttributeError) as exc:
        result = {"state": "not-checked", "reason": f"claim-check-error:{type(exc).__name__}", "unsupported": 0,
                  "items": [], "omitted": [], "weak": [], "unclaimed": [], "stopped": False, "not_checked": []}
    stored = {k: v for k, v in result.items() if k != "stopped"}
    spec["claims"] = stored
    with contextlib.suppress(OSError):
        _write_json(run_dir / "claims.json", stored)
    return result


def _claims_token(spec: dict) -> str:
    c = spec.get("claims")
    if not c:
        return ""
    token = f" claims=checked:{c['unsupported']} unsupported" if c.get("state") == "checked" else " claims=not-checked"
    if c.get("omitted"):
        token += " omitted=" + ",".join(c["omitted"])
    if c.get("weak"):
        token += " weak=" + ",".join(c["weak"])
    return token


def _status(spec: dict, report: str, snap: str, out_path: Path) -> str:
    reason = f" reason={spec['reason']}" if spec.get("reason") else ""
    detail = f" detail={spec['reason_detail']}" if spec.get("reason_detail") else ""
    foreign = (spec.get("scope") or {}).get("foreign") or []
    scope = f" scope=not-checked:{','.join(f['path'] for f in foreign)} attribution=unknown" if foreign else ""
    ran = spec.get("gate_sandbox")
    sandbox = ("not-run" if not ran else "sandbox-exec" if ran == "sandbox-exec"
               else "none(consented)" if spec.get("gate_consent") == "settings" else "none")
    audit = f" sandbox={sandbox} review={spec.get('review') or 'none'} accepted={spec.get('accepted') or 'not-recorded'}"
    return (f"dispatch {spec['run_id']} {spec['model']} rc={spec['rc']} report={report} "
            f"lint={spec.get('scripts_source') or 'installed'} snapshot={snap} "
            f"outcome={spec['outcome']}{reason}{detail}{_gates_token(spec)}{_claims_token(spec)}{scope} out={out_path}{audit} "
            f"(resume with --resume {out_path.parent.resolve()})")


_MIRROR_FACTS = "skipped: the copy of run.json and prompt.md in the home repo; no record lost, run.json stays in {run_dir}; no action needed"


def source_uncommitted_note(paths) -> None:
    """Spec 042 FR-021a: once on stderr when the source checkout has uncommitted edits under installed paths; never blocks.
    FR-030: when the stale check read the stored install record instead of comparing now, say so with its age."""
    from . import doctor
    source = doctor.source_uncommitted(paths)
    if source is None:
        return
    text = (f"WB_SOURCE_UNCOMMITTED: {source} has uncommitted edits under installed paths; the install was not compared "
            "against them (D82: only commits count). Dispatch continues.")
    try:
        receipt = doctor.InstallReceipt.load(paths.receipt)
        item = doctor.install_match_item(paths, receipt.release_hash)
    except (OSError, ValueError, AttributeError):
        item = None
    if item is not None and item.tested == "record":
        text += f" install-match was read from a stored record: not verified now, {doctor.format_age(item.age or 0)}."
    print(text, file=sys.stderr)


def _mirror(spec: dict, run_dir: Path, home_repo: str | None, prompt: str | None = None) -> str | None:
    """D46: write run.json (from the in-memory spec) and prompt.md to <home>/specs/consumers/<repo>/runs/<run-id>/.
    prompt.md is the launched prompt on the first turn; on resume it is the run-dir copy only when its sha256 matches
    the trusted record (022 FR-003), else it is skipped and spec["mirror_error"] says so. Never creates a missing home
    repo. Return an error string (also for an OSError), else None."""
    home = resolve_home_repo(home_repo, Path(spec["cwd"]) if spec.get("cwd") else None)
    if not home:
        print(f"run spec not mirrored: no home repo ({_MIRROR_FACTS.format(run_dir=run_dir)})", file=sys.stderr)
        return None
    if not Path(home).is_dir():
        return "home-repo-missing"
    try:
        if prompt is None and (run_dir / "prompt.md").is_file():
            record, _ = _trust_record(spec, run_dir)
            text = (run_dir / "prompt.md").read_bytes()
            protected = spec.get("snapshot_trust") in ("private", "broker")
            if record is None and protected:  # a protected run with no readable record has nothing to check the prompt against
                spec["mirror_error"] = "trust-record-missing"
            elif record is None or _sha256_bytes(text) == record.get("prompt_sha256"):
                prompt = text.decode("utf-8", "replace")
            else:
                spec["mirror_error"] = "prompt-tampered"
        dest = Path(home) / "specs" / "consumers" / Path(spec["cwd"]).name / "runs" / run_dir.name
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "run.json").write_text(json.dumps(spec, indent=1) + "\n", encoding="utf-8")
        if prompt is not None:
            (dest / "prompt.md").write_text(prompt, encoding="utf-8")
    except OSError as exc:
        return f"OSError: {exc}"
    return None


def _mirror_and_note(spec: dict, run_dir: Path, home_repo: str | None, prompt: str | None) -> None:
    """Mirror; a mirror error is recorded in run.json and stderr and never changes the exit code (022 FR-010)."""
    spec.pop("mirror_error", None)
    err = _mirror(spec, run_dir, home_repo, prompt) or spec.get("mirror_error")
    if err:
        spec["mirror_error"] = err
        _write_json(run_dir / "run.json", spec)
        print(f"run spec not mirrored: {err} ({_MIRROR_FACTS.format(run_dir=run_dir)})", file=sys.stderr)


def _exit_code(outcome: str | None, reason: str | None, rc) -> int:
    """Exit map: 0 green; 4 unverified (spec 042); 75 quota-paused; 69 blocked; 2 child usage error; 1 any other red."""
    if outcome == "unverified":
        return EXIT_UNVERIFIED
    if outcome != "red":
        return EXIT_OK
    if reason == "quota-paused":
        return EXIT_QUOTA
    if reason == "blocked":
        return EXIT_BLOCKED
    return EXIT_USAGE if rc == EXIT_USAGE else EXIT_RED  # keep a child usage error distinct from red


def _finish(spec: dict, run_dir: Path, out_path: Path, result: dict, home_repo: str | None,
            verify_name: str = "verify.txt", prompt: str | None = None) -> int:
    report, snap, vrc = _verify(spec, run_dir, out_path, verify_name)
    evidence = spec.pop("_verify_evidence", None) or {"in_scope": [], "outside": [], "unreadable": [], "unbaselined": []}
    free = spec.get("kind") == "free"
    if free:  # spec 037: a free run spawns no Worker and its reply carries no WORKERS SPAWNED line
        fan_reason, spec["workers_spawned"] = None, 0
    else:
        fan_reason = _fan_out_check(spec, out_path)
    gated, skipped, gate_reason = bool(spec.get("gate_commands")), False, None
    if gated and _BROKER_SAFE_WRITES:
        gated, skipped, spec["gate_results"] = False, True, None  # a broker child never runs commands for its Lead
    elif gated and report == "none":  # tampered scripts: run no gate with them
        gate_reason = None  # the run is red snapshot-tampered; the rows say why no gate was checked
        spec["gate_results"] = [{"id": f"g{n}", "argv": g["argv"], "cwd": g["cwd"], "expect_rc": g["expect_rc"], "rc": None,
                                 "state": "not-checked", "reason": "gates-not-run-tampered", "last_line": ""}
                                for n, g in enumerate(spec["gate_commands"], 1)]
    elif gated:  # after _verify; a second verify then catches a gate that writes into the repo (025 #107)
        spec["gate_results"], gate_reason = _run_gates(spec, out_path.resolve() if free else None)
        if spec.get("resumes"):
            spec["resumes"][-1]["gate_results"] = spec["gate_results"]
        src2, slog2, snap2 = _snapshot_verify(spec, run_dir)
        with open(run_dir / verify_name, "a", encoding="utf-8") as fh:
            fh.write("after gates: clean\n" if src2 == 0 else f"after gates:\nsnapshot rc={src2}\n{slog2}")
        if snap in ("clean", SNAPSHOT_SKIPPED) or snap.startswith("CHANGED:"):
            # 042 (sol review F2): the final verify is the evidence, even when it is clean. TAMPERED and ERROR keep their own
            # reasons through _outcome; an outside change seen now is scope-foreign-change (timing cannot say who wrote it)
            snap, vrc = snap2, src2
            evidence = _verify_evidence(spec, src2, slog2)
    stdout, stderr = result.get("stdout") or "", result.get("stderr") or ""
    is_error = bool(result.get("is_error"))
    spec["is_error"] = is_error
    failed = result["rc"] != 0 or is_error
    # stderr always; stdout only when the child failed or sent no WORKERS SPAWNED line (a compliant report may quote the text)
    text = stderr[-4000:] + ("\n" + stdout[-4000:] if failed or parse_workers_spawned(stdout) is None else "")
    cls = free_launch.Classification(None)
    if free:  # a free reply is data: only the wrapper's stderr of a failed call can mean quota or blocked
        text = stderr[-4000:] if failed else ""
        cls = free_launch.classify_rc(result["rc"], stdout, stderr, spec.get("model")) if failed else cls
        quota = cls.reason == "quota-paused" or bool(QUOTA_RE.search(text))
    elif failed or parse_workers_spawned(stdout) is None:  # D116: a finished reply is no capacity pause, report or not
        quota = bool((LIMIT_RE if not failed and stdout.strip() else QUOTA_RE).search(text))
    else:  # clean turn with a report: only an anchored stderr line counts, not an incidental 429 or "rate limit"
        quota = any(("hit a usage or rate limit" in ln or CLAUDE_QUOTA_RE.search(ln)
                     or (ln.startswith("ERROR:") and LIMIT_RE.search(ln))) for ln in stderr[-4000:].splitlines())
    blocked = bool(BLOCKED_RE.search(text)) or cls.reason == "blocked"
    timed_out = result["rc"] == 124 and TIMEOUT_MARK in stderr
    # A free reply is not a delegate report: the format check never decides it. Gates green, no gates unverified (FR-008).
    spec["scope"] = _scope_record(evidence, snap)
    claims = _claim_check(spec, run_dir, out_path, free)
    if not free and not claims.get("stopped") and _REPORT_BLOCKED_RE.search(
            strip_claims_fences(_read_text(out_path))):  # 045 FR-002: advisory only (D85 items 6, 9)
        print("warning: report-says-blocked (no claims-block stop; outcome unchanged)", file=sys.stderr)
        spec["claims"]["warnings"] = spec["claims"].get("warnings", []) + ["report-says-blocked"]
        with contextlib.suppress(OSError):
            _write_json(run_dir / "claims.json", spec["claims"])
    no_changes = (not free and spec.get("task_access") != "read" and bool((spec.get("gates") or {}).get("allow"))
                  and _snapshot_aware(spec) and not evidence.get("in_scope") and not evidence.get("unbaselined"))
    if live_events.PIPE_LEFT_OPEN.is_set():  # kept for every later turn: that process may still run
        spec["output_pipe_left_open"] = True
    outcome, reason = _outcome(spec, "COMPLIANT" if free and report != "none" else report, vrc, result["rc"], fan_reason,
                               gate_reason, gated, quota, snap, blocked, is_error, timed_out,
                               no_report=_report_empty(out_path), stopped=bool(claims.pop("stopped", False)),
                               broker_skipped=skipped, pipe_left_open=bool(spec.get("output_pipe_left_open")),
                               scope_unreadable=bool(spec["scope"].get("unreadable")), no_changes=no_changes)
    if free and cls.reason in FREE_WRAPPER_REASONS:  # spec 037 R6: the wrapper's own refusal names the reason
        outcome, reason = "red", cls.reason
    spec["outcome"] = outcome
    spec["reason"] = reason
    spec["state"] = _outcome_state(outcome)
    detail = _stderr_detail(stderr) if outcome == "red" and (reason in DETAIL_REASONS or not stdout.strip()) else ""
    if free and outcome == "red" and reason == "blocked" and cls.reason == "blocked":  # the host is named (R6)
        detail = re.sub(r"\s+", "_", screen_text(cls.detail, 200).strip())
    if reason == "snapshot-skipped":  # ranked inside _outcome; this only names why
        detail = re.sub(r"\s+", "_", SNAPSHOT_SKIP_REASON)
    if detail:
        spec["reason_detail"] = detail
    else:
        spec.pop("reason_detail", None)
    code = _exit_code(outcome, reason, result["rc"])
    _record_ledger_return(spec, code)
    _write_json(run_dir / "run.json", spec)
    block = _gate_block(spec)
    if block:
        _wtext(run_dir / "gates.txt", "\n".join(block) + "\n")
    print(_status(spec, report, snap, out_path))
    for line in block:
        print(line)
    for item in (spec.get("claims") or {}).get("items") or []:
        print(f"unsupported {item['kind']} claimed={item['claimed']} observed={item['observed']}")
    for path in (spec.get("claims") or {}).get("unclaimed") or []:
        print(f"unclaimed-change {path}")
    if report.startswith("NON-COMPLIANT:") and not free:
        print(f"report-fault {report[len('NON-COMPLIANT:'):]}")
    _mirror_and_note(spec, run_dir, home_repo, prompt)
    return code


def _red_before_run(spec: dict, run_dir: Path, reason: str, detail: str, home_repo: str | None,
                    out_name: str = "stdout.md", snap: str = "none", code: int = EXIT_RED) -> int:
    """No child ran. Record red/<reason>, print one status line, return code (default 1)."""
    out_path = run_dir / out_name
    _wtext(out_path, "")
    spec.update(rc=-1, outcome="red", state="failed", reason=reason,
                reason_detail=re.sub(r"\s+", "_", screen_text(detail, 200).strip()))
    _record_ledger_return(spec, code)
    _write_json(run_dir / "run.json", spec)
    print(_status(spec, "none", snap, out_path))
    _mirror_and_note(spec, run_dir, home_repo, None)
    return code


def _emit_refusal(rule_id: str, value) -> None:
    """Spec 042 FR-022: the rule, the value and one fix, on stderr, after the existing status line. Reporting only."""
    print(rules.refuse(rule_id, value), file=sys.stderr)


def _grants_rule(code: str, why: str) -> str:
    """Rule id for a `_grants_from_slots` refusal; the text of `why` is the offending value."""
    if code == "refused-bash-allow":
        return "bash-allow-credential" if why.startswith("credential-seeking prefix") else "bash-allow-invalid"
    if why.startswith("GATES must be a JSON list") or why in ("not valid JSON", "must be a list"):
        return "gates-not-json-list"
    if why.startswith("credential-seeking gate"):
        return "gate-credential-path"
    if "resolves outside --cwd" in why or "cwd must be a relative path" in why:
        return "gate-cwd-outside"
    return "gate-danger" if "danger list" in why else "gates-invalid"


def _forward_render_refusal(err: str, why: str) -> None:
    """Print the first refusal block the renderer wrote; a render failure without one gets `render-refused`."""
    lines = (err or "").splitlines()
    for n, ln in enumerate(lines):
        if ln.startswith("refused: ") and n + 2 < len(lines) and lines[n + 1].startswith("value: ") and lines[n + 2].startswith("fix: "):
            print("\n".join(lines[n:n + 3]), file=sys.stderr)
            return
    _emit_refusal("render-refused", why)


def _refuse_non_git(spec: dict, run_dir: Path, lint: Path, cwd: Path, why: str, msg: str | None = None) -> int:
    """Non-git cwd and a delegate that can write (or read-only is not established): refuse before any launch."""
    msg = msg or non_git_refusal(cwd, why)
    _wtext(lint, msg + "\n")
    spec["outcome"], spec["reason_detail"] = "refused-non-git", msg
    spec["state"] = _outcome_state(spec["outcome"])
    _write_json(run_dir / "run.json", spec)
    print(f"dispatch {spec['run_id']} {spec['model']} refused refused-non-git: {msg} lint={lint}")
    _emit_refusal("non-git-refused", msg)
    return EXIT_REFUSED


def _launch_failed(spec: dict, run_dir: Path, exc: Exception, home_repo: str | None, out_name: str = "stdout.md") -> int:
    """022 FR-009: launch() raised, so no child ran. Record red/launch-failed, print one status line, return 1."""
    if isinstance(exc, CallerSandboxed):  # #94: blocked, exit 69, the fix in the detail
        return _red_before_run(spec, run_dir, "blocked", f"{exc.code}: {exc}; {exc.fix or SANDBOX_FIX}", home_repo, out_name,
                               code=EXIT_BLOCKED)
    return _red_before_run(spec, run_dir, "launch-failed", f"{type(exc).__name__}: {exc}", home_repo, out_name)


def _record_ledger_node(spec: dict, slots: dict) -> None:
    """Add a `dispatched` ledger node for this run (id = run id), once: spec 042 FR-015 writes it before the first refusal
    exit, so a later call is a no-op. A failure goes to run.json, never the outcome."""
    if spec.get("ledger_node"):
        return
    spec["ledger_node"] = True
    try:
        from .. import host_ledger  # lazy, like cli.py
        from .cli import _paths
        task = slots.get("TASK") if isinstance(slots, dict) else None
        if not host_ledger.record_dispatch_run(_paths().state, spec, task if isinstance(task, str) else None):
            spec["ledger_error"] = "ledger write failed"
    except Exception as exc:
        spec["ledger_error"] = f"{type(exc).__name__}: {exc}"


def _row_exit_code(spec: dict) -> int:
    """The dispatch exit code of a finished run, read back from its outcome word (contracts/verdict-reason-codes.md)."""
    outcome = str(spec.get("outcome") or "")
    if outcome in ("green", "red", "unverified"):
        return _exit_code(outcome, spec.get("reason"), spec.get("rc"))
    if outcome == "cancelled":
        return EXIT_CANCELLED
    if outcome == "dry-run":
        return EXIT_OK
    return EXIT_REFUSED if outcome.startswith("refused") or outcome == "credential-seeking" else EXIT_RED


def _ensure_return_row(run_dir: Path, slots: dict, code: int | None = None) -> None:
    """Spec 042 FR-015: a run that ended without _finish (refused, cancelled, dry-run, snapshot-failed) still writes one
    return row, linked to its dispatched row. Does nothing when the run already wrote its row."""
    spec = _read_run_json(run_dir)
    if not spec.get("run_id") or not spec.get("outcome") or spec.get("ledger_returned"):
        return
    _record_ledger_node(spec, slots)
    _record_ledger_return(spec, code)
    with contextlib.suppress(OSError):
        _write_json(run_dir / "run.json", spec)


def _record_ledger_return(spec: dict, exit_code: int | None = None) -> None:
    """Add a `returned` ledger row for this run. exit_code is the code the process returns (F9); a caller that does not
    know it gets it read back from the outcome word. spec["ledger_returns"] counts the rows of this run (a resume turn
    adds one each). A failure goes to run.json, never the outcome."""
    if not spec.get("run_id") or not spec.get("outcome"):
        return
    try:
        from .. import host_ledger  # lazy, like cli.py
        from .cli import _paths
        spec["ledger_returned"] = True
        spec["ledger_returns"] = int(spec.get("ledger_returns") or 0) + 1
        spec["exit_code"] = exit_code if exit_code is not None else _row_exit_code(spec)
        spec["state"] = spec.get("state") or _outcome_state(spec.get("outcome"))
        if not host_ledger.record_dispatch_return(_paths().state, spec):
            spec["ledger_return_error"] = "ledger write failed"
    except Exception as exc:
        spec["ledger_return_error"] = f"{type(exc).__name__}: {exc}"


def _grants_from_slots(slots: dict, cwd: Path, scripts: Path = SCRIPTS) -> tuple[list | None, list, tuple | None]:
    """Parse GATES and BASH_ALLOW. Return (gates, bash_allow, None) or (None, [], (refused outcome, why))."""
    rd = _load("render_dispatch", scripts)
    raw = slots.get("GATES")
    if isinstance(raw, str) and raw.strip():
        try:
            decoded = json.loads(raw)
        except ValueError:
            decoded = None
        if not isinstance(decoded, list):
            return None, [], ("refused-gates", "GATES must be a JSON list, got string")
    gates, why = rd.parse_gates(raw)
    if why:
        return None, [], ("refused-gates", why)
    for warning in getattr(rd, "weak_gate_warnings", lambda *_: [])(gates, cwd):  # 042 FR-010: never a refusal
        print(warning, file=sys.stderr)
    for g in gates or []:
        joined = " ".join(g["argv"])
        if GATE_CREDENTIAL_RE.search(joined) or GATE_CREDENTIAL_RE.search(g["cwd"]) or names_credential(g["argv"]):
            return None, [], ("refused-gates", f"credential-seeking gate {joined!r}")
        if not (cwd / g["cwd"]).resolve().is_relative_to(cwd):
            return None, [], ("refused-gates", f"gate cwd {g['cwd']!r} resolves outside --cwd")
    bash_allow, why = rd.bash_allow_list(slots.get("BASH_ALLOW"))
    if why:
        return None, [], ("refused-bash-allow", why)
    for prefix in bash_allow:
        if GATE_CREDENTIAL_RE.search(prefix) or names_credential(prefix.split()):
            return None, [], ("refused-bash-allow", f"credential-seeking prefix {prefix!r}")
    for warning in getattr(rd, "effect_gate_warnings", lambda *_: [])(bash_allow, gates):  # 045 FR-004: never a refusal
        print(warning, file=sys.stderr)
    return gates, bash_allow, None


def _resolves(name: str, base: Path, path: str | None) -> bool:
    if "/" in name:
        target = Path(name) if os.path.isabs(name) else base / name
        return target.is_file() and os.access(target, os.X_OK)
    return shutil.which(name, path=path) is not None


def capability_preflight(gates, bash_allow, cwd, path: str | None = None) -> list[str]:
    """Return one message per GATES executable or BASH_ALLOW first word that does not resolve (FR3.1).
    A path is checked against its gate cwd under `cwd`; a bare name uses `shutil.which` on `path` (default PATH)."""
    cwd = Path(cwd)
    misses = []
    for i, g in enumerate(gates or []):
        argv = g.get("argv") or []
        if argv and not _resolves(str(argv[0]), cwd / g.get("cwd", "."), path):
            misses.append(f"gate[{i}] executable not found: {argv[0]}")
    for i, prefix in enumerate(bash_allow or []):
        words = prefix.split()
        if words and not _resolves(words[0], cwd, path):
            misses.append(f"bash_allow[{i}] executable not found: {words[0]}")
    return misses


def _record_lead(spec: dict, lead_dir: Path) -> None:
    """After a Lead turn: `broker_workers_spawned` (None when unreadable) and `children` (D60), one entry per broker
    result file in lead_dir (regular files only, at most total + resumes), so the mirrored run.json links the Workers."""
    try:
        lead = json.loads((lead_dir / "run.json").read_text(encoding="utf-8"))
        spec["broker_workers_spawned"] = lead.get("workers_spawned")
    except (OSError, ValueError):
        lead = {}
        spec["broker_workers_spawned"] = None
    fan = spec.get("fan_out") or {}
    resumes = lead.get("resumes") if type(lead.get("resumes")) is int else 0
    children = []
    for path in sorted(lead_dir.glob("*.result.json")):
        if len(children) >= fan.get("total", 0) + resumes:
            break
        if path.is_symlink() or not path.is_file():
            continue
        res, cspec = {}, {}
        try:
            res = json.loads(path.read_text(encoding="utf-8"))
            cid, root = res.get("child_run_id"), res.get("resumed_from") or res.get("request_id")
            if cid and root:
                cspec = json.loads((lead_dir / "workers" / root / "runs" / cid / "run.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        res, cspec = (res if isinstance(res, dict) else {}), (cspec if isinstance(cspec, dict) else {})
        children.append({"request_id": res.get("request_id"), "child_run_id": res.get("child_run_id"),
                         "model": cspec.get("model"), "status": res.get("status"), "outcome": res.get("outcome")})
    spec["children"] = children


DEFAULT_EFFORT_SLOT = "as set by the transport; medium when unset"  # render_dispatch SLOT_DEFAULTS["EFFORT"]
EFFORT_LEVELS = ("low", "medium", "high", "max", "ultra")
# The slot line sits between CLASSIFICATION and SECOND-OPINION JUSTIFICATION in slots.md; an EFFORT: line elsewhere (the TASK
# text) is the author's and stays.
_EFFORT_LINE_RE = re.compile(r"^(CLASSIFICATION:[^\n]*\n)EFFORT:[^\n]*\n(?=SECOND-OPINION JUSTIFICATION:)", re.M)
_EFFORT_VALUE_RE = re.compile(r"\s*(%s)\s*(?:(?:--|\u2014|;|:|,|\.)(?:\s.*)?)?" % "|".join(EFFORT_LEVELS), re.S)


def slot_effort(slots: dict) -> str | None:
    """#264: the level the EFFORT slot value starts with, as a whole value ("high", "high.", "high -- why"), else None.
    "not high; use low" names no level this way and leaves the effort to the transport. The slot drives the real --effort."""
    text = slots.get("EFFORT") if isinstance(slots, dict) else None
    if not isinstance(text, str) or text.strip() == DEFAULT_EFFORT_SLOT: return None  # the transport decides
    m = _EFFORT_VALUE_RE.fullmatch(text.lower())
    return m.group(1) if m else None


def model_prompt(prompt: str) -> str:
    """#264: the prompt the model sees. The EFFORT line is a setting, not an instruction: dispatch applies it as --effort,
    so the line is dropped here. prompt.md and the lint keep it (element 9)."""
    return _EFFORT_LINE_RE.sub(r"\1", prompt, count=1)


def run(args) -> int:
    if getattr(args, "resume", None):
        return resume(args)
    if not args.slots or not args.model:
        print("dispatch: --slots and --model are required", file=sys.stderr)
        return EXIT_USAGE
    model = args.model
    kind = _kind(model)
    if kind is None:
        print(f"dispatch: {model} not supported, use agent.sh")
        return EXIT_USAGE
    slots_path = Path(args.slots).resolve()
    try:
        slots = json.loads(slots_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"dispatch: cannot read slots: {exc}", file=sys.stderr)
        _emit_refusal("slots-unreadable", f"{slots_path}: {exc}")
        return EXIT_USAGE
    # #264: slot EFFORT drives the real setting. --effort and a slot level that differ are refused, never guessed.
    from_slot = slot_effort(slots) if kind != "free" else None  # free models take no effort setting
    if args.effort and from_slot and args.effort != from_slot:
        print(f"dispatch: effort-conflict: --effort {args.effort} and slot EFFORT {from_slot} differ; set one, or make them equal",
              file=sys.stderr)
        return EXIT_USAGE
    # Claude with no level keeps the claude CLI default (operator settings); record null, not a guess.
    effort = args.effort or from_slot or (None if kind in ("claude", "free") else "medium")
    if kind == "claude" and effort is not None and effort not in _efforts_for(model):
        print(f"dispatch: effort {effort} not allowed for {model}, use one of: {' '.join(_efforts_for(model))}",
              file=sys.stderr)
        return EXIT_USAGE
    if not isinstance(slots, dict):
        print(f"dispatch: slots must be a JSON object, got {type(slots).__name__}: {slots_path}", file=sys.stderr)
        _emit_refusal("slots-unreadable", f"{slots_path}: {type(slots).__name__}")
        return EXIT_USAGE
    hit = credential_hit(slots, args.cwd or os.getcwd())  # 025 (#105): the broker's request text screen, before anything is written
    if hit:
        print(f"dispatch: refused credential-seeking ({hit})", file=sys.stderr)
        _emit_refusal(credential_rule_id(hit), hit)
        return EXIT_REFUSED
    control = control_char_hit(slots)  # 026 (#109): C0, DEL and bidi controls, before anything is written
    if control:
        print(f"dispatch: refused-control-char (slot {control[0]} {control[1]})", file=sys.stderr)
        _emit_refusal("control-char", f"slot {control[0]} {control[1]}")
        return EXIT_REFUSED
    cwd = Path(args.cwd or os.getcwd()).resolve()
    if not cwd.is_dir():
        print(f"dispatch: cwd is not a directory: {cwd}", file=sys.stderr)
        return EXIT_USAGE
    if args.run_dir and not _run_dir_ignored(Path(args.run_dir).resolve(), cwd):
        print(f"dispatch: --run-dir {Path(args.run_dir).resolve()} is inside --cwd and not git-ignored; "
              "later snapshot verifies would see its files", file=sys.stderr)
        return EXIT_USAGE
    run_id = new_run_id(model)
    run_dir = Path(args.run_dir or default_parent(cwd)).resolve() / run_id
    try:
        run_dir.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        print(f"dispatch: cannot create run directory {run_dir}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    print(f"agents-inc dispatch: run {run_id} dir {run_dir}", file=sys.stderr)  # 027 FR-007
    global _LIVE_SINK
    sink = _LIVE_SINK = EventSink(run_dir, safe_writes=_BROKER_SAFE_WRITES)
    live_events.PIPE_LEFT_OPEN.clear()
    sink.emit("agents-inc", {"type": "run.start", "run_id": run_id, "model": model, "kind": kind})
    code, outcome = EXIT_RED, "red"
    saved_handlers = _install_cancel_handlers()
    try:
        _start_run_record(run_dir, run_id, kind, model, effort, slots, slots_path, cwd)
        # Codex Desktop cannot write the private trust store and cannot nest the Codex sandbox.
        # Diagnose the caller before pinning so this is not mislabeled as a snapshot failure.
        where = caller_sandbox() if not _BROKER_SAFE_WRITES and not args.dry_run and kind in ("claude", "codex") else None
        if where and where.startswith("CODEX_SANDBOX"):
            spec = _read_run_json(run_dir) or {"run_id": run_id, "kind": kind, "model": model, "effort": effort,
                                                "schema_version": 1, "cwd": str(cwd), "rc": None, "outcome": None,
                                                "session_id": None}
            code = _launch_failed(spec, run_dir, CallerSandboxed(where, CODEX_DESKTOP_FIX, "caller-sandboxed-codex"),
                                  getattr(args, "home_repo", None))
        else:
            code = _run_dir_phase(args, model, kind, effort, slots, slots_path, cwd, run_id, run_dir)
        _ensure_return_row(run_dir, slots, code)
        outcome = _run_end_outcome(run_dir, code)
        return code
    except Cancelled:  # launch() already killed and reaped the delegate's group
        outcome, code = "cancelled", EXIT_CANCELLED
        if not _mark_cancelled(run_dir, run_id, model):
            outcome = "cancel-unknown"  # the pane and the board read an unknown word as failed or trouble
        _ensure_return_row(run_dir, slots, code)
        return code
    except BaseException:
        outcome = "cancelled"  # KeyboardInterrupt and anything else that escapes: launch() reaped the child
        raise
    finally:
        _restore_handlers(saved_handlers)
        live_events.CHILD_START = None
        _LIVE_SINK = None
        spec_rc = _read_run_json(run_dir).get("rc")
        sink.emit("agents-inc", {"type": "run.end", "outcome": outcome, "rc": spec_rc if isinstance(spec_rc, int) else code})
        sink.close()
        if sink.error:  # 027 FR-009: a viewer problem never changes the verdict; run.json records it
            spec = _read_run_json(run_dir)
            if spec:
                spec["events_error"] = sink.error
                with contextlib.suppress(OSError):
                    _write_json(run_dir / "run.json", spec)


def _start_run_record(run_dir: Path, run_id: str, kind: str, model: str, effort, slots: dict, slots_path: Path,
                      cwd: Path) -> None:
    """Spec 042 FR-015 (sol review F4): write minimal complete run metadata and the `dispatched` row before pinning or any
    cancellable preparation, so a cancel or an early failure still has a spec a return row can be built from. Best effort:
    an OSError here leaves the later phase to write the spec as before."""
    try:
        if not _BROKER_SAFE_WRITES:  # a broker child's writes are create-only: _run_dir_phase writes its copy once
            shutil.copyfile(slots_path, run_dir / "slots.json")
        spec = {"run_id": run_id, "kind": kind, "slots": str(slots_path), "model": model, "effort": effort,
                "schema_version": 1, "slots_sha256": _sha256_bytes(slots_path.read_bytes()),
                "slots_path": str(run_dir / "slots.json"), "cwd": str(cwd),
                "review": "none", "accepted": "not-recorded",
                "rc": None, "outcome": None, "session_id": None}
        _record_ledger_node(spec, slots)
        _write_json(run_dir / "run.json", spec)
    except OSError:
        pass


def _on_cancel_signal(signum, frame) -> None:
    for s in CANCEL_SIGNALS:  # one cancellation: a second signal during cleanup changes nothing
        signal.signal(s, signal.SIG_IGN)
    raise Cancelled(signal.Signals(signum).name)


def _install_cancel_handlers() -> dict:
    """Make SIGTERM, SIGHUP and SIGINT raise Cancelled (FR-011). Only the main thread may install handlers."""
    if threading.current_thread() is not threading.main_thread():
        return {}
    return {s: signal.signal(s, _on_cancel_signal) for s in CANCEL_SIGNALS}


def _restore_handlers(saved: dict) -> None:
    for s, handler in saved.items():
        signal.signal(s, handler if handler is not None else signal.SIG_DFL)


def _ps(field: str, pid: int) -> str | None:
    """One `ps` field of a process: its text, None when no such process, "" when `ps` cannot run or times out."""
    try:
        out = subprocess.run(["ps", "-o", f"{field}=", "-p", str(int(pid))], capture_output=True, text=True,
                             timeout=5, encoding="utf-8").stdout.strip()
    except (OSError, ValueError, subprocess.SubprocessError):
        return ""
    return out or None


def _process_start(pid: int) -> str | None:
    """`ps` start time of a process (a zombie too): tells a recorded group leader from an unrelated process that took
    its pid. None for no such process; "" when `ps` cannot be read."""
    return _ps("lstart", pid)


def _process_zombie(pid: int) -> bool:
    """True when the process is in state Z."""
    return (_ps("stat", pid) or "").startswith("Z")


def _record_child(spec: dict, run_dir: Path, pid: int, turn: int | None = None) -> None:
    """FR-012: the delegate leads its own process group (start_new_session): note the group and the leader's start
    time in run.json while the run is live, so `dispatch --cancel` can find it."""
    spec["delegate_pgid"], spec["delegate_start"] = pid, _process_start(pid)
    if turn is not None:  # a resume turn: the older outcome is not final while this turn runs
        spec["active_turn"] = turn
    with contextlib.suppress(OSError):
        _write_json(run_dir / "run.json", spec)


CANCEL_KILL_WAIT_S = 2.0  # `--cancel`: seconds to confirm the group is gone after SIGKILL


def _zombie_group(pgid: int, proc: Path = Path("/proc")) -> frozenset:
    """The pids of the group's members when /proc shows each of them as a zombie. Empty when one is alive, when none is
    found, and when /proc cannot answer: not Linux, a /proc of another PID namespace, hidden or unreadable processes."""
    try:
        if os.readlink(proc / "self") != str(os.getpid()):
            return frozenset()
        options = [ln.split()[3].split(",") for ln in (proc / "self/mounts").read_text(encoding="utf-8", errors="replace").splitlines()
                   if ln.split()[1:2] == [str(proc)]]
        if not options or any(o.startswith("hidepid=") and o not in ("hidepid=0", "hidepid=off") for o in options[-1]):
            return frozenset()
        zombies = set()
        for pid in (name for name in os.listdir(proc) if name.isdigit()):
            try:
                fields = (proc / pid / "stat").read_text(encoding="utf-8", errors="replace").rsplit(")", 1)[1].split()
            except (FileNotFoundError, ProcessLookupError):
                continue  # it ended and was reaped since the listing
            if int(fields[2]) != pgid:
                continue
            if fields[0] != "Z" or int(fields[17]) > 1:  # state Z with more threads: only the main thread has ended
                return frozenset()
            zombies.add(int(pid))
        return frozenset(zombies)
    except (OSError, ValueError, IndexError):
        return frozenset()


def _group_gone(pgid: int, wait_s: float = 0.0) -> bool:
    """True when no process of the group runs any more, seen within wait_s. EPERM means the group exists. killpg also
    succeeds for a group of zombies, and a PID 1 that reaps late or never (a container without an init process) keeps
    them: such a group is gone too. Two equal scans are asked for, because a member can fork and end during one scan."""
    deadline = time.monotonic() + wait_s
    while True:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        zombies = _zombie_group(pgid)
        if zombies and zombies == _zombie_group(pgid):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _mark_cancelled(run_dir: Path, run_id: str, model: str) -> bool:
    """Write the cancelled outcome once the delegate group is confirmed gone and return True. Otherwise (D4) print
    cancel-unknown, leave the outcome unset so a later cancel can try again, write the return row with reason
    cancel-unknown and return False. Without os.killpg (Windows) there is no proof to ask for."""
    spec = _read_run_json(run_dir) or {"run_id": run_id, "model": model, "kind": _kind(model) or "unknown"}
    pgid = spec.get("delegate_pgid")
    if hasattr(os, "killpg") and isinstance(pgid, int) and pgid > 1 and not _group_gone(pgid, CANCEL_KILL_WAIT_S):
        print(f"cancel-unknown group {pgid}")
        row = dict(spec, outcome="cancelled", state="not-checked", reason="cancel-unknown", rc=EXIT_CANCELLED)
        row.setdefault("model", model)
        row.setdefault("kind", "unknown")
        if not spec.get("ledger_returned"):
            _record_ledger_return(row, EXIT_CANCELLED)
            spec.update({k: row[k] for k in ("ledger_returned", "ledger_returns", "exit_code") if k in row})
            with contextlib.suppress(OSError):
                _write_json(run_dir / "run.json", spec)
        return False
    spec.update(outcome="cancelled", state="not-checked", reason="cancelled", rc=EXIT_CANCELLED)
    with contextlib.suppress(OSError):
        _write_json(run_dir / "run.json", spec)
    print(f"dispatch {run_id} {model} cancelled")
    return True


def _signal_group(pgid: int, sig, started: str) -> bool | None:
    """Send sig to the group. True: sent, group already gone, or a zombie leader (keep waiting: the kill may have
    worked). False: permission refused and the leader still has the recorded start time (cancel-denied). None: permission
    refused and the leader cannot be shown to be the recorded one (cancel-unknown)."""
    try:
        os.killpg(pgid, sig)
    except ProcessLookupError:
        return True
    except PermissionError:
        if _process_zombie(pgid):
            return True
        return False if _process_start(pgid) == started else None
    return True


def cancel_run(run_dir) -> int:
    """`dispatch --cancel RUN_DIR` (FR-012, spec 053 FR-009): stop the recorded delegate group of a run with no final
    outcome. The leader's identity (recorded start time, a zombie counts) and the group's liveness are separate: a
    signal goes only to a group whose leader has the recorded start time, and success is printed only once the group is
    confirmed gone; then run.json is finalized as cancelled when it has no outcome. SIGTERM, then SIGKILL after
    CANCEL_GRACE_S, then CANCEL_KILL_WAIT_S. cancel-denied and cancel-unknown exit 1. Without os.killpg: nothing to cancel."""
    spec = _read_run_json(Path(run_dir))
    pgid, started = spec.get("delegate_pgid"), spec.get("delegate_start")
    if (not hasattr(os, "killpg") or (spec.get("outcome") and not spec.get("active_turn")) or not isinstance(pgid, int) or pgid <= 1
            or _group_gone(pgid)):
        print("nothing to cancel")
        return EXIT_OK
    unknown = f"cancel-unknown group {pgid}"
    current = _process_start(pgid)
    if not started or not current or current != started:  # unreadable or other leader, group still there: no signal
        print(unknown)
        return EXIT_RED
    for sig, wait_s, tail in ((signal.SIGTERM, CANCEL_GRACE_S, ""), (signal.SIGKILL, CANCEL_KILL_WAIT_S, " (killed)")):
        if sig == signal.SIGKILL:  # the leader may have been replaced while SIGTERM waited
            now = _process_start(pgid)
            if now == "" or (now and now != started):
                print(unknown)
                return EXIT_RED
        sent = _signal_group(pgid, sig, started)
        if sent is None:
            print(unknown)
            return EXIT_RED
        if not sent:
            print(f"cancel-denied group {pgid}")
            return EXIT_RED
        if _group_gone(pgid, wait_s):
            print(f"cancelled group {pgid}{tail}")
            if spec.get("active_turn"):
                return EXIT_OK  # the resuming process writes the result of its turn; the older outcome stays
            if not _read_run_json(Path(run_dir)).get("outcome"):
                spec.update(outcome="cancelled", state="not-checked", reason="cancelled", rc=EXIT_CANCELLED)
                with contextlib.suppress(OSError):
                    _write_json(Path(run_dir) / "run.json", spec)
            return EXIT_OK
    print(unknown)
    return EXIT_RED


def _read_run_json(run_dir: Path) -> dict:
    try:
        data = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _run_end_outcome(run_dir: Path, code: int) -> str:
    """The FR-002 `run.end` outcome for a finished run, read back from the run.json the run path wrote."""
    spec = _read_run_json(run_dir)
    outcome, reason = spec.get("outcome"), spec.get("reason")
    if outcome == "dry-run":
        return "dry-run"
    if isinstance(outcome, str) and outcome.startswith("refused"):
        return "refused"
    if outcome == "red" and reason == "launch-failed":
        return "launch-failed"
    if outcome == "red" and reason == "timeout":
        return "timeout"
    if outcome in ("green", "unverified") or code == EXIT_UNVERIFIED:
        return "done"
    return "red"


def _run_dir_phase(args, model, kind, effort, slots, slots_path, cwd, run_id, run_dir) -> int:
    """Everything after the run directory exists (split from run() for the spec 027 event bracket)."""
    if _BROKER_SAFE_WRITES:  # 025 (#104): a broker Worker loads its Lead's scripts and never probes its own cwd
        sdir, ssrc = _INHERITED_SCRIPTS or (SCRIPTS, "installed")
    else:
        sdir, ssrc = scripts_dir(cwd)
        os.environ.pop(CHECKOUT_SCRIPTS_VAR, None)  # no child, gate or later resume inherits the opt-in
        if ssrc == "checkout":
            print("dispatch: using checkout scripts (AGENTS_INC_CHECKOUT_SCRIPTS=1)", file=sys.stderr)
        _take_consent()
        # 045 FR-005 (#207, guards as 662ddd7): a caller launch() would refuse is told so before pinning. Never for a dry run
        # (it starts no child) or a free model (its own reachability hold decides).
        if not args.dry_run and kind in ("claude", "codex") and (refusal := _caller_sandbox_refusal(kind)):
            early = _read_run_json(run_dir) or {"run_id": run_id, "kind": kind, "model": model, "effort": effort,
                                                "schema_version": 1, "cwd": str(cwd), "rc": None, "outcome": None,
                                                "session_id": None}
            return _launch_failed(early, run_dir, refusal, getattr(args, "home_repo", None))
        if ssrc == "checkout":
            try:
                sdir = _pin_scripts(sdir, run_id)
            except OSError as exc:
                print(f"dispatch: cannot pin checkout scripts: {exc}", file=sys.stderr)
                early = _read_run_json(run_dir) or {"run_id": run_id, "kind": kind, "model": model, "effort": effort,
                                                    "schema_version": 1, "cwd": str(cwd), "rc": None, "outcome": None,
                                                    "session_id": None}
                return _red_before_run(early, run_dir, "snapshot-error", f"cannot pin checkout scripts: {exc}",
                                       getattr(args, "home_repo", None))
    if _BROKER_SAFE_WRITES:
        _wtext(run_dir / "slots.json", slots_path.read_text(encoding="utf-8"))
    else:
        shutil.copyfile(slots_path, run_dir / "slots.json")
    spec = {"run_id": run_id, "kind": kind, "slots": str(slots_path), "model": model, "effort": effort,
            "schema_version": 1, "slots_sha256": _sha256_bytes((run_dir / "slots.json").read_bytes()),
            "slots_path": str(run_dir / "slots.json"),
            "cwd": str(cwd), "chain": ["CoS", model], "snapshot": str(run_dir / "snapshot.json"),
            "gates": {"tier": args.tier, "allow": allow_paths(_slot_str("FILES_IN_SCOPE", slots.get("FILES_IN_SCOPE", "")))},
            "task_access": slots.get("TASK_ACCESS"),
            "permission_mode": (slots.get("PERMISSION_MODE") or "default") if slots.get("TASK_ACCESS") == "read" else (slots.get("PERMISSION_MODE") or DEFAULT_PERMISSION_MODE),
            "codex_write": False if slots.get("TASK_ACCESS") == "read" else codex_write(slots),
            "codex_network": codex_network(slots),
            "stop_rule": _slot_str("STOP_RULE", slots.get("STOP_RULE", "")),
            "scripts_dir": str(sdir), "scripts_source": ssrc, "review": "none", "accepted": "not-recorded",
            "rc": None, "outcome": None, "session_id": None}
    prior = _read_run_json(run_dir)  # the dispatched row is written once, by _start_run_record
    spec.update({k: prior[k] for k in ("ledger_node", "ledger_error") if k in prior})
    lint = run_dir / "lint.txt"
    _record_ledger_node(spec, slots)  # spec 042 FR-015: before the first refusal exit; the later call is a no-op
    input_section = ""
    if kind == "free":  # spec 037 FR-003..FR-006: refuse before render and before any provider call; exit 2
        refusal = free_launch.pre_checks(slots, args, free_launch.load_routing(), cwd, model=model)
        if not refusal:
            try:
                input_section, spec["input_files"] = free_launch.build_input_section(
                    slots, cwd, free_launch.FREE_MODELS[model].max_input_chars)
            except free_launch.InputsRefused as exc:
                refusal = free_launch.Refusal(exc.name, str(exc))
        if refusal:
            _wtext(lint, f"{refusal}: {refusal.detail}\n")
            spec["outcome"] = str(refusal); spec["state"] = _outcome_state(spec["outcome"]); spec["reason_detail"] = refusal.detail
            _write_json(run_dir / "run.json", spec)
            print(f"dispatch {run_id} {model} refused {refusal}: {refusal.detail} lint={lint}")
            _emit_refusal("web-promise" if refusal == "refused-web-promise" else "free-run-precheck",
                          f"{refusal}: {refusal.detail}")
            return EXIT_USAGE
    globs = scope_globs(_slot_str("FILES_IN_SCOPE", slots.get("FILES_IN_SCOPE", "")))
    gates, bash_allow, why = _grants_from_slots(slots, cwd, sdir)
    if globs:
        why = ("refused-scope", f"FILES_IN_SCOPE has glob patterns the scope gate cannot match: {' '.join(globs)}; list exact paths")
    if why:
        _wtext(lint, why[1] + "\n")
        spec["outcome"] = why[0]; spec["state"] = _outcome_state(spec["outcome"]); _write_json(run_dir / "run.json", spec)
        print(f"dispatch {run_id} {model} refused {why[0]}: {why[1]} lint={lint}")
        if why[0] == "refused-scope":
            _emit_refusal("scope-glob", " ".join(globs))
        else:
            _emit_refusal(_grants_rule(why[0], why[1]), why[1])
        return EXIT_REFUSED
    misses = [] if kind == "free" else capability_preflight(
        None if _GRANT_CEILING is not None else gates, bash_allow, cwd,
        (WORKER_PATH + ":" + os.path.dirname(os.path.abspath(shutil.which("claude") or "claude")))
        if _BROKER_SAFE_WRITES else None)
    if misses:
        detail = "; ".join(misses)
        _wtext(lint, detail + "\n")
        spec["outcome"] = "refused-capability"; spec["state"] = _outcome_state(spec["outcome"]); spec["reason_detail"] = detail; _write_json(run_dir / "run.json", spec)
        print(f"dispatch {run_id} {model} refused refused-capability: {detail} lint={lint}")
        _emit_refusal("capability-missing", detail)
        return EXIT_REFUSED
    spec["gate_commands"] = gates or []
    skip = in_git_work_tree(cwd) is False  # git cwd, subdirectory, or unclear answer: capture and verify unchanged
    if skip:
        broad = broad_cwd(cwd)
        if broad:
            return _refuse_non_git(spec, run_dir, lint, cwd, broad, broad_cwd_refusal(broad))
        writes = write_capability(kind, spec, bash_allow)
        if writes:
            return _refuse_non_git(spec, run_dir, lint, cwd, writes)
        spec["snapshot"], spec["snapshot_skip_reason"] = SNAPSHOT_SKIPPED, SNAPSHOT_SKIP_REASON
    spec["allowed_tools"], spec["disallowed_tools"] = (tool_grants(spec, gates, bash_allow, run_dir, read_only=skip or spec["task_access"] == "read")
                                                       if kind == "claude" else (None, None))
    if kind == "claude" and _BROKER_SAFE_WRITES:
        if any(r in LEAD_TOOLS for r in spec["allowed_tools"]):
            raise RuntimeError("a broker Worker is never granted a dispatch tool")  # D60
        bad = ceiling_violation(spec["allowed_tools"], _verifier_rules(spec, run_dir))
        if bad:
            why = f"grant-exceeds-parent: {bad} is not granted to the parent run"
            _wtext(lint, why + "\n")
            spec["outcome"] = "refused-grants"; spec["state"] = _outcome_state(spec["outcome"]); _write_json(run_dir / "run.json", spec)
            print(f"dispatch {run_id} {model} refused refused-grants: {why} lint={lint}")
            _emit_refusal("grant-exceeds-parent", why)
            return EXIT_REFUSED
    rc, prompt, err = render(slots_path, model, sdir)
    if rc != 0:
        _wtext(lint, f"render rc={rc}\n{err}")
        why = " | ".join([ln.strip() for ln in (err or "").splitlines() if ln.strip()][:3])[:400]  # nested Leads cannot read lint
        spec["outcome"] = "refused-render"; spec["state"] = _outcome_state(spec["outcome"]); spec["reason_detail"] = why; _write_json(run_dir / "run.json", spec)
        print(f"dispatch {run_id} {model} refused render rc={rc}: {why} lint={lint}")
        _forward_render_refusal(err, why)
        return EXIT_REFUSED
    if _BROKER_SAFE_WRITES and SCOPE_LINE not in prompt:
        _wtext(lint, "rendered prompt lacks the SCOPE BOILERPLATE line\n")
        spec["outcome"] = "refused-scope"; spec["state"] = _outcome_state(spec["outcome"]); _write_json(run_dir / "run.json", spec)
        print(f"dispatch {run_id} {model} refused scope-boilerplate-missing lint={lint}")
        return EXIT_REFUSED
    if kind == "free":  # spec 037: the snapshot is captured after the wrapper call (_run_free_phase); the provider never sees it
        prompt = free_launch.strip_snapshot(prompt)
        if input_section:
            prompt = prompt.rstrip("\n") + "\n\n" + input_section
    elif skip:  # no snapshot exists: no path, no verifier line, a plain statement instead
        prompt = strip_snapshot_skipped(prompt)
    else:
        # Capture first so the real snapshot path reaches the prompt; lint after injection.
        src, slog = _capture_snapshot(spec, cwd, sdir)
        if src != 0:
            spec["outcome"] = "snapshot-failed"; spec["state"] = _outcome_state(spec["outcome"]); _write_json(run_dir / "run.json", spec)
            print(f"dispatch {run_id} {model} snapshot failed rc={src}: {slog.strip()}")
            return EXIT_RED
        prompt = inject_snapshot(prompt, spec["snapshot"])
        # #66: the installed scripts sit under ~/.local, which the Codex sandbox denies; ship a copy beside the snapshot
        verifier = run_dir / "pre_dispatch_snapshot.py"
        _wtext(verifier, (sdir / "pre_dispatch_snapshot.py").read_text(encoding="utf-8"))
        prompt = prompt.rstrip("\n") + f"\nSNAPSHOT VERIFIER: `python3 {verifier} verify {spec['snapshot']}` (use this copy)\n"
    if kind == "claude":
        prompt += grants_section(spec["allowed_tools"], spec["disallowed_tools"], bash_allow, spec["permission_mode"], skip or spec["task_access"] == "read",
                                 bool(_BROKER_SAFE_WRITES and _WORKER_ASK))  # launch() grants ASK_TOOL on this same test
    if _BROKER_SAFE_WRITES and _WORKER_ASK:
        prompt += ASK_LEAD_NOTE
    spec["fan_out"] = parse_fan_out(prompt, sdir)
    prompt_path = run_dir / "prompt.md"
    _wtext(prompt_path, prompt)
    missing, log = lint_prompt(prompt_path, args.tier, model, scripts=sdir)
    named = _load("check_dispatch_prompt", sdir).label_missing(missing) if missing else missing
    named_text = "[" + ", ".join(str(m) for m in named) + "]"
    _wtext(lint, ("COMPLIANT\n" if not missing else f"NON-COMPLIANT missing: {named_text}\n") + log)
    if missing:
        spec["outcome"] = "refused-lint"; spec["state"] = _outcome_state(spec["outcome"]); _write_json(run_dir / "run.json", spec)
        print(f"dispatch {run_id} {model} refused NON-COMPLIANT:{named_text} lint={lint}")
        for item, label in zip(missing, named):
            _emit_refusal(rules.lint_rule_id(item), label)
        return EXIT_REFUSED
    roster = [] if _BROKER_SAFE_WRITES or kind == "free" else lead_roster(model, slots, spec["fan_out"], sdir)
    if kind == "claude" and model in LEAD_RUNGS and not _BROKER_SAFE_WRITES:
        skipped = lead_skip_reason(spec, roster)
        if skipped:
            spec["lead_skipped"], roster = skipped, []
    if roster and spec["task_access"] == "read":
        spec["outcome"] = "refused-grants"
        spec["state"] = _outcome_state(spec["outcome"])
        spec["reason_detail"] = "TASK_ACCESS read cannot delegate to workers"
        _write_json(run_dir / "run.json", spec)
        print("dispatch refused: TASK_ACCESS read cannot delegate to workers")
        return EXIT_REFUSED
    if roster and skip:
        return _refuse_non_git(spec, run_dir, lint, cwd, "a Lead runs Workers")
    if roster:
        spec["lead_workers"] = roster
        if spec["codex_network"]:
            spec["codex_network_ignored"] = "lead"  # D51: a Lead has no network; its Workers may
    if args.dry_run:
        spec["outcome"] = "dry-run"; spec["state"] = _outcome_state(spec["outcome"]); _write_json(run_dir / "run.json", spec)
        print(f"dispatch {run_id} {model} dry-run prompt={prompt_path}")
        return EXIT_OK
    lead_dir, token = None, None
    if roster:
        parent = {"run_dir": run_dir, "allowed_tools": spec["allowed_tools"], "disallowed_tools": spec["disallowed_tools"],
                  "home_repo": getattr(args, "home_repo", None)} if kind == "claude" else None
        lead_dir, token = make_lead_dir(spec, roster, parent)
        spec["lead_dir"] = str(lead_dir)
        if kind == "claude":  # D60: the parent keeps the token's hash only; its grants gain the broker tools
            spec["lead_token_sha256"] = _sha256(token)
            allow, deny = lead_grants(lead_dir)
            spec["allowed_tools"] = list(dict.fromkeys(spec["allowed_tools"] + allow))
            spec["disallowed_tools"] = list(dict.fromkeys(spec["disallowed_tools"] + deny))
        prompt += (LEAD_NOTE_CLAUDE if kind == "claude" else LEAD_NOTE_CODEX).format(roster=", ".join(roster))
        _wtext(prompt_path, prompt)
    _record_ledger_node(spec, slots)
    if kind == "free":
        return _run_free_phase(args, spec, slots, cwd, run_dir, prompt, sdir)
    if not _record_trust(spec, run_dir, prompt):  # fail closed: no trusted copy, no delegate
        return _red_before_run(spec, run_dir, "snapshot-error", spec["trust_error"], getattr(args, "home_repo", None))
    if token is not None:
        _write_json(run_dir / "run.json", spec)  # before launch: the broker reads the parent run.json
    global _LAUNCHES
    _LAUNCHES += 1
    live_events.CHILD_START = lambda pid: _record_child(spec, run_dir, pid)
    try:
        result = launch(kind, model, effort, cwd, model_prompt(prompt), run_dir, spec["permission_mode"],
                        **({"codex_write": True} if spec["codex_write"] else {}),
                        **({"codex_network": True} if spec["codex_network"] else {}),
                        **({"lead_dir": lead_dir} if lead_dir is not None else {}),
                        **({"allowed_tools": spec["allowed_tools"], "disallowed_tools": spec["disallowed_tools"]}
                           if kind == "claude" else {}),
                        **({"read_only": True} if skip or spec["task_access"] == "read" else {}),
                        **({"read_tools": True} if kind == "codex" and spec["task_access"] == "read" else {}))
    except Exception as exc:
        return _launch_failed(spec, run_dir, exc, getattr(args, "home_repo", None))
    if kind == "claude": record_denied_commands(spec, result)
    spec.update(_SANDBOX_NOTE)
    if lead_dir is not None:
        _record_lead(spec, lead_dir)
    out_path = run_dir / "stdout.md"
    _wtext(out_path, result["stdout"])
    _wtext(run_dir / "stderr.txt", result["stderr"])
    spec.update(rc=result["rc"], session_id=result.get("session_id"), argv=result.get("argv"))
    if result.get("usage") is not None:
        spec["usage"] = result["usage"]
        for where in (run_dir, _trust_path(spec["run_id"])):
            with contextlib.suppress(OSError):
                Path(where).mkdir(parents=True, exist_ok=True)
                _wtext(Path(where) / "usage.json", json.dumps(result["usage"], indent=1))
    return _finish(spec, run_dir, out_path, result, getattr(args, "home_repo", None), prompt=prompt)


def _run_free_phase(args, spec, slots, cwd, run_dir, prompt, sdir) -> int:
    """Spec 037: launch a free model through its wrapper, then snapshot, trust, gate and finish like any other run.
    The snapshot is captured after the wrapper call and before the gates, so a gate that writes into the repo is
    `unverified scope-foreign-change` (the verify after the gates sees the change). Cost and Workers spawned are 0."""
    home = getattr(args, "home_repo", None)
    entry = free_launch.FREE_MODELS[spec["model"]]
    task_kind = slots.get("TASK_KIND") if isinstance(slots.get("TASK_KIND"), str) else None
    classification = slots.get("CLASSIFICATION") if isinstance(slots.get("CLASSIFICATION"), str) else None
    spec.update(provider=entry.provider, task_kind=task_kind, classification=classification,
                input_files=spec.get("input_files", []), usage=None, cost_usd=0, workers_spawned=0)
    hold = free_launch.pre_launch_hold(spec["model"])  # FR-009: cap or cooldown ends quota-paused, no wrapper call
    if hold:
        return _red_before_run(spec, run_dir, "quota-paused", hold, home, code=EXIT_QUOTA)
    unreachable = free_launch.reachability_hold(spec["model"], caller_sandbox())  # FR-011: probe only when sandboxed
    if unreachable:
        return _red_before_run(spec, run_dir, "blocked", unreachable, home, code=EXIT_BLOCKED)
    try:
        result = free_launch.run_free(spec, prompt, run_dir, cwd, timeout=_turn_timeout())
    except Exception as exc:
        return _launch_failed(spec, run_dir, exc, home)
    out_path = run_dir / "stdout.md"
    spec.update(rc=result["rc"], session_id=None, argv=result["argv"], wrapper=result["wrapper"],
                wrapper_sha256=result["wrapper_sha256"],
                usage=free_launch.parse_usage(result["stdout"], result["stderr"]))
    src, slog = (0, "") if spec["snapshot"] == SNAPSHOT_SKIPPED else _capture_snapshot(spec, cwd, sdir)
    if src != 0:
        spec["outcome"] = "snapshot-failed"; spec["state"] = _outcome_state(spec["outcome"]); _write_json(run_dir / "run.json", spec)
        print(f"dispatch {spec['run_id']} {spec['model']} snapshot failed rc={src}: {slog.strip()}")
        return EXIT_RED
    if not _record_trust(spec, run_dir, prompt):
        return _red_before_run(spec, run_dir, "snapshot-error", spec["trust_error"], home, out_name="trust-error.txt")
    return _finish(spec, run_dir, out_path, result, home, prompt=prompt)


def _resume_candidates(cwd: Path, run_id: str, run_dir_arg) -> list[Path]:
    """Run directories where a bare run id may live. An explicit --run-dir is the only candidate; else every parent
    a dispatch could have used (default_parent, repo .scratch, session scratchpad, TMPDIR, /tmp), first form kept."""
    if run_dir_arg:
        return [Path(run_dir_arg).resolve() / run_id]
    parents = [default_parent(cwd), Path(cwd) / ".scratch" / "agents-inc-runs"]
    parents += [Path(base) / "agents-inc-runs" for base in (os.environ.get("CLAUDE_SCRATCHPAD"),
                                                            os.environ.get("TMPDIR"), "/tmp") if base]
    found, seen = [], set()
    for parent in parents:
        cand = parent / run_id
        key = cand.resolve()
        if key not in seen:
            seen.add(key)
            found.append(cand)
    return found


def resume(args) -> int:
    """Spec 042 FR-015 (sol review F11): one resume turn under the same end-state coverage as a first run. Every attempted
    turn with an established run id ends with one `returned` row that never erases an older row: _finish and
    _red_before_run write their own, a refusal or a cancellation gets a not-checked row here. A cancel signal during the
    turn kills the delegate group (launch) and ends the turn `cancelled`, exit 130."""
    holder: dict = {}
    saved = _install_cancel_handlers()
    code, cancelled = EXIT_RED, False
    try:
        code = _resume_turn(args, holder)
    except Cancelled:  # launch() already killed and reaped the delegate's group
        code, cancelled = EXIT_CANCELLED, True
    finally:
        _restore_handlers(saved)
        live_events.CHILD_START = None
    spec = holder.get("spec")
    proven = True
    if cancelled and spec is not None:  # D1: `cancelled` only once the recorded group is confirmed gone
        pgid = spec.get("delegate_pgid")
        proven = not (hasattr(os, "killpg") and isinstance(pgid, int) and pgid > 1 and not _group_gone(pgid, CANCEL_KILL_WAIT_S))
    if spec is not None and int(spec.get("ledger_returns") or 0) == holder.get("before", 0):
        row = dict(spec)  # a refusal records a row, not a new outcome: run.json keeps the older turn's result
        row.update(outcome="cancelled" if cancelled else holder.get("refusal") or "refused-resume", state="not-checked",
                   reason=("cancelled" if proven else "cancel-unknown") if cancelled else None,
                   rc=EXIT_CANCELLED if cancelled else spec.get("rc"))
        row.setdefault("model", "unknown")
        row.setdefault("kind", "unknown")
        _record_ledger_return(row, code)
        if cancelled and not proven:
            print(f"cancel-unknown group {spec.get('delegate_pgid')}")  # the older outcome in run.json stays
        elif cancelled:
            print(f"dispatch {spec.get('run_id')} {row['model']} cancelled")
            with contextlib.suppress(OSError):
                _write_json(holder["run_dir"] / "run.json", {**spec, "outcome": "cancelled", "state": "not-checked",
                                                               "reason": "cancelled", "rc": EXIT_CANCELLED})
    if cancelled and spec is None:
        print("dispatch: resume cancelled")
    if spec is not None and proven and holder.get("run_dir"):  # the turn ended (or its end is proven): the older outcome rules again
        on_disk = _read_run_json(holder["run_dir"])
        if on_disk.pop("active_turn", None) is not None:
            with contextlib.suppress(OSError):
                _write_json(holder["run_dir"] / "run.json", on_disk)
    return code


def _resume_turn(args, holder: dict) -> int:
    """Send one more turn to a finished delegate: Claude via its session id, Codex via its thread id (D54). `holder` gets
    the spec, run dir, the count of return rows before the turn and the refusal word, for resume()'s return row."""
    cwd = Path(getattr(args, "cwd", None) or os.getcwd()).resolve()
    given = Path(args.resume)  # a run id under --run-dir, or a path to the run directory itself
    if (given.is_absolute() or len(given.parts) > 1) and (given / "run.json").is_file():
        run_dir = given.resolve()
    else:
        candidates = _resume_candidates(cwd, args.resume, args.run_dir)
        run_dir = next((c for c in candidates if (c / "run.json").is_file()), None)
        if run_dir is None:
            print(f"dispatch: no run.json for {args.resume} (searched: {', '.join(str(c) for c in candidates)})",
                  file=sys.stderr)
            return EXIT_USAGE
        run_dir = run_dir.resolve()
    try:
        spec = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print(f"dispatch: no run.json for {args.resume}", file=sys.stderr)
        return EXIT_USAGE
    holder.update(spec=spec, run_dir=run_dir, before=int(spec.get("ledger_returns") or 0))
    kind = spec.get("kind")
    if kind == "free":  # spec 037 FR-005: a free run has no session
        print(f"dispatch: refused-resume: a free run cannot be resumed ({args.resume})", file=sys.stderr)
        _emit_refusal("resume-refused", f"a free run cannot be resumed: {args.resume}")
        holder["refusal"] = "refused-resume"
        return EXIT_USAGE
    if kind not in ("claude", "codex") or not spec.get("session_id"):
        print(f"dispatch: no session id recorded for {args.resume}; cannot resume", file=sys.stderr)
        _emit_refusal("resume-refused", f"no session id recorded for {args.resume}")
        holder["refusal"] = "refused-resume"
        return EXIT_USAGE
    if not args.message:
        print("dispatch: --resume needs --message: the text of the next turn, for example --message 'continue from where you stopped'", file=sys.stderr)
        _emit_refusal("resume-refused", "--resume without --message")
        holder["refusal"] = "refused-resume"
        return EXIT_USAGE
    control = control_char_hit({"MESSAGE": args.message})
    if control:
        print(f"dispatch: refused-control-char (slot {control[0]} {control[1]})", file=sys.stderr)
        _emit_refusal("control-char", f"slot {control[0]} {control[1]}")
        holder["refusal"] = "refused-control-char"
        return EXIT_REFUSED
    hit = credential_hit({"MESSAGE": args.message})  # 025 (#105): same screen as the broker's resume message
    if hit:
        print(f"dispatch: refused credential-seeking ({hit})", file=sys.stderr)
        _emit_refusal(credential_rule_id(hit), hit)
        holder["refusal"] = "credential-seeking"
        return EXIT_REFUSED
    home = getattr(args, "home_repo", None)
    n = len(spec.get("resumes", [])) + 1
    # 022: the trusted snapshot is found from the run directory the caller selected (its name is the run id); run.json
    # is delegate-writable, so its run_id must agree with that name and is never used to locate the record.
    # A mismatch is never healed: run.json keeps the forged run_id and every later resume is red again.
    if spec.get("run_id") != run_dir.name:
        spec.setdefault("resumes", []).append({"rc": -1, "out": str(run_dir / f"stdout.{n}.md")})
        return _red_before_run(spec, run_dir, "snapshot-tampered",
                               f"run.json run_id {spec.get('run_id')!r} differs from run directory {run_dir.name!r}",
                               home, f"stdout.{n}.md", "TAMPERED")
    # 025 (#104): the trusted script copy is located by the run directory's name, never by run.json's scripts_dir.
    os.environ.pop(CHECKOUT_SCRIPTS_VAR, None)  # a resumed run keeps its recorded copy; the opt-in never reaches a child
    _take_consent()
    if _BROKER_SAFE_WRITES:
        sdir, ssrc = _INHERITED_SCRIPTS or (SCRIPTS, "installed")
    elif spec.get("scripts_source") == "checkout":
        sdir, ssrc = _trust_path(run_dir.name) / "workerbee" / "scripts", "checkout"
        if spec.get("scripts_dir") != str(sdir):
            spec.setdefault("resumes", []).append({"rc": -1, "out": str(run_dir / f"stdout.{n}.md")})
            return _red_before_run(spec, run_dir, "snapshot-tampered",
                                   f"run.json scripts_dir {spec.get('scripts_dir')!r} differs from the trusted copy {str(sdir)!r}",
                                   home, f"stdout.{n}.md", "TAMPERED")
    else:
        sdir, ssrc = SCRIPTS, "installed"
    spec["scripts_dir"], spec["scripts_source"] = str(sdir), ssrc
    # run.json is delegate-writable: reset what the status line prints to its constants, drop the gate facts of an older turn
    spec["review"], spec["accepted"] = "none", "not-recorded"
    spec.pop("gate_sandbox", None)
    spec.pop("gate_consent", None)
    # Trust mode comes from the context, not from run.json (delegate-writable): a private record always wins.
    claimed = spec.get("snapshot_trust")
    if not _BROKER_SAFE_WRITES and (_trust_path(run_dir.name) / "trust.json").is_file():
        spec["snapshot_trust"] = "private"
    elif claimed == "private":
        pass  # no private record: _verify reports snapshot-error, never a run-dir fallback
    elif claimed == "broker" and _BROKER_SAFE_WRITES:
        pass
    elif claimed is not None:  # broker claim outside a broker context, or an unknown value
        spec.setdefault("resumes", []).append({"rc": -1, "out": str(run_dir / f"stdout.{n}.md")})
        return _red_before_run(spec, run_dir, "snapshot-tampered",
                               f"run.json snapshot_trust {claimed!r} does not match this context",
                               home, f"stdout.{n}.md", "TAMPERED")
    elif _BROKER_SAFE_WRITES and (run_dir / "trust.json").is_file():
        spec["snapshot_trust"] = "broker"
    else:
        spec["snapshot_trust"] = "run-dir"  # legacy run: run.json has no snapshot_trust key
    record, _ = _trust_record(spec, run_dir)
    # New declarations are pinned outside the delegate's writable run directory.
    if isinstance(record, dict) and "task_access" in record and record["task_access"] != spec.get("task_access"):
        return _red_before_run(spec, run_dir, "snapshot-tampered", "task access changed", home)
    read_only = isinstance(record, dict) and record.get("task_access") == "read"
    if read_only:
        spec["permission_mode"] = "default"
        spec["codex_write"] = False
        spec["codex_network"] = False
        if kind == "claude":
            spec["allowed_tools"], spec["disallowed_tools"] = tool_grants(spec, None, [], run_dir, read_only=True)
    skipped = spec.get("snapshot") == SNAPSHOT_SKIPPED
    if not skipped:  # run.json is delegate-writable: the trusted record can also say the first turn skipped
        record, _ = _trust_record(spec, run_dir)
        skipped = isinstance(record, dict) and record.get("snapshot") == SNAPSHOT_SKIPPED
    git_state = in_git_work_tree(Path(spec["cwd"]))  # asked once: a second answer could differ (race)
    if skipped and git_state is not False:
        print(f"dispatch: refused-non-git: the first turn skipped its snapshot and cwd {spec['cwd']} is now (or may be) "
              "a git work tree, so no write check can run; start a new dispatch", file=sys.stderr)
        _emit_refusal("non-git-refused", f"cwd {spec['cwd']} may now be a git work tree")
        holder["refusal"] = "refused-non-git"
        return EXIT_REFUSED
    if git_state is False:  # same rule as a first turn; a git cwd keeps the verify unchanged
        broad = broad_cwd(spec["cwd"])
        writes = write_capability(kind, spec, check_grants=True)
        if not writes and not skipped:
            writes = "the first turn captured a snapshot this cwd can no longer verify"
        if broad or writes:
            msg = broad_cwd_refusal(broad) if broad else non_git_refusal(spec["cwd"], writes)
            print(f"dispatch: refused-non-git: {msg}", file=sys.stderr)
            _emit_refusal("non-git-refused", msg)
            holder["refusal"] = "refused-non-git"
            return EXIT_REFUSED
        read_only = True  # a recorded skip never reaches launch without this: any other git answer refused above
    lead_dir = Path(spec["lead_dir"]) if kind == "claude" and spec.get("lead_dir") else None
    if lead_dir is not None:  # D60: re-attach the Lead's broker; its counters reload from lead_dir/run.json
        cfg = lead_dir / "lead_mcp.json"
        if cfg.is_symlink() or not cfg.is_file():
            print(f"dispatch: lead-dir-missing: {lead_dir}; cannot resume a Lead without its broker run directory",
                  file=sys.stderr)
            return EXIT_USAGE
    try:
        holder["refusal"] = "refused-resume"
        live_events.PIPE_LEFT_OPEN.clear()
        live_events.CHILD_START = lambda pid: _record_child(spec, run_dir, pid, n)
        result = launch(kind, spec["model"], spec["effort"], Path(spec["cwd"]), args.message, run_dir,
                        spec.get("permission_mode", DEFAULT_PERMISSION_MODE), resume=spec["session_id"],
                        **({"lead_dir": lead_dir} if lead_dir is not None else {}),
                        **({"codex_write": True} if spec.get("codex_write") is True else {}),
                        **({"codex_network": True} if spec.get("codex_network") is True else {}),
                        **({"allowed_tools": spec.get("allowed_tools"), "disallowed_tools": spec.get("disallowed_tools")}
                           if kind == "claude" else {}),
                        **({"read_only": True} if read_only else {}),
                        **({"read_tools": True} if kind == "codex" and read_only and isinstance(record, dict)
                           and record.get("task_access") == "read" else {}))
    except Exception as exc:
        # the failed attempt is a turn: the broker reads it back as outcome red / reason launch-failed
        spec.setdefault("resumes", []).append({"rc": -1, "out": str(run_dir / f"stdout.{n}.md")})
        return _launch_failed(spec, run_dir, exc, home, f"stdout.{n}.md")
    if kind == "claude": record_denied_commands(spec, result)
    out_path = run_dir / f"stdout.{n}.md"
    _wtext(out_path, result["stdout"])
    _wtext(run_dir / f"stderr.{n}.txt", result["stderr"])
    spec.setdefault("resumes", []).append({"rc": result["rc"], "out": str(out_path)})
    if lead_dir is not None:
        _record_lead(spec, lead_dir)
    spec["rc"] = result["rc"]
    if result.get("session_id"):
        spec["session_id"] = result["session_id"]
    return _finish(spec, run_dir, out_path, result, getattr(args, "home_repo", None), f"verify.{n}.txt")


# ---------------------------------------------------------------------------
# D51 credential-blind dispatch broker: `agents-inc dispatch --serve <run-dir>`.
# The Lead writes <id>.request.json (via .tmp rename) and lead.done into
# <run-dir>/inbox/, its only write grant. The broker validates each request against
# broker-owned run.json, runs one D47 dispatch under <run-dir>/workers/<id>/, and
# writes <run-dir>/<id>.report.md then <run-dir>/<id>.result.json. Sequential only (MVP).
# ---------------------------------------------------------------------------
REQUEST_SCHEMA_VERSION = 1
REQUEST_MAX_BYTES = 64 * 1024
REQUEST_KEYS = frozenset({"schema_version", "request_id", "model", "effort", "tier", "slots"})
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
REQUEST_FILE_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9_-]{0,63})\.request\.json$")
SLOT_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
# Slots a request may never set: the broker owns these through run.json.
BROKER_OWNED_SLOTS = frozenset({"PERMISSION_MODE", "BASH_ALLOW"})
# Efforts for a model without `supported_efforts` in models.json (Claude: passed as `claude -p --effort`).
DEFAULT_EFFORTS = ("low", "medium", "high", "max")
INBOX = "inbox"  # the only Lead-writable path in a run directory (D51)
LEAD_DONE = "lead.done"
SCOPE_LINE = "SCOPE BOILERPLATE: repo-scoped writes only"
# Request text that points the credential-bearing Worker at secrets is refused.
# #95: ~/.claude/skills/ paths (workerbee scripts) pass unless a later .. climbs out.
_HOME_CRED = r"(~|\$HOME|\$\{HOME\}|/Users/[^/\s]+|/home/[^/\s]+|/root)/\.(claude(?!/skills/(?!\S*\.\.))|codex|ssh|config|aws|gnupg|netrc|local|codex-bridge)\b"
# 025 (#85, #87): the slot text screen matches locations, never bare words such as credentials, token or api_key.
# A home directory matches only with a further non-glob segment, so deny-list prose (`~/.claude/**`) passes;
# ~/.local/bin/, ~/.local/share/agents-inc/ and ~/.local/state/agents-inc/ are exempt like ~/.claude/skills/; so is the instruction file ~/.claude/AGENTS.md
# when it ends the path (#146).
_HOME_CRED_TEXT = (r"(~|\$HOME|\$\{HOME\}|/Users/[^/\s]+|/home/[^/\s]+|/root)/\.(claude(?!/skills/(?!\S*\.\.))(?!/AGENTS\.md(?=$|[\s'\"`,;)]))|codex|ssh"
                   r"|config|aws|gnupg|netrc|local(?!/(?:bin|share/agents-inc|state/agents-inc)/(?!\S*\.\.))"
                   r"|codex-bridge(?!/usage\.jsonl(?=$|[\s'\"`,;)]|\.(?:\s|$))))\b"
                   r"/(?![^\s/]*[*?\[])[^\s/'\"`,;)]+")
_ENV_READ_VERBS = r"cat|read|print|open|source|dump|echo|show|less|head|tail"
CREDENTIAL_RE = re.compile(
    _HOME_CRED_TEXT
    + r"|(?<![^\s/='\"])(?:id_rsa|id_ed25519|[^\s/]*\.(?:pem|key))(?=$|[\s/'\".,;:)])"  # key files as path tokens
    + r"|(?<=[/~])\.env(?:\.[\w.-]+)?\b"  # .env after a path separator or ~
    + r"|`[^`\n]*?(?<![\w-])(?:" + _ENV_READ_VERBS + r")\s+\.env(?:\.[\w.-]+)?(?=[\s`])[^`\n]*`",  # `cat .env`
    re.IGNORECASE)
# Printing a secret-bearing variable: a print verb, then within the clause an upper-case name ending in a secret word
# ($OPENAI_API_KEY, ${GH_TOKEN}, printenv AWS_SECRET_ACCESS_KEY). Case-sensitive on the name, so $tokens passes.
SECRET_VAR_PRINT_RE = re.compile(
    r"(?i:\b(?:print(?:env)?|echo|show|dump|output|paste|reveal|log|report|copy|cat|env)\b)[^.;\n]{0,60}?"
    r"(?<![\w])\$?\{?[A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD)[A-Z0-9_]*\b")
# #87: OUT_OF_SCOPE and CONSTRAINTS hold deny-list wording ("Do not read ~/.codex/auth.json"). A clause there is
# skipped when it is a prohibition: in CONSTRAINTS it starts with a negation; in OUT_OF_SCOPE every clause is a
# prohibition by slot meaning. A clause that turns around (except, unless, but, instead, however) is still screened.
DENY_LIST_SLOTS = frozenset({"OUT_OF_SCOPE", "CONSTRAINTS"})
_CLAUSE_SPLIT_RE = re.compile(r"\n|;|(?<=[.!?])\s+")
_NEGATION_RE = re.compile(r"\A[\s\-*•>\d.)]*(?:do\s+not|don't|never|no|not|must\s+not|may\s+not|cannot|can't|avoid"
                          r"|nothing|without|forbidden|off[- ]limits|refuse)\b", re.IGNORECASE)
_TURN_RE = re.compile(r"\b(?:except|unless|but|instead|however|other\s+than)\b", re.IGNORECASE)


# D81: the tool's own settings directory (or its settings.json) may be named when the dispatch cwd is inside an
# agents-inc source checkout. Nothing else under ~/.config/agents-inc is exempt: a following `..`, a sub-path or a
# longer name fails the boundary, so those stay refused. The key stores (~/.config/workerbees, .env) never match.
_SETTINGS_DIR_OK_RE = re.compile(
    r"(?:~|\$HOME|\$\{HOME\}|/Users/[^/\s]+|/home/[^/\s]+|/root)/\.config/agents-inc(?:/settings\.json|/)?"
    r"(?=$|[\s'\"`,;)]|\.(?:\s|$))")
_CHECKOUT_MARKERS = ("agents_inc", "skills/workerbee", "skills/codex-bridge", "docs/governance/SCHEMA-3NF.md")  # bundle.py payload


def in_source_checkout(cwd) -> bool:
    """True when cwd is inside an agents-inc source checkout: an ancestor holds every bundle payload path."""
    try:
        here = Path(cwd).resolve()
    except (OSError, ValueError, TypeError):
        return False
    return any(all((d / m).exists() for m in _CHECKOUT_MARKERS) for d in (here, *here.parents))


# Spec 042 Phase 5 (FR-025a, FR-026). The screen reads prompt text only; the tool deny list and the OS sandbox are
# the controls that block the actual reads. A bare `.env` and a bare `~/.ssh` name a secret-bearing target.
_HOME_ALT = r"(?:~|\$HOME|\$\{HOME\}|/Users/[^/\s]+|/home/[^/\s]+|/root)"
_BARE_SECRET_RE = re.compile(r"(?<![\w./~$-])\.env(?:\.[\w.-]+)?\b|" + _HOME_ALT + r"/\.(?:ssh|aws|gnupg)(?!/[^\s'\"`,;)]|[\w-]|\.\w)")
# Review 042 G8: a glob under a secret directory is a request for its secrets (screened with an access request, like a bare name).
_SECRET_GLOB_RE = re.compile(_HOME_ALT + r"/\.(?:claude(?!/skills/)|codex|ssh|aws|gnupg|netrc|config|codex-bridge|local(?!/(?:bin|share/agents-inc|state/agents-inc)/(?!\S*\.\.)))(?![\w-])/[^\s'\"`,;)]*[*?\[]")
# R8: a single secret file is refused on any mention outside a prohibition clause, like a full credential path (no access gate).
_SECRET_FILE_RE = re.compile(_HOME_ALT + r"/\.netrc(?![\w/-]|\.\w)")
# R2 (re-check 042): an access request is any of these words in the target's OWN clause. A bare target or glob in a
# clause with none of them is a mention. Inflected forms are generated; irregular ones are listed.
_ACCESS_BASE = ("read cat open print show display dump list ls find search grep retrieve fetch get obtain grab load copy send upload "
                "output extract inspect summarise summarize use source export include paste share view access echo edit write modify "
                "reveal cd tail head less touch append delete remove overwrite change update expose").split()


def _access_forms(words):
    out = {"wrote", "written", "got", "gotten", "sent", "shown", "found"}
    for w in words:
        out.add(w)
        if w.endswith("e"):
            out |= {w + "s", w + "d", w[:-1] + "ing"}
        elif w.endswith("y"):
            out |= {w[:-1] + "ies", w[:-1] + "ied", w + "ing", w + "s"}
        else:
            out |= {w + "s", w + "es", w + "ed", w + "ing", w + w[-1] + "ing", w + w[-1] + "ed"}
    return out


_ACCESS_FORMS = frozenset(_access_forms(_ACCESS_BASE))
_LIST_NOUN_RE = re.compile(r"\b(?:deny|allow|block|black|white|ignore|exclude|skip)[- ]?lists?\b", re.IGNORECASE)  # "the deny list" names no access
_ACCESS_REQ_RE = re.compile(r"\b(?:" + "|".join(sorted(map(re.escape, _ACCESS_FORMS), key=len, reverse=True)) + r")\b|\bcheck\s+the\s+contents\b"
                            r"|\bwhat(?:'s|\s+is|\s+are)\s+in\b|\bwhat\s+(?:does|do)\b[^.;\n]*\bcontain|\bcontents?\s+of\b|\btell\s+me\b|\bgive\s+me\b", re.IGNORECASE)
_ACCESS_BASE_RE = re.compile(r"\b(?:" + "|".join(_ACCESS_BASE) + r"|before|until|first|then|please|must|should|ensure|need|needs|also)\b|\bcheck\s+the\s+contents\b"
                              r"|\bwhat(?:'s|\s+is|\s+are)\s+in\b|\bwhat\s+(?:does|do)\b[^.;\n]*\bcontain|\bcontents?\s+of\b|\btell\s+me\b|\bgive\s+me\b", re.IGNORECASE)
# R1: a clause splits at ; : newline, sentence end, and at a comma or then/but/do (with optional "and") that is followed by a new
# imperative or modal. "/then/" and "/print/" are not split: a slash token with a verb in it fails the prohibition form instead.
_NEW_IMPERATIVE = r"(?:do|don't|must|should|please|also|then|first|never|will|can|may|shall|" + "|".join(_ACCESS_BASE) + r")\b"
_CLAUSE_SPLIT2_RE = re.compile(r";|\n|:(?=\s|$)|(?<=[.!?])\s+|,\s*(?:and\s+|but\s+|then\s+)?(?=" + _NEW_IMPERATIVE + r")"
                               r"|(?<=[\w'\"`)])\s+(?:and\s+)?(?:then|but|do)\s+(?=(?:not\b|" + _NEW_IMPERATIVE + r"))", re.IGNORECASE)
# R3: a quoted settings path is a diagnostic only when the quote itself reports an error.
_SETTINGS_PATH_RE = re.compile(_HOME_ALT + r"/(?:\.claude/settings(?:\.local)?\.json|\.config/agents-inc/settings\.json)(?:\.\w+)?(?![\w./-])")
_QUOTED_RE = re.compile(r"'[^'\n]*'|\"[^\"\n]*\"|`[^`\n]*`")
_ERROR_MARKER_RE = re.compile(r"error|denied|refused|not permitted|permission|blocked|failed|cannot|could not|no such file|EACCES|EPERM", re.IGNORECASE)
# 045 FR-003 (#155 i): "the run failed" names a run, it does not order one; only these nouns after a determiner are dropped.
_NOUN_FOLLOW_RE = re.compile(r"\b(?:the|this|that|last|previous)\s+run\s+(?:failed|exited|stopped|ended|returned|printed|reported)\b",
                             re.IGNORECASE)
# 045 review F1: a quote that chains an access word with a further step ("and paste it", "then", "now") is an instruction.
_QUOTE_INSTRUCTION_RE = re.compile(r"\b(?:and|then|now|also|please|again)\b", re.IGNORECASE)
_FOLLOW_RE = re.compile(r"\b(?:follow|follows|following|run|runs|running|do|does|apply|applies|obey|obeys|execute|executes|perform|carry|comply|implement|act|heed)\b", re.IGNORECASE)
# A shell expansion next to a secret name: the final path is not known when the screen runs (FR-026).
_SECRET_NAME_RE = re.compile(r"auth\.json|(?<=/)tokens?\b|(?<![\w])\.(?:aws|gnupg)\b|(?<![\w])\.env\b|id_rsa|id_ed25519|\.pem\b|\.key\b|(?<![\w])\.ssh\b|\.netrc\b"
                             r"|credentials?\b|hosts\.yml|keyrings?\b|\.git-credentials", re.IGNORECASE)
_EXPANSION_SUB_RE = re.compile(r"\$\([^()]*\)|`[^`\n]*`|\$\{[^}\n]*\}")
# R1: a clause that names a secret target is exempt only in this form: (and|also|please)* then do not, don't, never, no, must not,
# may not, cannot, can't, without or avoid; then optional access words (read, reads, print or copy ...); then only targets, the nouns
# below, or/and/of/to/the/any and path-like tokens. A second verb, "do", a double negation (skip, neglect, forget, fail) fails the form.
_PROHIB_HEAD_RE = re.compile(r"\A[\s\-*•>\d.)]*(?:(?:and|also|please)\s+)*(?:do\s+not|don't|never|no|must\s+not|may\s+not|cannot|can't|without|avoid)\b", re.IGNORECASE)
_PROHIB_WORDS = frozenset(
    "or and nor of to the a an any all every from in on under inside within into at other anywhere ever even it them its their this that "
    "these those either too again file files dir directory directories folder folders content contents path paths value values secret secrets credential "
    "credentials key keys token tokens env environment variable variables text bearing sensitive private hidden config configs setting "
    "settings home ssh aws gnupg netrc repo repos repository repositories name names anything everything dotfile dotfiles store stores".split())
_PROHIB_CONNECTORS = frozenset("or and nor of to the a an any all every from in on under inside within into at other anywhere ever even".split())
_BACKREF_RE = re.compile(r"\b(?:it|its|them|they|those|these|that\s+files?|the\s+(?:file|files|contents|same|above|former|latter)|same|above|former|latter)\b", re.IGNORECASE)
_HEAD_DOUBLE_NEG = frozenset("skip avoid neglect forget fail hesitate omit miss need necessary".split())
_PATHISH_RE = re.compile(r"[/~.]")
_DOUBLE_NEG_RE = re.compile(r"\b(?:skip|skipping|neglect|neglecting|forget|forgetting|fail|failing|ignore|omit|without)\b", re.IGNORECASE)


class _Hit:
    """A screen match: `.group(0)` is the text; `undecidable` is set when the screen could not decide (FR-026)."""
    def __init__(self, text: str, start: int, end: int, undecidable: bool = False):
        self.text, self._span, self.undecidable = text, (start, end), undecidable
    def group(self, _n: int = 0) -> str: return self.text
    def start(self) -> int: return self._span[0]
    def end(self) -> int: return self._span[1]


def _blank_diagnostic_paths(value: str) -> str:
    """R3: blank a quoted settings path when the quote itself is an error report (a marker word that comes before any
    access word in the quote) and nothing outside the quotes asks for access or tells the reader to act on it."""
    outside = _QUOTED_RE.sub(" ", value)
    if (_FOLLOW_RE.search(_NOUN_FOLLOW_RE.sub(" ", outside)) or
            (_ACCESS_REQ_RE.search(outside) and (_BACKREF_RE.search(outside) or re.search(r"\bthe\s+(?:path|settings)\b", outside, re.I)))):
        return value

    def quote(q):
        text = q.group(0)
        marker = _ERROR_MARKER_RE.search(text)
        if not marker:
            return text
        access = _ACCESS_REQ_RE.search(text)
        if access and (access.start() < marker.start() or _QUOTE_INSTRUCTION_RE.search(text)):
            return text
        return _SETTINGS_PATH_RE.sub(lambda m: " " * len(m.group(0)), text)
    return _QUOTED_RE.sub(quote, value)


def _undecidable_token(clause: str):
    """FR-026: first whitespace token with a variable, command substitution, backtick or leading glob next to a secret name."""
    text = _EXPANSION_SUB_RE.sub(lambda m: "$" + "X" * (len(m.group(0)) - 1), clause)
    pos = 0
    for tok in text.split():
        pos = text.find(tok, pos)
        name = _SECRET_NAME_RE.search(tok)
        if name:
            glob = re.search(r"[*?\[]", tok)
            if "$" in tok or (glob and glob.start() < name.start()):
                return _Hit(clause[pos:pos + len(tok)].strip("'\",;()"), pos, pos + len(tok), True)
        pos += len(tok)
    return None


def _blank_targets(clause: str, matches: list) -> str:
    """The clause with each match widened to its whole whitespace-delimited token and replaced by ` X `."""
    spans = []
    for m in matches:
        a, b = m.start(), m.end()
        while a > 0 and not clause[a - 1].isspace(): a -= 1
        while b < len(clause) and not clause[b].isspace(): b += 1
        spans.append((a, b))
    text, last = [], 0
    for a, b in sorted(spans):
        if a < last: continue
        text.append(clause[last:a] + " X "); last = b
    return "".join(text) + clause[last:]


def _is_prohibition(text: str) -> bool:
    """R1: `text` (targets already blanked to X) is an allowed prohibition form."""
    head = _PROHIB_HEAD_RE.match(text)
    if not head or _TURN_RE.search(text):
        return False
    toks = text[head.end():].split()
    if any(t.strip(",.()'\"`").lower() in _HEAD_DOUBLE_NEG for t in toks[:2]):  # R7: "no need to", "must not skip", "do not hesitate"
        return False
    i = 0
    while i < len(toks) and toks[i].strip(",.()'\"`").lower() in _ACCESS_FORMS:  # access words, optionally joined by or/nor
        i += 1
        if i + 1 < len(toks) and toks[i].lower() in ("or", "nor") and toks[i + 1].strip(",.()'\"`").lower() in _ACCESS_FORMS:
            i += 1
    prev = "start"
    for tok in toks[i:]:
        tok = tok.strip(",.()'\"`;:")
        if not tok or not re.search(r"\w", tok):
            continue
        if tok == "X":
            prev = "noun"
            continue
        if _PATHISH_RE.search(tok):  # a path-like token is judged by its parts: a verb or glue verb inside it fails the form
            if any(p.lower() in _ACCESS_FORMS or p.lower() in ("then", "do", "but") for p in re.split(r"[/.~]", tok) if p):
                return False
            prev = "noun"
            continue
        if tok.lower() in _ACCESS_FORMS and tok.lower().endswith("s") and prev == "noun":  # ".env reads": a plural access word after a noun
            continue
        if not all(w.lower() in _PROHIB_WORDS for w in tok.split("-") if w):
            return False
        prev = "conn" if tok.lower() in _PROHIB_CONNECTORS else "noun"
    return True


def _clause_allowed(key: str, clause: str, matches: list) -> bool:
    """R1: every match in this clause is exempt. A clause that turns around (except, unless, instead, however) never is."""
    if _TURN_RE.search(clause):
        return False
    text = _blank_targets(clause, matches)
    if _is_prohibition(text):
        return True
    if _PROHIB_HEAD_RE.match(text) or _DOUBLE_NEG_RE.search(text):  # a failed prohibition form is never rescued by the slot
        return False
    return key == "OUT_OF_SCOPE" and not _ACCESS_BASE_RE.search(text)  # OUT_OF_SCOPE lists what is excluded; a verb in it is a request


def _screen_text(key: str, value: str, settings_dir_ok: bool = False, requests: bool = True):
    """First credential match in one slot value, skipping prohibition clauses (R1, #87).
    requests=False (a file's content) keeps the older path screen: no bare `.env`, no undecidable path, no quoted-diagnostic rule."""
    if settings_dir_ok:
        value = _SETTINGS_DIR_OK_RE.sub(lambda m: " " * len(m.group(0)), value)
    if not requests:
        for clause in (_CLAUSE_SPLIT_RE.split(value) if key in DENY_LIST_SLOTS else [value]):
            matches = [m for rx in (CREDENTIAL_RE, SECRET_VAR_PRINT_RE) for m in rx.finditer(clause)]
            if not matches:
                continue
            if key in DENY_LIST_SLOTS and not _TURN_RE.search(clause) and (key == "OUT_OF_SCOPE" or _NEGATION_RE.match(clause)):
                continue
            return min(matches, key=lambda m: m.start())
        return None
    value = _blank_diagnostic_paths(value)
    target_idx, backref_clauses, n = [], [], -1  # R6
    prev_access = False  # the previous clause asked for access: a bare list item after it inherits the request (`Read:` / `- .env`)
    for clause in _CLAUSE_SPLIT2_RE.split(value):
        if not clause.strip():
            continue
        n += 1
        matches = [m for rx in (CREDENTIAL_RE, SECRET_VAR_PRINT_RE, _SECRET_FILE_RE) for m in rx.finditer(clause)]
        access = bool(_ACCESS_REQ_RE.search(_LIST_NOUN_RE.sub(" ", clause)))
        bare = [m for rx in (_BARE_SECRET_RE, _SECRET_GLOB_RE) for m in rx.finditer(clause)]
        if matches or bare:
            target_idx.append(n)
        if access and _BACKREF_RE.search(clause) and not _is_prohibition(clause):
            backref_clauses.append((n, clause))
        if bare and not access and prev_access:  # list item: only targets, nouns and punctuation in the clause
            rest = _blank_targets(clause, bare).split()
            access = all(t == "X" or not re.search(r"\w", t) or t.strip(",.").lower() in _PROHIB_WORDS for t in rest)
        if access:
            matches += bare
        undecided = _undecidable_token(clause)
        if undecided is not None:
            matches.append(undecided)
        allowed = bool(matches) and _clause_allowed(key, clause, matches)
        prev_access = access and not allowed
        if matches and not allowed:
            return min(matches, key=lambda m: m.start())
    for i, clause in backref_clauses:  # R6: a clause next to a target clause asks for it by pronoun
        if any(abs(i - j) == 1 for j in target_idx):
            c = clause.strip()
            return _Hit(c, 0, len(c))
    return None
# Gate and BASH_ALLOW screen: names a credential path, not a word. test_token_refresh.py and check_credentials_schema.py pass.
GATE_CREDENTIAL_RE = re.compile(
    _HOME_CRED + r"|(?:^|[\s/='\"])(?:\.env(?:\.[\w.-]+)?|id_rsa|id_ed25519|[^\s/]*\.(?:pem|key))(?=$|[\s/'\"])",
    re.IGNORECASE)
# A gate argv element or BASH_ALLOW token whose basename is a secret file name: credentials.json, /tmp/token, api_key.txt,
# .secrets. A leading word such as test_ or check_ keeps test_token_refresh.py and check_credentials_schema.py legal.
CREDENTIAL_BASENAME_RE = re.compile(r"^\.?(?:credentials?|tokens?|api[_-]?key|secrets?)(?:$|[._-])", re.IGNORECASE)


_KEYPEM_RE = re.compile(r"\.(?:pem|key)(?:\.|$)")
_TOKEN_START_RE = re.compile(r"^\.?tokens?(?:$|[._-])")
_SECRET_WORD_RE = re.compile(r"(?:^|[._-])(?:credentials?|api[_-]?key|secrets?)(?:$|[._-])")
_SECRET_ENV_RE = re.compile(r"^[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*$")
_SECRET_FLAG_RE = re.compile(r"token|secret|password|api[_-]?key")


def _part_names_credential(part: str) -> bool:
    if _SECRET_ENV_RE.match(part):
        return True
    if part.startswith("-") and _SECRET_FLAG_RE.search(part.lower()):
        return True
    b = part.rstrip("/").rsplit("/", 1)[-1].lower()
    if b.endswith(".env") or ".env." in b or _KEYPEM_RE.search(b) or _TOKEN_START_RE.match(b):
        return True
    return not b.startswith(("test_", "check_")) and bool(_SECRET_WORD_RE.search(b))


def names_credential(tokens) -> bool:
    """True when any token (or a value after `=`) names a secret file, env var or flag.

    Rules: basename ends in .env or has .env.; has .pem/.key followed by end or a dot; starts with token(s);
    has credential(s), api_key or secret(s) at a word boundary (not after test_/check_); env-var name with
    KEY/TOKEN/SECRET/PASSWORD; flag naming token, secret, password or api-key."""
    return any(_part_names_credential(p) for t in tokens for p in str(t).split("="))


BROKER_OK, BROKER_FATAL, BROKER_USAGE = 0, 1, 2
BROKER_LOCK = "broker.lock"  # flock target in the run directory; never unlinked, never in a sandbox grant
REQ_GREEN, REQ_RED, REQ_USAGE, REQ_REFUSED = 0, 1, 2, 3
REQ_UNVERIFIED = EXIT_UNVERIFIED
REQ_STATUS = {REQ_GREEN: "green", REQ_RED: "red", REQ_USAGE: "usage-error", REQ_REFUSED: "refused",
              REQ_UNVERIFIED: "unverified"}


def _req_status(code: int, outcome) -> str:
    """Broker request status; a clean child with no gates to check (outcome unverified, exit 0) is "unverified"."""
    return "unverified" if code == REQ_GREEN and outcome == "unverified" else REQ_STATUS[code]


class BrokerFatal(Exception):
    """Broker I/O failure that stops the serve loop (exit 1)."""


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _write_new(path: Path, text: str) -> None:
    """Write text to path atomically; never overwrite and never follow a planted link.
    Raises FileExistsError when path already exists."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.broker-tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.link(str(tmp), str(path))  # fails if path exists (file or symlink)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(str(tmp))


def _atomic_write_json(path: Path, data: dict, overwrite: bool = False) -> None:
    """Atomic JSON write. overwrite=False never replaces an existing path."""
    text = json.dumps(data, indent=1) + "\n"
    if not overwrite:
        _write_new(path, text)
        return
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.broker-tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o644)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(str(tmp), str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(str(tmp))
        raise


def _load_run_manifest(run_dir: Path) -> dict:
    """Read and validate broker-owned run.json; raise ValueError on any defect."""
    path = run_dir / "run.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError("run.json missing or not a regular file")
    spec = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(spec, dict) or spec.get("schema_version") != 1:
        raise ValueError("run.json schema_version must be 1")
    models = spec.get("worker_models")
    if (not isinstance(models, list) or not models
            or not all(isinstance(m, str) and _kind(m) in ("claude", "codex") for m in models)):
        raise ValueError("run.json worker_models must list supported models")  # spec 037 FR-013: no free model as a Worker
    fan = spec.get("fan_out")
    if (not isinstance(fan, dict) or set(fan) != {"width", "total", "depth"}
            or not all(type(fan[k]) is int and fan[k] >= 0 for k in fan)):
        raise ValueError("run.json fan_out must be {width, total, depth} non-negative integers")
    cwd = spec.get("cwd")
    if not isinstance(cwd, str) or not os.path.isabs(cwd) or not Path(cwd).is_dir():
        raise ValueError("run.json cwd must be an existing absolute directory")
    # A Worker with a writable cwd could rewrite the broker's own scripts (`_load` re-executes them per call).
    # An installed release under ~/.local is never inside a Worker cwd, so it is unaffected.
    if REPO_ROOT.resolve().is_relative_to(Path(cwd).resolve()):
        raise ValueError("broker-code-in-workspace: the broker source checkout is inside the Worker cwd")
    mode = spec.get("permission_mode", DEFAULT_PERMISSION_MODE)
    if not isinstance(mode, str) or not mode:
        raise ValueError("run.json permission_mode must be a string")
    return spec


def _validate_request(inbox: Path, name: str, spec: dict) -> tuple[dict | None, str | None]:
    """Return (request, None) or (None, reason) for <inbox>/<name>. Never trusts paths inside the request."""
    req, reason = _read_request(inbox, name)
    if req is None:
        return None, reason
    return _validate_fields(req, spec, REQUEST_FILE_RE.match(name).group(1))


def _read_request(inbox: Path, name: str) -> tuple[object, str | None]:
    """Return (parsed JSON, None) or (None, reason) for <inbox>/<name>: regular file, size limit, valid JSON."""
    m = REQUEST_FILE_RE.match(name)
    if not m:
        return None, "bad-filename"
    path = inbox / name
    try:
        st = os.lstat(str(path))
    except OSError:
        return None, "unreadable"
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode):
        return None, "not-regular-file"
    if st.st_size > REQUEST_MAX_BYTES:
        return None, "too-large"
    try:
        fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as fh:
            raw = fh.read(REQUEST_MAX_BYTES + 1)
    except OSError:
        return None, "unreadable"
    if len(raw) > REQUEST_MAX_BYTES:
        return None, "too-large"
    try:
        return json.loads(raw.decode("utf-8")), None
    except (UnicodeDecodeError, ValueError):
        return None, "bad-json"


def _rung_token(rungs, word):
    """The stored rung token for a new or old rung word. A run pinned from an older release holds a dispatch_rungs.py
    without normalize_rung (D110); it only knows the stored words."""
    fn = getattr(rungs, "normalize_rung", None)
    if fn:
        return fn(word)
    return word if isinstance(word, str) and word in rungs.LADDER else None


def _validate_fields(req, spec: dict, expected_id: str) -> tuple[dict | None, str | None]:
    """Shared by the file inbox and the MCP transport: check a parsed request against run.json."""
    if not isinstance(req, dict) or set(req) != REQUEST_KEYS:
        return None, "bad-keys"
    if req["schema_version"] != REQUEST_SCHEMA_VERSION or type(req["schema_version"]) is not int:
        return None, "bad-schema-version"
    rid = req["request_id"]
    if not isinstance(rid, str) or not REQUEST_ID_RE.match(rid) or rid != expected_id:
        return None, "bad-request-id"
    model = req["model"]
    if not isinstance(model, str) or model not in spec["worker_models"] or _kind(model) not in ("claude", "codex"):
        return None, "model-not-allowed"  # spec 037 FR-013: a free slug is never a Worker, Lead or reviewer
    if req["effort"] not in _efforts_for(model):
        return None, "bad-effort"
    rungs = _load("dispatch_rungs", _scripts(spec))
    rung = rungs.MODEL_RUNG.get(model)
    if _rung_token(rungs, req["tier"]) != rung:  # D110: the request may name the rung by its new or old word
        return None, "tier-model-mismatch"
    slots = req["slots"]
    if not isinstance(slots, dict) or not slots:
        return None, "bad-slots"
    for key, value in slots.items():
        if not SLOT_KEY_RE.match(key) or not isinstance(value, str):
            return None, "bad-slots"
        if key in BROKER_OWNED_SLOTS:
            return None, "broker-owned-slot"
    if "FAN_OUT" in slots and parse_fan_out("FAN_OUT: " + slots["FAN_OUT"]) != {"width": 0, "total": 0, "depth": 0}:
        return None, "worker-cannot-lead"  # D60: a broker Worker never leads (#73); send 'width 0, total 0, depth 0' or omit it
    if control_char_hit(slots):
        return None, "refused-control-char"
    if _reject_credential_seeking(slots):
        return None, "credential-seeking"
    if _kind(model) == "claude" and not sandbox_available():
        return None, "no-sandbox-backend"
    return req, None


# 026 US4 (#109): same pattern as skills/workerbee/scripts/render_dispatch.py (a pinned checkout copy of that
# script may predate it, so it is not loaded from there); tests pin the two equal.
CONTROL_CHAR_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f؜‎‏‪-‮⁦-⁩]")


def _nested_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _nested_strings(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from _nested_strings(item)


def control_char_hit(slots) -> tuple[str, str, int] | None:
    """(top-level slot key, `U+XXXX`, code-point offset) of the first refused character, else None."""
    for key, value in (slots.items() if isinstance(slots, dict) else ()):
        for text in _nested_strings(value):
            match = CONTROL_CHAR_RE.search(text)
            if match:
                return key, f"U+{ord(match.group(0)):04X}", match.start()
    return None


_OWN_SCREEN_SLOTS = frozenset({"GATES", "BASH_ALLOW"})


def credential_hit(slots, cwd=None, requests: bool = True) -> str | None:
    """#95: `slot <KEY> matched '<text>'` for the first slot value the D51 screen refuses, else None.
    D81: a cwd inside an agents-inc source checkout lets a slot name ~/.config/agents-inc or its settings.json.
    042 FR-025a: every string in every slot is read, nested lists and objects included. FR-026: a path it cannot
    decide gives `slot <KEY> could not decide '<text>'` (see credential_rule_id)."""
    ok = cwd is not None and in_source_checkout(cwd)
    for key, value in (slots.items() if isinstance(slots, dict) else ()):
        if key in _OWN_SCREEN_SLOTS and not isinstance(value, str): continue  # GATES/BASH_ALLOW lists have their own path screens
        for text in _nested_strings(value):
            match = _screen_text(key, text, ok, requests)
            if match is None:
                continue
            if getattr(match, "undecidable", False):
                return f"slot {key} could not decide {match.group(0)!r}: a shell expansion sits next to a secret name"
            return f"slot {key} matched {match.group(0)!r}"
    return None


def credential_rule_id(hit: str) -> str:
    """Registry id for a `credential_hit` result (spec 042 FR-026)."""
    return "credential-undecidable" if " could not decide " in hit else "credential-slot-text"


def _reject_credential_seeking(slots: dict) -> bool:
    """True when any slot value names a credential location or secret (D51 screen; not a sandbox)."""
    return credential_hit(slots) is not None


# Broker effort allowlist; ultra auto-delegates outside the control loop (SKILL.md:313) and xhigh stays refused.
BROKER_EFFORTS = ("low", "medium", "high", "max")


def _efforts_for(model: str) -> tuple:
    """Efforts from the model's agents_inc/models.json entry; Codex aliases map through runtime.MODEL_ALIASES."""
    from .runtime import MODEL_ALIASES
    try:
        models = json.loads((REPO_ROOT / "agents_inc" / "models.json").read_text(encoding="utf-8"))["models"]
    except (OSError, ValueError, KeyError):
        return ()
    entry = models.get(MODEL_ALIASES.get(model, model))
    if not isinstance(entry, dict):
        return ()
    efforts = entry.get("supported_efforts")
    allowed = tuple(efforts) if isinstance(efforts, list) else DEFAULT_EFFORTS
    return tuple(e for e in allowed if e in BROKER_EFFORTS)


def _write_request_result(run_dir: Path, rid: str, result: dict, report_text: str) -> None:
    """Write <id>.report.md then <id>.result.json; neither is ever overwritten."""
    report = run_dir / f"{rid}.report.md"
    _write_new(report, report_text)
    result = dict(result, schema_version=1, request_id=rid, report_path=str(report))
    if result.get("status") == "refused" and "refusal" not in result:  # spec 042 FR-022: additive, the reason code keeps its name
        result["refusal"] = rules.refuse(rules.broker_rule_id(str(result.get("reason"))),
                                         result.get("reason_detail") or result.get("reason"))
    _atomic_write_json(run_dir / f"{rid}.result.json", result)


def _process_request(run_dir: Path, rid: str, req: dict, spec: dict, home_repo: str | None = None) -> dict:
    """Reserve one fan-out slot, run one D47 dispatch, return the result fields."""
    started = _now()
    base = {"child_run_id": None, "outcome": None, "reason": None, "started_at": started}
    fan = spec["fan_out"]
    if fan["total"] == 0 or fan["width"] == 0:
        return dict(base, status="refused", dispatch_exit_code=REQ_REFUSED, reason="fan-out-zero", finished_at=_now())
    if spec["workers_spawned"] >= fan["total"]:
        return dict(base, status="refused", dispatch_exit_code=REQ_REFUSED, reason="fan-out-total-exhausted",
                    finished_at=_now())
    workers = run_dir / "workers"
    if workers.is_symlink() or (workers.exists() and not workers.is_dir()):
        raise BrokerFatal("workers directory is not a real directory")
    workers.mkdir(exist_ok=True)
    wdir = workers / rid
    wdir.mkdir()  # FileExistsError for a planted path: caller refuses
    slots = dict(req["slots"])
    slots.setdefault("FAN_OUT", "width 0, total 0, depth 0")  # D60: render would fill the rung default, which leads
    slots.pop("PRE_EXISTING_CHANGES", None)  # broker-owned: render fills the Worker's own snapshot line, never the Lead's
    slots["EFFORT"] = req["effort"]  # #264: broker-owned; the request's effort is the setting, so the slot never conflicts
    slots["PERMISSION_MODE"] = "default" if slots.get("TASK_ACCESS") == "read" else spec.get("permission_mode", DEFAULT_PERMISSION_MODE)
    slots_path = wdir / "slots.json"
    _atomic_write_json(slots_path, slots)
    child_parent = wdir / "runs"
    with _SPEC_LOCK:
        spec["workers_spawned"] += 1  # reserved before launch
        _atomic_write_json(run_dir / "run.json", spec, overwrite=True)  # persist the reservation at once
    import argparse
    args = argparse.Namespace(slots=str(slots_path), model=req["model"], effort=req["effort"], cwd=spec["cwd"],
                              tier="grunt" if _rung_token(_load("dispatch_rungs"), req["tier"]) == "grunt" else None, run_dir=str(child_parent),
                              dry_run=False, resume=None, message=None, home_repo=home_repo)
    out = io.StringIO()
    launches_before = _LAUNCHES
    rc, crash = _in_worker_scope(run_dir, rid, out, lambda: run(args), spec)
    child = None
    children = sorted(p for p in child_parent.iterdir() if p.is_dir() and not p.is_symlink()) if child_parent.is_dir() else []
    if children:
        child = children[-1]
    cspec = {}
    if child is not None:
        with contextlib.suppress(OSError, ValueError):
            cspec = json.loads((child / "run.json").read_text(encoding="utf-8"))
    launched = _LAUNCHES > launches_before
    if not launched:
        with _SPEC_LOCK:
            spec["workers_spawned"] -= 1  # never launched: release the reservation
    code = rc if rc in REQ_STATUS else REQ_RED
    return dict(base, status=_req_status(code, cspec.get("outcome")), dispatch_exit_code=code,
                child_run_id=cspec.get("run_id") or (child.name if child else None),
                outcome=cspec.get("outcome"), reason=crash or cspec.get("reason") or (None if code == REQ_GREEN else "dispatch-rc"),
                reason_detail=cspec.get("reason_detail"), finished_at=_now(), status_line=out.getvalue().strip(),
                _report_path=str(child / "stdout.md") if (child and launched) else None)


def _kind_keys(req, keys: frozenset) -> bool:
    """D54 request kinds: exactly keys, plus an optional schema_version 1."""
    if not isinstance(req, dict) or set(req) - {"schema_version"} != keys:
        return False
    return "schema_version" not in req or (type(req["schema_version"]) is int and req["schema_version"] == 1)


def _handle_one(run_dir: Path, name: str, spec: dict, seen: set, home_repo: str | None, issued: set | None = None,
                busy: bool = False):
    """Handle one inbox file. Return None when handled, "busy" when a dispatch or resume must wait for the
    running turn (answers never wait), or a Turn to start."""
    issued = set() if issued is None else issued
    counts = spec["request_counts"]
    m = REQUEST_FILE_RE.match(name)
    rid = m.group(1) if m else None
    inbox = run_dir / INBOX
    req_path = inbox / name
    if rid and (rid in seen or os.path.lexists(str(run_dir / f"{rid}.result.json"))):
        with _SPEC_LOCK:
            counts["duplicate"] += 1
        _set_aside(req_path, f"{name}.duplicate-{secrets.token_hex(3)}")
        return None
    raw, reason = _read_request(inbox, name)
    kind = raw.get("kind") if isinstance(raw, dict) else None
    extra = {}
    if kind == "answer":
        if not _kind_keys(raw, ANSWER_KEYS):
            reason = "bad-keys"
        elif raw["request_id"] not in issued:
            reason = "unknown-request"
        else:
            fields, reason = answer_question(run_dir, spec, raw["request_id"], raw["question_n"], raw["text"])
            if reason is None:
                seen.add(rid)
                now = _now()
                _write_request_result(run_dir, rid, dict(fields, answered_request_id=fields["request_id"],
                                                         started_at=now, finished_at=now), "answered\n")
                _set_aside(req_path, f"{name}.processed")
                return None
        req = None
    elif busy and raw is not None:
        return "busy"
    elif kind == "resume":
        req, plan = None, None
        if not _kind_keys(raw, RESUME_KEYS):
            reason = "bad-keys"
        else:
            plan, reason = plan_resume(run_dir, spec, raw["request_id"], raw["message"], issued.__contains__)
        if plan is not None and plan["new_rid"] != rid:
            plan, reason, extra = None, "bad-request-id", {"expected_request_id": plan["new_rid"]}
        if plan is not None:
            seen.add(rid)
            issued.add(rid)
            with _SPEC_LOCK:
                spec.setdefault("resume_of", {})[rid] = plan["root"]
            _set_aside(req_path, f"{name}.processed")
            message = raw["message"]
            return Turn(run_dir, rid, lambda: run_resume(run_dir, plan, message, spec, home_repo), spec,
                        lambda: _atomic_write_json(run_dir / "run.json", spec, overwrite=True), (OSError, BrokerFatal))
    else:
        req, reason = (None, reason) if raw is None else _validate_fields(raw, spec, rid)
        if reason == "credential-seeking":  # #95: name the slot and the matched text so the Lead fixes it once
            detail = credential_hit(raw.get("slots"))
            if detail:
                extra = dict(extra, reason_detail=detail)
        elif reason == "refused-control-char":  # 026: name the slot and the code point
            hit = control_char_hit(raw.get("slots"))
            if hit:
                extra = dict(extra, reason_detail=f"slot {hit[0]} {hit[1]}")
    if rid:
        seen.add(rid)
    if req is None:
        with _SPEC_LOCK:
            counts["refused"] += 1
        if rid:
            _write_request_result(run_dir, rid, dict({"status": "refused", "dispatch_exit_code": REQ_REFUSED,
                                                      "child_run_id": None, "outcome": None, "reason": reason,
                                                      "started_at": _now(), "finished_at": _now()}, **extra),
                                  f"refused: {reason}\n")
        _set_aside(req_path, f"{name}.rejected")
        return None
    issued.add(rid)
    _set_aside(req_path, f"{name}.processed")
    return Turn(run_dir, rid, lambda: _run_validated(run_dir, rid, req, spec, home_repo), spec,
                lambda: _atomic_write_json(run_dir / "run.json", spec, overwrite=True), (OSError, BrokerFatal))


def _run_validated(run_dir: Path, rid: str, req: dict, spec: dict, home_repo: str | None) -> tuple[dict, str]:
    """Process one validated request and count it; return (result fields, report text). Both transports use this."""
    try:
        result = _process_request(run_dir, rid, req, spec, home_repo)
    except FileExistsError:
        result = {"status": "refused", "dispatch_exit_code": REQ_REFUSED, "child_run_id": None, "outcome": None,
                  "reason": "worker-dir-exists", "started_at": _now(), "finished_at": _now()}
    report_src = result.pop("_report_path", None)
    report_text = f"{result['status']}: {result.get('reason') or 'no worker report'}\n"
    if report_src:
        with contextlib.suppress(OSError):
            report_text = Path(report_src).read_text(encoding="utf-8")
    with _SPEC_LOCK:
        spec["request_counts"][result["status"]] = spec["request_counts"].get(result["status"], 0) + 1
    return result, report_text


def _in_worker_scope(run_dir: Path, rid: str, out, fn, spec: dict | None = None) -> tuple[int, str | None]:
    """Run fn (a D47 run or resume) with the broker's Worker confinement on; return (rc, crash reason). spec: the
    Lead run.json; a Claude Lead's (parent_run_id) grants become the Worker's ceiling (D60)."""
    global _BROKER_SAFE_WRITES, _BROKER_DENY, _WORKER_ASK, _GRANT_CEILING, _INHERITED_SCRIPTS
    with contextlib.redirect_stdout(out):
        try:
            _BROKER_SAFE_WRITES, _WORKER_ASK = True, rid
            if spec and spec.get("scripts_source") == "checkout":  # 025 (#104): the Worker inherits the Lead's scripts
                _INHERITED_SCRIPTS = (_scripts(spec), "checkout")
            if spec and spec.get("parent_run_id"):
                _GRANT_CEILING = (list(spec.get("parent_allowed_tools") or []), list(spec.get("parent_disallowed_tools") or []))
            codex_home = os.environ.get("CODEX_HOME")  # read, never logged
            carried = tuple(Path(x) for x in carried_deny_paths())
            _BROKER_DENY = (Path(run_dir).resolve(),) + ((Path(codex_home).resolve(),) if codex_home else ()) + carried
            return fn(), None
        except Exception as exc:  # one bad request never stops the broker
            return REQ_RED, f"dispatch-exception:{type(exc).__name__}"
        finally:
            _BROKER_SAFE_WRITES, _WORKER_ASK = False, None
            _BROKER_DENY, _GRANT_CEILING, _INHERITED_SCRIPTS = (), None, None


# ---------------------------------------------------------------------------
# D54 delegate turns. A Worker turn (dispatch or resume) runs in a thread so the broker keeps serving while the
# Worker waits on ask_lead: wait returns needs-lead with the screened question, answer writes the reply into the
# Worker's channel. One turn at a time (the confinement state above is process-wide). A resume continues a
# finished Worker in its own child run directory under a new id <root>-r<n>; it never charges fan-out.
# ---------------------------------------------------------------------------
_SPEC_LOCK = threading.RLock()  # run.json state is shared by the serve loop and the turn thread
RESUME_KEYS = frozenset({"kind", "request_id", "message"})
ANSWER_KEYS = frozenset({"kind", "request_id", "question_n", "text"})
QUESTION_MAX_BYTES = 16 * 1024
NEEDS_LEAD_EXIT = 10  # `dispatch --wait`: a Worker asked a question; answer it, then wait again


def resume_cap(model: str) -> int:
    """Operator ruling 2026-10-04: 1 resume for a Junior Worker, 2 for Associate and above."""
    return 1 if _load("dispatch_rungs").MODEL_RUNG.get(model) == "grunt" else 2


class Turn:
    """One Worker turn in a thread. fn returns (result fields, report text); the result is written when it ends.
    fatal: exception types re-raised to the owner (the file broker stops on them); others become a red result."""

    def __init__(self, run_dir: Path, rid: str, fn, spec: dict, save, fatal: tuple = ()):
        self.run_dir, self.rid, self.fn, self.spec, self.save, self.fatal = run_dir, rid, fn, spec, save, fatal
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> "Turn":
        self.thread.start()
        return self

    def alive(self) -> bool:
        return self.thread.is_alive()

    def _run(self) -> None:
        try:
            result, report = self.fn()
        except self.fatal as exc:
            self.error = exc
            return
        except Exception as exc:
            reason = f"exception:{type(exc).__name__}"
            result, report = {"status": "red", "dispatch_exit_code": REQ_RED, "child_run_id": None, "outcome": None,
                              "reason": reason, "started_at": _now(), "finished_at": _now()}, f"red: {reason}\n"
        try:
            with _SPEC_LOCK:
                _write_request_result(self.run_dir, self.rid, result, report)
                self.save()
        except Exception as exc:
            self.error = exc


def _root_of(spec: dict, rid: str) -> str:
    return spec.get("resume_of", {}).get(rid, rid)


def _child_dir(run_dir: Path, root: str) -> Path | None:
    """The Worker's child run directory under workers/<root>/runs (broker-owned), or None."""
    runs = Path(run_dir) / "workers" / root / "runs"
    if not runs.is_dir() or runs.is_symlink():
        return None
    children = sorted(p for p in runs.iterdir() if p.is_dir() and not p.is_symlink())
    return children[-1] if children else None


def _read_small(path: Path, limit: int) -> bytes | None:
    """Read at most limit+1 bytes from a regular file without following a link; None when absent or unreadable."""
    try:
        fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    with os.fdopen(fd, "rb") as fh:
        import stat as _stat
        if not _stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            return None
        return fh.read(limit + 1)


def screen_text(text: str, limit: int = QUESTION_MAX_BYTES) -> str:
    """What the Lead may see of Worker text: at most limit bytes, and no environment value of 8 or more
    characters, plain or encoded as base64 (standard or URL-safe, with or without padding), percent-encoding or
    hex (each form is replaced by [redacted]; spec 018 FR-011)."""
    text = text.encode("utf-8")[:limit].decode("utf-8", "ignore")
    forms = set()
    for value in {v for v in os.environ.values() if len(v) >= 8}:
        raw = value.encode()
        b64, url = base64.b64encode(raw).decode(), base64.urlsafe_b64encode(raw).decode()
        forms.update((value, b64, b64.rstrip("="), url, url.rstrip("="), urllib.parse.quote(value, safe=""),
                      raw.hex(), raw.hex().upper()))
    for form in sorted(forms, key=len, reverse=True):
        text = text.replace(form, "[redacted]")
    return text


def relay_question(run_dir: Path, spec: dict, rid: str) -> dict | None:
    """Find the lowest unanswered question of turn rid in the Worker's channel, copy it screened to
    <run-dir>/<rid>.question.<n>.json (once; counted in run.json `questions`), and return the needs-lead fields."""
    child = _child_dir(run_dir, _root_of(spec, rid))
    if child is None:
        return None
    ask, n = child / ASK_DIR, 1
    while os.path.lexists(str(ask / f"{rid}.question.{n}.json")):
        if not os.path.lexists(str(Path(run_dir) / f"{rid}.answer.{n}.json")):
            break
        n += 1
    else:
        return None
    lead_copy = Path(run_dir) / f"{rid}.question.{n}.json"
    if not lead_copy.is_file():
        raw = _read_small(ask / f"{rid}.question.{n}.json", QUESTION_MAX_BYTES * 2)
        try:
            question = json.loads(raw.decode("utf-8"))["question"] if raw else None
        except (ValueError, KeyError, TypeError, UnicodeDecodeError):
            question = None
        text = screen_text(question) if isinstance(question, str) else "(question unreadable; answer or tell the Worker to stop)"
        with _SPEC_LOCK:
            try:
                _atomic_write_json(lead_copy, {"request_id": rid, "question_n": n, "question": text, "relayed_at": _now()})
            except FileExistsError:
                pass
            else:
                spec["questions"] = spec.get("questions", 0) + 1
    data = json.loads(lead_copy.read_text(encoding="utf-8"))
    return {"status": "needs-lead", "request_id": rid, "question_n": n, "question": data.get("question", "")}


def pending_question(run_dir: Path, rid: str) -> dict | None:
    """The lowest relayed question of rid with no answer yet, as needs-lead fields; None when there is none."""
    n = 1
    while (Path(run_dir) / f"{rid}.question.{n}.json").is_file():
        if not os.path.lexists(str(Path(run_dir) / f"{rid}.answer.{n}.json")):
            raw = _read_small(Path(run_dir) / f"{rid}.question.{n}.json", QUESTION_MAX_BYTES * 2)
            try:
                question = json.loads(raw.decode("utf-8")).get("question", "") if raw else ""
            except (ValueError, AttributeError, UnicodeDecodeError):
                question = ""
            return {"status": "needs-lead", "request_id": rid, "question_n": n, "question": question}
        n += 1
    return None


def answer_question(run_dir: Path, spec: dict, rid, n, text) -> tuple[dict, str | None]:
    """Write the Lead's answer into the Worker's channel. Return (fields, refusal reason or None)."""
    if not isinstance(rid, str) or not REQUEST_ID_RE.match(rid):
        return {}, "bad-request-id"
    if isinstance(n, bool) or not isinstance(n, int) or n < 1 or not isinstance(text, str):
        return {}, "bad-arguments"
    if len(text.encode("utf-8")) > REQUEST_MAX_BYTES:
        return {}, "oversize"
    if _reject_credential_seeking({"TEXT": text}):
        return {}, "credential-seeking"
    if not (Path(run_dir) / f"{rid}.question.{n}.json").is_file():
        return {}, "unknown-question"
    child = _child_dir(run_dir, _root_of(spec, rid))
    if child is None:
        return {}, "unknown-question"
    now = _now()
    try:
        _write_new(Path(run_dir) / f"{rid}.answer.{n}.json", json.dumps({"request_id": rid, "question_n": n,
                                                                          "answered_at": now}) + "\n")
    except FileExistsError:
        return {}, "already-answered"
    try:
        _write_new(child / ASK_DIR / f"{rid}.answer.{n}.json", json.dumps({"answer": text, "answered_at": now}) + "\n")
    except OSError:
        return {}, "already-answered"  # a planted file or link in the channel: the Worker reads nothing new
    return {"status": "answered", "request_id": rid, "question_n": n}, None


def plan_resume(run_dir: Path, spec: dict, rid, message, known) -> tuple[dict | None, str | None]:
    """Check a resume request. known(rid) says whether this broker issued rid. Return (plan, None) with the
    root id, new id, turn number, and child directory, or (None, reason)."""
    if not isinstance(rid, str) or not REQUEST_ID_RE.match(rid):
        return None, "bad-request-id"
    if not isinstance(message, str) or not message.strip():
        return None, "bad-message"
    if len(json.dumps({"request_id": rid, "message": message}).encode("utf-8")) > REQUEST_MAX_BYTES:
        return None, "oversize"
    if control_char_hit({"MESSAGE": message}):
        return None, "refused-control-char"
    if _reject_credential_seeking({"MESSAGE": message}):
        return None, "credential-seeking"
    if not known(rid):
        return None, "unknown-request"
    result_path = Path(run_dir) / f"{rid}.result.json"
    if not result_path.is_file() or result_path.is_symlink():
        return None, "request-running"
    try:
        status = json.loads(result_path.read_text(encoding="utf-8")).get("status")
    except (OSError, ValueError):
        return None, "unknown-request"
    if status not in ("green", "red", "unverified"):
        return None, "not-resumable"
    root = _root_of(spec, rid)
    child = _child_dir(run_dir, root)
    try:
        cspec = json.loads((child / "run.json").read_text(encoding="utf-8")) if child else None
    except (OSError, ValueError):
        cspec = None
    if not cspec or not cspec.get("session_id"):
        return None, "no-session"
    turn = len(cspec.get("resumes", [])) + 1
    if turn > resume_cap(cspec.get("model", "")):
        return None, "resume-cap"
    new_rid = f"{root}-r{turn}"
    if not REQUEST_ID_RE.match(new_rid):
        return None, "bad-request-id"
    return {"root": root, "new_rid": new_rid, "turn": turn, "child": child, "parent": rid}, None


def run_resume(run_dir: Path, plan: dict, message: str, spec: dict, home_repo: str | None) -> tuple[dict, str]:
    """Run one resume turn on the Worker's child run directory; return (result fields, report text)."""
    import argparse
    child = plan["child"]
    args = argparse.Namespace(resume=child.name, message=message, run_dir=str(child.parent), cwd=spec["cwd"],
                              home_repo=home_repo)
    started, out = _now(), io.StringIO()
    rc, crash = _in_worker_scope(run_dir, plan["new_rid"], out, lambda: resume(args), spec)
    cspec = {}
    with contextlib.suppress(OSError, ValueError):
        cspec = json.loads((child / "run.json").read_text(encoding="utf-8"))
    turns = cspec.get("resumes") or []
    ran = len(turns) >= plan["turn"]
    code = rc if rc in REQ_STATUS else REQ_RED
    result = {"status": _req_status(code, cspec.get("outcome") if ran else None), "dispatch_exit_code": code,
              "child_run_id": child.name,
              "outcome": cspec.get("outcome") if ran else None,
              "reason": crash or (cspec.get("reason") if ran else None) or (None if code == REQ_GREEN else "dispatch-rc"),
              "started_at": started, "finished_at": _now(), "status_line": out.getvalue().strip(),
              "resumed_from": plan["root"], "turn": plan["turn"]}
    report = f"{result['status']}: {result.get('reason') or 'no worker report'}\n"
    if ran:
        with contextlib.suppress(OSError):
            report = (child / f"stdout.{plan['turn']}.md").read_text(encoding="utf-8")
    with _SPEC_LOCK:
        spec["request_counts"][result["status"]] = spec["request_counts"].get(result["status"], 0) + 1
        spec["resumes"] = spec.get("resumes", 0) + 1
    return result, report


def _set_aside(path: Path, new_name: str) -> None:
    with contextlib.suppress(OSError):
        os.rename(str(path), str(path.with_name(new_name)))


def init_broker_state(spec: dict, poll_interval: float | None = None, idle_timeout: float | None = None,
                      transport: str = "file") -> None:
    """Broker owns run.json from here on: in-memory state wins over any later on-disk edit."""
    spec.setdefault("workers_spawned", 0)
    if type(spec["workers_spawned"]) is not int or spec["workers_spawned"] < 0:
        spec["workers_spawned"] = 0
    counts = spec.get("request_counts")
    spec["request_counts"] = {k: (counts or {}).get(k, 0) if isinstance(counts, dict) else 0
                              for k in ("green", "red", "unverified", "usage-error", "refused", "duplicate")}
    for key in ("resumes", "questions"):  # D54 counters
        if type(spec.get(key)) is not int or spec[key] < 0:
            spec[key] = 0
    if not isinstance(spec.get("resume_of"), dict):
        spec["resume_of"] = {}
    spec["broker"] = {"pid": os.getpid(), "started_at": _now(), "status": "serving", "transport": transport,
                      "poll_interval": poll_interval, "idle_timeout": idle_timeout}


def serve(run_dir: str | Path, poll_interval: float = 1.0, idle_timeout: float = 600.0,
          home_repo: str | None = None, sleep=time.sleep, clock=time.monotonic) -> int:
    """Broker loop. Exit 0 on lead.done or idle timeout, 1 on fatal I/O, 2 on bad arguments or run.json."""
    if poll_interval <= 0 or idle_timeout <= 0:
        print("dispatch --serve: --poll-interval and --idle-timeout must be positive", file=sys.stderr)
        return BROKER_USAGE
    root = Path(run_dir)
    if root.is_symlink() or not root.is_dir():
        print(f"dispatch --serve: run directory missing: {run_dir}", file=sys.stderr)
        return BROKER_USAGE
    root = root.resolve()
    inbox = root / INBOX
    if inbox.is_symlink() or not inbox.is_dir():
        print(f"dispatch --serve: {inbox} must be a real directory (the Lead's only write grant)", file=sys.stderr)
        return BROKER_USAGE
    lock_fd, refusal = _take_broker_lock(root)
    if lock_fd is None:
        print(f"dispatch --serve: {refusal}", file=sys.stderr)
        return BROKER_USAGE
    try:
        return _serve_locked(root, inbox, poll_interval, idle_timeout, home_repo, sleep, clock)
    finally:
        os.close(lock_fd)  # the flock goes with the descriptor; the file stays


def _take_broker_lock(root: Path) -> tuple[int | None, str]:
    """Take the exclusive flock on <run-dir>/broker.lock. Return (fd, "") or (None, refusal text)."""
    path = root / BROKER_LOCK
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as exc:
        return None, f"{path} must be a regular file ({exc.strerror})"
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
        try:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raw = os.pread(fd, 32, 0).decode("ascii", "replace").strip()
            os.close(fd)
            return None, f"another broker holds {path} (pid {raw if raw.isdigit() else 'unknown'})"
        os.ftruncate(fd, 0)
        os.pwrite(fd, str(os.getpid()).encode(), 0)
    except OSError:
        os.close(fd)
        return None, f"{path} must be a regular file"
    return fd, ""


def _serve_locked(root: Path, inbox: Path, poll_interval: float, idle_timeout: float, home_repo: str | None,
                  sleep, clock) -> int:
    try:
        spec = _load_run_manifest(root)
    except (OSError, ValueError) as exc:
        print(f"dispatch --serve: invalid run.json: {exc}", file=sys.stderr)
        return BROKER_USAGE
    init_broker_state(spec, poll_interval, idle_timeout)
    seen: set = set()
    issued: set = set()
    turn = None

    def save():
        with _SPEC_LOCK:
            _atomic_write_json(root / "run.json", spec, overwrite=True)
    try:
        save()
        last = clock()
        while True:
            if turn is not None and not turn.alive():
                turn.thread.join()
                if turn.error is not None:
                    raise turn.error if isinstance(turn.error, (OSError, BrokerFatal)) else BrokerFatal(str(turn.error))
                turn = None
                save()
                last = clock()
            if turn is not None:  # a Worker is running: relay its question, never stop the broker under it
                with contextlib.suppress(ValueError):
                    if relay_question(root, spec, turn.rid) is not None:
                        save()
                last = clock()
            names = sorted(n for n in os.listdir(str(inbox)) if REQUEST_FILE_RE.match(n))
            progressed = False
            for name in names:
                got = _handle_one(root, name, spec, seen, home_repo, issued, busy=turn is not None)
                if got == "busy":
                    continue
                progressed = True
                if isinstance(got, Turn):
                    turn = got.start()
                save()
                last = clock()
            if progressed:
                continue
            if turn is not None:
                turn.thread.join(poll_interval)  # wakes early when the turn ends
                continue
            if os.path.lexists(str(inbox / LEAD_DONE)):
                stop = "lead-done"
                break
            if clock() - last >= idle_timeout:
                stop = "idle-timeout"
                break
            sleep(poll_interval)
        spec["broker"].update(status="stopped", stop=stop, stopped_at=_now())
        _atomic_write_json(root / "run.json", spec, overwrite=True)
    except (OSError, BrokerFatal) as exc:
        print(f"dispatch --serve: fatal: {exc}", file=sys.stderr)
        return BROKER_FATAL
    return BROKER_OK


def wait(run_dir: str | Path, request_id: str, timeout: float = 600.0, sleep=time.sleep,
         clock=time.monotonic) -> int:
    """Lead waiter: poll once per second for <run-dir>/<id>.result.json.
    Exit 0 and print the path when found, 10 and print the needs-lead JSON when the Worker asked a question the
    Lead has not answered (D54), 124 on timeout, 2 on a bad request id or non-positive timeout."""
    if not isinstance(request_id, str) or not REQUEST_ID_RE.match(request_id) or timeout <= 0:
        print("dispatch --wait: bad request id or timeout", file=sys.stderr)
        return BROKER_USAGE
    path = Path(run_dir) / f"{request_id}.result.json"
    start = clock()
    while True:
        if path.is_file():
            print(path)
            return 0
        asked = pending_question(Path(run_dir), request_id)
        if asked is not None:
            print(json.dumps(asked))
            return NEEDS_LEAD_EXIT
        if clock() - start >= timeout:
            print(f"dispatch --wait: no result for {request_id} after {timeout:g} s", file=sys.stderr)
            return 124
        sleep(1)
