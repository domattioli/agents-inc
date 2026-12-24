#!/bin/bash
set -euo pipefail

# quota_probe.sh - Check if Codex 5-hour usage limit is hit
# Usage: quota_probe.sh [--model MODEL]
# Exit codes: 0=QUOTA_OK, 1=QUOTA_UNKNOWN, 2=QUOTA_EXHAUSTED

MODEL="gpt-5.4-mini"

# Parse --model flag
while [[ $# -gt 0 ]]; do
  case "$1" in
    --model) MODEL="$2"; shift 2 ;;
    *) shift ;;
  esac
done

# API keys reach Codex only when the settings file lists them (agents_inc/worker_keys.py, run by path).
SELF_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KEYS="$SELF_DIR/../../../agents_inc/worker_keys.py"
[[ -f "$KEYS" ]] || KEYS="$SELF_DIR/../../../worker_keys.py"  # pip install
KEY_NOTE="$(python3 -I "$KEYS" why codex 2>/dev/null || true)"
KEY_STATUS=0
KEY_DROP="$(python3 -I "$KEYS" drop codex)" || KEY_STATUS=$?
if [[ $KEY_STATUS -eq 126 ]]; then
  echo "QUOTA_UNKNOWN worker not started"
  exit 1
elif [[ $KEY_STATUS -ne 0 ]]; then
  KEY_DROP="ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN OPENAI_API_KEY CODEX_API_KEY"
fi
stop_probe() { echo "QUOTA_UNKNOWN worker not started"; exit 1; }
for name in $KEY_DROP; do
  name=${name%$'\r'}  # a Windows Python ends lines with CRLF
  case $name in  # bash 5 accepts `unset` of an invalid name, so its exit code proves nothing
    ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN|OPENAI_API_KEY|CODEX_API_KEY) unset "$name" ;;
    *) stop_probe ;;
  esac
  [[ -z "${!name+x}" ]] || stop_probe
done

# Step (a): Check help output for usage/limits/status subcommands
if command -v codex &>/dev/null; then
  {
    codex --help 2>&1 || true
    codex exec --help 2>&1 || true
  } | grep -qiE 'usage|limits?|status' 2>/dev/null || true
fi

# Step (b): Send minimal probe to check quota status
output=$(echo "reply PONG" | codex exec -m "$MODEL" -s read-only --skip-git-repo-check - 2>&1 || true)

# Parse output for quota exhaustion
if echo "$output" | grep -qiE 'usage limit|rate limit|try again at'; then
  # Extract reset time if present
  reset_time=$(echo "$output" | grep -oiE 'try again at [0-9:]+\s*[AP]M' | head -1 || echo "unknown")
  echo "QUOTA_EXHAUSTED reset=$reset_time"
  exit 2
fi

# Check for successful PONG response
if echo "$output" | grep -q "PONG"; then
  echo "QUOTA_OK"
  exit 0
fi

# Unknown response
if [[ -n "$KEY_NOTE" ]]; then echo "$KEY_NOTE" >&2; fi
last_line=$(echo "$output" | tail -1)
echo "QUOTA_UNKNOWN $last_line"
exit 1
