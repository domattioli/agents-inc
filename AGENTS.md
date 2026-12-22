# agents-inc agent instructions

`agents-inc` pools Claude, Codex, Gemini, Mistral, and OpenRouter capacity behind governed routing. It checks delegated work with deterministic verification and cross-vendor review, then records decisions in an append-only ledger. It was named `agents_for_dummies` before 2026-09-07; old names in historical documents stay unchanged.

## Repository layout

| Path | Purpose |
|---|---|
| `agents_inc/` | Routing, policy, adapters, verification, review, artifacts, ledgers, and the installer |
| `workerbees/` | Import shim: `workerbees.*` aliases the `agents_inc` modules for older callers |
| `skills/workerbee/` | Canonical supervision and delegation prompt contract |
| `scripts/` | Launcher, skill installer, isolation and proof scripts, live Claude Code status line (`statusline.sh`, `statusline.d/`) |

## Setup, test, and run

The Python code uses the standard library and has no package-install step. Use Python 3.11 or later and Bash 3.2 or later. Real dispatch also needs authenticated Claude Code and Codex CLIs. Gemini, Mistral, and OpenRouter credentials are optional.

Run the full test suite:

```bash
python3 -m unittest discover -s tests -p 'test_*.py'
```

Demo, submit, and bridge commands, and the docker stress flow, are in `docs/CONTRIBUTING.md`.

## Project rules

Use an available native subagent when the session permits delegation and offers the requested model. In Codex, reserve governed dispatch for authorized Claude integration tests and use Haiku for live Claude tests. If a delegate is unavailable, continue independent work and report any unmet review requirement.

- Incremental spend is capped at $0 per task. Pause and report quota exhaustion. Do not add a paid API fallback.
- `WORKERBEES_GOVERNANCE` defaults to `off`. Do not describe the governed path as enabled by default.
- Rung definitions and roles live in `skills/workerbee/QUICKREF.md`. Optional providers, free-model limits, delegate review, wording-skill installs, and the dispatch lint gate are in `docs/agents/dispatch.md`. Failed checks and escalation are in `docs/governance/DELEGATION-MODEL.md`.
- Confidential inputs reach optional providers only after an explicit per-workspace grant, never through an install-time `all` choice alone: see `docs/governance/confidential-inputs.md`.
- The 14-field governed dispatch contract is in `skills/workerbee/SKILL.md`; native briefs need the requested result, authorized access, context, and acceptance check.
- Documentation style by audience: `docs/agents/doc-style.md`. This repository keeps maximum compression for its own agent prompts and `skills/*/SKILL.md`.

## Project canon

Use these sources in order:

1. `CONTEXT.md` defines terms.
2. `docs/DECISIONS.md` records binding rulings and overrides `docs/PLAN-MVP.md` on conflict.
3. `docs/governance/` defines the control plane. The delegation model is `docs/governance/DELEGATION-MODEL.md`; the routing table is `docs/governance/ROUTING-RANKING.md`.

Work lands in `development` via PR from a feature branch; `development` is protected. Name the branch after its change: `<type>/<what-it-does>`, such as `fix/fan-out-default`, never `claude/<random-words>`. A cloud session that starts on such a branch switches before its first commit. Releases go by PR from `development` to `main`.
