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
# Host-tools guest step (D118): agy may only answer with text; the Claude Code host runs every tool. These settings are
# passed for this session only and never saved. A deny rule takes precedence over any allow rule in the user's settings.
HOST_SETTINGS = {
    'permissions': {'deny': ['command(*)', 'read_file(*)', 'write_file(*)', 'read_url(*)', 'execute_url(*)',
                             'download_url(*)', 'mcp(*)']},
    'allowNonWorkspaceAccess': False,
    'enableTerminalSandbox': True,
}
EXIT_OWN_TOOL = 77
ENV_KEYS = ('HOME', 'PATH', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'LC_CTYPE',
            'TMPDIR', 'SSL_CERT_FILE', 'SSL_CERT_DIR', 'SYSTEMROOT')


class DelegateError(Exception):
    def __init__(self, message, code=3):
        super().__init__(message)
        self.code = code


def environment(source=None):
    source = os.environ if source is None else source
    return {k: source[k] for k in ENV_KEYS if k in source}


def execute(argv, cwd, env, timeout, payload=b''):
    """Bound both output pipes and kill the complete process group on exit."""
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
                        continue
                    output[key.data].extend(chunk)
                    if sum(map(len, output)) > MAX_OUTPUT:
                        raise DelegateError('Antigravity output limit exceeded')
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


def used_own_tool(text):
    """True when the event stream holds a step in which agy ran (or tried to run) a tool or a subagent of its own."""
    for line in text.splitlines():
        try:
            step = json.loads(line).get('step_update')
        except (ValueError, AttributeError):
            continue
        if isinstance(step, dict) and (step.get('step_type') == 'tool' or any(
                k in step for k in ('tool_name', 'tool_info', 'subagent_info'))):
            return True
    return False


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


def _infer(binary, model, brief, cwd, env, timeout, extra=()):
    payload = json.dumps({'event': 'user', 'message': {'role': 'user', 'content': brief}}).encode() + b'\n'
    argv = [binary, '--model', model, '--sandbox', '--mode', 'plan', *extra,
            '--input-format', 'stream-json', '--output-format', 'stream-json',
            '--print-timeout', f'{timeout}s']
    rc, out, err = execute(argv, cwd, env, timeout, payload)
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
        raise DelegateError('Antigravity process failed; no automatic retry')
    return out


def host_step(model, brief, timeout=300, executable=None):
    """One stateless step of a guest agent type: the whole conversation in, the model's text and usage out. The caller
    has already checked the workspace grant. A step in which agy used a tool of its own is discarded."""
    if model not in MODELS:
        raise DelegateError('Explicit allowlisted Gemini model required')
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 1800:
        raise DelegateError('Timeout must be finite and between 0 and 1800 seconds')
    if not brief.strip():
        raise DelegateError('Brief is empty')
    if len(brief.encode()) > MAX_BRIEF:
        raise DelegateError(f'WB_NATIVE_CONTEXT_OVER: context over {MAX_BRIEF} chars; not sent', 2)
    binary, env = _find(executable), environment()
    deadline = time.monotonic() + timeout

    def left():
        value = deadline - time.monotonic()
        if value <= 0:
            raise DelegateError('Antigravity deadline exceeded; no automatic retry', 124)
        return value

    with tempfile.TemporaryDirectory(prefix='agents-inc-agy-') as cwd:
        _preflight(binary, cwd, env, left())
        limit = max(1, int(left()))
        out = _infer(binary, model, brief, cwd, env, limit,
                     ('--settings', json.dumps(HOST_SETTINGS, separators=(',', ':'))))
    if used_own_tool(out):
        raise DelegateError('WB_NATIVE_OWN_TOOL: agy used a tool of its own; the reply was discarded', EXIT_OWN_TOOL)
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
