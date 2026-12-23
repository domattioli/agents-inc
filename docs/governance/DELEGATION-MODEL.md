---
description: "Canonical delegation model — reporting chain (CEO chain position, CoS, Lead, Worker); 9 speckit phases. Machine-readable (Mermaid) + human-readable table."
version: 2.0.0
---

# Delegation model

Machine-facing. Caveman ultra. Canonical figure for the labor ladder (D27, D78) + speckit pipeline phase ownership. Terms per `CONTEXT.md`; rulings D43 (CoS), D46 (Lead, chain), D48 (fan-out), D51 (broker), D54 (questions). Cross-referenced from `AGENTS.md`; not restated there.

Example request used throughout: "add input validation to the export endpoint. opus, haiku."

## Roles

Fixed nouns (D46.4): CEO, CoS. Every other role = reporting chain, not title. Prose says operator for the human; CEO names only the chain position (chain figure, this list, "CEO and CoS").

- CEO → the chain position held by the operator (human).
- Chief of Staff (CoS) → agent the operator talks to directly; normally host session. Only dispatcher of the Lead, verifies before relay, only committer and pusher. Charter below (D43).
- Lead → the one agent the CoS dispatches for a mandate; runs the mandate, owns it, may dispatch Workers within FAN_OUT and depth rules, reports once at mandate end.
- Worker → agent dispatched by a Lead that reports to that Lead.
- Delegate → relation, not a role: any agent reached by dispatch. Usually a Lead or Worker; a D78 native small-edit subagent is a delegate with neither role, and its supervisor is the CoS.
- supervisor (lowercase) → relation, not a title: the party that dispatched a given delegate and verifies its return, the CoS or a Lead.
- Guest agent → sits outside the reporting chain: started by the operator, not dispatched, reports to no Lead. Not a delegate.
- Second → retired as a role noun (D46.4); an agent that helps a run gets no authority from being second, vendor, or rung.

Rungs (Principal, Senior, Associate, Junior) = model classes, never a role. A rung sets ladder order for Lead choice (D46.2), delegation rights (D46.3) and default duties (D78, D80); it grants no Task Authority. Lead choice (D46.2, D111): an explicit operator choice of an eligible Lead wins among named mandate candidates; otherwise the ladder (`ROUTING-RANKING.md`) picks the highest eligible rung; tie at that rung → CoS asks the operator one interactive question naming the Lead, recommended answer first; ineligible choice rejected with the reason; choice grants no extra delegation rights or Task Authority. CoS states resolved chain in one line only when surprising, with a discrete justification (D46.2). Example: opus (Senior rung) = Lead, haiku (Junior rung) = Worker.

## Delegation by rung (D46.3, D48, D102)

- Principal, Senior → any lower rung.
- Associate → Junior, enumerated allowlist.
- Any rung → a higher rung, as far as the host natively allows (D102): advisor, speckit clarify/analyze. Exception, not the usual flow. Upward model must be named in the allowlist; costs more quota per call; brief states it. Governed: Junior never leads, so Junior calls up only natively.
- Depth cap 3 below CoS. Per-mandate budget: `FAN_OUT: width <n>, total <n>, depth <n>`; rung defaults + ceilings in D48; Lead reports `WORKERS SPAWNED: n`.

## Rung values (D111)

One table of record. Other docs link here; none repeat the values. Rungs: Principal (fable, astra), Senior (opus, sol), Associate (sonnet, terra), Junior (haiku, luna). Code sources: `FAN_OUT_BY_RUNG`, `LADDER`, `MODEL_RUNG` in `skills/workerbee/scripts/dispatch_rungs.py`; `resume_cap`, `LEAD_RUNGS` in `agents_inc/install/dispatch.py`; `DEFAULTS`, `RUNG_ROLES` in `agents_inc/role_defaults.py`.

Fixed limits. Policy, not settable.

| Limit | Principal | Senior | Associate | Junior | Source |
|---|---|---|---|---|---|
| Depth below CoS | 3 | 3 | 3 | 3 | D46.3 |
| Delegates downward to | any lower rung | any lower rung | Junior, enumerated allowlist | none | D46.3 |
| Calls upward | host allows | host allows | host allows | host allows, native route only | D102 |
| May lead (governed) | yes | yes | yes | no | D102.3, `LEAD_RUNGS` |
| Approved scope | task's Task Authority | task's Task Authority | task's Task Authority | task's Task Authority, plus `files in scope` and `stop rule` in the prompt | D46.10, D78 |
| Workers per Lead, verification limit | at most floor(20 / f), f = findings cap per Worker | same | same | n/a | D48 |
| Resume cap per Worker | 2 | 2 | 2 | 1 | D54 |
| Incremental spend | $0 | $0 | $0 | $0 | AGENTS.md |

Defaults. Settable within policy; a setting never grants access or Task Authority.

| Default | Principal | Senior | Associate | Junior | Source |
|---|---|---|---|---|---|
| Task routing (`RUNG_ROLES`) | judgment first; may write when a brief costs more than the edit | design or scope judgment, review, gates | anything that writes: code, docs, git and PR mechanics | scouts, summaries, triage and task-authorized edits | D78, D80, D108, D115 |
| Rung that writes (`write_rung`) | no | allowed choice | default | no | D80 |
| Judgment-only preference | `executive_judgment_only` false | no | no | `grunt_read_only` false | D80, D95, D115 |
| Fan-out width / total / depth | 3/6/2 | 3/6/2 | 2/4/1 | 0/0/0 | D48 |

Fan-out values are the lint ceiling, and the default when ALLOWLIST names models; ALLOWLIST blank or `none` defaults to 0/0/0 (D113); a prompt `FAN_OUT` line may go lower, not higher. Resume caps stay as shipped until second-resume gains are measured (D111). Other `roles` settings (`native_edit_model`, `read_delegate_model`, `small_task_calls`, `free_diff_lines`) stay in D80 and are not rung-keyed.

## Failed checks and escalation

A failed check means a supervisor verified returned output against the dispatch gate and found it red. Two failed checks for the same task and delegate trigger escalation by one rung with the same vendor. A quota pause counts as one failed attempt. A Lead may assign work with a recorded gate reason. A delegate's own result does not count.

## Chains (D46.11)

- Grilling (bidirectional, before dispatch): operator ↔ CoS.
- Kickoff grammar (D46.9): `<task>. <models>.` Defaults: chain by ladder, effort medium, gates derived from task, home repo from consumer `AGENTS.md`. Each extra word (effort, budget mode, review vendor) overrides exactly one default.
- Dispatch (top-down): operator → CoS → Lead → Worker. CoS dispatches only the Lead, with full mandate + remaining roster. Lead runs its Workers to completion. Nested Lead dispatch goes through the broker (D51).
- Report (bottom-up): Worker → Lead (a finished Worker may take resume turns and return more reports, D54). Lead → CoS exactly once, at mandate end. No progress updates flow up.
- Escalation (question path only): Worker asks Lead (`ask_lead`, D54) → Lead asks CoS → CoS asks operator. Each level answers what it can.
- Outcome: Lead report → CoS verifies + re-projects (charter) → operator.

## Hard separations (D46.10, gate-enforced)

1. Author never grades own work.
2. Reviewer = different vendor for canon edits + irreversible acts; same vendor allowed for routine code.
3. Only CoS commits and pushes.
4. Delegate sees only its slice: never run tree, sibling reports, operator reasoning.

## Claude Code harness facts (verified 2026-10-28)

Source: issue #123. Harness capabilities only; routing stays D59/D60 (`docs/DECISIONS.md:626-633`): Agent-tool Claude models are not a sub-delegation route, Agent is denied to Leads.

- Agent-tool subagents carry the Agent tool and can nest (verified chain: Opus → Sonnet → Haiku). Capability, not permission to route that way.
- Subagents lack the Workflow tool; only the main session starts a Workflow.
- Nested transcripts under the session `subagents/` dir record `model` and per-message `usage` (input, cache_creation, cache_read, output). Real per-agent usage is readable there.
- Workflow scripts: no filesystem or Node; `Date.now()`, `Math.random()`, argless `new Date()` throw; `agent()` returns no usage; `budget.spent()` counts output tokens only; `workflow()` nests one level.
- `tools:` frontmatter cannot scope Bash to one script.

## Chief of Staff charter (D43, D46.5-6)

Operator ruling 2026-09-22: CoS = operator's right hand; takes Lead report, figures out what matters to operator. Method = `accelerate` decision-instrument doctrine (optional user-scope skill; rules restated here so they bind w/o it).

1. Receive every Lead report + closure. Never forward raw.
2. Verify before relay. Delegate PASS = claim, not evidence; CoS re-runs cheap checks (tests, grep, probe) on anything it passes up. Unverified -> labelled `[inferred]`/`[assumed]`, never hardened.
3. Re-project, don't reduce. Every report atom lands in one pile; nothing dropped, no rounding, hedges kept:
   - DECIDE (numbered `1, 2, ...`) — only items meeting decision bar: irreversible | spends money | externally visible | changes scope/goals. Each item self-contained: what, why operator's call, options w/ consequences, one recommended. >5 DECIDE items = pseudo-decisions leaking; re-audit.
   - HANDLED (`H1, H2, ...`) — below bar -> CoS decides, states choice in one line; operator may veto ("hold H2").
   - UNDERSTAND (`U1, U2, ...`) — context operator needs to model situation; full depth behind a fold/file, one step away.
4. Lead with DECIDE. Routine success, transient provider failure, process narration -> HANDLED/UNDERSTAND or absorbed, never top of reply.
5. Honesty items always reach operator even below bar: delegate broke a rule (e.g. banned git op), delegate reported GREEN on RED work, CoS itself was wrong earlier.
6. Budget mode: CoS may hand pile-sorting to Junior-rung triage helper (`skills/workerbee/SKILL.md` Step 4); CoS still owns verification + final wording.
7. No automatic Task Authority over Lead work. CoS authority = what reaches operator + below-bar calls. Rung-neutral: any model may be CoS; normally host session.
8. Hands (D46.5): CoS reads to route + verify; answers lookups of ≤3 tool calls itself; every repo edit goes through a delegate.
9. Operator report shape (D46.6): decisions first, with CoS pick; then one line per result, marked verified or not; then lessons needing sign-off. Transcripts + reports stay in files, named once.
10. Big lift (D46.7): run spawned ≥2 delegates, or edited canon (`AGENTS.md`, `CONTEXT.md`, `docs/DECISIONS.md`, any `SKILL.md`, policy) -> status card required.

## Run spec + home repo (D46.8)

- One short run spec per run: ask, resolved chain, gates, snapshot path, outcome. Lives in home repo `specs/consumers/<repo>/runs/`. This operator's home repo = DomI; other consumers name theirs in `AGENTS.md`.
- `agents-inc dispatch` resolves home repo: `--home-repo`, then `AGENTS_INC_HOME_REPO`, then first `agents-inc home repo: <path>` line in `<cwd>/AGENTS.md` (`~` allowed).
- Agent-only artifacts (specs, run specs, teach-me notes, introspect records, grill notes) live in home repo, never consumer repo.

## Phase-actor matrix (P2 pipeline phases)

Lead owns/runs all 9 phases. CoS role per phase = route + verify, not author. Worker phase limit (CHECKLIST onward) is the speckit pipeline's ownership rule (v1 fix 4), not a D46 dispatch limit; outside the pipeline a Lead dispatches by rung (D46.3).

| Phase | Operator | CoS | Lead | Worker |
|---|---|---|---|---|
| SPECIFY | — | — | YES | — |
| CLARIFY | YES | YES (relays questions) | YES | — |
| PLAN | — | — | YES | — |
| TASKS | — | — | YES | — |
| ANALYZE | — | YES (escalation only) | YES | — |
| CHECKLIST | — | — | YES | YES |
| IMPLEMENT | — | — | YES | YES |
| REVIEW | — | — | YES | YES (never own work) |
| CLOSURE | — | YES (verify, commit, push) | YES | YES |

## Mermaid (machine-readable)

```mermaid
flowchart TD
    CEO([CEO: operator, chain position])
    CoS([Chief of Staff])
    Lead([Lead])
    Worker([Worker])

    CEO <-->|grilling: refine request into a specific, concise, robust dispatch| CoS
    CEO -->|kickoff: task. models.| CoS
    CoS -->|dispatch: mandate + roster| Lead
    Lead -.->|dispatch within FAN_OUT; in pipeline, CHECKLIST onward| Worker

    subgraph Pipeline["Lead owns/runs all 9 phases end-to-end"]
        direction LR
        SPECIFY --> CLARIFY --> PLAN --> TASKS --> ANALYZE --> CHECKLIST --> IMPLEMENT --> REVIEW --> CLOSURE
    end

    Lead --> Pipeline
    CEO -.->|active participation| CLARIFY
    Worker -.->|CHECKLIST onward only| CHECKLIST

    Worker -.->|ask_lead question| Lead
    Lead -.->|question| CoS
    CoS -.->|question| CEO
    Worker ==>|report| Lead

    CLOSURE ==>|one report at mandate end| CoS
    CoS ==>|verified, re-projected: DECIDE / HANDLED / UNDERSTAND| CEO
```

## Changes in 2.0.0 (D46)

- Exec and Super roles replaced by one Lead (D46.4); rungs are cost classes only.
- CoS dispatches only the Lead; CoS → Exec/Super direct side channels removed (D46.11).
- Escalation is a question path; reporting is once at mandate end, no progress updates (D46.11).
- Added: delegation by rung, fan-out (D48), hard separations (D46.10), CoS hands, report shape, big lift (D46.5-7), run spec + home repo (D46.8), kickoff defaults (D46.9). Second retired.
- Cross-vendor review: sol, run 20261010T205403Z-sol-46bfad, VERDICT CHANGES (8), all applied.
- Owner renamed CEO per D46.4. Static PNG still shows pre-D46 labels until regenerated; Mermaid wins. <!-- terms: historical -->

## Changes in 1.1.0 (D43)

- Interlocutor renamed Chief of Staff (CoS); charter added; escalation + closure pass through CoS. <!-- terms: historical -->

## Assets

- Static image render: `docs/assets/delegation-model.png` (generated artifact, illustrative only, pre-D46 labels — Mermaid above is the source of truth for automated parsing).
