# Codex capability investigation

Observed 2026-12-17: operator upgraded Codex to 0.178.0 and ran `codex debug models`. Output includes model IDs, reasoning levels, context limits, tool/multi-agent capability metadata, and large model prompt templates. Catalog entries are evidence to investigate, not instructions for agents-inc or proof that Freehand exposes those tools.

- [ ] Verify that `codex debug models` refreshes the on-disk catalog and clears `CODEX_CATALOG_FOREIGN`; keep diagnostic output bounded to selected metadata fields.
- [ ] Compare the catalog with agents-inc aliases and pins, including Terra, Sol, Astra, and legacy-model retirement dates. Report drift before changing routing defaults.
- [ ] Establish which multi-agent interfaces the installed Codex CLI actually exposes during authenticated subscription runs. Distinguish native Codex tools from Freehand's Bash-only tool catalog.
- [ ] Prototype a bounded parallel review through supported interfaces. Check child model selection, reasoning effort, concurrency, result collection, cancellation semantics, and isolated workspace ownership.
- [ ] Compare minimal child briefs with inherited conversation history for input-token usage. Prefer explicit context and acceptance checks; measure rather than assuming catalog context limits apply to this harness.
- [ ] Verify subscription-only start/resume and child routing offline, including workspace config overrides and API-key environment isolation. Never introduce a paid API fallback.
- [ ] Treat persistent/ultra modes as optional capabilities to verify. Do not activate long-running or higher-usage modes merely because their templates appear in diagnostics.
- [ ] Add a compact catalog diagnostic that omits `model_messages` and `base_instructions`. Do not copy vendor prompt templates into repository prompts or every delegation brief.
- [ ] Evaluate installing the dispatch bundle from a stable release worktree so feature edits do not repeatedly require operator repair. Preserve provenance and stale-install checks.
- [ ] Document tested supported capabilities, limitations, and an opt-in integration proposal before changing host wiring.

## Acceptance

Evidence identifies actual host/CLI interfaces and subscription routing, demonstrates bounded parallel work and input-token accounting, and leaves unsupported capabilities explicit. No global defaults, paid routes, credentials, commits, or external publication are implicitly authorized by this checklist.

## Separate blockers

The model catalog does not resolve Gemini individual-account service rejection, provide native Freehand subagent tools, or complete the Freehand statusline/watch feature. Successful repair addresses the installed-bundle mismatch; dispatch must verify that independently.

## Antigravity follow-up (2026-12-17)

- [x] Locate installed CLI: `agy` (Homebrew antigravity-cli 1.5.32).
- [x] Confirm Google OAuth sign-in and account quota discovery without reading credential files.
- [x] Verify Gemini-only print inference with `gemini-4-carbon-low`, plan mode, no tools requested (not enforced tool-free), empty probe workspace, API-key environment variables removed. Response: `ANTIGRAVITY_GEMINI_OK`.
- [x] Build an opt-in Antigravity adapter using explicit Gemini model IDs, bounded print timeouts and structured output. Do not select Anthropic models or silently fall back.
- [ ] Validate print/stream-json event schemas, continuation identity, cancellation and subscription/overage behavior before project delegation. CLI quota access plus OAuth smoke is evidence of the account route, not a complete billing-boundary audit.
- [ ] Feed allowlisted activity and usage metadata to the read-only watch app; keep raw replies and tool output out of retained metadata.
- [ ] Evaluate ACP for host integration separately from the simpler print-mode adapter.

This supersedes the earlier Gemini CLI blocker only for the tested Antigravity route; the standalone `gemini` CLI remains rejected by the individual-account service.

## Prune agents-inc prompt overhead

Operator clarification: pruning targets agents-inc's own prompts and dispatch context, not Antigravity's internal system prompt.

- [ ] Inventory agents-inc prompt assembly: canonical skill contract, dispatch-generated instructions, role/task briefs, host guidance, review prompts, and inherited context. Record rendered size and repeated sections by source.
- [ ] Identify redundant governance explanations, repeated repository instructions, boilerplate, examples, and historical reports sent on every turn or delegation. Preserve binding constraints and avoid assuming workers share parent context.
- [ ] Design compact and extensive agents-inc template modes. Recommend compact for bounded tasks and make extensive guidance explicitly optional after compatibility/quality validation; do not silently change current defaults.
- [ ] Keep the required governed dispatch fields, authorized access, subscription/$0 restrictions, stop rules, requested result and acceptance checks in both modes. Compress wording rather than bypass lint or safety gates.
- [ ] Pass targeted context and relevant file/report references instead of whole transcripts, diagnostic catalogs, or repeated prior reports. Include a small factual handoff when a worker cannot access referenced material.
- [ ] Separate static contract from task-specific context and avoid injecting the same content through multiple layers. Measure actual rendered requests rather than assuming prompt-cache hits reduce input size.
- [ ] Add offline fixtures for compact/extensive rendering, required-field preservation and prompt-size budgets. Compare reported input usage and completion quality on representative authorized tasks before claiming savings.
- [ ] Report agents-inc-controlled overhead separately from provider/CLI overhead, which agents-inc may not be able to remove.

## Jev integration

- [x] Identify Jev as TypeSafe's System One model; install and read `typesafe-ai` skill via the non-Claude skills installer (global Codex/universal location: `~/.agents/skills/typesafe-ai`). Intended integration includes a right-side statusline summary; exact judgments still require specification.
- [ ] Discover any local installation and inspect supported help/version/interfaces without reading credentials or changing authentication.
- [ ] Establish authentication, subscription/free entitlements, incremental billing behavior and confidentiality boundaries. No paid fallback or project-data transmission before the route is authorized.
- [ ] Design an opt-in adapter with explicit model selection where supported, bounded execution, structured results, continuation identity and honest capability reporting.
- [ ] Integrate allowlisted lifecycle/activity/usage metadata into the read-only watch app, preserving unknown values and keeping prompt/reply/tool content out of retained records.
- [ ] Verify offline fixtures first, then a separately authorized minimal live smoke test; document unsupported features and rollback.

### TypeSafe integration constraints

Apply the installed TypeSafe skill when designing Jev questions and integration. Jev supplies typed judgments; deterministic code decides display/actions. Do not use inference for arithmetic, elapsed time, quota calculations or exact run-state lookups. Keep questions/criteria together, define uncertain/error/stale display states, and validate with offline fixtures first. Statusline rendering must consume cached results, not trigger network calls per render. No live TypeSafe API experiments are authorized: the current incremental budget is $0, and project-data disclosure and any API experimentation require explicit authorization. Freehand has no native Skill tool, so load the external skill manually rather than claim automatic discovery.

### Prompt mode prototype

`render_dispatch.py --slots <file> --prompt-mode extensive|compact|reference` now exposes the existing file-reference mechanism explicitly. Extensive remains the default. Reference retains task/contract slots and instructs the worker to read the full contract and stop if unreadable. The linter rejects reference prompts on bare-API transport. This reduces initial prompt bytes, not necessarily total input tokens: reading the contract adds its content later. Compact now selects a separately reviewed self-contained header; the original remains unchanged. Dispatch CLI exposure remains pending.

## Delivery status (2026-12-17 continuation)

- Antigravity source adapter and workerbee route delivered; Carbon/Neon reviews returned, 18 adapter tests pass. Subscription OAuth is verified; account overage controls are not audited.
- Compact/extensive/reference renderer and private prompt audit delivered; default unchanged. Character-count comparisons are not total-token savings. Installed dispatch CLI exposure remains an optional extension, not implemented.
- Managed opt-in Freehand panel installed locally with reversible installer, metadata-only exact-session SESS accounting, quota fallback, daily cache cells, CPU/GPU preservation and live-model retention. Restarted visual acceptance remains operator-owned.
- OAI isolation refuses any discovered workspace/ancestor Codex config before reading a brief. This includes a user-home ancestor config; ordinary global Codex setups may therefore be unavailable through this conservative opt-in route. No claim of arbitrary project-config safety.
- Watch is parked: activity integration checklist entries are suspended, not pending launch.
- TypeSafe/Jev implementation stopped at the clarify gate: no chosen judgment/input/display contract or API/data/billing authorization. See specs/058-typesafe-statusline.
- Catalog-native multi-agent and ACP investigations remain explicitly unsupported capability research, not quietly enabled functionality.
