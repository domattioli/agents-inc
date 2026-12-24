"""Full suite as user nobody: own clone, own HOME and TMPDIR. Holds one shared heavy slot. usage: unpriv.py BRANCH [module globs]"""
import fcntl, os, shutil, subprocess, sys, tempfile, time
S = "/tmp/claude-0/s/879253029156/scratchpad"
def slot():
    while True:
        for i in range(2):
            f = open(f"{S}/slots/heavy{i}", "w")
            try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB); return f
            except OSError: f.close()
        time.sleep(1)
held = slot()
root = tempfile.mkdtemp(prefix="a9nobody", dir="/tmp")
try:
    for d in ("home", "tmp", "tool"): os.mkdir(f"{root}/{d}")
    subprocess.run(["git", "clone", "-q", "/home/user/wt/a9", f"{root}/repo", "-b", sys.argv[1]], check=True)
    for n in ("ptest.py", "shard.py", "times.txt"): shutil.copy(f"{S}/{n}", f"{root}/tool/{n}")
    subprocess.run(["chown", "-R", "nobody:nogroup", root], check=True); os.chmod(root, 0o755)
    env = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "HOME": f"{root}/home", "TMPDIR": f"{root}/tmp",
           "LANG": "C.UTF-8", "USER": "nobody", "LOGNAME": "nobody", "GIT_CONFIG_GLOBAL": f"{root}/home/.gitconfig", "GIT_CONFIG_NOSYSTEM": "1"}
    open(f"{root}/home/.gitconfig", "w").write("[user]\nname=t\nemail=t@example.com\n[init]\ndefaultBranch=main\n")
    r = subprocess.run(["setpriv", "--reuid=nobody", "--regid=nogroup", "--clear-groups", sys.executable, f"{root}/tool/ptest.py",
                        "--log", f"{root}/tmp/log", *sys.argv[2:]], cwd=f"{root}/repo", env=env)
    dst = f"{S}/a9/nobody-log"; shutil.rmtree(dst, ignore_errors=True); shutil.copytree(f"{root}/tmp/log", dst); print("exit", r.returncode, "logs", dst)
finally:
    shutil.rmtree(root, ignore_errors=True)
