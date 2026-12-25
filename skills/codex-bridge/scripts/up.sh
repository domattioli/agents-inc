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

# Refuse bad numbers before anything starts. The stored form has no leading zeros,
# so later command-line checks match it.
if ! [[ "$PORT" =~ ^0*[0-9]{1,5}$ ]] || (( 10#$PORT < 1 || 10#$PORT > 65535 )); then
  echo "error: --port must be a whole number from 1 to 65535" >&2
  exit 1
fi
if ! [[ "$TIMEOUT" =~ ^[0-9]{1,9}$ ]] || (( 10#$TIMEOUT < 1 )); then
  echo "error: --timeout must be a whole number of seconds, 1 or more" >&2
  exit 1
fi
PORT=$((10#$PORT))
TIMEOUT=$((10#$TIMEOUT))

# Loaded before the EXIT trap: Bash 3.2 would leave with status 0 through the
# trap when this file is missing or broken.
# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" || exit 1

# A tunnel that no record names cannot be stopped by down.sh, so stop it here
# if this script ends before the first record is written.
UNRECORDED=false
PRIOR_BG=""
# Bash 3.2 treats an unset $! as an error under `set -u`, in any spelling.
last_job() {
  set +u
  LAST_JOB=$!
  set -u
}
on_exit() {
  local code=$? pid
  last_job
  pid="$LAST_JOB"
  trap - EXIT
  trap '' INT TERM HUP
  if [[ "$UNRECORDED" == true && -n "$pid" && "$pid" != "$PRIOR_BG" ]]; then
    kill -TERM "$pid" 2>/dev/null || true
    sleep 1
    kill -KILL "$pid" 2>/dev/null || true
    echo "stopped the new tunnel (PID $pid): it was not recorded" >&2
  fi
  exit "$code"
}
trap on_exit EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Create state dir
mkdir -p "$STATE_DIR"
chmod 700 "$STATE_DIR"
lock_state
require_readable_state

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
  # A record without a port can only be confirmed against the default port.
  tunnel_check "$OLD_TUNNEL_PID" "${OLD_PORT:-8787}" && OLD_TUNNEL=0 || OLD_TUNNEL=$?
  if [[ -z "$OLD_PORT" ]]; then
    if [[ "$OLD_TUNNEL" == 0 ]]; then
      OLD_PORT=8787
    elif pid_state "$OLD_TUNNEL_PID"; then
      OLD_TUNNEL=2
    fi
  fi
  if [[ "$OLD_TUNNEL" == 1 ]] && pid_live "$OLD_TUNNEL_PID"; then
    echo "tunnel PID $OLD_TUNNEL_PID is no longer our tunnel; dropped from the record"
  fi
fi
if [[ "$OLD_TUNNEL" == 2 && "$OLD_PORT" != "$PORT" ]]; then
  echo "error: cannot verify the recorded tunnel (PID $OLD_TUNNEL_PID, port ${OLD_PORT:-not recorded}); stop it before changing ports" >&2
  exit 1
fi

# Protect the one shared state file from silently retargeting ask.sh/status.sh.
if [[ -f "$STATE_FILE" && "$FORCE" != true ]]; then
  RECORDED_PORT=$(jq -r '.port // empty' "$STATE_FILE" 2>/dev/null || echo "")
  RECORDED_PID=$(jq -r '.pid // empty' "$STATE_FILE" 2>/dev/null || echo "")
  RECORDED_STATE=0
  bridge_check "$RECORDED_PID" "$RECORDED_PORT" || RECORDED_STATE=$?
  if [[ -n "$RECORDED_PORT" && "$RECORDED_PORT" != "$PORT" && "$RECORDED_STATE" != 1 ]]; then
    echo "error: bridge on port $RECORDED_PORT (PID $RECORDED_PID) is still running; refusing to replace shared state.json (use --force to override)" >&2
    exit 1
  fi
fi

# Create token file if missing
if [[ ! -f "$TOKEN_FILE" ]]; then
  openssl rand -hex 32 > "$TOKEN_FILE"
  chmod 600 "$TOKEN_FILE"
fi

# The PID of a running bridge for exactly this port, or nothing.
find_bridge() {
  local pid
  for pid in $(pgrep -f "bridge\.py .*--port $PORT( |\$)" 2>/dev/null || true); do
    if bridge_check "$pid" "$PORT"; then
      echo "$pid"
      return 0
    fi
  done
}

# Check if bridge is already running
BRIDGE_PID=""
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

  # Another server may be the one that answered: the bridge must still be there.
  if [[ "$HEALTH_OK" == true ]]; then
    STARTED=0
    bridge_check "$BRIDGE_PID" "$PORT" || STARTED=$?
    if [[ "$STARTED" == 1 ]]; then
      HEALTH_OK=false
    fi
  fi

  if [[ "$HEALTH_OK" != true ]]; then
    echo "bridge failed to start on port $PORT" >&2
    echo "last 20 lines of $BRIDGE_LOG:" >&2
    tail -20 "$BRIDGE_LOG" >&2
    exit 1
  fi

  BRIDGE_RUNNING=true
fi

# A bridge started above is already known by its PID.
if [[ -z "$BRIDGE_PID" ]]; then
  BRIDGE_PID=$(find_bridge)
fi
# Something answers on the port; open it to the internet only if it is our bridge.
if [[ "$TUNNEL" == true && -z "$BRIDGE_PID" ]]; then
  echo "error: the server on port $PORT is not a bridge this script can identify; no tunnel started" >&2
  exit 1
fi
# A recorded bridge that cannot be checked stays on record.
if [[ -z "$BRIDGE_PID" && "$OLD_PORT" == "$PORT" && -f "$STATE_FILE" ]]; then
  KEPT_PID=$(jq -r '.pid // empty' "$STATE_FILE" 2>/dev/null || echo "")
  KEPT=0
  bridge_check "$KEPT_PID" "$PORT" || KEPT=$?
  if [[ "$KEPT" != 1 ]]; then
    BRIDGE_PID="$KEPT_PID"
    if [[ "$KEPT" == 2 ]]; then
      echo "warn: cannot verify the recorded bridge (PID $BRIDGE_PID); keeping its record" >&2
    fi
  fi
fi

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
    if ! stop_checked tunnel_check "$OLD_TUNNEL_PID" "$OLD_PORT"; then
      echo "error: could not stop the tunnel (PID $OLD_TUNNEL_PID) for old port $OLD_PORT; its record is kept" >&2
      exit 1
    fi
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
) || return 1

# Explicit returns: Bash 3.2 does not stop on a failed subshell, and mv would
# then move whatever sits at the temporary path.
(umask 077 && echo "$STATE_JSON" > "$STATE_FILE.tmp") || return 1
mv -f "$STATE_FILE.tmp" "$STATE_FILE" || return 1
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
    last_job
    PRIOR_BG="$LAST_JOB"
    UNRECORDED=true
    nohup cloudflared tunnel --url "http://localhost:$PORT" --no-autoupdate >> "$TUNNEL_LOG" 2>&1 9>&- &
    TUNNEL_PID=$!
    # Record it now, in case this script is interrupted during the wait.
    write_state || { echo "error: cannot write $STATE_FILE" >&2; exit 1; }
    UNRECORDED=false

    # Poll for tunnel URL (up to 30s)
    for i in {1..60}; do
      TUNNEL_URL=$(tail -c +$((LOG_SIZE + 1)) "$TUNNEL_LOG" 2>/dev/null | grep -o "https://[a-z0-9-]*\.trycloudflare\.com" | grep -v "^https://api\." | head -1 || true)
      if [[ -n "$TUNNEL_URL" ]] || ! kill -0 "$TUNNEL_PID" 2>/dev/null; then
        break
      fi
      sleep 0.5
    done

    if ! kill -0 "$TUNNEL_PID" 2>/dev/null; then
      echo "tunnel exited during start (see $TUNNEL_LOG)"
      TUNNEL_PID=""
      TUNNEL_URL=""
    elif [[ -z "$TUNNEL_URL" ]]; then
      echo "tunnel started but URL not found after 30s (PID $TUNNEL_PID, see $TUNNEL_LOG)"
    fi
  fi
fi

write_state || { echo "error: cannot write $STATE_FILE" >&2; exit 1; }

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
