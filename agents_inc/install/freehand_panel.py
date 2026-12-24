"""Explicit, reversible Freehand 0.1.5 panel patch. No provider calls."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import tempfile

ANCHOR = '            ConditionalContainer(Window(FormattedTextControl(self._footer), height=1),'
PANEL = '''            # agents-inc statusline begin
            ConditionalContainer(Window(FormattedTextControl(
                lambda: __import__("freehand.local_statusline", fromlist=["panel"]).panel(self.host)),
                height=8, wrap_lines=False),
                filter=Condition(lambda: __import__("freehand.local_statusline", fromlist=["enabled"]).enabled()
                                 and not self.menu_visible() and not self.help)),
            # agents-inc statusline end
'''


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None


def replace_bytes(path, data):
    """Stage writes beside the target; failure before replace leaves original bytes intact."""
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.agents-inc-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        temporary.chmod(mode)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def install(home: Path, package: Path, source: Path):
    """Fail closed on an unknown layout or existing receipt; preserve all original bytes."""
    root = home / '.freehand'
    state = root / 'agents-inc-panel'
    tui = package / 'tui.py'
    config = root / 'config.json'
    helper = package / 'local_statusline.py'
    data_helper = package / 'local_statusline_data.py'
    for path in (home, package, root, state, tui, config, helper, data_helper):
        if path.is_symlink():
            raise ValueError(f'refusing symlink: {path.name}')
    if state.exists():
        raise ValueError('panel state already exists; remove the managed panel first')
    original = tui.read_text(encoding='utf-8')
    if original.count(ANCHOR) != 1 or 'freehand.local_statusline' in original:
        raise ValueError('unsupported or already patched Freehand layout')
    settings = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    if not isinstance(settings, dict):
        raise ValueError('Freehand config must be an object')
    if 'statusline_command' in settings:
        raise ValueError('existing statusline command; preserve or remove it explicitly before installing')
    renderer = source / 'scripts/statusline.sh'
    template = source / 'scripts/freehand/local_statusline.py'
    assets = source / 'scripts/statusline.d'
    if not assets.is_dir() or any(p.is_symlink() for p in assets.rglob('*')):
        raise ValueError('statusline assets missing or symlinked')
    if not renderer.is_file() or not template.is_file() or not template.with_name('local_statusline_data.py').is_file():
        raise ValueError('statusline source assets unavailable')
    patched = original.replace(ANCHOR, PANEL + ANCHOR)
    compile(patched, str(tui), 'exec')
    root.mkdir(parents=True, exist_ok=True)
    state.mkdir(mode=0o700)
    paths = {'tui': tui, 'helper': helper, 'data_helper': data_helper, 'config': config}
    receipt = {'paths': {k: str(v) for k, v in paths.items()}, 'original': {}, 'installed': {}, 'command': None}
    changed = []
    try:
        for key, path in paths.items():
            receipt['original'][key] = path.exists()
            if path.exists():
                shutil.copy2(path, state / (key + '.backup'))
        shutil.copy2(renderer, state / 'statusline.sh')
        shutil.copytree(source / 'scripts/statusline.d', state / 'statusline.d', ignore=shutil.ignore_patterns('__pycache__'))
        for key, data in (("helper", template.read_bytes()),
                          ("data_helper", template.with_name("local_statusline_data.py").read_bytes()),
                          ("tui", patched.encode("utf-8"))):
            replace_bytes(paths[key], data)
            changed.append(key)
        settings['statusline_command'] = 'bash ' + shlex.quote(str(state / 'statusline.sh'))
        receipt['command'] = settings['statusline_command']
        replace_bytes(config, (json.dumps(settings, indent=2) + '\n').encode('utf-8'))
        changed.append('config')
        receipt['installed'] = {k: digest(v) for k, v in paths.items()}
        (state / 'receipt.json').write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    except Exception:
        failures = []
        for key in reversed(changed):
            try:
                if receipt['original'][key]:
                    replace_bytes(paths[key], (state / (key + '.backup')).read_bytes())
                else:
                    paths[key].unlink(missing_ok=True)
            except OSError:
                failures.append(key)
        if failures:
            raise ValueError('rollback incomplete; preserve backups in ' + str(state))
        shutil.rmtree(state)
        raise
    return state


def remove(home: Path):
    state = home / '.freehand/agents-inc-panel'
    if state.is_symlink():
        raise ValueError('refusing symlinked panel state')
    receipt_path = state / 'receipt.json'
    if receipt_path.is_symlink():
        raise ValueError('refusing symlinked panel receipt')
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    paths = {k: Path(v) for k, v in receipt['paths'].items()}
    config = paths['config']
    if config.is_symlink():
        raise ValueError('refusing symlinked Freehand config')
    settings = json.loads(config.read_text(encoding="utf-8"))
    if not isinstance(settings, dict) or settings.get('statusline_command') != receipt['command']:
        raise ValueError('statusline command changed; restore manually using backups')
    for key, path in paths.items():
        if path.is_symlink() or (key != 'config' and digest(path) != receipt['installed'][key]):
            raise ValueError(f'{key} changed since installation; restore manually using backups')
    for key, path in paths.items():
        if key == 'config' and digest(path) != receipt['installed'][key]:
            settings.pop('statusline_command', None)
            path.write_text(json.dumps(settings, indent=2) + '\n', encoding="utf-8")
        elif receipt['original'][key]:
            shutil.copy2(state / (key + '.backup'), path)
        else:
            path.unlink(missing_ok=True)
    shutil.rmtree(state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('install', 'remove'))
    parser.add_argument('--home', type=Path, default=Path.home())
    parser.add_argument('--package', type=Path)
    args = parser.parse_args()
    try:
        if args.action == 'install':
            if args.package is None:
                parser.error('--package is required for install; use the Freehand package directory')
            install(args.home.absolute(), args.package.absolute(), Path(__file__).resolve().parents[2])
        else:
            remove(args.home.absolute())
    except (OSError, ValueError, SyntaxError) as exc:
        parser.exit(2, f'panel: {exc}\n')
    print('Panel ' + args.action + ' complete. Restart Freehand to load the change.')


if __name__ == '__main__':
    main()
