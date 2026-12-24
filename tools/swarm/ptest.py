#!/usr/bin/env python3
"""Parallel unittest runner. usage: ptest.py [-j N] [-s startdir] [module_or_glob ...]  (run from repo/worktree root)
Each test module runs in its own process and own TMPDIR. Exit 0 only when every module passes."""
import argparse, concurrent.futures as cf, fnmatch, glob, os, re, shutil, subprocess, sys, tempfile, time
p = argparse.ArgumentParser(); p.add_argument("-j", type=int, default=4); p.add_argument("-s", default="tests"); p.add_argument("--log", default=None); p.add_argument("mods", nargs="*")
a = p.parse_args()
tf0 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "times.txt")
SLOW0 = {l.split()[0]: float(l.split()[1]) for l in open(tf0)} if os.path.exists(tf0) else {}
names = sorted(os.path.basename(f)[:-3] for f in glob.glob(f"{a.s}/test_*.py"))
if a.mods:
    names = [n for n in names if any(fnmatch.fnmatch(n, m.removesuffix(".py").split("/")[-1]) for m in a.mods)]
if not names: sys.exit("no modules matched")
import fcntl
def slot(kind, n):  # shared limit for all agents on this 4-core machine
    d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "slots"); os.makedirs(d, exist_ok=True); told = False
    while True:
        for i in range(n):
            f = open(f"{d}/{kind}{i}", "w")
            try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); return f
            except OSError: f.close()
        if not told: print(f"waiting for a {kind} test slot", flush=True); told = True
        time.sleep(1)
heavy = sum(SLOW0.get(n, 1) for n in names) > 90
a.j = min(a.j, 4 if heavy else 2)
_held = slot("heavy" if heavy else "light", 2 if heavy else 3)
root = tempfile.mkdtemp(prefix="pt"); logd = a.log or tempfile.mkdtemp(prefix="ptlog"); os.makedirs(logd, exist_ok=True)
SLOW = {}
tf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "times.txt")
if os.path.exists(tf):
    for l in open(tf):
        n, s = l.split(); SLOW[n] = float(s)
jobs = []
for n in names:
    k = max(1, min(12, int(SLOW.get(n, 1) // 12 + 1)))
    jobs += [(n, i, k) for i in range(k)]
jobs.sort(key=lambda j: -SLOW.get(j[0], 5) / j[2])
SH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shard.py")
def run(job):
    n, i, k = job
    t = tempfile.mkdtemp(dir=root); e = dict(os.environ, TMPDIR=t, PYTHONPATH=os.getcwd())
    b = time.time(); r = subprocess.run([sys.executable, SH, a.s, n, str(i), str(k)], env=e, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, errors="replace")
    open(f"{logd}/{n}.{i}.log", "w").write(r.stdout); shutil.rmtree(t, ignore_errors=True)
    return n, r.returncode, r.stdout, time.time() - b
tot = skip = 0; bad = []; times = {}; t0 = time.time()
with cf.ThreadPoolExecutor(a.j) as ex:
    for n, rc, out, dt in ex.map(run, jobs):
        times[n] = times.get(n, 0) + dt; m = re.search(r"^Ran (\d+) tests?", out, re.M); tot += int(m[1]) if m else 0
        m = re.search(r"skipped=(\d+)", out); skip += int(m[1]) if m else 0
        if rc: bad.append(n); print(f"FAIL {n} rc={rc}"); print("  " + "\n  ".join(re.findall(r"^(?:FAIL|ERROR): .*", out, re.M)))
shutil.rmtree(root, ignore_errors=True)
print(f"modules={len(names)} tests={tot} skipped={skip} failed_modules={len(set(bad))} wall={time.time()-t0:.0f}s logs={logd}")
print("slowest:", ", ".join(f"{n} {d:.0f}s" for d, n in sorted(((d, n) for n, d in times.items()), reverse=True)[:12]))
if not a.mods:
    open(tf if a.s == "tests" else "/dev/null", "w").write("".join(f"{n} {d:.1f}\n" for n, d in times.items()))
sys.exit(1 if bad else 0)
