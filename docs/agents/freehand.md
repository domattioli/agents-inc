# Freehand

When `~/.freehand` exists, installation or repair adds an agents-inc managed
block to `~/.freehand/AGENTS.md`. The installer does not modify
`~/.freehand/config.json` and installs no hooks. Uninstall removes the managed
block and keeps the surrounding instructions.

Freehand delegates are independent Codex processes started through Bash. They
are not Freehand native Agent tools. There is no `@@` prompt routing and no
Claude hook compatibility.

## Run a delegate

```bash
agents-inc freehand run --model terra --session s1 --agent reviewer --cwd "$PWD" < brief.txt
```

| Option | Meaning |
|---|---|
| `--model` | `astra`, `sol`, `terra` or `luna`, at medium effort |
| `--session`, `--agent` | 1-128 letters, digits, `.`, `_`, `-`; starts with a letter or digit |
| `--cwd` | Workspace. It must not contain or sit inside your home's Codex or agents-inc state directory |
| `--write` | Allow writes in the workspace. The default is read-only |
| `--timeout` | Kill Codex after this many seconds |

Each resolved workspace, session and agent keeps one Codex thread under the
agents-inc state directory. Running the same command again resumes it.

## Billing boundary

Every launch, new or resumed, uses a temporary Codex home with
`forced_login_method="chatgpt"` and `model_provider="openai"`, and a minimal
environment without API keys or provider overrides. Before the brief is read,
`codex login status` runs in that same home and environment. Unless it reports
`Logged in using ChatGPT`, nothing is sent. There is no API-key fallback.

The check needs a file-based Codex login (`~/.codex/auth.json`). agents-inc
links that file and never reads it. Workspace or ancestor `.codex/config.toml`
files, including the user-home ancestor config and symlinks, cause a refusal before the brief is read. Their
provider/endpoint overrides have not been proven safe under config precedence;
the adapter does not read them or silently move/delete them. This conservative
restriction is specific to the opt-in Freehand subscription route.

## Exit codes

| Code | Meaning |
|---|---|
| 3 | ChatGPT login not confirmed; no prompt sent |
| 75 | Usage or rate limit; wait, do not switch to an API key |
| 124 | Timeout expired |
| other | Argument errors, or the Codex exit code |

## Limitations

- Concurrent turns for the same workspace/session/agent are refused by a file lock.
- The login check has its own limit of 30 seconds or `--timeout`, whichever is
  lower. The time it takes is not subtracted from `--timeout`.
- The behavior is tested with a fake Codex executable only. No live Codex run
  has confirmed it.

## Opt-in status panel (source checkout)

This is an explicit compatibility patch for Freehand 0.1.5, not a native
Freehand extension API. It reserves eight terminal rows. Upgrades can replace
it; unknown layouts and existing custom statusline commands are refused.

```bash
python3 -m agents_inc.install.freehand_panel install --package /path/to/site-packages/freehand
python3 -m agents_inc.install.freehand_panel remove
```

Use the Python environment for this checkout. No provider calls occur during
installation. Restart Freehand after install or removal. The installer saves
original files and a receipt under `~/.freehand/agents-inc-panel`. Removal
preserves unrelated settings changed since installation, but refuses to
overwrite changed package files or a replaced statusline command. Keep the
backups for manual recovery in that case. An older local prototype must be
explicitly migrated; it is not silently overwritten.

The adapter reads only the current session's `log/journal.jsonl` for per-model
SESS tokens and reported/estimated costs. Input already includes cached tokens;
cache reads are not added twice. Missing, malformed, or oversized journals
produce unknown session values, not workspace-wide Codex totals. Journals are
bounded at 16 MiB; no prompt or response content is copied or retained.
Keepalive journal entries are not attributed to models when they lack model
identity. Costs are API-price equivalents, not evidence of subscription billing.

`A1D` and `O1D` replace branch and TPM cells and show input-only cache-hit
percentages from the local usage database for the local calendar day. This
window is the conservative implementation choice, not a newly granted operator
preference. CPU and GPU cells remain. No cache warmth or expiry is inferred.
Quota fallback is dim and shows observation age (`~3m`), not a fresh reading;
5H and 7D expire independently at their observed resets.

### Session-cache layout

Freehand's six left-hand rows use the D107 labels: WARM (time left on the
prompt cache), RISK (the latest call's prompt, rewritten after expiry), LAST
(latest model call's cached-input rate), SESS (session input-weighted rate),
SAVE (saving against uncached input) and WRIT (cache-write tokens). Missing
evidence is `—`. The adjacent gauges have six cells; the left column is
one character wider to keep readable spacing. The border title is the
working-folder basename. Restart Freehand to load the updated adapter's cache
payload.

The Gemini column displays shared 5H/weekly quota observations, not four
separate per-model allowances. Background refresh is bounded and rate-limited
at 60 seconds; rendering never creates fresh observation timestamps. Hydrogen
is a known supported model; `Argon ?` means unavailable in the observed catalog,
not an enabled callable model. The presentation ladder below is operator-selected; no routing changes are
inferred from chemical names or reasoning effort.

### Gemini presentation colors

Operator-directed visual ladder: Argon shares Astra/Fable CT1 (brightest green),
Hydrogen shares Sol/Opus CT2, Carbon shares Terra/Sonnet CT3, and Neon shares
Luna/Haiku CT4 (darker green). This is a presentation mapping, not a governed
routing change or evidence Argon is callable. Gemini quota bars/countdowns use
the same `tsum`/`csum`, `qbar`/`qclock`, `lbar`/`lrst` and cyan-to-magenta
pressure/time ramp as Anthropic/OpenAI; stale readings remain dim with age.
Three color regression tests pass, including exact ramp endpoints and family
color equality. Updated renderer installed; its color changes load per render.

Gemini token counts retain the existing priced-pace colors when a baseline is
available. Newly observed models with no such baseline use the same per-column
cyan-to-magenta token-quantity ramp as the ALL cells, rather than falsely
remaining grey. Unknown/zero values stay dim, as do stale window readings.
This fallback applies to token counts only, not invented dollar values. The
OpenAI column header is now OPENAI; measured row widths remain equal.
