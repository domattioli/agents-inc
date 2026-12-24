#!/usr/bin/env bash
set -euo pipefail

# codex-bridge up: Start the Codex Bridge server (idempotent)
# Args: [--port N] [--timeout N] [--workdir DIR] [--sandbox MODE] [--model M] [--tunnel] [--force]

# Check jq dependency
command -v jq >/dev/null || { echo "error: jq required (brew install jq)" >&2; exit 1; }

BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
STATE_DIR="$HOME/.codex-bridge"
TOKEN_FILE="$STATE_DIR/token"
STATE_FILE="$STATE_DIR/state.json"
BRIDGE_LOG="$STATE_DIR/bridge.log"
TUNNEL_LOG="$STATE_DIR/tunnel.log"

PORT=8787
TIMEOUT=300
WORKDIR="$(pwd)"
SANDBOX="workspace-write"
MODEL=""
TUNNEL=false
FORCE=false

# Parse arguments
while [[ $# -gt 0 ]]; do
  case "$1" in
    --port)
      PORT="$2"
      shift 2
      ;;
    --timeout)
      TIMEOUT="$2"
      shift 2
      ;;
    --workdir)
      WORKDIR="$2"
      shift 2
      ;;
    --sandbox)
      SANDBOX="$2"
      shift 2
      ;;
    --model)
      MODEL="$2"
      shift 2
      ;;
    --tunnel)
      TUNNEL=true
      shift
      ;;
    --force)
      FORCE=true
      shift
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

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

# Create state dir
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
lock_state

# Read the recorded tunnel before anything rewrites state.json.
OLD_PORT=""
OLD_TUNNEL_PID=""
OLD_TUNNEL_URL=""
if [[ -f "$STATE_FILE" ]]; then
  OLD_PORT=$(jq -r '.port // empty' "$STATE_FILE" 2>/dev/null || echo "")
  OLD_TUNNEL_PID=$(jq -r '.tunnel_pid // empty' "$STATE_FILE" 2>/dev/null || echo "")
  OLD_TUNNEL_URL=$(jq -r '.tunnel_url // empty' "$STATE_FILE" 2>/dev/null || echo "")
fi
OLD_TUNNEL=1
if [[ -n "$OLD_TUNNEL_PID" ]]; then
  tunnel_check "$OLD_TUNNEL_PID" "$OLD_PORT" && OLD_TUNNEL=0 || OLD_TUNNEL=$?
fi
if [[ "$OLD_TUNNEL" == 2 && "$OLD_PORT" != "$PORT" ]]; then
  echo "error: cannot verify the recorded tunnel (PID $OLD_TUNNEL_PID, port $OLD_PORT); stop it before changing ports" >&2
  exit 1
fi

# Protect the one shared state file from silently retargeting ask.sh/status.sh.
if [[ -f "$STATE_FILE" && "$FORCE" != true ]]; then
  RECORDED_PORT=$(jq -r '.port // empty' "$STATE_FILE" 2>/dev/null || echo "")
  RECORDED_PID=$(jq -r '.pid // empty' "$STATE_FILE" 2>/dev/null || echo "")
  if [[ -n "$RECORDED_PORT" && "$RECORDED_PORT" != "$PORT" && "$RECORDED_PID" =~ ^[0-9]+$ ]] && \
     kill -0 "$RECORDED_PID" 2>/dev/null; then
    echo "error: bridge on port $RECORDED_PORT (PID $RECORDED_PID) is still running; refusing to replace shared state.json (use --force to override)" >&2
    exit 1
  fi
fi

# Create token file if missing
if [[ ! -f "$TOKEN_FILE" ]]; then
  openssl rand -hex 32 > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
fi

# Check if bridge is already running
BRIDGE_RUNNING=false
OLD_WORKDIR=""
OLD_SANDBOX=""
if curl -sf --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
  BRIDGE_RUNNING=true
  # Read old config if it exists
  if [[ -f "$STATE_FILE" ]]; then
    OLD_WORKDIR=$(jq -r '.workdir // ""' "$STATE_FILE" 2>/dev/null || echo "")
    OLD_SANDBOX=$(jq -r '.sandbox // ""' "$STATE_FILE" 2>/dev/null || echo "")
  fi

  # Warn if config changed
  if [[ -n "$OLD_WORKDIR" && "$OLD_WORKDIR" != "$WORKDIR" ]] || [[ -n "$OLD_SANDBOX" && "$OLD_SANDBOX" != "$SANDBOX" ]]; then
    echo "warn: running bridge uses workdir=$OLD_WORKDIR sandbox=$OLD_SANDBOX; restart to apply new values" >&2
  fi

  echo "bridge already up on port $PORT"
else
  # Start the bridge
  TOKEN=$(cat "$TOKEN_FILE")
  export CODEX_BRIDGE_TOKEN="$TOKEN"

  BRIDGE_CMD="python3 $BASE/bridge.py --port $PORT --timeout $TIMEOUT --workdir $WORKDIR --sandbox $SANDBOX"
  if [[ -n "$MODEL" ]]; then
    BRIDGE_CMD="$BRIDGE_CMD --model $MODEL"
  fi

  nohup $BRIDGE_CMD >> "$BRIDGE_LOG" 2>&1 9>&- &
  BRIDGE_PID=$!

  # Poll for health (up to 10s)
  HEALTH_OK=false
  for i in {1..20}; do
    if curl -sf --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
      HEALTH_OK=true
      break
    fi
    sleep 0.5
  done

  if [[ "$HEALTH_OK" != true ]]; then
    echo "bridge failed to start on port $PORT" >&2
    echo "last 20 lines of $BRIDGE_LOG:" >&2
    tail -20 "$BRIDGE_LOG" >&2
    exit 1
  fi

  BRIDGE_RUNNING=true
fi

# Get current bridge PID
BRIDGE_PID=$(pgrep -f "bridge.py.*--port $PORT" | head -1 || echo "")

# Tunnel setup
TUNNEL_PID=""
TUNNEL_URL=""
if [[ "$OLD_TUNNEL" != 1 ]]; then
  if [[ "$OLD_PORT" == "$PORT" ]]; then
    # Still running for this port (or unverifiable): keep it on record.
    TUNNEL_PID="$OLD_TUNNEL_PID"
    TUNNEL_URL="$OLD_TUNNEL_URL"
    if [[ "$OLD_TUNNEL" == 2 ]]; then
      echo "warn: cannot verify the recorded tunnel (PID $TUNNEL_PID); keeping its record" >&2
    elif [[ -z "$TUNNEL_URL" ]]; then
      echo "warn: the running tunnel (PID $TUNNEL_PID) has no recorded URL; see $TUNNEL_LOG, or run down.sh and start again" >&2
    fi
  else
    # It forwards to a port that state.json is about to stop describing.
    stop_tunnel "$OLD_TUNNEL_PID" "$OLD_PORT"
    echo "stopped tunnel (PID $OLD_TUNNEL_PID) for old port $OLD_PORT"
  fi
fi

# Write state.json
write_state() {
STATE_JSON=$(python3 - "$BASE" "$PORT" "$BRIDGE_PID" "$TUNNEL_PID" "$TUNNEL_URL" "$WORKDIR" "$SANDBOX" "$TIMEOUT" "$MODEL" << 'PYTHON'
import json
import sys
from datetime import datetime

base = sys.argv[1]
port = int(sys.argv[2])
bridge_pid = sys.argv[3].strip()
tunnel_pid = sys.argv[4].strip()
tunnel_url = sys.argv[5].strip()
workdir = sys.argv[6]
sandbox = sys.argv[7]
timeout = int(sys.argv[8])
model = sys.argv[9].strip()

state = {
  "base": base,
  "port": port,
  "pid": int(bridge_pid) if bridge_pid else None,
  "url": f"http://127.0.0.1:{port}",
  "tunnel_url": tunnel_url or None,
  "tunnel_pid": int(tunnel_pid) if tunnel_pid else None,
  "workdir": workdir,
  "sandbox": sandbox,
  "timeout": timeout,
  "model": model or None,
  "started": datetime.utcnow().isoformat() + "Z"
}
print(json.dumps(state, indent=2))
PYTHON
)

(umask 077 && echo "$STATE_JSON" > "$STATE_FILE.tmp")
mv -f "$STATE_FILE.tmp" "$STATE_FILE"
}

if [[ "$TUNNEL" == true && -z "$TUNNEL_PID" ]]; then
  if ! command -v cloudflared &>/dev/null; then
    echo "tunnel skipped: cloudflared not installed (brew install cloudflared)"
  else
    # The log is appended to, so read only what this start adds.
    LOG_SIZE=0
    if [[ -f "$TUNNEL_LOG" ]]; then
      LOG_SIZE=$(wc -c < "$TUNNEL_LOG")
    fi

    # Start tunnel
    nohup cloudflared tunnel --url "http://localhost:$PORT" >> "$TUNNEL_LOG" 2>&1 9>&- &
    TUNNEL_PID=$!
    # Record it now, in case this script is interrupted during the wait.
    write_state

    # Poll for tunnel URL (up to 30s)
    for i in {1..60}; do
      TUNNEL_URL=$(tail -c +$((LOG_SIZE + 1)) "$TUNNEL_LOG" 2>/dev/null | grep -o "https://[a-z0-9-]*\.trycloudflare\.com" | head -1 || true)
      if [[ -n "$TUNNEL_URL" ]] || ! kill -0 "$TUNNEL_PID" 2>/dev/null; then
        break
      fi
      sleep 0.5
    done

    if [[ -z "$TUNNEL_URL" ]]; then
      if kill -0 "$TUNNEL_PID" 2>/dev/null; then
        echo "tunnel started but URL not found after 30s (PID $TUNNEL_PID, see $TUNNEL_LOG)"
      else
        echo "tunnel exited before reporting a URL (see $TUNNEL_LOG)"
        TUNNEL_PID=""
      fi
    fi
  fi
fi

write_state

# Self-check: verify state.json is valid and non-null pid
if ! echo "$STATE_JSON" | jq . >/dev/null 2>&1; then
  echo "error: state file write failed (invalid JSON)" >&2
  exit 1
fi

STATE_PID=$(echo "$STATE_JSON" | jq -r '.pid // empty' 2>/dev/null)
if [[ "$BRIDGE_RUNNING" == true && -z "$STATE_PID" ]]; then
  echo "error: state file write failed (pid is null)" >&2
  exit 1
fi

# Print summary
echo "codex-bridge: up"
echo "  local:   http://127.0.0.1:$PORT"
if [[ -n "$TUNNEL_URL" ]]; then
  echo "  tunnel:  $TUNNEL_URL"
else
  echo "  tunnel:  none"
fi
echo "  pid:     ${BRIDGE_PID:-unknown}"
echo "  workdir: $WORKDIR"
echo "  sandbox: $SANDBOX"
echo "  token:   $TOKEN_FILE"
