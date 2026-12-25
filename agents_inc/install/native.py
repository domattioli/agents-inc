"""Spec 038 T021/T024: guest agent types (native Claude Code subagent types answered by a non-Claude model).

`agents-inc native status|on|off|allow|begin|end|step`. `agents-inc luna ...` stays as it was (luna_native.py); here
`--model luna` hands status, on/off and begin/end to the same luna code, so both spellings agree.

status reads files only: no provider request and no child process (SC-006). A free-provider type is offered when it is
switched on, its key is in the key store and its tool-protocol probe passed within 7 days. Authorization is per
workspace and per provider (D76): begin and step refuse in a workspace with no record, before any provider call, with a
`needs-authorization` answer naming the provider, what is sent and the write directories.
"""
from __future__ import annotations
import contextlib
import json
import os
import shlex
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .. import native_names
from . import antigravity, luna_native, native_http, no_verdict
from .free_launch import FREE_MODELS
from .hook import write_setting
from .paths import InstallPaths
from .runtime import load_model_map

FREE_PROVIDERS = ("gemini", "mistral", "openrouter")
# Providers with a built adapter (native_http.HOSTS). Mistral and OpenRouter come in slice 3.
BUILT_PROVIDERS = tuple(native_http.HOSTS)
# D118: carbon, neon and hydrogen through `agy`. A stored per-workspace allow record is required and no machine default
# can stand in for it. No write directories: the host's own permission checks bound the tools, as for Codex.
ANTIGRAVITY = "antigravity"
ANTIGRAVITY_NICKS = native_names.ANTIGRAVITY_NICKS
ANTIGRAVITY_EFFORT = "medium"
ANTIGRAVITY_SENDS = ("the conversation on every step (the task, the system prompt, the tool catalog and every tool result, "
                     "including the contents of files the agent reads), with host session notes left out, to Google; agy also sends "
                     "the global rule files it finds (~/.gemini/AGENTS.md, ~/.gemini/GEMINI.md, ~/.gemini/config/rules) "
                     "and keeps transcripts of each step on this computer")
GRANT_PROVIDERS = (*FREE_PROVIDERS, ANTIGRAVITY)


def _free_nicknames() -> dict[str, dict]:
    """Nickname -> provider and slug for each models.json entry with a `nickname` whose slug is in FREE_MODELS and whose
    provider has an adapter. One nickname names one slug, so one vendor (P7)."""
    return {nick: {"provider": FREE_MODELS[slug].provider, "slug": slug} for nick, slug in native_names.free_nicknames().items()
            if slug in FREE_MODELS and FREE_MODELS[slug].provider in BUILT_PROVIDERS}


# T042: the Codex nicknames, reached through the operator's Codex CLI login (D69: no authorization record). The slug
# comes from the roster at run time (load_model_map). #260 (operator ruling 2026-12-09): install sets each Codex type's
# switch while the user configures providers (`install_switches`), so no hard-coded off list remains. A type with no
# stored switch reads as on; an install never overwrites a stored switch.
CODEX_NICKS = native_names.CODEX_NICKS
INSTALL_SWITCH_DEFAULT = "on"  # a non-interactive install with no --guest-type choice
NEW_SESSIONS_NOTE = "applies to new sessions; a running session keeps the agent types it started with"
# Nickname -> provider and slug.
NATIVE_MODELS: dict[str, dict] = {**{n: {"provider": "codex", "slug": None} for n in CODEX_NICKS}, **{n: {"provider": ANTIGRAVITY, "slug": f"gemini-4-{n}"} for n in ANTIGRAVITY_NICKS},
                                  **_free_nicknames()}
ALLOW_FILE = "native-allow.json"
DEFAULTS_FILE = "native-defaults.json"
DEFAULT_SCOPES = ("all", "ask", "none")
PROBE_FILE = "native-probes.json"
DAILY_FILE = "native-daily-limit.json"
PROBE_TTL_S = 7 * 86400
SENDS = ("the whole conversation on every step: the task, the system prompt, the tool catalog and every tool result, "
         "including the contents of files the agent reads")
NEEDS_AUTH = "WB_NATIVE_NEEDS_AUTHORIZATION"
SWITCH_MODES = ("on", "off")


def model(nick: str) -> dict:
    if nick not in NATIVE_MODELS: raise ValueError(f"unknown guest agent model {nick!r}; one of: {', '.join(NATIVE_MODELS)}")
    entry = dict(NATIVE_MODELS[nick], nickname=nick)
    # Per model: the context window in models.json (D75 input limit, FREE_MODELS, stays the fallback and the dispatch cap).
    if entry["slug"] in FREE_MODELS: entry["max_input_chars"] = native_names.context_chars(entry["slug"], FREE_MODELS[entry["slug"]].max_input_chars)
    if entry["provider"] == ANTIGRAVITY: entry["max_input_chars"] = antigravity.MAX_BRIEF
    return entry


def nick_for_provider(provider: str) -> str:
    for nick, entry in NATIVE_MODELS.items():
        if entry["provider"] == provider: return nick
    raise ValueError(f"no guest agent model for provider {provider!r}")


def _switch_key(nick: str) -> str: return f"native_type_{nick}"


def read_switch(paths: InstallPaths, nick: str) -> str:
    if nick == "luna": return luna_native.read_switch(paths)
    default = "on"
    try:
        data = json.loads(paths.settings.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default
    value = data.get(_switch_key(nick)) if isinstance(data, dict) else None
    return value if value in SWITCH_MODES else default


def write_switch(paths: InstallPaths, nick: str, mode: str) -> None:
    if mode not in SWITCH_MODES: raise ValueError(f"switch must be one of {', '.join(SWITCH_MODES)}: {mode!r}")
    if nick == "luna": luna_native.write_switch(paths, mode)
    else: write_setting(paths, _switch_key(nick), mode)


def switch_stored(paths: InstallPaths, nick: str) -> bool:
    """True when settings.json holds a valid on/off switch for the type (the user or an earlier install chose it)."""
    key = luna_native.SWITCH_KEY if nick == "luna" else _switch_key(nick)
    try: data = json.loads(paths.settings.read_text(encoding="utf-8"))
    except (OSError, ValueError): return False
    return isinstance(data, dict) and data.get(key) in SWITCH_MODES


def install_switches(paths: InstallPaths, choices: dict[str, str], ask=None) -> dict[str, str]:
    """#260: set each Codex guest type's switch at install. A stored switch is never overwritten. `choices` (from
    --guest-type) wins; otherwise `ask(nick)` answers on a TTY; otherwise INSTALL_SWITCH_DEFAULT. Returns what it wrote."""
    written = {}
    for nick in CODEX_NICKS:
        if switch_stored(paths, nick): continue
        mode = choices.get(nick) or (ask(nick) if ask else None)
        mode = mode if mode in SWITCH_MODES else INSTALL_SWITCH_DEFAULT
        write_switch(paths, nick, mode)
        written[nick] = mode
    return written


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, RecursionError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh: fh.write(json.dumps(data, indent=1) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError): os.unlink(tmp)
        raise


def record_daily_limit(paths: InstallPaths, provider: str, reset_epoch: float, now: float) -> None:
    data = _read_json(paths.state / DAILY_FILE)
    data[provider] = {"reset_epoch": reset_epoch, "at_epoch": now}
    _write_json(paths.state / DAILY_FILE, data)


def daily_limit(paths: InstallPaths, provider: str, now: float | None = None) -> float | None:
    record = _read_json(paths.state / DAILY_FILE).get(provider)
    reset = record.get("reset_epoch") if isinstance(record, dict) else None
    return reset if isinstance(reset, (int, float)) and reset > (time.time() if now is None else now) else None


def _utc_iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def _real(p: str | Path) -> str: return os.path.realpath(os.path.expanduser(str(p)))


def _same_dir(a: str, b: str) -> bool:
    """True when two paths name the same existing directory: equal realpaths, else `os.path.samefile` (a case-insensitive
    filesystem keeps one directory under two spellings, and realpath does not fold the case). Never true for a missing path."""
    if a == b: return True
    try: return os.path.isdir(a) and os.path.isdir(b) and os.path.samefile(a, b)
    except OSError: return False


def _canon(p: str | Path) -> str:
    """The realpath with each component spelled as the directory lists it (the on-disk case)."""
    out = _real(p)
    drive, tail = os.path.splitdrive(out)
    parts = tail.split(os.sep)
    cur = drive + os.sep
    for part in parts[1:]:
        if part == "": continue
        try:
            hit = part if part in os.listdir(cur) else next((n for n in os.listdir(cur) if n.casefold() == part.casefold() and _same_dir(os.path.join(cur, n), os.path.join(cur, part))), part)
        except OSError:
            hit = part
        cur = os.path.join(cur, hit)
    return cur


def read_default(paths: InstallPaths, provider: str) -> str:
    value = _read_json(paths.state / DEFAULTS_FILE).get(provider)
    return value if value in DEFAULT_SCOPES else "ask"


def write_default(paths: InstallPaths, provider: str, scope: str) -> None:
    if provider not in FREE_PROVIDERS or scope not in DEFAULT_SCOPES:
        raise ValueError("invalid free provider or authorization scope")
    data = _read_json(paths.state / DEFAULTS_FILE)
    data[provider] = scope
    _write_json(paths.state / DEFAULTS_FILE, data)


DAMAGED = "records-damaged"


def _unique_keys(pairs: list) -> dict:
    out = dict(pairs)
    if len(out) != len(pairs): raise ValueError("duplicate key")
    return out


def _bad_row(row) -> bool:
    """True for a row that cannot be trusted: not a record, or one with a deny that could never match. An old allow
    row for a dropped provider is fine: it grants nothing to anyone."""
    if not (isinstance(row, dict) and isinstance(row.get("workspace"), str) and isinstance(row.get("provider"), str)):
        return True
    if any(k != "deny" and k.strip().casefold() == "deny" for k in row): return True
    if not _denies(row): return False
    return row["provider"] not in GRANT_PROVIDERS or "\0" in row["workspace"] or not os.path.isabs(row["workspace"])


def _load_rows(paths: InstallPaths) -> tuple[list[dict] | None, int | None]:
    """(records, None), or (None, bad row number or None) when the file is damaged. No record file is ([], None). A
    damaged file may hold a deny, so it grants nothing and no writer replaces it."""
    path = paths.state / ALLOW_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_keys)
    except FileNotFoundError:
        return (None, None) if os.path.islink(path) else ([], None)
    except (OSError, ValueError, RecursionError):
        return None, None
    rows = data.get("records") if isinstance(data, dict) else None
    if not isinstance(rows, list): return None, None
    for number, row in enumerate(rows, 1):
        if _bad_row(row): return None, number
    return rows, None


def _allow_rows(paths: InstallPaths) -> list[dict] | None:
    return _load_rows(paths)[0]


def damaged_text(paths: InstallPaths) -> str:
    """What to tell the operator about a damaged record file."""
    number = _load_rows(paths)[1]
    where = f" (row {number})" if number else ""
    return (f"{DAMAGED}: {paths.state / ALLOW_FILE}{where} cannot be read as workspace records; repair it. "
            "Removing it drops every deny, so then record each deny again")


_LOCK_WAIT_S = 10.0  # Windows: how long a write waits for the other writer before it gives up


@contextlib.contextmanager
def _records_lock(paths: InstallPaths):
    """One writer at a time for the read-change-write of the record file: flock, or on Windows a lock on the first byte
    of the lock file. Without the lock nothing is written: RuntimeError."""
    paths.state.mkdir(parents=True, exist_ok=True)
    path = paths.state / (ALLOW_FILE + ".lock")
    try:
        import fcntl
    except ImportError:
        with _msvcrt_lock(path):
            yield
        return
    with open(path, "a", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)  # released when the file closes
        yield


@contextlib.contextmanager
def _msvcrt_lock(path: Path):
    try:
        import msvcrt
    except ImportError:
        raise RuntimeError("this system has no file lock, so nothing was written") from None
    with open(path, "a+b") as fh:
        deadline = time.monotonic() + _LOCK_WAIT_S
        while True:
            fh.seek(0)
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"another write holds {path}, so nothing was written; try again") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def _put_record(paths: InstallPaths, record: dict) -> None:
    """Replace the record for this workspace and provider."""
    with _records_lock(paths):
        rows = _allow_rows(paths)
        if rows is None: raise ValueError(damaged_text(paths))
        kept = [r for r in rows if not (_same_dir(r["workspace"], record["workspace"]) and r["provider"] == record["provider"])]
        _write_json(paths.state / ALLOW_FILE, {"records": [*kept, record]})


def _denies(record: dict) -> bool:
    """A record with a `deny` key grants only when the value is JSON false."""
    return "deny" in record and record["deny"] is not False


def deny(paths: InstallPaths, provider: str, workspace: str) -> dict:
    if provider not in GRANT_PROVIDERS: raise ValueError(f"invalid free provider: {provider!r}")
    ws = _canon(workspace)
    if not Path(ws).is_dir(): raise ValueError(f"workspace is not a directory: {workspace}")
    record = {"workspace": ws, "provider": provider, "deny": True}
    _put_record(paths, record)
    return record


# Workspace authorization (D76, data-model WorkspaceAuthorization).
def allow(paths: InstallPaths, provider: str, workspace: str, write_dirs: list[str] | None = None, note: str = "") -> dict:
    if provider not in GRANT_PROVIDERS: raise ValueError(f"authorization is for one of {', '.join(GRANT_PROVIDERS)}: {provider!r}")
    if provider == ANTIGRAVITY and write_dirs: raise ValueError("--write-dir does not apply to antigravity: the host's permission checks bound its tools")
    ws = _canon(os.path.expanduser(workspace))
    if not Path(ws).is_dir(): raise ValueError(f"workspace is not a directory: {workspace}")
    dirs = [_canon(d if os.path.isabs(d) else os.path.join(ws, d)) for d in (write_dirs or [".scratch"])]
    record = {"workspace": ws, "provider": provider, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "write_dirs": dirs, "note": note}
    if provider == ANTIGRAVITY: del record["write_dirs"]
    _put_record(paths, record)
    return record


def _covering_records(rows: list[dict], provider: str, cwd: str) -> list[dict]:
    """The record covering cwd (the workspace itself or a directory inside it), or None. A directory counts when it is the
    same existing directory under another spelling (case, symlink). The record's write_dirs also come back spelled under
    cwd's own spelling, since the mod compares paths as text."""
    here = _real(cwd)
    spelled = os.path.abspath(os.path.expanduser(str(cwd)))
    matches = []
    for r in rows:
        if r["provider"] != provider: continue
        ws = r["workspace"]
        anc = here
        while True:  # some ancestor of cwd (cwd included) is the workspace directory, under whatever spelling
            if _same_dir(anc, ws):
                matches.append(_respelled(r, ws, spelled, here, anc)); break
            up = os.path.dirname(anc)
            if up == anc: break
            anc = up
    return matches


def authorization(paths: InstallPaths, provider: str, cwd: str) -> dict | None:
    records = _covering_records(_allow_rows(paths) or [], provider, cwd)
    if any(_denies(r) for r in records): return None
    return next(iter(records), None)


def effective_authorization(paths: InstallPaths, provider: str, cwd: str) -> tuple[dict | None, str]:
    rows = _allow_rows(paths)
    if rows is None: return None, DAMAGED
    records = _covering_records(rows, provider, cwd)
    if any(_denies(r) for r in records): return None, "workspace-deny"
    if records: return records[0], "workspace-record"
    scope = read_default(paths, provider) if provider in FREE_PROVIDERS else "ask"
    if scope == "all":
        ws = _canon(cwd)
        return {"workspace": ws, "provider": provider, "write_dirs": [os.path.join(ws, ".scratch")], "source": "install-default"}, "install-default"
    return None, scope


def _respelled(record: dict, ws: str, spelled: str, here: str, anc: str) -> dict:
    """The record plus its write dirs under the spelling of cwd. `anc` is the realpath ancestor of cwd that is the workspace."""
    depth = len([x for x in os.path.relpath(here, anc).split(os.sep) if x not in ("", ".")]) if here != anc else 0
    root = spelled
    for _ in range(depth): root = os.path.dirname(root)
    dirs = record.get("write_dirs")
    ok = isinstance(dirs, list) and all(isinstance(d, str) and "\0" not in d and os.path.isabs(d) for d in dirs)
    dirs = list(dirs) if ok else []
    if not _same_dir(root, ws): return {**record, "write_dirs": dirs}  # symlinks changed the depth: add nothing
    for d in list(dirs):
        rel = os.path.relpath(d, ws)
        if not rel.startswith(".."):
            alt = os.path.normpath(os.path.join(root, rel))
            if alt not in dirs: dirs.append(alt)
    return {**record, "write_dirs": dirs}


def needs_authorization(nick: str, provider: str, cwd: str, scope: str | None = None,
                        paths: InstallPaths | None = None) -> dict:
    ws = _canon(cwd)
    result = {"status": "needs-authorization", "model": nick, "provider": provider, "workspace": ws, "sends": SENDS,
            "write_dirs": [os.path.join(ws, ".scratch")],
            "allow": f"agents-inc native allow {provider} --workspace {ws}"}
    if provider == ANTIGRAVITY:
        result.update(sends=ANTIGRAVITY_SENDS, write_dirs=[],
                      allow=f"agents-inc native allow {provider} --workspace {shlex.quote(ws)}")
    if scope == "none": result["machine_default"] = "none"
    if scope == "workspace-deny": result["denied"] = True
    if scope == DAMAGED:
        del result["allow"]  # the allow command refuses a damaged file
        result.update(denied=True, reason=DAMAGED,
                      repair=damaged_text(paths) if paths else f"{DAMAGED}: repair the record file, then record each deny again")
    return result


# Probe cache (T026 writes it; status only reads it).
def probe_record(paths: InstallPaths, nick: str) -> dict | None:
    rec = _read_json(paths.state / PROBE_FILE).get(nick)
    return rec if isinstance(rec, dict) else None


def probe_state(paths: InstallPaths, nick: str, now: float | None = None) -> tuple[str, str]:
    rec = probe_record(paths, nick)
    if rec is None: return "none", "no probe yet (agents-inc models probe)"
    at = rec.get("at_epoch")
    if not isinstance(at, (int, float)) or (now if now is not None else time.time()) - at >= PROBE_TTL_S:
        return "stale", "probe older than 7 days (agents-inc models probe)"
    result = rec.get("result")
    if result == "pass": return "pass", "probe passed"
    if result in ("unavailable", "quota-paused"):
        why = " ".join(str(rec.get("reason", "")).split())
        if len(why) > 160: why = why[:157] + "..."
        return result, f"probe {result}: {why}; retry with agents-inc models probe {nick}".replace(": ;", ";")
    return "fail", f"probe fail: {rec.get('reason', '')}".rstrip(": ")


def status_one(paths: InstallPaths, nick: str, cwd: str = ".") -> dict:
    entry = model(nick)
    if nick == "luna":
        report = luna_native.status(paths)
        return {**report, "nickname": nick, "provider": "codex", "kind": "thread"}
    if entry["provider"] == "codex": return codex_status(paths, nick)
    if entry["provider"] == ANTIGRAVITY: return antigravity_status(paths, nick, cwd)
    switch = read_switch(paths, nick)
    has_key = native_http.read_key(paths.home, entry["provider"]) is not None
    probe, probe_reason = probe_state(paths, nick)
    record, auth_source = effective_authorization(paths, entry["provider"], cwd)
    authorized = record is not None
    # fail (answered, no tool protocol) means chat only: offered with no tools. none, stale, unavailable, quota-paused stay not offered.
    chat_only = probe == "fail"
    if switch == "off": reason = f"switched off (agents-inc native on {nick})"
    elif not has_key: reason = f"no {entry['provider']} key (WB_NATIVE_KEY_MISSING; checked {', '.join(native_http.key_places(entry['provider']))})"
    elif probe == "fail": reason = f"chat only, no tools ({probe_reason})"
    elif probe != "pass": reason = probe_reason
    elif authorized:
        reset = daily_limit(paths, entry["provider"])
        if reset is not None: reason = f"free daily limit spent; resets {_utc_iso(reset)}"
        else: reason = "ready (install default all)" if auth_source == "install-default" else "ready (workspace record)"
    elif auth_source == DAMAGED: reason = damaged_text(paths)
    else: reason = f"needs workspace allow: operator runs `agents-inc native allow {entry['provider']} --workspace {_canon(cwd)}`"
    if auth_source == "install-default" and "install default all" not in reason: reason += "; install default all"
    elif auth_source == "workspace-record" and "workspace record" not in reason: reason += "; workspace record"
    reason += f"; machine default {read_default(paths, entry['provider'])}"
    return {"nickname": nick, "provider": entry["provider"], "slug": entry["slug"], "kind": "stateless",
            "offered": switch == "on" and has_key and (probe == "pass" or chat_only), "reason": reason,
            "needs_allow": not authorized, "switch": switch, "auth_source": auth_source,
            "machine_default": read_default(paths, entry["provider"]),
            "key": "present" if has_key else "missing", "probe": probe, "authorized": authorized,
            "tools": probe == "pass", "write_dirs": list(record.get("write_dirs") or []) if record else [],
            "max_input_chars": entry.get("max_input_chars")}


def codex_slug(paths: InstallPaths, nick: str) -> str:
    return load_model_map(roster=paths.roster, env={"HOME": str(paths.home)})[nick]


def codex_status(paths: InstallPaths, nick: str) -> dict:
    """sol, terra, astra: luna's readiness checks (files only) under the nickname's own switch and roster slug."""
    slug = codex_slug(paths, nick)
    switch, codex, catalog = read_switch(paths, nick), luna_native.codex_state(paths), luna_native.catalog_state(paths, slug)
    if switch == "off": reason = f"switched off (agents-inc native on {nick})"
    elif codex != "ready": reason = f"Codex {codex}"
    else: reason = "ready" if catalog == "ok" else "ready; model catalog missing, steps fail until Codex has cached the model"
    return {"nickname": nick, "provider": "codex", "kind": "thread", "slug": slug, "offered": switch == "on" and codex == "ready",
            "reason": reason, "switch": switch, "codex": codex, "catalog": catalog}


def antigravity_status(paths: InstallPaths, nick: str, cwd: str = ".") -> dict:
    """Offered when agy is on PATH, the switch is on and the workspace holds an allow record. Files only: no child
    process and no provider request; the sign-in and quota are checked at each step."""
    entry = model(nick)
    switch, installed = read_switch(paths, nick), shutil.which("agy") is not None
    windows, found = antigravity.unsupported_platform(), antigravity.configured_extensions(paths.home)
    record, source = effective_authorization(paths, ANTIGRAVITY, cwd)
    if switch == "off": reason = f"switched off (agents-inc native on {nick})"
    elif windows: reason = "not offered on Windows"
    elif not installed: reason = "Antigravity agy is not installed"
    elif found: reason = f"agy has {found}"
    elif source == DAMAGED: reason = damaged_text(paths)
    elif source == "workspace-deny": reason = "denied for this workspace"
    elif record is None: reason = f"needs workspace allow: operator runs `agents-inc native allow {ANTIGRAVITY} --workspace {shlex.quote(_canon(cwd))}`"
    else: reason = "ready (workspace record)"
    return {"nickname": nick, "provider": ANTIGRAVITY, "slug": entry["slug"], "kind": "stateless",
            "offered": switch == "on" and not windows and installed and not found and record is not None, "reason": reason, "switch": switch,
            "needs_allow": record is None, "authorized": record is not None, "auth_source": source, "tools": True,
            "max_input_chars": entry["max_input_chars"]}


def status_all(paths: InstallPaths, cwd: str = ".") -> dict:
    # legacy_routes: the mod registers the relay type and mcp__agents-inc__run only when it is true (FR-016).
    from .hook import legacy_routes
    # claude_rungs: the plain Claude subagent types the mod registers (issue #197); not guest models, so not in `models`.
    return {"models": [status_one(paths, nick, cwd) for nick in NATIVE_MODELS], "legacy_routes": legacy_routes(paths),
            "claude_rungs": native_names.claude_rungs()}


def doctor_lines(paths: InstallPaths) -> list[str]:
    """One line per free guest agent model: offered, or why not (US2 scenario 3)."""
    out = []
    for nick in NATIVE_MODELS:
        if nick == "luna": continue
        s = status_one(paths, nick)
        out.append(f"{nick} type: {'ready' if s['offered'] else 'not offered'} ({s['reason']})")
    return out


def write_refused_run(nick: str, cwd: str, ask: dict) -> Path | None:
    """#177: a refused begin leaves a failed run record (run.json, outcome red) where a dispatch run writes its own
    (dispatch.default_parent), so the pane settles the row to failed with the refusal text. Best effort."""
    from . import dispatch
    try:
        run_id = dispatch.new_run_id(nick)
        folder = dispatch.default_parent(Path(cwd)) / run_id
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        next_step = ask["repair"] if ask.get("reason") == DAMAGED else f"Authorize: {ask['allow']}"
        reason = (f"needs-authorization: {ask['provider']} is not authorized for {ask['workspace']}. Nothing was sent. "
                  f"{next_step}")
        dispatch._write_json(folder / "run.json", {"run_id": run_id, "model": nick, "kind": "native", "cwd": ask["workspace"],
                                                   "outcome": "red", "reason": reason})
        return folder
    except (OSError, ValueError, KeyError):
        return None


def begin(paths, nick, session, agent, cwd, task) -> tuple[int, dict]:
    entry = model(nick)
    if nick == "luna": return 0, luna_native.begin(paths, session, agent, cwd, task)
    if entry["provider"] == "codex":  # D69: the Codex CLI login is the authorization; no workspace record
        return 0, luna_native.begin(paths, session, agent, cwd, task, slug=codex_slug(paths, nick), source="native-codex",
                                    root=f"native-runs/{nick}", nickname=nick)
    record, source = effective_authorization(paths, entry["provider"], cwd)
    if record is None:
        ask = needs_authorization(nick, entry["provider"], cwd, source, paths)
        write_refused_run(nick, cwd, ask)
        return 3, ask
    result = luna_native.begin(paths, session, agent, cwd, task, slug=entry["slug"], source=f"native-{entry['provider']}",
                               root=f"native-runs/{nick}", provider=entry["provider"], nickname=nick)
    return 0, {**result, "write_dirs": list(record.get("write_dirs") or [])}


def end(paths, nick, session, agent, outcome, cwd, usage) -> dict:
    entry = model(nick)
    if nick == "luna": return luna_native.end(paths, session, agent, outcome, cwd, usage)
    if entry["provider"] == "codex":
        return luna_native.end(paths, session, agent, outcome, cwd, usage, source="native-codex", root=f"native-runs/{nick}")
    return luna_native.end(paths, session, agent, outcome, cwd, usage, source=f"native-{entry['provider']}",
                           root=f"native-runs/{nick}")


STEP_TIMEOUT_S = 60.0
ANTIGRAVITY_TIMEOUT_S = 300.0
STEP_RETRIES = 3  # rate-limit retries inside one step (waits 2, 5, 12 s; native_http.RETRY_WAITS)


DEBUG_PROMPT_ENV = "AGENTS_INC_NATIVE_DEBUG_PROMPT"


def _dump_prompt(paths, nick, prompt, session, agent, env) -> None:
    """Debug aid: with AGENTS_INC_NATIVE_DEBUG_PROMPT=1, write the first prompt of a run to step0-prompt.txt (mode 0600)
    in the agent's run directory. The prompt holds no key (the key is only a request header). Best effort."""
    if env.get(DEBUG_PROMPT_ENV) != "1": return
    try:
        folder = luna_native._run_dir(paths, session, agent, f"native-runs/{nick}") if session and agent else paths.state / "native-debug"
        target = folder / "step0-prompt.txt"
        if target.exists(): return
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh: fh.write(prompt)
    except (OSError, ValueError):
        return


def step(paths: InstallPaths, nick: str, cwd: str, prompt: str, timeout: float | None, out=None, err=None,
         env: dict | None = None, session: str | None = None, agent: str | None = None, effort: str | None = None) -> int:
    """T024: one stateless step. Prompt from the caller (stdin), reply text on stdout, progress lines on stderr. With
    session and agent, one `step` row goes to the agent's run directory events.jsonl (FR-015; no prompt, no reply)."""
    out, err = out or sys.stdout, err or sys.stderr
    seen: dict = {}
    _dump_prompt(paths, nick, prompt, session, agent, os.environ if env is None else env)
    code = _step(paths, nick, cwd, prompt, timeout, out, err, env, seen, effort)
    if session and agent:
        try:
            folder = luna_native._run_dir(paths, session, agent, f"native-runs/{nick}")
        except ValueError:
            return code
        luna_native.append_event(folder, {"type": "step", "model": nick, "exit": code, "usage": seen.get("usage")})
    return code


def _step(paths, nick, cwd, prompt, timeout, out, err, env, seen: dict, effort: str | None = None) -> int:
    try:
        entry = model(nick)
    except ValueError as exc:
        err.write(f"agents-inc native step: WB_NATIVE_UNKNOWN_MODEL: {exc}\n"); return native_http.EXIT_NOT_OFFERED
    provider = entry["provider"]
    if provider == "codex":
        err.write(f"agents-inc native step: {nick} is a thread model; it runs through agents-inc run\n"); return native_http.EXIT_USAGE
    record, source = effective_authorization(paths, provider, cwd)
    if record is None:
        err.write(f"agents-inc native step: {NEEDS_AUTH}: {json.dumps(needs_authorization(nick, provider, cwd, source, paths))}\n")
        return native_http.EXIT_NOT_OFFERED
    if provider == ANTIGRAVITY:
        return _antigravity_step(entry, prompt, timeout, effort or ANTIGRAVITY_EFFORT, out, err, seen)
    if provider == "openrouter":
        reset = daily_limit(paths, provider)
        if reset is not None:
            err.write(f"agents-inc native step: openrouter free daily limit spent: hit a usage or rate limit; resets {_utc_iso(reset)} (X-RateLimit-Reset); nothing was sent\n")
            return native_http.EXIT_QUOTA
    key = native_http.read_key(paths.home, provider)
    try:
        if len(prompt) > entry["max_input_chars"]:
            raise native_http.StepError(native_http.EXIT_USAGE, f"WB_NATIVE_CONTEXT_OVER: context over {entry['max_input_chars']} chars (prompt {len(prompt)} chars); not sent")
        if key is None:
            raise native_http.StepError(native_http.EXIT_NOT_OFFERED, f"WB_NATIVE_KEY_MISSING: no {provider} key (checked {', '.join(native_http.key_places(provider))})")
        native_http.progress(err, "record", {"model": nick, "slug": entry["slug"], "provider": provider})
        native_http.progress(err, "event", {"kind": "status", "text": f"{nick}: request sent to {entry['slug']}"})
        def on_retry(n, of, wait, hdrs=None):
            shown = f" [{native_http.header_text(hdrs)}]" if hdrs else ""
            native_http.progress(err, "event", {"kind": "status", "text": f"{nick}: rate limited, waiting {wait:g} s (retry {n} of {of}){shown}"})
        stats: dict = {}
        policy = native_http.live_policy(provider, os.environ if env is None else env, STEP_RETRIES, paths.state)
        text, usage = native_http.ask(provider, entry["slug"], prompt, key, max_chars=entry["max_input_chars"],
                                      timeout=timeout or STEP_TIMEOUT_S, env=env, stats=stats, on_retry=on_retry, **policy)
        if stats.get("retries"): err.write(f"agents-inc native step: {nick} succeeded after {stats['retries']} retries\n")
    except native_http.StepError as exc:
        if provider == "openrouter" and exc.code == native_http.EXIT_QUOTA and getattr(exc, "exhausted", False):
            now = time.time()
            wait = native_http.header_wait(exc.headers, now)
            reset = now + wait if wait is not None else (int(now // 86400) + 1) * 86400
            record_daily_limit(paths, provider, reset, now)
        err.write(f"agents-inc native step: {native_http.scrub(exc.text, key)}\n")
        return exc.code
    native_http.progress(err, "usage", usage)
    seen["usage"] = usage
    out.write(native_http.scrub(text, key))
    out.flush()
    return 0


def _antigravity_step(entry: dict, prompt: str, timeout: float | None, effort: str, out, err, seen: dict) -> int:
    nick, slug = entry["nickname"], f"{entry['slug']}-{effort}"
    native_http.progress(err, "record", {"model": nick, "slug": slug, "provider": ANTIGRAVITY})
    native_http.progress(err, "event", {"kind": "status", "text": f"{nick}: request sent to {slug}"})
    try:
        text, raw = antigravity.host_step(slug, prompt, timeout or ANTIGRAVITY_TIMEOUT_S)
    except antigravity.DelegateError as exc:
        hint = " (hit a usage or rate limit)" if exc.code == native_http.EXIT_QUOTA else ""
        err.write(f"agents-inc native step: {exc}{hint}\n")
        return exc.code
    # agy counts cached input apart from input_tokens; the loop wants the total with the cached share beside it.
    cached = raw.get("cache_read_tokens") or 0
    usage = {"input_tokens": (raw.get("input_tokens") or 0) + cached, "cached_input_tokens": cached,
             "output_tokens": raw.get("output_tokens") or 0}
    native_http.progress(err, "usage", usage)
    seen["usage"] = usage
    out.write(text)
    out.flush()
    return 0


def run_cli(paths: InstallPaths, args) -> int:
    verb = args.verb
    try:
        if verb in SWITCH_MODES:
            target = args.target or args.model
            if not target: raise ValueError(f"native {verb} needs a nickname or all")
            for nick in (NATIVE_MODELS if target == "all" else [model(target)["nickname"]]):
                write_switch(paths, nick, verb)
                print(f"{nick} type: {verb} ({NEW_SESSIONS_NOTE})")
            return 0
        if verb == "default":
            provider = args.target or args.provider
            if provider is None:
                if args.scope: raise ValueError("native default needs a provider")
                print(json.dumps({p: read_default(paths, p) for p in FREE_PROVIDERS}))
            else:
                write_default(paths, provider, args.scope)
            return 0
        if verb == "deny":
            provider = args.target or args.provider
            if not provider: raise ValueError("native deny needs a provider")
            print(json.dumps(deny(paths, provider, args.workspace or args.cwd)))
            return 0
        if verb == "allow":
            provider = args.target or args.provider
            if not provider: raise ValueError("native allow needs a provider")
            print(json.dumps(allow(paths, provider, args.workspace or args.cwd, args.write_dir)))
            return 0
        nick = args.model or (nick_for_provider(args.provider) if args.provider else None)
        if verb == "no-verdict":
            if nick is None or not args.session: raise ValueError("native no-verdict needs --model and --session")
            print(json.dumps(no_verdict.record(paths, nick, args.tool or "", args.session)))
            return 0
        if verb == "gate":
            if nick is None: raise ValueError("native gate needs --model")
            print(json.dumps(no_verdict.gate(paths, nick, args.bash, args.session)))
            return 0
        if verb == "status":
            if nick is None:
                report = status_all(paths, args.cwd)
                if args.json: print(json.dumps(report))
                else:
                    for m in report["models"]: print(f"{m['nickname']}: {'offered' if m['offered'] else 'not offered'} ({m['reason']})")
                    if args.session: print(no_verdict.status_line(paths, args.session))
                return 0
            if nick == "luna" and not args.json: return luna_native.run(paths, "status", False)
            report = status_one(paths, nick, args.cwd)
            print(json.dumps(report) if args.json else f"offered: {'yes' if report['offered'] else 'no'} ({report['reason']})")
            return 0
        if nick is None: raise ValueError(f"native {verb} needs --model or --provider")
        if verb == "step":
            return step(paths, nick, args.cwd, sys.stdin.read(), args.timeout, session=args.session, agent=args.agent, effort=args.effort)
        if not args.session or not args.agent: raise ValueError(f"native {verb} needs --session and --agent")
        if verb == "begin":
            code, result = begin(paths, nick, args.session, args.agent, args.cwd, args.task)
            print(json.dumps(result))
            return code
        if not args.outcome: raise ValueError("native end needs --outcome")
        parsed = json.loads(args.usage) if args.usage else {}
        if not isinstance(parsed, dict): raise ValueError("--usage must be a JSON object")
        print(json.dumps(end(paths, nick, args.session, args.agent, args.outcome, args.cwd, parsed)))
        return 0
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"agents-inc native {verb}: {exc}", file=sys.stderr)
        return 2
