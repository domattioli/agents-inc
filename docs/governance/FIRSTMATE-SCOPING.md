# Firstmate ideas: scoping note for issue #31

The recommendation is a partial go: pursue host-provided worktree guidance and small ledger evidence pointers. These are two small tasks, with documentation and implementation steps listed below. Do not adopt firstmate itself.

## What changed since the issue was filed

Claude delegates now run as native host subagents (D89 and D79, both accepted 2026-11-17). The host ledger records their native lifecycle (docs/HOW-IT-WORKS.md, Native delegation).

The direction that agents-inc becomes a mod and drops its own sandbox and gates is not repo canon. D69 Q1 says sandbox, isolation and gate code stays (D69). This note does not rely on that direction.

## Verdicts

| Idea | Verdict | Deciding evidence |
|---|---|---|
| Firstmate as Worker execution backend via `agent.sh submit` | NO-GO | Firstmate's README calls it an agent distro, “not a CLI”. Users talk only to its first mate, which dispatches, supervises, escalates and holds merge authority. That duplicates the Orchestrator rung and D59 broker authority (D59, D60). D89 already makes the host's native subagent the Worker route. |
| Per-task git worktrees | GO, via the host | Agents-inc has no parallel worktrees (docs/HOW-IT-WORKS.md, comparison table). The Claude Code Agent tool offers worktree isolation, observed in the supervising session rather than repo docs. skills/workerbee/QUICKREF.md records the Codex-in-worktree limit. Under D93 the root read grant lets read-only git work there; git writes still fail. Save the diff and let the supervisor commit. |
| Stop-hook re-arm for supervision | MOOT for native delegates; NO-GO for governed dispatch for now | The host notifies the parent when a background subagent finishes. Agents-inc records SubagentStart and SubagentStop (`record_codex_subagent` in agents_inc/host_ledger.py, `add_hooks` in agents_inc/install/host_wiring.py, the `classic.SubagentStop` handler in mods/agents-inc/hooks/board.tsx). Governed dispatch still polls (QUICKREF Verification: poll every dispatch) and is now a scripts/CI route (D79). Revisit only if polling cost is measured as material. |
| Ledger evidence pointers | GO, small | `agents-inc ledger append` accepts `--node-id`, `--verdict`, `--status` and usage fields, but no pointer to a PR, branch or report (the `append` subcommand in `_parser` in agents_inc/host_ledger.py). The idea fits the ledger-owns-what-happened ruling (D36). |

## Escalation ownership

The issue asks whether firstmate's first mate or the supervisor owns escalation. Firstmate is not adopted, so the agents-inc supervisor keeps escalation.

## Tasks for the go items

- **T1, docs:** Add a worktree paragraph to Native delegation in docs/HOW-IT-WORKS.md. When parallel writers share one repo, brief each native delegate with host worktree isolation. Keep the Codex-in-worktree git limit. Update the comparison table row only after it is true.
- **T2, docs:** Add the same guidance to the brief checklist in skills/workerbee QUICKREF/SKILL.
- **T3, code (post-release, issue #250):** Add optional, repeatable `--evidence <url-or-path>` to `agents-inc ledger append`, stored as a list on the row, with a test. Keep the ledger append-only; do not fetch or validate targets.
- **T4, docs (post-release):** Mention `--evidence` in the HOW-IT-WORKS ledger paragraph.

## Proposed ruling

Accepted by the operator on 2026-12-01, all four verdicts. It is recorded as D100 in DECISIONS.md. T3 (issue #250) and T4 are post-release work.


> Worktree isolation comes from the host; agents-inc builds no worktree manager. Ledger rows may carry evidence pointers; a pointer is a reference, never a verdict.

## Not checked

- Firstmate was read from its README only, fetched 2026-12-01. Its code and docs/watcher-continuity.md were not checked.
- Host worktree isolation for agents-inc guest types such as `agents-inc:luna` was not tested.
- Dispatch polling cost was not measured.

## Operator decisions

- Decided 2026-12-01: all four verdicts and the proposed ruling are accepted.
- Decided 2026-12-01: T3 (issue #250) and T4 are post-release.
