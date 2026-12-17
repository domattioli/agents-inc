# Independent critique of agents-inc by gpt-6.3-astra, 2026-12-16

Verbatim report. Code was read at `b6301dc`. See [verification.md](verification.md) for what was checked afterwards.

## Verdict
Useful niche: Claude + Codex developers who want cross-vendor delegation and independent checks. Not ready for general adoption: the standard package omits the guest mod, isolation varies by route, and green does not mean reviewed. Prove one checked job beats native delegation before expanding the org chart.

## Design, ranked
1. **High · VERIFIED — Three acceptance contracts.** Native Claude uses Agent and supervisor judgment (`docs/START-HERE.md:55-76`). Dispatch can go green without reviewer approval (`agents_inc/install/dispatch.py:1530-1576,1833-1878`). Document pipeline actually excludes the author’s provider, hashes the draft and calls review, even with governance off when review is enabled (`agents_inc/pipeline.py:263-310`). README discloses default-off governance (`README.md:156-159`); package description still promises review of every result (`pyproject.toml:8`). Report returned, checks passed, reviewed and accepted separately.
2. **High · INFERRED — Hierarchy before evidence.** Project itself recommends native Claude, Codex or Gemini subagents when available (`README.md:77-89`). Roles, rungs, fan-out and 14 fields add work without measured savings or accuracy gain (`CONTEXT.md:7-24,60`; `AGENTS.md:34`; `README.md:156`). Simpler: native worker → independent command → optional second vendor reviews identical diff → receipt.
3. **Medium · INFERRED — Personal workflow bundled with core.** Judgment-only executives, speckit, home-repo mirroring, panes and speech belong in optional presets (`skills/workerbee/QUICKREF.md:23-34`; `README.md:132,145`; `agents_inc/install/dispatch.py:1730-1756`; `agents_inc/install/cli.py:346`).

## Implementation, ranked
**VERIFIED trace.** `pyproject.toml:41-42` → `agents_inc/install/cli.py:533-546` → `agents_inc/install/dispatch.py:2112-2189,2326-2368,2386-2433,2453-2503,2517-2537` (screen slots, record, grants, render, snapshot, lint, trust, launch). Claude Popen → stream → parsed result at `:1041-1083`; Codex receipt → run_codex at `:1084-1111` → argv, process, last message and quota at `agents_inc/install/runtime.py:518-560,693-776,798-818`. Back to `agents_inc/install/dispatch.py:2538-2552,1785-1813,1833-1878,1772-1782` for files, scope, gates, claims, ledger, status and exit. HTTP bridge separate (`bridge.py:199-232,252-280`).

1. **High · VERIFIED — Checkout supplies checker.** Installed CLI selects Python by filename in a matching external checkout, copies and hashes it, then loads it before dry-run returns (`agents_inc/install/dispatch.py:73-80,93-102,114-143,1420-1421,2326-2342,2469-2475,2500-2503`). Preparing a brief in an unfamiliar fork can execute that fork’s checker. Pinning protects against later changes, not an untrusted starting version. Default to installed scripts.
2. **High · VERIFIED — Gates fail open on isolation.** Without sandbox-exec, repo tests run with inherited environment; network denial exists only in optional profile. Even sandboxed gates copy parent environment. Direct Claude gets explicit wrapper and filtered environment only on broker path (`agents_inc/install/dispatch.py:1446-1496,1046-1076`). Command screens, cwd checks and shell=False help but do not confine test code. Unavailable sandbox does not prevent green (`:1558-1576`), contrary to `README.md:64`. Installed fallback confirmed `~/.local/share/agents-inc/current/agents_inc/install/dispatch.py:1457-1462`. Require isolation or explicit trusted-host consent; filter environment.
3. **High · VERIFIED — Wheel/checkout mismatch.** Standard package omits mods (`pyproject.toml:49-69`; `MANIFEST.in:42-53`; `agents_inc/install/bundle.py:16-19`). Staging copies adjacent mods only if present. Absent manifest makes installer and doctor silently return (`agents_inc/install/cli.py:74-91,139-144`; `agents_inc/install/doctor.py:285-294,330-332`). Fresh pip user can see READY without guest agents. Local release **does** contain the 0.10.0 mod (`~/.local/share/agents-inc/current/mods/agents-inc/.claude-plugin/plugin.json:1-10`); local bundle explicitly labels it checkout-only (`~/.local/share/agents-inc/current/agents_inc/install/bundle.py:17`). Local success does not establish wheel parity.
4. **Medium · VERIFIED — False cancellation.** PID start check helps, but PermissionError on signal and existence check yields `cancelled group`, exit 0, while work can continue. Forced kill also unconfirmed (`agents_inc/install/dispatch.py:2276-2298`; same installed `~/.local/share/agents-inc/current/agents_inc/install/dispatch.py:2276-2298`). Separate denied, unknown and stopped.
5. **Medium · VERIFIED — Profile drift.** Doctor honors `$CODEX_HOME`; host-tools lookup uses `~/.codex` before isolation (`agents_inc/install/doctor.py:394-401`; `agents_inc/install/catalog.py:9-14`; `agents_inc/install/runtime.py:451-454,473-499,693-706`). Custom-profile user can pass catalog inspection then get exit 3. Resolve one profile throughout.
6. **Medium · VERIFIED — Bridge empty success.** Child exits 0 but output unreadable/blank → HTTP 200 with empty response (`bridge.py:252-280`). Return typed failure. Default bridge requests also share thread state; fresh/thread requests isolate it (`bridge.py:174-204,216-223,263-269`). Keep single-user.

**VERIFIED tests/maintenance.** Strong negatives for forged quotes, wrong anchors, negation, quota and malformed replies (`tests/test_verifier.py:12-39`; `tests/test_pipeline.py:14-55`). Fake runner tests logic, not installation. Shown CI runs checkout suites on Python 3.11, Windows advisory (`.github/workflows/tests.yml:10-29`). Test name says needs-review but asserts returned (`tests/test_pipeline.py:24-32`); pipeline header denies reviewer despite review loop (`agents_inc/pipeline.py:1-2,271-310`). Split preparation, process control and verdicts.

## Adoption, ranked — smallest fixes
1. **VERIFIED:** First example assumes a parser and uses native Claude; fake demo needs checkout; worked scout has no gates, so cannot demonstrate green (`docs/START-HERE.md:49-61`; `skills/workerbee/slots.md:38-40`; `agents_inc/install/dispatch.py:1572-1576`). Package offline seeded defect and expected receipt. Show `dispatch --print-template` (`skills/workerbee/slots.md:3-9`).
2. **VERIFIED:** Global hooks and sandbox exception, Codex shell whole-disk reads minus denials, default workspace writes and post-hoc scope checks (`README.md:62-74,130`). Free guest disclosure covers whole conversation and tool results every step (`agents_inc/install/native.py:52-55`). Consent exists (`agents_inc/install/cli.py:257-285`). Offer no-hook, read-only workspace trial first.
3. **VERIFIED:** Python 3.11+, Bash, jq, curl, subscribed Claude; optional account-specific Codex slugs (`docs/START-HERE.md:9-16`). Managed Python can reject bare pip (`agents_inc/datafiles.py:44-46`). Doctor checks Claude executable and reachability, not authentication (`agents_inc/install/doctor.py:384-387,417-435`). Publish pipx/venv steps, OS × route matrix and separate readiness per capability.
4. **VERIFIED:** Company-use grant requires fewer than 100 employees/contractors **and** prior-year revenue below inflation-adjusted USD 1M (2019); additional no-training terms (`LICENSE:35-39`; `README.md:189`). Put eligibility before install. State per home; “Team” means one session (`agents_inc/install/paths.py:27-42`; `CONTEXT.md:24`). **INFERRED:** eligible small teams need repo policy, separate accounts, redacted receipts and CI verification. Weak case for Claude-only casual users or regulated teams.

## Keep / cut
Keep native-first routing, explicit grants, trusted pinning, before/after scope checks, unverified distinct from failure, draft-bound reviewer, journal and foreign-launcher protection (`agents_inc/install/cli.py:29-43,306-350`). Cut automatic checkout checkers, global sandbox exception, hierarchy jargon, panes, narration, legacy relay/bridge and home-repo mirroring from defaults.

## First five changes
1. Use installed checkers, require isolation, filter environments.
2. Ship and test actual wheel with clean HOME, fake CLIs, guest registration, doctor and uninstall.
3. Separate checks from acceptance; fix false cancellation and empty bridge success.
4. Package offline example; document platform, profile, license and consent first.
5. Benchmark against native-only work with seeded faults and independent users. Count false accepts, retries, quota and human corrections.

## Verification record
VERIFIED = source trace. Installed 0.10.0 (`~/.local/share/agents-inc/current/agents_inc/__init__.py:3`). Auto mode rejected evaluation of Bash inventory, search and both test commands twice each, including prescribed retries. Exact result: `The server-side auto mode classifier gave no verdict for Bash: the request that produced this action did not ask for one.` No test process ran. Exact attempts:
```bash
d=$(mktemp -d "$TMPDIR/agents-review.XXXXXXXX") && env -i HOME="$d" TMPDIR="$d" PATH="$PATH" PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s tests -p 'test_verifier.py'
```
```bash
python3 -IB - <<'PY'
import ast,pathlib,types,contextlib,io
p=pathlib.Path('agents_inc/install/dispatch.py'); t=ast.parse(p.read_text()); t.body=[n for n in t.body if isinstance(n,ast.FunctionDef) and n.name in ('_outcome','cancel_run')]; d=dict(Path=pathlib.Path, SNAPSHOT_SKIPPED='skipped',EXIT_OK=0,_read_run_json=lambda _:dict(delegate_pgid=123,delegate_start='a'),_process_start=lambda _:'a',os=types.SimpleNamespace(killpg=lambda *_: (_ for _ in ()).throw(PermissionError())),signal=types.SimpleNamespace(SIGTERM=15),time=types.SimpleNamespace(monotonic=lambda:0),CANCEL_GRACE_S=5,contextlib=contextlib);exec(compile(t,str(p),'exec'),d); print(d['_outcome']({},'COMPLIANT',0,0,None,gated=True,snap='clean'));print('exit',d['cancel_run']('.'))
PY
```
Outside review: full suite, live providers, installs, credentials/config, OS trials, Git revision confirmation, published wheel inspection, exhaustive optional-provider audit and user study.

## Earlier work
Read after independent findings. `docs/governance/ASTRA-REVIEW-2.md:3,7,16,31` flagged route inconsistency, inherited environment and cost proof in different wrappers/adapters. Not evidence those old bugs persist. Review-binding concern at `:22` now has draft hashing (`agents_inc/pipeline.py:275-300`). Checkout pinning, sandbox fallback, checkout-only mods and default Codex home are explicit source decisions (`agents_inc/install/dispatch.py:83-102,1458-1461`; `agents_inc/install/bundle.py:17`; `agents_inc/install/runtime.py:451-454`). No exact packaging, cancellation or profile match in that review. `.scratch/astra_adversarial_review.md` and README probes under `.scratch/` and `.claude/handoffs/` returned file-not-found; inventory blocked after retry. No novelty claim.
