"""usage: wtest.py [-s dir] [-j N] [globs]  run from a worktree root: each test module under Windows Python (wine), verbose."""
import argparse, concurrent.futures as cf, fnmatch, glob, os, re, subprocess, sys, time, fcntl, tempfile
S=os.path.dirname(os.path.abspath(__file__))
p=argparse.ArgumentParser(); p.add_argument("-s",default="tests"); p.add_argument("-j",type=int,default=2); p.add_argument("--log",required=True); p.add_argument("-t",type=int,default=600); p.add_argument("mods",nargs="*"); a=p.parse_args()
names=sorted(os.path.basename(f)[:-3] for f in glob.glob(a.s+"/test_*.py"))
if a.mods: names=[n for n in names if any(fnmatch.fnmatch(n,m) for m in a.mods)]
os.makedirs(a.log,exist_ok=True)
def run(n):
    b=time.time()
    try: r=subprocess.run([S+"/winpy.sh","-m","unittest","discover","-v","-s",a.s,"-p",n+".py"],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=a.t); rc,out=r.returncode,r.stdout.decode("utf-8","replace")
    except subprocess.TimeoutExpired as e: rc,out=124,(e.stdout or b"").decode("utf-8","replace")
    open(f"{a.log}/{n}.log","w").write(out); return n,rc,out,time.time()-b
tot=sk=0; bad=0
with cf.ThreadPoolExecutor(a.j) as ex:
    for n,rc,out,dt in ex.map(run,names):
        m=re.search(r"^Ran (\d+) test",out,re.M); tot+=int(m[1]) if m else 0
        m=re.search(r"skipped=(\d+)",out); sk+=int(m[1]) if m else 0
        if rc:
            bad+=1; f=re.findall(r"^(?:FAIL|ERROR): .*",out,re.M); print(f"BAD {n} rc={rc} {dt:.0f}s n={len(f)}",*f[:200],sep="\n   ",flush=True)
print(f"modules={len(names)} tests={tot} skipped={sk} bad={bad}")
