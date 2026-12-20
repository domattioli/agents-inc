"""scripts/agy_run.py against a fake agy on PATH. HOME is a temp dir, so the real database is never opened."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import pytest

from test_collect_usage import run_collector, temp_dir, config_file, usage_db, prices_file, codex_dir  # noqa: F401

SCRIPT = Path(__file__).resolve().parents[1] / "agy_run.py"
SECRET_PROMPT, SECRET_REPLY = "PRIVATE-PROMPT-TEXT", "PRIVATE-REPLY-TEXT"
FAKE = """#!%s
import json, os, sys, time
spec = json.loads(os.environ['FAKE_AGY'])
with open(spec['argv_log'], 'w') as f:
    json.dump(sys.argv[1:], f)
time.sleep(spec.get('sleep', 0))
sys.stderr.write(spec.get('stderr', ''))
sys.stdout.write(spec.get('stdout', ''))
sys.exit(spec.get('rc', 0))
""" % sys.executable


@pytest.fixture
def agy(tmp_path):
    bindir, home = tmp_path / "bin", tmp_path / "home"
    bindir.mkdir()
    home.mkdir()
    fake = bindir / "agy"
    fake.write_text(FAKE)
    fake.chmod(0o755)

    def call(result=None, args=("--model", "claude-opus-5-5-low", "-p", SECRET_PROMPT), stdin="", **spec):
        spec["argv_log"] = str(tmp_path / "argv.json")
        if result is not None:
            spec["stdout"] = json.dumps(result, indent=2)
        env = {"HOME": str(home), "PATH": str(bindir) + ":/usr/bin:/bin", "FAKE_AGY": json.dumps(spec),
               "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run([sys.executable, str(SCRIPT), *args], input=stdin, env=env,
                              capture_output=True, text=True, timeout=60)

    call.db = home / ".codex-bridge" / "usage.db"
    call.argv = lambda: json.loads((tmp_path / "argv.json").read_text())
    call.home = home
    return call


def ok(usage, **extra):
    return {"conversation_id": "conv-1", "status": "SUCCESS", "response": SECRET_REPLY, "usage": usage, **extra}


def rows(db):
    with sqlite3.connect(db) as con:
        return con.execute("SELECT backend, model, input_tokens, output_tokens, cache_read, reasoning FROM usage"
                           " ORDER BY rowid").fetchall()


def test_prints_response_and_records_counts_only(agy):
    r = agy(ok({"input_tokens": 100, "output_tokens": 20, "thinking_tokens": 5, "total_tokens": 120}))
    assert (r.returncode, r.stdout, r.stderr) == (0, SECRET_REPLY + "\n", "")
    assert rows(agy.db) == [("gemini", "claude-opus-5-5-low", 100, 20, 0, 5)]
    assert agy.argv() == ["--model", "claude-opus-5-5-low", "--output-format", "json",
                          "--print-timeout", "600s", "--print=" + SECRET_PROMPT]
    blob = b"".join(p.read_bytes() for p in agy.db.parent.iterdir())
    assert SECRET_PROMPT.encode() not in blob and SECRET_REPLY.encode() not in blob


def test_prompt_from_stdin_and_timeout_flag(agy):
    r = agy(ok({"input_tokens": 1, "output_tokens": 1}), args=("--model", "gemini-helium-high", "--timeout", "1.5"),
            stdin="--dangerously-skip-permissions")
    assert r.returncode == 0, r.stderr
    argv = agy.argv()
    assert argv[-2:] == ["2s", "--print=--dangerously-skip-permissions"]  # prompt text can never become a flag
    assert "--dangerously-skip-permissions" not in argv


@pytest.mark.parametrize("usage,stored,noted", [
    # total_tokens settles the reading
    ({"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 80, "total_tokens": 110}, (20, 10, 80, 0), False),
    ({"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 80, "total_tokens": 190}, (100, 10, 80, 0), False),
    ({"input_tokens": 9, "output_tokens": 10, "thinking_tokens": 4, "total_tokens": 23}, (9, 14, 0, 4), False),
    # a part larger than its whole settles it
    ({"input_tokens": 5, "output_tokens": 10, "cache_read_tokens": 80}, (5, 10, 80, 0), False),
    ({"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 7}, (0, 7, 0, 7), False),
    # nothing settles it: counted as included, and said so
    ({"input_tokens": 100, "output_tokens": 10, "cache_read_tokens": 80}, (20, 10, 80, 0), True),
    ({"input_tokens": 9, "output_tokens": 10, "thinking_tokens": 4}, (9, 10, 0, 4), True),
])
def test_field_mapping(agy, usage, stored, noted):
    r = agy(ok(usage))
    assert r.returncode == 0, r.stderr
    assert rows(agy.db) == [("gemini", "claude-opus-5-5-low") + stored]
    assert ("unclear" in r.stderr) is noted


@pytest.mark.parametrize("usage", [None, {}, {"output_tokens": 3}, {"input_tokens": -1, "output_tokens": 3},
                                   {"input_tokens": "3", "output_tokens": 3},
                                   {"input_tokens": 0, "output_tokens": 0}])
def test_missing_usage_records_nothing(agy, usage):
    r = agy(ok(usage))
    assert (r.returncode, r.stdout) == (0, SECRET_REPLY + "\n")
    assert "nothing recorded" in r.stderr
    assert not agy.db.exists()


@pytest.mark.parametrize("rc,want", [(3, 3), (0, 1)])
def test_error_and_exit_code_pass_through(agy, rc, want):
    r = agy({"conversation_id": "c", "status": "ERROR", "response": "", "error": "RESOURCE_EXHAUSTED: quota",
             "duration_seconds": 0, "num_turns": 1,
             "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0}},
            rc=rc, stderr="AGY_ERROR: {\"short_error\":\"quota\"}\n")
    assert (r.returncode, r.stdout) == (want, "")
    assert "RESOURCE_EXHAUSTED: quota" in r.stderr and "AGY_ERROR" in r.stderr
    assert not agy.db.exists()


def test_non_json_output_is_not_a_response(agy):
    r = agy(stdout="unknown model, available: x\n", rc=2)
    assert (r.returncode, r.stdout) == (2, "")
    assert "unknown model" in r.stderr and not agy.db.exists()


def test_recording_failure_keeps_response(agy):
    (agy.home / ".codex-bridge").write_text("a file where the directory belongs")
    r = agy(ok({"input_tokens": 1, "output_tokens": 1}))
    assert (r.returncode, r.stdout) == (0, SECRET_REPLY + "\n")
    assert "usage not recorded" in r.stderr


def test_same_conversation_counts_once_and_missing_id_is_unique(agy):
    usage = {"input_tokens": 2, "output_tokens": 3}
    for _ in range(2):
        assert agy(ok(usage)).returncode == 0
    assert len(rows(agy.db)) == 1
    for _ in range(2):
        assert agy(ok(usage, conversation_id=None)).returncode == 0
    assert len(rows(agy.db)) == 3


def test_usage_fields_missing_agy_and_empty_prompt(agy, tmp_path):
    assert agy(ok({}), args=("--model", "m"), stdin=" \n").returncode == 2
    assert agy(ok({}), args=("--model=--yolo", "-p", "x")).returncode == 2
    (tmp_path / "bin" / "agy").unlink()
    r = agy(ok({}))
    assert r.returncode == 127 and "not on PATH" in r.stderr


def test_collector_shows_the_row_under_gemini_only(agy, temp_dir, config_file, usage_db):
    with sqlite3.connect(usage_db) as con:
        con.execute("DELETE FROM usage")
    cfg = json.loads(Path(config_file).read_text())
    cfg["usage_db"] = str(usage_db)
    Path(config_file).write_text(json.dumps(cfg))
    env_key, old = "AGENTS_INC_STATUSLINE_CONFIG", os.environ.get("AGENTS_INC_STATUSLINE_CONFIG")
    spec = {"stdout": json.dumps(ok({"input_tokens": 700, "output_tokens": 30})), "argv_log": str(temp_dir / "a")}
    env = {"HOME": str(agy.home), "PATH": str(agy.home.parent / "bin") + ":/usr/bin:/bin",
           "FAKE_AGY": json.dumps(spec), env_key: str(config_file), "PYTHONDONTWRITEBYTECODE": "1"}
    start = int(time.time()) - 60
    r = subprocess.run([sys.executable, str(SCRIPT), "--model", "claude-opus-5-5-low", "-p", "hi"], env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert os.environ.get(env_key) == old
    out = temp_dir / "out.json"
    r = run_collector(["--session-id", "s", "--session-start", str(start), "--config", str(config_file),
                       "--out", str(out), "--force"])
    assert r.returncode == 0, r.stderr
    data = json.loads(out.read_text())
    assert [row["model"] for row in data["gemini_rows"]] == ["claude-opus-5-5-low"]
    assert data["gemini_windows"]["session"]["tokens"] == 730
    assert not data["provider_windows"]["claude"].get("d1", {}).get("tokens")
