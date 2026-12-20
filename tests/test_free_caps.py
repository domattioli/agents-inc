"""Tests for agents_inc.free_caps module (spec 012 T016)."""
import json
import os
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from tests._free012 import fixture, hermetic, parametrize, suite  # noqa: F401


class TestCallsToday:
    """Test calls_today counting: from usage DB or health record."""

    def test_calls_today_from_usage_db(self, hermetic, tmp_path):
        """calls_today reads from usage DB for current UTC day."""
        from agents_inc import free_caps

        # Setup: create usage DB with rows for today and yesterday
        db_path = tmp_path / ".codex-bridge" / "usage.db"
        db_path.parent.mkdir(parents=True)

        conn = sqlite3.connect(str(db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS usage(
                uid TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                day TEXT NOT NULL,
                backend TEXT NOT NULL,
                model TEXT,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                cache_read INTEGER DEFAULT 0,
                cache_write INTEGER DEFAULT 0,
                reasoning INTEGER DEFAULT 0
            )
        """)

        today = datetime.now(timezone.utc).date().isoformat()
        yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()

        # Add 5 entries for today
        for i in range(5):
            conn.execute(
                "INSERT INTO usage (uid, ts, day, backend, model) VALUES (?, ?, ?, ?, ?)",
                (f"uid-today-{i}", datetime.now(timezone.utc).isoformat(), today, "openrouter", "model-x"),
            )

        # Add 3 entries for yesterday
        for i in range(3):
            conn.execute(
                "INSERT INTO usage (uid, ts, day, backend, model) VALUES (?, ?, ?, ?, ?)",
                (f"uid-yesterday-{i}", datetime.now(timezone.utc).isoformat(), yesterday, "openrouter", "model-x"),
            )

        conn.commit()
        conn.close()

        # calls_today should count only today's entries
        count = free_caps.calls_today("openrouter", db_path=str(db_path))
        assert count == 5, f"Expected 5 calls today, got {count}"

    def test_calls_today_missing_db_uses_health(self, hermetic, tmp_path):
        """calls_today falls back to health record when DB missing."""
        from agents_inc import free_caps, free_health

        # Setup: create health file with calls_today for today
        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        today = datetime.now(timezone.utc).date().isoformat()
        health_data = {
            "openrouter": {
                "status": "ok",
                "calls_day": today,
                "calls_today": 7,
            }
        }
        (codex_dir / "backend-health.json").write_text(json.dumps(health_data), encoding="utf-8")

        # calls_today should use health record
        count = free_caps.calls_today("openrouter", db_path=str(codex_dir / "usage.db"))
        assert count == 7, f"Expected 7 calls from health, got {count}"

    def test_calls_today_uses_max_of_db_and_health(self, hermetic, tmp_path):
        """calls_today returns max of DB and health record."""
        from agents_inc import free_caps

        # Setup: create both DB and health
        db_path = tmp_path / ".codex-bridge" / "usage.db"
        db_path.parent.mkdir(parents=True)

        conn = sqlite3.connect(str(db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS usage(
                uid TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                day TEXT NOT NULL,
                backend TEXT NOT NULL,
                model TEXT,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                cache_read INTEGER DEFAULT 0,
                cache_write INTEGER DEFAULT 0,
                reasoning INTEGER DEFAULT 0
            )
        """)

        today = datetime.now(timezone.utc).date().isoformat()
        for i in range(3):
            conn.execute(
                "INSERT INTO usage (uid, ts, day, backend, model) VALUES (?, ?, ?, ?, ?)",
                (f"uid-{i}", datetime.now(timezone.utc).isoformat(), today, "openrouter", "model-x"),
            )
        conn.commit()
        conn.close()

        # Health has more
        today_iso = datetime.now(timezone.utc).date().isoformat()
        health_data = {
            "openrouter": {
                "status": "ok",
                "calls_day": today_iso,
                "calls_today": 8,
            }
        }
        (db_path.parent / "backend-health.json").write_text(json.dumps(health_data), encoding="utf-8")

        count = free_caps.calls_today("openrouter", db_path=str(db_path))
        assert count == 8, f"Expected max(3 from DB, 8 from health) = 8, got {count}"

    def test_calls_today_resets_on_day_boundary(self, hermetic, tmp_path, monkeypatch):
        """calls_today resets when calendar day changes in UTC."""
        from agents_inc import free_caps

        # Setup: create health with yesterday's data
        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        yesterday = (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()
        health_data = {
            "openrouter": {
                "status": "ok",
                "calls_day": yesterday,
                "calls_today": 42,  # From yesterday
            }
        }
        (codex_dir / "backend-health.json").write_text(json.dumps(health_data), encoding="utf-8")

        # calls_today should return 0 (different day)
        count = free_caps.calls_today("openrouter", db_path=str(codex_dir / "usage.db"))
        assert count == 0, f"Expected 0 for different day, got {count}"


class TestCapFor:
    """Test cap_for: read from free-caps.json or routing.json."""

    def test_cap_for_probed_wins_over_configured(self, hermetic, tmp_path):
        """cap_for returns probed cap from free-caps.json over routing.json."""
        from agents_inc import free_caps

        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        # Create free-caps.json with probed value
        caps_data = {
            "openrouter": {
                "cap": 100,
                "source": "probe",
                "at": datetime.now(timezone.utc).isoformat(),
            }
        }
        (codex_dir / "free-caps.json").write_text(json.dumps(caps_data), encoding="utf-8")

        # cap_for should return 100 (probed), not 50 (configured)
        cap = free_caps.cap_for("openrouter")
        assert cap == 100, f"Expected probed cap 100, got {cap}"

    def test_cap_for_configured_default(self, hermetic, tmp_path):
        """cap_for returns configured cap from routing.json when not probed."""
        from agents_inc import free_caps

        # No free-caps.json, so uses routing.json
        cap = free_caps.cap_for("mistral")
        # From routing.json daily_caps
        assert cap == 500, f"Expected configured cap 500 for mistral, got {cap}"

    def test_cap_for_none_if_unconfigured(self, hermetic, tmp_path):
        """cap_for returns None if provider not configured."""
        from agents_inc import free_caps

        cap = free_caps.cap_for("unknown-provider")
        assert cap is None, f"Expected None for unconfigured provider, got {cap}"


class TestAtCap:
    """Test at_cap: check if provider has reached daily limit."""

    def test_at_cap_true_at_limit(self, hermetic, tmp_path):
        """at_cap returns True when calls_today >= cap."""
        from agents_inc import free_caps

        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        # Set up usage: 50 calls today
        db_path = codex_dir / "usage.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS usage(
                uid TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                day TEXT NOT NULL,
                backend TEXT NOT NULL,
                model TEXT,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                cache_read INTEGER DEFAULT 0,
                cache_write INTEGER DEFAULT 0,
                reasoning INTEGER DEFAULT 0
            )
        """)

        today = datetime.now(timezone.utc).date().isoformat()
        for i in range(50):
            conn.execute(
                "INSERT INTO usage (uid, ts, day, backend, model) VALUES (?, ?, ?, ?, ?)",
                (f"uid-{i}", datetime.now(timezone.utc).isoformat(), today, "openrouter", "model-x"),
            )
        conn.commit()
        conn.close()

        # openrouter default cap is 50
        result = free_caps.at_cap("openrouter", db_path=str(db_path))
        assert result is True, "Expected at_cap=True when at limit"

    def test_at_cap_false_below_limit(self, hermetic, tmp_path):
        """at_cap returns False when calls_today < cap."""
        from agents_inc import free_caps

        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        # Set up usage: 10 calls today (below 50 cap)
        db_path = codex_dir / "usage.db"
        conn = sqlite3.connect(str(db_path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS usage(
                uid TEXT PRIMARY KEY,
                ts TEXT NOT NULL,
                day TEXT NOT NULL,
                backend TEXT NOT NULL,
                model TEXT,
                input_tokens INTEGER DEFAULT 0,
                output_tokens INTEGER DEFAULT 0,
                cache_read INTEGER DEFAULT 0,
                cache_write INTEGER DEFAULT 0,
                reasoning INTEGER DEFAULT 0
            )
        """)

        today = datetime.now(timezone.utc).date().isoformat()
        for i in range(10):
            conn.execute(
                "INSERT INTO usage (uid, ts, day, backend, model) VALUES (?, ?, ?, ?, ?)",
                (f"uid-{i}", datetime.now(timezone.utc).isoformat(), today, "openrouter", "model-x"),
            )
        conn.commit()
        conn.close()

        result = free_caps.at_cap("openrouter", db_path=str(db_path))
        assert result is False, "Expected at_cap=False when below limit"

    def test_at_cap_false_no_cap(self, hermetic, tmp_path):
        """at_cap returns False when cap is None."""
        from agents_inc import free_caps

        # Unconfigured provider has no cap
        result = free_caps.at_cap("unknown-provider")
        assert result is False, "Expected at_cap=False when cap is None"


class TestUsageJsonl:
    """A1: calls_today and at_cap count un-ingested usage.jsonl rows."""

    @staticmethod
    def _seed_db(path, n, day):
        conn = sqlite3.connect(str(path))
        conn.execute("""
            CREATE TABLE IF NOT EXISTS usage(
                uid TEXT PRIMARY KEY, ts TEXT NOT NULL, day TEXT NOT NULL,
                backend TEXT NOT NULL, model TEXT,
                input_tokens INTEGER DEFAULT 0, output_tokens INTEGER DEFAULT 0,
                cache_read INTEGER DEFAULT 0, cache_write INTEGER DEFAULT 0,
                reasoning INTEGER DEFAULT 0)
        """)
        for i in range(n):
            conn.execute(
                "INSERT INTO usage (uid, ts, day, backend, model) VALUES (?, ?, ?, ?, ?)",
                (f"uid-{i}", datetime.now(timezone.utc).isoformat(), day, "openrouter", "m"),
            )
        conn.commit()
        conn.close()

    @staticmethod
    def _row(ts, backend="openrouter", i=0):
        return json.dumps({"ts": ts, "backend": backend, "model": "m",
                           "input_tokens": i, "output_tokens": 1})

    def test_at_cap_sees_uningested_jsonl(self, hermetic, tmp_path):
        from agents_inc import free_caps
        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()
        now = datetime.now(timezone.utc)
        self._seed_db(codex_dir / "usage.db", 10, now.date().isoformat())
        ts = now.isoformat()
        (codex_dir / "usage.jsonl").write_text(
            "\n".join(self._row(ts, i=i) for i in range(50)) + "\n", encoding="utf-8")
        assert free_caps.at_cap("openrouter", db_path=str(codex_dir / "usage.db")) is True
        assert free_caps.calls_today("openrouter", db_path=str(codex_dir / "usage.db")) == 50

    def test_jsonl_filters_provider_day_malformed_and_duplicates(self, hermetic, tmp_path):
        from agents_inc import free_caps
        jsonl = tmp_path / "usage.jsonl"
        now = datetime.now(timezone.utc)
        ts = now.isoformat()
        yesterday = (now - timedelta(days=1)).isoformat()
        lines = [
            self._row(ts, i=1),
            self._row(ts, i=1),                      # duplicate
            self._row(ts, i=2),
            self._row(ts, backend="gemini", i=3),    # other provider
            self._row(yesterday, i=4),               # yesterday
            '{"ts": "' + ts + '", "backend": "openrouter"',  # malformed tail
        ]
        jsonl.write_text("\n".join(lines), encoding="utf-8")
        count = free_caps.calls_today("openrouter", db_path=str(tmp_path / "none.db"),
                                      usage_path=str(jsonl))
        assert count == 2
        assert free_caps.calls_today("gemini", db_path=str(tmp_path / "none.db"),
                                     usage_path=str(jsonl)) == 1

    def test_jsonl_dedupe_matches_ingestion_uid(self, hermetic, tmp_path):
        """1 and 1.0 tokens are distinct uids in usage_db ingestion, so both count here too."""
        from agents_inc import free_caps
        ts = datetime.now(timezone.utc).isoformat()
        rows = [{"ts": ts, "backend": "openrouter", "model": "m", "input_tokens": 1, "output_tokens": 1},
                {"ts": ts, "backend": "openrouter", "model": "m", "input_tokens": 1.0, "output_tokens": 1},
                {"ts": ts, "backend": "openrouter", "model": "m", "input_tokens": 1, "output_tokens": 1}]
        jsonl = tmp_path / "usage.jsonl"
        jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        assert free_caps.calls_today("openrouter", db_path=str(tmp_path / "x.db"), usage_path=str(jsonl)) == 2

    def test_jsonl_missing_is_zero(self, hermetic, tmp_path):
        from agents_inc import free_caps
        assert free_caps.calls_today("openrouter", db_path=str(tmp_path / "x.db"),
                                     usage_path=str(tmp_path / "missing.jsonl")) == 0


class TestProbeOpenRouter:
    """Test probe_openrouter: fetch and store key limits."""

    def test_probe_openrouter_from_fixture(self, hermetic, tmp_path):
        """probe_openrouter with from_file reads fixture and writes free-caps.json."""
        from agents_inc import free_caps

        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        fixture_path = Path(__file__).parent / "fixtures" / "012" / "openrouter_key_limits.json"
        result = free_caps.probe_openrouter(from_file=str(fixture_path))

        # Check result
        assert result is not None
        assert "openrouter" in result

        # Check file written
        caps_path = codex_dir / "free-caps.json"
        assert caps_path.exists(), "free-caps.json should be written"

        with open(caps_path, encoding="utf-8") as f:
            caps_data = json.load(f)

        assert "openrouter" in caps_data
        assert caps_data["openrouter"]["cap"] == 50  # daily_requests_limit from fixture

    def test_probe_openrouter_never_prints_key(self, hermetic, tmp_path, capsys, monkeypatch):
        """probe_openrouter never prints API key to stdout/stderr."""
        from agents_inc import free_caps
        import os

        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        # Set fake API key
        monkeypatch.setenv("OPEN_ROUTER_API_KEY", "sk-or-FAKE-SENTINEL-1234567890")  # restored after the test

        fixture_path = Path(__file__).parent / "fixtures" / "012" / "openrouter_key_limits.json"
        free_caps.probe_openrouter(from_file=str(fixture_path))

        captured = capsys.readouterr()
        assert "FAKE-SENTINEL-1234567890" not in captured.out, "Key found in stdout"
        assert "FAKE-SENTINEL-1234567890" not in captured.err, "Key found in stderr"
        assert "sk-or-" not in captured.out, "API key pattern found in stdout"
        assert "sk-or-" not in captured.err, "API key pattern found in stderr"

    def test_probe_openrouter_cli(self, hermetic, tmp_path, capsys):
        """CLI python3 -m agents_inc.free_caps probe-openrouter with fixture."""
        from agents_inc import free_caps
        import os

        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        fixture_path = Path(__file__).parent / "fixtures" / "012" / "openrouter_key_limits.json"

        exit_code = free_caps.main(argv=["probe-openrouter", "--from-file", str(fixture_path)])

        assert exit_code == 0, f"Expected exit 0, got {exit_code}"

        # Check file written
        caps_path = codex_dir / "free-caps.json"
        assert caps_path.exists(), "free-caps.json should be written by CLI"

        captured = capsys.readouterr()
        assert "sk-or-" not in captured.out, "API key pattern in CLI output stdout"
        assert "sk-or-" not in captured.err, "API key pattern in CLI output stderr"


class TestProbeOpenRouterFreeTier:
    """Test free-tier detection in probe_openrouter."""

    def test_probe_detects_free_tier(self, hermetic, tmp_path):
        """probe_openrouter derives cap 50 for free tier."""
        from agents_inc import free_caps

        codex_dir = tmp_path / ".codex-bridge"
        codex_dir.mkdir()

        # Fixture has is_free_tier indicator
        fixture_path = Path(__file__).parent / "fixtures" / "012" / "openrouter_key_limits.json"
        result = free_caps.probe_openrouter(from_file=str(fixture_path))

        caps_path = codex_dir / "free-caps.json"
        with open(caps_path, encoding="utf-8") as f:
            caps_data = json.load(f)

        # Free tier should have 50/day cap
        assert caps_data["openrouter"]["cap"] == 50


def _write_settings(home, data):
    path = home / ".config" / "agents-inc" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def _write_probed(home, provider, cap):
    folder = home / ".codex-bridge"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "free-caps.json").write_text(json.dumps({provider: {"cap": cap, "source": "probe"}}), encoding="utf-8")


def _jsonl_row(provider, model, n):
    return json.dumps({"ts": datetime.now(timezone.utc).isoformat(), "backend": provider, "model": model,
                       "input_tokens": n, "output_tokens": 1})


class TestSettingsOverride:
    """Spec 060: settings.json daily_caps outranks the probed and routing values (Q7)."""

    def test_order_settings_probed_routing(self, hermetic, tmp_path):
        from agents_inc import free_caps

        assert free_caps.cap_source("mistral") == (500, "routing")
        _write_probed(tmp_path, "openrouter", 100)
        assert free_caps.cap_source("openrouter") == (100, "probed")
        _write_settings(tmp_path, {"daily_caps": {"mistral": 2000, "openrouter": 7}})
        assert free_caps.cap_source("mistral") == (2000, "settings")
        # a settings value outranks the recorded OpenRouter limit, higher or lower
        assert free_caps.cap_source("openrouter") == (7, "settings")
        _write_settings(tmp_path, {"daily_caps": {"openrouter": 900}})
        assert free_caps.cap_source("openrouter") == (900, "settings")
        assert free_caps.cap_for("openrouter") == 900

    def test_no_settings_key_leaves_cap_for_unchanged(self, hermetic, tmp_path):
        from agents_inc import free_caps

        _write_settings(tmp_path, {"agent_gate": "advisory"})
        assert [free_caps.cap_for(p) for p in ("gemini", "mistral", "openrouter")] == [200, 500, 50]
        assert free_caps.cap_source("gemini") == (200, "routing")
        assert free_caps.cap_source("unknown-provider") == (None, "none")

    def test_invalid_values_are_ignored_and_noted(self, hermetic, tmp_path):
        from agents_inc import free_caps

        for bad in ("5", True, 0, -3, 1_000_001, 2.5, None, [1]):
            _write_settings(tmp_path, {"daily_caps": {"mistral": bad}})
            assert free_caps.cap_source("mistral") == (500, "routing"), bad
            assert free_caps.status()["providers"]["mistral"]["note"] == "settings value ignored", bad
        _write_settings(tmp_path, {"daily_caps": {"mistral": 1_000_000, "gemini": 1}})
        assert free_caps.cap_source("mistral") == (1_000_000, "settings")
        assert free_caps.cap_source("gemini") == (1, "settings")

    def test_non_free_provider_name_is_listed_not_applied(self, hermetic, tmp_path):
        from agents_inc import free_caps

        _write_settings(tmp_path, {"daily_caps": {"ollama": 5, "mistral": 9}})
        report = free_caps.status()
        assert report["ignored"] == ["ollama"]
        assert report["providers"]["mistral"]["cap"] == 9

    def test_unreadable_or_odd_settings_read_as_no_override(self, hermetic, tmp_path):
        from agents_inc import free_caps

        for raw in ("{not json", "[]", json.dumps({"daily_caps": "x"}), json.dumps({"daily_caps": {}}), ""):
            _write_settings(tmp_path, raw)
            assert free_caps.cap_source("mistral") == (500, "routing"), raw
        # a directory where the file should be
        path = tmp_path / ".config" / "agents-inc" / "settings.json"
        path.unlink()
        path.mkdir()
        assert free_caps.cap_source("mistral") == (500, "routing")

    def test_override_reaches_router_and_dispatch_hold(self, hermetic, tmp_path):
        from agents_inc import router
        from agents_inc.install import free_launch

        folder = tmp_path / ".codex-bridge"
        folder.mkdir(exist_ok=True)
        (folder / "usage.jsonl").write_text(_jsonl_row("mistral", "ministral-3b-latest", 1) + "\n", encoding="utf-8")
        now = datetime.now(timezone.utc)
        assert router._at_cap("mistral", now) is False
        assert free_launch.pre_launch_hold("ministral-3b-latest") is None
        _write_settings(tmp_path, {"daily_caps": {"mistral": 1}})
        assert router._at_cap("mistral", now) is True
        assert "daily call cap" in free_launch.pre_launch_hold("ministral-3b-latest")


class TestStatus:
    def test_shape_and_values(self, hermetic, tmp_path):
        from agents_inc import free_caps

        _write_settings(tmp_path, {"daily_caps": {"mistral": 2000}})
        folder = tmp_path / ".codex-bridge"
        folder.mkdir(exist_ok=True)
        (folder / "usage.jsonl").write_text(_jsonl_row("mistral", "ministral-3b-latest", 1) + "\n", encoding="utf-8")
        now = datetime(2026, 12, 20, 14, 3, tzinfo=timezone.utc)
        report = free_caps.status(now=now)
        assert report["date_utc"] == "2026-12-20"
        assert report["resets_at"] == "2026-12-21T00:00:00+00:00"
        assert report["ignored"] == []
        assert set(report["providers"]) == {"gemini", "mistral", "openrouter"}
        assert set(report["providers"]["mistral"]) == {"cap", "source", "calls_today", "remaining", "cooldown_until", "note"}
        assert report["providers"]["gemini"]["cap"] == 200 and report["providers"]["gemini"]["source"] == "routing"
        assert report["providers"]["gemini"]["remaining"] == 200
        assert report["providers"]["gemini"]["note"] is None

    def test_cooldown_and_remaining(self, hermetic, tmp_path):
        from agents_inc import free_caps, free_health

        free_health.report("mistral", "ministral-3b-latest", "rate_limited", retry_after=600)
        report = free_caps.status()["providers"]["mistral"]
        assert report["cooldown_until"] is not None
        assert report["calls_today"] == 1 and report["remaining"] == 499


class TestRecordCall:
    def test_appends_row_mode_0600_and_count_rises_by_one(self, hermetic, tmp_path):
        from agents_inc import free_caps

        path = tmp_path / ".codex-bridge" / "usage.jsonl"
        assert free_caps.calls_today("mistral") == 0
        free_caps.record_call("mistral", "ministral-3b-latest", 5210, 3, 2)
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        assert len(rows) == 1
        assert set(rows[0]) == {"ts", "backend", "model", "input_tokens", "output_tokens", "reasoning_tokens"}
        assert (rows[0]["backend"], rows[0]["model"], rows[0]["input_tokens"], rows[0]["output_tokens"],
                rows[0]["reasoning_tokens"]) == ("mistral", "ministral-3b-latest", 5210, 3, 2)
        if os.name != "nt":  # POSIX file modes do not apply on Windows
            assert oct(path.stat().st_mode & 0o777) == "0o600"
        assert free_caps.calls_today("mistral") == 1
        # distinct row identity: the Windows clock can repeat ts, and calls_today dedupes on it
        free_caps.record_call("mistral", "ministral-3b-latest", 5211, 3, None)
        assert free_caps.calls_today("mistral") == 2

    def test_unknown_reasoning_leaves_the_key_out(self, hermetic, tmp_path):
        from agents_inc import free_caps

        free_caps.record_call("gemini", "gemini-flash-lite-latest", 10, 2, None)
        row = json.loads((tmp_path / ".codex-bridge" / "usage.jsonl").read_text(encoding="utf-8").splitlines()[0])
        assert "reasoning_tokens" not in row

    def test_never_raises_on_an_unwritable_path(self, hermetic, tmp_path):
        from agents_inc import free_caps

        (tmp_path / ".codex-bridge").write_text("a file where the folder should be", encoding="utf-8")
        free_caps.record_call("mistral", "ministral-3b-latest", 1, 1, None)


class TestGeminiKeys:
    """Gemini flash and flash-lite keep apart health records; both count toward the one gemini cap."""

    def test_a_flash_lite_failure_counts_toward_the_gemini_cap(self, hermetic, tmp_path):
        from agents_inc import free_caps, free_health

        free_health.report("gemini", "gemini-flash-lite-latest", "error", message="server error")
        assert free_caps.calls_today("gemini") == 1
        free_health.report("gemini", "gemini-3.8-flash", "error", message="server error")
        assert free_caps.calls_today("gemini") == 2
        assert free_caps.status()["providers"]["gemini"]["calls_today"] == 2

    def test_a_flash_lite_success_is_not_counted_twice(self, hermetic, tmp_path):
        from agents_inc import free_caps, free_health

        free_caps.record_call("gemini", "gemini-flash-lite-latest", 10, 2, None)
        free_health.report("gemini", "gemini-flash-lite-latest", "ok")
        assert free_caps.calls_today("gemini") == 1


def load_tests(loader, tests, pattern):
    """Expose this fixture-style file to `unittest discover` (see _free012.suite)."""
    return suite(globals(), autouse=("hermetic",))
