#!/usr/bin/env bash
# T1, T10a-d render checks. Place at scripts/tests/statusline_fixes.sh; run: bash tests/statusline_fixes.sh
set -uo pipefail
DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd); S="$DIR/../statusline.sh"
pass=0; fail=0; ok(){ pass=$((pass+1)); }; bad(){ printf 'FAIL: %s\n' "$1"; fail=$((fail+1)); }
fn(){ eval "$(grep -E "^$1\(\)" "$S")" 2>/dev/null; }   # one-line helper defs only
fn iround; fn pct; fn qlocked
# T10a: 99.5 must not read 100 (100 only at >= 100).
[ "$(pct 99.5)" = 99 ] && ok || bad "pct 99.5 -> $(pct 99.5), want 99"
[ "$(pct 99.99)" = 99 ] && ok || bad "pct 99.99 -> want 99"
[ "$(pct 100)" = 100 ] && ok || bad "pct 100 -> want 100"
[ "$(pct 42.5)" = 43 ] && ok || bad "pct 42.5 -> want 43"
# T1: qlocked <p5> <p7> -> exit 0 when the weekly window is full (>=100) and 5H is not.
if type qlocked >/dev/null 2>&1; then
  qlocked 0 100 && ok || bad "qlocked 0 100 should lock"
  qlocked "" 100 && ok || bad "qlocked empty 100 should lock"
  qlocked 0 99.5 && bad "qlocked 0 99.5 must not lock" || ok
  qlocked 100 100 && bad "qlocked 100 100: 5H already full, no lock label" || ok
else bad "qlocked helper missing"; fi
# T10b/T10c/T10d full render under a scratch HOME.
WORK=$(mktemp -d "${TMPDIR:-/tmp}/slfix.XXXXXX"); trap 'rm -rf "$WORK"' EXIT
export HOME="$WORK"; mkdir -p "$HOME/.claude"; NOW=$(date +%s)
printf '{"seven_day":{"used_percentage":100,"resets_at":%s,"observed_at":%s},"five_hour":{"used_percentage":0,"resets_at":null,"observed_at":%s}}' \
  $((NOW+7200)) $((NOW-30)) $((NOW-30)) > "$HOME/.claude/statusline-antigravity-quota.json"
P='{"session_id":"x","model":{"display_name":"M","id":"claude-opus-5"},"workspace":{"current_dir":"/tmp"},"rate_limits":{"five_hour":{"used_percentage":3,"resets_at":'$((NOW+999))'},"seven_day":{"used_percentage":100,"resets_at":'$((NOW+7200))'}},"_freehand_session":{"cache":{}}}'
out=$(printf '%s' "$P" | NO_COLOR=1 bash "$S" 2>/dev/null)
case "$out" in *$'\033'*) bad "NO_COLOR output contains ESC";; *) ok;; esac
# T1 render: Gemini (cold cache: no usage cache file, T10d) and Claude 5H both show LOCK with the 7D countdown (~2h).
n=$(printf '%s' "$out" | grep -o 'LOCK' | wc -l | tr -d ' ')
[ "${n:-0}" -ge 2 ] && ok || bad "LOCK shown for Claude and Gemini 5H (got $n)"
printf '%s' "$out" | grep -qE 'LOCK[^│]*(1h5[0-9]m|2h)' && ok || bad "LOCK carries the weekly reset countdown"
# T10b: SPEC: null reset -> clock shows observation age even when fresh. Here 5H is LOCKed (T1 wins), so test with 7D < 100.
sed -i.bak 's/"used_percentage":100,/"used_percentage":40,/' "$HOME/.claude/statusline-antigravity-quota.json"
out2=$(printf '%s' "$P" | NO_COLOR=1 bash "$S" 2>/dev/null)
printf '%s' "$out2" | grep -qE '~[0-9]+s' && ok || bad "fresh null-reset Gemini 5H shows ~<age>"
echo "fixes: $pass/$((pass+fail)) checks passed; $fail failed"; [ "$fail" -eq 0 ]
