"""Ask an offline Codex app-server for its hooks list. No model call."""
import json, subprocess, sys, os
home, cwd = sys.argv[1], sys.argv[2]
env = dict(os.environ, CODEX_HOME=home)
p = subprocess.Popen(["codex","app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
def send(o): p.stdin.write(json.dumps(o)+"\n"); p.stdin.flush()
def wait(i):
    for line in p.stdout:
        o=json.loads(line)
        if o.get("id")==i: return o
send({"id":1,"method":"initialize","params":{"clientInfo":{"name":"probe","version":"0"}}}); wait(1)
send({"method":"initialized"})
send({"id":2,"method":"hooks/list","params":{"cwds":[cwd]}})
print(json.dumps(wait(2),indent=1))
p.stdin.close(); p.terminate(); p.wait()
