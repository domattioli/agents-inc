# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.11.0] — 2026-12-24

This release limits what a gate can see and do, and repairs many faults in governed runs, dispatch, the hooks, storage and the Board. Two changes can stop a gate that passed before: gates no longer see your full environment, and a machine without `sandbox-exec` needs your stored consent. Stricter checks can also stop a run or call that passed before; see Breaking. New are native agent types for the Senior, Associate and Junior rungs, a one-message run on a free model, and an example of a gate that catches a planted defect.

### Breaking

- Gates no longer get the full environment. They get a fixed list of names and never a name with `KEY`, `TOKEN`, `SECRET`, `PASSWORD` or `CREDENTIAL`. A gate that needs a parent variable fails until you set it with `argv: ["env", "NAME=value", ...]` (D103, #274).
- A machine without `sandbox-exec` (Linux, Windows) ends `unverified` with reason `gates-unsandboxed` (exit 4) until you store consent: `{"gates": {"unsandboxed": "allow"}}` in `~/.config/agents-inc/settings.json`. Consent labels the outcome line; it does not restrict code that runs as you (D103, #274).
- In `enforce` mode the agent gate now also lets the built-in `Explore` scout run in the background. `Explore` has Bash; it lacks Edit, Write and NotebookEdit. This can stop a call that passed before: an `Explore` call without `run_in_background` now counts as background, so it is refused when it sets another field (such as `isolation`), when a user or project agent file may redefine `Explore`, or when the gate cannot check that (the call names no working folder, or an agent file or folder cannot be read or checked in time). The gate checks user and project agent files only. Set `run_in_background: false` to run it as before.
- A workspace grant in `.workerbees/authorization.json` counts only when its value is JSON `true`. Any other value, or a file that cannot be read, means no grant.
- Workspace records for free providers are read more strictly. A workspace record file (`native-allow.json`) that cannot be read as valid records grants nothing, also under the `all` default, until it is repaired. Native runs on Gemini, Mistral or OpenRouter, and `agents-inc run` on a free model with `--classification`, stop with `records-damaged`. The yes/no flags in `governance.json` must be JSON `true` or `false`.
- A Codex run is refused when a path in its permission profile holds `*`, `?`, `[` or `]`, which Codex reads as a pattern. The message names the characters.
- The `WORKERS SPAWNED` line is read more strictly. No longer read: `0 this turn; 1 total`, `0 this turn, 1 total for the run`, a note after `this turn` with a word such as `not` or `maybe`, a count of more than 4 digits, a count line that stands alone in a code fence, two count lines with different counts above 0, a count line of 0 after a higher count, and a count of 0 in a report that also names a higher one. Such a run ends with `workers-spawned-missing`. `0 this turn (1 total)` is still read.
- A dispatch that would otherwise be green ends `unverified` with reason `output-pipe-left-open` when a process that was not stopped still holds its output pipe. Before, the turn waited for that process and could end green.
- Workers that agents-inc starts no longer inherit `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY` or `CODEX_API_KEY`. If you sign in only with one of them, list it in `worker_api_keys` in `~/.config/agents-inc/settings.json`. The value is a JSON list of names, for example `["ANTHROPIC_API_KEY"]`, and a name reaches only a worker of its own vendor, so a Claude worker cannot get `OPENAI_API_KEY`. A worker is not started when a base URL is set for its vendor, a key of that vendor is set, and none of the set keys is listed; the message names both ways out, listing the key or unsetting the base URL. Broker Workers cannot sign in with a key, even a listed one. Not covered: a key that the tool loads from its own settings or login, sessions that you or your host start, `tools/delegation_bench.py`, `tools/demo/opus_demo.py` and `docker/luna_stress.sh`.

### Removed

- The `codex-bridge` skill. `workerbee` now holds its text in `references/bridge-and-free-models.md`. The programs stay in `skills/codex-bridge/`, so no path changes. `agents-inc repair` removes the old skill links, and `agents-inc rollback` puts them back (D114). **Upgrading from a checkout: run `agents-inc repair --source <checkout>` twice.** The first run is still done by the old release, which keeps the links and the old block text. `agents-inc doctor` prints `WB_SKILL_RETIRED` until the second run.
- The `ollama-guard` skill, unused (D114). The last commit that holds it is `bd5e849`.

### Added

- Guest agent types `agents-inc:carbon`, `agents-inc:neon` and `agents-inc:hydrogen` (Gemini through the Antigravity CLI), with the same host-run tools as the Codex types. They are offered only when `agy` is installed and the operator ran `agents-inc native allow antigravity --workspace <path>`; `agy` is configured to use no tool of its own, and a step is stopped if its stream shows otherwise, which may refuse every step on a default `agy` setup. They are not offered on Windows or when `agy` has global hooks, plugins or MCP servers. `agy` also sends its global rule files and keeps transcripts (D118, #197).
- The mod registers `agents-inc:senior` (opus), `agents-inc:associate` (sonnet) and `agents-inc:junior` (haiku, read only) as native Claude agent types, so the agent list shows the rung (#197).
- A dispatch run on the Board can be opened and stopped, and an open failed run shows the recorded reason (#192).
- The tests of both mods run in CI (#288).
- `agents-inc example` shows one gate that catches a planted defect, without keys, a model call or a write to your home folder (#280).
- `agents-inc statusline install|remove|set|show|list` sets up and changes the status line. A user file, `~/.config/agents-inc/statusline.json`, chooses the layout, the table sections, their titles and your own command sections.
- A `session` status line layout with cache figures for the current session (`WARM`, `RISK`, `LAST`, `SESS`, `SAVE`, `WRIT`).
- `scripts/agy_run.py` runs `agy` headless and records the token counts it returns, so those calls show in the status line. A call with no usage records nothing.
- An Antigravity adapter sends text-only briefs to Google subscription models through `agy`, with a workspace data grant, size and time limits and no paid fallback.
- `agents-inc freehand guide|run` starts Codex delegates from Freehand through Bash. The run uses an isolated home forced to the ChatGPT login and sends no prompt unless `codex login status` confirms it.
- Freehand gets a status panel adapter, a run watch that lists dispatch `run.json` records, and an ask-user-question bridge.
- `render_dispatch.py --prompt-mode extensive|compact|reference` and a private prompt audit compare prompt sizes. The default stays `extensive`.
- `agents-inc ledger append --evidence <url-or-path>` (repeatable) stores pointers to a delegate's output on the return row. A pointer is never fetched or checked and never counts as a verdict (#250).
- `agents-inc run --prompt-file <path>` reads the prompt from a file instead of stdin. A missing or non-regular file exits 2 before any model call (#234).
- `agents-inc run --model <free slug>` sends your prompt unchanged as one message to a free Gemini, Mistral or OpenRouter model and prints only the reply. It writes a usage record (`usage.json` in a run directory, and `--usage-out <file>`), counts toward the daily cap and exits 75 at the cap. `--classification` checks a `native deny` record and a confidential grant. `agents-inc caps` shows each cap and today's count, and a `daily_caps` setting in `settings.json` overrides the cap for every free route (#244).

### Changed

- `agents-inc doctor` has a `worker-keys` line, which shows the key names that are set and whether each is passed, and warns when the setting is unusable. Its `claude-login` check asks with the worker's environment.
- The `workerbee` skill puts its hard stops and cost rules directly under the introduction, so they are still there when a host brings back only the start of the skill after compaction. It now says that a measurement run is not delegation, and it no longer asks for polling of native background helpers, whose completion the host reports. Every other dispatch that outlives one tool call is still polled.
- The session on the top rung (fable, astra) may write a small edit itself when a brief would cost more than the edit. Before, the shipped text told it to delegate all writing. `agents-inc repair --role executive_judgment_only=true` brings the old rule back (D115).
- The `opus` and `sonnet` rungs now run `claude-opus-5-6` and `claude-sonnet-5-6`, and the status line placeholder roster lists the current Claude models.
- The auto-mode warning for guest agents (hook text and the prompt note) now says the host refuses a Codex or free-model agent's Bash calls (no classifier verdict) and that allow rules do not change that. Write and Edit work inside the session's working directories. The text no longer mentions a session scratchpad. The Codex circuit breaker now reroutes to the Claude rung only after a recorded Bash refusal and only for a dispatch that declares it needs Bash (a `NEEDS_BASH: yes` line in the brief, or `agents-inc native gate --bash`); every other dispatch keeps its Codex rung (#302).
- The Bash hook no longer refuses a harmless loop that names this repository and sets a variable after `do`, `then` or `{`. The same reading also closes a gap: a launcher held in a variable, behind such a word and an assignment, is refused again. A `bash -c` text with a variable in it passes when the call never names agents-inc.
- The four rungs are now named Principal (fable, astra), Senior (opus, sol), Associate (sonnet, terra) and Junior (haiku, luna), in the docs, help text and the delegate pane. The old words (Executive, Orchestrator, Workhorse, Grunt) still work everywhere a rung word is read: settings, ledger rows, request files, `--tier junior` (`--tier grunt`), `models chain principal=` (`executive=`) and `--rung`. Stored values and setting keys keep their old spelling, so no install needs a migration. Naming only; no routing or limit changes (D110, #297).
- The dispatch gate line now sends read-only scouts longer than three tool calls, triage and test runs to the cheap tier (haiku, and luna for test runs). Code edits still go to sonnet. New setting `roles.read_delegate_model` (`"haiku"` or `"sonnet"`) picks the scout model (D108).
- The Codex route line names luna for test runs and scouts.
- The speckit pipeline runs `implement` on sonnet and escalates to opus. `checklist`, `tasks-to-issues` and `split` stay on haiku. This ends a clash between the pipeline text and the role defaults (D108).
- QUICKREF and `docs/governance/ROUTING-RANKING.md` list the tasks the cheap tier owns.
- The pasted dispatch header and two slot labels are 31% shorter: 3,150 characters against 4,599, with every lint marker and the training opt-out line kept. `tests/test_prompt_budget.py` holds the limit of 3,219 (D106).
- A Codex guest agent (luna, terra, sol, astra) gets a prompt about 67% smaller: 27,168 characters against 83,241 on a synthetic fixture of 153 tools. It gets every instruction file at up to 12,000 characters each, full entries for the core tools and the tools the brief names, names only for the rest, and a short sandbox note. The first call to a name-only tool is held until its full entry is sent. Deferred tools are out of reach (D106).
- `hooks/native/prompt-budget.test.ts` fails when a guest prompt part grows past its limit and names the part and its size (D106).
- README states the license limits, pipx and virtual-environment steps and what each operating system isolates (#281).
- Status line table headers default to `CLAUDE`, `OPENAI` and `GEMINI`, and you can rename them.
- Model names are colored by tier, and Gemini rows show the model version. Claude models served through `agy` count under `GEMINI`, not `CLAUDE`.
- One word per concept (D107): `Planner`, `Executor`, `Reviewer` and `Scout` name tasks, "harness" names the agent CLI, and `Freehand` names only the Freehand harness.

### Fixed

- Safety: API keys are no longer in the arguments of `curl`, the relay redacts whole stderr lines, and the hook keeps its denials when a value holds half an emoji.
- Checks: a quote cut out of a longer word or number is rejected, each list item of a draft needs its own citation, a draft with uncited sentences asks for a human decision, and malformed model JSON ends as unparsed.
- Governed runs: a stopped run names its real reason, Ctrl-C or a kill frees the workspace, an unusable store copy no longer breaks the run, and the frontier gate reason reaches the gateway, corrections and the SQLite ledger.
- Storage: a damaged ledger line no longer costs the rows next to it, two processes can create the store at the same time, and an artifact that is captured again keeps its bytes and gets a new date.
- Workers: a timeout or Ctrl-C stops the whole process group, a CLI that cannot start is reported, the limit messages of Claude Code pause a run, and a capacity message on a finished run does not (D116, #253).
- Dispatch: cancel counts a group of zombies as gone, a Codex Worker can run git in its temp folder (#114), a denied command gets only grants that can allow it (#135), and an unreadable slots file gets a refusal with the fix.
- Hook: a blank or comment line around a dispatch is fine, QUICKREF loads on a dispatch and not on a search for one, and the duplicate claim stays while an agent runs in the background.
- Mods: the Board survives `/resume` and keeps a blank after a long name, a guest's final report shows as text in its window (#190), a failed agent list no longer answers the step of a plain Claude subagent, and Codex no longer warns about the hooks of both mods (#267).
- Wrappers: prompts over 128 KB work on Linux, the `@haiku` check-in card runs without tools (#257), and `usage_report.sh` counts days from the real time and accepts rows without a model name.
- `skills/codex-bridge/scripts/poll.sh` works on Linux. Before, it stopped with an error for a running job, and it either reported a finished job as `DIED` or took its own process for the job. The `workerbee` skill now gives the script's real path.
- A second `agents-inc repair` of the same release keeps the older release, so `agents-inc rollback` still works. Before, rollback said "nothing to roll back".
- An interrupted rollback puts the previous release and its receipt back. Before, recovery deleted the receipt.
- The `@`-alias guide lists the right models and says that Codex aliases need no bridge server.
- A dispatch that names no helper models no longer gets a helper budget. With `ALLOWLIST` blank or `none` and no `FAN_OUT`, the prompt said "do all work yourself" and also allowed 4 or 6 Workers; the default is now zero. An explicit `FAN_OUT` still wins (D113, #305).
- The status line `CTX` gauge no longer scales the percentage a second time on Claude Code 2.1.336 and later, so it no longer reads far too high.
- The price file charges `claude-sonnet-5-5` cache reads at $0.10 per million tokens instead of $0.20.
- Privacy: before this change a free-model agent (Gemini, Mistral, OpenRouter) was sent the host's instruction files, the memory index, the user-context block (which can hold an email address and git status) and text from the main session. The route now keeps only host notes with a known public head (auto-mode rules, environment, final-report delivery) and drops the rest. In a tool result a dropped note reads `[host note removed]`. The brief, the files the agent reads and command output still go to the provider (D106).
- The speckit pipeline preflight finds skills through `SPECKIT_SKILL_ROOTS`.
- On macOS and Linux, a free run that times out or is stopped with Ctrl-C now also stops its provider call.
- A failing Windows test job now fails the workflow run, and text files are read as UTF-8 on Windows (#138).
- The `up.sh` and `down.sh` scripts of `codex-bridge` keep the tunnel record across restarts, stop only processes they can identify, report "stopped" only when the process is gone, and keep a record they cannot read.
- The checks at session start share one time budget. A check that does not finish is named and never counts as passed. A slow `git status` no longer hides a stale install.
- The check for duplicate MCP servers no longer runs at session start; `agents-inc doctor` still runs it (#267).
- Board: Stop on an agent is offered only while it is running or waiting, checks the agent again before sending, and says what happened. A failed check is read from the exact reason code. A line says when dispatch runs are not visible because git does not ignore `.scratch` or cannot check it. Board text is cleaned before it is drawn.
- The relay tool `mcp__agents-inc__run` gives `agents-inc dispatch` the full `slots` and `cwd` paths that it checked, and names a bad one.
- The old delegate pane, which a session can no longer open, reads the agent list and run files only while open. Before, it did so every second of every session (#192).
- In a dispatch, and in `agents-inc run` with `--timeout` or `--thread`, a delegate that ends while another process keeps its output pipe open no longer holds up the turn. On macOS and Linux, reading stops after about 1 second of silence, or about 10 seconds in total, and everything left in the delegate's own process group is then stopped. On Windows, reading stops after 11 to 12 seconds, and nothing is stopped. The turn keeps the delegate's own exit code and the output read so far. If a process that was not stopped still holds the output, a dispatch that would otherwise be green ends `unverified` with reason `output-pipe-left-open` (exit 4), also after a resume. A slow live view no longer holds up reading. `agents-inc run --thread` still hands over every event: it waits for its reader, and with `--timeout` it ends with exit 124 when events are missing. Notes in stderr name output that may be cut and live-view lines not shown. On macOS and Linux they also name a leftover process that was stopped.
- The `WORKERS SPAWNED` line is read by one set of rules in dispatch and the report lint: a line names the count only when a number follows the words, with or without a colon or `=`; a model note stands in parentheses, and a note that expresses doubt is not read; a count of 0 takes only a note such as `none`, or a note without doubt after `this turn`; the last readable count line gives the count, and only the same count or 0 may stand before it; with a count above 0, a different number in a sentence or in a fenced report is ignored; with a count of 0, any higher number gives no count, quoted lines starting with `>` excepted; a line inside a code fence is read only when no line outside names the count, exactly one block names it, and that block holds the whole report; the report lint checks long lines fast; and the brief header says how to write the line.
- An unreadable roster counts as absent, and the model-map warning no longer prints the error text.
- The brief pipeline no longer picks an HTTP provider (Gemini, Mistral, OpenRouter) that it cannot run. It falls through to a Claude, Codex or Ollama route instead of ending `blocked`. README and HOW-IT-WORKS state the limit (#256).
- A brief draft with both a bad citation and an uncited sentence ends `returned`, not `needs-review`. The receipt still lists the uncited sentences (#255).
- Cancel stops a resumed turn that still runs; before, it printed `nothing to cancel` (#276).
- The bridge records usage before it writes the reply (#277).
- A settings change during unsandboxed gates ends `unverified` with reason `consent-changed` (#274).
- The outcome line and `run.json` say `review=none` and `accepted=not-recorded` on the dispatch route, and name `sandbox=` for the gates (#279).
- Checker scripts in a checkout load only with `AGENTS_INC_CHECKOUT_SCRIPTS=1` on a direct CLI call. The MCP server and `scripts/agents-inc` start the installed package with `-P` and a replaced `PYTHONPATH` (D104, #275).
- Cancel tells a denied signal (`cancel-denied`) and an unknown process state (`cancel-unknown`) from success, and marks a run cancelled only after the group is gone (#276).
- The bridge answers HTTP 502 `empty-reply` or `reply-unreadable` when Codex exits 0 with a blank or unreadable reply (#277). The bridge reads the reply as UTF-8 on every system.
- `CODEX_HOME` is not followed: one resolver, `agents-inc doctor` warns `CODEX_HOME_IGNORED`, the secret denies stay (D105, #278).
- The doctor reports a Claude login it cannot read as `could-not-test` (#281). The pipeline receipt names the reviewing model and `accepted=not-recorded` (#279).
- The status line SESS column for GPT models shows this session's guest-agent tokens and cost; it was always 0.
- The status line's Claude, Codex and Gemini usage and quota figures are corrected. A Gemini 5-hour bar shows `LOCK` with a countdown when the 7-day quota is used up.
- Auto-mode refusals of guest agent writes: auto mode cannot review a Codex or free-model agent's Bash, Write or Edit calls outside the session scratchpad, so they are refused every time. The native loop now stops at the first refusal (it waited for three) and says it is not an outage. In auto mode a guest agent's prompt carries a note to do read and review work and return changes as a diff, and the Agent hook warns before such a spawn. One recorded stop reroutes Codex write dispatch to the Claude rung (terra to sonnet, sol and astra to opus, luna to haiku) for the rest of that session only; there is no time window and a new session starts clean. The stop hand-back still carries a SALVAGE block with the unwritten Write and Edit content (20 KB cap).
- The default pin `astra` moves to `gpt-6.3-astra`. `gpt-6.2-astra` stays in the catalog.
- Two `native allow` or `native deny` calls at the same time no longer lose each other's record. A call on Windows that cannot get the lock within about 10 seconds writes nothing and reports an error.

## [0.10.0] — 2026-12-09

This release lets a lower rung call a higher rung, and makes slot `EFFORT` set the real effort. Install now sets the guest agent type switches, and DelegateAgent saves each reply to a file and reports a usage limit first. It also fixes native delegates that stopped on the first classifier no-verdict error.

### Fixed

- Native delegates continue after transient classifier no-verdict errors and stop after three consecutive affected tool-result turns (#262).
- The SessionStart hook follows `agents-inc native status`. Codex rungs offered as agent types go through the Agent tool. DelegateAgent covers the rest and read-only second opinions (#259).
- `native on` and `native off` say the change applies to new sessions. Install sets each Codex guest type's switch while you configure providers, so `sol`, `terra` and `astra` no longer start off. `--guest-type NICK=on|off` answers without a prompt; a non-interactive install switches each type on. Install never overwrites a stored switch (#260).
- DelegateAgent reports a Codex usage limit first, as `WB_QUOTA_PAUSED`, even when MCP server startup noise prints after it. It also reads the limit from the Codex session log. The error line skips `rmcp` noise (#263).

### Added

- DelegateAgent saves each reply to a new mode-0600 file under `~/.local/state/agents-inc/delegate-replies` and returns its path as `reply_file`. `AGENTS_INC_REPLY_DIR` moves the folder (#261).

### Changed

- A lower rung may call a higher rung, as far as the host allows, for example an advisor call or a speckit clarify or analyze call (D102, amends D46.3 and D92). A governed Lead's broker roster holds the higher-rung models named in its allowlist, plus the lower rungs D46.3 allows; never its own rung. Only plain entries count: a sentence with any other wording grants nothing. The dispatch lint accepts a reporting link marked `(upward call)`. The depth cap is unchanged. Grunts still never lead under `agents-inc dispatch` (#258).
- Slot `EFFORT` now sets the real `--effort` of a dispatch when its value starts with a level (`high`, or `high -- reason`). A `--effort` flag that differs from the slot is refused as `effort-conflict`. Under the broker, the request's effort replaces the Worker slot. The model no longer sees the slot's `EFFORT` line; `prompt.md` and the lint keep it. The slot no longer accepts `xhigh`, which no model takes. Guest agent types no longer run at a fixed `low`: they take the host's effort for the step, else the agent's own, else a rung default (luna `low`; terra, sol and astra `medium`). The host's `xhigh` and `max` run as Codex `max`. A higher level and a higher rung spend more of the Codex subscription per step (#264).

## [0.9.0] — 2026-12-03

This release adds guest-agent defaults at install, scout requests for DelegateAgent delegates, and wider reads for Codex delegates. It also cleans up the governance rulings and narrows the sandbox exclusion.

### Added

- Install asks once per free provider for a guest-agent default: `all`, `ask` or `none`. `--allow-provider <p> --allow-scope` sets it without a prompt and `agents-inc native default` changes it (D94, #242).
- A DelegateAgent delegate can end its reply with `SCOUT REQUEST:` lines. The supervisor grants, trims or refuses each one and resumes the delegate with the results (D92, #243).
- Codex delegates with a shell under `agents-inc dispatch` get a fixed read grant on the whole disk. Host read rules do not change it. A secret wall blocks credential files, the Codex login file and any key or env file moved with an override (D93, #247).
- `roles.free_diff_lines` sets the largest diff a free model may write; the default is 50 (D96).
- Environment overrides for the key store, the shared env file and the statusline config: `AGENTS_INC_KEY_STORE`, `AGENTS_INC_PROJECTS_ENV`, `AGENTS_INC_STATUSLINE_CONFIG` (D99). The list is in `docs/CONTRIBUTING.md`.
- `scripts/clear_scratch.py` prints pre-checks and a dry-run manifest before it deletes anything under `.scratch` (#245).

### Changed

- The default `SUPERVISOR` in a dispatch prompt is the CoS, the dispatching party (D97).
- The supported sandbox exclusion is `agents-inc dispatch *`. The refusal text, `doctor` and the docs name that exact pattern (D98, #246). Install and repair write only that pattern and remove the dropped `run`, `repair` and `install` entries; `agents-inc run`, `repair` and `install` refuse inside a sandbox and print the command for the operator (D98 amendment).
- The install summary names the `UserPromptSubmit at_route` hook only when `--legacy-routes` is on, and the free-provider prompt uses the right article and a full stop.
- Free-provider guest agents start through native agent types. OpenRouter daily limits and bad reply shapes are reported by name (#241).
- The status line config names the `gpt-6.2-astra` and `gpt-6.2-sol` ids, the same as the routing pins.
- The test suite runs on Windows in CI. Tests that need a POSIX shell or POSIX paths skip on Windows and give a reason. The Windows job stays non-blocking until the port is complete (#238; #138 stays open).

### Fixed

- Dispatch lint, resume and run-directory messages name the real problem (#237).
- The command guard refuses only real violations (#239, D88 amendment).
- Codex delegates stop on a missing verdict, and DelegateAgent has a token preflight and a hard deadline (#240).
- A flaky deadline test in docker no longer fails on zombie-only process groups (#248).
- Review fixes before the tag: the Codex login file and override paths stay blocked after every later grant, scout requests need a blank line and a resume id, the free-model limit shows in more hook modes, slot values no longer accept the old `supervisor` word, shell wrappers expand `~`, and opting out of the sandbox exclusion still removes old entries. The refusal for `run`, `repair` and `install` no longer yields to the sandbox override. Docs now mark old text as history.

### Docs

- Rulings D92 to D101 are recorded. D73 is marked not used. Amended entries carry a back-note, and a test checks them.
- D88 now names spec 052 for the read and text allowlist.
- A scoping note for firstmate ideas is in the docs (D100, #236).
- Human-facing docs match these changes.

### Known limits

- The pane picks for the codestral and nemotron-ultra models were deferred by the operator and not verified live.
- An OpenRouter 429 and an unparsable ministral reply could not be forced live. Tests with fakes cover both; neither was seen live.
- The scout round trip and the hook carrying `structuredContent` (D92) have no live proof yet.

## [0.8.0] — 2026-11-23

### Added

- The Board pane (mod 0.8.0) shows what needs you, what is in trouble and what each Worker is doing. It has three sections: NEEDS YOU, TROUBLE and WORKING (phase 1).
- The Chief of Staff can flag an ask, a decision or a blocker in its chat reply with a marker. The Board turns each marker into an Item and lets you reply inline (phase 2, D90).
- The Board covers every Team on the machine, not only the current session. `/board-send` sends a message to another session's Chief of Staff, `/board-memo` leaves a Memo for a running Worker in your own session, and `/board-tell` tells another session's Chief of Staff about one of its Workers (phase 3, D91).

### Fixed

- The Board pane no longer sets `closeOnEscape` to false, because the host accepts only true (#224).
- A Board hold now clears when the held tool finishes (#225).

### Docs

- D90 (chat markers, not a posting tool) and D91 (the Board Memo) are accepted.
- The glossary defines Team: one session and the delegates it started.

## [0.7.0] — 2026-11-18

### Added

- `agents-inc doctor` and `agents-inc repair` report an outdated Codex or Claude Code CLI, and a model pin the installed CLI cannot run. The check looks up the latest CLI version at the npm registry and sends nothing that identifies you. Set `AGENTS_INC_NO_UPDATE_CHECK` to turn it off (spec 047).
- `agents-inc dispatch --rules` lists the refusal rules. Every refusal names its rule, the value and the fix (spec 042).
- The delegate pane (mod 0.5.0) draws a mission map: a vertical spine of CoS, Lead and primary Worker, six task-category stations, pulses that follow who started whom, a status line and a feed with a dim rung column, and a static text map on narrow panes (spec 039). The pane now opens at session start; `/delegate-pane` reopens it.
- The delegate pane (mod 0.6.0) now holds the agents-manager delegation tree, new-agent form and message box beside the mission map, fed by one 1 s poll; on panes under 34 columns the form and message box sit behind one toggle line. The agents-manager mod and the native types list are gone. The installer installs only the delegate pane and removes `agents-manager` and a stale `luna-pane-local` entry when present; a second run changes nothing (spec 040). Upgrading from an earlier release takes two `agents-inc install` runs: the first runs the old installer and installs the new release, the second retires agents-manager and luna-pane.
- Persistent delegate handles: a guest agent keeps one conversation across calls and across a Claude Code restart, per provider, and a restart sends only the new messages. `agents-inc handles list` shows the handles of the newest session and `agents-inc handles retire <id>` ends one (spec 048).

### Changed

- Behavior change for scripts that read exit codes: a write dispatch that changes nothing in scope while its gates pass now ends `unverified` with reason `no-changes` and exits 4. It used to end green (#202).
- Dispatch, doctor and session checks report passed, failed or not checked. `unverified` exits 4 (spec 042).
- `agents-inc models` exits 1 and prints `NOT-IN-CATALOG` for a pin that the CLI catalog does not list. Pins show `unchecked` when the installed CLI did not write the catalog.
- Every dispatch prompt now carries a rewritten stop-on-block clause. A delegate never switches tools to get around a denied operation. It continues past incidental denials and reports them (#145).
- The default pins `astra` and `sol` move to `gpt-6.2-astra` and `gpt-6.2-sol`. They need a Codex CLI that lists those models (0.170.0 was used).
- Host-native delegation is the preferred route, and delegate guidance follows the host's permission flow. Task-scoped dispatch and the benchmark triage check are new (#206).
- Status line SESS cells take a pace colour after 5 minutes of session time. The old threshold was 30 minutes. The status line also shows measured usage and marks a stale window with its age (spec 043).
- Each role, rung and relation has one name in the docs and pane labels (spec 041).

### Fixed

- `agents-inc dispatch` from a folder outside git no longer stops with a raw git error. A read-only delegate runs with the snapshot skipped and the result reads `unverified` with reason `snapshot-skipped`; a delegate that can write is refused before launch with the fix (dispatch from a git repository, files in a git-ignored `.scratch/<task>/`). On this path the filesystem root, home and its parents, and folders inside a hidden folder at the top of home or `~/Library` are refused as cwd.
- On that non-git path a read-only Claude delegate now starts with `claude --restricted`. The Claude CLI then refuses any Read, Glob or Grep outside the cwd, including absolute paths, `~` paths, `..` paths and symlinks inside cwd that point outside it. The flag also skips user, project and local settings files, so user hooks and user deny rules do not apply to that delegate. The Claude CLI itself still reads its own files (login, session history). A read-only Claude delegate in a git repository is unchanged.
- The non-git path also refuses a cwd that is a mount point (a volume root such as `/Volumes/<disk>` or `/System/Volumes/Data`; subfolders stay allowed) and protects both the account-database home and `$HOME`. Because `--restricted` ignores the user's deny rules, dispatch now passes its own secret-file deny list (`.env` files, keys, `.netrc`, `.npmrc`, `.pypirc`, `credentials*`, `.aws`, `.ssh`, `.gnupg`) in a single `--settings` value for new runs and resumes. A resume takes the skip marker from the trusted record as well as run.json, and an unclear git answer refuses the resume.
- After an install from a clean git checkout, uncommitted edits there no longer make the install stale and stop every dispatch; only `HEAD` moving to a commit whose bundle files differ does (commit, checkout, reset, branch switch). `install` and `repair` warn when they install uncommitted changes, note a `HEAD` that is not on a tag, and START-HERE describes the release-worktree setup (#174).
- The delegate tool `DelegateAgent` reports a timeout as a timeout, with the thread id to resume, and a model the client rejects as a rejected model. Neither shows as a login failure now. Its description states that it is read-only.
- Dispatch from inside a Codex or Claude Code sandbox ends `blocked` with a hint, before script pinning, in place of `snapshot-error` (#207).
- The secret screen no longer refuses a quoted error after "the run failed" or "the run exited"; instructions inside quotes stay refused (#155).
- Dispatch lints a free-model brief that promises web access (#87, #155), warns on an external-effect grant, and refuses a bad slots location in the same shape as other refusals (#135, #155).

### Docs

- New tagline. The release notes open with it.
- The README gains a start-here line and a short illustration clip.

## [0.6.4] — 2026-11-12

### Changed

- The Zenodo description of 0.6.3 called it a license-only release, but 0.6.3 shipped the changes listed under 0.6.3 below. 0.6.4 corrects the description and covers both versions, because 0.6.3 has no Zenodo record.

### Fixed

- Dispatch warns on stderr when a Codex delegate's TASK or FILES_IN_SCOPE names a path outside the dispatch cwd, which it cannot read (#167, #112, #155).
- The update hint also names `pipx upgrade agents-inc` and `uv tool upgrade agents-inc` on a Python that pip refuses (PEP 668) (#155).
- The `mod install failed` warning now includes the last line of the Claude CLI error (#155).
- The `3 failure-gate` lint failure now states that a gate line needs a backticked command; QUICKREF lists the CLASSIFICATION values and the BASH_ALLOW rule (#155).

## [0.6.3] — 2026-11-11

### Changed

- License files only, no code change. LICENSE is now the official PolyForm Small Business 1.0.0 text, unmodified; the no-AI-training terms moved to LICENSE-AI.md and the required notices to NOTICE, and both still apply (#157).
### Fixed

- Dispatch runs go to `.scratch/agents-inc-runs` under the session directory when git ignores `.scratch`, even before that directory exists, so the agents-manager pane lists Codex delegates (#154).
- The renderer's default `FAN_OUT` follows the `--model` rung, so a default slots file passes the lint. The ceiling error names the ceiling and the fix instead of saying `missing` (#156).
- The dispatch credential screen no longer refuses a slot that names the user's `.claude/AGENTS.md` instruction file. Every credential location stays refused, and a `..` after the file name is still refused (#146).
- `AT_ROUTE_CODEX_READ=1` lets `@@` Codex aliases read files in the project directory. The default stays tool-free (D74, #148).
- Codex tool commands find Homebrew `python3` first. The system `/usr/bin/python3` is Apple's `xcrun` stub, which writes a cache the sandbox denies, so every Python call failed with `Operation not permitted`. Bare `mktemp` still fails there; use `mktemp -d "$TMPDIR/x.XXXXXX"`.

### Added

- Guest agents for Gemini, Mistral and OpenRouter free models appear as native Agent types (`agents-inc:codestral`, `agents-inc:gemini-flash`, ...). Each needs a per-workspace authorization first (D76).
- Codex models (`agents-inc:luna`, `sol`, `terra`, `astra`) are native Agent types too. Click a guest agent in the agents pane to read its session and message it. A free-provider guest agent gets no host instruction files, memory section, skills list or sandbox lists.
- Luna hand-backs that skip tools, stop early, report values no tool produced, or admit missing results get one push. Rate-limit waits follow provider headers.
- Role settings: `agents-inc install` and `repair` take `--role KEY=VALUE` to override the role defaults (D78, D80).
- The agents pane names each guest agent's provider.
- `agents-inc narrate {on,off,status,run}` (prototype): speaks a short digest of each new Claude Code assistant message with macOS `say`. The luna rung summarizes through `agents-inc run`; `--summarizer local` makes no model call. Classification markers skip a message, a failed or quota-paused luna call falls back to a local digest prefixed "local", and the `narrate-on` flag file gates speech. Design: `docs/proposals/narrate.md`.

## [0.6.2] — 2026-11-07

### Changed

- The dispatch hook reads command structure with a hand-written tokenizer instead of `shlex`. Quoted operators, heredoc prose, comments, wrapper words and quoted assignments no longer cause false denials. Hiding shapes still fail closed (D72, #150, #151).
- Workers get `AGENTS_INC_WORKER` and cache env under `TMPDIR`. Dispatch preflights `GATES` and `BASH_ALLOW` executables and refuses an unusable capability with exit 3 (D72, #150).
- Report-side handoff-lint is advisory (D72, #150).
- The pane is the default dispatch route. Bash is the fallback (#151).

### Fixed

- `mcp__agents-inc__run` takes an optional `cwd` inside the session root (#147, #151).
- The agents-manager pane no longer lists dry-run dispatches, so its tree and counts show only real runs.

## [0.6.1] — 2026-11-07

Replaces 0.6.0, which was withdrawn from PyPI, Zenodo and GitHub.

### Added

- agents-manager pane: one row per start, a stable message target, cancel on running runs, "ask to stop" on agents, effort control only where it applies, and every running run listed past the newest 8 finished.
- Free-model starts from the pane (gemini, mistral, openrouter) write a run-style folder, so they list and open like dispatch runs. They have no gates and no ledger row (#141).

### Changed

- Lint output names each missing element, for example `[2 success-gate, 3 failure-gate]` (#135).
- `GATES` given as a plain string is refused with `GATES must be a JSON list, got string` (#135).
- sol routes to `gpt-6.1-sol`.

### Fixed

- luna finds its Codex catalog entry when Codex caches an older model of the same family.
- luna no longer reads the commit-attribution reminder as its own identity.

## [0.6.0] — 2026-11-06

Version 0.6.0 because PyPI, Zenodo and GitHub all hold 0.5.0 and the merged work since then adds features in 0.x.

### Added

- `dispatch_record.v1`: `render_dispatch.py` validates every `--slots` file with a stdlib schema (`dispatch_schema.py`, pinned per run), accepts structured `FILES_IN_SCOPE`, `ALLOWLIST` and `FAN_OUT`, always emits a `STOP ON BLOCK:` line, and `run.json` and the `dispatched` ledger row carry `slots_sha256` (#131, D70)
- The DelegateAgent MCP server offers all four Codex seats (`luna`, `terra`, `sol`, `astra`) by default, takes `effort` and `conversation_id` (resume), and ships with the agents-inc mod, so `agents-inc install` needs no extra setup. Reinstall refreshes an installed mod, and `agents-inc doctor` warns about an old user-scope `delegate-agent` entry (spec 031, #127)
- The unittest suite runs in CI on Ubuntu, macOS and Windows for every push and pull request to `development` and `main`. The Windows job is advisory until the Unix-only paths are ported (#137, #138)
- `agents-inc uninstall --dry-run` lists what an uninstall would remove and which paths it keeps (spec 030, #121)

### Changed

- The FAN_OUT lint accepts trailing prose after `depth N` and prints the expected form on failure. The consensus-debate skill lists the DelegateAgent route before the shell line, checks for empty output, and its brief template carries GOAL, CONSTRAINTS, DONE, OUT OF SCOPE and STOP ON BLOCK (spec 031)
- The chain lint catches `you report to` and `who reports to` on the chain line, and the consensus-debate moderator leaves chain slots blank (spec 030, #45)
- `docs/governance/DELEGATION-MODEL.md` records the verified Claude Code harness facts, and the speckit pipeline hands analyze results over through a file (spec 030, #123, #86)

### Fixed

- A dispatch from inside the Claude Code Bash sandbox no longer refuses. `agents-inc dispatch` probes `api.anthropic.com` through the sandbox proxy; when the probe succeeds, Claude rungs run inside the sandbox with sandboxing disabled in the child so it does not nest, and Codex rungs refuse as `caller-sandboxed-codex`. When the probe fails, exit 69 names both fixes. A PreToolUse hook denies compound `agents-inc dispatch` calls (`cd`, `&&`, pipes, heredocs) that defeat the `excludedCommands` rule, and `agents-inc doctor` warns when `sandbox.network.allowedDomains` lacks `api.anthropic.com` (#135, #136, D71)
- An empty or failed Codex result from DelegateAgent is an error that quotes the last stderr line, with a `codex login` hint on auth failures (spec 031)
- `agents-inc dispatch` writes a `returned` ledger row at the end of every run, so the outcome reaches the ledger and not only `run.json` (#131)
- `agents-inc uninstall` no longer reports a conflict for a restored predecessor link, and it removes every hash-named release directory (spec 030, #121)
- The wheel-building tests build in a temporary directory when the checkout is read-only (#129, #130)
- The Zenodo deposit script runs without `PYTHONPATH`

## [0.5.0] — 2026-10-26

### Added

- `agents-inc:luna`, a native Claude Code subagent type in the agents-inc mod: each step is answered by luna through Codex with no Codex-side tools, so the Claude Code permission rules are the only gate. A failed step ends loudly as `luna failed: ...` or `luna quota-paused: ...` and never falls back to the placeholder model. `agents-inc luna status|on|off` switches it, `agents-inc doctor` prints a `luna type:` line, and the mod writes a host-ledger row (`source` `native-luna`) and a working-tree snapshot check per agent. The pre-028 luna routes are unchanged (spec 028, D69)
- luna steps recover from four failure kinds seen in the Docker stress runs: a refusal that survives the push gets one fresh thread, an early stop after a tool result gets one push to go on, a partial Read result says it is partial, and host tool requests luna sent as `request_user_input` calls are replayed from the Codex rollout (spec 028)

### Fixed

- Native luna host-tool runs drop four Codex context notes and clarify that the host decides tool permissions. The macOS follow-up scored 14 of 15; enabling empty answers to `request_user_input` fell to 11 of 15, so that setting was rejected (spec 028, D69).
- The test suite runs inside the Claude Code sandbox: tests that bind a local port skip with a stated reason when the bind is refused, and the Ollama adapter tests use temporary paths and a fresh doctor cache instead of fixed `/tmp` files and live CLI probes (#110)
- A broker Claude Worker can run `git init`, `git add` and `git commit` in its TMPDIR: the profile grants metadata-only reads on the folders above each hole in the broker deny, and read-only holes (including the Worker's own `snapshot.json` and `pre_dispatch_snapshot.py`) get an explicit write deny (#103)
- `dispatch --serve` takes an exclusive lock on `<run-dir>/broker.lock`; a second broker on the same run directory exits 2 naming the holder's pid and leaves `run.json` and the inbox alone (#109)
- Control and bidi characters in a slot value or resume message are refused as `refused-control-char` by `dispatch` and the renderer, which names the slot and code point (#109)
- `agents-inc run --run-dir` works for read-only runs: it needs tools, not `--write` (#88)
- The prompt contract treats an unreadable caveman skill file as `caveman unreadable -> checked by hand`, not as a block (#88)
- Dispatch slot gaps from #100: a `GATES` entry may be a plain command string (shlex-split, no shell) as well as an `{argv, cwd, timeout_s, expect_rc}` object, and a blank `PRE_EXISTING_CHANGES` is filled by the renderer with the snapshot placeholder text and one `--allow` per path in `FILES_IN_SCOPE`. QUICKREF and `slots.md` show the GATES object shape.
- Sandboxed sessions no longer learn about the #94 refusal at dispatch time: doctor warns `WB_SANDBOX_EXCLUDE_MISSING` when the Claude settings file lacks `"agents-inc *"` under `sandbox.excludedCommands`, and the session-start hook names that exact operator ask. `agents-inc install` and `repair` now add that entry on the Claude host (other entries untouched) and `unwire` removes only it. The hook also explains `INSTALL_STALE`.
- The report lint accepts the contract's no-gate form `exit code N/A`, and the `[verified]` exit check no longer fires on `exit` used as a plain word (#91).
- The snapshot verify gate is one plain command: capture records the repository, `verify` takes `--repo` or reads it from the snapshot, and the renderer refuses a verify gate written with `cd` or `&&` (#92).
- `--resume <run id>` searches every parent directory a dispatch could have used and lists them when it finds no run; the status line names the absolute run directory to resume (#93).
- `agents-inc install` after `pip install --user` or pipx no longer fails with `WB_CONFIG_CONFLICT`: the console script pip writes to `~/.local/bin/agents-inc` is recognised as this package's own launcher, kept in place, and left alone by `uninstall`. Found by the new clean-install container check.
- `agents-inc uninstall` removes the `current` link and the release tree it owns, so `doctor` afterwards says `WB_NOT_INSTALLED` alone and a reinstall starts with no predecessor. Before, the leftover link made doctor add `WB_RELEASE_UNTRUSTED` and gave the next install a predecessor equal to itself, which `rollback` then "restored" with exit 0. `rollback` now refuses with `nothing to roll back` when the predecessor is the current release, and `doctor` with no receipt at all reports only `WB_NOT_INSTALLED`. Found by the Docker stress run (2026-10-23).
- `agents-inc dispatch` exits 2 with one line instead of a traceback or a bare `[Errno N]` when the slots file holds a JSON list or scalar, when `--cwd` is not a directory, or when `--run-dir` cannot be created.
- A dispatch from an agents_Inc checkout renders, lints and verifies with the checkout's workerbee scripts, copied at launch into the run's private trust folder with a sha256 record; a changed copy makes the run red `snapshot-tampered`, broker Workers and resumes use the same copy, and the status line says which copy judged (`lint=checkout` or `lint=installed`) (#104)
- The request text screen matches credential locations, not bare words: `credentials`, `token`, `api_key` and a prose `.env` pass, and so does the rendered SCOPE boilerplate, while home credential paths, key files, a `.env` after a path separator and a backticked `cat .env` are still refused (#85, #87)
- The direct path (`agents-inc dispatch --slots` and `--resume --message`) applies the broker's request text screen and exits 3 naming the slot and the matched text (#105)
- `agents-inc dispatch` exits 2 when `--run-dir` sits inside `--cwd` and git does not ignore it, since later snapshot verifies would see the run's own files (#106)
- A gate that writes into the repository makes the run red `gate-wrote`: the scope gate verifies again after the gates run and appends the result to `verify.txt` (#107)
- The renderer parses the snapshot verify gate with `shlex` and checks each argument position (interpreter, verifier script, `verify`, snapshot path, then `--allow` or `--repo` pairs), so an invented verifier or a shell operator exits 2 (#108)

### Added
- Live delegate view (spec 027). A dispatch run writes `events.jsonl` in its run directory while the delegate works. `agents-inc events follow <run dir>` prints readable rows from it (`[MM:SS] <model> <kind>: <summary>`, secrets redacted), and `agents-inc events redact` redacts stdin. The new Claude Code mod `mods/agents-inc` adds a `relay` subagent and a `run` tool that show those rows in the subagent transcript while the dispatch runs. `install` and `repair` register the mod through the `claude plugin` CLI (`--no-mod` skips it, a failure only warns); `uninstall` removes it; `doctor` warns `MOD_NOT_INSTALLED` and still reports `READY`.
- Cancelling a run: SIGTERM, SIGHUP and SIGINT end a dispatch `cancelled` (exit 130), kill the delegate's process group and write `run.end`. `agents-inc dispatch --cancel <run dir>` stops a run from outside, only while the run has no final outcome and the recorded group leader is still the process dispatch started.
- A local dev image (`docker/Dockerfile.dev`, `docker/dev_entry.sh`): Linux with the real Claude Code and Codex CLIs, agents-inc installed from the mounted checkout, credentials mounted read-only under `/run/secrets` and copied into the throwaway home. Never built in CI.

- A clean-install check in Docker (`docker/Dockerfile.ci`, `docker/ci_check.sh`, workflow `docker-install`): builds the wheel, installs it as an unprivileged user with an empty HOME and no Claude or Codex CLI on Python 3.11 and 3.14, then runs `install`, `doctor`, a dry-run dispatch, a snapshot verify from outside the repository, and `uninstall`. It covers install drift and the Linux half; the macOS sandbox paths stay on the Mac. `docker/stress_check.sh` runs the same image against a mounted checkout with a fake `claude` on PATH and no network: malformed slots, gate refusals and outcomes, resume, the broker inbox, concurrent dispatches, uninstall and rollback.
- The release workflow deposits each release on Zenodo itself (`tools/zenodo_deposit.py`): a new version of the newest record under concept DOI 10.5281/zenodo.22670100, with the built wheel and sdist and metadata from `.zenodo.json` at the tag. It needs the repository secret `ZENODO_TOKEN`. It is a no-op when the version is already archived and refuses when the version sits under another concept. 0.4.2 needed a hand deposit, and the hand deposit picked up a stale local `dist/`.

### Removed

- Python 3.10 support: the package now requires Python 3.11 or later. The 0.4 releases stay installable on 3.10 (#90).

## [0.4.2] — 2026-10-23

Version 0.4.2 because PyPI has 0.4.1 and the merged work since then is two features and several fixes. Constitution VIII-A makes a 0.x feature a minor bump; the operator chose a patch release anyway (2026-10-22).

### Added

- `agents-inc dispatch` keeps each Claude delegate's usage from `claude -p --output-format json` (per-model tokens, list-price cost, turns) in `usage.json` in the run directory and in `<state>/dispatch-runs/<run-id>/`. `agents-inc ledger append` fills the token columns from it.
- Token bench: `tools/delegation_bench.py` and the size-S build-test-verify fixture (`fixtures/build-test-verify/S/`). Arms A0, A1, B, C and Acheap, one isolated home per arm, hidden acceptance judge. Plan: `docs/proposals/delegation-savings-test.md`.

### Changed

- The agent nudge and session-start text say that the named model is the rung and the route is always `agents-inc dispatch`. `WB_CLI_NOT_FOUND` is explained as "Codex not installed".
- D66 amends D65: the sandboxed-caller fix text names only `"agents-inc *"` in `sandbox.excludedCommands`, run as one plain command. It no longer offers `dangerouslyDisableSandbox`, which auto mode refuses.

### Fixed

- The haiku alias points at `claude-haiku-5-5`.
- `gask.sh`, `mask.sh`, `oask.sh` and `codexagent.sh` write temp files under `TMPDIR` when it is set. macOS `mktemp` with no template ignored it, and the sandbox denied the default path.
- The token bench passes `CLAUDE_CODE_OAUTH_TOKEN` and `ANTHROPIC_API_KEY` through its env scrub, checks `claude auth status` once per arm, writes install failures to `homes/<arm>/install.log`, and resolves `--out` to an absolute path.
- `.zenodo.json` sets `license: polyform-small-business-1.0.0`. With no license id, Zenodo showed 0.4.1 as `cc-by-4.0`, which contradicts LICENSE; the no-AI-training term stays in `notes`.

## [0.4.1] — 2026-10-21

0.4.0 was published and withdrawn on the same day; 0.4.1 replaces it. The only change from 0.4.0 is the software title ("Cross-Vendor Governance for an Agentic-AI Workforce") and the matching PyPI summary.

### Added

- Every Claude delegate prompt carries a GRANTS section: the tools, `BASH_ALLOW` prefixes and denied tools of the run. A harness "requires approval" block is a missing grant, not a policy refusal; delegates run one plain command per Bash call. `BASH_ALLOW` prefixes should bind the issue number and `-R repo` (D58 addendum, #54).
- Codex delegates spawn Workers on the same terms as Claude delegates (D57, #68). `agents-inc dispatch` runs astra, sol or terra as a broker Lead when FAN_OUT total is above 0 and ALLOWLIST names models; the roster follows the D46.3 rung rule. A Codex Lead may now write to cwd; its broker run directory sits outside cwd.
- Agent gate (D61): the agent-nudge hook can block Claude `Agent`/`Task` calls that bypass agents-inc. Default `advisory` blocks nothing; `agents-inc repair --agent-gate enforce` allows only foreground Explore, Plan, claude-code-guide and statusline-setup. `AGENTS_INC_AGENT_GATE` overrides per session. Install lists the hooks it adds, `agents-inc doctor` prints the gate mode, and `agents-inc unwire` removes agents-inc hooks only.
- Claude delegates (fable, opus, sonnet) spawn Workers through the credential-blind broker when FAN_OUT allows it and ALLOWLIST names lower-rung models. The broker checks the parent run's token, roster, fan-out, permission mode and tool grants. Workers cannot lead (D60).
- Dispatch fails loud (spec 022, D64). New red reasons: `blocked`, `timeout`, `rc-nonzero`, `launch-failed`, `snapshot-tampered`, `snapshot-error`. The status line gains `detail=`, `report=none`, `snapshot=none` and `snapshot=TAMPERED`.
- `agents-inc dispatch` exits 69 when blocked and 75 on quota pause. The broker still reports both as red.
- Scope gate verifies against a trusted snapshot copy outside the delegate's cwd (`<state>/dispatch-runs/<run-id>/`, mode 0700).
- Every dispatched turn (Claude and Codex) runs under a deadline: `AGENTS_INC_TURN_TIMEOUT_S`, default 3600, `0` for none.
- Doctor reports `WB_CLAUDE_NOT_FOUND` and warns `WB_SANDBOX_NESTED`; the session-start hook shows warnings.
- `FILES_IN_SCOPE` glob patterns are refused (`refused-scope`).
- Snapshot trust fails closed: a failed trusted copy, a relabelled or mismatched run.json, or a missing private record turns the run red. Cancelled runs kill and reap the delegate's process group.
- The gate and BASH_ALLOW credential screen refuses `.env` files of any name, key files with suffixes, secret basenames, secret env-var names and token flags. `test_token_refresh.py` still passes.
- A Codex 429 or "model is at capacity" exits 75. A stray 429 on a clean turn no longer counts as a quota pause.
- A dispatch started inside the Claude Code Bash sandbox or a Codex sandbox stops before any child starts: red `blocked`, `detail=caller-sandboxed:...` with the fix, exit 69 (D65, #94). `AGENTS_INC_ALLOW_SANDBOXED=1` turns the check off.
- A credential-seeking refusal names the slot and the matched text in `reason_detail`, in dispatch and in the broker result (#95).
- The GRANTS section says that Edit and Write under `--cwd` come from `PERMISSION_MODE acceptEdits`.

### Changed

- Sub-delegation no longer allows Agent-tool Claude models; Leads sub-delegate only via `agents-inc dispatch` (D59). Future examination: Agent-tool scouts can be watched live in Claude Code like native agents, which dispatch runs cannot yet. Revisit once dispatch offers the same live view.
- `agents-inc doctor` prints a note that Codex delegates have no network unless a dispatch opts in (#66).
- `slots.md`: a Codex delegate writes only inside `--cwd`; dispatch with `--cwd <repo>` to edit another repository (#66).
- Release workflow checks that Zenodo archived the release under concept DOI 10.5281/zenodo.22670100.

### Fixed

- `pre_dispatch_snapshot.py verify --allow a b c` accepts several paths after one flag; it exited 2 before. The repeated `--allow` form is unchanged.
- Report lint accepts `WORKERS SPAWNED: <n> this turn (...)` on a resume turn, and flags `verified-exit-without-code` when a `[verified]` line about an exit or gate result carries no exit code.
- A delegate that stops on a usage limit now ends `outcome=red reason=quota-paused` instead of a misleading report reason; a quota pause counts as one failed attempt.
- `agents-inc dispatch --resume` accepts a run-directory path as well as a run id; a path used to fail with `no run.json`.
- `check_dispatch_prompt.py` reads a `FAN_OUT:` line wrapped in a list bullet, backticks or bold marks, or ending in punctuation (#66).
- A broker Claude Worker no longer nests its own Bash sandbox inside the broker's `sandbox-exec` profile, which failed with rc 71. Its profile allows Claude Code's `/tmp/claude-<hex>-cwd` file, so Bash works with the Worker's sandbox off (D65, #94).
- The credential slot screen no longer refuses "200k tokens", "tokenizer" or `~/.claude/skills/` paths. `token` as a word and `~/.claude/skills/../` still match (#95).

## [0.3.1] — 2026-10-10

Codex delegates can opt into network access and now run heredocs and their own snapshot check inside the sandbox. Versioned as a patch by operator ruling, although it adds an opt-in flag (Constitution VIII-A would make it 0.4.0).

### Added

- Update notice: the session-start hook and `agents-inc doctor` say when PyPI has a newer agents-inc, with the update command. At most one request to pypi.org a day, 2 s timeout, silent on failure; opt out with `AGENTS_INC_NO_UPDATE_CHECK=1`.
- `agents-inc report bug|feature`: drafts a GitHub issue for agents_Inc with version, doctor codes, OS and Codex version; home paths redacted, likely secrets refused. Prints only; `--submit` files it through the caller's `gh` login.
- Codex network opt-in (#66, D56): slot `CODEX_NETWORK: yes` or `agents-inc run --network` lets a Codex delegate's tool commands reach the network. Default stays off.

### Changed

- `docs/governance/DELEGATION-MODEL.md` 2.0.0 uses the D46 roles (CEO, CoS, Lead, Worker) in place of Exec and Super; reviewed by sol.

### Fixed

- Codex tool commands get a private writable temp dir (`TMPDIR`, `TMPPREFIX`), so heredocs work; a dispatched Codex delegate gets a copy of `pre_dispatch_snapshot.py` in its run directory (named in the prompt as `SNAPSHOT VERIFIER`) and can run its own FAILURE GATE check (#66). Tool commands use an empty global git config, and the snapshot records ignored paths at capture, so a sandboxed verify matches the supervisor's.
- DelegateAgent MCP server used `gpt-5.6-luna` after the pin moved; it now reads the luna slug from `routing.json`.
- Skill tests and the codex-bridge demo no longer ship in the sdist and wheel.
- `pre_dispatch_snapshot.py verify --allow <file>` no longer reports `CHANGED <dir>/` when the allowed file sits in a new directory (#66).

## [0.3.0] — 2026-10-10

Codex delegates now work like Claude subagents, installs need only pip, and every dispatch carries a reporting chain and a ledger row.

### Added

- Model sync: new Claude and Codex models are detected and promoted, with `approve` or `auto` mode and pins (#57).
- Reporting chain (#45): every dispatch prompt carries a `REPORTING CHAIN` line derived from the ladder. Precedence is explicit slot, then the `agents-inc models chain` setting, then the ladder default. A lint rule rejects an inverted chain.
- Dispatch ledger rows (#49): each launched dispatch writes one `dispatched` ledger node; `ledger append --run-id`.
- Pip-only install (#55, D55): skills and the schema ship as package data, so `agents-inc install` and `repair` work without `--source`.
- Codex delegates match Claude subagents by default: tools on and write access to `--cwd` whenever `PERMISSION_MODE` allows edits. `CODEX_WRITE: no` opts out.
- New wide logo, generated by sol through `agents-inc dispatch`.

### Fixed

- Codex delegates can read their skills and built-in image output, start from a repo subfolder, read their dispatch snapshot, and run perl tools such as `shasum`. All five were blocked by the D49/D51 sandbox.
- The report lint and the dispatch parser accept an evidence tag before the `WORKERS SPAWNED` line (#56).
- Install no longer records a temporary or shim `codex` path (#50); `doctor` warns `WB_CLI_TEMP_PATH`.
- `agents-inc run` with a Claude alias exits 2 and prints the matching `dispatch` command (#46).
- `free_health`: an ok report clears `last_error` (#42).
- `demo/` and `docs/proposals/` are left out of release artifacts.

Please cite: Mattioli, D. O. (2026). *agents_Inc: A Model Ladder for Delegating and Verifying Work Across AI Agents* (Version 0.3.0) [Computer software]. Zenodo. https://doi.org/10.5281/zenodo.22670100 (author ORCID: https://orcid.org/0000-0002-7327-6337)

## [0.2.0] — 2026-10-07

### Added

- D47 — `agents-inc dispatch` wraps the dispatch loop.
- D48 — Fan-out cap for delegation.
- D49 — Codex tool access by rung.
- D50 — Codex becomes optional; both-optional deferred to v1.0.
- D51 — Credential-blind dispatch broker.
- D52 — Model pins, drift warnings, operator-decided bumps.
- D53 — QUICKREF loads by hook on first dispatch.
- D54 — delegate turns (`--resume` for Claude and Codex, broker `resume` tool) and a live `ask_lead` channel from a running Worker to its Lead.
- D49.1 — luna accepts `--tools` and `--write` like the other Codex aliases.
- Spec 018 wave 1 — MCP protocol hygiene for the broker and Worker servers: version negotiation (2025-06-18, 2024-11-05), `outputSchema` and `structuredContent` on broker tools, an explicit MCP timeout for Claude Workers, broker request ids that survive a restart, and redaction of encoded secret values.
- LICENSE: PolyForm Small Business License 1.0.0 plus a licensor-added term that forbids AI/ML training use.
- First PyPI package, `agents-inc` (import name `agents_inc`), built and published by a tag-triggered release workflow.
- Citation metadata for 0.2.0 in `CITATION.cff` and `.zenodo.json`.

## [0.1.0] — 2026-10-01

First tagged release. The project is experimental: the governed path
(`WORKERBEES_GOVERNANCE`) is off by default.

### Added

- Governed routing across Claude, Codex, Gemini, Mistral, OpenRouter, and an
  opt-in local ollama pilot, with deterministic verification, cross-vendor
  review, and an append-only ledger.
- `agents-inc` installer and launcher: install, repair, doctor, rollback, and
  uninstall, with receipt-owned and reversible changes to host configuration.
- Host wiring: a managed instruction block and session hooks in each detected
  host (Claude Code, Codex, Gemini).
- `@alias` side questions from inside a session (`at_route` hook), including
  `@openrouter`. The installer now owns the hook and the alias links (#41, #38).
- Host ledger: delegated calls made from the host session (Agent, Task, and
  DelegateAgent) leave a dispatch row, and `agents-inc ledger append` and
  `agents-inc ledger pending` record verified returns (#36).
- Ledger fields for effort, tokens, cache use, and files created, plus a
  time-window join against usage data (#36).
- Workerbee skill: rung names, a generated tier table with a drift check, a
  rule to keep a delegate until its context ceiling (#28), and a fixed dispatch
  header with fill-in slots and a renderer (#36, #4).
- Persona guard: an Agent or Task description that starts with a Codex persona
  name (astra, sol, terra, luna) is denied, and duplicate spawns of the same
  task from another session raise a warning (#17, #13).
- Transcript recovery helper for interrupted delegates (#13).

### Fixed

- Provider health reports how fresh each result is, and the OpenRouter key is
  found under either name, preferring `OPENROUTER_API_KEY` (#22).
- The launcher runs from any directory and reports a missing install (#35).
