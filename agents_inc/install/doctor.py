"""Offline installer verification; live probing is deliberately opt-in."""
from __future__ import annotations
from dataclasses import dataclass, replace
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from . import catalog, discovery
from .. import datafiles
import time
from .bundle import stage_bundle, verify_bundle
from . import source_git
from .host_wiring import AT_ROUTE, wiring_problems
from .paths import InstallPaths, codex_home
from .receipt import InstallReceipt
from .runtime import MODEL_ALIASES, build_codex_argv, is_temp_or_shim_path

PROBE_TIMEOUT = 2.0
OUT_OF_TIME = "ran out of time at session start"
NOT_RUN = "not run at session start"
GIT_FAILED = "git could not compare the recorded source checkout"

@dataclass(frozen=True)
class DoctorItem:
    """Spec 042 FR-017: one doctor item. tested: now | record (read from a stored file, `age` seconds old) | not-tested.
    result: pass | fail | could-not-test | warn."""
    name: str
    required: bool
    tested: str
    result: str
    detail: str = ""
    age: float | None = None
    def as_dict(self): return {"name": self.name, "required": self.required, "tested": self.tested, "result": self.result,
                               "detail": self.detail, "age": self.age}

@dataclass(frozen=True)
class DoctorReport:
    ready: bool
    codes: tuple[str, ...]
    live: dict | None = None
    warnings: tuple[str, ...] = ()  # non-fatal; never affects `ready` or the CLI exit code
    items: tuple[DoctorItem, ...] = ()
    @property
    def untested(self) -> tuple[str, ...]:
        """Names of required items that were not tested now and passed."""
        return tuple(i.name for i in self.items if i.required and not (i.tested == "now" and i.result == "pass"))
    def as_dict(self): return {"ready": self.ready, "codes": list(self.codes), "live": self.live, "warnings": list(self.warnings),
                               "items": [i.as_dict() for i in self.items]}

def format_age(seconds: float) -> str:
    """FR-030: `age <n><unit>`, one unit (s, m, h, d), the largest whole unit."""
    n = max(0, int(seconds))
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if n >= size: return f"age {n // size}{unit}"
    return f"age {n}s"

def item_line(item: DoctorItem) -> str:
    """`<name>: <result> (<tested>)`; a stored value or an untested item says so (FR-017, FR-030)."""
    line = f"{item.name}: {item.result} ({item.tested})"
    if item.tested == "record":
        line += f" - not verified now, {format_age(item.age or 0)}"
    if item.detail: line += f" - {item.detail}"
    return line

def item_lines(report: DoctorReport) -> list[str]:
    return [item_line(i) for i in report.items]

def dispatch_path_probe(env=None, timeout: float = PROBE_TIMEOUT) -> bool:
    """Spec 042 FR-019: can this process reach the model provider? An HTTP CONNECT through HTTPS_PROXY when one is set,
    else a TCP connect to api.anthropic.com:443. No request is sent to the API, so no paid usage or quota."""
    from .dispatch import PROBE_HOST, api_reachable  # lazy: dispatch is heavy
    env = os.environ if env is None else env
    if env.get("HTTPS_PROXY") or env.get("https_proxy"): return api_reachable(env, timeout=timeout)
    try:
        with socket.create_connection((PROBE_HOST, 443), timeout=timeout): return True
    except OSError: return False

def dispatch_child_probe(runner=subprocess.run, env=None):
    """Probe from a child with the same filtered environment as a Claude Worker."""
    from .dispatch import worker_env
    probe = """import json, os, socket
from agents_inc.install.dispatch import api_reachable
out = {}
for host in ('api.anthropic.com', 'api.github.com'):
    if os.environ.get('HTTPS_PROXY') or os.environ.get('https_proxy'):
        out[host] = api_reachable(timeout=3, target=host)
    else:
        try:
            with socket.create_connection((host, 443), timeout=3): out[host] = True
        except OSError: out[host] = False
print(json.dumps(out))
"""
    # The child may start outside the checkout; give it the importable package root explicitly.
    child_env = worker_env(sys.executable, os.environ if env is None else env)
    child_env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
    try:
        result = runner([sys.executable, "-c", probe], text=True, capture_output=True, env=child_env, check=False, timeout=8)
        data = json.loads(result.stdout)
        if result.returncode != 0 or not isinstance(data, dict) or any(type(data.get(h)) is not bool for h in ("api.anthropic.com", "api.github.com")): return None
        return data
    except (OSError, ValueError, TypeError, subprocess.SubprocessError): return None

def _hook_drift(paths: InstallPaths) -> list[str]:
    """Warn when the installed at_route hook differs from the source checkout it came from."""
    installed = paths.current / AT_ROUTE
    try:
        if not installed.is_file(): return []  # release ships no hook: nothing to drift
        record = paths.state / "source-checkout"
        text = record.read_text(encoding="utf-8").strip() if record.is_file() else None
        if text == "packaged": source = datafiles.repo_file(AT_ROUTE)  # pip install: compare with the packaged hook
        else: source = Path(text) / AT_ROUTE if text else None
        if source is None or not source.is_file(): return ["WB_HOOK_DRIFT_UNCHECKED"]
        return ["WB_HOOK_DRIFT"] if source.read_bytes() != installed.read_bytes() else []
    except OSError: return ["WB_HOOK_DRIFT_UNCHECKED"]

def _catalog_warnings(models: list[dict] | None, trust: str | None, written: str | None, installed: str | None,
                      update: str, aliases: dict[str, str] | None = None) -> list[str]:
    """Spec 047 (D52.1): catalog verdicts (MODEL_DRIFT, PIN_NOT_IN_CATALOG) only from a catalog whose client_version
    matches the installed codex. trust None (session start without a fresh record): nothing. foreign or unknown: one
    line saying the catalog was not checked and why. match with an unreadable model list (None): not checked; a
    well-formed empty list: every pin is missing."""
    aliases = MODEL_ALIASES if aliases is None else aliases
    if trust is None:
        return []
    if trust == "foreign":
        return [f"CODEX_CATALOG_FOREIGN: models_cache.json written by codex {written}, installed {installed}; "
                f"model drift and pins not checked. Update the CLI first: {update}; then `codex debug models` refreshes the catalog"]
    if trust != "match":
        why = "models_cache.json has no client_version" if not written else "installed codex version not known"
        return [f"CODEX_CATALOG_UNCHECKED: catalog version unknown ({why}); model drift and pins not checked"]
    if models is None:
        return [f"CODEX_CATALOG_UNCHECKED: models_cache.json from codex {written} has no readable model list; "
                f"model drift and pins not checked; `codex debug models` refreshes the catalog"]
    out = []
    for alias, slug in aliases.items():
        status = catalog.pin_status(slug, models)
        if status == "missing":
            out.append(f"PIN_NOT_IN_CATALOG {alias}: {slug} (codex {installed}): pin absent or unusable in the matching "
                       f"local catalog; runtime availability not verified. "
                       f"Update the CLI ({update}) or run agents-inc models bump {alias} <listed slug>")
        elif status == "drift":
            out.append(f"MODEL_DRIFT {alias}: pinned {slug}, newest {catalog.drift(slug, models)}")
    return out


def _version_item(recs: dict, now: float) -> DoctorItem:
    """Spec 047 FR-005 (G3, H4): what the host CLI version check really did."""
    if not recs:
        return DoctorItem("host-cli-version", False, "not-tested", "could-not-test", "no host CLI found")
    bad = [f"{n} ({r.get('error') or 'no answer'})" for n, r in recs.items() if not (r.get("installed") and r.get("latest"))]
    if bad:
        return DoctorItem("host-cli-version", False, "not-tested", "could-not-test", "could-not-check: " + ", ".join(bad))
    if all(r.get("reused") for r in recs.values()):
        oldest = min(r["checked_at"] for r in recs.values())
        return DoctorItem("host-cli-version", False, "record", "pass", "latest versions from the stored lookup", age=now - oldest)
    return DoctorItem("host-cli-version", False, "now", "pass")


def cli_warnings(paths: InstallPaths, models: list[dict] | None = None, catalog_path: Path | None = None,
                 live: bool = False, fetch=None, path: str | None = None, now: float | None = None,
                 items: list | None = None, codex_installed: bool | None = None) -> list[str]:
    """Spec 047 FR-005 (D52.1). live (doctor, repair): run `--version` per CLI and look up the latest version, each
    lookup (successful or failed) reused for 24 h; record both. Not live (session start, or the opt-out): read only the
    record and stats the recorded binary; no process, no socket. The recorded installed version is trusted at any age
    while the binary's path, mtime and size are unchanged; a changed binary gives one run-doctor line and no verdict;
    no record gives nothing. Registry answers older than 24 h are not shown."""
    from . import host_cli
    now = time.time() if now is None else now
    if live and host_cli.opted_out():
        live = False  # D52.1 opt-out: no `--version` process, no registry request; the record only
    cache_file = catalog_path or catalog.cache_path({**os.environ, "HOME": str(paths.home)})
    if models is None: models = catalog.load(cache_file)  # None: missing or unreadable
    lines = []
    if live:
        recs = host_cli.refresh(paths.state, now, fetch=fetch or host_cli._fetch, path=path)
        if items is not None: items.append(_version_item(recs, now))
        for name, rec in recs.items():
            if not (rec.get("installed") and rec.get("latest")):
                lines.append(f"HOST_CLI_VERSION {name}: could-not-check ({rec.get('error') or 'no answer'})")
    else:
        recs = host_cli.cached(paths.state, now, path=path)  # file read, which, realpath, os.stat only (K1, L1)
        stale = [n for n, r in recs.items() if r.get("stale")]
        for name in stale:
            del recs[name]
            lines.append(f"HOST_CLI_RECORD_STALE {name}: the CLI changed since the last check; run agents-inc doctor")
        if codex_installed is None:  # no receipt to ask: the selected executable on PATH (no process)
            codex_installed = shutil.which("codex", path=path) is not None
        # L3: only Codex installed, session-start path, no usable record. Codex is optional: absent Codex, no line.
        if codex_installed and "codex" not in recs and "codex" not in stale:
            lines.append("CODEX_CATALOG_UNCHECKED: catalog not checked, no host CLI record; run agents-inc doctor")
    installed = (recs.get("codex") or {}).get("installed")
    trust = catalog.trust(cache_file, installed) if (live or "codex" in recs) else None
    pkg, brew = host_cli.CLIS["codex"]
    update = host_cli.update_command(host_cli.install_method("codex", pkg, path=path), pkg, brew)
    return (_catalog_warnings(models, trust, catalog.client_version(cache_file), installed, update)
            + host_cli.outdated_lines(recs, path=path) + lines)


def _stale_checkout(paths: InstallPaths, release_hash: str) -> Path | None:
    return _stale_basis(paths, release_hash)[0]

def _stale_basis(paths: InstallPaths, release_hash: str, run=None, tick=lambda: None) -> tuple[Path | None, str]:
    """D52: is the checkout recorded at install time now a different release. run and tick: a time budget.
    (source or None, basis): basis is `record` when the answer came from the stored source-git.json (D82), `measured` when
    the checkout was staged and compared now, `git-failed` when the recorded git checkout could not be read by git,
    `unknown` when no comparison could be made. The recorded source checkout when it would now stage to a different release hash, else None. Staging goes to
    a temp dir so nothing is written under ~/.local; any failure (no record, packaged install, unreadable) is None.
    #174: while the active release is a clean git install, stale means HEAD's bundle paths differ from the installed
    commit; work in progress is not stale. A record for another release, or a missing commit, uses the digest compare."""
    record = paths.state / "source-checkout"
    try:
        if not record.is_file(): return None, "unknown"
        source = Path(record.read_text(encoding="utf-8").strip())
        git = source_git.load_record(paths.state)
        if git is not None and git["clean"] and git["release"] == release_hash and source_git.is_git_checkout(source):
            try: changed = source_git.bundle_changed_since(source, git["head"], run)
            except RuntimeError: return None, "git-failed"  # git cannot run or read HEAD
            if changed is not None: return (source if changed else None), "record"
        tmp = Path(tempfile.mkdtemp(prefix="agents-inc-stale-"))
        try:
            digest = stage_bundle(source, replace(paths, releases=tmp / "releases"), tick).digest
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    except (OSError, ValueError, RuntimeError): return None, "unknown"
    return (source if digest != release_hash else None), "measured"

def install_match_item(paths: InstallPaths, release_hash: str) -> DoctorItem:
    """FR-021: does the installed copy match its source, and was that measured now or read from the stored record."""
    return _match_item(paths, *_stale_basis(paths, release_hash))

def _match_item(paths: InstallPaths, source: Path | None, basis: str) -> DoctorItem:
    if basis == "git-failed": return DoctorItem("install-match", False, "not-tested", "could-not-test", GIT_FAILED)
    if basis == "unknown": return DoctorItem("install-match", False, "not-tested", "could-not-test", "no comparable source checkout")
    if basis == "record":
        try: age = max(0.0, time.time() - (paths.state / source_git.RECORD).stat().st_mtime)
        except OSError: age = None
        detail = "compared HEAD with the commit stored at install (D82)" if source is None else f"HEAD differs from the commit stored at install ({source})"
        return DoctorItem("install-match", False, "record", "warn" if source else "pass", detail, age)
    return DoctorItem("install-match", False, "now", "warn" if source else "pass", f"installed bundle differs from {source}" if source else "")

def source_uncommitted(paths: InstallPaths, run=None) -> Path | None:
    """FR-021a: the source checkout when it has uncommitted edits under the installed paths, else None. Read-only git."""
    try:
        record = paths.state / "source-checkout"
        if not record.is_file(): return None
        source = Path(record.read_text(encoding="utf-8").strip())
        if not source_git.is_git_checkout(source): return None
        state = source_git.source_state(source, run)
    except (OSError, ValueError, RuntimeError): return None
    return source if state is not None and not state["clean"] else None

def stale_refusal(paths: InstallPaths) -> str:
    """Operator rule 2026-11-11: a stale install stops dispatch. One-line refusal naming the repair command, or ""
    when there is no receipt (source-checkout run) or the install matches its checkout."""
    try: receipt = InstallReceipt.load(paths.receipt)
    except (OSError, ValueError): return ""
    release_hash = getattr(receipt, "release_hash", None)
    if not isinstance(release_hash, str): return ""  # a stub receipt (tests) has no hash to compare
    source, basis = _stale_basis(paths, release_hash)
    if source is None: return ""
    if basis == "record":  # D86: a stored answer says so and how old it is
        try: age = format_age(max(0.0, time.time() - (paths.state / source_git.RECORD).stat().st_mtime))
        except OSError: age = "age unknown"
        how = f"record stored at install, not measured now, {age}"
    else:
        how = "measured now"
    return (f"agents-inc dispatch refused: INSTALL_STALE (installed bundle differs from {source}; {how}). "
            f"Operator: run this yourself in a terminal (it edits your Claude user settings, so an agent must not run it): agents-inc repair --source {source}")

def _sandbox_exclusion(paths: InstallPaths) -> list[str]:
    """#100: a Claude Code session that sandboxes Bash cannot start a dispatch (#94) until `agents-inc dispatch *` (the supported pattern; the broad `agents-inc *` no longer counts, D98) sits in
    `sandbox.excludedCommands` of ~/.claude/settings.json. Warn only when that settings file exists."""
    settings = paths.home / ".claude/settings.json"
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
    except (OSError, ValueError): return []
    sandbox = data.get("sandbox") if isinstance(data, dict) else None
    excluded = sandbox.get("excludedCommands", []) if isinstance(sandbox, dict) else []
    out = []
    if "agents-inc dispatch *" not in [e for e in excluded if isinstance(e, str)]:
        out.append("WB_SANDBOX_EXCLUDE_MISSING")  # only the narrow `agents-inc dispatch *` counts (D98)
    return out

def _claude_login_item(home: Path, runner, which) -> DoctorItem:
    """`claude auth status`, parsed for `loggedIn` only. Anything else is "not tested". Raw output is never kept or shown."""
    unknown = DoctorItem("claude-login", False, "not-tested", "could-not-test", "login state not tested")
    claude = which("claude")
    if not claude: return unknown
    from .. import worker_keys  # the answer is about the login that a worker would have
    try: done = runner([claude, "auth", "status"], capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL,
                       check=False, env=dict(worker_keys.env_for("claude"), HOME=str(home)))
    except (OSError, ValueError, subprocess.SubprocessError): return unknown  # ValueError: output not UTF-8
    try:
        value = json.loads(done.stdout or "").get("loggedIn")
    except (ValueError, AttributeError): return unknown
    if value is True: return DoctorItem("claude-login", False, "now", "pass", "logged in")
    if value is False and os.environ.get("SANDBOX_RUNTIME"):
        return DoctorItem("claude-login", False, "not-tested", "could-not-test", "login state not tested inside a sandbox")
    if value is False: return DoctorItem("claude-login", False, "now", "warn", "logged out")
    return unknown


def _mod_missing(release: Path, home: Path, runner, which) -> list[str]:
    """Spec 027: the release ships the live-view mod but Claude Code does not list it. Warning only; READY stays."""
    if not (release / "mods/agents-inc/.claude-plugin/plugin.json").is_file(): return []
    claude = which("claude")
    if not claude: return []
    try: listed = runner([claude, "plugin", "list"], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, check=False,
                            env=dict(os.environ, HOME=str(home)))  # the install's home, never the caller's
    except (OSError, subprocess.SubprocessError): return []
    if listed.returncode != 0: return []
    if "agents-inc@agents-inc-local" not in (listed.stdout or ""): return ["MOD_NOT_INSTALLED"]
    return mod_version_warnings(listed.stdout or "")


def installed_mod_version(plugin_list: str, plugin: str = "agents-inc@agents-inc-local") -> str | None:
    """The `Version:` line of plugin's block in `claude plugin list` output, or None when it has none."""
    block = False
    for line in plugin_list.splitlines():
        text = line.strip().lstrip("❯").strip()
        if "@" in text and ":" not in text:  # a plugin header line, `name@marketplace`
            block = text == plugin
        elif block and text.startswith("Version:"):
            return text.split(":", 1)[1].strip() or None
    return None


def mod_version_warnings(plugin_list: str) -> list[str]:
    """Spec 038 FR-018: the mod is versioned with the package. The version Claude Code lists for the installed mod must
    equal this package's __version__ (the shipped plugin.json carries the same number). Warning only."""
    from .. import __version__
    installed = installed_mod_version(plugin_list)
    if installed is None or installed == __version__: return []
    return [f"MOD_VERSION_MISMATCH: installed mod {installed}, package {__version__}; run agents-inc repair"]

def _mcp_user_scope(home: Path, runner, which) -> list[str]:
    """Spec 031 FR-015: the plugin ships delegate-agent now; a user-scope entry from the old install.sh doubles it.
    A plugin server is listed as `plugin:agents-inc:delegate-agent:`, a user one as `delegate-agent:`. Warning only."""
    claude = which("claude")
    if not claude: return []
    try: listed = runner([claude, "mcp", "list"], capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL, check=False,
                            env=dict(os.environ, HOME=str(home)))
    except (OSError, subprocess.SubprocessError): return []
    if listed.returncode != 0: return []
    if any(ln.strip().startswith("delegate-agent:") for ln in (listed.stdout or "").splitlines()):
        return ["MCP_USER_SCOPE_DUPLICATE: remove the old user-scope entry with `claude mcp remove --scope user delegate-agent`"]
    return []

def _luna_report(release: Path, paths: InstallPaths) -> dict | None:
    """Spec 028: the native agents-inc:luna type's status, only when the release ships the mod. Any failure is silent."""
    if not (release / "mods/agents-inc/hooks/luna.ts").is_file(): return None
    try:
        from . import luna_native
        return luna_native.status(paths)
    except (OSError, ValueError, KeyError): return None

def _luna_warnings(release: Path, paths: InstallPaths) -> list[str]:
    """LUNA_OFF, LUNA_CODEX_NOT_READY, LUNA_CATALOG_MISSING: warnings only; READY and the failure codes stay as they are."""
    report = _luna_report(release, paths)
    if report is None: return []
    from . import luna_native
    code = luna_native.doctor_code(report)
    return [code] if code else []

def luna_line(paths: InstallPaths) -> str | None:
    """The `luna type:` line `agents-inc doctor` prints, or None when no installed release ships the mod."""
    report = _luna_report(paths.current, paths)
    if report is None: return None
    from . import luna_native
    return luna_native.doctor_line(report)

def check_install(paths: InstallPaths, live_model: str | None = None, runner=subprocess.run,
                  models: list[dict] | None = None, catalog_path: Path | None = None,
                  which=None, sandbox_probe=None, net_probe=None, live_versions: bool = False,
                  version_fetch=None, version_path: str | None = None, budget=None) -> DoctorReport:
    """budget (session start only): every check that starts a process, uses the network or reads many files shares this time
    budget. A check that is left out or does not finish becomes a `not-tested` item, never a pass."""
    from .dispatch import WORKER_PATH, SANDBOX_FIX, _caller_sandbox_refusal, sandbox_available, worker_env  # lazy: dispatch is heavy and optional here
    sandbox_probe = sandbox_probe or sandbox_available
    net_probe = net_probe or dispatch_path_probe
    which = which or shutil.which  # resolved per call so a patched shutil.which applies
    codes = []; warnings = []
    if budget is not None: runner = budget.run
    def timed(name, probe, late=None):
        if budget is None: return probe()
        value, finished = budget.call(probe, late)
        if not finished: items.append(DoctorItem(name, False, "not-tested", "could-not-test", OUT_OF_TIME))
        return value
    try: receipt = InstallReceipt.load(paths.receipt)
    except (OSError, ValueError):
        # #35: say why. No receipt at all is "not installed", not an untrusted release.
        if not paths.receipt.exists(): return DoctorReport(False, ("WB_NOT_INSTALLED",), items=(DoctorItem("install", True, "now", "fail", "no install receipt"),))
        return DoctorReport(False, ("WB_RELEASE_UNTRUSTED",), items=(DoctorItem("install", True, "now", "fail", "receipt unreadable"),))
    release = paths.releases / receipt.release_hash
    # Claude is the required provider: a Worker launch needs the CLI on the same PATH worker_env gives it.
    claude_found = which("claude", path=WORKER_PATH + os.pathsep + os.environ.get("PATH", "")) is not None
    # The required probe runs first, so that it gets the largest share of the budget. Its item is added further down.
    # The refusal and the reachability answer one question; out of time on either leaves the required item untested.
    def dispatch_path():
        why = _caller_sandbox_refusal("claude")
        return why, None if why or not claude_found else bool(net_probe())
    path_answer, path_done = (dispatch_path(), True) if budget is None else budget.call(dispatch_path, (None, None))
    if budget is None: intact, verified = verify_bundle(release), True
    else: intact, verified = budget.call(lambda: verify_bundle(release, budget.tick))
    linked = paths.current.is_symlink() and paths.current.resolve() == release.resolve()
    if not linked or (verified and not intact):
        codes.append("WB_RELEASE_UNTRUSTED")
        items = [DoctorItem("install", True, "now", "fail")]
    elif verified: items = [DoctorItem("install", True, "now", "pass")]
    else: items = [DoctorItem("install", True, "not-tested", "could-not-test", OUT_OF_TIME)]
    if receipt.codex_path is None: warnings.append("WB_CLI_NOT_FOUND")  # installed without codex: warning only
    elif not receipt.codex_path.is_file() or not os.access(receipt.codex_path, os.X_OK): codes.append("WB_CLI_NOT_FOUND")
    elif is_temp_or_shim_path(receipt.codex_path): warnings.append("WB_CLI_TEMP_PATH")
    items.append(DoctorItem("codex-cli", receipt.codex_path is not None, "now", "fail" if "WB_CLI_NOT_FOUND" in codes else ("pass" if receipt.codex_path else "warn"),
                            "" if receipt.codex_path else "installed without codex"))
    skills_before = len(codes)
    for root in (paths.claude_skills, paths.codex_skills):
        for name in discovery.NAMES:
            if not (root / name).is_symlink(): codes.append("WB_SKILL_MISSING")
        for name in discovery.RETIRED_NAMES:  # an older release did the last install or repair
            if (root / name).is_symlink() and not (release / "skills" / name / "SKILL.md").is_file():
                warnings.append(f"WB_SKILL_RETIRED: {root / name} is no longer a skill; run agents-inc repair")
    items.append(DoctorItem("skills", True, "now", "fail" if len(codes) > skills_before else "pass"))
    # Skills load lazily; without the always-on block and hooks no session learns to delegate.
    if wiring_problems(paths): codes.append("WB_HOST_UNWIRED")
    items.append(DoctorItem("host-wiring", True, "now", "fail" if "WB_HOST_UNWIRED" in codes else "pass"))
    if not claude_found: codes.append("WB_CLAUDE_NOT_FOUND")
    items.append(DoctorItem("claude-cli", True, "now", "pass" if claude_found else "fail"))
    if sys.platform == "darwin" and not timed("sandbox-nested", sandbox_probe, True): warnings.append("WB_SANDBOX_NESTED")  # inside another sandbox
    login = timed("claude-login", lambda: _claude_login_item(paths.home, runner, which))
    if login is not None: items.append(login)
    if os.environ.get("CODEX_HOME"):
        warnings.append(f"CODEX_HOME_IGNORED: CODEX_HOME is not supported; using {codex_home(paths.home)}")
    warnings.extend(timed("mod-version", lambda: _mod_missing(release, paths.home, runner, which), []))
    # `claude mcp list` starts every MCP server of the user and waits up to 30 s for each: never at session start (#267).
    if budget is None: warnings.extend(_mcp_user_scope(paths.home, runner, which))
    else: items.append(DoctorItem("mcp-duplicates", False, "not-tested", "could-not-test", NOT_RUN))
    warnings.extend(_luna_warnings(release, paths))
    warnings.extend(_hook_drift(paths))
    warnings.extend(_sandbox_exclusion(paths))
    if models is None:  # the catalog of the home being checked; CODEX_HOME is ignored. [] stops a re-read of the default.
        default = catalog.cache_path({**os.environ, "HOME": str(paths.home)})
        models = catalog.load(catalog_path or default)  # None: missing or unreadable (spec 047 H2)
    # Spec 047: D52 drift lines, gated by catalog trust, plus pin and host CLI version warnings.
    warnings.extend(cli_warnings(paths, models, catalog_path, live=live_versions, fetch=version_fetch,
                                 path=version_path, items=items,
                                 codex_installed=receipt.codex_path is not None and receipt.codex_path.is_file()
                                 and os.access(receipt.codex_path, os.X_OK)))
    git_run = None if budget is None else budget.run
    tick = (lambda: None) if budget is None else budget.tick
    found = timed("install-match", lambda: _stale_basis(paths, receipt.release_hash, git_run, tick))
    if found is not None:
        items.append(_match_item(paths, *found))
        if found[0] is not None: warnings.append("INSTALL_STALE")
    # A separate check: a slow `git status` must not lose the stale answer above.
    uncommitted = timed("source-uncommitted", lambda: source_uncommitted(paths, git_run))
    if uncommitted: warnings.append("WB_SOURCE_UNCOMMITTED")  # FR-021a: never changes READY; D82 stays
    repair_failed = paths.state.joinpath("repair-failed.json").exists()
    if repair_failed: codes.append("WB_REPAIR_FAILED")  # before the live probe: no model ping after a failed repair
    items.append(DoctorItem("repair", True, "now", "fail" if repair_failed else "pass", "an earlier repair did not finish" if repair_failed else ""))
    if timed("codex-sandbox", lambda: _caller_sandbox_refusal("codex")) is not None:
        warnings.append("WB_SANDBOX_CODEX_BLOCKED: Codex write routes cannot run from this sandboxed session; " + SANDBOX_FIX)
    child = timed("dispatch-child", lambda: dispatch_child_probe(runner=runner), False)
    if child is False: pass  # ran out of time: timed() left the item
    elif child is None: items.append(DoctorItem("dispatch-child", False, "not-tested", "could-not-test", "child probe failed"))
    else:
        detail = "child reached " + " ".join(f"{host}={'yes' if child[host] else 'no'}" for host in ("api.anthropic.com", "api.github.com"))
        items.append(DoctorItem("dispatch-child", False, "now", "pass" if all(child.values()) else "warn", detail))
    refusal, reached = path_answer
    # FR-019: reachability of the model provider; no model call, no quota. Needs the claude CLI first.
    if not path_done: items.append(DoctorItem("dispatch-path", True, "not-tested", "could-not-test", OUT_OF_TIME))
    elif refusal: items.append(DoctorItem("dispatch-path", True, "now", "fail", refusal.fix or SANDBOX_FIX))
    elif not claude_found: items.append(DoctorItem("dispatch-path", True, "not-tested", "could-not-test", "claude CLI not found"))
    elif reached: items.append(DoctorItem("dispatch-path", True, "now", "pass", "api.anthropic.com:443 reachable (no model call)"))
    elif reached is not None: items.append(DoctorItem("dispatch-path", True, "not-tested", "could-not-test",
                                  "api.anthropic.com:443 not reachable from here; check with `agents-inc doctor` from a normal terminal"))
    from .. import worker_keys  # names only, never a value
    passed = worker_keys.listed()
    present = {name: "passed" if name in passed else "withheld" for _, name in worker_keys.VENDOR_KEYS if os.environ.get(name)}
    wrong = worker_keys.problems()
    detail = ", ".join(f"{name} {state}" for name, state in present.items()) or "no API key or token set"
    if wrong: detail = f"unusable setting: {'; '.join(wrong)}. {detail}"
    items.append(DoctorItem("worker-keys", False, "now", "warn" if wrong else "pass", detail))
    live = None
    if live_model and not codes and receipt.codex_path is not None:
        models = json.loads((release / "agents_inc/models.json").read_text(encoding="utf-8")).get("models", {})
        efforts = {slug: row["supported_efforts"] for slug, row in models.items() if row.get("provider") == "codex" and "supported_efforts" in row}
        argv = build_codex_argv(receipt.codex_path, live_model, "medium", Path.cwd(), efforts)
        live_env = worker_env(str(receipt.codex_path))  # holds no key; add the listed Codex names, as a Codex worker gets them
        live_env.update({name: os.environ[name] for vendor, name in worker_keys.VENDOR_KEYS
                         if vendor == "codex" and name in passed and os.environ.get(name)})
        completed = runner(argv, input="Reply PONG", text=True, capture_output=True, env=live_env, check=False)
        output = (completed.stdout or "") + (completed.stderr or "")
        code = "READY" if completed.returncode == 0 and "PONG" in output else ("WB_AUTH_REQUIRED" if "auth" in output.lower() or "login" in output.lower() else "WB_MODEL_UNAVAILABLE")
        live = {"code": code, "executable": str(receipt.codex_path), "isolated": True}
        if code != "READY": codes.append(code)
    report = DoctorReport(False, tuple(sorted(set(codes))), live, tuple(sorted(set(warnings))), tuple(items))
    return replace(report, ready=not codes and not report.untested)
