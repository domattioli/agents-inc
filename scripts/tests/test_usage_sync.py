"""Usage hub, client, Codex reader, merged collector and the all-machines line, end to end on loopback.
The hub is the real worker.js on node:sqlite. Two homes stand for two machines."""
import datetime
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "scripts/statusline.d"
SYNC, INGEST, COLLECT = D / "usage_sync.py", D / "ingest_usage.py", D / "collect_usage.py"
NOW = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def node_ok():
    node = shutil.which("node")
    if not node:
        return False
    return subprocess.run([node, "-e", "require('node:sqlite')"], capture_output=True).returncode == 0


needs_node = pytest.mark.skipif(not node_ok(), reason="needs node 22 or later with node:sqlite")


@pytest.fixture
def hub():
    env = dict(os.environ, SEND_KEY_SHA256=hashlib.sha256(b"send").hexdigest(), READ_KEY_SHA256=hashlib.sha256(b"read").hexdigest())
    p = subprocess.Popen(["node", "--no-warnings", str(ROOT / "scripts/tests/fixtures/hub_server.mjs")], stdout=subprocess.PIPE, text=True, env=env)
    yield f"http://127.0.0.1:{int(p.stdout.readline())}"
    p.kill()
    p.wait()


def ask(hub, method, path, body=None, key="read"):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(hub + path, data=data, method=method, headers={"Authorization": "Bearer " + key} if key else {})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class Machine:
    def __init__(self, tmp, name, hub, key, cloud=False):
        self.home = tmp / name
        (self.home / ".config/agents-inc").mkdir(parents=True)
        self.env = {"HOME": str(self.home), "USERPROFILE": str(self.home), "PATH": os.environ["PATH"], "NO_PROXY": "*", "TZ": "UTC", "LC_ALL": "C.UTF-8"}
        if cloud:
            self.env.update(CLAUDE_CODE_REMOTE="true", CLAUDE_CODE_REMOTE_SESSION_ID=name, AGENTS_INC_USAGE_HUB=hub, AGENTS_INC_USAGE_KEY=key)
        else:
            (self.home / ".config/agents-inc/usage-hub.json").write_text(json.dumps({"hub": hub, "key": key, "machine": name}))

    def run(self, *args, script=SYNC, ok=True, stdin=""):
        r = subprocess.run([sys.executable, str(script), *args], env=self.env, input=stdin, capture_output=True, text=True, timeout=60)
        assert not ok or r.returncode == 0, r.stderr
        return r

    def claude(self, session, calls, sub=None, when=NOW):
        folder = self.home / ".claude/projects/p"
        path = folder / f"{session}.jsonl" if not sub else folder / session / "subagents" / f"{sub}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            for mid, model, i, o, cr, cw in calls:
                f.write(json.dumps({"type": "assistant", "timestamp": when.isoformat().replace("+00:00", "Z"), "cwd": "/secret/path", "message": {
                    "id": mid, "model": model, "content": [{"type": "text", "text": "SECRET REPLY"}],
                    "usage": {"input_tokens": i, "output_tokens": o, "cache_read_input_tokens": cr, "cache_creation_input_tokens": cw}}}) + "\n")
        return path

    def codex(self, thread, totals, parent=None, model="gpt-6.2-sol", copied=()):
        path = self.home / f".codex/sessions/2026/12/21/rollout-{NOW:%Y-%m-%dT%H-%M-%S}-{'b' if parent else 'a'}-{thread}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = NOW.isoformat().replace("+00:00", "Z")
        meta = {"id": thread, "cwd": "/secret/path"}
        if parent:
            meta["forked_from_id"] = parent
        lines = [{"timestamp": stamp, "type": "session_meta", "payload": meta}, {"timestamp": stamp, "type": "turn_context", "payload": {"model": model}}]
        for i, cached, o in (*copied, *totals):
            u = {"input_tokens": i, "cached_input_tokens": cached, "output_tokens": o, "reasoning_output_tokens": 0, "total_tokens": i + o}
            lines += [{"timestamp": stamp, "type": "event_msg", "payload": {"type": "token_count", "info": {"total_token_usage": u}}}] * 2  # Codex repeats events
        path.write_text("".join(json.dumps(x) + "\n" for x in lines))

    def collect(self):
        cfg = self.home / "collector.json"
        cfg.write_text(json.dumps({"codex_state_db": str(self.home / ".codex/none.sqlite"), "codex_config_toml": ""}))
        out = self.run("--session-id", "s", "--config", str(cfg), "--out", str(self.home / "cache.json"), "--force", script=COLLECT).stdout
        return json.loads(out)


@needs_node
def test_two_machines_become_one_total(tmp_path, hub):
    mac, cloud = Machine(tmp_path, "mac", hub, "read"), Machine(tmp_path, "cse_1", hub, "send", cloud=True)
    mac.claude("m", [("msg_local_01", "claude-opus-5-6", 10, 5, 1000, 20)])
    cloud.claude("c", [("msg_cloud_01", "claude-opus-5-6", 100, 50, 5000, 200)])
    cloud.claude("c", [("msg_cloud_01", "claude-opus-5-6", 100, 50, 5000, 200), ("msg_cloud_02", "claude-haiku-5-5", 1, 1, 0, 0)], sub="agent-a")
    cloud.codex("t1", [(1000, 600, 40), (3000, 2000, 90)])
    cloud.run("push")
    mac.run("sync")
    out = mac.collect()
    opus = out["models"]["claude-opus-5-6"]
    assert opus["d1"]["tokens"] == 1035 + 5350  # the subagent file repeats a call: counted once
    assert out["models"]["claude-haiku-5-5"]["d1"]["tokens"] == 2
    assert out["models"]["gpt-6.2-sol"]["d1"]["tokens"] == 3090  # last total, not the sum of totals
    assert out["models"]["gpt-6.2-sol"]["d1"]["cost"] > 0
    w = out["fleet"]["windows"]["d1"]
    assert (w["total"], w["local"], w["cloud"], w["cloud_sessions"], w["other"]) == (1035 + 5350 + 2 + 3090, 1035, 5352 + 3090, 1, 0)
    assert w["new"] == w["total"] - 1000 - 5000 - 2000  # cache reads stay apart
    assert out["provider_windows"]["openai"]["all"]["tokens"] == 3090
    # Twice more changes nothing.
    cloud.run("push"); mac.run("sync"); mac.run("sync")
    assert mac.collect()["fleet"]["windows"]["d1"] == w


@needs_node
def test_session_cells_stay_local(tmp_path, hub):
    mac, cloud = Machine(tmp_path, "mac", hub, "read"), Machine(tmp_path, "cse_1", hub, "send", cloud=True)
    (cloud.home / ".codex-bridge").mkdir()
    (cloud.home / ".codex-bridge/usage.jsonl").write_text(json.dumps({"ts": NOW.isoformat(), "backend": "mistral", "model": "mistral-large", "input_tokens": 70, "output_tokens": 7}) + "\n")
    cloud.run("push"); mac.run("sync")
    out = json.loads(mac.run("--session-id", "s", "--session-start", str(int(NOW.timestamp()) - 3600), "--out", str(mac.home / "x.json"), "--force", script=COLLECT).stdout)
    assert out["free_windows"]["d28"]["tokens"] == 77 and out["free_windows"]["session"]["tokens"] == 0
    assert out["free_top4_d7"][0]["session"]["tokens"] == 0


@needs_node
def test_teleported_session_counts_once(tmp_path, hub):
    mac, cloud = Machine(tmp_path, "mac", hub, "read"), Machine(tmp_path, "cse_1", hub, "send", cloud=True)
    call = [("msg_moved_01", "claude-opus-5-6", 10, 10, 0, 0)]
    cloud.claude("c", call); cloud.run("push"); mac.run("sync")
    assert mac.collect()["fleet"]["windows"]["d1"]["cloud"] == 20
    mac.claude("c", call); mac.run("sync")
    w = mac.collect()["fleet"]["windows"]["d1"]
    assert (w["total"], w["local"], w["cloud"]) == (20, 20, 0)
    assert len(ask(hub, "GET", "/v1/rows")[1]["rows"]) == 1


@needs_node
def test_partial_stream_line_grows_to_the_final_count(tmp_path, hub):
    mac, cloud = Machine(tmp_path, "mac", hub, "read"), Machine(tmp_path, "cse_1", hub, "send", cloud=True)
    cloud.claude("c", [("msg_partial_1", "claude-opus-5-6", 10, 1, 0, 0)]); cloud.run("push"); mac.run("sync")
    cloud.claude("c", [("msg_partial_1", "claude-opus-5-6", 10, 400, 0, 0)]); cloud.run("push"); mac.run("sync")
    assert mac.collect()["fleet"]["windows"]["d1"]["cloud"] == 410


@needs_node
def test_only_counts_leave_the_machine(tmp_path, hub):
    cloud = Machine(tmp_path, "cse_1", hub, "send", cloud=True)
    cloud.claude("c", [("msg_private_1", "claude-opus-5-6", 1, 1, 0, 0), ("msg_private_2", "a model name with spaces: SECRET", 1, 1, 0, 0)])
    cloud.codex("t1", [(5, 0, 5)])
    cloud.run("push")
    rows = ask(hub, "GET", "/v1/rows")[1]["rows"]
    assert len(rows) == 3 and "SECRET" not in json.dumps(rows).upper() and "PATH" not in json.dumps(rows).upper()
    assert set(rows[0]) == {"uid", "seq", "machine", "kind", "ts", "backend", "model", "i", "o", "cr", "cw", "r"}


@needs_node
def test_hub_keys_and_refusals(hub):
    row = {"uid": "msg_12345678", "ts": NOW.isoformat(), "backend": "claude", "model": "m", "i": 1}
    send = lambda r, key="send", kind="cloud": ask(hub, "POST", "/v1/rows", {"machine": "x", "kind": kind, "rows": [r]}, key)[0]
    assert ask(hub, "GET", "/v1/rows", key=None)[0] == 401 and ask(hub, "GET", "/v1/rows", key="wrong")[0] == 401
    assert ask(hub, "GET", "/v1/rows", key="send")[0] == 403
    assert send(row) == 200
    for bad in ({**row, "prompt": "text"}, {**row, "model": "free text here"}, {**row, "i": -1}, {**row, "i": "1"}, {**row, "uid": "a b c d e f g"}, {**row, "ts": "2099-01-01T00:00:00Z"}):
        assert send(bad) == 400, bad
    assert send(row, kind="phone") == 400
    # A smaller count never replaces a larger one, and the first machine keeps the row.
    ask(hub, "POST", "/v1/rows", {"machine": "y", "kind": "local", "rows": [{**row, "i": 0}]}, "read")
    got = ask(hub, "GET", "/v1/rows")[1]["rows"]
    assert (got[0]["i"], got[0]["machine"]) == (1, "x")


@needs_node
def test_offline_keeps_the_last_numbers(tmp_path, hub):
    mac, cloud = Machine(tmp_path, "mac", hub, "read"), Machine(tmp_path, "cse_1", hub, "send", cloud=True)
    cloud.claude("c", [("msg_cloud_01", "claude-opus-5-6", 100, 0, 0, 0)]); cloud.run("push"); mac.run("sync")
    (mac.home / ".config/agents-inc/usage-hub.json").write_text(json.dumps({"hub": "http://127.0.0.1:9", "key": "read", "machine": "mac"}))
    assert mac.run("sync", ok=False).returncode == 1
    f = mac.collect()["fleet"]
    assert f["windows"]["d1"]["cloud"] == 100 and f["error"] and f["synced_at"]


def test_codex_fork_does_not_count_its_parent_again(tmp_path):
    m = Machine(tmp_path, "mac", "http://127.0.0.1:9", "k")
    m.codex("parent", [(100, 50, 10), (300, 100, 20)])
    m.codex("child", [(700, 300, 60)], parent="parent", copied=[(100, 50, 10), (300, 100, 20)])
    m.run("--codex", script=INGEST)
    rows = sqlite3.connect(m.home / ".codex-bridge/usage.db").execute("SELECT uid, input_tokens, cache_read, output_tokens FROM codex_usage ORDER BY rowid").fetchall()
    assert [r[1:] for r in rows] == [(50, 50, 10), (150, 50, 10), (200, 200, 40)]
    assert sum(sum(r[1:]) for r in rows) == 760  # the child's final total holds the parent's calls once


def test_no_hub_means_no_change(tmp_path):
    m = Machine(tmp_path, "mac", "x", "k")
    (m.home / ".config/agents-inc/usage-hub.json").unlink()
    assert "no usage hub" in m.run("sync").stdout
    m.claude("m", [("msg_local_01", "claude-opus-5-6", 1, 1, 0, 0)]); m.run(script=INGEST)
    assert m.collect()["fleet"] is None


def test_plain_http_hub_is_refused(tmp_path):
    m = Machine(tmp_path, "mac", "http://example.com", "k")
    assert "no usage hub" in m.run("sync").stdout


def test_setup_keeps_keys_private_and_stable(tmp_path):
    m = Machine(tmp_path, "mac", "x", "k")
    path = m.home / ".config/agents-inc/usage-hub.json"
    path.unlink()
    first = m.run("setup", "--hub", "https://hub.example", "--machine", "My Mac", "--no-clipboard").stdout
    saved = json.loads(path.read_text())
    assert saved["key"] not in first and saved["send_key"] not in first and saved["machine"] == "My-Mac"
    assert hashlib.sha256(saved["send_key"].encode()).hexdigest() in first
    if os.name == "posix":
        assert path.stat().st_mode & 0o077 == 0
    m.run("setup", "--hub", "https://hub2.example", "--no-clipboard")
    assert json.loads(path.read_text())["key"] == saved["key"]


@needs_node
@pytest.mark.skipif(os.name != "posix", reason="shell hook")
def test_packed_plugin_sends_from_the_cloud_only(tmp_path, hub):
    sys.path.insert(0, str(ROOT / "scripts"))
    import build_usage_plugin
    pack = build_usage_plugin.build(tmp_path / "usage-sync.zip")
    with zipfile.ZipFile(pack) as z:
        z.extractall(tmp_path / "plugin")
    cloud, mac = Machine(tmp_path, "cse_9", hub, "send", cloud=True), Machine(tmp_path, "mac", hub, "read")
    for m in (cloud, mac):
        m.claude("c", [(f"msg_{m.home.name}_01", "claude-opus-5-6", 3, 4, 0, 0)])
        r = subprocess.run(["sh", str(tmp_path / "plugin/run.sh"), "now"], env=m.env, input="{}", capture_output=True, text=True, timeout=60)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    end = time.time() + 20
    while not (rows := ask(hub, "GET", "/v1/rows")[1]["rows"]) and time.time() < end:
        time.sleep(0.3)
    time.sleep(1)  # room for a wrong second row from the computer
    assert [r["machine"] for r in ask(hub, "GET", "/v1/rows")[1]["rows"]] == ["cloud:cse_9"]


@pytest.mark.skipif(os.name != "posix" or not shutil.which("jq"), reason="needs bash and jq")
def test_line_shows_all_machines_and_fits(tmp_path):
    m = Machine(tmp_path, "mac", "x", "k")
    (m.home / ".config/agents-inc/usage-hub.json").unlink()
    win = {"total": 412_000_000, "new": 14_000_000, "local": 180_000_000, "cloud": 232_000_000, "cloud_sessions": 6, "other": 0, "other_machines": 0, "cache_read": 0}
    fleet = {"machine": "MyMac", "synced_at": int(datetime.datetime.now().timestamp()) - 120, "error": None, "windows": {"d1": win, "d7": win}}
    cache = m.home / ".claude/statusline-cache/s.json"
    cache.parent.mkdir(parents=True)
    out = m.collect()
    def draw(f, columns="200"):
        cache.write_text(json.dumps({**out, "session_id": "s", "generated_at": int(datetime.datetime.now().timestamp()), "fleet": f}))
        env = {**m.env, "NO_COLOR": "1", "COLUMNS": columns}
        return subprocess.run(["bash", str(ROOT / "scripts/statusline.sh")], env=env, input='{"session_id":"s","cwd":"/"}', capture_output=True, text=True, timeout=60).stdout.split("\n")
    plain, lines = draw(None), draw(fleet)
    assert lines[:-1] == plain  # the box is unchanged
    assert lines[-1].startswith("ALL MACHINES  1D 412M (14.0M new) = MyMac 180M + cloud 232M (6 sessions)")
    assert lines[-1].endswith("synced 2m ago")
    assert len(draw(fleet, "100")[-1]) <= 100 and "412M" in draw(fleet, "50")[-1]
    old = draw({**fleet, "synced_at": fleet["synced_at"] - 7200, "error": "x"})[-1]
    assert old.endswith("synced 2h ago, hub not reached") and "412M" in old
