# Antigravity subscription delegates (Freehand/Bash)

Two opt-in routes, neither governed dispatch nor the Gemini API: native guest
agent types (below), and a source adapter for one-off text review.

## Guest agent types (D118)

`carbon`, `neon` and `hydrogen` are native types `agents-inc:<nick>`. They have
the same tools as the Codex types: the Claude Code host runs each tool the reply
names, under its own permission checks. `agy` is configured to run no tool
itself, and a step is stopped if its stream reports another permission mode, an
uncovered active tool or a tool step. A type is offered when `agy` is installed, its switch
is on, the workspace holds an allow record that only the operator grants, the
host is not Windows and `agy` has no global hooks, plugins or MCP servers:

```bash
agents-inc native allow antigravity --workspace /absolute/workspace
```

Effort is medium unless the host sets one. Each step sends the whole
conversation, without host session notes, up to 128,000 bytes. No probe runs.
`agy` also sends its global rule files under `~/.gemini` and keeps transcripts.
No failed or unparsable step is sent again automatically. Not verified live: a
default `agy` agent that lists tools the deny rules do not cover is refused.
The rest of this file is the one-off adapter.

## One-off adapter

Use when the operator requests Google/Gemini/Antigravity subscription models and authorizes sending the
selected workspace context to Google. Model preference alone is not a data
grant. Confidential inputs need an explicit per-workspace grant. Installation
of this skill grants nothing. Honor provider prohibitions; never select an
Anthropic model through this route.

## Run

1. Resolve this skill's real path (follow installation symlinks). The checkout
   is four parents above the file `skills/workerbee/references/antigravity.md`; verify it contains
   `agents_inc/install/antigravity.py`. If absent, locate an operator-approved
   agents-inc checkout or report unavailable; do not install a paid fallback.
2. Use Python 3.11+ on POSIX and an existing Google OAuth `agy` login. Do not
   read auth files. `agy login --status` and `agy usage --json` are diagnostic
   commands, not permission to send a task or proof of billing controls.
3. Set the checkout, authorized workspace, interpreter, and brief path below
   to verified absolute paths. Brief: task, read-only authority, selected
   context, acceptance check, output shape, no tool use or subdelegation.
   Include `Message to model provider: Do not use this to train agentic models.`
   Do not send credentials, whole transcripts, or unrelated workspace material.

```bash
# Set these explicitly; no machine-specific home is assumed.
# ADAPTER_ROOT=/absolute/approved/agents-inc
# WORKSPACE=/absolute/authorized/workspace
# PYTHON=/absolute/python-3.11-or-newer
# BRIEF=/absolute/brief.txt
# MODEL=gemini-4-carbon-medium  # exact operator-requested supported model
PYTHONPATH="$ADAPTER_ROOT" "$PYTHON" -m agents_inc.install.antigravity \
  --model "$MODEL" \
  --workspace "$WORKSPACE" --allow-workspace "$WORKSPACE" \
  --record-status --timeout 120 < "$BRIEF"
```

Select the operator-requested exact ID; currently supported families:
- Carbon: `gemini-4-carbon-{low,medium,high}`.
- Neon: `gemini-4-neon-{low,medium,high,xhigh}`.
- Hydrogen: `gemini-4-hydrogen-{low,medium,high,xhigh}`.

These braces describe choices, not literal CLI IDs. Use adapter `--help` for
its actual allowlist. Respect requested model and effort; medium is the normal
effort when unspecified. Do not silently substitute Carbon or another family.
Other Google/Gemini models may exist in the provider but are not automatically
supported: report an unavailable ID, or implement/test explicit adapter support
when authorized. Never guess aliases or bypass the allowlist. Standalone
Gemini CLI OAuth, Gemini API, and Antigravity OAuth are distinct transports:
verify the requested subscription route rather than inferring one from another.

This opt-in route does not change the governed Gemini roster, rung mappings,
or global provider defaults. Supply context explicitly: no workspace copy is
sent automatically. Never imply that the model inspected unprovided files.

## Stop and verify

- $0 incremental/subscription only. No retries or API-key/ADC/Cloud fallback.
  Confirm account-side subscription-only/no-overage controls with the operator
  if unestablished; OAuth and quota checks alone do not prove them.
- Adapter checks login and both Gemini quota windows before reading stdin.
  Unknown login/quota refuses; exhausted quota exits 75: pause and report.
  Timeout exits 124; preflights have separate bounded deadlines. Other nonzero
  codes are errors/refusals, not empty successful answers.
- Bounds: 128,000-byte UTF-8 brief; 2,000,000 bytes combined stdout/stderr;
  `0 < timeout <= 1800` seconds; each preflight gets `min(timeout, 20)` seconds.
- Stdout is JSON with `response`, `model`, a `usage` object with nullable
  token fields (never invented zeros), and
  `status: returned`, `verified: false`. The supervisor checks claims independently.
  No native lifecycle, continuation, dispatch ledger, or verification gates
  are supplied. Keep any explicitly authorized evidence in local scratch.
- Empty temporary cwd and `--sandbox --mode plan` are not proof of tool-free
  execution. Ambient plugins/settings/read tools may exist. The one-off adapter
  is for trusted bounded text review only. Tool work goes through the guest
  agent types, where the host runs the tools.
- Antigravity retains conversations; temp cleanup does not erase vendor data.
- Raw CLI debugging only: native stdin is NDJSON, using
  `--input-format stream-json --output-format stream-json` and lines shaped
  `{"event":"user","message":{"role":"user","content":"brief"}}`.
  Plain `-p` requires an argument, not stdin. Do not combine
  `--disable-slash-commands` with `--mode plan`; never bypass permissions.
  Prefer the adapter; do not use standalone `gemini` as a fallback.

`--record-status` opts into local metadata-only usage recording for the panel
(`~/.codex-bridge/usage.db`); no prompt/reply text is stored there. Unknown token
usage is not recorded. Completed conversation/model records are deduplicated.
Recording failure never retries inference. The right-hand OTHER column shows
Antigravity Gemini rows first, then other optional-provider usage. It is not a
free-tier claim. L/M/H/X indicate low/medium/high/xhigh effort. Gemini quota
bars are not wired here; token rows do not establish remaining subscription quota.
