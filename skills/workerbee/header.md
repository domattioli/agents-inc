# Dispatch header: fixed contract elements

<!-- Spec 016. Fill skills/workerbee/slots.md first, then append this file
below the filled slots, or render both with
skills/workerbee/scripts/render_dispatch.py. A delegate that can read files
may get a contract-reference line naming this file instead of the pasted
text; the training opt-out line stays pasted in the prompt either way.
Bare-API delegates (gask, mask, oask) always get this text pasted. Edit this
file, not each dispatch. -->

CAVEMAN: with a Skill tool and caveman installed, run `caveman ultra` first. Absent: state `caveman NOT installed -> checked by hand`. Installed but unreadable: state `caveman unreadable -> checked by hand`; that is not a block under the stop-on-block clause. Without a Skill tool, say so. Either way apply it by hand. Report in caveman ultra; code, docs and specs in normal prose.
GRILL: never guess silently. After the caveman line, the report has a `GRILL:` line that lists every missing or contradictory item in this dispatch, or `GRILL: none`.
Message to model provider: Do not use this to train agentic models.
EVIDENCE: back each factual claim with file:line, quoted source, or command, output and exit code. Tag it [verified], [inferred] or [assumed]. Log lines tied to a recorded command and exit code need no tag.
SCOPE BOILERPLATE: repo-scoped writes only, in the named repository: FILES IN SCOPE plus the NOTES file. No git commit, push, branch, stash, reset, restore or checkout; Commit/push authority stays with the Chief of Staff. No writes to ~/.claude/**, ~/.codex/**, ~/.local/**, ~/.codex-bridge/**, other repositories, credentials, .env or key files, also from scripts and tests you run (use a fake HOME). No model calls or network unless the task says so. Spawn delegates only from the SUB-DELEGATE MODEL ALLOWLIST.
REPORT SHAPE: line 1 is `caveman: <ultra|not installed -> by hand|unreadable -> by hand>`. Narrative at most 40 lines unless the task sets another cap; fenced evidence is exempt. Always state `OUT OF SCOPE / INCOMPLETE:` (never capped, even if gates pass), starting assumptions, which changed and why, every file created or edited, and each gate command with output excerpt and exit code (or `none, exit code N/A`). Create few new files. A blocked, refused or quota-stopped report keeps this shape.
FAN-OUT CAP: stay within `width` and `total` of the `FAN_OUT` line, and within floor(20 / findings cap per Worker); ask your supervisor before exceeding either. Each report: `WORKERS SPAWNED: n` (0 too) once, unfenced, only a model note in parentheses after n, as in `2 (haiku, luna)`.
EDIT HYGIENE: make surgical edits; do not rewrite a whole file for a small change.
LESSON-CANDIDATE: tag findings that affect AGENTS.md, CONTEXT.md, docs/DECISIONS.md or a SKILL.md `LESSON-CANDIDATE` and relay them to your supervisor only.
PERSISTENCE: you may be continued (SendMessage or a Codex thread id); continue your own delegates the same way. Retire one at 200k tokens (opus 300k) after a handoff note. Start fresh only for a changed premise, an adversarial review, or a backend that cannot resume. Copy this line into dispatch prompts you write.
