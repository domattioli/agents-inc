#!/usr/bin/env bash
set -euo pipefail

# codex-bridge down: Stop the Codex Bridge server and tunnel

# Check jq dependency
command -v jq >/dev/null || { echo "error: jq required (brew install jq)" >&2; exit 1; }

STATE_DIR="$HOME/.codex-bridge"
STATE_FILE="$STATE_DIR/state.json"

# shellcheck source=lib.sh
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

if [[ -d "$STATE_DIR" ]]; then
  lock_state
fi

if [[ ! -f "$STATE_FILE" ]]; then
  echo "nothing to stop"
  exit 0
fi

# An unreadable record may still name running programs, so keep it.
if ! jq -es 'length == 1 and (.[0] | type) == "object"' "$STATE_FILE" >/dev/null 2>&1; then
  echo "warn: cannot read $STATE_FILE; nothing was stopped, file kept. Check for a running bridge or tunnel, then delete the file." >&2
  exit 1
fi

# Read state
BRIDGE_PID=$(jq -r '.pid // empty' "$STATE_FILE" 2>/dev/null || echo "")
TUNNEL_PID=$(jq -r '.tunnel_pid // empty' "$STATE_FILE" 2>/dev/null || echo "")
PORT=$(jq -r '.port // empty' "$STATE_FILE" 2>/dev/null || echo "")

# A record without a port can only be confirmed against the default port.
NO_PORT=false
if [[ -z "$PORT" ]]; then
  NO_PORT=true
  PORT=8787
fi

STOPPED=()
KEEP_STATE=false
BRIDGE_GONE=false
TUNNEL_GONE=false

# Stop one recorded process. $1: bridge or tunnel. $2: its recorded PID.
stop_recorded() {
  local kind="$1" pid="$2" check="$1_check" state=0
  "$check" "$pid" "$PORT" || state=$?
  if [[ "$state" == 1 && "$NO_PORT" == true ]] && pid_state "$pid"; then
    state=2
  fi
  if [[ "$state" == 0 ]]; then
    if stop_checked "$check" "$pid" "$PORT"; then
      STOPPED+=("$kind (PID $pid)")
      return 0
    fi
    echo "warn: could not stop $kind PID $pid; record kept in $STATE_FILE" >&2
  elif [[ "$state" == 2 ]]; then
    echo "warn: cannot verify $kind PID $pid; not stopped, record kept in $STATE_FILE" >&2
  else
    if pid_state "$pid"; then
      echo "$kind PID $pid is no longer our $kind; left alone"
    fi
    return 0
  fi
  KEEP_STATE=true
  return 1
}

if [[ -n "$BRIDGE_PID" ]] && stop_recorded bridge "$BRIDGE_PID"; then
  BRIDGE_GONE=true
fi
if [[ -n "$TUNNEL_PID" ]] && stop_recorded tunnel "$TUNNEL_PID"; then
  TUNNEL_GONE=true
fi

# Remove the record only when nothing in it still needs attention.
if [[ "$KEEP_STATE" != true ]]; then
  rm -f "$STATE_FILE"
else
  # Forget what is gone, so a later run does not aim at a reused PID.
  FILTER="."
  if [[ "$BRIDGE_GONE" == true ]]; then
    FILTER="$FILTER | .pid = null"
  fi
  if [[ "$TUNNEL_GONE" == true ]]; then
    FILTER="$FILTER | .tunnel_pid = null | .tunnel_url = null"
  fi
  (umask 077 && jq "$FILTER" "$STATE_FILE" > "$STATE_FILE.tmp") && mv -f "$STATE_FILE.tmp" "$STATE_FILE" ||
    echo "warn: cannot update $STATE_FILE" >&2
fi

if [[ ${#STOPPED[@]} -gt 0 ]]; then
  echo "stopped: ${STOPPED[*]}"
elif [[ "$KEEP_STATE" != true ]]; then
  echo "nothing to stop"
fi

if [[ "$KEEP_STATE" == true ]]; then
  exit 1
fi
exit 0
