"""Spec 060 (#244): `agents-inc run --model <free slug>`, the bare-prompt route.

One request, one user message equal to the caller's bytes, no template, no JSON mode, no tools, no state. Only the reply
text goes to stdout. Each call after the run directory exists leaves `usage.json` there (and in `--usage-out`).
The key is read in-process and sent only as a request header (`native_http`). Provider error text can echo the prompt, so
it never reaches stderr, the record or the health file: only the provider, the slug, the HTTP status or `WB_` tag, and
a short class (FR-034). Decision entry: docs/DECISIONS.md D109.

Exit codes: 0 ok; 1 other failure; 2 usage refusal; 3 key missing or a classification refusal; 69 host unreachable;
75 cap, cooldown, recorded daily limit or HTTP 429; 124 timeout.
"""
from __future__ import annotations
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from agents_inc import free_caps, free_health, policy
from . import dispatch, free_launch, native, native_http
from .native_http import EXIT_BLOCKED, EXIT_FAIL, EXIT_NOT_OFFERED, EXIT_OK, EXIT_QUOTA, EXIT_TIMEOUT, EXIT_USAGE

PREFIX = "agents-inc run:"
DEFAULT_TIMEOUT_S = 120.0
# (argparse attribute, flag): flags that grant tools, writes, network, a Lead or a Codex write directory.
REFUSED = (("tools", "--tools"), ("write", "--write"), ("host_tools", "--host-tools"), ("network", "--network"),
           ("lead", "--lead"), ("run_dir", "--run-dir"), ("home_repo", "--home-repo"))
OUTCOMES = {EXIT_QUOTA: "quota-paused", EXIT_TIMEOUT: "timeout", EXIT_BLOCKED: "host-unreachable"}


def _write_json_file(path: Path, data: dict) -> None:
    """Write one JSON object and a newline, mode 0600 even when the file already exists."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        if hasattr(os, "fchmod"):  # Windows has none before Python 3.13
            os.fchmod(fh.fileno(), 0o600)
        fh.write(json.dumps(data) + "\n")


def _quiet(fn, *args, **kwargs) -> None:
    """A state-file error never changes the exit code of a call that already got its reply (or its failure)."""
    try:
        fn(*args, **kwargs)
    except Exception:  # noqa: BLE001
        return


def _read_prompt(args, stdin, err) -> str | None:
    """The prompt as text, or None after printing a refusal. `--prompt-file` wins and stdin is then never read. Bytes are
    decoded as strict UTF-8 and never trimmed or normalized (a text stream would translate \\r\\n)."""
    if getattr(args, "prompt_file", None):
        path = Path(args.prompt_file)
        try:
            if not path.is_file():
                raise OSError("not a regular file")
            raw = path.read_bytes()
        except OSError as exc:
            err.write(f"{PREFIX} cannot read --prompt-file {path}: {exc}\n")
            return None
    else:
        stream = stdin if stdin is not None else sys.stdin
        buffer = getattr(stream, "buffer", None)
        raw = buffer.read() if buffer is not None else stream.read()
    if isinstance(raw, str):
        return raw
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        where = f"--prompt-file {args.prompt_file}" if getattr(args, "prompt_file", None) else "the prompt"
        err.write(f"{PREFIX} {where} is not valid UTF-8; nothing was sent\n")
        return None


def _utc(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _hold_message(provider: str, hold: str) -> str:
    """The 75 line for a cap or a cooldown held before any request, from free_caps.status() (spec 060 plan D3 step 5)."""
    try:
        report = free_caps.status()
        row, reset = report["providers"][provider], report["resets_at"]
    except Exception:  # noqa: BLE001
        return f"{PREFIX} {provider}: {hold}; nothing was sent"
    if "cooldown" in hold:
        until = row.get("cooldown_until") or "later"
        return f"{PREFIX} {provider} is in cooldown until {until}; nothing was sent"
    return f"{PREFIX} {provider} daily cap reached ({row['calls_today']} of {row['cap']} today), resets at {reset}; nothing was sent"


def _short_class(exc: native_http.StepError, host: str) -> tuple[str, str]:
    """(identifier, class) for a failure, built from the code, the `WB_` tag or the HTTP status. Never `exc.text` beyond that."""
    tag = re.match(r"(WB_[A-Z_]+)", exc.text)
    http = re.search(r"HTTP (\d{3})", exc.text)
    ident = tag.group(1) if tag else (f"HTTP {http.group(1)}" if http else "error")
    if exc.code == EXIT_QUOTA: return ident, "rate limit"
    if exc.code == EXIT_TIMEOUT: return ident, "timeout"
    if exc.code == EXIT_BLOCKED: return ident, f"cannot reach {host}"
    if ident == "WB_NATIVE_EMPTY_REPLY": return ident, "empty reply"
    if ident == "WB_NATIVE_BAD_RESPONSE": return ident, "bad response body"
    if http and int(http.group(1)) >= 500: return ident, "server error"
    if http and 300 <= int(http.group(1)) < 400: return ident, "redirect refused"
    return ident, "provider error"


def run_bare(paths, args, stdin=None, out=None, err=None, env=None) -> int:
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    slug = args.model
    entry = free_launch.FREE_MODELS[slug]
    provider = entry.provider
    cwd = str(args.cwd)

    def refuse(text: str, code: int = EXIT_USAGE) -> int:
        err.write(f"{PREFIX} {text}\n")
        return code

    # 1. Flags and paths that need no prompt. A stale --usage-out record goes first, so no refusal leaves an old one behind.
    usage_out = Path(args.usage_out) if getattr(args, "usage_out", None) else None
    if usage_out is not None:
        try:
            usage_out.unlink(missing_ok=True)
        except OSError:
            pass  # the write at the end reports a file that cannot be replaced
    timeout = getattr(args, "timeout", None)
    if timeout is not None and not timeout > 0:
        return refuse("--timeout must be a number of seconds above 0; nothing was sent")
    for attr, flag in REFUSED:
        if getattr(args, attr, None):
            return refuse(f"{flag} has no meaning for a free model (no tools, writes, network or Lead); refused")
    if not Path(cwd).is_dir():
        return refuse(f"--cwd is not a directory: {cwd}")
    if usage_out is not None and not usage_out.parent.is_dir():
        return refuse(f"--usage-out parent directory does not exist: {usage_out.parent}")

    # 2. The prompt, unchanged.
    prompt = _read_prompt(args, stdin, err)
    if prompt is None:
        return EXIT_USAGE
    if not prompt:
        return refuse("the prompt is empty; nothing was sent")
    if len(prompt) > entry.max_input_chars:
        return refuse(f"the prompt is {len(prompt)} characters, over the {entry.max_input_chars} limit for {slug}; nothing was sent")

    # 3. Classification (only when the flag is given): a deny record refuses; confidential also needs a grant.
    classification = getattr(args, "classification", None)
    if classification:
        _, source = native.effective_authorization(paths, provider, cwd)
        if source == "workspace-deny":
            return refuse(f"a native deny record covers {cwd} for {provider}; nothing was sent", EXIT_NOT_OFFERED)
        if source == native.DAMAGED:
            return refuse(f"{native.damaged_text(paths)}; nothing was sent", EXIT_NOT_OFFERED)
        if classification == "confidential" and not (policy.is_authorized(Path(cwd)) or native.authorization(paths, provider, cwd)):
            return refuse(f"--classification confidential needs a workspace grant for {provider} in {cwd}; nothing was sent. "
                          f"Record one: agents-inc native allow {provider} --workspace {cwd} "
                          f"(or {cwd}/.workerbees/authorization.json with \"optional_providers\": true)", EXIT_NOT_OFFERED)

    # 4. The run directory.
    try:
        run_dir = (dispatch.default_parent(Path(cwd)) / dispatch.new_run_id(slug))
        run_dir.mkdir(parents=True)
        run_dir = run_dir.resolve()
    except OSError as exc:
        return refuse(f"cannot create the run directory: {exc}; nothing was sent", EXIT_FAIL)
    err.write(f"{PREFIX} run directory {run_dir}\n")

    meta: dict = {}
    stats: dict = {}
    usage: dict = {}

    def finish(code: int, outcome: str, detail: str | None = None) -> int:
        record = {"schema": 1, "ts": datetime.now(timezone.utc).isoformat(), "route": "run-bare", "provider": provider,
                  "requested_model": slug, "answering_model": meta.get("model") if outcome == "ok" else None,
                  "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                  "reasoning_tokens": meta.get("reasoning_tokens") if outcome == "ok" else None,
                  "classification": classification or None, "outcome": outcome, "detail": detail, "exit_code": code,
                  "retries": stats.get("retries", 0), "run_dir": str(run_dir)}
        for target in (run_dir / "usage.json", usage_out):
            if target is None: continue
            try:
                _write_json_file(target, record)
            except OSError as exc:
                err.write(f"{PREFIX} cannot write {target}: {exc.strerror or 'write failed'}\n")
        return code

    # 5. Holds: no request when the provider is cooling down, at its cap, or has a recorded daily limit.
    hold = free_launch.pre_launch_hold(slug)
    if hold is not None:
        text = _hold_message(provider, hold)
        err.write(text + "\n")
        return finish(EXIT_QUOTA, "quota-paused", text.removeprefix(PREFIX + " "))
    if provider == "openrouter":
        reset = native.daily_limit(paths, provider)
        if reset is not None:
            text = f"openrouter daily limit spent (recorded from an earlier answer), resets at {_utc(reset)}; nothing was sent"
            err.write(f"{PREFIX} {text}\n")
            return finish(EXIT_QUOTA, "quota-paused", text)

    # 6. The key.
    key = native_http.read_key(paths.home, provider)
    if key is None:
        text = f"no {provider} key (checked {', '.join(native_http.key_places(provider))}); nothing was sent"
        err.write(f"{PREFIX} WB_NATIVE_KEY_MISSING: {text}\n")
        return finish(EXIT_NOT_OFFERED, "key-missing", text)

    # 7. One request.
    def on_retry(n, of, wait, hdrs=None):
        shown = f" [{native_http.header_text(hdrs)}]" if hdrs else ""
        err.write(f"{PREFIX} {provider} rate limited, waiting {wait:g} s (retry {n} of {of}){shown}\n")

    try:
        policy_args = native_http.live_policy(provider, os.environ if env is None else env, native.STEP_RETRIES, paths.state)
        text, usage_found = native_http.ask(provider, slug, prompt, key, max_chars=entry.max_input_chars,
                                            timeout=DEFAULT_TIMEOUT_S if timeout is None else timeout, env=env, stats=stats,
                                            on_retry=on_retry, json_mode=False, meta=meta, **policy_args)
    except native_http.StepError as exc:
        return _failure(paths, exc, provider, slug, entry.host, key, err, finish)
    except Exception as exc:  # noqa: BLE001 - class name only: the text of an unexpected error can echo the prompt or the key
        line = f"{provider} {slug} failed: error, internal error ({type(exc).__name__})"
        err.write(f"{PREFIX} {line}\n")
        return finish(EXIT_FAIL, "error", line)

    # 8. Success. The call is counted and recorded before stdout is written, so a closed pipe cannot hide it.
    usage.update(usage_found)
    _quiet(free_caps.record_call, provider, slug, usage.get("input_tokens", 0), usage.get("output_tokens", 0), meta.get("reasoning_tokens"))
    _quiet(free_health.report, provider, slug, "ok")
    try:
        out.write(native_http.scrub(text, key))
        out.flush()
    except OSError as exc:
        line = f"{provider} {slug} answered but stdout could not be written ({type(exc).__name__})"
        err.write(f"{PREFIX} {line}\n")
        return finish(EXIT_FAIL, "error", line)
    return finish(EXIT_OK, "ok")


def _failure(paths, exc: native_http.StepError, provider: str, slug: str, host: str, key: str, err, finish) -> int:
    ident, kind = _short_class(exc, host)
    headers = getattr(exc, "headers", None) or {}
    shown = f" [rate-limit headers: {native_http.header_text(headers)}]" if headers and exc.code == EXIT_QUOTA else ""
    if exc.code == EXIT_QUOTA:
        line = f"{provider} {slug} hit a usage or rate limit ({ident})"
    else:
        line = f"{provider} {slug} failed: {ident}, {kind}"
    line = native_http.scrub(line, key)
    now = time.time()
    if exc.code == EXIT_QUOTA:
        wait = native_http.header_wait(headers, now) if headers else None
        if provider == "openrouter" and getattr(exc, "exhausted", False):
            reset = now + wait if wait is not None else (int(now // 86400) + 1) * 86400
            _quiet(native.record_daily_limit, paths, provider, reset, now)
        _quiet(free_health.report, provider, slug, "rate_limited", retry_after=wait, message=kind)
    elif exc.code not in (EXIT_USAGE, EXIT_NOT_OFFERED, EXIT_BLOCKED):  # a request was sent; an unreachable host (never delivered) is not counted
        if "HTTP 503" in ident:
            wait = native_http.header_wait(headers, now) if headers else None
            _quiet(free_health.report, provider, slug, "overloaded", retry_after=wait, message=kind)
        else:
            _quiet(free_health.report, provider, slug, "error", message=kind)
    err.write(f"{PREFIX} {line}{shown}\n")  # the record's detail carries no headers (FR-034)
    return finish(exc.code, OUTCOMES.get(exc.code, "error"), line)


# ----agents-inc caps (spec 060 FR-009, FR-031) ----

def _caps_set(paths, args, out, err) -> int:
    from .dispatch import caller_sandbox
    from .hook import write_setting
    provider, value = args.provider, args.value
    if caller_sandbox(honor_override=False):
        err.write(f"agents-inc caps: caps set is refused inside the sandbox. Do not retry. "
                  f"Ask the operator to run: agents-inc caps set {provider or '<provider>'} {value or '<N|default>'}\n")
        return EXIT_BLOCKED
    if provider not in free_caps.FREE_PROVIDERS:
        err.write(f"agents-inc caps: set needs a free provider ({', '.join(free_caps.FREE_PROVIDERS)}): {provider!r}\n")
        return EXIT_USAGE
    if value != "default" and not (value is not None and re.fullmatch(r"[0-9]+", value) and 1 <= int(value) <= free_caps.CAP_MAX):
        err.write(f"agents-inc caps: set needs a whole number from 1 to {free_caps.CAP_MAX}, or default: {value!r}\n")
        return EXIT_USAGE
    data: dict = {}
    if paths.settings.exists():
        try:
            data = json.loads(paths.settings.read_text(encoding="utf-8"))
            if not isinstance(data, dict): raise ValueError("not a JSON object")
        except (OSError, ValueError) as exc:
            err.write(f"agents-inc caps: {paths.settings} is not readable JSON: {exc}; left unchanged\n")
            return EXIT_FAIL
    current = data.get("daily_caps")
    caps = dict(current) if isinstance(current, dict) else {}
    if value == "default":
        caps.pop(provider, None)  # write_setting cannot delete a key, so an empty object stays: the reader treats {} as no override
    else:
        caps[provider] = int(value)
    try:
        write_setting(paths, "daily_caps", caps)
    except (OSError, RuntimeError) as exc:
        err.write(f"agents-inc caps: {exc}\n")
        return EXIT_FAIL
    if value == "default":  # read after the write, so it names the cap now in force and not the override just removed
        shown = f"daily_caps.{provider} override removed (default cap {free_caps.cap_source(provider)[0]})"
    else:
        shown = f"daily_caps.{provider} = {int(value)} stored"
    out.write(f"{shown} in {paths.settings}\n")
    return EXIT_OK


def run_caps(paths, args, out=None, err=None) -> int:
    """`agents-inc caps [--json]` shows every free provider's cap, its source, today's count and the reset time (local files
    only, no request, allowed in the sandbox). `agents-inc caps set <provider> <N|default>` writes the settings override."""
    out = out if out is not None else sys.stdout
    err = err if err is not None else sys.stderr
    if args.verb == "set":
        return _caps_set(paths, args, out, err)
    if args.provider or args.value:
        err.write("agents-inc caps: usage: agents-inc caps [--json] | agents-inc caps set <provider> <N|default>\n")
        return EXIT_USAGE
    report = free_caps.status()
    if args.json:
        out.write(json.dumps(report, indent=2) + "\n")
        return EXIT_OK
    for provider, row in report["providers"].items():
        cap = "none" if row["cap"] is None else row["cap"]
        remaining = "n/a" if row["remaining"] is None else row["remaining"]
        note = f", {row['note']}" if row["note"] else ""
        out.write(f"{provider}: cap {cap} ({row['source']}), today {row['calls_today']}, remaining {remaining}, "
                  f"resets {report['resets_at']}, cooldown {row['cooldown_until'] or 'none'}{note}\n")
    if report["ignored"]:
        out.write(f"ignored in settings.json daily_caps (not free providers): {', '.join(report['ignored'])}\n")
    return EXIT_OK
