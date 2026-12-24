"""up.sh and down.sh keep the record of a running tunnel.

The scripts run from a copy with a stub bridge.py, a stub cloudflared first on
PATH, a temporary HOME and a free port. No model or network call is made.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join("skills", "codex-bridge", "scripts")

# Longest wait for anything this test expects. Each wait ends as soon as its condition holds,
# so only a slow machine or a failure comes near it.
WAIT_SECONDS = 120
# A stand-in process has to stay alive through several such waits; cleanup stops it.
STAND_IN_SECONDS = 10 * WAIT_SECONDS

STUB_BRIDGE = '''\
import argparse, os, socket, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

# HTTPServer looks up the host name before it listens; that can be very slow on a CI runner.
socket.getfqdn = lambda name="": name

p = argparse.ArgumentParser()
p.add_argument("--port", type=int)
args, _ = p.parse_known_args()
if os.path.exists(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge-fails")):
    sys.exit(1)

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass

HTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
'''

# One bash process for its whole life, so its command line stays recognisable.
STUB_CLOUDFLARED = '''\
#!/usr/bin/env bash
echo $$ >> "$STUB_DIR/tunnel.pids"
n=$(grep -c . "$STUB_DIR/tunnel.pids")
if [[ ! -f "$STUB_DIR/no-url" ]]; then
  echo "INF |  https://start-$n-$STUB_TAG.trycloudflare.com  |"
fi
while :; do /bin/sleep 0.2; done
'''

# A server that is not a bridge: port, then seconds to wait before listening.
SERVER = '''\
import socket, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer

# HTTPServer looks up the host name before it listens; that can be very slow on a CI runner.
socket.getfqdn = lambda name="": name

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass

time.sleep(float(sys.argv[2]) if len(sys.argv) > 2 else 0)
HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
'''

# Shortens the URL wait once a silent tunnel has started.
STUB_SLEEP = '''\
#!/usr/bin/env bash
if [[ -f "$STUB_DIR/no-url" && -s "$STUB_DIR/tunnel.pids" ]]; then
  exec /bin/sleep 0.01
fi
exec /bin/sleep "$@"
'''


def free_port():
    while True:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port != 8787:
            return port


def write(path, text, mode=0o644):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, mode)


def alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # A child of this test stays a zombie until it is waited for.
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                           stdout=subprocess.PIPE, text=True, encoding="utf-8").stdout.strip()
    return bool(state) and not state.startswith("Z")


@unittest.skipIf(os.name == "nt", "bash wrapper scripts cannot run on Windows")
class BridgeTunnelStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.addCleanup(self._stop_processes)
        self.scripts = os.path.join(self.tmp, SCRIPTS)
        shutil.copytree(os.path.join(ROOT, SCRIPTS), self.scripts)
        write(os.path.join(self.tmp, "bridge.py"), STUB_BRIDGE)
        self.stub = os.path.join(self.tmp, "stub")
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.stub)
        os.makedirs(self.home)
        write(os.path.join(self.stub, "cloudflared"), STUB_CLOUDFLARED, 0o755)
        write(os.path.join(self.stub, "sleep"), STUB_SLEEP, 0o755)
        self.state_dir = os.path.join(self.home, ".codex-bridge")
        self.bridge_pids = set()
        self.others = []
        self.port = free_port()
        self.env = dict(os.environ, HOME=self.home, STUB_DIR=self.stub,
                        STUB_TAG="a",
                        PATH=self.stub + os.pathsep + os.environ["PATH"])

    def _tunnel_pids(self):
        try:
            with open(os.path.join(self.stub, "tunnel.pids"), encoding="utf-8") as handle:
                return [int(line) for line in handle.read().split()]
        except OSError:
            return []

    def _stop_processes(self):
        for proc in self.others:
            proc.kill()
            proc.wait()
        # A bridge that state.json lost is still found by its temp-folder path.
        found = subprocess.run(["pgrep", "-f", self.tmp], stdout=subprocess.PIPE,
                               text=True, encoding="utf-8").stdout.split()
        # A record may name one of this test's own processes, already waited for above.
        recorded = self.bridge_pids - {proc.pid for proc in self.others}
        for pid in (self._tunnel_pids() + sorted(recorded)
                    + [int(p) for p in found]):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def _argv(self, name, args):
        self.assertTrue(self.home.startswith(self.tmp))
        self.assertEqual(shutil.which("cloudflared", path=self.env["PATH"]),
                         os.path.join(self.stub, "cloudflared"))
        return ["bash", os.path.join(self.scripts, name)] + list(args)

    def _run(self, name, *args):
        # Output goes to a file: background children would hold a pipe open.
        with tempfile.TemporaryFile("w+", dir=self.tmp, encoding="utf-8") as out:
            code = subprocess.run(self._argv(name, args), env=self.env,
                                  stdin=subprocess.DEVNULL, stdout=out,
                                  stderr=subprocess.STDOUT, timeout=WAIT_SECONDS).returncode
            out.seek(0)
            text = out.read()
        state = self._state()
        if state and state.get("pid"):
            self.bridge_pids.add(state["pid"])
        return code, text

    def _up(self, *args, port=None):
        port = port or self.port
        self.assertNotEqual(port, 8787)
        return self._run("up.sh", "--port", str(port), "--workdir", self.tmp, *args)

    def _state(self):
        try:
            with open(os.path.join(self.state_dir, "state.json"), encoding="utf-8") as handle:
                return json.load(handle)
        except (OSError, ValueError):
            return None

    def _start_with_tunnel(self):
        code, out = self._up("--tunnel")
        self.assertEqual(code, 0, out)
        state = self._state()
        self.assertEqual(state["tunnel_pid"], self._tunnel_pids()[-1], out)
        return state

    def _wait_dead(self, pid):
        deadline = time.time() + WAIT_SECONDS
        while alive(pid) and time.time() < deadline:
            time.sleep(0.05)
        self.assertFalse(alive(pid), "process %d is still running" % pid)

    def test_second_start_without_tunnel_keeps_the_running_tunnel(self):
        first = self._start_with_tunnel()
        code, out = self._up()
        self.assertEqual(code, 0, out)
        state = self._state()
        self.assertEqual(state["tunnel_pid"], first["tunnel_pid"], out)
        self.assertEqual(state["tunnel_url"], first["tunnel_url"], out)
        self.assertIn("tunnel:  " + first["tunnel_url"], out)
        code, out = self._run("down.sh")
        self.assertEqual(code, 0, out)
        self._wait_dead(first["tunnel_pid"])

    def test_second_start_with_tunnel_reuses_the_running_tunnel(self):
        first = self._start_with_tunnel()
        code, out = self._up("--tunnel")
        self.assertEqual(code, 0, out)
        self.assertEqual(self._tunnel_pids(), [first["tunnel_pid"]], out)
        self.assertEqual(self._state()["tunnel_url"], first["tunnel_url"])

    def test_dead_tunnel_record_is_dropped(self):
        first = self._start_with_tunnel()
        os.kill(first["tunnel_pid"], signal.SIGKILL)
        self._wait_dead(first["tunnel_pid"])
        code, out = self._up()
        self.assertEqual(code, 0, out)
        self.assertIsNone(self._state()["tunnel_pid"], out)
        self.assertIsNone(self._state()["tunnel_url"], out)

    def test_pid_of_another_program_is_dropped_and_left_running(self):
        for script in ("up.sh", "down.sh"):
            with self.subTest(script=script):
                code, out = self._up()
                self.assertEqual(code, 0, out)
                other = subprocess.Popen([sys.executable, "-c",
                                          "import time; time.sleep(%d)" % STAND_IN_SECONDS])
                self.others.append(other)
                state = self._state()
                state.update(tunnel_pid=other.pid,
                             tunnel_url="https://old.trycloudflare.com")
                write(os.path.join(self.state_dir, "state.json"), json.dumps(state))
                code, out = self._up() if script == "up.sh" else self._run(script)
                self.assertEqual(code, 0, out)
                self.assertIsNone(other.poll(), out)
                if script == "up.sh":
                    self.assertIsNone(self._state()["tunnel_pid"], out)

    def test_new_tunnel_records_the_url_of_this_start(self):
        first = self._start_with_tunnel()
        self.assertEqual(self._run("down.sh")[0], 0)
        self._wait_dead(first["tunnel_pid"])
        self.env["STUB_TAG"] = "b"
        second = self._start_with_tunnel()
        self.assertEqual(second["tunnel_url"], "https://start-2-b.trycloudflare.com")

    def test_port_move_stops_the_tunnel_of_the_old_port(self):
        first = self._start_with_tunnel()
        code, out = self._up("--force", port=free_port())
        self.assertEqual(code, 0, out)
        self.assertIsNone(self._state()["tunnel_pid"], out)
        self.assertIn("stopped tunnel", out)
        self._wait_dead(first["tunnel_pid"])

    def test_bridge_restart_on_the_same_port_keeps_the_tunnel(self):
        first = self._start_with_tunnel()
        os.kill(first["pid"], signal.SIGKILL)
        self._wait_dead(first["pid"])
        code, out = self._up()
        self.assertEqual(code, 0, out)
        self.assertEqual(self._state()["tunnel_pid"], first["tunnel_pid"], out)

    def test_failed_bridge_start_keeps_the_tunnel_record(self):
        first = self._start_with_tunnel()
        os.kill(first["pid"], signal.SIGKILL)
        self._wait_dead(first["pid"])
        write(os.path.join(self.tmp, "bridge-fails"), "")
        code, out = self._up()
        self.assertNotEqual(code, 0, out)
        self.assertEqual(self._state()["tunnel_pid"], first["tunnel_pid"], out)
        self.assertTrue(alive(first["tunnel_pid"]))

    def test_tunnel_without_url_is_recorded(self):
        write(os.path.join(self.stub, "no-url"), "")
        state = self._start_with_tunnel()
        self.assertIsNone(state["tunnel_url"])

    def test_tunnel_is_recorded_while_the_url_is_awaited(self):
        write(os.path.join(self.stub, "no-url"), "")
        os.remove(os.path.join(self.stub, "sleep"))
        out = open(os.path.join(self.tmp, "up.out"), "w", encoding="utf-8")
        self.addCleanup(out.close)
        up = subprocess.Popen(
            self._argv("up.sh", ["--port", str(self.port), "--tunnel"]),
            env=self.env, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
            start_new_session=True)
        self.others.append(up)
        deadline = time.time() + WAIT_SECONDS
        recorded = None
        while (recorded is None or not self._tunnel_pids()) and time.time() < deadline:
            ended = up.poll() is not None
            state = self._state()
            if state:
                self.bridge_pids.add(state["pid"])
                recorded = state["tunnel_pid"]
            if ended:  # nothing more will be written
                break
            time.sleep(0.05)
        with open(out.name, encoding="utf-8") as handle:
            text = handle.read()
        self.assertEqual([recorded], self._tunnel_pids(), text)
        # up.sh prints this when its own wait for the URL is over: the record was seen before that.
        self.assertNotIn("URL not found", text)

    def test_concurrent_starts_leave_no_unrecorded_tunnel(self):
        procs = []
        for i in range(2):
            out = open(os.path.join(self.tmp, "up%d.out" % i), "w", encoding="utf-8")
            self.addCleanup(out.close)
            procs.append(subprocess.Popen(
                self._argv("up.sh", ["--port", str(self.port), "--tunnel"]),
                env=self.env, stdin=subprocess.DEVNULL, stdout=out, stderr=out))
        self.others.extend(procs)
        for proc in procs:
            self.assertEqual(proc.wait(timeout=WAIT_SECONDS), 0)
        self.bridge_pids.add(self._state()["pid"])
        self.assertEqual(self._tunnel_pids(), [self._state()["tunnel_pid"]])

    def test_down_stops_the_tunnel_when_the_bridge_is_gone(self):
        first = self._start_with_tunnel()
        os.kill(first["pid"], signal.SIGKILL)
        self._wait_dead(first["pid"])
        code, out = self._run("down.sh")
        self.assertEqual(code, 0, out)
        self.assertIn("tunnel (PID %d)" % first["tunnel_pid"], out)
        self._wait_dead(first["tunnel_pid"])

    # Records the scripts must not act on blindly. Every process named in a
    # record below was started by this test.

    def _record(self, **fields):
        os.makedirs(self.state_dir, exist_ok=True)
        text = json.dumps(fields)
        write(os.path.join(self.state_dir, "state.json"), text)
        return text

    def _record_text(self):
        with open(os.path.join(self.state_dir, "state.json"), encoding="utf-8") as handle:
            return handle.read()

    def _own_process(self, *argv):
        argv = list(argv) or ["-c", "import time; time.sleep(%d)" % STAND_IN_SECONDS]
        proc = subprocess.Popen([sys.executable] + argv, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.others.append(proc)
        return proc

    def _write_server(self):
        path = os.path.join(self.tmp, "server.py")
        write(path, SERVER)
        return path

    def _fake_kill(self, pid, condition, result):
        """The scripts' `kill` does `result` for this one process when `condition` holds."""
        self.env["BASH_FUNC_kill%%"] = (
            '() { if [[ "$2" == "%d" && %s ]]; then %s; fi; builtin kill "$@"; }'
            % (pid, condition, result))

    def test_tunnel_that_may_not_be_signalled_stays_on_record(self):
        first = self._start_with_tunnel()
        pid = first["tunnel_pid"]
        self._fake_kill(pid, '"$1" != ""',
                        'echo "kill: ($2) - Operation not permitted" >&2; return 1')
        code, out = self._up("--force", port=free_port())
        self.assertNotEqual(code, 0, out)
        self.assertEqual(self._state()["tunnel_pid"], pid, out)
        code, out = self._run("down.sh")
        self.assertNotEqual(code, 0, out)
        self.assertIn("cannot verify tunnel PID %d" % pid, out)
        self.assertEqual(self._state()["tunnel_pid"], pid, out)
        self.assertTrue(alive(pid), out)

    def test_tunnel_that_does_not_stop_is_not_reported_as_stopped(self):
        first = self._start_with_tunnel()
        pid = first["tunnel_pid"]
        self._fake_kill(pid, '"$1" != "-0"', "return 0")
        code, out = self._run("down.sh")
        self.assertNotEqual(code, 0, out)
        self.assertIn("could not stop tunnel PID %d" % pid, out)
        self.assertNotIn("tunnel (PID %d)" % pid, out)
        self.assertEqual(self._state()["tunnel_pid"], pid, out)

    def test_unreadable_state_is_kept_and_nothing_starts(self):
        os.makedirs(self.state_dir)
        path = os.path.join(self.state_dir, "state.json")
        for text in ("{", "", "[]", "{}{}"):
            for script, args in (("up.sh", ()), ("up.sh", ("--tunnel", "--force")), ("down.sh", ())):
                with self.subTest(text=text, script=script, args=args):
                    write(path, text)
                    code, out = self._up(*args) if script == "up.sh" else self._run(script)
                    self.assertNotEqual(code, 0, out)
                    self.assertEqual(self._record_text(), text, out)
                    self.assertEqual(self._tunnel_pids(), [], out)

    def test_bridge_that_is_gone_after_the_health_answer_fails_the_start(self):
        server = self._write_server()
        write(os.path.join(self.tmp, "bridge.py"),
              "import subprocess, sys\n"
              "subprocess.Popen([sys.executable, %r, sys.argv[sys.argv.index('--port') + 1], '1'],\n"
              "                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)\n"
              % server)
        code, out = self._up()
        self.assertNotEqual(code, 0, out)
        self.assertIn("bridge failed to start", out)

    def test_another_server_on_the_port_gets_no_tunnel(self):
        server = self._own_process(self._write_server(), str(self.port))
        deadline = time.time() + WAIT_SECONDS
        while server.poll() is None and time.time() < deadline:
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    break
            time.sleep(0.05)
        code, out = self._up("--tunnel")
        self.assertNotEqual(code, 0, out)
        self.assertIn("no tunnel started", out)
        self.assertEqual(self._tunnel_pids(), [], out)
        code, out = self._up()
        self.assertNotEqual(code, 0, out)
        self.assertIsNone(self._state()["pid"], out)

    def test_record_without_a_port_keeps_a_running_process(self):
        other = self._own_process()
        self._record(pid=other.pid)
        code, out = self._run("down.sh")
        self.assertNotEqual(code, 0, out)
        self.assertIsNone(other.poll(), out)
        self.assertEqual(self._state()["pid"], other.pid, out)

    def test_refusal_says_when_the_tunnel_port_is_not_recorded(self):
        other = self._own_process()
        before = self._record(tunnel_pid=other.pid)
        code, out = self._up()
        self.assertNotEqual(code, 0, out)
        self.assertIn("port not recorded", out)
        self.assertEqual(self._record_text(), before, out)
        self.assertIsNone(other.poll(), out)

    def test_recorded_pid_of_another_program_does_not_block_a_port_change(self):
        other = self._own_process()
        self._record(pid=other.pid, port=free_port())
        code, out = self._up()
        self.assertEqual(code, 0, out)
        self.assertEqual(self._state()["port"], self.port, out)
        self.assertIsNone(other.poll(), out)

    def test_recorded_bridge_stays_on_record_when_the_search_misses_it(self):
        code, out = self._up()
        self.assertEqual(code, 0, out)
        pid = self._state()["pid"]
        write(os.path.join(self.stub, "pgrep"), "#!/usr/bin/env bash\nexit 1\n", 0o755)
        code, out = self._up()
        self.assertEqual(code, 0, out)
        self.assertEqual(self._state()["pid"], pid, out)

    def test_start_fails_when_lib_is_missing_or_broken(self):
        lib = os.path.join(self.scripts, "lib.sh")
        os.rename(lib, lib + ".off")
        for label in ("missing", "broken"):
            with self.subTest(lib=label):
                if label == "broken":
                    write(lib, "(\n")
                code, out = self._up("--tunnel")
                self.assertNotEqual(code, 0, out)
                self.assertEqual(self._tunnel_pids(), [], out)

    def test_state_path_that_is_a_folder_starts_nothing(self):
        os.makedirs(os.path.join(self.state_dir, "state.json"))
        code, out = self._up("--tunnel")
        self.assertEqual(code, 1, out)
        self.assertEqual(self._tunnel_pids(), [], out)
        self.assertEqual(os.listdir(os.path.join(self.state_dir, "state.json")), [], out)

    def test_down_stops_the_record_without_python3(self):
        first = self._start_with_tunnel()
        tools = os.path.join(self.tmp, "tools")
        os.makedirs(tools)
        for name in ("bash", "cat", "dirname", "jq", "mv", "ps", "rm", "sleep", "tr"):
            # The system copy first: a wrapper found earlier on PATH may need more tools.
            found = shutil.which(name, path="/bin:/usr/bin") or shutil.which(name)
            os.symlink(found, os.path.join(tools, name))
        self.env["PATH"] = self.stub + os.pathsep + tools
        code, out = self._run("down.sh")
        self.assertEqual(code, 0, out)
        self._wait_dead(first["tunnel_pid"])
        self._wait_dead(first["pid"])


if __name__ == "__main__":
    unittest.main()
