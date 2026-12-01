#!/usr/bin/env python3
"""Review and optionally remove old scratch entries."""
import argparse
import fnmatch
import json
import os
from pathlib import Path
import shutil
import stat as stat_module
import subprocess
import time


def git_check(repo, args):
    try:
        result = subprocess.run(['git', *args], cwd=repo, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False)
    except OSError as exc:
        return str(exc), False
    output = result.stdout.strip()
    if result.returncode:
        return (result.stderr.strip() or output or f'exit {result.returncode}'), False
    return output, True


def inspect_entry(path):
    """Return size, newest known timestamp, repositories, and first error path."""
    try:
        stat = path.lstat()
    except OSError:
        return 0, None, [], path
    if not stat_module.S_ISDIR(stat.st_mode):
        return stat.st_size, stat.st_mtime, [], None
    total = 0
    times = []
    repos = []
    errors = []

    def onerror(error):
        errors.append(Path(error.filename) if error.filename else path)

    for directory, dirs, files in os.walk(path, followlinks=False, onerror=onerror):
        base = Path(directory)
        if '.git' in dirs or '.git' in files:
            repos.append(base)
        # Do not traverse symlinked directories.
        for name in list(dirs):
            child = base / name
            try:
                info = child.lstat()
            except OSError:
                errors.append(child)
                dirs.remove(name)
                continue
            if stat_module.S_ISLNK(info.st_mode):
                total += info.st_size
                times.append(info.st_mtime)
                dirs.remove(name)
        for name in files:
            child = base / name
            try:
                info = child.lstat()
            except OSError:
                errors.append(child)
                continue
            total += info.st_size
            times.append(info.st_mtime)
    newest = max(times) if times else (None if errors else stat.st_mtime)
    return total, newest, repos, next(iter(errors), None)


def plan(root, days, keep_patterns, now=None):
    root = Path(root)
    now = time.time() if now is None else now
    if not root.is_dir():
        return []
    entries = []
    for child in sorted(root.iterdir()):
        if child.name == 'agents-inc-runs' and child.is_dir() and not child.is_symlink():
            entries.extend(sorted(child.iterdir()))
        else:
            entries.append(child)
    result = []
    for path in entries:
        size, newest, repos, error = inspect_entry(path)
        age = max(0, (now - newest) / 86400) if newest is not None else None
        relative = path.relative_to(root).as_posix()
        match = next((pattern for pattern in keep_patterns if fnmatch.fnmatchcase(relative, pattern)), None)
        if match is not None:
            verdict, reason = 'KEEP', f'keep-list:{match}'
        elif age is not None and age < days:
            verdict, reason = 'KEEP', f'recent:{age:.1f}d'
        elif error is not None:
            verdict, reason = 'REFUSE', f'unreadable:{error.relative_to(root).as_posix()}'
        else:
            verdict, reason = 'DELETE', f'older-than:{days:g}d'
            checks = [('status', ['status', '--porcelain']), ('stash', ['stash', 'list']),
                      ('unpushed', ['log', '--branches', '--not', '--remotes', '--oneline'])]
            for repo in repos:
                for name, command in checks:
                    output, ok = git_check(repo, command)
                    if not ok or output:
                        verdict, reason = 'REFUSE', f'{repo.relative_to(root)}:{name}'
                        break
                if verdict == 'REFUSE':
                    break
        result.append(dict(verdict=verdict, size_bytes=size, size_human=human_size(size), age_days=age,
                           path=relative, reason=reason))
    return result


def human_size(size):
    value = float(size)
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if value < 1024 or unit == 'TiB':
            return f'{value:.1f} {unit}'
        value /= 1024


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path)
    parser.add_argument('--repo', type=Path, default=Path.cwd())
    parser.add_argument('--days', type=float, default=7)
    parser.add_argument('--keep-file', type=Path)
    parser.add_argument('--delete', action='store_true')
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    root = args.root if args.root is not None else args.repo / '.scratch'
    if not root.exists():
        if args.json:
            print(json.dumps({'message': f'Root missing: {root}'}))
        else:
            print(f'Root missing: {root}')
        return 0
    patterns = []
    if args.keep_file:
        patterns = [line.strip() for line in args.keep_file.read_text().splitlines()
                    if line.strip() and not line.lstrip().startswith('#')]
    checks = {}
    for name, command in [('unpushed_count', ['rev-list', '--count', '@{u}..HEAD']),
                          ('stash_list', ['stash', 'list'])]:
        output, ok = git_check(args.repo, command)
        checks[name] = {'output': output, 'ok': ok}
    entries = plan(root, args.days, patterns)
    totals = {name: sum(entry['verdict'] == name for entry in entries)
              for name in ('KEEP', 'DELETE', 'REFUSE')}
    totals['bytes_total'] = sum(entry['size_bytes'] for entry in entries)
    totals['bytes_to_delete'] = sum(entry['size_bytes'] for entry in entries if entry['verdict'] == 'DELETE')
    if not args.json:
        for name, check in checks.items():
            print(f'{name}: {check["output"]}')
        for entry in entries:
            age = f'{entry["age_days"]:.1f}d' if entry['age_days'] is not None else 'unknown'
            print(f'{entry["verdict"]} {entry["size_bytes"]} bytes ({human_size(entry["size_bytes"])}) '
                  f'{age} {entry["path"]} {entry["reason"]}')
        print(f'Totals: KEEP={totals["KEEP"]} DELETE={totals["DELETE"]} REFUSE={totals["REFUSE"]} '
              f'bytes total={totals["bytes_total"]} bytes to delete={totals["bytes_to_delete"]}')
    deleted, errors = [], []
    if args.delete:
        for entry in entries:
            if entry['verdict'] != 'DELETE':
                continue
            path = root / entry['path']
            try:
                if path.is_symlink() or not path.is_dir():
                    os.unlink(path)
                else:
                    shutil.rmtree(path)
                deleted.append(entry['path'])
            except OSError as exc:
                errors.append({'path': entry['path'], 'error': str(exc)})
    if args.json:
        print(json.dumps(dict(prechecks=checks, entries=entries, totals=totals, deleted=deleted, errors=errors)))
    else:
        for path in deleted:
            print(f'Deleted: {path}')
        for error in errors:
            print(f'Delete failed: {error["path"]}: {error["error"]}')
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
