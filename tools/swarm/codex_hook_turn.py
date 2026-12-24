"""Start one Codex turn against a stub on 127.0.0.1 that refuses every request, and print the hook results. No model is reached."""
import http.server, json, os, subprocess, sys, threading, time
class H(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length") or 0)); self.send_response(400); self.end_headers(); self.wfile.write(b"stub")
    do_GET=do_POST
    def log_message(self,*a): pass
srv=http.server.HTTPServer(("127.0.0.1",0),H); port=srv.server_port; threading.Thread(target=srv.serve_forever,daemon=True).start()
args=["-c",f'model_providers.stub={{name="stub",base_url="http://127.0.0.1:{port}/v1",wire_api="responses",request_max_retries=0,stream_max_retries=0}}',"-c",'model_provider="stub"',"-c",'model="stub"']
p=subprocess.Popen(["codex",*args,"app-server"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
threading.Timer(80,p.kill).start()
def send(o): p.stdin.write(json.dumps(o)+"\n"); p.stdin.flush()
def wait(i):
    for line in p.stdout:
        o=json.loads(line)
        if o.get("id")==i: return o
cwd=os.getcwd()
send({"id":1,"method":"initialize","params":{"clientInfo":{"name":"probe","version":"0"}}}); wait(1); send({"method":"initialized"})
send({"id":2,"method":"hooks/list","params":{"cwds":[cwd]}})
hooks=wait(2)["result"]["data"][0]["hooks"]
print([(h["eventName"],h["trustStatus"]) for h in hooks])
send({"id":5,"method":"config/batchWrite","params":{"edits":[{"keyPath":"hooks.state","value":{h["key"]:{"trusted_hash":h["currentHash"]} for h in hooks},"mergeStrategy":"upsert"}]}}); print(json.dumps(wait(5))[:300])
send({"id":3,"method":"thread/start","params":{"cwd":cwd}}); r=wait(3); t=r["result"]["thread"]["id"]
send({"id":4,"method":"turn/start","params":{"threadId":t,"input":[{"type":"text","text":"x"}]}})
for line in p.stdout:
    o=json.loads(line); m=o.get("method","")
    if m.startswith("hook/") or m in("turn/completed","error"): print(m, json.dumps(o["params"])[:900])
    if m=="turn/completed": break
p.kill(); os._exit(0)
