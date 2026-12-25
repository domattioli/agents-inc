<p align="center"><img src="https://raw.githubusercontent.com/domattioli/agents-inc/main/docs/assets/logo-wide.png" width="100%" alt="agents-inc: a crew of original cartoon monsters at work on a night-shift dispatch floor"></p>

# agents-inc

<p align="center"><strong>Run your AI subscriptions like a small company you direct: a Lead splits each request among Workers, and you stay in charge of what gets accepted. The project is experimental, and the governed path is off until you turn it on.</strong></p>

<p align="center"><strong><a href="https://github.com/domattioli/agents-inc/blob/main/docs/START-HERE.md">New here? Start with the guide: install, set up providers and run your first job.</a></strong></p>

<p align="center">
<img alt="Status: experimental" src="https://img.shields.io/badge/status-experimental-orange">
<a href="https://github.com/domattioli/agents-inc/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/domattioli/agents-inc/actions/workflows/tests.yml/badge.svg"></a>
<a href="https://pypi.org/project/agents-inc/"><img alt="PyPI" src="https://img.shields.io/pypi/v/agents-inc?cacheSeconds=3600"></a>
<img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-blue">
<a href="https://github.com/domattioli/agents-inc/blob/main/LICENSE"><img alt="License: PolyForm Small Business 1.0.0 + no-AI terms" src="https://img.shields.io/badge/license-PolyForm%20SB%201.0.0%20%2B%20no--AI%20terms-lightgrey"></a>
<a href="https://github.com/domattioli/agents-inc/issues"><img alt="Open issues" src="https://img.shields.io/github/issues/domattioli/agents-inc"></a>
<a href="https://doi.org/10.5281/zenodo.22670100"><img alt="DOI" src="https://img.shields.io/badge/DOI-10.5281%2Fzenodo.22670100-blue"></a>
</p>

## Table of Contents

1. [Status & Roadmap](#1-status--roadmap)
2. [Why it exists](#2-why-it-exists)
3. [Installation](#3-installation)
4. [Quick start](#4-quick-start)
5. [How it works](#5-how-it-works)
6. [Limitations](#6-limitations)
7. [Documentation](#7-documentation)
8. [Citation and license](#8-citation-and-license)

## 1. Status & Roadmap

Version 0.11.0. The project is experimental and pre-MVP. The governed path (`WORKERBEES_GOVERNANCE`) is off by default. Changes per release are in the [CHANGELOG](https://github.com/domattioli/agents-inc/blob/main/CHANGELOG.md). The build plan and cut line are in [docs/PLAN-MVP.md](https://github.com/domattioli/agents-inc/blob/main/docs/PLAN-MVP.md). Open work is tracked in [the issues](https://github.com/domattioli/agents-inc/issues).

- **Now:** the Board pane is shipped (phases 1 to 3). Measure the token cost of delegation against doing the work in one session.
- **Next:** Board phase 4, a Secretary that pulls Items out of chat turns the Chief of Staff left unmarked, once a Mistral free-tier check passes (D90).
- **Later:** route work by data classification, so unpublished work reaches only approved providers ([#19](https://github.com/domattioli/agents-inc/issues/19)). Gemini agent types wait until the model's search and other tools can be blocked ([#333](https://github.com/domattioli/agents-inc/issues/333)).

<div align="right"><a href="#agents_inc"><sub>^ Back to top</sub></a></div>

## 2. Why it exists

Delegated model work can look done while it is wrong. A flat pool of agents has no way to catch that. `agents-inc` borrows a [corporate org chart](https://github.com/domattioli/agents-inc/blob/main/docs/governance/DELEGATION-MODEL.md). The CEO is you. The CoS (chief of staff) is the session you talk to. A Lead manages one run, and a Worker reports to a Lead.

Workers take routine work, and the Lead manages them. An author never grades its own work: the Lead checks what its Workers report before anything moves up. Savings are not yet measured, so none are claimed ([docs/PLAN-MVP.md](https://github.com/domattioli/agents-inc/blob/main/docs/PLAN-MVP.md)).

<p align="center"><a href="https://github.com/domattioli/agents-inc/blob/main/docs/assets/demo.mp4"><img src="https://raw.githubusercontent.com/domattioli/agents-inc/main/docs/assets/demo.gif" width="800" alt="An animated company tree: you and an Executive talk a request through, an Orchestrator hands work to Workers and Grunts, and a reviewer sends one result back until it passes."></a><br><em>Illustration of how agents-inc delegates and checks work.</em></p> <!-- terms: historical -->

<div align="right"><a href="#agents_inc"><sub>^ Back to top</sub></a></div>

## 3. Installation

Requirements: Python 3.11 or later, Bash 3.2 or later, `jq`, `curl`, and the Claude Code CLI signed in to an Anthropic subscription. The Codex CLI is optional; when present, it serves the Codex rungs and cross-vendor review.

### License limits

agents-inc is licensed under the PolyForm Small Business License 1.0.0, plus terms that forbid AI training. Use for the benefit of a company is a permitted purpose only when the company has fewer than 100 total individuals working as employees and independent contractors, and less than 1,000,000 USD (2019) total revenue in the prior tax year. The revenue limit rises with the U.S. Bureau of Labor Statistics consumer price index for all urban consumers (U.S. city average, all items, not seasonally adjusted, 1982–1984=100). Read the full terms in [LICENSE](https://github.com/domattioli/agents-inc/blob/main/LICENSE) before you install.

### Install

Use pipx or a virtual environment. Do not install into the system Python.

```bash
pipx install agents-inc
agents-inc install     # skills ship in the package; no checkout needed
agents-inc doctor      # first line prints READY when the install works
```

```bash
python3 -m venv ~/.venvs/agents-inc
~/.venvs/agents-inc/bin/pip install agents-inc
~/.venvs/agents-inc/bin/agents-inc install
~/.venvs/agents-inc/bin/agents-inc doctor
```

Restart Claude Code (and Codex, if used) after the install. `agents-inc install --without-codex` skips Codex on purpose. To install from a git checkout instead, pass `--source <checkout>`. Optional Gemini, Mistral and OpenRouter keys, the setup decision tree and key storage rules are in [docs/START-HERE.md](https://github.com/domattioli/agents-inc/blob/main/docs/START-HERE.md).

### Platforms

Gate isolation depends on the operating system. The dispatch route does not run a review step on any platform.

| System | Gate isolation | Result when every gate passes |
|---|---|---|
| macOS | Each gate runs under its own `sandbox-exec` profile. | `green` |
| Linux | None. Gates run with your user's file access. | `unverified` (`gates-unsandboxed`, exit 4) until you store consent |
| Windows | None. There is no `sandbox-exec`. | `unverified` (`gates-unsandboxed`, exit 4) until you store consent |

A dispatch that starts inside the Claude Code Bash sandbox, with the provider API reachable, cannot start `sandbox-exec`. Its gates then run without one, and the result is the same as on Linux.

**What isolates each route.** The route matters as much as the operating system.

| Route | macOS | Linux | Windows |
|---|---|---|---|
| Direct Claude delegate (`agents-inc dispatch`) | No wrapper. Only the tool permissions in the Claude call limit it. | Same as macOS. Not tested. | Same as macOS. Not tested. |
| Broker Claude Worker | Runs under `sandbox-exec` with a profile that limits writes. | Refused (`no-sandbox-backend`). | Refused (`no-sandbox-backend`). |
| Codex delegate | The Codex CLI's sandbox (`read-only` or `workspace-write`, set by agents-inc). | The Codex CLI's sandbox. Not tested here. | The Codex CLI's sandbox. Not tested here. |
| Guest agent type in Claude Code (`agents-inc:luna` and others) | The host runs the tools, under Claude Code's permission rules and Bash sandbox. agents-inc adds no wrapper. | Same. Not tested. | Same. Not tested. |

On Windows, `agents-inc dispatch --cancel` cannot signal a delegate. It prints `nothing to cancel`. The test suite runs on Windows in CI. Tests that need POSIX features are skipped there, about a quarter of the suite, among them many dispatch, broker and install tests.

Only a route with a review step records a reviewing model. Dispatch records `review=none` and `accepted=not-recorded`. The governed path has a reviewer, and it is off by default.

### Gates without a sandbox

`unverified reason=gates-unsandboxed` means every gate passed, but the gates ran without a sandbox and you have not stored consent. The run cannot end `green` until you store consent.

To store consent, add this to `~/.config/agents-inc/settings.json`. Merge it into the existing content: keep every other key, and add the `gates` object if it is missing.

```json
{"gates": {"unsandboxed": "allow"}}
```

Dispatch reads the file before each launch. If the file changes between the launch and the end of gates that ran without a sandbox, the result becomes `unverified reason=consent-changed`. A red result stays red.

Consent is a label. It makes the outcome line honest. It is not a barrier against code that runs as you. The gate environment filter does not restrict file access.

### API keys and workers

Workers do not inherit `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY` or `CODEX_API_KEY`. If you sign in with one of them instead of a subscription login, list it in `~/.config/agents-inc/settings.json`. Merge it into the existing content.

```json
{"worker_api_keys": ["ANTHROPIC_API_KEY"]}
```

A Claude worker can get only the two `ANTHROPIC_` names, and a Codex worker only the two others. Use of a listed key can be billed. `CLAUDE_CODE_OAUTH_TOKEN` is a subscription login and still passes. There is no environment switch. The setting covers only the inherited environment: a key that the tool loads from its own settings (the `env` block, `apiKeyHelper`) is not covered. A worker that fails while a name was withheld from it prints `WB_API_KEY_NOT_PASSED` with that name. When `ANTHROPIC_BASE_URL` or `OPENAI_BASE_URL` is set and the worker would get none of the names you have set for it, it is not started, because its subscription login would go to that address. A wrong value or an unknown name in `worker_api_keys` is reported in the same message, a list entry by its position. The handling of `ANTHROPIC_AUTH_TOKEN` and `CODEX_API_KEY` is tested with stub programs only, not against the real CLIs.

This covers `agents-inc dispatch` (the Lead too) and `agents-inc run`, the free-provider wrappers, the brief pipeline, reviewer, gateway, the bench in `agents_inc/bench.py`, and the codex-bridge server, job runner, agent scripts and probes. `agents-inc doctor` says which of the four names are set and whether each is passed or withheld. A session that you or your host start yourself gets your environment unchanged, and so do `tools/delegation_bench.py`, `tools/demo/opus_demo.py` and `docker/luna_stress.sh`. For an `@@` alias with a Claude model, the printed start command unsets the withheld names, but your host runs it. A listed name reaches only its own vendor, so a Claude worker cannot get `OPENAI_API_KEY`, for example for tests that need it. A key from a tool's own login is not covered either. Broker Workers cannot sign in with a key, even when it is listed, so a user with only a key cannot use them. An isolated Codex run also needs the file login of `codex login`. The free providers' own keys are not affected.

### Hooks this installs

`agents-inc install` adds these hooks to `~/.claude/settings.json`, plus `"agents-inc dispatch *"` (the only pattern) under `sandbox.excludedCommands` so a sandboxed Bash can start a dispatch (a broker Claude Worker runs under `sandbox-exec`; a direct Claude delegate runs without a wrapper and is limited by its tool permissions; a Codex delegate uses the Codex sandbox; on macOS each gate runs under `sandbox-exec`, and on Linux and Windows gates run without one). It prints the entries first and asks before writing; `--yes` skips the question, and with no terminal and no `--yes` it writes nothing and prints the command to run. `--no-sandbox-exclude` leaves the exclusion out. `install` and `repair` replace an older `"agents-inc *"` entry and the dropped `run`, `repair` and `install` entries with that one. `agents-inc run`, `repair` and `install` are run by the operator in a terminal; from a sandboxed session they refuse (exit 69) and print the command line to run. `agents-inc unwire` removes only these entries.

Install also asks, once per free provider, whether guest agents may start in any workspace (`all`), ask each time (`ask`) or never run (`none`). A run with no terminal asks nothing. Set it with `--allow-provider <p> --allow-scope all|ask|none`, and change it later with `agents-inc native default <p> all|ask|none` (D94). Each per-user default path has one environment override; the list is in [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md#path-overrides).

- `SessionStart` gives Claude Code and Codex host-specific routing guidance.
- Claude Code's `PreToolUse` hook checks Agent/Task routing, prevents persona
  impersonation, and warns about duplicate delegations. The `PostToolUse` hook
  records the result and releases the foreground task's duplicate claim.
- Codex's `SubagentStart` and `SubagentStop` hooks record observed lifecycle
  events when the host runs trusted hooks.
- Claude Code's `UserPromptSubmit` hook routes `@alias` questions with
  `--legacy-routes`.

### Choose the route in your host

| Host | Route |
|---|---|
| Codex | Use a native subagent when the session offers the requested model and permits delegation. Reserve agents-inc dispatch in Codex for authorized Claude integration tests. |
| Claude Code | Use Agent for an offered Claude model when the agent gate permits it. With the mod, use Agent with a registered guest type such as `agents-inc:luna` for an authorized cross-provider task. Check `agents-inc native status`. |
| Gemini | Use a native subagent if the current session offers it and permits the task. |
| Scripts and broker Workers | Use governed `agents-inc dispatch` within the existing grants. |

Resolve the requested model against the host's current catalog. Keep the brief
and file scope small. Let the host handle required approvals and continue
independent work if a delegate is unavailable or denied. Verify the result before
accepting it. The [routing and ledger guide](docs/HOW-IT-WORKS.md#native-delegation)
describes what each host records.

**Claude agent gate.** The default `advisory` mode allows host-permitted
Claude Agent calls. `off` also leaves these calls to the host. `enforce`
allows the foreground types `Explore`, `Plan`, `claude-code-guide`, and
`statusline-setup`, plus the registered agents-inc types. `Explore` may also
run in the background, unless a user or project agent file redefines that
name, the call sets another field such as `isolation`, or the gate cannot check:
the call names no working folder, or an agent file or folder cannot be read or
checked in time. An `Explore` call counts as background unless it sets
`run_in_background` to `false`. The gate checks user and project agent files
only. All modes retain the persona guard. Check the effective mode with `agents-inc doctor` and
configure it with `agents-inc repair --agent-gate enforce|advisory|off`.

The relay type, `mcp__agents-inc__run` and `@alias` are optional legacy routes.
Enable them with `agents-inc install --legacy-routes` or
`agents-inc repair --legacy-routes`. Repair preserves that choice unless
you pass `--no-legacy-routes`.

### Status line (optional)

agents-inc ships a Claude Code status line that shows token use, cost and
plan limits per model for Anthropic, OpenAI and free or Gemini models, with
machine gauges on the left. `agents-inc install` offers it once on a terminal
(default no). To add it later, run:

```bash
agents-inc statusline install
```

This copies the files to `~/.local/share/agents-inc/statusline/` and sets
`statusLine` in `~/.claude/settings.json`. It keeps every other key, writes a
timestamped backup first, and records the previous value.
`agents-inc statusline remove` restores that value. The status line needs
`bash`, `jq` and `python3`.
The copy does not follow upgrades: after you upgrade agents-inc, run
`agents-inc statusline install` again to refresh it. `agents-inc uninstall`
also runs `agents-inc statusline remove`.

Choose the layout and up to three tables:

```bash
agents-inc statusline list                        # built-in tables and layouts
agents-inc statusline set anthropic openai free   # tables, left to right
agents-inc statusline set --layout classic        # or session (the default)
agents-inc statusline set --title anthropic=WORK  # table header; anthropic= restores CLAUDE
agents-inc statusline show
```

The table headers default to CLAUDE, OPENAI and GEMINI (OTHER for `free`). A
header is at most 10 printable ASCII characters.

The choices live in `~/.config/agents-inc/statusline.json`
(`AGENTS_INC_STATUSLINE_SECTIONS` overrides the path). A table can also show
the output of your own command. Add it to that file by hand, for example
`{"title": "WEATHER", "command": ["curl", "-s", "wttr.in?format=3"], "width": 30, "ttl_s": 600}`.
The command runs without a shell, with a 2-second timeout. Its first six lines
fill the table. [SPEC.md](scripts/statusline.d/SPEC.md#layout-and-sections)
has the details.

<div align="right"><a href="#agents_inc"><sub>^ Back to top</sub></a></div>

## 4. Quick start

Name your models in plain English. The ladder decides who manages whom, and the rest fills in. You do not hand-pick every model or write JSON.

Write the request to the CoS as `<task>. <models>.`, for example:

> "Fix the parser. opus, haiku."

The higher rung manages and the lower rung reports to it, so opus is the Lead and haiku is its Worker. Defaults fill the rest: effort medium, gates derived from the task, and the home repo from the consumer's `AGENTS.md`. Each extra word, such as an effort level, overrides one default.

| Rung | Claude | Codex | Role |
|---|---|---|---|
| Principal | fable | astra | Final say, irreversible acts, conflicting results |
| Senior | opus | sol | Decompose, dispatch, plan |
| Associate | sonnet | terra | Normal coding, research, synthesis |
| Junior | haiku | luna | Classify, extract, summarize, or make task-authorized edits; free Gemini, Mistral and OpenRouter models enter only here |

A rung is an ordered band of models, and a level is not a role. Earlier releases called the rungs `Executive`, `Orchestrator`, `Workhorse` and `Grunt`; those words still work in settings, request files and ledgers (D110).

For governed dispatch, the CoS uses one command to render and lint the brief, snapshot the tree, launch the delegate and run the checks:

```bash
agents-inc dispatch --slots slots.json --model sonnet --dry-run
agents-inc models chain supervisor=opus                            # change the default REPORTING CHAIN
```

Every dispatch prompt carries a `REPORTING CHAIN` line derived from the ladder, and every launched dispatch writes one `dispatched` row to the ledger. Codex delegates can write to `--cwd` by default, the same as a Claude subagent; the slot `CODEX_WRITE: no` makes one read-only. Codex delegates with a shell under dispatch get a fixed read grant on the whole disk. Your host's read rules do not change it. A secret wall blocks credential files, the Codex login file and any key or env file you move with an override. A secret file outside those patterns stays readable (D93). The supervisor default in the reporting chain is the CoS, the party that dispatches (D97). Free models keep to small diffs: 50 changed lines by default, set with `agents-inc repair --role free_diff_lines=N` (D96). Use `TASK_ACCESS: read` to deny worker workspace writes, or `TASK_ACCESS: write` with `FILES_IN_SCOPE` for an authorized edit. Existing dispatches without the field retain their previous permissions. Scope is checked after execution; supervisor gates run on the host. A worked slots file is in [skills/workerbee/slots.md](https://github.com/domattioli/agents-inc/blob/main/skills/workerbee/slots.md).

**Narrate (prototype, macOS).** `agents-inc narrate on` enables a watcher; `agents-inc narrate run` follows the active Claude Code transcript and speaks a two-sentence digest of each new assistant message with `say`. luna writes the digest through `agents-inc run`, so message text leaves the machine: messages with a classification marker are skipped, and `--summarizer local` makes no model call. Other options: `--voice`, `--transcript`, `--decide-only`, `--once`, `--dry-run`; `off` and `status` complete the set. Design: [docs/proposals/narrate.md](https://github.com/domattioli/agents-inc/blob/main/docs/proposals/narrate.md).

For a trusted MCP client, `agents-inc mcp --cwd /absolute/workspace` exposes governed dispatch, status, results, cancellation, and follow-up; see [the MCP adapter guide](docs/HOW-IT-WORKS.md#workspace-bound-mcp-adapter). Write tasks and host gates require the server’s `--allow-writes` flag.

Two more entry points need no dispatch. `PYTHONPATH=. python3 tools/governance_demo.py --fake`, run from a checkout, shows routing, policy checks and ledger records with no provider keys. With `--legacy-routes`, `@haiku <question>` inside any Claude Code session sends one side question to a Haiku model before the session model runs ([docs/at-route/AT-ROUTE.md](https://github.com/domattioli/agents-inc/blob/main/docs/at-route/AT-ROUTE.md)).

<div align="right"><a href="#agents_inc"><sub>^ Back to top</sub></a></div>

## 5. How it works

![Delegation and support flow: CEO, CoS, Lead, and Worker roles across the nine speckit phases, with model rungs shown as cost classes](https://raw.githubusercontent.com/domattioli/agents-inc/main/docs/assets/delegation-model.svg)

- **Routing.** A router picks the vendor and rung for each task from a written policy ([agents_inc/routing.json](https://github.com/domattioli/agents-inc/blob/main/agents_inc/routing.json)). Rung names are cost classes, not job titles; the reporting chain sets the role.
- **Grilling and speckit.** The CoS grills you one question at a time until the request is sharp, then a speckit pipeline gates it through spec, plan, tasks and review.
- **Verification.** A deterministic verifier checks cited claims with no model call. A reviewer from a different vendor then checks the meaning. A Worker's own PASS never decides acceptance.
- **Ledger.** An append-only JSONL and SQLite ledger records every dispatch, return, review and acceptance decision.
- **Models.** Each Codex alias is pinned to one slug. `agents-inc models` reports drift. Model sync promotes new Codex slugs in `approve` or `auto` mode and skips pinned aliases.

The full description, including the delegation limits, the 14-element prompt contract, the verification flow and the comparison with other tools, is in [docs/HOW-IT-WORKS.md](https://github.com/domattioli/agents-inc/blob/main/docs/HOW-IT-WORKS.md).

<div align="right"><a href="#agents_inc"><sub>^ Back to top</sub></a></div>

## 6. Limitations

- Cost savings and accuracy against a baseline are not measured. Passing local tests show that the code behaves as written, not that it is reliable in production.
- The governed path is off by default, so a fresh install does not run the enforced cross-vendor review.
- Cross-vendor review catches disagreement between models. It does not catch a blind spot that both vendors share.
- Deterministic checks cover what a script can express, such as a file, a quote or an exit code. They do not replace human judgment on scope or design.
- `agents-inc dispatch` must run outside a sandbox, because the sandbox blocks the provider API. Inside a Codex sandbox it always refuses. Inside the Claude Code Bash sandbox it refuses a Codex delegate, and a Claude delegate too unless the provider API is reachable. A refusal exits 69 before any delegate starts and prints the fix: add `"agents-inc dispatch *"` to `sandbox.excludedCommands`. `agents-inc install` and `repair` add that entry; `agents-inc doctor` warns `WB_SANDBOX_EXCLUDE_MISSING` when it is gone.
- The `brief` pipeline runs Claude, Codex and local Ollama only. It does not run the Gemini, Mistral or OpenRouter routes, so it skips them and picks a route it can run.
- Free-model capacity varies: a probe on 2026-09-29 found 429 or capacity errors on several free models ([docs/BENCH.md](https://github.com/domattioli/agents-inc/blob/main/docs/BENCH.md)). Artifacts stay local; remote publication (Bindle Backend B) is not built.

Updates: new sessions and `agents-inc doctor` tell you when a newer release is on PyPI (one check a day; `AGENTS_INC_NO_UPDATE_CHECK=1` turns it off).

Found a bug or want a feature? `agents-inc report bug --title "..." --body "..."` (or `report feature`) prints a draft issue with your version, doctor result and OS; home paths become `~`. Add `--submit` to file it on GitHub with your own `gh` login.

<div align="right"><a href="#agents_inc"><sub>^ Back to top</sub></a></div>

## 7. Documentation

| File | Reader |
|---|---|
| [docs/START-HERE.md](https://github.com/domattioli/agents-inc/blob/main/docs/START-HERE.md) | New users: setup, providers, keys, first job |
| [docs/HOW-IT-WORKS.md](https://github.com/domattioli/agents-inc/blob/main/docs/HOW-IT-WORKS.md) | Operators and agents: dispatch, verification, comparison, HTTP bridge |
| [docs/EXTENDING.md](https://github.com/domattioli/agents-inc/blob/main/docs/EXTENDING.md) | Adding a vendor, model, task class or domain |
| [docs/DECISIONS.md](https://github.com/domattioli/agents-inc/blob/main/docs/DECISIONS.md) | Binding rulings, with rationale and evidence |
| [CONTEXT.md](https://github.com/domattioli/agents-inc/blob/main/CONTEXT.md) | Glossary: CEO, CoS, Lead, Worker, Mandate, Home repo |
| [skills/workerbee/QUICKREF.md](https://github.com/domattioli/agents-inc/blob/main/skills/workerbee/QUICKREF.md) | Short form of the dispatch rules |
| [docs/RELEASING.md](https://github.com/domattioli/agents-inc/blob/main/docs/RELEASING.md) | Release runbook |

<div align="right"><a href="#agents_inc"><sub>^ Back to top</sub></a></div>

## 8. Citation and license

The DOI for all versions is [10.5281/zenodo.22670100](https://doi.org/10.5281/zenodo.22670100). GitHub's "Cite this repository" button reads [CITATION.cff](https://github.com/domattioli/agents-inc/blob/main/CITATION.cff).

> Cite as: DO Mattioli (2026). agents-inc: Cross-Vendor Governance for an Agentic-AI Workforce. Zenodo. https://doi.org/10.5281/zenodo.22670100

agents-inc is licensed under the PolyForm Small Business License 1.0.0 ([LICENSE](https://github.com/domattioli/agents-inc/blob/main/LICENSE)) **plus** additional terms that forbid AI training ([LICENSE-AI.md](https://github.com/domattioli/agents-inc/blob/main/LICENSE-AI.md)). Both apply. Notices: [NOTICE](https://github.com/domattioli/agents-inc/blob/main/NOTICE).

<div align="right"><a href="#agents_inc"><sub>^ Back to top</sub></a></div>
