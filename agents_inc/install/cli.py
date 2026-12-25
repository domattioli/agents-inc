"""Command line for user-scoped direct Codex installation."""
from __future__ import annotations
import argparse, datetime, io, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from .. import datafiles
from .bundle import activate, stage_bundle
from . import source_git
from .discovery import install_skill_links, relink_skills, restore_skill_links
from .doctor import check_install, luna_line
from .host_wiring import install_alias_links, install_host_wiring, remove_host_wiring, unwire_hooks, HOSTS
from . import hook as host_hook
from .paths import InstallPaths
from .receipt import InstallReceipt, OwnedPath
from .runtime import load_model_map, resolve_executable, run_codex, run_codex_thread
from .transaction import LifecycleLock, TransactionJournal

def _paths(): return InstallPaths.for_home(Path.home())
def _efforts(release):
    models = json.loads((release / "agents_inc/models.json").read_text(encoding="utf-8")).get("models", {})
    return {name: value["supported_efforts"] for name, value in models.items() if "supported_efforts" in value}
def _is_own_console_script(path: Path) -> bool:
    """True when `path` is the console script pip or pipx generated for this package (it imports our cli)."""
    try:
        if path.is_symlink() or not path.is_file(): return False
        with path.open("rb") as fh: head = fh.read(4096)
    except OSError: return False
    return b"agents_inc.install.cli" in head

def install_convenience_launcher(paths: InstallPaths, journal=None) -> OwnedPath:
    """Create only our stable user-bin link; preserve every foreign path."""
    desired = paths.current / "bin/agents-inc"
    paths.launcher.parent.mkdir(parents=True, exist_ok=True)
    if paths.launcher.exists() or paths.launcher.is_symlink():
        if paths.launcher.is_symlink() and paths.launcher.resolve() == desired.resolve():
            return OwnedPath(paths.launcher, "symlink", None, os.readlink(paths.launcher))
        if _is_own_console_script(paths.launcher):
            # `pip install --user` and pipx put the package's console script at this same path. It already
            # launches this package, so keep it; kind "external" means uninstall never touches it.
            return OwnedPath(paths.launcher, "external", None, None)
        raise RuntimeError(f"WB_CONFIG_CONFLICT: foreign launcher path {paths.launcher}")
    if journal: journal.apply("symlink", paths.launcher, None, str(desired), lambda: paths.launcher.symlink_to(desired))
    else: paths.launcher.symlink_to(desired)
    return OwnedPath(paths.launcher, "symlink", None, str(desired))

def _prior_owned(paths: InstallPaths) -> tuple:
    try: return InstallReceipt.load(paths.receipt).owned_paths if paths.receipt.exists() else ()
    except (OSError, ValueError): return ()

def _prior_receipt_copy(paths: InstallPaths) -> Path: return paths.state / "prior-receipt.json"

def _save_prior_receipt(paths: InstallPaths) -> bool:
    """Keep a verbatim copy of the receipt about to be replaced, for rollback."""
    copy = _prior_receipt_copy(paths)
    try: data = paths.receipt.read_bytes() if paths.receipt.is_file() else None
    except OSError: data = None
    if data is None: copy.unlink(missing_ok=True); return False
    paths.state.mkdir(parents=True, exist_ok=True)
    tmp = copy.with_name(copy.name + ".tmp"); tmp.write_bytes(data); os.chmod(tmp, 0o600); os.replace(tmp, copy); return True

def _older_release(paths: InstallPaths, digest: str) -> str | None:
    """The predecessor a repair of the same release must keep. Without it, a second repair would leave
    the release as its own predecessor and rollback would have nothing to go back to."""
    try: live = InstallReceipt.load(paths.receipt)
    except (OSError, ValueError): return None
    if live.release_hash != digest or not live.prior_release or Path(live.prior_release).name == digest: return None
    return live.prior_release if (paths.current.parent / live.prior_release).is_dir() else None

def _restore_prior_receipt(paths: InstallPaths, prior_release: str, relinked: tuple = ()) -> None:
    """Restore the saved prior receipt verbatim when it matches the release being restored, else synthesise.
    `relinked` rows are links this rollback made; a saved receipt already lists them."""
    receipt = InstallReceipt.load(paths.receipt)
    copy = _prior_receipt_copy(paths)
    try:
        data = copy.read_bytes()
        if InstallReceipt.load(copy).release_hash == Path(prior_release).name:
            tmp = paths.receipt.with_name(paths.receipt.name + ".rollback"); tmp.write_bytes(data); os.chmod(tmp, 0o600); os.replace(tmp, paths.receipt)
            return
    except (OSError, ValueError): pass
    InstallReceipt(Path(prior_release).name, receipt.python_path, receipt.codex_path, receipt.owned_paths + relinked, None, receipt.schema_version).save_atomic(paths.receipt)

PACKAGED_SOURCE = "packaged"  # source-checkout record when install ran from package data, not a checkout

def _packaged_source(tmp: Path) -> Path:
    """Build a bundle.py-layout source tree from the installed package (copies, not symlinks)."""
    package = Path(__file__).resolve().parents[1]
    shutil.copytree(package, tmp / "agents_inc", ignore=shutil.ignore_patterns("__pycache__", "_skills", "_docs", "_statusline"))
    try:  # the status line, back in the repo layout (package data agents_inc._statusline)
        (tmp / "scripts").mkdir()
        shutil.copy2(datafiles.repo_file("scripts/statusline.sh"), tmp / "scripts/statusline.sh")
        shutil.copytree(datafiles.repo_file("scripts/statusline.d"), tmp / "scripts/statusline.d", ignore=shutil.ignore_patterns("__pycache__"))
    except FileNotFoundError: pass
    for name in ("workerbee", "codex-bridge"):
        shutil.copytree(datafiles.repo_file(f"skills/{name}"), tmp / "skills" / name,
                        ignore=shutil.ignore_patterns("__pycache__"))
    schema = tmp / "docs/governance/SCHEMA-3NF.md"
    schema.parent.mkdir(parents=True)
    shutil.copy2(datafiles.repo_file("docs/governance/SCHEMA-3NF.md"), schema)
    shim = datafiles.repo_root() / "workerbees"
    if shim.is_dir():
        shutil.copytree(shim, tmp / "workerbees", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("agents-inc", *(m[0] for m in PANE_MODS)):
        mod = datafiles.repo_root() / "mods" / name
        if mod.is_dir():
            shutil.copytree(mod, tmp / "mods" / name, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
    return tmp

MOD_PLUGIN, MOD_MARKETPLACE = "agents-inc@agents-inc-local", "agents-inc-local"
# Pane mods (name, plugin, marketplace): a live pane per delegate model, and the agent tree. On by default with the install; each is skipped when the release does not ship it.
PANE_MODS = (("delegate-pane", "delegate-pane@delegate-pane-local", "delegate-pane-local"),)
# Spec 040: agents-manager and luna-pane folded into delegate-pane. Old machines still carry them; install migrates them away.
RETIRED_PANE_MODS = (("agents-manager@agents-manager-local", "agents-manager-local"),
                     ("luna-pane@luna-pane-local", "luna-pane-local"))

def _claude(home: Path, *argv, timeout=60):
    """Run the Claude CLI quietly against the install's own HOME; returns the CompletedProcess, or None when it cannot run.
    HOME is explicit: an install into another home (tests, a temp HOME) must never register the mod in the caller's."""
    claude = shutil.which("claude")
    if not claude: return None
    env = dict(os.environ, HOME=str(home))
    try: return subprocess.run([claude, *argv], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL, env=env, encoding="utf-8")
    except (OSError, subprocess.SubprocessError): return None

def _marketplace_path(home: Path, market: str) -> str | None:
    """The directory Claude Code registered for marketplace `market`, from its own known_marketplaces.json; None when unknown."""
    try: entry = json.loads((home / ".claude/plugins/known_marketplaces.json").read_text(encoding="utf-8")).get(market)
    except (OSError, ValueError, AttributeError): return None
    source = entry.get("source") if isinstance(entry, dict) else None
    path = source.get("path") if isinstance(source, dict) else None
    return path if isinstance(path, str) else None

def _mod_argvs(home: Path, mod: Path, plugin: str, market: str, installed: bool) -> tuple:
    """The Claude CLI calls that bring one mod to the release at `mod`. The marketplace is a directory source pinned to
    one release dir (`mod` resolved), so a repair into a new release must re-point it: `marketplace update` only re-reads
    the old dir, and the installed mod kept its old version (MOD_VERSION_MISMATCH right after repair)."""
    target = str(mod.resolve())
    if not installed: return (("plugin", "marketplace", "add", target), ("plugin", "install", plugin))
    registered = _marketplace_path(home, market)
    if registered is not None and registered != target:
        return (("plugin", "marketplace", "remove", market), ("plugin", "marketplace", "add", target), ("plugin", "install", plugin))
    # Spec 031 FR-014: refresh an installed plugin so a new manifest (mcpServers) reaches it.
    return (("plugin", "marketplace", "update", market), ("plugin", "update", plugin))

def _apply_mod(paths: InstallPaths, mod: Path, plugin: str, market: str, listed, failed: str) -> None | str:
    """Run _mod_argvs; returns a warning line on the first failed call, else None. Never raises."""
    for argv in _mod_argvs(paths.home, mod, plugin, market, plugin in (listed.stdout or "")):
        done = _claude(paths.home, *argv, timeout=300)
        if done is None or done.returncode != 0:
            lines = [l.strip() for l in ((done.stderr or "") if done else "").splitlines() if l.strip()]
            why = f": {lines[-1][:200]}" if lines else ""
            return failed.format(argv=" ".join(argv), rc=("unavailable" if done is None else done.returncode), why=why)
    return None

def install_mod(paths: InstallPaths, notices: list) -> None:
    """Register the bundled mod with Claude Code (spec 027 FR-028). Never fails the install: a problem is a warning."""
    mod = paths.current / "mods/agents-inc"
    if not (mod / ".claude-plugin/plugin.json").is_file(): return
    listed = _claude(paths.home, "plugin", "list")
    if listed is None: return
    failed = ("warning: `claude {argv}` failed ({rc}{why}); the mod may be out of date" if MOD_PLUGIN in (listed.stdout or "")
              else "warning: mod install failed ({rc}{why}); the live view is off, delegation still works")
    warn = _apply_mod(paths, mod, MOD_PLUGIN, MOD_MARKETPLACE, listed, failed)
    if warn: notices.append(warn)

def install_pane_mods(paths: InstallPaths, notices: list) -> None:
    """Register the bundled pane mods. Same contract as install_mod: a problem is a warning, never a failed install."""
    listed = None
    for name, plugin, market in PANE_MODS:
        mod = paths.current / "mods" / name
        if not (mod / ".claude-plugin/plugin.json").is_file(): continue
        if listed is None:
            listed = _claude(paths.home, "plugin", "list")
            if listed is None: return
        warn = _apply_mod(paths, mod, plugin, market, listed,
                          f"warning: `claude {{argv}}` failed ({{rc}}{{why}}); the {name} pane may be out of date, delegation still works")
        if warn: notices.append(warn)
    _retire_pane_mods(paths, notices, listed)

def _retire_pane_mods(paths: InstallPaths, notices: list, listed) -> None:
    """Uninstall retired plugins only when listed; remove retired marketplaces only when registered. A failure is a notice."""
    try: known = json.loads((paths.home / ".claude/plugins/known_marketplaces.json").read_text(encoding="utf-8"))
    except (OSError, ValueError): known = {}
    known = known if isinstance(known, dict) else {}
    if listed is None:
        listed = _claude(paths.home, "plugin", "list")
        if listed is None: return
    for plugin, market in RETIRED_PANE_MODS:
        in_list = plugin in (listed.stdout or "")
        if not in_list and market not in known: continue
        argvs = ((("plugin", "uninstall", plugin),) if in_list else ()) + ((("plugin", "marketplace", "remove", market),) if market in known else ())
        for argv in argvs:
            done = _claude(paths.home, *argv)
            if done is None or done.returncode != 0:
                notices.append(f"notice: retired pane mod cleanup `claude {' '.join(argv)}` failed ({'unavailable' if done is None else done.returncode}); remove it by hand")

MOD_UNINSTALL_ARGVS = (("plugin", "uninstall", MOD_PLUGIN), ("plugin", "marketplace", "remove", MOD_MARKETPLACE),
                       *[a for p, m in (*((p, m) for _, p, m in PANE_MODS), *RETIRED_PANE_MODS) for a in (("plugin", "uninstall", p), ("plugin", "marketplace", "remove", m))])

def uninstall_mod(paths: InstallPaths) -> list:
    notices = []
    for argv in MOD_UNINSTALL_ARGVS:
        done = _claude(paths.home, *argv)
        if done is not None and done.returncode != 0: notices.append(f"warning: `claude {' '.join(argv)}` failed ({done.returncode})")
    return notices

def _repair(args):
    """Spec 047 B3: after a successful install, print host CLI and pin warnings (read-only; pins never edited).
    A failed install prints its own error alone."""
    rc = install(args)
    if rc == 0:
        from . import doctor
        try:
            for line in doctor.cli_warnings(_paths(), live=True): print(f"WARNING: {line}")
        except Exception as exc:  # a check must never turn a good repair into a failure
            print(f"WARNING: host CLI check skipped: {exc}")
    return rc


def install(args):
    """Install from --source, or from the installed package's own data when --source is omitted.
    A failure is loud (FAIL line, exit 1) and leaves a marker that doctor reports (#155)."""
    command = getattr(args, "command", None) or "install"
    paths = _paths()
    if getattr(args, "legacy_routes", None) is not None:  # before the settings plan: it decides the @alias hook
        try: host_hook.write_legacy_routes(paths, args.legacy_routes)
        except (OSError, RuntimeError) as exc:
            _report_install_failure(paths, command, exc); return 1
    for assignment in getattr(args, "role", None) or ():  # D80: before host wiring, so this run re-renders the block
        try: print(host_hook.write_role(paths, assignment) + f"; this {command} re-renders the managed block")
        except ValueError as exc: print(f"FAIL: agents-inc {command} --role: {exc}", file=sys.stderr); return 2
        except (OSError, RuntimeError) as exc:
            _report_install_failure(paths, command, exc); return 1
    if getattr(args, "role", None):
        from .. import role_defaults
        for warning in role_defaults.load(paths.settings).warnings: print(f"WARNING: {warning}")
    if not getattr(args, "no_host_wiring", False) and (paths.home / ".claude").is_dir():
        try: args.claude_settings = _settings_consent(args, paths, command)
        except (OSError, ValueError, RuntimeError) as exc:
            _report_install_failure(paths, command, exc); return 1
    try:
        if getattr(args, "source", None):
            code = _install(args, Path(args.source))
        else:
            tmp = Path(tempfile.mkdtemp(prefix="agents-inc-src-"))
            try:
                code = _install(args, _packaged_source(tmp))
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    except Exception as exc:
        _report_install_failure(paths, command, exc)
        return 1
    if code == 0:
        try: (paths.state.joinpath(REPAIR_MARKER)).unlink(missing_ok=True)
        except OSError: pass
    return code

def _install_defaults(paths, args):
    from . import native
    providers = args.allow_provider or []
    scopes = args.allow_scope or []
    for provider, scope in zip(providers, scopes):
        native.write_default(paths, provider, scope)
    tty = sys.stdin.isatty() and sys.stdout.isatty()
    choices = dict(item.split("=", 1) for item in (getattr(args, "guest_type", None) or []))
    def ask(nick):
        print(f"Offer the {nick} guest agent type? It runs on your Codex subscription and uses its quota. on / off "
              f"[{native.INSTALL_SWITCH_DEFAULT}]: ", end="", flush=True)
        return sys.stdin.readline().strip().lower()
    native.install_switches(paths, choices, ask if tty else None)
    if not tty: return
    stored = native._read_json(paths.state / native.DEFAULTS_FILE)
    for provider in native.FREE_PROVIDERS:
        if provider in stored or provider in providers: continue
        print(f"{_article(provider).capitalize()} {provider} guest agent sends {native.SENDS}. It writes only in <workspace>/.scratch. Choose none or ask for workspaces with confidential data (D94).")
        print(f"Authorize {provider} guest agents in every workspace on this machine? all / ask / none [ask]: ", end="", flush=True)
        scope = sys.stdin.readline().strip().lower()
        native.write_default(paths, provider, scope if scope in native.DEFAULT_SCOPES else "ask")


def _settings_consent(args, paths: InstallPaths, command: str, stdin=None) -> bool:
    """H (2026-11-11): print what install/repair adds to ~/.claude/settings.json; write only on --yes or a TTY yes.
    No change pending: True without asking. No TTY and no --yes: False, and print the command that applies it."""
    from .host_wiring import AT_ROUTE_NOTE, settings_plan
    exclude = not getattr(args, "no_sandbox_exclude", False)
    target, text, lines = settings_plan(paths, exclude)
    if text is None: return True
    print(f"agents-inc {command} will write these entries to {target} (backup kept; `agents-inc unwire` removes them):")
    for line in lines: print(f"  {line}")
    if host_hook.legacy_routes(paths): print(AT_ROUTE_NOTE)
    if getattr(args, "yes", False): return True
    stdin = sys.stdin if stdin is None else stdin
    if stdin.isatty():
        print(f"Write them to {target}? [y/N] ", end="", flush=True)
        if stdin.readline().strip().lower() in ("y", "yes"): return True
        print(f"not written: {target} left unchanged.")
        return False
    source = getattr(args, "source", None)
    flags = " ".join(([f"--source {Path(source).resolve()}"] if source else []) + ([] if exclude else ["--no-sandbox-exclude"]))
    print(f"no TTY and no --yes: {target} left unchanged. Apply with: agents-inc {command} --yes{(' ' + flags) if flags else ''}")
    return False

REPAIR_MARKER = "repair-failed.json"

def _report_install_failure(paths: InstallPaths, command: str, exc: Exception) -> None:
    detail = f"{exc.strerror} ({exc.filename})" if isinstance(exc, OSError) and exc.strerror else str(exc) or type(exc).__name__
    print(f"FAIL: agents-inc {command}: {detail}", file=sys.stderr)
    if isinstance(exc, OSError) and exc.errno in (1, 13):
        print("the file is not writable from here; inside the Claude Code sandbox run `agents-inc repair` from a normal terminal", file=sys.stderr)
    try:
        paths.state.mkdir(parents=True, exist_ok=True)
        marker = paths.state.joinpath(REPAIR_MARKER)
        stamp = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        marker.write_text(json.dumps({"command": command, "at": stamp, "error": detail}) + "\n", encoding="utf-8")
        marker.chmod(0o600)
    except OSError as err:
        print(f"FAIL: could not record the failure for doctor: {err}", file=sys.stderr)

def _install(args, source: Path):
    paths = _paths()
    notices = []
    with LifecycleLock(paths.lock):
        TransactionJournal.recover(paths.journal)
        journal = TransactionJournal(paths.journal).begin("install")
        try:
            # #174: git state before staging; None for a packaged or non-git source, or on any git failure
            git_state = source_git.source_state(source) if getattr(args, "source", None) else None
            staged = stage_bundle(source, paths)
            if git_state is not None: notices.extend(source_git.source_warnings(Path(args.source).resolve(), git_state))
            codex = None
            if not getattr(args, "without_codex", False):
                try: codex = resolve_executable("codex", os.environ.get("PATH"))
                except FileNotFoundError:
                    notices.append("NOTE: codex CLI not found -> Codex delegation unavailable; skills installed anyway. Re-run after installing codex, or pass --without-codex to silence.")
            # Carry prior ownership forward, or repair sees its own links as foreign paths.
            receipt = InstallReceipt(staged.digest, Path(sys.executable).resolve(), codex, _prior_owned(paths))
            older = _older_release(paths, staged.digest)
            receipt = activate(staged, paths, receipt, journal)
            receipt = install_skill_links(paths, staged.path, receipt, args.adopt_existing_workerbee, journal)
            launcher = install_convenience_launcher(paths, journal)
            owned = tuple(item for item in receipt.owned_paths if item.path != launcher.path) + (launcher,)
            receipt = InstallReceipt(receipt.release_hash, receipt.python_path, receipt.codex_path, owned, older or receipt.prior_release)
            if not getattr(args, "no_host_wiring", False):
                receipt = install_host_wiring(paths, receipt, journal, not getattr(args, "no_sandbox_exclude", False),
                                              getattr(args, "claude_settings", True))
                if (paths.home / ".claude").is_dir() and host_hook.legacy_routes(paths):
                    receipt, link_notices = install_alias_links(paths, receipt, journal); notices.extend(link_notices)
            paths.roster.parent.mkdir(parents=True, exist_ok=True)
            if not paths.roster.exists(): paths.roster.write_text("{}\n", encoding="utf-8")  # empty, user-editable; never overwritten
            # Unowned cache for doctor's hook-drift check; not journaled, kept by uninstall.
            paths.state.mkdir(parents=True, exist_ok=True)
            (paths.state / "source-checkout").write_text((str(Path(args.source).resolve()) if getattr(args, "source", None) else PACKAGED_SOURCE) + "\n", encoding="utf-8")
            source_git.save_record(paths.state, git_state, staged.digest)  # #174: release, HEAD, bundle cleanliness
            # Receipt last: journal recovery of a "receipt" op unlinks the file, so any
            # failure before this point must leave the previous receipt in place.
            if older:  # the saved receipt of the older release stays for rollback; recovery gets its own copy
                backup = paths.state / "repair-receipt.json"; shutil.copy2(paths.receipt, backup)
            else: backup = _prior_receipt_copy(paths) if _save_prior_receipt(paths) else None
            journal.apply("receipt", paths.receipt, str(backup) if backup else None, None, lambda: receipt.save_atomic(paths.receipt))
            # Verify before commit: a failure raises into recover(), which rolls the whole install back.
            verify_installed(paths)
            journal.commit()
            if getattr(args, "agent_gate", None): host_hook.write_agent_gate(paths, args.agent_gate)
            if not getattr(args, "no_host_wiring", False) and (paths.home / ".claude").is_dir() and getattr(args, "claude_settings", True): notices.append(host_hook.gate_notice(paths))
            if not getattr(args, "no_mod", False): install_mod(paths, notices); install_pane_mods(paths, notices)  # after commit: a mod problem never rolls the install back
            for line in notices: print(line)
            return 0
        except Exception:
            TransactionJournal.recover(paths.journal)
            raise

NOT_INSTALLED = "WB_NOT_INSTALLED: no install receipt at {}. Run: agents-inc install (add --source <agents-inc checkout> to install from a checkout), then: agents-inc doctor"

def verify_installed(paths: InstallPaths) -> None:
    """Post-install self-check (#35): fail loudly if the receipt or launcher is missing."""
    problems = []
    if not paths.receipt.is_file(): problems.append(f"receipt missing: {paths.receipt}")
    launcher_ok = (paths.launcher.is_symlink() and paths.launcher.resolve().is_file()) or _is_own_console_script(paths.launcher)
    if not launcher_ok: problems.append(f"launcher does not resolve: {paths.launcher}")
    if problems: raise RuntimeError("WB_INSTALL_UNVERIFIED: " + "; ".join(problems))

_RELEASE_HASH = re.compile(r"[0-9a-f]{64}")

def _is_release_hash(entry: Path) -> bool:
    """A content-addressed release dir: 64-hex name, a real directory, not a symlink."""
    return bool(_RELEASE_HASH.fullmatch(entry.name)) and entry.is_dir() and not entry.is_symlink()

def _link_unchanged(item: OwnedPath) -> bool:
    return item.target is not None and os.readlink(item.path) == item.target

def _current_is_ours(paths: InstallPaths, release: Path) -> bool:
    return paths.current.is_symlink() and (paths.current.parent / os.readlink(paths.current)).resolve() == release.resolve()

def _removable_releases(paths: InstallPaths, keep: Path | None) -> list[Path]:
    """Every hash-named release dir under `releases`, except the one `current` still resolves to."""
    if not paths.releases.is_dir(): return []
    return sorted(e for e in paths.releases.iterdir() if _is_release_hash(e) and (keep is None or e.resolve() != keep))

def plan_uninstall(paths: InstallPaths, receipt: InstallReceipt) -> tuple[list[Path], list[Path]]:
    """Read-only mirror of `uninstall`: (would_remove, would_retain). Takes no lock, writes nothing."""
    remove: list[Path] = []; retain: list[Path] = []
    for item in receipt.owned_paths:
        if item.kind != "symlink": continue
        if not item.path.is_symlink():
            if item.path.exists(): retain.append(item.path)
            continue
        if not _link_unchanged(item): retain.append(item.path)
        else: remove.append(item.path)  # a recorded predecessor is restored in place, never retained
    if retain:
        return remove, retain
    release = paths.releases / receipt.release_hash
    current_removed = _current_is_ours(paths, release)
    if current_removed: remove.append(paths.current)
    remove.append(paths.receipt)
    keep = paths.current.resolve() if paths.current.exists() and not current_removed else None
    remove.extend(_removable_releases(paths, keep))
    return remove, retain

def uninstall(paths: InstallPaths, receipt: InstallReceipt) -> set[Path]:
    """Remove only receipt-owned, byte-for-byte unchanged artifacts."""
    with LifecycleLock(paths.lock):
        TransactionJournal.recover(paths.journal)
        journal = TransactionJournal(paths.journal).begin("uninstall")
        restored: set[Path] = set()
        retained = restore_skill_links(paths, receipt, journal, restored)
        remove_host_wiring(paths, receipt, journal)
        for item in receipt.owned_paths:
            if item.kind != "symlink" or item.path in retained or item.path in restored or not item.path.is_symlink(): continue
            if not _link_unchanged(item):
                retained.add(item.path)
        if retained:
            # Receipt is evidence needed for a future conservative retry.
            journal.commit(); return retained
        # `current` is ours when it points at the receipt's release; a foreign link stays put.
        release = paths.releases / receipt.release_hash
        if _current_is_ours(paths, release):
            journal.apply("unlink", paths.current, os.readlink(paths.current), None, lambda: paths.current.unlink())
        journal.apply("receipt", paths.receipt, None, None, lambda: paths.receipt.unlink(missing_ok=True))
        journal.commit()
        # After commit: the release tree is content-addressed and reproducible, so its removal needs no journal.
        for stale in _removable_releases(paths, paths.current.resolve() if paths.current.exists() else None):
            shutil.rmtree(stale, ignore_errors=True)
        for empty in (paths.releases, paths.releases.parent):
            try: empty.rmdir()
            except OSError: break
        return retained
def _handles(args) -> int:
    """Spec 048: list or retire the persisted delegate handles of one session. Never contacts a delegate."""
    root = Path(args.cwd) / ".scratch"
    agents = sorted(d for d in root.glob("agents-inc-*") if d.is_dir() and (not args.agent or d.name == f"agents-inc-{args.agent}"))
    session = args.session
    if not session:
        dirs = [s for a in agents for s in a.iterdir() if s.is_dir()]
        if not dirs:
            print(f"agents-inc handles: no session directory under {root}/agents-inc-*/", file=sys.stderr); return 1
        session = max(dirs, key=lambda d: d.stat().st_mtime).name
    files = [a / session / "handles.json" for a in agents if (a / session / "handles.json").is_file()]
    if not files:
        print(f"agents-inc handles: no handles.json for session {session} under {root}", file=sys.stderr); return 1
    stores = []
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            handles = data["handles"]
            if data.get("version") != 1 or not isinstance(handles, dict): raise ValueError("unrecognised layout")
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"agents-inc handles: cannot read {f}: {e}", file=sys.stderr); return 1
        stores.append((f, data))
    if args.verb == "retire":
        if not args.id: print("agents-inc handles: retire needs a handle id", file=sys.stderr); return 1
        for f, data in stores:
            if args.id in data["handles"]:
                data["handles"][args.id]["state"] = "retired"
                tmp = f.with_name(f.name + ".tmp")
                tmp.write_text(json.dumps(data, indent=2), encoding="utf-8"); os.replace(tmp, f)
                print(f"handle {args.id} retired. Ask it for a handoff note first if you have not, then start a new Agent and paste the note into its prompt. Nothing was sent to the delegate.")
                return 0
        print(f"agents-inc handles: no handle {args.id} in session {session}", file=sys.stderr); return 1
    rows = [h for _, data in stores for h in data["handles"].values() if isinstance(h, dict)]
    if args.json:
        print(json.dumps({"session": session, "handles": rows})); return 0
    for h in rows:
        print(f"{h.get('id')}  {h.get('provider')}/{h.get('nickname')}  {h.get('state')}  chars {h.get('charsSent')}/{h.get('ceiling')}  restarts {h.get('restarts')} ({h.get('lastRestartReason') or 'none'})  thread {h.get('thread')}")
    return 0
OPERATOR_ONLY = ("run", "repair", "install")  # D98 amendment 2026-12-01: only dispatch is excluded from the Bash sandbox

def operator_only_refusal(command: str, argv: list[str]) -> str:
    import shlex
    return (f"agents-inc {command}: refused inside the sandbox. agents-inc run, repair and install are run by the operator in a "
            f"terminal, not by a sandboxed session. Do not retry. Ask the operator to run: agents-inc {' '.join(shlex.quote(a) for a in argv)}")

def _article(word: str) -> str: return "an" if word[:1].lower() in "aeiou" else "a"

def main(argv=None):
    parser = argparse.ArgumentParser(prog="agents-inc")
    subs = parser.add_subparsers(dest="command", required=True)
    p = subs.add_parser("install"); p.add_argument("--source"); p.add_argument("--yes", action="store_true", help="write ~/.claude/settings.json without asking"); p.add_argument("--no-sandbox-exclude", action="store_true", help="add no sandbox.excludedCommands entries"); p.add_argument("--adopt-existing-workerbee", action="store_true"); p.add_argument("--without-codex", action="store_true"); p.add_argument("--no-host-wiring", action="store_true"); p.add_argument("--no-mod", action="store_true"); p.add_argument("--agent-gate", choices=host_hook.AGENT_GATE_MODES); p.add_argument("--role", action="append", metavar="KEY=VALUE", help="store one roles item in the agents-inc settings file (VALUE default removes it); `agents-inc doctor` shows the effective values (D80)");p.add_argument("--legacy-routes", action=argparse.BooleanOptionalAction, default=None, help="keep the relay agent, mcp__agents-inc__run and @alias routes (off by default; the choice persists across repair)")
    p.add_argument("--allow-provider", action="append", choices=("gemini", "mistral", "openrouter")); p.add_argument("--allow-scope", action="append", choices=("all", "ask", "none"))
    p.add_argument("--guest-type", action="append", metavar="NICK=on|off", help="switch a Codex guest agent type on or off at install without a prompt; a switch already stored is kept (#260)")
    p = subs.add_parser("run"); p.add_argument("--model", required=True); p.add_argument("--effort", default="medium"); p.add_argument("--cwd", required=True); p.add_argument("--tools", action="store_true"); p.add_argument("--no-tools", action="store_true"); p.add_argument("--host-tools", action="store_true", help="tools off; the caller's host runs the tools the model names (the agents-inc:luna type)"); p.add_argument("--write", action="store_true"); p.add_argument("--network", action="store_true"); p.add_argument("--run-dir"); p.add_argument("--lead", metavar="RUN_DIR"); p.add_argument("--home-repo"); p.add_argument("--thread", metavar="FILE", help="keep one Codex thread in FILE: start it when missing or empty, resume it otherwise"); p.add_argument("--timeout", type=float, metavar="SECONDS", help="kill Codex after SECONDS and exit 124 (the agents-inc:luna step limit)"); p.add_argument("--prompt-file", metavar="PATH", help="read the prompt from PATH instead of stdin; stdin is then never read"); p.add_argument("--classification", choices=("public", "internal", "confidential"), help="free slug only: record the data class; with it a native deny record refuses, and confidential needs a workspace grant (D109)"); p.add_argument("--usage-out", metavar="FILE", help="free slug only: also write the per-call usage record to FILE")
    p = subs.add_parser("freehand", help="Bash-based Codex delegates for Freehand (ChatGPT login only)"); fsubs = p.add_subparsers(dest="verb", required=True); fsubs.add_parser("guide")
    p = fsubs.add_parser("run", help="brief on stdin; read-only unless --write"); p.add_argument("--model", required=True, choices=("astra", "sol", "terra", "luna")); p.add_argument("--session", required=True); p.add_argument("--agent", required=True); p.add_argument("--cwd", required=True); p.add_argument("--write", action="store_true"); p.add_argument("--timeout", type=float, metavar="SECONDS", help="kill Codex after SECONDS and exit 124")
    p = subs.add_parser("mcp", help="workspace-bound MCP server"); p.add_argument("--cwd", required=True); p.add_argument("--allow-writes", action="store_true", help="permit write tasks and host gate commands")
    p = subs.add_parser("dispatch"); p.add_argument("--rules", action="store_true", help="list every refusal rule id and statement"); p.add_argument("--print-template", action="store_true", help="print a worked slots file"); p.add_argument("--slots"); p.add_argument("--model"); p.add_argument("--effort"); p.add_argument("--cwd"); p.add_argument("--tier", choices=("grunt",), type=lambda v: "grunt" if v == "junior" else v, metavar="{junior,grunt}", help="junior (alias: grunt)"); p.add_argument("--run-dir"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--resume"); p.add_argument("--message"); p.add_argument("--home-repo"); p.add_argument("--serve", metavar="RUN_DIR"); p.add_argument("--poll-interval", type=float, default=1.0); p.add_argument("--idle-timeout", type=float, default=600.0); p.add_argument("--cancel", metavar="RUN_DIR"); p.add_argument("--wait", nargs=2, metavar=("RUN_DIR", "REQUEST_ID")); p.add_argument("--timeout", type=float, default=600.0)
    p = subs.add_parser("events", help="follow or redact live delegate events (spec 027)"); p.add_argument("verb", choices=("follow", "redact")); p.add_argument("run_dir", nargs="?")
    p = subs.add_parser("doctor"); p.add_argument("--json", action="store_true"); p.add_argument("--live-model"); p.add_argument("--probe", action="store_true", help="also run the tool-use probe for each free guest agent model (one free request each)")
    p = subs.add_parser("repair"); p.add_argument("--source"); p.add_argument("--yes", action="store_true", help="write ~/.claude/settings.json without asking"); p.add_argument("--no-sandbox-exclude", action="store_true", help="add no sandbox.excludedCommands entries"); p.add_argument("--adopt-existing-workerbee", action="store_true"); p.add_argument("--without-codex", action="store_true"); p.add_argument("--no-host-wiring", action="store_true"); p.add_argument("--no-mod", action="store_true"); p.add_argument("--agent-gate", choices=host_hook.AGENT_GATE_MODES); p.add_argument("--role", action="append", metavar="KEY=VALUE", help="store one roles item in the agents-inc settings file (VALUE default removes it); `agents-inc doctor` shows the effective values (D80)");p.add_argument("--legacy-routes", action=argparse.BooleanOptionalAction, default=None, help="keep the relay agent, mcp__agents-inc__run and @alias routes (off by default; the choice persists across repair)")
    p = subs.add_parser("unwire"); p.add_argument("--host", choices=("claude",), default="claude")
    p = subs.add_parser("hook"); p.add_argument("event", choices=("session-start", "agent-nudge", "agent-done", "native-observed")); p.add_argument("--host", choices=("claude", "codex", "gemini"))
    p = subs.add_parser("ledger", add_help=False); p.add_argument("rest", nargs=argparse.REMAINDER)
    p = subs.add_parser("models"); p.add_argument("verb", nargs="?", choices=("bump", "chain", "probe")); p.add_argument("alias", nargs="?"); p.add_argument("slug", nargs="?"); p.add_argument("extra", nargs="*"); p.add_argument("--unpin", action="store_true"); p.add_argument("--clear", action="store_true")
    p = subs.add_parser("report", help="draft a bug report or feature request for agents-inc; --submit files it"); p.add_argument("kind", choices=("bug", "feature")); p.add_argument("--title", required=True); p.add_argument("--body", required=True, help="text, or - to read stdin"); p.add_argument("--submit", action="store_true")
    p = subs.add_parser("luna", help="the native agents-inc:luna subagent type (spec 028)"); p.add_argument("verb", choices=("status", "on", "off", "begin", "end")); p.add_argument("--json", action="store_true"); p.add_argument("--session"); p.add_argument("--agent"); p.add_argument("--cwd", default="."); p.add_argument("--outcome", choices=("done", "failed", "quota-paused", "aborted")); p.add_argument("--usage", help="JSON object of step usage sums (end)"); p.add_argument("--task", help="the Agent description (begin)"); p.add_argument("--all", action="store_true", help="status of every native type (the mod reads this once at session start)")
    p = subs.add_parser("native", help="guest agent types: native subagent types answered by a non-Claude model (spec 038)"); p.add_argument("verb", choices=("status", "on", "off", "allow", "default", "deny", "begin", "end", "step", "no-verdict", "gate")); p.add_argument("target", nargs="?", help="nickname or all (on|off); provider (allow)"); p.add_argument("scope", nargs="?"); p.add_argument("--model"); p.add_argument("--provider"); p.add_argument("--effort", choices=("low", "medium", "high", "xhigh"), help="step: reasoning effort (antigravity)"); p.add_argument("--workspace"); p.add_argument("--write-dir", action="append", help="a directory the free model may write (allow; repeatable; default .scratch)"); p.add_argument("--json", action="store_true"); p.add_argument("--session"); p.add_argument("--agent"); p.add_argument("--cwd", default="."); p.add_argument("--outcome", choices=("done", "failed", "quota-paused", "aborted")); p.add_argument("--usage"); p.add_argument("--task"); p.add_argument("--timeout", type=float, metavar="SECONDS", help="step: give up on the provider after SECONDS (exit 124)"); p.add_argument("--thread", metavar="FILE", help="step: accepted and ignored; stateless models resend the whole conversation"); p.add_argument("--tool", help="no-verdict: the tool call that got no verdict"); p.add_argument("--write", action="store_true", help="gate: accepted and ignored"); p.add_argument("--bash", action="store_true", help="gate: the dispatch declares it needs Bash")
    p = subs.add_parser("handles", help="list or retire persisted delegate handles (spec 048)"); p.add_argument("verb", choices=("list", "retire")); p.add_argument("id", nargs="?"); p.add_argument("--agent"); p.add_argument("--session"); p.add_argument("--cwd", default="."); p.add_argument("--json", action="store_true")
    p = subs.add_parser("narrate", help="speak a short digest of each new Claude Code assistant message (prototype)"); p.add_argument("verb", choices=("on", "off", "status", "run")); p.add_argument("--summarizer", choices=("luna", "local"), default="luna"); p.add_argument("--voice", default="Samantha"); p.add_argument("--transcript"); p.add_argument("--decide-only", action="store_true"); p.add_argument("--once", action="store_true"); p.add_argument("--dry-run", action="store_true")
    from . import statusline as _statusline; _statusline.add_parser(subs)
    subs.add_parser("example", help="offline example: plant one defect in a temporary workspace and catch it with a gate"); subs.add_parser("rollback"); p = subs.add_parser("uninstall"); p.add_argument("--dry-run", action="store_true")
    p = subs.add_parser("caps", help="daily call caps of the free providers: show them, or set an override in settings.json (D109)"); p.add_argument("verb", nargs="?", choices=("set",)); p.add_argument("provider", nargs="?"); p.add_argument("value", nargs="?", help="a whole number from 1 to 1000000, or default"); p.add_argument("--json", action="store_true")
    args = parser.parse_args(argv); paths = _paths()
    if args.command in OPERATOR_ONLY or (args.command == "freehand" and args.verb == "run"):  # same launch as `run`
        from .dispatch import caller_sandbox  # lazy: dispatch imports from cli
        if caller_sandbox(honor_override=False):
            print(operator_only_refusal(args.command, sys.argv[1:] if argv is None else list(argv)), file=sys.stderr); return 69
    try:
        if args.command == "freehand" and args.verb == "guide":
            from . import freehand
            return freehand.guide()
        if args.command == "handles": return _handles(args)
        if args.command == "mcp":
            from . import public_mcp
            return public_mcp.serve(Path(args.cwd), args.allow_writes, sys.stdin, sys.stdout)
        if args.command == "install":
            if len(args.allow_provider or []) != len(args.allow_scope or []): parser.error("--allow-provider and --allow-scope must be paired")
            from .native import CODEX_NICKS
            for item in args.guest_type or []:
                nick, _, mode = item.partition("=")
                if nick not in CODEX_NICKS or mode not in ("on", "off"): parser.error(f"--guest-type needs NICK=on|off with NICK one of {', '.join(CODEX_NICKS)}: {item!r}")
            code = install(args)
            if code == 0:
                _install_defaults(paths, args)
                if sys.stdin.isatty() and sys.stdout.isatty() and not args.yes:
                    from . import statusline
                    statusline.offer(paths.home)
            return code
        if args.command == "luna":
            from . import luna_native  # works before the receipt check: the mod asks at every session start
            if args.verb in ("begin", "end"):
                if not args.session or not args.agent: parser.error(f"luna {args.verb} needs --session and --agent")
                if args.verb == "end" and not args.outcome: parser.error("luna end needs --outcome")
                return luna_native.run_record(paths, args.verb, args.session, args.agent, args.cwd, args.outcome, args.usage, args.task)
            if args.verb == "status" and args.all:  # one read for every native type; files only, no provider request
                import json as _json
                from . import native
                print(_json.dumps(native.status_all(paths, args.cwd))); return 0
            return luna_native.run(paths, args.verb, args.json)
        if args.command == "native":
            from . import native  # works before the receipt check, like luna: the mod asks at every session start
            return native.run_cli(paths, args)
        if args.command == "narrate":
            from .. import narrate  # works before the receipt check: the flag file and watcher need no install receipt
            return narrate.run_cli(args, paths.home)
        if args.command == "statusline":
            from . import statusline  # works before the receipt check: needs only the package data
            return statusline.run_cli(args)
        if args.command == "example":
            from . import example  # reads nothing from HOME: works before the receipt check
            return example.run()
        if args.command == "dispatch" and (args.rules or args.print_template):
            from . import rules  # reads nothing: works before the receipt check
            sys.stdout.write(rules.rules_listing() if args.rules else rules.slots_template()); return 0
        if args.command == "dispatch":
            from . import dispatch  # works from a source checkout; Codex launch loads the receipt itself
            if args.cancel: return dispatch.cancel_run(args.cancel)
            if args.wait: return dispatch.wait(args.wait[0], args.wait[1], args.timeout)
            if args.serve: return dispatch.serve(args.serve, args.poll_interval, args.idle_timeout, args.home_repo)
            if not args.dry_run:  # a stale install stops every launch before it starts; --dry-run still renders
                from .doctor import stale_refusal
                refusal = stale_refusal(paths)
                if refusal: print(refusal, file=sys.stderr); return 1
                dispatch.source_uncommitted_note(paths)  # FR-021a: one warning on stderr, never blocks
            return dispatch.run(args)
        if args.command == "events":
            from .. import live_rows  # works before the receipt check, like dispatch
            if args.verb == "redact": sys.stdout.write(live_rows.redact(sys.stdin.read())); return 0
            if not args.run_dir: parser.error("events follow needs a run directory")
            return live_rows.follow(args.run_dir, sys.stdout)
        if args.command == "models" and args.verb == "probe":
            from . import native_probe  # spec 038 T026: one free request per model; target = nickname or all
            return native_probe.run(paths, args.alias)
        if args.command == "models":
            from . import models_cmd  # works from a source checkout, before the receipt check
            return models_cmd.run(args.verb, args.alias, args.slug, unpin=args.unpin, extra=args.extra, clear=args.clear)
        if args.command == "hook": return host_hook.run(paths, args.event, args.host)
        if args.command == "report":
            from . import report  # works without an install; doctor codes only when one exists
            try:
                codes = list(check_install(paths).codes) if paths.receipt.exists() else ["WB_NOT_INSTALLED"]
            except Exception:  # a broken install is itself worth reporting
                codes = ["DOCTOR_FAILED"]
            return report.run(args.kind, args.title, args.body, args.submit, codes)
        if args.command == "ledger":
            from .. import host_ledger  # lazy: hook events must not depend on the ledger import
            return host_ledger.cli(args.rest, paths.state)
        if args.command == "doctor":
            if args.probe:
                from . import native_probe
                native_probe.run(paths, None)
            report = check_install(paths, args.live_model, live_versions=True)  # spec 047: CLI versions, 24 h record
            if args.json:
                print(json.dumps(report.as_dict()))
            else:
                if report.codes: print(" ".join(report.codes))
                elif report.untested: print("NOT READY: not tested now: " + ", ".join(report.untested))  # FR-018: never READY on an untested path
                else: print("READY")
                if "WB_REPAIR_FAILED" in report.codes:
                    try: info = json.loads(paths.state.joinpath(REPAIR_MARKER).read_text(encoding="utf-8"))
                    except (OSError, ValueError): info = {}
                    print(f"WB_REPAIR_FAILED: last {info.get('command', 'repair')} failed at {info.get('at', '?')}: {info.get('error', '?')}; run agents-inc repair from a normal terminal")
                print("agent gate: {} ({})".format(*host_hook.agent_gate_mode(paths)))
                from .doctor import item_lines
                for il in item_lines(report): print(il)
                from .. import role_defaults  # D80: effective role items and where each came from
                roles = role_defaults.load(paths.settings)
                for rl in role_defaults.show_lines(roles): print(rl)
                for rw in roles.warnings: print(f"WARNING: {rw}")
                line = luna_line(paths)
                if line: print(line)
                from . import native  # files only: one line per free guest agent model (US2 scenario 3)
                for nl in native.doctor_lines(paths): print(nl)
                for w in report.warnings: print(f"WARNING: {w}")
                if "WB_CLI_NOT_FOUND" not in (*report.codes, *report.warnings):
                    print("NOTE: Codex delegates have no network by default; a dispatch opts in with "
                          "`CODEX_NETWORK: yes` (needs CODEX_WRITE) or `agents-inc run --network` (D56).")
                from .update_check import notice
                update = notice(paths.state)
                if update: print(f"UPDATE: {update}")
            return 0 if report.ready else 1
        if args.command == "unwire":
            with LifecycleLock(paths.lock):
                removed = unwire_hooks(paths, args.host)
            target = paths.home / next(h.hooks_file for h in HOSTS if h.name == args.host)
            for line in removed: print(f"removed: {line}")
            if not removed: print(f"nothing to remove: no agents-inc hooks in {target}")
            else: print("`agents-inc repair` re-adds them; doctor reports WB_HOST_UNWIRED until then.")
            return 0
        if args.command == "caps":
            from . import bare_run  # local files only: works before the receipt check
            return bare_run.run_caps(paths, args)
        if args.command == "run":
            from .free_launch import FREE_MODELS
            if args.model in FREE_MODELS:
                from . import bare_run  # the bare-prompt route reads nothing from the receipt (spec 060, D109)
                return bare_run.run_bare(paths, args)
        if not paths.receipt.exists(): print(NOT_INSTALLED.format(paths.receipt), file=sys.stderr); return 1
        receipt = InstallReceipt.load(paths.receipt)
        if args.command == "freehand":
            from . import freehand
            return freehand.run(paths, args, receipt, _efforts(paths.current.resolve()))
        if args.command == "run":
            from .dispatch import CLAUDE_MODELS  # lazy: dispatch imports from cli
            if args.model in CLAUDE_MODELS:
                print(f"Claude aliases go through: agents-inc dispatch --model {args.model} --effort {args.effort} --cwd {args.cwd}", file=sys.stderr)
                return 2
            if args.thread and args.lead:
                print("agents-inc run: --thread cannot be combined with --lead", file=sys.stderr)
                return 2
            efforts = _efforts(paths.current.resolve())
            if args.model not in load_model_map() and args.model not in efforts:  # before any Codex lookup: an install without Codex still gets the pointer
                print(f"agents-inc run: unknown model {args.model!r}: not a Codex alias and not a Claude alias; free slugs: FREE_MODELS in agents_inc/install/free_launch.py", file=sys.stderr)
                return 2
            for flag, given in (("--classification", args.classification), ("--usage-out", args.usage_out)):
                if given:
                    print(f"agents-inc run: {flag} applies to a free slug only; {args.model} is a Codex model", file=sys.stderr)
                    return 2
            prompt_in = sys.stdin
            if args.prompt_file:  # #234: replaces stdin; stdin is never read, so piped content is ignored
                pf = Path(args.prompt_file)
                try:
                    if not pf.is_file():
                        raise OSError("not a regular file")
                    prompt_in = io.StringIO(pf.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError) as exc:
                    print(f"agents-inc run: cannot read --prompt-file {pf}: {exc}", file=sys.stderr)
                    return 2
            if args.thread:
                return run_codex_thread(Path(args.thread), args.model, args.effort, Path(args.cwd), prompt_in, receipt, efforts, args.no_tools, args.write, args.tools, Path(args.run_dir).resolve() if args.run_dir else None, home_repo=args.home_repo, network=args.network, host_tools=args.host_tools, timeout_s=args.timeout)
            return run_codex(args.model, args.effort, Path(args.cwd), prompt_in, receipt, efforts, args.no_tools, args.write, args.tools, Path(args.run_dir).resolve() if args.run_dir else None, lead_dir=Path(args.lead).resolve() if args.lead else None, home_repo=args.home_repo, network=args.network, host_tools=args.host_tools, timeout_s=args.timeout)
        if args.command == "uninstall":
            if args.dry_run:
                would_remove, would_retain = plan_uninstall(paths, receipt)
                for argv in MOD_UNINSTALL_ARGVS: print(f"would run: claude {' '.join(argv)}")
                for path in would_remove: print(f"would remove: {path}")
                for path in would_retain: print(f"would retain: {path}")
                from . import statusline
                if statusline.installed(paths.home): print("would run: agents-inc statusline remove")
                return 0
            retained = uninstall(paths, receipt)
            for line in uninstall_mod(paths): print(line)
            from . import statusline
            if statusline.installed(paths.home):  # restores the previous statusLine only while ours is still set
                try: statusline.remove(home=paths.home)
                except (OSError, ValueError) as exc: print(f"warning: status line not removed ({exc}); run `agents-inc statusline remove`")
            if retained: print("WB_CONFIG_CONFLICT: retained modified artifacts", file=sys.stderr); [print(p, file=sys.stderr) for p in sorted(retained)]; return 1
            return 0
        if args.command == "repair": return _repair(args)
        if args.command == "rollback":
            if not receipt.prior_release: raise RuntimeError("no predecessor release")
            if Path(receipt.prior_release).name == receipt.release_hash:
                raise RuntimeError(f"nothing to roll back: the predecessor is the current release {receipt.release_hash[:12]}")
            with LifecycleLock(paths.lock):
                TransactionJournal.recover(paths.journal); journal = TransactionJournal(paths.journal).begin("rollback")
                try:
                    prior = os.readlink(paths.current) if paths.current.is_symlink() else None
                    journal.apply("symlink", paths.current, prior, receipt.prior_release, lambda: (paths.current.unlink(missing_ok=True), paths.current.symlink_to(receipt.prior_release)))
                    relinked = relink_skills(paths, paths.current.resolve(), journal)
                    # Keep the receipt in step with `current`, or doctor reports WB_RELEASE_UNTRUSTED.
                    backup = paths.state / "rollback-receipt.json"; shutil.copy2(paths.receipt, backup)  # an interrupted rollback keeps its receipt
                    journal.apply("receipt", paths.receipt, str(backup), None, lambda: _restore_prior_receipt(paths, receipt.prior_release, relinked))
                    journal.commit()
                except Exception:
                    TransactionJournal.recover(paths.journal)
                    raise
            return 0
    except (OSError, ValueError, RuntimeError) as exc: print(str(exc), file=sys.stderr); return 1
if __name__ == "__main__": raise SystemExit(main())
