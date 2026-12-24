# agents-inc mod

A Claude Code mod that shows an agents-inc delegate working, live, in a subagent transcript (spec 027).

## What it adds

- Agent `agents-inc:relay` (haiku, 3 turns). It calls the tool once and returns the tool text unchanged.
- Tool `mcp__agents-inc__run` with inputs `model`, `slots` and optional `effort`. It runs `agents-inc dispatch`, follows the run's `events.jsonl` with `agents-inc events follow`, and appends each batch of rows to the relay transcript as a notice.
- The tool result is the delegate's `stdout.md` plus the verdict line, the same report a plain dispatch gives.

## Install

`agents-inc install` and `agents-inc repair` do this when `claude` is on PATH and the plugin is absent:

```
claude plugin marketplace add <release>/mods/agents-inc
claude plugin install agents-inc@agents-inc-local
```

- `--no-mod` skips both steps.
- A failure prints `warning: mod install failed (<code>)`. The install stays green.
- `agents-inc uninstall` runs `claude plugin uninstall agents-inc@agents-inc-local` and `claude plugin marketplace remove agents-inc-local`.
- `agents-inc doctor` prints the warning `MOD_NOT_INSTALLED` when the mod is missing. It still reports `READY`.

Manual fallback, from a checkout: run the two commands above with `mods/agents-inc` as the path. To try the mod without installing it: `claude --plugin-dir mods/agents-inc`.

## Permission

Allow the tool, or the relay asks on every run:

```
mcp__agents-inc__run
```

## Use

Start a relay with the Agent tool: `subagent_type: "agents-inc:relay"`, with the model and the slots file path in the prompt. The tool refuses these calls:

- not made through a subagent (no `agentId`);
- a model outside `fable opus sonnet haiku astra sol terra luna` and the free slugs that `agents-inc dispatch` runs (spec 037: `agents_inc/install/free_launch.py` FREE_MODELS, such as `gemini-3.8-flash` or `codestral-latest`); a family name such as `gemini` is not a slug;
- a slots path that is not inside the session directory.

Rows are capped at 600 notices per call. Later rows are held back, and one notice per 60 s says how many; the full log stays in `<run dir>/events.jsonl`.

## The luna subagent type

The mod also adds `agents-inc:luna`, a native subagent type. Start it with the Agent tool: `subagent_type: "agents-inc:luna"`. It works like a haiku subagent in the transcript, but each step is answered by luna through Codex. The Codex process is given no tools of its own, so the Claude Code permission rules are the only gate on what luna does.

The step loop is shared code in `hooks/native/loop.ts`; everything about Codex (prompt lines, pushes, the `agents-inc run` command, exit codes) is in the Codex adapter, `hooks/native/codex.ts`. `hooks/luna.ts` only connects the two. Later providers get their own adapter on the same loop (spec 038).

- The type is registered only when `agents-inc luna status --json` says `offered: true`. Codex must be installed and logged in, and Codex's `models_cache.json` must hold an entry for the luna model. `agents-inc doctor` prints `luna type: ready`, `off` or `unavailable (<code>)`.
- `agents-inc luna off` hides the type from new sessions. `agents-inc luna on` brings it back.
- Debug lines in the Claude Code debug log start with `agents-inc luna:`. The spike's `luna-brain:` prefix is gone. Set `AGENTS_INC_LUNA_DEBUG=1` to keep a copy of each first prompt beside its thread file under `.scratch/agents-inc-luna/<session>/`.
- A failed step is reported in the subagent's result as `luna failed: ...` or `luna quota-paused: ...`. A failed step never falls back to the placeholder haiku model.
- The mod pins the working tree when the agent starts and checks it when the agent ends. A changed tree adds one line under the report.
- Rollback: `agents-inc luna off` hides the type and keeps the mod. `agents-inc uninstall` removes the plugin. `agents-inc repair --no-mod` repairs without installing the mod, and does not remove one already installed. The pre-028 routes (`agents-inc dispatch --model luna`, `agents-inc run --model luna`, the `@luna` at-route, the broker) are unchanged and keep working.

## The Claude rung types

The mod also registers the Claude rungs as named agent types, so the agent list under the prompt shows the rung and not `general-purpose`:

| Type | Model | Tools |
|---|---|---|
| `agents-inc:senior` | opus | the same as the parent |
| `agents-inc:associate` | sonnet | the same as the parent |
| `agents-inc:junior` | haiku | `Read`, `Glob`, `Grep` only |

- They are plain Claude subagents. Claude answers every step. The guest loop passes their steps on and starts no process for them.
- Claude Code adds the `agents-inc:` prefix to each type that a plugin registers. A mod cannot leave it out.
- The names are the keys of `CLAUDE_RUNG_TYPES` in `agents_inc/native_names.py`, the only place in the code that holds them. The models come from `agents_inc/routing.json`. The mod reads both at session start from `agents-inc luna status --json --all`, key `claude_rungs`.
- If that answer has no `claude_rungs`, or Claude Code refuses a type, the mod writes one debug line that starts with `agents-inc rungs:` and goes on without the type.
- The agent gate treats them as `general-purpose`: `enforce` mode denies them. The host ledger writes the usual row for a Claude subagent.
- A `model` argument in the Agent call still wins over the model of the type, and the list then shows a rung that does not fit. Leave `model` out.
- For a haiku agent that may write (D95), use `general-purpose` with model haiku.

## What a guest agent is sent

A guest agent is a native subagent type (`agents-inc:luna`, `agents-inc:codestral` and the others) that the shared loop in `hooks/native/loop.ts` answers through another provider. The loop builds the prompt for every step from the system prompt, a tool catalog and the conversation. What it leaves out depends on the route.

### Codex guests (luna, terra, sol, astra)

Codex is your own provider account, so the instruction files go along. What belongs only to the main session does not.

- Instruction files (`AGENTS.md` and the like): every file is sent, up to 12,000 characters per file. A cut file ends with a line that orders the agent to read the rest at its path before any work, and to report a blocker if it cannot. The memory index is left out.
- Tool catalog: full entries for `Bash`, `Read`, `Write`, `Edit`, `Glob`, `Grep`, `Skill`, `SubagentHandback` and any tool the brief names. Every other tool is listed by name only.
  - The first call to a name-only tool is held. The agent gets the full entry once and sends the corrected batch; only that batch runs. A held batch never runs.
  - A tool counts as delivered only after the send worked, and the thread remembers which entries it has seen.
- Sandbox note: the long host text is replaced by a stub that keeps the limits: stay inside the boundary, never try to bypass it, keep temporary files in `$TMPDIR`.
- Deferred tools: out of reach. `ToolSearch` is not offered and the list of deferred tools is dropped, because a guest cannot load a deferred tool.
- Dropped as main-session only: the coordinator history block, the memory index and the system prompt's `# Memory` section. The skill list is cut to names.
- Kept: the auto-mode rules, the environment section, git status, hook text and the hand-back reminder.

### Free-provider guests (Gemini, Mistral, OpenRouter)

A free provider is a third party and the whole conversation goes to it on every step, so the loop uses an allow-list.

- A host note (a `system-reminder` block) keeps only the sections that start with a known public head: the auto-mode rules, the environment section and the final-report delivery note. Everything else in the block is dropped, including text the loop does not know. A block with no public section is dropped whole.
- Instruction files, the memory index, the user-context block, the coordinator history, the skill list and the sandbox note never reach the provider.
- In a tool result a dropped block becomes `[host note removed]`. A file the agent reads can contain the tag as text, so the same rule applies there. Text outside host notes passes unchanged.
- Tool catalog: `Bash`, `Read`, `Write`, `Edit`, `Glob`, `Grep`, `NotebookEdit` and `SubagentHandback`, in full. No other tool is offered.
- Writes by a free model stay limited to the directories you authorized for the workspace (D76).

### What stays visible to the provider

The filter covers host notes, not the work itself. A free provider still receives the brief, the files the agent reads, the output of the commands it runs, and the environment section (working folder and platform). Do not give a free-provider agent a task that needs a secret or a private file. Set `AGENTS_INC_<NICK>_DEBUG=1` (for example `AGENTS_INC_LUNA_DEBUG=1`) to keep the first prompt beside its thread file; on the free route it also keeps the first line of each dropped host note.

### Size

The fixed part of a Codex guest prompt (everything but the brief) is measured on a synthetic fixture of 153 tools, about 130 of them MCP tools, sized from a real capture. It was 83,241 characters before the trim and is now 27,168, a cut of 67%. The test allows at most half of the baseline. The free-provider prompt may not grow past its baseline of 17,565 characters. Both limits are in `hooks/native/prompt-budget.test.ts`; a failure names the part and its size. The governed contract text (`skills/workerbee/header.md` and the slot labels) has its own limit in `tests/test_prompt_budget.py`.

## Stop a run

Stopping the relay aborts the tool call, and the mod runs `agents-inc dispatch --cancel <run dir>`. You can run that command yourself. It acts only while the run has no final outcome and the recorded process group leader is still the process dispatch started. Otherwise it prints `nothing to cancel`.

## Board limits

- The Board lists dispatch runs from `<session folder>/.scratch/agents-inc-runs` only. It does not read runs kept elsewhere: a session folder where git does not ignore `.scratch` (the Board shows one line saying so, when git answers within 2 seconds; after a failed call it asks again 5 minutes later), a run started with a `cwd` in a subfolder or another folder, or a run given its own `--run-dir`.
- Stop on a delegate row is offered while the agent is `running` or `waiting`. An `idle` or `pending` agent has no stop, because a message would wake an idle one.

## Checks

```
claude plugin validate mods/agents-inc
claude plugin test mods/agents-inc
```
