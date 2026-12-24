# Shared by up.sh and down.sh. Source it; do not run it. Bash 3.2 or later.

# Is process $1 there? 0: yes. 1: no such process, or not a usable PID.
# 2: it may be there but this user may not signal it.
pid_state() {
  local err
  [[ "$1" =~ ^[0-9]+$ && "$1" -gt 1 ]] || return 1
  if err=$(export LC_ALL=C; kill -0 "$1" 2>&1); then
    return 0
  fi
  case "$err" in
    *"o such process"*) return 1 ;;
  esac
  return 2
}

# Is there a process $1 at all, whether or not this user may signal it?
pid_live() {
  local state=0
  pid_state "$1" || state=$?
  [[ "$state" != 1 ]]
}

# A state file that cannot be read may still name running programs, so both
# scripts keep it and stop here.
require_readable_state() {
  if [[ -e "$STATE_FILE" && ! -f "$STATE_FILE" ]]; then
    echo "warn: $STATE_FILE is not a file; nothing was started or stopped. Move it away, then try again." >&2
    exit 1
  fi
  [[ -f "$STATE_FILE" ]] || return 0
  if ! jq -es 'length == 1 and (.[0] | type) == "object"' "$STATE_FILE" >/dev/null 2>&1; then
    echo "warn: cannot read $STATE_FILE; nothing was stopped, file kept. Check for a running bridge or tunnel, then delete the file." >&2
    exit 1
  fi
}

# The command line of process $1. /proc comes first because a small `ps` may lack
# -ww and -p; macOS has no /proc and uses `ps`.
pid_command() {
  local cmd=""
  if [[ -r "/proc/$1/cmdline" ]]; then
    cmd=$(tr '\0' ' ' 2>/dev/null < "/proc/$1/cmdline") || cmd=""
  fi
  if [[ -z "${cmd// /}" ]]; then
    cmd=$(ps -ww -o command= -p "$1" 2>/dev/null) || return 1
  fi
  [[ -n "$cmd" ]] || return 1
  printf '%s\n' "$cmd"
}

# Is PID $1 still the tunnel started for local port $2? A recorded PID can be
# handed to another program, so the command line must be a cloudflared quick
# tunnel to that port.
# A process this user may not signal is judged by its command line too, so a PID
# handed to a system program does not count as ours.
# Returns 0: our tunnel. 1: gone or another program. 2: cannot tell.
tunnel_check() {
  local cmd state=0
  pid_state "$1" || state=$?
  [[ "$state" != 1 ]] || return 1
  cmd=$(pid_command "$1") || return 2
  case "$cmd " in
    *cloudflared*" tunnel --url http://localhost:$2 "*) return "$state" ;;
    *cloudflared*" tunnel "*" --url http://localhost:$2 "*) return "$state" ;;
  esac
  return 1
}

# The same question for a bridge: bridge.py with exactly port $2.
bridge_check() {
  local cmd state=0
  pid_state "$1" || state=$?
  [[ "$state" != 1 ]] || return 1
  cmd=$(pid_command "$1") || return 2
  case "$cmd " in
    *"bridge.py "*"--port $2 "*) return "$state" ;;
  esac
  return 1
}

# Stop the process that check $1 confirms for PID $2 and port $3. Returns 0 only
# when the check then says it is gone.
stop_checked() {
  local try state
  kill -TERM "$2" 2>/dev/null || true
  sleep 1
  if "$1" "$2" "$3"; then
    kill -KILL "$2" 2>/dev/null || true
  fi
  for try in 1 2 3 4 5 6 7 8 9 10; do
    state=0
    "$1" "$2" "$3" || state=$?
    [[ "$state" != 1 ]] || return 0
    sleep 0.2
  done
  return 1
}

# One up.sh or down.sh at a time. The kernel releases the lock when the shell
# exits, so it cannot go stale. Long-lived children must not inherit fd 9.
# The wait is longer than the longest hold (a slow start is about 90 seconds).
# CODEX_BRIDGE_LOCK_WAIT shortens it in tests.
lock_state() {
  if ! command -v python3 >/dev/null 2>&1; then
    echo "warn: python3 not found; going on without the lock" >&2
    return 0
  fi
  exec 9>>"$STATE_DIR/lock"
  python3 -c '
import fcntl, os, sys, time
deadline = time.time() + float(os.environ.get("CODEX_BRIDGE_LOCK_WAIT") or 150)
told = False
while True:
    try:
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sys.exit(0)
    except BlockingIOError:
        if time.time() >= deadline:
            sys.exit("error: another codex-bridge start or stop still holds the lock")
        if not told:
            print("waiting for another codex-bridge start or stop", file=sys.stderr, flush=True)
            told = True
        time.sleep(0.1)
    except OSError as error:
        print("warn: cannot lock in this home folder (%s); going on without the lock" % error, file=sys.stderr)
        sys.exit(0)
'
}
