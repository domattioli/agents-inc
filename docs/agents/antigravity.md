# Antigravity Gemini delegates

## Guest agent types

`agents-inc:carbon`, `agents-inc:neon` and `agents-inc:hydrogen` answer as native subagent types with the same tools as the Codex types (D118). The model names tool calls in its reply and the Claude Code host runs them under its own permission checks. `agy` is started with `--sandbox --mode plan` and session-only `--settings` that deny every command, file, URL and MCP action. A reply from a run in which `agy` used a tool or subagent of its own is discarded (exit 77).

- Offer: `agy` installed, the type's switch on, and a stored allow record for the workspace (`agents-inc native allow antigravity --workspace <path>`). No machine-wide default stands in for the record. `agents-inc native deny antigravity --workspace <path>` withdraws it. No provider probe.
- Each step checks the Google sign-in and quota, then sends the whole conversation: task, system prompt, tool catalog and tool results, without host session notes (instruction files, memory, coordinator history). The limit is 128,000 bytes; a longer prompt is refused.
- Effort: `medium` unless the host sets `low`, `high` or a level the model has.
- Not verified against a live `agy`: the deny rules and the `--settings` override. The check for `agy`'s own tool steps runs after `agy` has finished.

## One-off source adapter

This opt-in source adapter sends a bounded text subtask through an existing Google OAuth Antigravity login. It never uses an API adapter or selects an Anthropic model. For this adapter the workspace grant is explicit on each invocation; no install-time choice grants access.

```bash
# Set verified absolute paths; PYTHON must be Python 3.11+.
# ADAPTER_ROOT=/approved/agents-inc
# WORKSPACE=/authorized/workspace
# PYTHON=/path/to/python3
# BRIEF=/path/to/brief.txt
PYTHONPATH="$ADAPTER_ROOT" "$PYTHON" -m agents_inc.install.antigravity \
  --model gemini-4-carbon-medium \
  --workspace "$WORKSPACE" --allow-workspace "$WORKSPACE" \
  --record-status --timeout 120 < "$BRIEF"
```

Use Python 3.11 or later on POSIX. `agy` must already be installed and signed in with Google OAuth. Login and Gemini five-hour/weekly quotas are checked before stdin is read. Unknown quota refuses work; exhausted quota exits 75. Timeout exits 124 and kills the process group. There is no retry or paid fallback. Initial preflights have their own bounded deadlines; the inference timeout is not the total invocation deadline.

The adapter launches in an empty temporary directory and sends the explicit brief through native NDJSON stdin, never process arguments. It does not copy the workspace, keep result files, or automatically provide repository context. Supply the selected context in the brief. It checks the reported init model, parses the final result and returns actual usage when present; `usage` is always an object whose unavailable token fields are null. `status: returned` and `verified: false` are intentional: the supervisor must check the result.

## Boundaries

- API-key, ADC, cloud-routing and proxy environment variables are not passed. An environment allowlist retains standard host/locale/certificate fields.
- OAuth login plus quota observations do not prove account-side overage/top-up controls. Confirm the account is subscription-only; stop on quota, do not add Cloud billing.
- `--sandbox --mode plan` does not establish a tool-free execution boundary. Ambient CLI plugins/settings and read tools may still exist. The one-off adapter is for bounded trusted text review, not autonomous untrusted code or writable workers. No permission bypass flag is used.
- Antigravity may retain conversation data locally or server-side. The adapter's temporary directory cleanup does not erase vendor storage. Do not send credentials or private data outside the authorized workspace scope.
- Continuation/ACP, dispatch ledger integration, automatic model discovery, richer streaming, and writable delegates are not implemented in the one-off adapter. It is a source module, not an installed `agents-inc` CLI command.

## Bounds

Brief: at most 128,000 UTF-8 bytes. Combined stdout/stderr: at most 2,000,000 bytes. Timeout: greater than zero, at most 1,800 seconds. Each preflight has its own `min(timeout, 20)`-second deadline. These are process bounds, not a token-budget or billing guarantee.

`--record-status` opts into local metadata-only usage recording for the panel
(`~/.codex-bridge/usage.db`); no prompt/reply text is stored there. Unknown token
usage is not recorded. Completed conversation/model records are deduplicated.
Recording failure never retries inference. The right-hand OTHER column shows
Antigravity Gemini rows first, then other optional-provider usage. It is not a
free-tier claim. L/M/H/X indicate low/medium/high/xhigh effort. Gemini quota
bars are not wired here; token rows do not establish remaining subscription quota.
