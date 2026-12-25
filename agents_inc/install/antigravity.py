"""Opt-in, bounded Gemini text delegates through Antigravity's OAuth CLI."""
from __future__ import annotations

import argparse
import json
import math
import os
import re
from pathlib import Path
import selectors
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

MODELS = tuple(f'gemini-4-{family}-{effort}' for family, efforts in (
    ('carbon', ('low', 'medium', 'high')),
    ('neon', ('low', 'medium', 'high', 'xhigh')),
    ('hydrogen', ('low', 'medium', 'high', 'xhigh')),
) for effort in efforts)
MAX_BRIEF = 128_000
MAX_OUTPUT = 2_000_000
# Host-tools guest step (D118): agy is asked only for text and the Claude Code host runs the tools the reply names. These
# settings are passed for this session only and never saved. Whether agy applies them has not been verified against a
# live agy, so the step also reads the init event back and refuses a run that does not report them (StreamGuard).
HOST_SETTINGS = {
    'toolPermission': 'strict',
    'permissions': {'deny': ['command(*)', 'read_file(*)', 'write_file(*)', 'read_url(*)', 'execute_url(*)',
                             'download_url(*)', 'mcp(*)']},
    'allowNonWorkspaceAccess': False,
    'enableTerminalSandbox': True,
}
EXIT_OWN_TOOL = 77
EXIT_SETUP = 78
# The only tools an init event may list: each is gated by one of the deny rules above. Any other name refuses the run.
DENIED_TOOLS = frozenset(('run_command', 'view_file', 'write_to_file', 'replace_file_content',
                          'multi_replace_file_content', 'read_url_content'))
# The documented step types that are not tool use.
TEXT_STEPS = frozenset(('user_input', 'agent_response', 'checkpoint'))
ENV_KEYS = ('HOME', 'PATH', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE',
            'TMPDIR', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'SYSTEMROOT')


class DelegateError(Exception):
    def __init__(self, message, code=3):
        super().__init__(message)
        self.code = code


def environment(source=None):
    source = os.environ if source is None else source
    return {k: source[k] for k in ENV_KEYS if k in source}


def execute(argv, cwd, env, timeout, payload=b'', on_line=None):
    """Bound both output pipes and kill the complete process group on exit. `on_line` sees each stdout line as it
    arrives; an exception it raises kills the group at once."""
    with tempfile.TemporaryFile() as incoming:
        incoming.write(payload)
        incoming.seek(0)
        try:
            proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=incoming,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    start_new_session=True)
        except OSError as exc:
            raise DelegateError('Unable to start Antigravity executable') from exc
        output = [bytearray(), bytearray()]
        deadline = time.monotonic() + timeout
        sel = selectors.DefaultSelector()
        pending = bytearray()
        try:
            for n, pipe in enumerate((proc.stdout, proc.stderr)):
                os.set_blocking(pipe.fileno(), False)
                sel.register(pipe, selectors.EVENT_READ, n)
            while sel.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DelegateError('Antigravity deadline exceeded; no automatic retry', 124)
                for key, _ in sel.select(min(remaining, .1)):
                    try:
                        chunk = os.read(key.fd, 65536)
                    except (BlockingIOError, InterruptedError):
                        continue
                    if not chunk:
                        sel.unregister(key.fileobj)
                        if on_line and key.data == 0 and pending:
                            on_line(pending.decode('utf-8', 'replace'))
                        continue
                    output[key.data].extend(chunk)
                    if sum(map(len, output)) > MAX_OUTPUT:
                        raise DelegateError('Antigravity output limit exceeded')
                    if on_line and key.data == 0:
                        pending.extend(chunk)
                        *lines, rest = pending.split(b'\n')
                        pending[:] = rest
                        for line in lines:
                            on_line(line.decode('utf-8', 'replace'))
            try:
                rc = proc.wait(timeout=max(.001, deadline - time.monotonic()))
            except subprocess.TimeoutExpired as exc:
                raise DelegateError('Antigravity deadline exceeded; no automatic retry', 124) from exc
            return rc, *(bytes(x).decode('utf-8', 'replace') for x in output)
        finally:
            sel.close()
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            except PermissionError as exc:
                raise DelegateError("Unable to terminate Antigravity process group") from exc
            finally:
                proc.stdout.close()
                proc.stderr.close()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired as exc:
                raise DelegateError("Antigravity process did not terminate after kill") from exc


def quota_available(text):
    try:
        data = json.loads(text)
        if data.get('status') != 'SUCCESS':
            raise ValueError
        groups = data['command']['data']['groups']
        group = next(g for g in groups if g['name'] == 'Gemini Models')
        buckets = {b['window']: b['remaining_fraction'] for b in group['buckets']}
        for window in ('5h', 'weekly'):
            value = buckets[window]
            if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
                raise ValueError
            if value == 0:
                raise DelegateError('Gemini quota exhausted; pause without fallback', 75)
    except (ValueError, TypeError, KeyError, StopIteration, AttributeError) as exc:
        raise DelegateError('Unknown Gemini quota; refusing to send task') from exc


def parse_result(text, model):
    result, observed = None, None
    try:
        for line in text.splitlines():
            if not line.strip():
                continue
            event = json.loads(line)
            if event.get('event') == 'init':
                if observed is not None or result is not None:
                    raise ValueError('duplicate or late init')
                observed = event['init']['model']
            elif event.get('event') == 'result':
                if result is not None or observed is None:
                    raise ValueError('multiple or premature results')
                result = event['result']
        if observed != model or not isinstance(result, dict):
            raise ValueError('model or result absent')
        if result.get('status') != 'SUCCESS':
            # Do not echo raw vendor errors, which may contain task content.
            error = str(result.get('error', '')).lower()
            if any(s in error for s in ('quota', 'rate limit', 'resource_exhausted')):
                raise DelegateError('Gemini quota/rate limit; pause without fallback', 75)
            raise DelegateError('Antigravity returned unsuccessful status')
        if not isinstance(result.get('response'), str):
            raise ValueError('response type')
        identity = result.get('conversation_id')
        if not isinstance(identity, str) or not identity or len(identity) > 128 or not all(c.isalnum() or c in '-_' for c in identity):
            raise ValueError('identity')
        usage = result.get('usage')
        if usage is not None and not isinstance(usage, dict):
            raise ValueError('usage type')
        values = {}
        for key in ('input_tokens', 'output_tokens', 'thinking_tokens', 'cache_read_tokens', 'total_tokens'):
            value = usage.get(key) if usage is not None else None
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError('usage value')
            values[key] = value
        return {'provider': 'antigravity', 'model': model, 'conversation_id': identity,
                'status': 'returned', 'verified': False, 'response': result['response'], 'usage': values}
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise DelegateError('Malformed Antigravity response or model mismatch') from exc


class StreamGuard:
    """Checks each stream line of a guest step as it arrives and raises on the first one that is not safe: a permission
    mode other than strict, an active tool no deny rule covers, or any step that is not one of TEXT_STEPS."""

    def __init__(self):
        self.started = False

    def __call__(self, line):
        if not line.strip():
            return
        try:
            event = json.loads(line)
            kind = event.get('event')
        except (ValueError, AttributeError) as exc:
            raise DelegateError('Malformed Antigravity response; no automatic retry') from exc
        if kind == 'init' and not self.started:
            self._init(event.get('init'))
            self.started = True
        elif kind == 'step_update' and self.started:
            step = event.get('step_update')
            if (not isinstance(step, dict) or step.get('step_type') not in TEXT_STEPS
                    or any(k in step for k in ('tool_name', 'tool_info', 'subagent_info'))):
                raise DelegateError('WB_NATIVE_OWN_TOOL: agy took a step that is not plain text; it was stopped and '
                                    'the reply discarded', EXIT_OWN_TOOL)
        elif kind != 'result' or not self.started:
            raise DelegateError('WB_NATIVE_OWN_TOOL: agy sent an unexpected event; it was stopped and the reply '
                                'discarded', EXIT_OWN_TOOL)

    @staticmethod
    def _init(init):
        init = init if isinstance(init, dict) else {}
        mode, tools = init.get('permission_mode'), init.get('tools')
        if mode != 'strict':
            raise DelegateError('WB_NATIVE_AGY_SETUP: agy did not report the strict permission mode; it was stopped',
                                EXIT_SETUP)
        if not isinstance(tools, list) or not all(isinstance(t, str) for t in tools):
            raise DelegateError('WB_NATIVE_AGY_SETUP: agy did not report its active tools; it was stopped', EXIT_SETUP)
        active = sorted(set(tools) - DENIED_TOOLS)
        if active:
            names = ', '.join(re.sub(r'[^A-Za-z0-9_:.-]', '?', t)[:60] for t in active[:12])
            raise DelegateError(f'WB_NATIVE_AGY_SETUP: agy has active tools that no deny rule covers ({names}); '
                                'it was stopped', EXIT_SETUP)


def _json_file(path):
    """The parsed file, None when it is absent or empty. A file that cannot be read or parsed raises."""
    try:
        text = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    return json.loads(text) if text.strip() else None


def configured_extensions(home):
    """Why agy's global setup under `home` refuses a guest step: hooks, plugins or MCP servers, which agy would load and
    run beside the step. None when none is configured. A file that cannot be read counts as configured. The plugins
    that ship inside agy are not looked at unless the user's config.json turns one on."""
    base = Path(home) / '.gemini'
    roots = (base / 'config', base / 'antigravity-cli', base)
    path = base
    try:
        for root in roots:
            path = root / 'hooks.json'
            if _json_file(path):
                return f'hooks in {path}'
            path = root / 'mcp_config.json'
            data = _json_file(path)
            if data is not None and (set(data) - {'mcpServers'} or data.get('mcpServers')):
                return f'MCP servers in {path}'
            path = root / 'settings.json'
            data = _json_file(path) or {}
            for key in ('hooks', 'mcpServers', 'plugins'):
                if data.get(key):
                    return f'{key} in {path}'
            path = root / 'plugins'
            if path.is_dir() and any(not p.name.startswith('.') for p in path.iterdir()):
                return f'plugins in {path}'
        path = base / 'config' / 'plugins.json'
        data = _json_file(path) or {}
        if data.get('entries') or data.get('inherits'):
            return f'plugins in {path}'
        path = base / 'config' / 'config.json'
        plugins = (_json_file(path) or {}).get('plugins') or {}
        on = sorted(n for n, v in plugins.items() if not (isinstance(v, dict) and v.get('enabled') is False))
        if on:
            return f'enabled plugins ({", ".join(on[:8])}) in {path}'
    except (OSError, ValueError, TypeError, AttributeError):
        return f'an unreadable file or folder at {path}'
    return None


def unsupported_platform():
    """Windows: the step's process-group kill and pipe handling are POSIX only."""
    return os.name == 'nt'


def _find(executable):
    binary = shutil.which(executable or 'agy')
    if not binary:
        raise DelegateError('Antigravity agy is not installed')
    return str(Path(binary).absolute())


def _preflight(binary, cwd, env, timeout):
    """Login and quota, in the same environment and cwd as inference. Nothing of the task is sent."""
    rc, out, _ = execute([binary, 'login', '--status'], cwd, env, min(timeout, 20))
    if rc != 0 or not re.fullmatch(r'Signed in as [^\r\n]+ \(Google OAuth\)\.\s*', out):
        raise DelegateError('Google OAuth login required; task not read')
    rc, out, _ = execute([binary, 'usage', '--json'], cwd, env, min(timeout, 20))
    if rc != 0:
        raise DelegateError('Quota preflight failed; task not read')
    quota_available(out)


def _infer(binary, model, brief, cwd, env, timeout, flags=('--mode', 'plan'), on_line=None):
    payload = json.dumps({'event': 'user', 'message': {'role': 'user', 'content': brief}}).encode() + b'\n'
    argv = [binary, '--model', model, '--sandbox', *flags,
            '--input-format', 'stream-json', '--output-format', 'stream-json',
            '--print-timeout', f'{timeout}s']
    watch = {'on_line': on_line} if on_line else {}
    rc, out, err = execute(argv, cwd, env, timeout, payload, **watch)
    if rc == 0 and on_line and 'print timeout after' in err.lower():
        raise DelegateError('Antigravity print timeout; the partial reply was discarded; no automatic retry', 124)
    if rc != 0:
        if re.search(r'(?i)resource_exhausted|quota exceeded|quota exhausted|rate limit', err):
            raise DelegateError('Gemini quota/rate limit; pause without fallback', 75)
        for line in out.splitlines():
            try:
                event = json.loads(line)
                error = event.get('result', {}).get('error', '') if event.get('event') == 'result' else ''
                if re.search(r'(?i)resource_exhausted|quota|rate limit', str(error)):
                    raise DelegateError('Gemini quota/rate limit; pause without fallback', 75)
            except (ValueError, TypeError, AttributeError):
                continue
        try:
            parse_result(out, model)
        except DelegateError as exc:
            if exc.code == 75:
                raise
        if rc == 3:
            raise DelegateError('Antigravity ended on a model or agent error or a print timeout (exit 3); '
                                'no automatic retry')
        raise DelegateError('Antigravity process failed; no automatic retry')
    return out


def host_step(model, brief, timeout=300, executable=None):
    """One stateless step of a guest agent type: the whole conversation in, the model's text and usage out. The caller
    has already checked the workspace grant. Nothing starts on Windows or when agy has global hooks, plugins or MCP
    servers; a run that StreamGuard rejects is killed and its reply discarded. agy may have read the prompt by then."""
    if model not in MODELS:
        raise DelegateError('Explicit allowlisted Gemini model required')
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 1800:
        raise DelegateError('Timeout must be finite and between 0 and 1800 seconds')
    if not brief.strip():
        raise DelegateError('Brief is empty')
    if len(brief.encode()) > MAX_BRIEF:
        raise DelegateError(f'WB_NATIVE_CONTEXT_OVER: context over {MAX_BRIEF} chars; not sent', 2)
    if unsupported_platform():
        raise DelegateError('WB_NATIVE_AGY_SETUP: Antigravity guest types do not run on Windows', EXIT_SETUP)
    env = environment()
    found = configured_extensions(env.get('HOME') or Path.home())
    if found:
        raise DelegateError(f'WB_NATIVE_AGY_SETUP: agy has {found}; nothing was sent', EXIT_SETUP)
    binary = _find(executable)
    deadline = time.monotonic() + timeout

    def left():
        value = deadline - time.monotonic()
        if value <= 0:
            raise DelegateError('Antigravity deadline exceeded; no automatic retry', 124)
        return value

    with tempfile.TemporaryDirectory(prefix='agents-inc-agy-') as cwd:
        _preflight(binary, cwd, env, left())
        limit = max(1, int(left()))
        # No --mode plan: it restricts no tool that the settings leave open. --no-server: no shared CLI server, whose
        # own settings and hooks this step could not check.
        out = _infer(binary, model, brief, cwd, env, limit,
                     ('--no-server', '--settings', json.dumps(HOST_SETTINGS, separators=(',', ':'))), StreamGuard())
    result = parse_result(out, model)
    return result['response'], result['usage']


def delegate(model, workspace, allow_workspace, stream, timeout=120, executable=None):
    if model not in MODELS:
        raise DelegateError('Explicit allowlisted Gemini model required')
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 1800:
        raise DelegateError('Timeout must be finite and between 0 and 1800 seconds')
    workspace = Path(workspace).resolve()
    if not workspace.is_dir() or allow_workspace is None or Path(allow_workspace).resolve() != workspace:
        raise DelegateError('Explicit matching --allow-workspace grant required')
    binary = _find(executable)
    env = environment()
    with tempfile.TemporaryDirectory(prefix='agents-inc-agy-') as cwd:
        _preflight(binary, cwd, env, timeout)
        try:
            brief = getattr(stream, "buffer", stream).read(MAX_BRIEF + 1)
            if isinstance(brief, bytes):
                brief = brief.decode("utf-8")
        except UnicodeError as exc:
            raise DelegateError("Brief must be valid UTF-8") from exc
        if not isinstance(brief, str) or not brief.strip() or len(brief.encode()) > MAX_BRIEF:
            raise DelegateError('Brief is empty or exceeds 128000 bytes')
        return parse_result(_infer(binary, model, brief, cwd, env, timeout), model)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--record-status', action='store_true', help='record metadata-only usage in the local statusline database')
    p.add_argument('--model', required=True, choices=MODELS)
    p.add_argument('--workspace', required=True)
    p.add_argument('--allow-workspace', required=True, help='explicit authorization to send this workspace task to Google')
    p.add_argument('--timeout', type=float, default=120)
    args = p.parse_args(argv)
    try:
        result = delegate(args.model, args.workspace, args.allow_workspace, sys.stdin, args.timeout)
    except DelegateError as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    if args.record_status:
        try:
            from .antigravity_usage import record
            result["status_recorded"] = record(result)
        except (OSError, ValueError, sqlite3.Error):
            result["status_recorded"] = False
            print("Status usage recording failed; inference will not be retried", file=sys.stderr)
    print(json.dumps(result))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
