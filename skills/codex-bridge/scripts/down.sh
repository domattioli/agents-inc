#!/usr/bin/env bash
set -euo pipefail

# codex-bridge down: Stop the Codex Bridge server and tunnel

# Check jq dependency
command -v jq >/dev/null || { echo "error: jq required (brew install jq)" >&2; exit 1; }

STATE_DIR="$HOME/.codex-bridge"
STATE_FILE="$STATE_DIR/state.json"

# Is PID $1 still the tunnel started for local port $2? A recorded PID can be
# handed to another program, so the command line must be a cloudflared quick
# tunnel to that port. `ps -ww -o command=` behaves the same on macOS and Linux.
# Returns 0: our tunnel. 1: gone or another program. 2: cannot tell.
tunnel_check() {
  local cmd
  [[ "$1" =~ ^[0-9]+$ && "$1" -gt 1 ]] || return 1
  kill -0 "$1" 2>/dev/null || return 1
  cmd=$(ps -ww -o command= -p "$1" 2>/dev/null) || return 2
  [[ -n "$cmd" ]] || return 2
  case "$cmd " in
    *cloudflared*" tunnel --url http://localhost:$2 "*) return 0 ;;
  esac
  return 1
}

stop_tunnel() {
  kill -TERM "$1" 2>/dev/null || true
  sleep 1
  if tunnel_check "$1" "$2"; then
    kill -KILL "$1" 2>/dev/null || true
  fi
}

# One up.sh or down.sh at a time. The kernel releases the lock when the shell
# exits, so it cannot go stale. Long-lived children must not inherit fd 9.
lock_state() {
  exec 9>>"$STATE_DIR/lock"
  python3 -c '
import fcntl, sys, time
for _ in range(600):
    try:
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        sys.exit(0)
    except OSError:
        time.sleep(0.1)
sys.exit("error: another codex-bridge start or stop still holds the lock")
'
}

if [[ -d "$STATE_DIR" ]]; then
  lock_state
fi

if [[ ! -f "$STATE_FILE" ]]; then
  echo "nothing to stop"
  exit 0
fi

# Read state
BRIDGE_PID=$(jq -r '.pid // empty' "$STATE_FILE" 2>/dev/null || echo "")
TUNNEL_PID=$(jq -r '.tunnel_pid // empty' "$STATE_FILE" 2>/dev/null || echo "")
PORT=$(jq -r '.port // empty' "$STATE_FILE" 2>/dev/null || echo "8787")
TUNNEL_URL=$(jq -r '.tunnel_url // empty' "$STATE_FILE" 2>/dev/null || echo "")

STOPPED=()

# Kill bridge
if [[ -n "$BRIDGE_PID" ]] && kill -0 "$BRIDGE_PID" 2>/dev/null; then
  kill -TERM "$BRIDGE_PID" 2>/dev/null || true
  sleep 1
  if kill -0 "$BRIDGE_PID" 2>/dev/null; then
    kill -KILL "$BRIDGE_PID" 2>/dev/null || true
  fi
  STOPPED+=("bridge (PID $BRIDGE_PID)")
fi

# Kill tunnel
KEEP_STATE=false
if [[ -n "$TUNNEL_PID" ]]; then
  tunnel_check "$TUNNEL_PID" "$PORT" && TUNNEL=0 || TUNNEL=$?
  if [[ "$TUNNEL" == 0 ]]; then
    stop_tunnel "$TUNNEL_PID" "$PORT"
    STOPPED+=("tunnel (PID $TUNNEL_PID)")
  elif [[ "$TUNNEL" == 2 ]]; then
    echo "warn: cannot verify tunnel PID $TUNNEL_PID; not stopped, record kept in $STATE_FILE" >&2
    KEEP_STATE=true
  else
    echo "tunnel PID $TUNNEL_PID is no longer our tunnel; left alone"
  fi
fi

# Clean up state file
if [[ "$KEEP_STATE" != true ]]; then
  rm -f "$STATE_FILE"
fi

if [[ ${#STOPPED[@]} -eq 0 ]]; then
  echo "nothing to stop"
else
  echo "stopped: ${STOPPED[*]}"
fi

if [[ "$KEEP_STATE" == true ]]; then
  exit 1
fi
exit 0
