"""PID 1 of a new PID namespace that never reaps orphans: runs argv, waits for that one child only."""
import subprocess, sys, os
assert os.getpid() == 1
import signal
p = subprocess.Popen(sys.argv[1:]); _, st = os.waitpid(p.pid, 0)
z = [d for d in os.listdir("/proc") if d.isdigit() and " Z " in open(f"/proc/{d}/stat").read()]
print("zombies left:", len(z), "rc", os.waitstatus_to_exitcode(st)); os._exit(os.waitstatus_to_exitcode(st))
