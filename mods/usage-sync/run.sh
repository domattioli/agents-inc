#!/bin/sh
# Started by the hooks in hooks/hooks.json. Returns at once and sends from its own process, so a session that ends right
# after its last turn still sends. Silent, always exit 0: counting must never disturb a session.
[ "${CLAUDE_CODE_REMOTE:-}" = true ] || exit 0
[ -n "${AGENTS_INC_USAGE_HUB:-}" ] || [ -f "$HOME/.config/agents-inc/usage-hub.json" ] || exit 0
mark="$HOME/.claude/usage-sync-last"
# "sometimes" runs after a tool call: at most once in 5 minutes, so a long turn is not lost when the machine goes away.
if [ "${1:-}" = sometimes ] && [ -n "$(find "$mark" -mmin -5 2>/dev/null)" ]; then exit 0; fi
mkdir -p "$HOME/.claude" && : > "$mark"
here=$(cd "$(dirname "$0")" && pwd)
code="$here/statusline.d"; [ -f "$code/usage_sync.py" ] || code="$here/../../scripts/statusline.d"  # packed plugin, else a checkout
nohup python3 "$code/usage_sync.py" hook </dev/null >/dev/null 2>&1 &
exit 0
