# Documentation style

These audience rules are binding for repository documentation. Preserve template scaffolding, code blocks and required machine-readable fields.

| Surface | Reader | Wording | Structure |
|---|---|---|---|
| `README.md`, `docs/START-HERE.md`, `docs/HOW-IT-WORKS.md`, `docs/EXTENDING.md`, `docs/DECISIONS.md`, `docs/BENCH.md`, `docs/governance/CEO-BRIEF.md` | Human | Short, readable prose | Scannable nested notes with a precise final pass |
| Agent prompts, `skills/*/SKILL.md`, dispatch specs, `docs/PLAN-MVP.md`, `docs/governance/ASSESSMENT.md`, `agents_inc/*.json` | Agent or builder | Maximum compression | Plain prose without decorative structure |

agents-inc keeps maximum compression for its own agent prompts and `SKILL.md` files (operator ruling A7).
