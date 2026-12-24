import ast,sys,pathlib
def mode_of(c,pos):
    m=None
    if len(c.args)>pos and isinstance(c.args[pos],ast.Constant): m=c.args[pos].value
    elif len(c.args)>pos: m="?"
    for k in c.keywords:
        if k.arg=="mode": m=k.value.value if isinstance(k.value,ast.Constant) else "?"
    return m
out=[]
for root in sys.argv[1:]:
    for p in sorted(pathlib.Path(root).rglob("*.py")):
        t=ast.parse(p.read_text(encoding="utf-8"))
        for n in ast.walk(t):
            if not isinstance(n,ast.Call): continue
            kw={k.arg for k in n.keywords}
            if "encoding" in kw or None in kw: continue
            f=n.func; nm=f.id if isinstance(f,ast.Name) else f.attr if isinstance(f,ast.Attribute) else ""
            base=ast.unparse(f.value) if isinstance(f,ast.Attribute) else ""
            hit=None
            if nm=="open" and isinstance(f,ast.Name) or nm=="fdopen" or (nm=="open" and base=="io"):
                m=mode_of(n,1); 
                if m is None or "b" not in str(m): hit=f"open {m}"
            elif nm=="open" and base not in("os","tarfile","zipfile","gzip","webbrowser","shelve","urllib.request"):
                m=mode_of(n,0)
                if m is None or "b" not in str(m): hit=f"{base}.open {m}"
            elif nm=="read_text" and not n.args: hit="read_text"
            elif nm=="write_text" and len(n.args)<2: hit="write_text"
            elif nm in("run","Popen","check_output","check_call","call") and base in("subprocess",""," sp") and base:
                for k in n.keywords:
                    if k.arg in("text","universal_newlines") and isinstance(k.value,ast.Constant) and k.value.value: hit="subprocess text"
            elif nm in("NamedTemporaryFile","TemporaryFile","SpooledTemporaryFile"):
                m=mode_of(n,0)
                if m and "b" not in str(m): hit=f"{nm} {m}"
            if hit: out.append((str(p),n.lineno,hit))
import collections
print(len(out),collections.Counter((o[0].split("/")[0],o[2].split()[0] if not '.open' in o[2] else '.open') for o in out))
for o in out: print(*o)
