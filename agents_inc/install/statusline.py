"""`agents-inc statusline install|remove|set|show|list`: the status line for downstream users.

install copies statusline.sh, statusline.d/ and the price file into a stable user directory
(repo layout kept) and points Claude Code's `statusLine` at the copied session_cache.py.
settings.json keeps every other key; a timestamped backup and a receipt with the previous
`statusLine` are written first. remove restores the previous value only while the installed
value is still in place. set/show/list read and write the user file of statusline.d/sections.py.
Standard library only.
"""
from __future__ import annotations

import datetime
import importlib.util
import json
import os
import shlex
import shutil
import sys
import tempfile
from pathlib import Path

from .. import datafiles

DEST_REL = ".local/share/agents-inc/statusline"
RECEIPT_REL = ".config/agents-inc/statusline-receipt.json"
SETTINGS_REL = ".claude/settings.json"
PRICES_REL = "skills/codex-bridge/reference/prices.json"
COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.bak", "*.orig")


def _home() -> Path:
    return Path.home()


def dest_dir(home: Path) -> Path:
    return home / DEST_REL


def receipt_path(home: Path) -> Path:
    return home / RECEIPT_REL


def settings_path(home: Path) -> Path:
    return home / SETTINGS_REL


def entry_point(dest: Path) -> Path:
    return dest / "scripts/statusline.d/session_cache.py"


def command_for(dest: Path) -> str:
    return "python3 " + shlex.quote(str(entry_point(dest)))


def source_files() -> tuple[Path, Path, Path | None]:
    """(statusline.sh, statusline.d, prices.json or None) from a checkout, a release or the package data."""
    script = datafiles.repo_file("scripts/statusline.sh")
    folder = datafiles.repo_file("scripts/statusline.d")
    try:
        prices = datafiles.repo_file(PRICES_REL)
    except FileNotFoundError:
        prices = None
    return script, folder, prices


def _sections(folder: Path | None = None):
    """Load sections.py from the installed copy when present, else from the source files."""
    path = (folder or source_files()[1]) / "sections.py"
    spec = importlib.util.spec_from_file_location("agents_inc_statusline_sections", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_json_atomic(path: Path, data, mode: int | None = None) -> None:
    path = path.resolve()  # a symlinked settings.json (dotfiles repo) is written through, not replaced by a file
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        if mode is not None:
            os.chmod(tmp, mode)
        elif path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_settings(path: Path) -> dict:
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def _backup(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.agents-inc-statusline.{stamp}.bak")
    n = 1
    while backup.exists():
        backup = path.with_name(f"{path.name}.agents-inc-statusline.{stamp}-{n}.bak"); n += 1
    shutil.copy2(path, backup)
    return backup


def copy_files(dest: Path) -> None:
    """Copy the status line into dest with the repo layout; replaces the previous copy."""
    script, folder, prices = source_files()
    stage = Path(tempfile.mkdtemp(prefix=".statusline-stage-", dir=str(dest.parent)))
    try:
        (stage / "scripts").mkdir()
        shutil.copy2(script, stage / "scripts/statusline.sh")
        os.chmod(stage / "scripts/statusline.sh", 0o755)
        shutil.copytree(folder, stage / "scripts/statusline.d", ignore=COPY_IGNORE)
        if prices is not None:
            (stage / PRICES_REL).parent.mkdir(parents=True)
            shutil.copy2(prices, stage / PRICES_REL)
        old = None
        if dest.exists():
            old = dest.with_name(dest.name + ".old-" + str(os.getpid()))
            os.replace(dest, old)
        os.replace(stage, dest)
        if old is not None:
            shutil.rmtree(old, ignore_errors=True)
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def _same_command(value, installed) -> bool:
    """True when a statusLine value still runs the installed command (other keys such as padding may differ)."""
    return isinstance(value, dict) and isinstance(installed, dict) and value.get("command") == installed.get("command")


def missing_tools() -> list[str]:
    return [tool for tool in ("bash", "jq", "python3") if shutil.which(tool) is None]


def install(home: Path | None = None, settings: Path | None = None, layout: str | None = None, out=None) -> int:
    out = out or sys.stdout
    home = home or _home()
    settings = settings or settings_path(home)
    dest = dest_dir(home)
    current = _read_settings(settings)  # an unreadable settings.json stops the install before any file is copied
    dest.parent.mkdir(parents=True, exist_ok=True)
    copy_files(dest)
    if layout:
        _sections(dest / "scripts/statusline.d").write_config({"layout": layout}, _user_config(home))
    wanted = {"type": "command", "command": command_for(dest)}
    receipt_file = receipt_path(home)
    prior = None
    if receipt_file.exists():
        try: prior = json.loads(receipt_file.read_text(encoding="utf-8"))
        except (OSError, ValueError): prior = None
    if _same_command(current.get("statusLine"), wanted):
        print(f"files refreshed in {dest}; {settings} already points at them", file=out)
        return 0
    # Re-install over our own earlier value keeps the first receipt's previous value.
    if isinstance(prior, dict) and _same_command(current.get("statusLine"), prior.get("installed")):
        previous = prior.get("previous")
    else:
        previous = current.get("statusLine")
    backup = _backup(settings)
    current["statusLine"] = wanted
    _write_json_atomic(settings, current, None if settings.exists() else 0o600)
    _write_json_atomic(receipt_file, {
        "settings": str(settings), "dest": str(dest), "installed": wanted, "previous": previous,
        "backup": str(backup) if backup else None,
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}, 0o600)
    print(f"status line installed: {dest}", file=out)
    print(f"{settings}: statusLine set (backup: {backup or 'none, the file was new'}); undo with `agents-inc statusline remove`", file=out)
    missing = missing_tools()
    if missing:
        print(f"WARNING: the status line needs {', '.join(missing)} on PATH", file=out)
    print("choose tables and layout: `agents-inc statusline list`, then `agents-inc statusline set ...`", file=out)
    return 0


def remove(home: Path | None = None, settings: Path | None = None, out=None) -> int:
    out = out or sys.stdout
    home = home or _home()
    receipt_file = receipt_path(home)
    try:
        receipt = json.loads(receipt_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("no status line receipt: nothing to remove", file=out)
        return 0
    settings = settings or Path(receipt.get("settings") or settings_path(home))
    current = _read_settings(settings)
    if _same_command(current.get("statusLine"), receipt.get("installed")):
        backup = _backup(settings)
        if receipt.get("previous") is None:
            current.pop("statusLine", None)
        else:
            current["statusLine"] = receipt["previous"]
        _write_json_atomic(settings, current)
        print(f"{settings}: statusLine restored to its value before install (backup: {backup})", file=out)
    else:
        print(f"{settings}: statusLine was changed after install; left as it is", file=out)
    dest = Path(receipt.get("dest") or dest_dir(home))
    if dest == dest_dir(home) and dest.exists():
        shutil.rmtree(dest)
        print(f"removed {dest}", file=out)
    receipt_file.unlink(missing_ok=True)
    print(f"kept your choices in {_user_config(home)} (delete it to reset)", file=out)
    return 0


def _user_config(home: Path) -> str:
    env = os.environ.get("AGENTS_INC_STATUSLINE_SECTIONS", "").strip()
    return os.path.expanduser(env) if env else str(home / ".config/agents-inc/statusline.json")


def installed(home: Path | None = None) -> bool:
    return receipt_path(home or _home()).exists()


def run_cli(args, out=None) -> int:
    try:
        return _run_cli(args, out or sys.stdout)
    except (OSError, ValueError) as exc:
        print(f"FAIL: agents-inc statusline {args.verb}: {exc}", file=sys.stderr)
        return 1


def _run_cli(args, out) -> int:
    verb = args.verb
    if verb == "install":
        return install(settings=Path(args.settings).expanduser() if args.settings else None, layout=args.layout, out=out)
    if verb == "remove":
        return remove(settings=Path(args.settings).expanduser() if args.settings else None, out=out)
    home = _home()
    dest = dest_dir(home) / "scripts/statusline.d"
    sections = _sections(dest if (dest / "sections.py").exists() else None)
    path = _user_config(home)
    if verb == "list":
        print("\n".join(sections.listing()), file=out)
        return 0
    if verb == "show":
        print("\n".join(sections.describe(path)), file=out)
        r = receipt_path(home)
        print(f"installed: {'yes, ' + str(dest_dir(home)) if r.exists() else 'no (agents-inc statusline install)'}", file=out)
        return 0
    if verb == "set":
        update = {}
        if args.layout:
            update["layout"] = args.layout
        if args.reset:
            update["sections"] = None
        elif args.names:
            err = sections.validate_names(args.names)
            if err:
                print(err, file=sys.stderr)
                return 2
            update["sections"] = list(args.names)
        if args.reset_titles:
            update["titles"] = None
        elif args.title:
            if not hasattr(sections, "title_update"):
                print("the installed status line has no titles; run `agents-inc statusline install` first", file=sys.stderr)
                return 2
            value, err = sections.title_update([item.partition("=")[::2] for item in args.title], path)
            if err:
                print(err, file=sys.stderr)
                return 2
            update["titles"] = value
        if not update:
            print("set needs section names, --layout, --title, --reset-sections or --reset-titles", file=sys.stderr)
            return 2
        sections.write_config(update, path)
        print("\n".join(sections.describe(path)), file=out)
        return 0
    return 2


def add_parser(subs) -> None:
    p = subs.add_parser("statusline", help="install, remove or configure the agents-inc Claude Code status line")
    v = p.add_subparsers(dest="verb", required=True)
    q = v.add_parser("install", help="copy the status line to ~/.local/share/agents-inc/statusline and set statusLine in ~/.claude/settings.json (backup kept)")
    q.add_argument("--settings", help="settings.json to edit (default ~/.claude/settings.json)")
    q.add_argument("--layout", choices=("session", "classic"), help="also store this layout in the user file")
    q = v.add_parser("remove", help="restore the previous statusLine and delete the copied files")
    q.add_argument("--settings", help="settings.json to edit (default: the one in the receipt)")
    q = v.add_parser("set", help="choose up to 3 tables (see list), the layout and/or table headers")
    q.add_argument("names", nargs="*", metavar="SECTION")
    q.add_argument("--layout", choices=("session", "classic"))
    q.add_argument("--title", action="append", metavar="SECTION=NAME", help="table header, at most 10 printable characters; an empty NAME restores the default (repeatable)")
    q.add_argument("--reset-titles", action="store_true", help="drop all custom table headers")
    q.add_argument("--reset-sections", dest="reset", action="store_true", help="drop the section choice (default tables)")
    v.add_parser("show", help="print the user file, its effective layout and sections, and the install state")
    v.add_parser("list", help="list the built-in sections, the custom section format and the layouts")


def offer(home: Path, stdin=None, out=None) -> None:
    """Opt-in question at the end of `agents-inc install` (TTY only, default no)."""
    stdin = stdin or sys.stdin; out = out or sys.stdout
    if installed(home) or not (home / ".claude").is_dir():
        return
    print("Optional: use the agents-inc status line in Claude Code? It replaces your statusLine setting "
          "(backup kept; `agents-inc statusline remove` undoes it). [y/N] ", end="", flush=True, file=out)
    if stdin.readline().strip().lower() in ("y", "yes"):
        try:
            install(home=home, out=out)
        except (OSError, ValueError) as exc:
            print(f"status line not installed: {exc}", file=out)
    else:
        print("skipped; run `agents-inc statusline install` any time", file=out)
