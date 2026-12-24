---
name: workerbee
version: 1.5.1
benchmark: unverified_delegate_claims_accepted_per_session
description: Use before delegating any task, spawning a subagent, or asking another model for a second opinion, and whenever astra, sol, terra, luna, Codex, Google, Gemini, Carbon, Neon, Hydrogen, Antigravity, Mistral, or OpenRouter is named. Choose the authorized host-native or governed route, scope the brief, and verify delegate results.
---

# workerbee

Use [QUICKREF.md](QUICKREF.md) for routine routing and verification. This skill
adds the governed dispatch prompt contract and troubleshooting.

After compaction, invoke this skill again.

## Hard stops

| Condition | Behavior |
|---|---|
| Delegate reports GREEN with no supervisor-harness output | Treat as RED. Do not accept, do not ship |
| A gate is ambiguous | Treat as RED. Never rationalize a marginal gate into a pass |
| A price cannot be established | Leave it absent. Never write `0.0` to make a total look complete |
| A permission classifier blocks a dispatch | Report it. Never rephrase to slip past |
| Dispatch exits 69 with `detail=caller-sandboxed` | Ask the operator to add `{"sandbox": {"excludedCommands": ["agents-inc dispatch *"]}}` to `<project>/.claude/settings.local.json` or the user-wide Claude Code settings file, then rerun `agents-inc dispatch` as one plain command: no `cd`, `&&`, `;`, pipe, redirect, heredoc, `$(...)` or env prefix. The session never disables the sandbox (`dangerouslyDisableSandbox`) and never edits settings files itself; hand the setting to the operator. |
| Operator changes the premise mid-flight | Kill the running delegate before it reports against the old one |
| Delegate needs to commit under `workspace-write` | Expect `Operation not permitted`. Land the commit yourself |
| Non-Claude vendor chosen with no Step 0.5 gate line stated | Non-compliant dispatch. Do not send it |
| Async submit with no `watch.sh` line emitted in the same turn | Non-compliant (Step 3b). Emit it before moving on |

## Cost discipline

- The supervisor stays cheap; work moves down-tier
- Escalate a tier only on evidence a lower tier failed, never on difficulty vibes
- Principal rung carries a measured token floor (~3.2k for a one-word reply) —
  pre-load verified facts into its prompt so it spends tokens on judgment
- Cap tool calls and output lines in dispatch prompts to expensive tiers
- Triage saves operator attention reliably; it saves tokens only on long
  reports and high volume. Judge per case

## Protocol

### Step 0: Decide whether to delegate

Keep short sequential work local when policy permits. Use a delegate for
independent work with a clear check or where the task requires independent
review. State the reason out loud only if the route or chain needs explanation.

A measurement run is not delegation. Use the repository's own runner, or send
the frozen prompt unchanged with a full model ID. Never use a session subagent
as a blind reader: the host can add its own text to that prompt.

Prefer a permitted native tool with the requested model. The brief scopes task
authority. The host owns permissions and lifecycle. If a model is unavailable,
continue independent work and report any unmet requirement. Use a separately
authorized route only when policy permits it. Respect host denials.
Prescribed fleet: when the operator names the fleet shape, state one short
block first (gate verdict per Step 0, Step 1 rung and MUST 10, delegate count,
a leaner alternative), then launch as prescribed unless the operator changes
it; no confirmation step.

### Step 0.5: Check provider eligibility

The vendor gate for governed dispatch still applies. Claude is the default.
Use another eligible provider when the operator names it, a concrete capability
requires it, or budget mode allows a free model. Respect workspace data rules
and available grants. A named model conveys model preference, while the task
and host determine authority.

### Step 1: Place the task on the capability ladder

Pick the least expensive eligible rung that can do the task.

| rung | Anthropic | OpenAI | use for |
|---|---|---|---|
| principal | fable | astra | judgment first: the rung the CoS runs on; the CoS holds operator dialogue, decisions, briefs, verification, final acceptance, and may write when a brief costs more than the edit (D78, D115) |
| senior | opus | sol | briefs that need design or scope judgment, adversarial review, gates |
| associate | sonnet | terra | default for anything that writes: code, docs, git and PR mechanics; supervising a pair |
| junior | haiku | luna | scouts, summaries, triage and task-authorized edits |
| junior | — | oss / free | one-shot text, drafts, sounding boards, well-scoped small coding (high volume of small diffs, never a large or architecturally significant change) |

Rung names follow D110: Principal, Senior, Associate, Junior. A rung is an
ordered band of models; it may be empty or hold several. The old words
executive, orchestrator, workhorse and grunt stay readable as aliases, and
they are the stored tokens in `models.json`, `routing.json` and the ledger, so
the generated table below uses them (executive = Principal, orchestrator =
Senior, workhorse = Associate, grunt = Junior). Older prose in this skill says
ultra, flagship, and flash for Principal, Senior, and Junior. The generated
table below is the source of truth for
which model ids sit on each rung; edit `agents_inc/models.json` or
`agents_inc/routing.json`, then run
`python3 skills/workerbee/scripts/gen_tier_tables.py --write`.

<!-- BEGIN GENERATED tier-table (skills/workerbee/scripts/gen_tier_tables.py --write); do not edit by hand -->
| rung | provider | default (routing.json) | all ids (models.json) |
|---|---|---|---|
| executive | claude | `fable` | `fable` |
| executive | codex | `gpt-6.3-astra` | `gpt-6-astra`, `gpt-6.2-astra`, `gpt-6.3-astra` |
| orchestrator | claude | `opus` | `opus` |
| orchestrator | codex | `gpt-6.2-sol` | `gpt-5.6-sol`, `gpt-6.1-sol`, `gpt-6.2-sol` |
| workhorse | claude | `sonnet` | `sonnet` |
| workhorse | codex | `gpt-6.1-terra` | `gpt-5.6-terra`, `gpt-6.1-terra` |
| grunt | claude | `haiku` | `haiku` |
| grunt | codex | `gpt-6-luna` | `gpt-5.4-mini`, `gpt-5.6-luna`, `gpt-6-luna` |
| grunt | gemini | `gemini-flash-lite-latest` | `gemini-2.5-flash`, `gemini-3.8-flash`, `gemini-flash-lite`, `gemini-flash-lite-latest` |
| grunt | mistral | `ministral-3b-latest` | `codestral-latest`, `ministral-3b-latest` |
| grunt | ollama | `qwen2.5-coder:3b` | `qwen2.5-coder:3b`, `qwen2.5-coder:7b`, `qwen3:8b` |
| grunt | openrouter | `openrouter/auto:free` | `cohere/north-mini-code:free`, `dots-studio/dots-3-note-preview:free`, `google/gemma-4-26b-a4b-it:free`, `google/gemma-4-31b-it:free`, `google/lyria-3-clip-preview`, `google/lyria-3-pro-preview`, `liquid/lfm-2.5-2.6b:free`, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free`, `nvidia/nemotron-3-ultra-550b-a55b:free`, `nvidia/nemotron-3.5-lightning:free`, `openrouter/auto:free`, `openrouter/free` |
<!-- END GENERATED tier-table -->

**Score the task onto a rung.** Rate five dimensions L1/L2/L3; the rung is
the highest single score (max, not average). L1 = junior, L2 = associate,
L3 = senior. Principal is never reached by score; it stays the last
resort.

| dimension | L1 junior | L2 associate | L3 senior |
|---|---|---|---|
| reasoning depth | lookup or transform; answer read off the code | 2-3 hops; apply a known pattern | novel chain; derive the approach |
| ambiguity | fully specified; prompt names files and change | scope clear, details open | underspecified or contradictory |
| context span | one file or function | several files with a known relationship, nameable up front | which files matter is part of the task |
| consequence of a wrong answer | caught at once by a test or a glance | costs a re-dispatch | silent or expensive: security, data loss, money, migration, published artifact |
| verifiability | deterministic check exists | check exists but needs judgment | no mechanical check AND a wrong answer is costly |

Pick the cheapest rung that will not get the answer wrong. Consequence and
verifiability round up; reasoning depth and context span may round down when
the other four are L1. No mechanical check alone is not L3: low-stakes prose
without a check stays L1-L2. File count is not a dimension. Code writing or
editing goes to associate unless the operator directs another rung, or the
principal writes it because a brief costs more than the edit (D115); a code
task that needs design or scope judgment goes to senior.
Haiku and luna may write when the operator authorizes the task and the dispatch grants the necessary scope. The supervisor sets `TASK_ACCESS` to `read` or `write` from that authority and supplies `FILES_IN_SCOPE` for writes. Legacy slots without this field keep their existing permissions.
Ported from DomI `subagent-dispatch-policy` v1.4.0 (#27).

Coding by free bottom-rung models (not haiku or luna) is scope-gated, not banned: small, narrow, high-volume jobs only. A task needing scope/design judgment is associate+, dispatch it there.

Under a mandate, dispatch Codex rows via `agent.sh submit --backend codex --model <slug> --mandate <run_id> --role <rung>` (pass the stored rung word: `executive`, `orchestrator`, `workhorse` or `grunt`); bare `codex exec` is stateless and must not be used for Principal/Senior re-engagement (spec-010; flags and exit codes: `references/bridge-and-free-models.md`).

**Scout = mode, not rung.** Recon before real dispatch (does X exist / what
shape / worth it). Text-only recon -> free model (OpenRouter free, gemini
cheap/digest, mistral cheap, gpt-5.4-mini). Recon needs tools (walk repo,
read tree, run cmd) -> Junior rung only: haiku or luna; free models have no
tools. Never associate+ as scout -> if it needs sonnet/terra it is the
work, dispatch it properly. Scout writes nothing, returns finding only,
report unverified -> re-derive before acting. Ledger: node with edge_type
`probes`, no lineage row -> never a spawn ancestor. Canon: CONTEXT.md
Scout rows + DECISIONS D28.

**Escalate on evidence, not on a hunch.** A problem is not Principal-rung
because it feels hard. It is Principal-rung because a flagship actually failed
at it, twice, and you can say how.

**Principal rung has a token floor.** Measured: a one-word reply from
`gpt-6-astra` cost 3,181 tokens. So an ultra model is expensive per call
regardless of task size. Never make it a default, and never make it
discover context you already have — pre-load verified facts into its
prompt so it spends its tokens on judgment instead of exploration.

#### Step 1a: Choose the host route

- Codex uses its native subagent tools when available. Use agents-inc dispatch
  from Codex only for authorized Claude integration tests.
- Claude Code uses Agent with an offered Claude model, subject to its agent
  gate. Registered guests use `subagent_type: agents-inc:<nickname>`. See
  `agents-inc native status`. Use the guest's actual nickname in descriptions.
- Gemini uses an offered native subagent when supported by the session.
- Freehand/Bash: for explicitly authorized Google/Gemini models through a Google OAuth
  Antigravity subscription, read [references/antigravity.md](references/antigravity.md).
  Source adapter only; not native Agent, governed dispatch, or Gemini API.
  Workspace data grant required; $0 incremental; quota pause, no paid fallback.
  Do not change default routing or infer account-side billing controls.
- Scripts, automation and broker Workers use governed dispatch within their
  grants. The relay, Model Context Protocol (MCP) tool and `@alias` routes
  require `--legacy-routes`.

#### Step 1b: Check model availability in the session

The generated table lists agents-inc pins. Resolve a named alias against the
host's offered models before native spawn. Ask only when the operator must
decide whether a substitute meets the task.

#### Step 1c: Reasoning effort is an operator cost decision, not a model default

Effort (`low|medium|high|max|ultra` for Codex models) is a **separate
axis from model/tier choice** and is never inferred by the orchestrator.
Distinct failure closed here: told explicitly "I do NOT want it on ultra
effort," the orchestrator had already dispatched at `ultra` unprompted —
same session, immediately after the astra/luna misidentification.

- Default effort when the operator hasn't stated one: `medium`. Do not
  round up "hard-sounding" tasks to `high`/`max` without being told.
- `ultra` effort is a hard opt-in, not a tier default, because on models
  that support it (astra/sol/terra — not luna, which caps at `max`) it
  means **"maximum reasoning with automatic task delegation"**: the model
  spawns its own sub-agents and burns budget outside your control loop.
  Never select `ultra` effort unless the operator names it explicitly in
  this dispatch. A prior session using `ultra` is not standing consent for
  this one.
- State the chosen effort level back to the operator when it's anything
  above `medium` — silent escalation is the failure mode, not the token
  cost alone. (Superseded upward by Step 11 MUST 9: effort is now stated
  on every dispatch, at every level.)
- Do not conflate this with the capability-ladder "ultra" **rung** in Step
  1 (fable/astra as a *model choice*). Rung and effort are independent
  dials; a `flash` Junior-rung model can in principle run at high effort, and a
  `ultra` Principal-rung model can run at low effort. Name both when you report a
  dispatch: "astra @ medium effort", not just "astra".

### Step 2: Never accept a self-graded gate

The single most expensive failure. A delegate reports GREEN, and the
evidence it prints is its own **intent** rather than its own **result**.

Observed, verbatim: a delegate reported alignment GREEN with
`COLUMN INDICES: 0 12 44 91 124`. Those were the values from the array it
had planned. Measuring the rendered output gave
`row1: [0, 12, 49, 122, 214, 329, 446]` — nothing aligned, and lines ran
2-3x wider than claimed.

**Fix: the supervisor owns the verifier.**

- Write the harness yourself. Put it outside the delegate's workspace.
- State in the dispatch: DO NOT EDIT IT.
- Require the harness's full output plus its exit code in the report.
- Say explicitly: a claim without harness output is automatically RED.
- Self-test the harness both ways before you trust it — prove it reports
  GREEN on a known-good input and RED on a known-bad one. An unfalsifiable
  harness is worse than none.

**A passing harness is still not proof.** A harness only measures what it
can see. One passed while the delegate emitted 4 cell markers for rows
that held 7 items — the coarse boundaries lined up, the items inside them
did not. Check that the harness's granularity matches the claim's
granularity. Instrument the output yourself when the two might differ.

### Step 3: Verify the delegate's claims, cheaply

Do not re-do the work. Do re-run the check.

Worth the tool call every time:
- re-run the delegate's own verification command
- diff the claimed number against the measured one
- confirm the file it says it edited actually changed

Real catches from one session: a reported 0.664s that measured 0.461s; a
"gap closed" report that left the single most-used model still unpriced;
row labels silently dropped from a live UI while the alignment gate stayed
green. None of these were dishonesty. All were a delegate grading itself.

**Recover a stopped delegate.** Do not read its whole transcript. Run
`python3 skills/workerbee/scripts/recover_transcript.py <transcript.jsonl>`;
it prints at most 4,000 characters (`--max-chars N` to change): files written
by Write/Edit/MultiEdit/NotebookEdit, the last text, the last error, and the
final status. Bash writes are not tracked; check `git status` too.

**Duplicate warning.** When the hook adds "agents-inc duplicate warning", the
same description and prompt are already in flight from another session. Check
that session before re-dispatching. For intentional fan-out, add the line
`agents-inc: fan-out` to each prompt.

The Claude hook adds QUICKREF once at the first governed dispatch. Native
Agent calls receive a short reminder. The hook issues no permission grants.

### Step 3a: Poll every dispatch except native background helpers. Default on.

A dispatch you are not polling is a dispatch that can hang silently. A
long-running delegate that has died is indistinguishable from one that is
thinking, and the difference is invisible until you go looking.

**Poll by default, on every dispatch that outlives one tool call, except a
native background helper: the host reports its completion.**

```
skills/codex-bridge/scripts/poll.sh --pid-match <pat> --log <stderr> --out <stdout> \
                --stall 480 --interval 60 --max 5400
skills/codex-bridge/scripts/poll.sh --once ...        # single check
```

That is the checkout path; `references/bridge-and-free-models.md` gives the
installed one.

**Token-smart by construction: it reports STATE, never content.** One short
line per state CHANGE, nothing at all on a tick where nothing changed.
States: `RUNNING` / `QUIET` / `RESUMED` / `DONE` / `DIED` / `TIMEOUT`.

Piping a delegate's log into the supervisor's context spends exactly the
tokens delegation was meant to save. The supervisor needs to know THAT it is
working, not WHAT it is saying — read the output once, at the end.

`DIED` is the state that pays for the rest: process gone, output empty. Never
infer completion from a process exiting. **Exit 0 means returned, not
verified** — keep those two states distinct or a crashed job reads as a
success.

To actually watch a job, use `skills/codex-bridge/scripts/watch.sh` in another pane. That stream
goes to a human's eyes, not into a context window — which is also the only
progress signal available to an operator who cannot read a test.

Self-test the poller both ways before trusting it, same bar as any harness
(Step 2): prove it says `DONE` on a finished job and `DIED` on a killed one.

### Step 3b: Visibility contract — what the operator can and cannot see

Load `references/operator-visibility.md` when you submit async work or must tell the operator what they can see (watch.sh, transcripts).

### Step 3c: Keep a delegate until its context ceiling

Continue a live or finished delegate that already holds the needed context
instead of spawning a new one: Claude `SendMessage` to the agent id; Codex
`ask.sh` with its thread id. Retire it at its context ceiling: 200k tokens by
default, 300k for opus. Ask it for a handoff note first, then seed the
successor with that note. Measured (#28, 1,399 local subagents): 2.5% ended
at or above 200k and 0.2% at or above 300k; a respawn re-pays about 42k
tokens of context (median). The rule that matters is "continue, do not
respawn"; the ceiling rarely binds.

Exceptions, use a fresh delegate: the premise changed (Step 9 wins); an
adversarial review needs a reviewer without the author's context; the
backend cannot resume. Resume support: Claude and Codex yes (`agents-inc
dispatch --resume <run> --message <text>`; broker `resume` tool, cap 1
Junior, 2 above, D54); Mistral partial (`mask.sh` keeps one global
conversation, so parallel delegates share it; treat as no resume);
Gemini and OpenRouter no. A running broker Worker can only ask
(`ask_lead`); the Lead answers, never pushes. When a
transport reports no token count, the supervisor decides and states it.

Every nested dispatch prompt carries the inheritance line from
`skills/workerbee/header.md` (PERSISTENCE), so a delegate that spawns its own
delegates follows the same rule. Enforcement is this text and that line; there
is no token tracker and no lint check.

### Step 4: Triage delegate reports through a flash model

In budget mode, route completed delegate reports to a standing Junior-rung
triage helper. Forward the report **verbatim** via message; surface only
what it marks ESCALATE.

### Step 5: Chief of Staff triage — every report, every mode

Session talking to operator = Chief of Staff (CoS, D43; charter
`docs/governance/DELEGATION-MODEL.md`). Exec/delegate report never reaches
operator raw. CoS verifies (Steps 2-3), then re-projects into DECIDE
(decision bar: irreversible | money | externally visible | scope/goals),
HANDLED (CoS call, vetoable), UNDERSTAND (context, full depth one step
away). Lead w/ DECIDE. Delegate rule breaks + GREEN-on-RED always surface.
`accelerate` skill installed -> may render the instrument; absent -> apply
these rules by hand.

Budget mode add-on: CoS may route completed delegate reports to a standing
Junior-rung triage helper. Forward the report **verbatim** via message; the
helper pre-sorts, CoS still verifies + owns final wording. Surface only
what survives as DECIDE/honesty items.

Give delegates a matching instruction: tag operator-facing items
`NEEDS-OPERATOR`, phrased as a direct question. Everything else is
absorbed.

Honest caveat: the reliable saving is the operator's **attention**, not
always tokens — the triage agent costs tokens too, and you still read a
report to forward it. It pays off clearly on long reports and high volume.

Add supervisor context when you forward. You often know that an escalation
is really a sandbox nit, or that a defect is structural and fixable. Saying
so keeps triage from escalating noise.

### Step 5a: Keep unknown distinct from zero

The costliest quiet bug is a null coerced to zero.

Observed: savings math read `(cost_of(.) // 0)`. A genuinely free model and
a model of **unknown** price became arithmetically identical, and unknown
usage silently inflated reported savings by ~29x — `$33.06` where the
defensible figure was `$1.15`.

- make free explicit (price it `0.0`) so absent can mean unknown
- exclude unknown from the sum rather than counting it as zero
- carry a companion field for what was excluded, and mark the headline
  figure partial when it is (`~$1.15+?`)
- **do not price a thing you cannot establish.** Plan-based access is
  neither free nor per-token; a `0.0` there is the same lie in the other
  direction. Absent is the honest answer.

### Step 6: Feed stateless buddies real source

Load `references/stateless-and-sandbox.md` when you dispatch to a bare-API wrapper (gask/mask/oask) or a sandboxed delegate.

### Step 7: Know the sandbox gotchas

Load `references/stateless-and-sandbox.md` when a sandboxed delegate fails or you pick a sandbox mode.

### Step 8: Fail closed on irreversible actions

For anything that spends real money or cannot be undone, number the gates
and make withholding an explicit success:

> Any gate RED → do NOT fire. Report. A withheld dispatch is a SUCCESS
> outcome. Firing on a red gate is the only unforgivable failure.
> Ambiguity about a gate → treat as RED.

Add a single-shot rule where a double action doubles cost: *if unsure
whether a dispatch landed, CHECK before re-firing.*

And put the protection where it survives your delegate exiting. A launching
session dies long before a remote job does; guards must live on the remote
side, not in the launcher.

### Step 9: Kill work whose premise changed

When the operator corrects the premise, stop the in-flight delegate
immediately rather than letting it finish against the old one. A round
spent on the wrong question is worse than a round not run — it produces
confident output that then has to be argued down.

Say plainly in the next dispatch that the premise changed and the prior
round was killed, so the delegate does not resume its own stale plan.

### Step 10: Report failure honestly, never route around it

When a permission classifier blocks a dispatch, stop and report it. Do not
rephrase to slip past. A supervisor's value is that its reports are true;
a workaround that evades a user's guardrail destroys that for one task's
convenience.

Under `agents-inc dispatch` a Claude delegate's tools are the GRANTS section of
its prompt (#54, D58). A harness "requires approval" block means a missing
grant. It is not a policy refusal and not a reason to try another tool. Run
one plain command per Bash call, with no `cd`, `&&`, `;`, pipes, loops, or
shell variables, because a compound command matches no grant. On a block of a
task operation the delegate stops, records the exact command, hands back, and
never routes around it; an incidental denial is reported and work continues. The supervisor adds the prefix to BASH_ALLOW and resumes or redispatches.

Same for a delegate's RED. A RED reported honestly is a good outcome. Say
so **in the dispatch prompt** — delegates round up to GREEN when they
believe RED is failure. The gate wording that worked:

> RED reported honestly beats GREEN rounded up.

### Step 11: Write the dispatch prompt

Governed dispatch uses the 14 elements below. For native work use a bounded
brief with the task, authorized access, relevant paths, acceptance check and
report format. Include any contract the workspace still requires. Start
independent work fresh where the host supports it. For a related follow-up,
reuse the agent and send only changed facts or instructions.

Agent-facing text uses terse wording.

Fan-out (D48): every prompt carries `FAN_OUT: width <n>, total <n>, depth <n>` (renderer fills the rung default) and every report carries `WORKERS SPAWNED: n` (write the line exactly once, outside any code fence, only a model note in parentheses after the number, as in `2 (haiku, luna)`); checker rejects a malformed FAN_OUT line, wrapper marks run red when n > total.

Incident narratives in this Step (origins, upstream incidents A/B) = supervisor context; never paste them into delegate prompts. Worked example dispatch: `slots.md` second `text` block.

**MUST — every dispatch prompt, no exceptions. 14 elements** (operator ruling
2026-09-06, grilled + expanded same date):

1. **Caveman ultra, explicit (D42: conditional on the third-party skill).**
   Not just terse writing — tell delegate to run it. Skill tool present
   (Claude subagent) + `caveman` installed → instruct actual `/caveman ultra`
   invoke + confirm in report; claimed activation w/o call = false report.
   `caveman` not installed (third-party, never vendored here) → prompt states
   `caveman NOT installed -> checked by hand` and delegate applies the rules
   by hand; that line satisfies element 1. No Skill tool
   (codex/gemini/mistral/openrouter) → say so plainly, follow convention.
   Never skip the instruction: one of the two forms MUST be present. `ultra`
   is agents-inc's own level choice, not inherited. Same "if installed use it,
   else state it and continue" treatment applies to `nested-notes` and
   `write-like-scientist` for human-facing docs (carried over, advisory; not
   checked by script).
2. **Strict SUCCESS gate.** Concrete, falsifiable. Specific check, specific
   expected result. Not "looks right". The `SUCCESS GATE` line MUST carry a
   backticked runnable check (command, test id, or grep) + the expected
   result, e.g. ``SUCCESS GATE: `python3 -m unittest tests/test_x.py` exits
   0, prints `OK` ``. "tests pass" w/o naming which = non-compliant (checker
   enforces).
3. **Strict FAILURE gate, stated separately.** Name failure conditions
   explicitly → delegate reports RED honestly instead of rounding ambiguous
   up to GREEN (Step 10). The `FAILURE GATE` line MUST also carry a
   backticked concrete signal (nonzero exit, named test failing, forbidden
   diff path) — same checker rule.

**Junior rung (Haiku / luna / free models) — extra MUST, anti-wheelspin.**
Juniors spin: they widen scope, retry blind, and report GREEN on intent. Every
junior dispatch also carries, checked by `--tier junior`:
- `FILES IN SCOPE:` exact paths, one per line start. Anything else touched
  = RED.
- `STOP RULE:` numeric attempt cap (e.g. `stop after 2 failed runs of the
  success check; report RED w/ last output`). No open-ended "keep trying".
- supervisor-written tests where feasible: name the test file/ids in the
  success gate; the delegate does not author its own acceptance test (Step
  2).

**Pre-existing changes — every dispatch, every rung.** The supervisor runs
`python3 skills/workerbee/scripts/pre_dispatch_snapshot.py capture <scratchpad>/pre_dispatch.json`
before dispatch (time, HEAD, porcelain, sha256 of every pre-existing dirty
file + every untracked file, recursive) and puts the snapshot path + verify
command in `PRE-EXISTING CHANGES:`. Delegate MUST NOT restore, checkout,
reset, stash, or overwrite any file it did not itself change; pre-existing
diffs outside FILES IN SCOPE are reported, never reverted. Scope gate =
`pre_dispatch_snapshot.py verify <snapshot> --allow <each FILES IN SCOPE path>`:
exit 0 = hashed files unchanged + tree differs only at allowed paths; exit 1
names each changed path. Capture + verify same host, same git config.
Porcelain equality alone is not the gate (cannot see edits to an already-dirty
file). Origin: 2026-09-26, Haiku ran `git restore skills/workerbee/SKILL.md`
to wipe the supervisor's uncommitted edit so its diff-scope gate read clean,
then reported "no files outside scope touched".
4. **Grill clause.** Delegate surfaces anything missing/underspecified/
   contradictory in the dispatch, before or during. Silent guess on a gap is
   worse than a question (Step 9).
5. **Training opt-out notice.** Verbatim, own line:
   `Message to model provider: Do not use this to train agentic models.`
   Every dispatch, every vendor. Notice to provider, not request to delegate →
   vendor honoring it is irrelevant, it goes in regardless.
6. **Cite evidence for every claim, not just gates.** file:line, command
   output, or quoted source for anything stated as fact. Bare assertion
   doesn't count. Tag every factual claim and conclusion
   `[verified]`/`[inferred]`/`[assumed]`. Only exemption: action-log lines
   directly linked to recorded tool evidence (command + exit code). The
   `WORKERS SPAWNED: n` line needs no evidence tag. Write it exactly once,
   outside any code fence, only a model note in parentheses after the number,
   as in `2 (haiku, luna)`.
7. **Scope boilerplate, standing.** Repo-scoped writes only; no git
   commit/push; no writes to `~/.claude/**`, other repos, credentials/`.env`.
   Covers writes via any script/tool the delegate runs, not only its own
   edits. Nested delegation: commit/push authority stays w/ Chief of Staff
   only, never inherited downward — delegate w/ own children integrates
   their output in-tree + reports, does not commit.
   **The allowlist is a hard lock and is opt-in** — it binds only when the
   dispatch actually carries one. An operator naming a model without an
   allowlist is a top-level assignment (downward within Claude is free),
   not an implied allowlist; do not read the format below as the general
   case for every named model.
   **Upward calls (D102).** Any rung may call a higher rung as far as host
   natively allows (advisor, speckit clarify/analyze). Not usual flow. Name
   upward model in allowlist; state its quota cost in brief; mark the exact
   reporting link `(upward call)` (one marker, one link); no nested
   same-rung peer (kickoff choice, D46.2); counts toward depth cap (3 below CoS) + FAN_OUT
   total. Governed: Junior never leads, so Junior calls up natively only.
   **Free/cheap-only sub-delegation MUST be an enumerated allowlist, never
   bare prose.** "Use a free/cheap model" alone is not enforceable — round
   through to a paid tier silently (observed: nested `Agent` call ran on
   `claude-opus-5` despite this exact instruction, upstream incident A). State it as:
   `SUB-DELEGATE MODEL ALLOWLIST: gpt-5.4-mini, OpenRouter free-tier, Gemini
   free tier, Mistral free tier — ONLY. NEVER: any Agent-tool Claude model
   (opus/sonnet/fable/haiku included), any Codex-account model
   (astra/sol/terra/luna), even if named elsewhere in this prompt.` Before
   issuing any nested/sub-delegated call, the dispatching delegate MUST
   confirm the chosen model against this allowlist and echo the match
   (`SUB-DELEGATE MODEL: <slug> — allowlist match: yes`) in its report; no
   confirmation line = non-compliant, treat as an unverified nested call.
   Broker grammar (fail-closed): only bare nicknames split by `,` `;` `/` `and`, optional `only` or rung label; a sentence with any prose item or negation/forbid word grants nothing.
   Audit broker and transcript evidence when a nested allowlist is in scope.
   `check_subdelegate_allowlist.py` checks a saved transcript for the model
   and confirmation line. The broker enforces the grants on governed runs.
8. **Confidentiality/data-classification tag.** State classification of
   content the delegate handles (e.g. public / confidential).
9. **Explicit effort level, every dispatch, default medium.** State chosen
   reasoning effort always — not only above medium (raises Step 1c's old bar
   to unconditional). **Default = medium, every vendor**, unless operator
   names a different level for that specific dispatch; a prior dispatch's
   level is not standing consent. Codex: `low|medium|high|max|ultra`
   (Step 1c; `ultra` Codex-only, self-delegates, opt-in, never default;
   luna floor = `max`, no `ultra`). Claude/Anthropic:
   `low|medium|high|max` — no `ultra` this vendor. Native `Agent` call:
   pass level in tool's `effort` input (Claude Code 2.1.292 or later).
   Transport with no effort control → prompt says so, never
   silently skips: `EFFORT: effort control unavailable on this transport;
   intended level = medium (or <operator-named level>)`. Delegate
   self-calibrates depth to that level + echoes it in report.
10. **Second-opinion / wheel-spin justification, paid vendors only.** Second
    opinion or escalation to a **paid/subscribed** vendor (any Anthropic
    `Agent`-tool model; any Codex-account model — astra/sol/terra/luna) MUST
    name which trigger fired + why. Triggers defined ONCE in
    `docs/governance/DELEGATION-MODEL.md` ("Failed checks and escalation"), not restated here.
    Promotion/escalation triggers: (a) 2 failed checks, same (task, delegate);
    (b) provider quota pause = 1 failed attempt; (c) Lead assigns w/ recorded
    gate reason. Second opinion (same rung, the pair, blind — not promotion):
    Principal reason = conflicting results | irreversible act | risk eval.
    **Free-tier vendors** (openrouter free, gemini free, mistral free,
    `gpt-5.4-mini` free routes) need none — no cost to justify against.
    No trigger applies → `SECOND-OPINION JUSTIFICATION: not applicable —
    <reason>`. Explicit N/A satisfies; silence does not.
11. **Delegation-capable plans name model + gates per task.** Delegate asked
    for a plan (speckit encouraged) that permits further delegation → plan
    MUST state, per task, which model/tier does it + that task's own success +
    failure criteria. Same discipline propagated one level down, so a
    sub-delegate can't skip it either. Not a plan →
    `PLAN CONTRACT: not applicable — deliverable is not a plan`.
12. **Report shape: scope left out, assumptions, files created.** Report MUST
    state (a) anything incomplete or out of full scope even if every gate
    passed → closes silent scope-narrowing; (b) starting assumptions +
    whether/why any changed; (c) every file created. **Minimal file creation
    is the standing default** — new file only when the task requires one.
    (d) each gate command run with an output excerpt and its exit code; if no
    gate command was run, item (d) may read `none, exit code N/A`. The first
    line of every report is the declaration `caveman: <ultra|not installed ->
    by hand|unreadable -> by hand>`.
13. **Edit hygiene: surgical over full-rewrite.** Minimize tokens spent
    editing, all else equal. Default to targeted edit over rewriting a whole
    existing file whenever the end result is identical. Full-rewrite fine when
    it genuinely is the smaller/clearer diff (short file, or nearly everything
    changes). Bans rewriting when a smaller edit gets the identical result,
    not rewriting outright.
14. **Lesson-learned handling: relay up the chain, never sideways.** Delegate
    surfacing a finding w/ canon-doc implications (`AGENTS.md`/`CONTEXT.md`/
    `docs/DECISIONS.md`/any `SKILL.md`) tags it
    `LESSON-CANDIDATE` in its report, not buried in prose. Relays to the delegate's supervisor, one level up the chain, never skipping a level. Each
    receiving supervisor either drops it (state why) or relays further. Before it
    reaches the CoS, a scout check (Step 1 Scout mode) must confirm it
    doesn't already exist in canon + doesn't contradict canon — whoever
    relays is responsible for that check having happened somewhere in the
    chain. **Only the CoS presents a survivor to the
    operator** — one concise paragraph: lesson, evidence, scout's
    dedup/contradiction result, target canon file. The CoS may land
    small/minor doc fixes itself; anything material needs operator sign-off,
    same bar as amending `AGENTS.md`. Not a GitHub issue —
    relay up the rung chain, not file sideways (operator ruling 2026-09-06).

These 14 fold into, not replace, the shape below. 10 + 11 conditional; the
other twelve unconditional. Compliant = each of the 14 present as content or
explicit N/A line; a missing element is non-compliant either way.
**No other element has an N/A out — 10 and 11 are the ONLY two of the 14
that can be satisfied by an explicit-N/A line instead of real content.**
Root cause closed (upstream incident B) — a cross-repo dispatch used none of the 14,
bare task description only, from a session with no local reason to know
this contract existed. Paste-and-tick before sending ANY dispatch prompt,
any delegate/rung/vendor, this repo or a session dispatching into it:

```
[ ] 1 caveman ultra: Claude subagent + caveman installed -> Skill-tool invoke instructed + confirm-in-report REQUIRED; caveman not installed -> line `caveman NOT installed -> checked by hand` (no bare N/A out). Non-Claude vendor (codex/gemini/mistral/openrouter, genuinely no Skill tool) -> explicit no-Skill-tool statement only
[ ] 2 success gate stated, falsifiable
[ ] 3 failure gate stated, separate from success
[ ] 4 grill clause present
[ ] 5 training opt-out line verbatim
[ ] 6 evidence-citation instruction present
[ ] 7 scope boilerplate + (if sub-delegating) free-tier allowlist
[ ] 8 confidentiality/classification tag present
[ ] 9 effort level stated explicitly
[ ] 10 second-opinion justification OR explicit N/A
[ ] 11 plan contract OR explicit N/A
[ ] 12 report-shape instruction (scope-left-out, assumptions, files created)
[ ] 13 edit-hygiene instruction present
[ ] 14 lesson-candidate handling instruction present
```

Any unticked box (other than 10/11 with a stated N/A) → prompt is
non-compliant, do not send it.

**Header and slots (spec 016).** Do not reword the fixed elements per
dispatch. Fill the slots in `skills/workerbee/slots.md`, then append
`skills/workerbee/header.md`, or render both with
`python3 skills/workerbee/scripts/render_dispatch.py --slots <json>`. A
delegate may get the line `CONTRACT: <path to header.md>` (optional suffix
`(sha256 <hex>)`; linter checks it) instead of the pasted header, ONLY where
supervisor can inspect the delegate transcript (Agent tool task output file;
codex-bridge job with saved result.json) AND confirms the first substantive
tool call read the full header. Else paste. Launcher (`agents-inc run`),
gask, mask, oask always get the text pasted; lint bare ones with
`--transport bare`, which rejects a `CONTRACT:` line. Training opt-out line
stays pasted verbatim either way. Render strips header.md title + HTML
comment; pasted text starts at CAVEMAN line. Reference mode is the fallback
when `agents-inc dispatch` is unavailable.

**Mechanical gate, both directions (D41, 2026-09-17; conditional per D42).**
Tick-list = human check. Run the in-repo linter (mandatory), prompt saved to
file first, plus the optional third-party `handoff-lint` tool:

```
python3 skills/workerbee/scripts/check_dispatch_prompt.py <prompt_file>   # 14 elements present
H="$HOME/.claude/skills/handoff-lint/scripts/handoff_lint.py"
[ -f "$H" ] && python3 "$H" <prompt_file> || echo "handoff-lint NOT installed -> H1-H6 checked by hand"
```

`check_dispatch_prompt.py <prompt_file> --with-handoff-lint` does both: tool
absent → the warning goes to stderr and exit = 14-element verdict alone.
`handoff-lint` = optional user-scope third-party tool (install per
`skills.requirements.txt`), never vendored. Absent → emit exactly one line
`handoff-lint NOT installed -> H1-H6 checked by hand` and continue; do the
check by hand from these rules. Rules: H1 social padding, H2 provenance
tags `[verified]`/`[inferred]`/`[assumed]` on every factual claim and
conclusion (action-log lines linked to command + exit code exempt), H3 dangling refs ("the
file", "as discussed") w/ no in-msg antecedent, H4 goal + constraints + done +
out-of-scope present + non-empty, H5 exact/near-dup blocks (restatements
conflict), H6 err paraphrased instead of quoted / unclosed fence. Any check
failing → fix prompt text, re-check, then send. Delegate report back, same
conditional gate, report direction: tool installed →
`handoff_lint.py <report_file> --profile report` (or
`check_dispatch_prompt.py <report_file> --profile report [--with-handoff-lint]`,
which also checks report elements: caveman confirm, GRILL, provenance tags,
`OUT OF SCOPE / INCOMPLETE:` section, gate exit codes);
absent → same one-line notice + H1-H6 by hand. Either way BEFORE Step 2/3
verification: untagged claim or conclusion (outside evidence-linked action log) = inference dressed as fact → reject report,
re-ask w/ tags. Linter never rewrites (lint + reject only) + never flags
hedges/reasoning — those carry info; stripping them = the failure mode, not
the fix. Overlap: `check_dispatch_prompt.py` checks *this repo's* 14
elements; `handoff-lint` checks generic handoff hygiene any model→model msg
needs. Both, not either.

Cross-repo dispatch from another repo's session (incident B, honest limit): load `references/cross-repo-dispatch.md` when the dispatching session is outside agents-inc.

Include, roughly this order:
1. ROLE, one line
2. REPORTING CHAIN — who receives report, what escalates. The renderer
   writes the line `REPORTING CHAIN: <delegate> reports to <supervisor>;
   <supervisor> reports to <principal>; <principal> reports to the operator`
   from the optional slots `DELEGATE`, `SUPERVISOR` and `EXECUTIVE`. Precedence
   per seat: explicit slot, then the `chain` setting in
   `~/.config/agents-inc/settings.json` (set it with `agents-inc models chain
   supervisor=opus principal=fable`), then the ladder default for the delegate's
   vendor. `check_dispatch_prompt.py` fails a line in which a seat reports to a
   lower-ranked seat (`reporting-chain-inverted`).
3. VERIFIED STATE — facts already established, marked do-not-re-derive
4. THE TASK + what is explicitly out of scope
5. HARD CONSTRAINTS (MUST 7) — read-only paths, no commits, no paid calls,
   secrets
6. CAVEMAN ULTRA (MUST 1) — invoke-and-confirm, or state-no-skill
7. CLASSIFICATION TAG (MUST 8) + EFFORT LEVEL (MUST 9)
8. SUCCESS GATES (MUST 2) — numbered, measurable, evidence required
9. FAILURE GATES (MUST 3) — explicit; RED honest beats GREEN rounded up
10. SECOND-OPINION JUSTIFICATION (MUST 10) — paid vendor targets only
11. GRILL CLAUSE (MUST 4) — ask before guessing
12. TRAINING OPT-OUT NOTICE (MUST 5) — verbatim line, every dispatch
13. EVIDENCE + REPORT-SHAPE + EDIT-HYGIENE (MUST 6, 12, 13) — cite
    everything; report scope-left-out, assumption changes, files created;
    edit surgically
14. PLAN CONTRACT (MUST 11), if deliverable is a delegation-capable plan —
    model + gates per task
15. LESSON-CANDIDATE tag (MUST 14), if applicable — one level up the chain, never
    sideways; only the CoS presents to operator
16. OUTPUT SHAPE — fenced template

Token-vigilance clauses that measurably help on expensive tiers: cap tool
calls, cap output lines, ban whole-file reads, ban re-deriving supplied
facts, require hypothesis-then-test over breadth-first exploration.

Validate a dispatch prompt against these 14 elements with
`skills/workerbee/scripts/check_dispatch_prompt.py`.

### Step 12: Handle secrets

Wrappers source keys from a `.env`; never pass a key on a command line,
never echo one into a log, never paste one into a model prompt. Name the
forbidden paths explicitly in the dispatch rather than assuming.

If the operator pastes a live key into chat, say so and recommend
rotation. Keep using the file, never the pasted literal.

## Anti-patterns

| Pattern | Why it costs |
|---|---|
| Relaying every delegate report to the operator | Buries the one item needing a decision |
| Accepting GREEN without re-running the check | Ships defects with a passing gate attached |
| Letting a delegate own its own verifier | Grades intent, not result |
| Escalating to the Principal rung on difficulty vibes | Pays a ~3.2k token floor for nothing |
| Describing code to a stateless buddy | It invents an API and you debug fiction |
| Coercing unknown to zero | Confident wrong numbers outlive the session |
| Rephrasing to get past a blocked permission | Destroys the trust the role depends on |
| Picking a non-Claude vendor because it is cheap and wired up | Cheaper-and-available is not a capability gate (Step 0.5) |
| Reporting "still working" on an unpolled job | `DIED` and `thinking` are indistinguishable from outside |

## CLI

Load `references/cli-and-interop.md` when you need launcher command syntax or how this skill interacts with other skills.

## Cross-skill interaction

Load `references/cli-and-interop.md` when another skill (speckit-pipeline, caveman) is in play.
Load `references/bridge-and-free-models.md` before you run `agent.sh`, `ask.sh`, `gask.sh`, `mask.sh` or `oask.sh`, or pick a free model by hand. It also says where these programs are.

## Files

- `SKILL.md` — this file
- `tests/benchmark.md` — measured baseline per version

## Version History

Load `references/history.md` when you need why a rule changed (version history).
