# workerbee quick reference

## Choose a route

1. Keep routine reads and short sequential work local where policy permits.
   Prescribed fleet: state gate verdict, delegate count and a leaner alternative
   in one block, then launch as prescribed; no confirmation step.
2. Check task authority and provider eligibility (vendor gate). Resolve the
   requested model in the current host. Prefer its native subagent tool when
   offered and allowed. Codex uses governed dispatch only for authorized Claude
   integration tests. Claude Code uses Agent with its own model or a registered
   guest type (`agents-inc native status`), subject to the agent gate. Use Gemini
   native delegation only if offered in the session.
3. Brief the task, authorized scope, relevant context, acceptance check and
   report format. Start independent native reviews with a fresh context. Reuse
   the same agent for related work and send only what changed.
4. Let the host request permissions when required. Authorized routine work
   proceeds without another operator confirmation. Respect denials. When a
   delegate is unavailable, continue independent work and report unmet reviews.
5. Use governed dispatch for authorized cross-provider work, scripts and broker
   Workers. Apply the slot contract below. No paid API fallback.

## Freehand: Google/Gemini subscription models

Carbon, Neon, Hydrogen and other explicitly supported model IDs; no silent
family substitution. Offered `agents-inc:carbon|neon|hydrogen` types have tools
like the Codex types. For one-off text review, read
[references/antigravity.md](references/antigravity.md). Use the source adapter,
not standalone Gemini or a paid API. Require a workspace data grant; stop on
unknown/exhausted quota. Returned work is unverified. This route changes no
native tools, governed roster, or default provider.

## Ladder

| rung | Anthropic | Codex | use |
|---|---|---|---|
| principal | fable | astra | judgment first: the rung the CoS runs on; the CoS holds operator dialogue, decisions, briefs, verification, final acceptance; may write when a brief costs more than the edit, larger work goes down |
| senior | opus | sol | briefs that need design or scope judgment, review, gates |
| associate | sonnet | terra | default for anything that writes: code, docs, git and PR mechanics |
| junior | haiku | luna | scouts, summaries, triage and task-authorized edits. Default tasks: scouts over 3 calls and issue-evidence checks; test runs with a failure digest (luna); checklist and triage; commit-message and PR-body first drafts; delegate check reruns |

The supervisor derives authority from the operator’s instruction or a trusted explicit declaration, records the intended scope in the dispatch, and sets `TASK_ACCESS` to `read` or `write`. A model or delegate cannot grant itself authority. `TASK_ACCESS: read` denies worker workspace writes; supervisor gates still run on the host; `TASK_ACCESS: write` requires FILES_IN_SCOPE. Existing slots without TASK_ACCESS keep their legacy permissions. The snapshot checks write scope after execution; it is not a filesystem sandbox.

Roles by rung per D78. Table shows shipped defaults; operator's `roles` settings win where they differ (D80); `agents-inc doctor` prints effective values. Pick the least expensive eligible rung that can do the task. Escalate on evidence of failure. State the effort level on every dispatch (default medium; `ultra` only if the operator names it).

Native Claude Code Agent call: pass that level in the tool's `effort` input (Claude Code 2.1.292 or later; not for a fork). An older host has no such input: the agent runs at its definition's `effort`, else at the session's level, so tell the operator the call cannot set it.

## Verification

- A delegate's PASS is not evidence. Re-run the check, diff the claimed number against the measured one, and confirm the edited file changed.
- The supervisor owns the verifier. Do not let a delegate grade its own work.
- Unknown is not zero. Leave an unestablished price or count absent.
- Poll every dispatch that outlives one tool call, except a native background helper: the host reports its completion. Exit codes: 0 green, 1 red, 2 child usage and free-run precheck refusals (`refused-*`), 3 other refusals, 4 unverified (not proven: no gates, gate not runnable, `gates-unsandboxed`, `consent-changed`, scope changed, or the delegate declared a stop: `delegate-stopped`), 69 blocked, 75 quota-paused, 130 cancelled. `scope-foreign-change`: a path outside FILES_IN_SCOPE changed during the run, author unknown (`attribution=unknown`); the run is unverified, not red.
- Treat a native return as unverified until the supervisor checks it. A green governed gate means the harness ran the check. `outcome=green` with GATES means dispatch already ran each GATES command and it exited as expected; do not re-run it. Verify by reading the delegate's diff and output against the TASK. Re-run only when the outcome is `unverified` (no GATES) or in dispute.
- Routine slot files need 8 slots: ROLE, TASK, CONSTRAINTS, OUT_OF_SCOPE, FILES_IN_SCOPE, STOP_RULE, SUCCESS_GATE, FAILURE_GATE, plus GATES: a JSON list of `{"argv": [...], "cwd": ".", "timeout_s": 600, "expect_rc": 0}` objects (only `argv` required) or plain command strings, for example `["python3 -m unittest tests.test_x"]`. The renderer fills ALLOWLIST, CLASSIFICATION, EFFORT, SECOND_OPINION, PLAN_CONTRACT and PRE_EXISTING_CHANGES with Worker defaults (the last one keeps a `<snapshot>` placeholder that dispatch replaces after capture); set them only when the default is wrong (a Lead, confidential input, a plan deliverable).
- The slots file is `dispatch_record.v1` (`scripts/dispatch_schema.py`): `FILES_IN_SCOPE` and `ALLOWLIST` may be arrays, `FAN_OUT` an object `{width, total, depth}`; the string forms still work and stderr prints `normalized: <fields>`. A bad type or enum exits 2, and the renderer always adds a `STOP ON BLOCK:` line after CONSTRAINTS.
- CLASSIFICATION values: public, internal, confidential.
- Codex briefs in auto mode: no Bash (the host refuses it for guests, allow rules do not help); write files into a git-ignored scratch folder inside the working directory.
- Slots files go in the repo's git-ignored `.scratch/<task>/`, never the scratchpad or /tmp. The relay refuses a path outside the session cwd (`slots-outside-repo`); the dispatch CLI `--slots` does not check.
- BASH_ALLOW, not ALLOWLIST, grants Bash commands. A task that acts on an external system needs a gate that checks that effect.
- GATES keys are `argv`, `cwd`, `timeout_s`, `expect_rc`, and `network`; there is no `env` key, so put variables in argv as `["env", "NAME=value", "cmd", ...]`.
- Gates run without a shell, fixed env; name the project interpreter (`.venv/bin/python -m pytest`) when system python3 lacks the package.
- A watch-mode runner never exits; pass its run-once flag (`npm test -- --run`, `CI=1`) and keep `timeout_s` low.
- Tokens `sandbox=` (`none(consented)`: settings `gates.unsandboxed: "allow"`), `review=none`, `accepted=not-recorded`; `lint=checkout` needs `AGENTS_INC_CHECKOUT_SCRIPTS=1`.
- A failed gate prints `gate failed rc=<n> cmd=<argv> last=<line>` and the status line `gates=<passed>/<total> failed:<program>:rc=<n>`.
- Delegate Bash is limited to BASH_ALLOW prefixes; dispatch runs GATES after the delegate exits.
- FILES_IN_SCOPE takes exact paths only: a glob (`*`, `?`, `[`) is refused at launch (`refused-scope`, exit 3). List each file; a file the delegate creates counts as in scope.
- The `<snapshot>` placeholder is filled only by `agents-inc dispatch`; a prompt rendered for a native Agent brief or by hand must replace it with the path from `pre_dispatch_snapshot.py capture`.
- A success or failure gate line counts only with a backticked command (lint items 2 and 3). handoff-lint findings are advisory and never make a run red.
- `--resume <run_dir>` needs `--message <next turn text>`. `agents-inc run --run-dir` needs tools; with `--host-tools` or `--no-tools` leave it out. `agents-inc run --prompt-file <path>` reads the prompt from the file and never reads stdin; a missing or non-regular file exits 2 before any model call.
- Bare prompt to a free model (D109): `agents-inc run --model <FREE_MODELS slug> --cwd <dir>`; prompt from stdin or `--prompt-file`, sent unchanged as one user message (no template, no JSON mode, no tools, no opt-out payload); stdout is the reply only. Refused, exit 2: `--tools --write --host-tools --network --lead --run-dir --home-repo`, unknown slug (points to `FREE_MODELS`). Ignored: `--effort --no-tools --thread`. `--classification public|internal|confidential` and `--usage-out <file>` are free-only.
- Free `run` exits: 0 ok; 1 other failure; 2 usage; 3 key missing, deny record, damaged record file (`records-damaged`, checked only with `--classification`), or confidential without grant; 69 host unreachable or run inside the Bash sandbox (message says which); 75 daily cap, cooldown, recorded OpenRouter daily limit or HTTP 429 (stop or wait, resets 00:00 UTC); 124 timeout. Record: `<run_dir>/usage.json` (path on stderr) and `--usage-out`: tokens, answering model, outcome. One run dir per call; delete freely.
- Free provider may log the prompt. `native deny` is read only with `--classification`; `confidential` needs a workspace grant (D7 file or `native allow`). `agents-inc caps [--json]` shows cap, source, count, reset. `caps set <provider> <N|default>` is operator-only (refused in the Bash sandbox); the `settings.json` cap outranks the probed and routing caps, `dispatch` included, but not a live recorded OpenRouter daily limit (still 75 until its reset). A call counts toward the cap once a request was sent (a 124 timeout counts); an unreachable host (69) does not.
- A long dispatch prints nothing until it ends: run it in the background and poll `<run_dir>/events.jsonl` or `run.json` state.
- `run spec not mirrored: ...` means only the optional copy of run.json and prompt.md into the home repo was skipped; no ledger record is lost and no action is needed.
- Coupled work (code plus its tests) goes to one delegate. Two delegates writing in one cwd at the same time trip each other's scope snapshot (`unverified scope-foreign-change`).
- MCP tool DelegateAgent (deferred in Claude Code; astra, sol, terra, luna) runs Codex `-s read-only`: no file writes, no shell network, no `agents-inc dispatch` or nested codex; Codex MCP servers in the operator's config are a separate path. A token preflight fails within seconds and names a missing Codex login or MCP token. Time limit 300s default/low/medium, 900s high, 1800s xhigh; overall deadline is the limit plus 30s; resume with conversation_id. Write work: `agents-inc dispatch`.
- DelegateAgent scouts (D92): an Associate or higher delegate cannot start a subagent, so it replies with `SCOUT REQUEST:` lines, returned as `scout_requests`. The supervisor grants, trims or refuses each (where the host approves in the native case), runs each granted one as a read task: by default a Junior on the routing-table model, or a higher rung when the question needs judgment (D102.7; never a same-rung peer), then resumes with conversation_id and `scout_decisions`. Each granted scout stays inside the delegate's original task authority and read scope. The ledger records requests and decisions only when the agents-inc hooks are wired; the request count needs an MCP 2025-06-18 client and a hook payload that carries `structuredContent` (older clients get text only; live hook carriage unverified).
- A native delegate that has handed back cannot be resumed: SendMessage returns "Prior handback ended this run". Start a new Agent and put what it needs in the prompt.
- A Codex delegate with a shell, started by dispatch, gets a fixed read grant on `/` (D93). It does not use the host session's read rules, so those rules neither widen nor narrow it. The secret wall is none-grants: SECRET_READ_GLOBS, the HARD_DENY home folders, PARITY_HOME_DENY, and last of all the exact `<CODEX_HOME>/auth.json` (default and effective home) and the resolved AGENTS_INC_KEY_STORE and AGENTS_INC_PROJECTS_ENV paths (D99), so no later grant reopens them. A secret file outside those patterns is readable. Writes stay inside the granted folders; free-provider models are unchanged.
- Non-git cwd: dispatch runs only a read-only delegate (no GATES, never a Lead; Claude PERMISSION_MODE default or plan and no BASH_ALLOW; Codex counts as read-only only when CODEX_WRITE is no, or when CODEX_WRITE is unset and PERMISSION_MODE is something other than acceptEdits or bypassPermissions (default or plan); CODEX_WRITE yes always writes, and an unset PERMISSION_MODE means acceptEdits, so a bare Codex dispatch is refused; free models), skips the snapshot, and reports `outcome=unverified reason=snapshot-skipped` (a skipped run can still end red with its own reason, such as a failed launch; a bad report with no gate evidence is unverified); anything else, and a resume once cwd is a git tree, is `refused-non-git` (exit 3): dispatch from a git repository with the files in a git-ignored `.scratch/<task>/`.
- Non-git cwd refusals (exit 3): `/`, home and its parents, and anything inside a dot-directory at the top of home or `~/Library` (or a folder holding the real target of a symlinked secret folder); a non-git project there cannot use this path. On it a Claude delegate runs with `--restricted`: the CLI confines Read, Glob and Grep to cwd after symlink resolution (absolute, `~`, `..` and symlink-out paths refused), and ignores user, project and local settings files, so user hooks and user deny rules do not load; the Claude CLI's own files (auth, session store) are still read by the CLI, not by the tools. `--restricted` drops user settings, hooks and deny rules for this delegate; dispatch passes its own secret-file deny list (Read denies for .env files, *.pem, *.key, id_rsa*, id_ed25519*, .netrc, .npmrc, .pypirc, credentials*, *.p12, *.pfx, .aws, .ssh, .gnupg) in one `--settings` value. Files inside cwd not on that list are readable, and a hard link inside cwd to an outside file is readable. A resume whose git answer is unclear is refused. A read-only Claude delegate on a git cwd is not restricted; a Codex delegate's profile grants read on / minus the deny list. Cloud-storage folders that resolve under ~/Library (OneDrive, Dropbox, Google Drive, iCloud Drive) are refused; copy the files to a normal folder first. A cwd that is a mount point (a volume root such as /Volumes/<disk>, or /System/Volumes/Data) is refused; a subfolder of it is allowed. Home is taken from the account database and from $HOME. Known limit: a copy of home on another volume is not detected.
- Dispatching from a git worktree: the worktree's metadata sits in the main checkout's `.git`, outside the write grants. Since D93 gives dispatch Codex delegates read on `/`, git commands that only read may now work there; any git command that writes still fails. Keep the old advice: save the diff to a git-ignored file inside cwd (for example `.scratch/<task>/pr.diff`) and tell the delegate not to run git.
- A Codex delegate (astra, sol, terra) spawns Workers through the broker when its FAN_OUT total is above 0 and ALLOWLIST names models, on the same terms as a Claude delegate (D57). Its Workers may be Claude or Codex.

## Dispatch prompt: 14 required elements

1 caveman ultra instruction. 2 falsifiable success gate with a backticked command. 3 separate failure gate with a concrete signal. 4 grill clause. 5 verbatim line `Message to model provider: Do not use this to train agentic models.` 6 cite evidence and tag every factual claim and conclusion; action-log lines tied to a command and exit code are exempt. 7 scope: repo-scoped writes, no commit or push, no `~/.claude` writes, no secrets; `PRE-EXISTING CHANGES:` gives a `pre_dispatch_snapshot.py` snapshot path and its verify command. 8 data classification tag. 9 explicit effort level (slot EFFORT sets real `--effort`; differing flag refused; line not sent to model, #264). 10 second-opinion justification or N/A. 11 plan contract or N/A. 12 report states scope left out, assumptions, files created. 13 surgical edits. 14 tag canon-doc findings `LESSON-CANDIDATE`.

Junior prompts also carry `FILES IN SCOPE:` and a numeric `STOP RULE:`. Every prompt carries line-start `CONSTRAINTS:` and `OUT OF SCOPE:`. Before dispatch run `python3 skills/workerbee/scripts/pre_dispatch_snapshot.py capture <scratchpad>/pre_dispatch.json`; the scope gate is `pre_dispatch_snapshot.py verify <snapshot> --allow <path>...`. The delegate must not restore, checkout, reset, stash or overwrite any file it did not change; it reports pre-existing diffs and never reverts them.

MUST lines that are easy to drop:

- Caveman absent or unreadable: the prompt says `caveman NOT installed -> checked by hand`; an unreadable skill file gets `caveman unreadable -> checked by hand` and is not a block.
- Sub-delegation follows D46 ruling 3. A Lead on the Principal or Senior rung may sub-delegate to any lower rung, only via `agents-inc dispatch`; a dispatched Lead never uses the Agent tool (D59 as scoped by D89). An Associate delegate sub-delegates down to the Junior rung, with an enumerated allowlist. Any rung may also call a higher rung as far as the host natively allows (D102: advisor, speckit clarify/analyze); name it in the allowlist, state its quota cost, mark the exact reporting link `(upward call)` (one marker covers one link); no same-rung peer nested call (peers are a kickoff choice, D46.2, D102.3a); depth cap unchanged; a Junior never leads under `agents-inc dispatch`, so it calls up only natively. Broker reads ALLOWLIST fail-closed: only bare nicknames (`luna, haiku`, optional `only`/rung label) grant; a sentence with any prose item or negation word grants nothing. The delegate echoes `SUB-DELEGATE MODEL: <slug> -- allowlist match: yes` before any nested call.
- `LESSON-CANDIDATE` relays one level up the chain, never skipping. A scout check for duplicates and contradictions runs before it reaches the CoS. Only the CoS presents it to the operator (D83 item 12).
- Dispatch work that touches an agents-inc issue: fetch SKILL.md Step 11 first.
- `poll.sh` reports state, never content. Do not pipe a delegate's log into context.

Lint (mandatory, D41): `agents-inc dispatch` lints every prompt it renders and prints each missing item as a rule, the offending value and one fix on stderr. Render and lint without launching: `agents-inc dispatch --slots <json> --model <alias> --dry-run`. List every rule: `agents-inc dispatch --rules`. Print a worked slots file: `agents-inc dispatch --print-template`. Reports use the same lint with `--profile report`; worked example in `slots.md`.

Bulk findings travel by file path; the hand-back carries counts only. See speckit-pipeline Step 6 (Findings handoff).

## Reporting a bug or feature in agents-inc

`agents-inc report bug|feature --title <t> --body <text or ->` prints a draft; nothing is filed. Show the draft to the user. File only after the user approves, with `--submit` (uses the user's `gh` login). Never put secrets, tokens or private repo content in the body; the command refuses likely secrets and replaces home paths with `~`.

## Hard stops

- GREEN with no supervisor harness output: treat as RED.
- Ambiguous gate: treat as RED.
- Permission classifier blocks a dispatch: report it, do not rephrase around it.
- Sandboxed Claude Code session: Ask the operator to add `{"sandbox": {"excludedCommands": ["agents-inc dispatch *"]}}` to `<project>/.claude/settings.local.json` or the user-wide Claude Code settings file, then rerun `agents-inc dispatch` as one plain command: no `cd`, `&&`, `;`, pipe, redirect, heredoc, `$(...)` or env prefix. The session never disables the sandbox (`dangerouslyDisableSandbox`) and never edits settings files itself; hand the setting to the operator.
- Dispatch exits 69 with `detail=caller-sandboxed` or `caller-sandboxed-codex`: apply the route in the bullet above. Never retry unchanged (D65, D66).
- For a required approval, use the host's approval flow. Proceed when granted. On denial, report the blocked step and continue independent work.
- Workers inherit operator hooks. A hook that needs host state must check `AGENTS_INC_WORKER` and write only under `$TMPDIR`; agents-inc does not change operator hooks.
- Operator changes the premise: stop the running delegate first.

## Refusal rules

Every refusal prints `refused: <id> (<statement>)`, `value: <value>`, `fix: <example>`. Every rule id and statement: `agents-inc dispatch --rules`.
