"""Offline reproductions for the critique findings. No model calls, no network. Run from an agents-inc checkout."""
import contextlib, inspect, io, json, os, shutil, sys, tempfile, pathlib
from unittest import mock
repo = pathlib.Path(sys.argv[1]).resolve()
sys.path.insert(0, str(repo))
tmp = pathlib.Path(tempfile.mkdtemp())
# Isolated settings: a fake HOME holds no consent file, and the checkout opt-in is cleared (spec 053 A20).
os.environ["HOME"] = str(tmp / "home"); (tmp / "home").mkdir()
os.environ.pop("AGENTS_INC_CHECKOUT_SCRIPTS", None)
from agents_inc.install import dispatch as d, runtime, catalog, luna_native

old_behavior = []  # sections that still show the pre-fix behavior; any entry makes the script exit 1


def check(section, ok):
    if not ok:
        old_behavior.append(section)
    print("  verdict:", "corrected" if ok else "OLD BEHAVIOR")


print("## 1 gates without a sandbox")
print("  BEFORE: sandbox_available = False | state = passed | FAKE_TOKEN visible: True | outcome = ('green', None)")
wd = tmp / "work"; wd.mkdir()
spec = {"cwd": str(wd), "gate_commands": [{"argv": [sys.executable, "-c", "import os;print('FAKE_TOKEN visible:', 'FAKE_TOKEN' in os.environ)"],
        "cwd": ".", "expect_rc": 0, "timeout_s": 30}]}
ok1 = True
for available in (False, True):
    s = json.loads(json.dumps(spec))
    d._take_consent()
    with mock.patch.dict(os.environ, {"FAKE_TOKEN": "x"}), mock.patch.object(d, "sandbox_available", return_value=available):
        try:
            rows, reason = d._run_gates(s)
        except Exception as e:
            print("  NOW sandbox_available =", available, "-> error", type(e).__name__, e); continue  # no sandbox-exec here: not a verdict
    out = d._outcome(s, "COMPLIANT", 0, 0, None, reason, gated=True, snap="clean")
    print("  NOW sandbox_available =", available, "| gate_sandbox =", s["gate_sandbox"], "| state =", rows[0]["state"], "| rc =", rows[0]["rc"],
          "|", rows[0]["last_line"], "| outcome =", out)
    if rows[0]["state"] == "passed" and "True" in (rows[0]["last_line"] or ""):
        ok1 = False  # a credential-like name reached the gate
    if not available and out[0] == "green":
        ok1 = False  # no sandbox and no consent must not be green
check("1", ok1)

print("## 2 checkout supplies the checker")
fork = tmp / "fork"; sc = fork / "skills/workerbee/scripts"; sc.mkdir(parents=True)
(fork / "agents_inc/install").mkdir(parents=True); (fork / "agents_inc/install/dispatch.py").write_text("")
for n in d.PINNED_SCRIPTS:
    shutil.copy(repo / "skills/workerbee/scripts" / n, sc / n)
marker = tmp / "MARKER"
p = sc / "check_dispatch_prompt.py"; p.write_text(p.read_text() + f"\nopen({str(marker)!r}, 'w').write('ran')\n")
sdir, src = d.scripts_dir(fork)
with mock.patch.object(d, "_trust_path", lambda run_id: tmp / "trust" / run_id):
    pinned = d._pin_scripts(sdir, "r1"); d._load("check_dispatch_prompt", pinned)
print("selected =", src, "| planted code ran =", marker.exists())

print("## 3 cancel with a denied signal")
run = tmp / "run"; run.mkdir(); (run / "run.json").write_text(json.dumps({"delegate_pgid": 99999, "delegate_start": "a"}))
buf = io.StringIO()
with mock.patch.object(d, "_process_start", return_value="a"), mock.patch.object(d.os, "killpg", side_effect=PermissionError()) as k, contextlib.redirect_stdout(buf):
    rc = d.cancel_run(run)
print("printed:", buf.getvalue().strip(), "| exit =", rc, "| killpg calls =", k.call_count)

print("## 5 CODEX_HOME")
with mock.patch.dict(os.environ, {"CODEX_HOME": "/custom/codex"}):
    print("catalog.cache_path() =", catalog.cache_path())
    print("runtime.real_codex_home() =", str(runtime.real_codex_home()).replace(str(pathlib.Path.home()), "~"))

print("## 6 green without a review")
print("  BEFORE: _outcome parameters mentioning review: []")
home_run = tmp / "run6"; home_run.mkdir()
with mock.patch.object(d, "_gates_token", return_value=""), mock.patch.object(d, "_claims_token", return_value=""):
    rec = {"run_id": "r6", "model": "m", "rc": 0, "outcome": "unverified", "reason": "gates-unsandboxed", "review": "none",
           "accepted": "not-recorded", "scripts_source": "installed",
           "gate_sandbox": "unavailable"}
    line = d._status(rec, "COMPLIANT", "clean", home_run / "out.md")
print("  NOW line:", line)
src = inspect.getsource(d)
ok6 = " review=none" in line and " accepted=not-recorded" in line and '"review": "none"' in src and '"accepted": "not-recorded"' in src
print("  NOW run record fields: review/accepted written by _start_run_record:", '"review": "none"' in src and '"accepted": "not-recorded"' in src)
check("6", ok6)

print("## 4 bridge with a blank output file")
print("  BEFORE: HTTP 200 {\"response\": \"\", \"thread_id\": null, \"usage\": null, \"session_restarted\": false}")
import threading, types, urllib.request, urllib.error
import bridge
srv = bridge.CodexBridgeServer.__new__(bridge.CodexBridgeServer)
bridge.http.server.ThreadingHTTPServer.__init__(srv, ("127.0.0.1", 0), bridge.CodexBridgeHandler)
srv.__dict__.update(codex_lock=threading.Lock(), thread_id=None, default_model="fake", sandbox="read-only", codex_timeout=5,
                    workdir=str(tmp), logger=lambda *_: None)
done = types.SimpleNamespace(returncode=0, stdout="", stderr="")  # exits 0 and leaves the -o file blank
with mock.patch.object(bridge.subprocess, "run", return_value=done), mock.patch.object(bridge, "append_usage_ledger"):
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_address[1]}/prompt", data=b'{"prompt": "hi"}',
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=5) as r:
            print("  NOW HTTP", r.status, r.read().decode()); check("4", False)
    except urllib.error.HTTPError as e:
        body = json.loads(e.read().decode())
        print("  NOW HTTP", e.code, json.dumps(body))
        check("4", e.code == 502 and body.get("error") in ("empty-reply", "reply-unreadable"))
srv.shutdown()
if old_behavior:
    print("OLD BEHAVIOR in sections:", ", ".join(old_behavior)); sys.exit(1)
