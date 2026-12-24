# Swarm state, 2026-12-23

Work in progress, not for merge. Base: development 56f1875. No branch here has a review by a second agent, and none is merged. The full Python suite ran only on docs/native-effort-limit and fix/check-in-without-tools.

Open findings without a fix, and the open questions, are not in this file. The operator has them in the final report.

## Tools

The scripts hold absolute paths of the container they were written in. Change them before use.

- `ptest.py [module globs]`: the Python suite in parallel, one process per module, long modules split by `shard.py`. `-s DIR` picks another suite.
- `mtest.sh DIR`: the tests of one mod.
- `unpriv.py BRANCH`: the suite as user nobody. `noreap.py CMD`: runs a command under a PID 1 that never reaps.
- `winpy.sh`, `wtest.py`, `unskip.py`: test modules under Windows Python in Wine. The Python and Git downloads are not included.
- `find_text_opens.py DIR`: text opens without an encoding.
- `codex_hooks_list.py`, `codex_hook_turn.py`: ask an offline Codex app-server for its hooks. No model call.

## Merge notes

- fix/plain-subagent-step-passes before feat/claude-rung-agent-types.
- fix/board-actions-on-dispatch-rows before fix/board-shows-failure-reason.
- Squash fix/artifact-recapture: its first commit has broken tests.
- fix/hook-lone-surrogate and fix/async-launch-claim add tests at the same spot in tests/test_hook_persona_guard.py: keep both.
- After fix/cancel-with-zombie-group, remove the test_cancel_honest_053.py exception from the text encoding guard of chore/windows-job-required.
- Several branches edit adapters/base.py, gateway.py, pipeline.py, control.py, ledger.py, verifier.py, dispatch.py, runtime.py and docs/DECISIONS.md.
- D116 is taken by fix/capacity-is-not-quota-pause (proposed).

## Branches

| Branch | Commit | Subject |
|---|---|---|
| chore/windows-job-required | 245d509 | wip: guard Windows text encoding and Unix-only names (#138) |
| docs/native-effort-limit | 849fe6a | docs: say that a native Agent call takes an effort input |
| feat/claude-rung-agent-types | 0149d7e | feat(mod): register the Claude rungs as named agent types |
| fix/api-keys-out-of-argv | d35a273 | test: cover how the wrapper scripts pass their header to curl |
| fix/artifact-recapture | 356a9bd | test: use the workspace of the artifact test class |
| fix/async-launch-claim | 475b830 | fix: keep the duplicate claim when the host backgrounds an agent |
| fix/blocked-reason-allowed | 0c5f5e9 | fix: name the real reason when a governed run is stopped |
| fix/board-actions-on-dispatch-rows | 772cf52 | fix: give dispatch rows on the Board open and stop |
| fix/board-name-touches-task | 42fdae0 | test: cover the native Claude rung names on the Board |
| fix/board-shows-failure-reason | 8d7ee89 | fix: say the recorded reason of a failed run on the Board |
| fix/board-survives-resume | 74427bc | fix(mod): keep the Board alive after /resume |
| fix/cancel-with-zombie-group | 830201a | test: name utf-8 for every read in the cancel tests |
| fix/capacity-is-not-quota-pause | 490c511 | fix: do not pause a finished run for a capacity message |
| fix/check-in-without-tools | 8ade91f | fix: run the @haiku check-in card with all tools off |
| fix/codex-deny-glob-chars | 6b6d1fa | wip: refuse a profile path that Codex reads as a glob |
| fix/codex-hooks-json | 71f3fb3 | fix: give both mods a Codex manifest without hooks (#267) |
| fix/codex-worker-git-tmpdir | 1255fae | fix: let git run in the temp folder of a Codex Worker (#114) |
| fix/denied-command-hint | a060354 | fix: suggest only grants that can allow a denied command |
| fix/free-run-timeout-orphans | 96fd88f | wip: stop the provider call of a free run on timeout or Ctrl-C |
| fix/governed-frontier-gate | 89cbe1c | fix: pass the frontier gate reason to the gateway and to corrections |
| fix/guest-report-in-window | d319e24 | fix: show a guest's final report as text in its window |
| fix/hidden-pane-stops-polling | 69c73d2 | wip: correct who reads the pane's rows in the README |
| fix/hook-blank-line-denial | 50651f4 | fix: allow a dispatch with a blank or comment line around it |
| fix/hook-lone-surrogate | e88dab4 | fix: keep the hook's denials when a value holds half an emoji |
| fix/human-decision-flag | a7523bf | fix: ask for a human decision when a draft has uncited sentences |
| fix/large-prompts-in-wrappers | d934f1e | fix: accept prompts over 128 KB in the model wrappers |
| fix/lease-after-interrupt | ce47022 | fix: free the workspace after Ctrl-C or a killed governed run |
| fix/ledger-damaged-line | d6718ec | fix: keep good ledger rows next to a damaged line |
| fix/malformed-model-json | 66acd64 | fix: return malformed model JSON as unparsed instead of crashing |
| fix/mirror-failure-breaks-control | ac9cc4c | fix: keep governed runs working when the store copy is unusable |
| fix/mod-tests-in-ci | 7a661fc | test: render the narrow frame once in the raster palette test |
| fix/paused-limit-messages | f4d436f | fix: pause on the limit messages Claude Code prints |
| fix/plain-subagent-step-passes | 578e482 | fix(mod): a failed agent list no longer answers a plain Claude subagent's step |
| fix/quickref-mention-load | 4a35de4 | fix: load QUICKREF on a dispatch, not on a search for one |
| fix/quote-match-inside-words | 7cbf981 | fix: reject quotes cut out of a longer word or number |
| fix/relay-joins-split-lines | 0bcc76d | fix(mod): the relay reads whole stderr lines, so a key cannot slip past redaction |
| fix/relay-relative-paths | 06494f5 | wip: test for relative slots and cwd in the relay |
| fix/session-start-hook-budget | 705935a | wip: end the SessionStart hook inside the 10 s host limit (#267) |
| fix/slots-refusal-names-fix | f712cf7 | test: state check=False in the slots refusal test |
| fix/sqlite-gate-reason | d18e940 | fix: load the frontier gate reason from the sqlite ledger |
| fix/store-init-race | e9b5da5 | fix: create the store schema in one transaction |
| fix/uncited-list-items | 4de5432 | fix: check each list item of a draft for a citation |
| fix/usage-report-day-window | 0112bcb | test: use datetime.UTC in the day window test |
| fix/usage-report-null-model | 92252a4 | fix: report usage rows that have no model name |
| fix/worker-launch-errors | 52ed706 | fix: report a worker that cannot start or prints bad UTF-8 |
| fix/worker-timeout-orphans | f3e20ab | fix: stop the whole worker process group on timeout or Ctrl-C |
| fix/workers-line-markup | e3544a6 | wip: read a WORKERS SPAWNED line with markup, a tag or a note |
| test/faster-role-grid | c80918c | test: check the role settings grid without a mock per combination |
| test/root-proof-permission-tests | a024fda | test: make five permission tests fail for root too |
| test/strict-decision-back-notes | cde87d9 | test: accept a decision back-note only at the start of a line |
