"""Free-tier daily call limits tracking (spec 012).

CLI: python3 -m agents_inc.free_caps probe-openrouter [--from-file]
"""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agents_inc import free_health


def _calls_today_jsonl(provider: str, today: str, usage_path: str) -> int:
    """Count usage.jsonl records for provider on UTC date today.

    Streams the file line by line. Malformed or incomplete records are
    ignored. Duplicates collapse on the ingestion identity used by
    usage_db.ingest_delegated_usage (ts, backend, model, input, output).
    """
    seen = set()
    try:
        with open(usage_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(obj, dict):
                    continue
                ts_str = obj.get("ts")
                backend = obj.get("backend")
                model = obj.get("model")
                if not ts_str or not isinstance(ts_str, str) or not backend or model == "" or backend != provider:
                    continue
                try:
                    ts = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
                except (ValueError, AttributeError):
                    continue
                # Exact ingestion uid (usage_db.ingest_delegated_usage): sha1 of the
                # str() forms, so 1 and 1.0 tokens are distinct rows there and here.
                uid = hashlib.sha1(
                    f"{ts.isoformat()}|{backend}|{model}|{obj.get('input_tokens', 0)}|{obj.get('output_tokens', 0)}".encode()
                ).hexdigest()
                utc = ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
                if utc.astimezone(timezone.utc).date().isoformat() != today:
                    continue
                seen.add(uid)
    except OSError:
        return 0
    return len(seen)


def calls_today(provider: str, now: datetime | None = None, db_path: str | None = None,
                usage_path: str | None = None) -> int:
    """Return call count for provider on current UTC date.

    Queries usage DB for rows with backend=provider and day=today.
    Falls back to health record calls_today when calls_day==today, else 0.
    Returns max of both.

    Args:
        provider: Backend provider name (e.g., "openrouter", "gemini", "mistral")
        now: Aware UTC datetime, default datetime.now(timezone.utc)
        db_path: Path to usage.db, default ~/.codex-bridge/usage.db
        usage_path: Path to usage.jsonl, default ~/.codex-bridge/usage.jsonl

    Returns:
        Integer count, or 0 if DB missing/unreadable
    """
    now = now or datetime.now(timezone.utc)
    if db_path is None:
        db_path = str(Path(os.path.expanduser("~")) / ".codex-bridge" / "usage.db")
    if usage_path is None:
        usage_path = str(Path(os.path.expanduser("~")) / ".codex-bridge" / "usage.jsonl")

    today = now.date().isoformat()

    # Try to read from usage DB
    db_count = 0
    try:
        from contextlib import closing
        with closing(sqlite3.connect(db_path)) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT COUNT(*) FROM usage WHERE backend = ? AND day = ?",
                (provider, today)
            )
            result = cursor.fetchone()
            if result:
                db_count = result[0]
    except (sqlite3.Error, FileNotFoundError, OSError):
        # DB missing or unreadable, use default 0
        pass

    # Try to read from health record
    health_count = 0
    try:
        health = free_health.load_health()
        # Each call is reported under exactly one key, so summing a provider's keys cannot double count.
        for key in free_health.backend_keys(provider):
            record = health.get(key, {})
            # Only use a health record that is for today
            if record.get("calls_day") == today:
                health_count += record.get("calls_today", 0)
    except Exception:
        pass

    jsonl_count = _calls_today_jsonl(provider, today, usage_path)

    return max(db_count, jsonl_count, health_count)


FREE_PROVIDERS = ("gemini", "mistral", "openrouter")  # this module must not import from install/
CAP_MAX = 1_000_000  # settings.json daily_caps bound (spec 060 FR-030)


def _settings_caps() -> dict:
    """The raw `daily_caps` object of ~/.config/agents-inc/settings.json; {} when missing, unreadable or not an object."""
    path = Path(os.path.expanduser("~")) / ".config" / "agents-inc" / "settings.json"
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    caps = data.get("daily_caps") if isinstance(data, dict) else None
    return caps if isinstance(caps, dict) else {}


def _settings_cap(provider: str) -> tuple[int | None, bool]:
    """(operator override, ignored). `ignored` is true when the provider has a value that is not a whole number
    from 1 to CAP_MAX (a JSON bool is not one). A name that is not a free provider is never applied. Never raises."""
    if provider not in FREE_PROVIDERS:
        return None, False
    caps = _settings_caps()
    if provider not in caps:
        return None, False
    value = caps[provider]
    if type(value) is int and 1 <= value <= CAP_MAX:
        return value, False
    return None, True


def _base_cap(provider: str) -> tuple[int | None, str]:
    """The cap without the operator override: the probed value, then routing.json."""
    caps_path = Path(os.path.expanduser("~")) / ".codex-bridge" / "free-caps.json"
    if caps_path.exists():
        try:
            with open(caps_path, encoding="utf-8") as f:
                caps_data = json.load(f)
            if provider in caps_data and "cap" in caps_data[provider]:
                return caps_data[provider]["cap"], "probed"
        except (json.JSONDecodeError, OSError, TypeError):
            pass

    from agents_inc import router
    routing_data = getattr(router, '_get_routing_data', lambda: {})()
    if routing_data:
        daily_caps = routing_data.get("daily_caps", {})
        if provider in daily_caps:
            return daily_caps[provider], "routing"

    routing_path = Path(__file__).parent / "routing.json"
    if routing_path.exists():
        try:
            with open(routing_path, encoding="utf-8") as f:
                routing_data = json.load(f)
            daily_caps = routing_data.get("daily_caps", {})
            if provider in daily_caps:
                return daily_caps[provider], "routing"
        except (json.JSONDecodeError, OSError):
            pass
    return None, "none"


def cap_source(provider: str) -> tuple[int | None, str]:
    """(cap, source) for provider. Order: operator override in settings.json `daily_caps` (source "settings"),
    the probed ~/.codex-bridge/free-caps.json value ("probed"), routing.json `daily_caps` ("routing"), else (None, "none").
    A valid settings value outranks the recorded OpenRouter limit."""
    override, _ = _settings_cap(provider)
    if override is not None:
        return override, "settings"
    return _base_cap(provider)


def cap_for(provider: str) -> int | None:
    """Return daily call cap for provider, or None if not configured (see cap_source for the order)."""
    return cap_source(provider)[0]


def _cooldown_until(provider: str, now: datetime) -> str | None:
    """The latest cooldown_until still in the future among the provider's health keys, else None."""
    try:
        health = free_health.load_health()
    except Exception:
        return None
    keys = {provider, free_health.backend_key(provider), free_health.backend_key(provider, "flash-lite")}
    latest, shown = None, None
    for key in keys:
        raw = (health.get(key) or {}).get("cooldown_until") if isinstance(health.get(key), dict) else None
        if not raw:
            continue
        try:
            until = datetime.fromisoformat(raw)
        except (ValueError, TypeError):
            continue
        until = until if until.tzinfo is not None else until.replace(tzinfo=timezone.utc)
        if until > now and (latest is None or until > latest):
            latest, shown = until, raw
    return shown


def status(now: datetime | None = None) -> dict:
    """Cap, source, today's count, reset time and cooldown for the three free providers (spec 060 data-model section 5).
    Reads local files only and never raises."""
    now = now or datetime.now(timezone.utc)
    resets = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) + timedelta(days=1)
    providers = {}
    for provider in FREE_PROVIDERS:
        cap, source = cap_source(provider)
        count = calls_today(provider, now=now)
        _, ignored = _settings_cap(provider)
        providers[provider] = {
            "cap": cap, "source": source, "calls_today": count,
            "remaining": max(0, cap - count) if isinstance(cap, int) else None,
            "cooldown_until": _cooldown_until(provider, now),
            "note": "settings value ignored" if ignored else None,
        }
    return {"date_utc": now.date().isoformat(), "resets_at": resets.isoformat(),
            "ignored": sorted(str(name) for name in _settings_caps() if name not in FREE_PROVIDERS),
            "providers": providers}


def record_call(provider: str, model: str, input_tokens: int, output_tokens: int,
                reasoning_tokens: int | None, now: datetime | None = None) -> None:
    """Append one row to ~/.codex-bridge/usage.jsonl in the wrapper shape (mode 0600 on create), so calls_today counts
    a bare-route call. `reasoning_tokens` is left out of the row when None (never a 0 stand-in). Never raises."""
    try:
        row = {"ts": (now or datetime.now(timezone.utc)).isoformat(), "backend": provider, "model": model,
               "input_tokens": input_tokens, "output_tokens": output_tokens}
        if reasoning_tokens is not None:
            row["reasoning_tokens"] = reasoning_tokens
        path = Path(os.path.expanduser("~")) / ".codex-bridge" / "usage.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except Exception:  # noqa: BLE001 - a state-file error never changes the exit code of a call that got its reply
        return


def at_cap(provider: str, now: datetime | None = None, db_path: str | None = None,
           usage_path: str | None = None) -> bool:
    """Check if provider has reached daily call limit.

    Args:
        provider: Backend provider name
        now: Aware UTC datetime, default datetime.now(timezone.utc)
        db_path: Path to usage.db, default ~/.codex-bridge/usage.db
        usage_path: Path to usage.jsonl, default ~/.codex-bridge/usage.jsonl

    Returns:
        True if calls_today >= cap, False if cap is None or calls_today < cap
    """
    cap = cap_for(provider)
    if cap is None:
        return False

    count = calls_today(provider, now=now, db_path=db_path, usage_path=usage_path)
    return count >= cap


def probe_openrouter(from_file: str | None = None) -> dict:
    """Probe OpenRouter API key limits and store result.

    Fetches key metadata (daily limits) from OpenRouter API or fixture.
    Derives daily cap: if is_free_tier true -> 50 else 1000.
    Writes result to ~/.codex-bridge/free-caps.json.

    Args:
        from_file: Path to JSON fixture file; if None, fetches from live API

    Returns:
        Dictionary with OpenRouter metadata (from data.daily_requests_limit or derived)

    Raises:
        RuntimeError: If from_file not found or if live fetch fails
    """
    data = {}

    if from_file:
        # Load from fixture
        fixture_path = Path(from_file)
        if not fixture_path.exists():
            raise RuntimeError(f"Fixture file not found: {from_file}")
        with open(fixture_path, encoding="utf-8") as f:
            fixture = json.load(f)
        data = fixture.get("data", {})
    else:
        # Fetch from live API
        api_key = (os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPEN_ROUTER_API_KEY")
                   or _read_openrouter_key())
        if not api_key:
            raise RuntimeError("No OpenRouter API key found")

        headers = {"Authorization": f"Bearer {api_key}"}
        req = urllib.request.Request("https://openrouter.ai/api/v1/key", headers=headers)
        try:
            with urllib.request.urlopen(req) as resp:
                response = json.loads(resp.read())
            data = response.get("data", {})
        except Exception as e:
            raise RuntimeError(f"Failed to probe OpenRouter: {e}")

    # Derive cap
    # From fixture: data.daily_requests_limit (e.g., 50)
    # From live API: data.limit_remaining and data.is_free_tier
    cap = None

    if "daily_requests_limit" in data:
        # Fixture path
        cap = data["daily_requests_limit"]
    elif "limit_remaining" in data:
        # Live API path (not used in tests, but for completeness)
        cap = data["limit_remaining"]
        if data.get("is_free_tier"):
            cap = 50
        else:
            cap = 1000
    else:
        # Fallback: check is_free_tier
        if data.get("is_free_tier"):
            cap = 50
        else:
            cap = 1000

    # Write to free-caps.json
    caps_dir = Path(os.path.expanduser("~")) / ".codex-bridge"
    caps_dir.mkdir(parents=True, exist_ok=True)
    caps_path = caps_dir / "free-caps.json"

    caps_data = {
        "openrouter": {
            "cap": cap,
            "source": "probe",
            "at": datetime.now(timezone.utc).isoformat(),
        }
    }

    with open(caps_path, "w", encoding="utf-8") as f:
        json.dump(caps_data, f, indent=2)

    return {"openrouter": caps_data["openrouter"]}


def _read_openrouter_key() -> str | None:
    """Read OpenRouter API key from ~/.codex-bridge/openrouter-key.

    Returns:
        API key string, or None if not found
    """
    key_path = Path(os.path.expanduser("~")) / ".codex-bridge" / "openrouter-key"
    if key_path.exists():
        try:
            with open(key_path, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            pass
    return None


def main(argv: list[str] | None = None) -> int:
    """CLI for free_caps.

    Commands:
        probe-openrouter [--from-file PATH]
            Probe OpenRouter key limits and save to free-caps.json

    Args:
        argv: Command-line arguments (default sys.argv[1:])

    Returns:
        Exit code (0 for success)
    """
    parser = argparse.ArgumentParser(prog="free_caps")
    sub = parser.add_subparsers(dest="command", required=True)

    p_probe = sub.add_parser("probe-openrouter")
    p_probe.add_argument("--from-file", default=None, help="Path to fixture JSON file")

    args = parser.parse_args(argv)

    if args.command == "probe-openrouter":
        try:
            probe_openrouter(from_file=args.from_file)
            return 0
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            return 1

    return 1


if __name__ == "__main__":
    sys.exit(main())
