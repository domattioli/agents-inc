# Dispatch rules for agents

Rules that agents follow when they dispatch work in this repository. `AGENTS.md` links here. Rung definitions live in `skills/workerbee/QUICKREF.md`; the delegation model is in `docs/governance/DELEGATION-MODEL.md`.

## Optional providers (D75, D76)

Governed dispatch requires Claude. In that route, optional providers may handle only allowed Junior work: `extract`, `summarize` and `classify` tasks (D75). The native route allows general work in an authorized workspace (D76).

A third route reaches a free model with no template: `agents-inc run --model <free slug> --cwd <dir>` sends one prompt unchanged and prints only the reply (D109). Use it to send the same fixed prompt to many models. It writes a usage record, counts toward the daily cap, and stops with exit 75 at the cap. The `settings.json` `daily_caps` setting raises or lowers a cap for every free route, and `agents-inc caps` shows each cap and today's count.

Free-model coding is limited to small, narrow diffs with fixed scope (D96). The default is 50 changed lines, set by `roles.free_diff_lines`.

## Reviewing delegate output (D46)

A delegate never accepts its own output. Use deterministic verification, then a reviewer. The reviewer comes from a different vendor for canon edits and irreversible changes, and may share the vendor for routine code. Record the result in the ledger.

## Wording skills and the handoff gate (D41, D42)

The third-party wording skills `caveman`, `structured-gist`, `write-like-scientist` and `handoff-lint` are optional user-scope installs and are never vendored (D42). When one is installed, invoke it with a real Skill call. When it is absent, state one line such as `caveman NOT installed -> checked by hand`, apply the rules by hand, and continue. Never claim activation without a successful call.

Before any dispatch, run `python3 skills/workerbee/scripts/check_dispatch_prompt.py <prompt>` (mandatory, D41). Add `--with-handoff-lint` to also run the optional `handoff-lint` tool. When it is absent, check H1 to H6 by hand. Apply the same gate in the report direction (`--profile report`) before verifying a delegate's claims. The gate lints and rejects; it never rewrites text.

## Codex bridge ultra mode

When `CODEX_BRIDGE_MODE=ultra`, be terse and report only results, evidence and blockers. Delegate only to Gemini, Mistral or Codex, and do not fall back to an Anthropic backend. Verify delegated work locally before accepting it. If no eligible backend is available, stop and report the blocker.
