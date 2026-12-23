"""Managed host-skill links, never overwriting foreign paths."""
from __future__ import annotations
import os
from pathlib import Path
from .paths import InstallPaths
from .receipt import InstallReceipt, OwnedPath

NAMES = ("workerbee",)
RETIRED_NAMES = ("codex-bridge",)  # D114: no longer a skill. Its programs stay in the release; an install removes its links.

def install_skill_links(paths: InstallPaths, release: Path, receipt: InstallReceipt, adopt_existing_workerbee: bool = False, journal=None) -> InstallReceipt:
    owned = _retire_links(paths, receipt, journal)
    recorded = {item.path: item for item in owned}
    for directory in (paths.claude_skills, paths.codex_skills):
        directory.mkdir(parents=True, exist_ok=True)
        for name in NAMES:
            target = directory / name; desired = paths.current / "skills" / name; desired_raw = str(desired)
            if target.exists() or target.is_symlink():
                existing = os.readlink(target) if target.is_symlink() else None
                prior = recorded.get(target)
                adoptable = directory == paths.claude_skills and name == "workerbee" and target.is_symlink() and not prior
                if target.is_symlink() and prior:
                    if existing == (prior.target or desired_raw): continue
                elif adoptable and adopt_existing_workerbee:
                    owned.append(OwnedPath(target, "symlink", existing, desired_raw))
                else: raise RuntimeError(f"WB_CONFIG_CONFLICT: foreign skill path {target}")
                if journal: journal.apply("symlink", target, existing, desired_raw, target.unlink)
                else: target.unlink()
            if journal: journal.apply("symlink", target, None, desired_raw, lambda: target.symlink_to(desired_raw))
            else: target.symlink_to(desired_raw)
            if target not in {item.path for item in owned}: owned.append(OwnedPath(target, "symlink", None, desired_raw))
    return InstallReceipt(receipt.release_hash, receipt.python_path, receipt.codex_path, tuple(owned), receipt.prior_release)

def _retire_links(paths: InstallPaths, receipt: InstallReceipt, journal=None) -> list[OwnedPath]:
    """Remove the links of retired skills that we own, and return the receipt rows that stay.
    A link that somebody changed stays on disk, but its row goes: it is no longer ours."""
    retired = {directory / name: str(paths.current / "skills" / name)
               for directory in (paths.claude_skills, paths.codex_skills) for name in RETIRED_NAMES}
    kept = []
    for item in receipt.owned_paths:
        if item.path not in retired: kept.append(item); continue
        path, target = item.path, item.target or retired[item.path]
        if not path.is_symlink() or os.readlink(path) != target: continue
        if journal: journal.apply("unlink", path, target, None, path.unlink)
        else: path.unlink()
        if item.predecessor is not None:
            if journal: journal.apply("symlink", path, None, item.predecessor, lambda: path.symlink_to(item.predecessor))
            else: path.symlink_to(item.predecessor)
    return kept

def relink_skills(paths: InstallPaths, release: Path, journal=None) -> tuple[OwnedPath, ...]:
    """Rollback to a release that still has a retired skill: put back each missing link, or its doctor fails.
    Returns a receipt row for each link made. An existing path is never touched."""
    rows = []
    for directory in (paths.claude_skills, paths.codex_skills):
        for name in RETIRED_NAMES:
            path, target = directory / name, str(paths.current / "skills" / name)
            if not (release / "skills" / name / "SKILL.md").is_file() or os.path.lexists(path): continue
            directory.mkdir(parents=True, exist_ok=True)
            if journal: journal.apply("symlink", path, None, target, lambda: path.symlink_to(target))
            else: path.symlink_to(target)
            rows.append(OwnedPath(path, "symlink", None, target))
    return tuple(rows)

def restore_skill_links(paths: InstallPaths, receipt: InstallReceipt, journal=None, restored: set[Path] | None = None) -> set[Path]:
    retained: set[Path] = set()
    for item in receipt.owned_paths:
        if item.kind != "symlink": continue
        path = item.path
        if not path.is_symlink():
            if path.exists(): retained.add(path)
            continue
        if item.target is None or os.readlink(path) != item.target:
            retained.add(path); continue
        if journal: journal.apply("unlink", path, item.predecessor, None, path.unlink)
        else: path.unlink()
        if item.predecessor is not None:
            if journal: journal.apply("symlink", path, None, item.predecessor, lambda: path.symlink_to(item.predecessor))
            else: path.parent.mkdir(parents=True, exist_ok=True); path.symlink_to(item.predecessor)
            if restored is not None: restored.add(path)
    return retained
