# statusline.d collector contract (frozen 2026-09-06)

CODEX 5H/7D percentages use the newest rollout `rate_limits.primary/secondary.used_percent`, not state_5.sqlite tokens. Window token cells (5H 1D 7D 28D) count only in-window tokens: usage rows from codex/openai backends and configured OpenAI model buckets, and per model the larger of that and the thread-store measurement (rollout `token_count` deltas per thread). Each cell's cost is priced from the same chosen source as its tokens, never from another. Thread lifetime totals (`threads.tokens_used`) stay the token source for ALL and SESS only; their cost uses the category method (running totals at each thread's last rollout event; no rollout: uncached input), the same as window cells and `pace.all_cost`. Percentages: rollout wins.

`collect_usage.py` (python3 stdlib only, no network, exit 0 always) writes
`~/.claude/statusline-cache/<session_id>.json` (per session, so concurrent sessions never overwrite each other; `statusline.sh` passes `--out`; files older than 7 days are pruned; without a session id the legacy `~/.claude/statusline-domi-cache.json` is used). Invoked by `statusline.sh` as
`timeout 5s python3 scripts/statusline.d/collect_usage.py --session-id ID --transcript PATH --session-start EPOCH`.
Skip the run when the cache file is < 60 s old AND its `session_id` matches.

## Inputs
- `config.json` (same dir): `subscriptions{claude,openai}` USD/month, `codex_config_toml` (default `~/.codex/config.toml`; empty string = no OpenAI pin),
  `openai_price_estimates` (merged over the built-in map, keyed by exact ids such as `gpt-5.6-sol`). `claude_models`, `openai_models` and `labels` in a config file are ignored: model rows are discovered, never configured (`DEFAULT_CONFIG.*_models` only pads a provider that has fewer than 4 ids).
  `prices_json` candidate paths, `usage_db` path, `codex_sessions_glob`.
- Claude transcript(s): `--transcript` file plus any `*.jsonl` under the sibling dir named after the session id
  (subagents). Rows: `.type=="assistant"`, `.message.model`, `.message.usage{input_tokens,output_tokens,
  cache_read_input_tokens,cache_creation_input_tokens}`. Dedupe on `.message.id`.
- `usage.db` table `usage(uid,ts,day,backend,model,input_tokens,output_tokens,cache_read,cache_write,reasoning)`.
  7d = `day >= date('now','localtime','-6 days')`. Session = `ts >= session_start` (ISO compare after converting epoch). Hook rows (`uid` `msg_hook_*`, native guest agents, stored under backend `claude`) count into a session only when their uid is in that session's transcript or subagent files; a row not yet written there is left out until it is. Such gpt-* ids are provider `openai`; ids only in `claude_models` (free models) stay `claude`.
- Codex thread store: `~/.codex/state_5.sqlite`, table `threads`. Per model and window the larger of two sources wins (usage.db rows vs threads); the winner supplies tokens and cost. Session assigns threads created since the Claude session start whose `cwd` is the session's project dir (`--project-dir`); other projects' threads are not this session. Windows: 5H = Codex reset-5h; 1D, 7D (-6 days), 28D (-27 days) start at local midnight, same as usage.db. A thread's in-window tokens = rollout (`threads.rollout_path`) `event_msg/token_count` `info.total_token_usage.total_tokens` at the last event <= now minus at the last event before window start; input (cached split out), cache read, output give the cost split. Rollout missing or without events: thread counts its `tokens_used` only if created inside the window (no split: priced as input), else 0 and one `gap <window> <model> threads=<n> tokens=<n>` line appended to config `gap_log` (default `~/.claude/statusline-domi.log`, only if that file exists). Corrupt rollout line: that thread is dropped. Rollouts with mtime before the 28D start are skipped. Render with `~`. When the newest known Codex 5H `resets_at` is at or before now, the window has ended: OpenAI 5H tokens and cost (models, `openai_h5`, `provider_windows.openai.h5`) are 0 and `codex.h5.resets_at` is null (renderer shows a dash). Gap log: at most one line per run, `gaps openai <n> threads <tokens> tokens`, only when it differs from the last logged value (kept in cache key `gap_logged`); detail in cache key `openai_gaps`.
- Codex limits: newest line across `~/.codex/sessions/**/*.jsonl` (check the 3 newest files by mtime) containing
  `"rate_limits"` with `"limit_id":"codex"` and non-null `primary`. `primary` → 5h, `secondary` → 7d.
  Skip `limit_id=="premium"` (windows null). Record the line's `timestamp` field as `observed_at`.
- Window verification (2026-09-06): Claude Code supplies `rate_limits.five_hour` and `rate_limits.seven_day` in the statusline payload. The renderer copies `used_percentage` and reset epochs; it does not recompute usage. Anthropic describes current 5-hour and weekly usage-limit windows. Codex rollout `token_count.rate_limits` supplies `primary.window_minutes=300` and `secondary.window_minutes=10080`; the collector copies those server percentages and reset epochs. Official OpenAI documentation confirms 5-hour and weekly Codex windows. It documents account detail in Codex Settings/UI, not a public percentage API. Local rollout values are authoritative observations, not transcript-token calculations.
- Prices: `models[<id>]` with `input/output/cache_read/cache_write` $/MTok; strip a trailing `-YYYYMMDD` before lookup. Resolution chain, first hit wins: exact id; family (same provider and name stem across versions, nearest priced version at or below the id's, else lowest priced above; stems fable opus sonnet haiku astra sol terra luna); `openai_price_estimates` map; else `cost: null`. An id is never dropped for lacking an entry. NEVER invent a price. tokens = i+o+cr+cw.
- OpenAI model cells mark estimated cost with `~`. These ChatGPT-plan IDs have no entries in the price file: cost comes from the family or `openai_price_estimates` step, applied to the cell's own category split. `~$0` means estimated incremental subscription spend, not a metered API equivalent.

## Output schema (all keys always present; unknown → null)
{
  "schema": 1, "session_id": str, "generated_at": epoch_int,
  "codex": {"h5": {"used_pct": num|null, "resets_at": epoch|null}, "d7": {...}, "observed_at": epoch|null},
  "model_pins": {"claude": id|null, "openai": id|null},   # current models used for the row-4 pin: Claude = `--current-claude-model` (harness `.model.id`, `[1m]` tag and 8-digit date dropped; must start with `claude-`), OpenAI = top-level `model = "..."` of `codex_config_toml` (before the first [table]); null = no pin
  "models": {  # exactly 4 Claude rows then 4 OpenAI rows. One row per EXACT model id (only a trailing 8-digit date suffix is dropped; claude-opus-5 and claude-opus-5-5 are separate rows, no version-merging aliases). Rows = top 4 ids per provider by `d28.tokens` desc, then `all.tokens` desc, then id; shown in the same order (28-day ranking replaces the 2026-11-09 all-time ruling). Claude candidates start with `claude-`. A pin that is not in the top 4 replaces row 4; a pin inside the top 4 keeps its rank. Candidates: usage.db rows (backend claude | codex,openai), state_5 threads with tokens, transcript models, the pins
    "<model_id>": {"label": str, "provider": "claude"|"openai",
                   "session": {"tokens": int|null, "tokens_noncache": int|null, "cost": num|null},   # null = source absent; tokens_noncache = input+output+cache write (Claude: transcript; OpenAI: usage db; null when the Codex thread store raised the total)
                   "h5": {"tokens": int|null, "cost": num|null},   # cost = price x the same 5H rows as tokens (OpenAI: chosen per-model pair); 0 when the window is known and empty; null when unpriced or the source is absent
                   "first_seen": epoch_int|null,    # earliest record of this exact id (date suffix folded): min of usage.db MIN(ts) over every row of the id whatever backend it was stored under, and threads MIN(created_at); null when no source
                   "pace": {"usd_per_day": num|null, "days": num|null, "hist_days": num|null, "all_cost": num|null, "source": "own"|"family"|null},   # baseline for pace colouring (dollars). history = now - first_seen in days. own when history >= 7: days = min(28, history) floor 1, usd_per_day = d28.cost / days, all_cost = the id's lifetime cost. Else family (provider + stem via parse_family, summed over EVERY family member, shown or not): days from the earliest family first_seen, usd_per_day = family d28 cost / days, all_cost = family lifetime cost. hist_days = uncapped history of the chosen source. No family and no own baseline: every field null. source null implies usd_per_day null. OpenAI all_cost uses the category method of d28.cost (running totals at each thread's last rollout event; no rollout -> uncached input); the ALL cell uses the same method, so `all.cost == pace.all_cost` for an own-source OpenAI model.
                   "d1": {"tokens": int|null, "cost": num|null},
                   "d7": {"tokens": int|null, "cost": num|null},
                   "d28": {"tokens": int|null, "cost": num|null},
                   "all": {"tokens": int|null, "cost": num|null}}    # 28-day "Mo" window, same sources/rules as d7; never < d7
  },
  "openai_total_d7": {"tokens": int, "requests": int},   # includes null-model codex rows
  "claude_d7": {"tokens": int, "cost": num|null},
  "claude_today": {"tokens": int, "cost": num|null},    # local calendar day, same day cutoff as usage.db
  "openai_today": {"tokens": int, "cost": num|null},    # local calendar day, same day cutoff as usage.db
  "free_top4_d7": [{"backend": str, "model": str, "tokens": int,     # gemini|mistral|openrouter; top 4 by all-time tokens (key name kept); tokens = 7D sum
                    "session": {"tokens": int, "cost": float|null, "equiv_cost": float|null},   # ts >= --session-start (fallback uid == session_id)
                    "d7": {"tokens": int, "cost": float|null, "equiv_cost": float|null},
                    "first_seen": epoch_int|null, "pace": {same shape as models[id].pace; dollars are equiv_cost}}],      # cost = metered (free tier -> 0/null); equiv_cost = Anthropic-API-equivalent at config.free_price_estimate tier (haiku), rendered with `~`
  "cum_use": {"tokens": int, "cost": num|null},           # ALL usage.db rows ever (max'd against state_5 all-time for the OpenAI share), priced at Anthropic API equivalents: direct price -> openai_price_estimates -> free_price_estimate -> cum_default_estimate (sonnet)
  "claude_all": {"tokens": int, "cost": num|null},        # all-time Claude rows, no time filter, same classification/cost model as claude_today/claude_h5
  "openai_gaps": {"threads": int, "tokens": int}|null,   # OpenAI threads with no usable rollout and activity in a window, and their lifetime tokens; null when the thread store is absent
  "gap_logged": {"threads": int, "tokens": int}|null,    # last value written to gap_log; collector state
  "openai_all": {"tokens": int, "cost": num|null},        # all-time OpenAI rows (incl. state_5 lifetime totals, larger of two sources like cum_use), same classification/cost model as openai_today/openai_h5
  "free_all": {"tokens": int, "equiv_cost": num|null},    # all-time free-backend rows (gemini|mistral|openrouter), Anthropic-API-equivalent cost like free_top4_d7's equiv_cost
  "free_windows": {"session": W, "today": W, "d28": W},   # W = {"tokens": int, "equiv_cost": num|null}; ALL free-backend rows (gemini|mistral|openrouter) in the window (session: ts >= --session-start, fallback uid == session_id; today: local day; d28: last 28 local days)
  "session_list_cost": num|null,                          # sum of models[*].session.cost (claude only)
  "sub_ratio_d7": {"claude": num|null, "openai": null},   # cost_d7 / (sub_usd * 7/30)
  "blended_usd_per_mtok_d7": {"claude": num|null, "openai": null},
  "history_days": {"claude": num|null, "openai": num|null, "free": num|null}   # days from the provider's earliest usage record to now (float, uncapped); null = no record. Renderer caps at 28 for pace baselines.
  "provider_windows": {"claude": PW, "openai": PW, "free": PW}   # PW = {"h5": T, "d1": T, "d7": T, "d28": T, "all": T}, T = {"tokens": int|null, "cost": num|null}. All of the provider's rows, every model including ones without a model cell (retired ids). Same sources and cost model as claude_h5/claude_today/claude_d7/claude_all, openai_h5/openai_today/openai_total_d7/openai_all, free_windows/free_all (free cost = equiv_cost). d1 = local today; d28 = last 28 local days. null = unknown.
}
Labels (`models[id].label`, derived from the id; the renderer derives the same string itself): `claude-<family>-<major>[-<minor>]` -> "Fable 5.1", "Opus 5.5", "Opus 5", "Sonnet 5", "Haiku 4.5";
`gpt-<version>[-<name>]` -> "GPT-6 Astra", "GPT-6.2 Astra" (each id keeps its own label and row; a superseded id such as `gpt-6-astra` stays labeled and takes the same Principal rung colour), "GPT-5.6 Sol", "GPT-5.6 Terra", "GPT-5.6 Luna". Any other id passes through (renderer cuts it to 13 columns).
Ranking key = (`d28.tokens` desc, `all.tokens` desc, id); a pin outside the top 4 takes row 4 and sorts by the same key (low pin last); ids with 28D 0 (retired) drop out unless pinned. Σ/$ rows stay provider totals.

## Renderer layout

`statusline.sh` draws a 6-row box: border `║`, four cells split by `│`, border `║`. Cells: left column, CLAUDE, OPENAI, OTHER (GEMINI in the session layout; see "Layout and sections" for other orders). Widths `19 43 43 <fnw+30>`; `fnw` = longest `fname` free-model label (cap 8), minimum 8 (13 for GEMINI): 148 columns by default. The top border carries the labels: `═ <session name> ` padded to 20 columns (`sess_name`, 14 columns max, default `STATUS`), then `═ CLAUDE `, `═ OPENAI `, `═ OTHER ` (or `═ GEMINI `; default titles, see "Layout and sections") each followed by the right-aligned window labels `SESS`, `5H`, `1D`, `7D`, `28D`, `ALL`. Bottom border `╚═╝` spans the same width. Narrow terminal: when `COLUMNS` is set and below the full box width, whole tables drop from the right (OTHER/GEMINI, then OPENAI, then CLAUDE) until the box fits; cells are never cut.

Left column (19 wide), one item per row; gauges are `sub2` cells (`<LBL> <5-cell bar>` with a value of up to 2 digits inside the bar, right-aligned, zero shows `0`, `--` when unknown):
- Row 1: `CLK` session time (`45s`, `23m`, `1h23m`, `13.7h`, `2d3h`) then `DSK` gauge (disk percent of `/System/Volumes/Data`).
- Row 2: `DIR` project name (5 columns max, middle-ellipsis) then `RAM` gauge (percent used).
- Row 3: `A1D` (Claude input cache-hit percent, local today, `cache_pct.claude`) in `CD`, 9 columns plus one space (value right-aligned in 5 columns by character, so a `—` keeps the width), then `CPU` gauge.
- Row 4: `O1D` (OpenAI cache-hit percent, `cache_pct.openai`) the same way, then `GPU` gauge. When the cache is stale and readable (`win_stale=1`, `cache_ok=1`), the row 4 cell shows `AGE <n><unit>` instead (cache age since `generated_at`, `<n>s`, `<n>m`, `<n>h` or `<n>d`, largest unit giving a whole number of at least 1), value in `CD`, same 10-column cell.
- Row 5: `TOK` (all-time tokens, `tok6`) then `EFF` gauge (effort level: bar 20/40/60/80/100 percent for low to max; inside text `LO ME HI XH MX`, else `--`).
- Row 6: `DOL` (all-time dollars) then `CTX` gauge (context percent of the auto-compact window. Claude Code 2.1.336 and later (payload `version`) already reports `context_window.used_percentage` that way, so it is shown as is. For an older, missing or unparseable version the renderer scales it from the context window to the auto-compact window: `modelSettings.<model-id>.autoCompactWindow` (what `/autocompact` writes; `auto` = no scaling), else top-level `autoCompactWindow`, else the context window).

Session layout (payload carries `_session`; `_freehand_session`, which the Freehand harness sends, is read when `_session` is absent. `_session` is set by the entry point `statusline.d/session_cache.py`, which finds `statusline.sh` one directory up, so a checkout and an installed copy both work; the operator's old path `~/.claude/scripts/statusline-freehand.py` is a thin shim that runs it):
- Left column 20 wide; gauges are 6 cells (`GAUGE_WIDTH=6`). Rows: 1 `WARM` + `DSK`, 2 `RISK` + `RAM`, 3 `LAST` + `CPU`, 4 `SESS` + `GPU` (`AGE` replaces `SESS` when the cache is stale), 5 `SAVE` + `EFF`, 6 `WRIT` + `CTX`. `WARM` = time left on the main session's prompt cache (5-minute or 1-hour lifetime from the latest cache write), `cold` once expired; `RISK` = the latest main call's whole prompt, written again after expiry (cyan up to 20k, magenta from 200k). Each metric is a 10-column cell: label 4, value right-aligned 4, one space.
- When a provider's 7D quota reads 100, its 5H cell shows a full `LOCK` bar with the 7D countdown. Gemini rows come from cache key `gemini_rows` (every Gemini family id and every `claude-*` id of backend `gemini`); `free_top4_d7` stays the top 4 free ids.
- Source `_session.cache`: Claude prompt-cache counts over the main transcript and every subagent transcript `<dir>/<session_id>/**/*.jsonl`; assistant rows only, message ids deduped across files, last usage line per id. `LAST` = cache read share of the latest main-transcript call; `SESS` = read / (input + read + write) over the session; `SAVE` = 1 - (input + 0.1 read + 1.25 five-minute write + 2 one-hour write) / (input + read + write), negative when writes have cost more than reads saved; `WRIT` = cache-write tokens.
- Colour: `LAST`, `SESS` by log miss rate, permille = clamp(500 + 250 log2(miss / 5%), 0, 1000). `SAVE` cyan from 80 percent up to magenta at 0 or below; `WRIT` by the uncached share (100 - hit) on the same log ramp.
- The wrapper sends no per-model values; SESS cells come from the collector cache like the classic layout. A non-empty `_session.models` (another producer) still overrides the cache session values.
- The 4th table is `GEMINI` (`antigravity_panel.py` projection). It holds what Antigravity served: the Gemini families and Claude models.
  - Rows: the top 4 by 28-day tokens, then all-time tokens, then id, among one candidate per Gemini family and one per Claude model. Effort variants are summed. Empty slots go to the unused families Neon, Carbon, Helium, Hydrogen, in that order. Argon takes a row only with real usage.
  - Names: family and version from the model id (`Neon 4`, `Carbon 4`); Helium ids carry no version (`Helium`), and an unused family has no id, so no version. Claude reads as in the CLAUDE table (`Opus 5.5`). A family shows its newest used version only; older versions are not merged into that row and stay in Σ and `~`.
  - Classification is by the backend that served the call, never by the model id: a `claude-*` row of backend `gemini` is left out of every CLAUDE cell, total, dollar figure and pace baseline, and a Claude row of backend `claude` is never shown here.
  - Σ and `~` rows: window cells, SESS included, from `gemini_windows` (every `backend = gemini` row, not only the four shown); the dollar row ends in `~` (Anthropic-equivalent estimate; a Claude model uses its own API price).
  - Name field: Antigravity's "Gemini Models" 5H and weekly quota from `~/.claude/statusline-antigravity-quota.json` (`agy usage --json`, polled at most once a minute). These bars, and `LOCK`, say nothing about the Claude models in the table: Claude answered through Antigravity while the Gemini quota was used up (seen 2026-12-20). The clock is the reset countdown while `resets_at` is in the future; a missing reset keeps the last percent; a window whose reset has passed is dropped with a null reset and the clock shows the observation age `~<n><unit>`. An observation older than 15 min renders dim.
  - What is recorded: calls of the agents-inc Antigravity adapter with `--record-status` (`gemini-4-*` ids only), and calls made through `scripts/agy_run.py --model <id> [--timeout S]` (prompt from stdin or `-p`; any model, so Helium and Claude appear too; it does not change what the adapter may call). A direct `agy` call is not recorded. The wrapper writes counts, model id, time and a unique id as `backend = gemini`, with the adapter's uid scheme, and records nothing when agy reports no usage. agy does not document whether `input_tokens` includes cache reads or `output_tokens` includes thinking: the wrapper settles it per call from `total_tokens` or from a part larger than its whole, otherwise counts both as included (totals may then be low) and says so on stderr. `ingest_usage.py --rebuild` drops these rows: agy has no source file to read them back from.
- Header: same session name as the classic layout (`sess_name`), never the folder name; other agents address the session by it.

Provider blocks, rows 1-6 of each:
- Name field: CLAUDE and OPENAI 13 columns, FREE `fnw` columns. Six window cells follow, 5 columns each, right-aligned: `SESS 5H 1D 7D 28D ALL`.
- Rows 1-4: four model rows. Name from the exact id (`Opus 5.5`, `GPT-5.6 Sol`; other ids pass through, 13 columns max; FREE uses `fname`), coloured by rung (`rung_color`). The model this session runs on is drawn in reverse video (CLAUDE and OPENAI only). Tokens: `tok` for SESS, 5H, 1D; `tokB` for 7D, 28D, ALL on CLAUDE and OPENAI; FREE uses `tok` in every column.
- Row 5, `Σ`: provider token totals. On CLAUDE and OPENAI the name field holds the 5H quota: a 5-cell bar (`lbar`, 5% steps) with `5H` inside, one space, the reset countdown (`lrst`, 5 columns, `—` when unknown), then ` Σ` at the right edge of the 13 columns. The bar label becomes `NN%5H` from 90 percent and `100%` at 100 or more. Percent and reset: CLAUDE from the payload `rate_limits.five_hour`, OAI from the Codex rollout (`codex.h5`). FREE has no quota: the name field is a right-aligned `Σ`.
- Row 6, dollar row: provider dollars, `cost` formatter without the leading `$`. Name field holds the 7D quota the same way (`7D` label, `lrst` with a 604800 s window) and ends with ` $` on CLAUDE, ` ~` on OAI (estimated pricing). FREE has the same row with a right-aligned `$` and no quota; its figures are Anthropic-API equivalents.
- Σ and dollar window cells: SESS is the sum of the four model rows. 5H, 1D, 7D, 28D, ALL are max(`provider_windows` value, sum of the four rows); a missing `provider_windows` value falls back to the row sum. 5H dollars come from the provider-level cache fields `claude_h5.cost` and `openai_h5.cost`; FREE sums its row 5H costs.
- Row source: CLAUDE = first 4 `claude*` ids of the cache `models`, OPENAI = first 4 other ids, FREE = first 4 of `free_top4_d7` (collector order, see `models` above). Without a cache the placeholder roster shows dashes.
- Free-model labels (`fname`): drop `vendor/` prefix, `:free` suffix, size tokens and noise words (`latest preview instruct free exp it`); numerals keep their digits without dots; words use the alias table or first letter plus up to 3 consonants; hard cut at 8.

**Color model.** Palette assigns colours to roles, not widgets.

| Role | Name | RGB | Use |
|---|---|---|---|
| Chrome | `CB` | 120,86,168 | Box borders (`╔═╗╚╝║`) |
| Chrome | `CS` | 84,78,104 | Interior separators (`│`) |
| Label + names | `CN` | 158,166,190 | Gauge labels, `Σ`, `$`, model names with no rung (the neutral color), neutral cells |
| Rung color, Principal | `CR1` | 130,245,205 (256: 195) | Model-row names: Fable, Astra |
| Rung color, Senior | `CR2` | 95,182,167 (256: 79) | Opus, Sol |
| Rung color, Associate | `CR3` | 77,151,148 (256: 73) | Sonnet, Terra |
| Rung color, Junior | `CR4` | 60,120,130 (256: 66) | Haiku, Luna |
| Name lightness | `CNM` / `CNC` / `CNO` | 245,245,253 / 199,199,207 / 158,158,166 | `DIR` value: `DomI` (bold, `CNM`), repo with `.domi-pin` (`CNC`), other (`CNO`) |
| Branch main/master | `CNM` bold | 245,245,253 | Branch name on `main`, `master` |
| Branch develop | `CNC` | 199,199,207 | Branch name on `develop`, `development`, `dev` |
| Branch other | `CN` | 158,166,190 | Any other branch or detached HEAD |
| Magnitude ramp | — | cyan 0,224,255 → magenta 255,102,214 (literals inside `ramp_c`) | Token/cost cells (below), percent bars (`level()` = pct×10 permille), gauges, countdowns, CLK, TPM |
| Zero/unknown | `CD` | 128,128,136 | No data, null values, empty cells, stale window cells |

Rung colors (D112, amends D107.9). The color of a model name follows its rung: four shades of green (the blue-green lightness scale `teal_color`), one per rung (Principal, Senior, Associate, Junior), brightest first and falling strictly, plus the neutral `CN` for a model with no rung. The scale stays off the cyan to magenta ramp. Text labels stay. This is presentation only and changes no routing.

| Rung | Color | Models |
|---|---|---|
| Principal | `CR1` brightest green | Fable, Astra, Gemini Neon |
| Senior | `CR2` green | Opus, Sol, Gemini Carbon |
| Associate | `CR3` green | Sonnet, Terra, Gemini Helium |
| Junior | `CR4` dimmest green | Haiku, Luna, Gemini Hydrogen, free models (OpenRouter free, Mistral, Gemini flash and lite, gpt-5.4-mini, DeepSeek and kin): bottom-rung |
| none | `CN` | Gemini Argon (enterprise only) and every other model |

Rung source: the Claude and Codex words mirror `MODEL_RUNG` in `skills/workerbee/scripts/dispatch_rungs.py`. Bash cannot import it without a fork per render, so `scripts/tests/test_statusline_colors.py` fails when the two differ. The Gemini and free-model words are display-only additions (D112 item 4) and are not in `MODEL_RUNG`. `rung_color` lowercases the name (ids become words), matches `sol` as a whole word and the rest as substrings, and takes the first match. A Claude model served through Antigravity takes the same color as in the CLAUDE table. `NO_COLOR` makes every rung color empty (the text label carries the meaning). 256 mode uses the fixed cube indices above, so neighbouring shades stay apart.

Branch colour: name only, by kind (table above). The git dirty and ahead counts are computed but not drawn.

**Token colour model.** One continuous ramp (cyan → magenta, `ramp_c`) serves every cell; only the input changes.

- Percent bars (`level()`): permille = percent × 10. Unchanged by the token bands. Missing or non-numeric input renders `CD`.
  - Unchanged by the 2026-11-15 rulings (item 13).
- Model cells in SESS, 5H, 1D, 7D, 28D (operator, 2026-11-15): colour = pace, "is this burning faster than normal". The number shown stays tokens; the colour input is API-equivalent dollars (about 96 percent of shown Opus tokens are cache reads).
  - Ratio `r` = cell cost / expected cost. Expected = `pace.usd_per_day` × window days, from the model's own 28-day rate (collector `pace` block: `usd_per_day`, `days`, `hist_days`, `all_cost`). FREE rows pace like any other row (`equiv_cost`, free `pace`).
  - Window hours: SESS = session duration, `CD` under 5 min (operator, 2026-11-18; was 30 min; constant `PACE_SESS_FLOOR_S` in `statusline.sh`); 5H = 5, cost from `h5.cost` (an ended window gives 0, so `CD`); 1D = hours since local midnight, floor 6; 7D = min(168, `days` × 24).
  - 28D cell: expected = `pace.all_cost` × 28 / `pace.hist_days`; neutral `CN` when `hist_days` ≤ 28.
  - Mapping: permille = clamp(500 + 250 × log2 r, 0, 1000). r ≤ 0.25 cyan (0,224,255), r = 1 mid (127,163,235), r ≥ 4 magenta (255,102,214).
  - Zero, null or missing pace or cost render `CD`. A cache without the pace fields still renders (all such cells `CD`). Stale-cache dimming (trust rules) still applies.
  - ALL column keeps log share of the column max across the 3 providers (`sharecols`); model-name colours and gauges are unchanged. No legend or glyph on screen.
- Σ token cells (operator, 2026-10-02, third pass): colour = pace against the provider's own history, log scale. Same rule as the dollar cells below, with tokens in place of dollars (Σ 28D cell is the baseline).
  - Same pace mapping and cost-weighted quantity as the model cells (range 250×, r ≤ 0.25 cyan, r ≥ 4 magenta); the shown number stays tokens.
- Σ and `$` values (operator, 2026-10-02, fourth pass): the 5H, 1D, 7D, 28D and ALL cells show the provider total from `provider_windows` (all models, retired ids included), not the sum of the model rows above. A Σ cell can therefore exceed its column's row sum, mostly in 28D and ALL. SESS stays the row sum. Each window cell shows max(provider total, row sum): a provider total covers every model, so a lower figure means a pricing-source gap (OAI `d28` cost comes from the usage db, its model rows from Codex threads). A missing `provider_windows` value falls back to the row sum. Why: the model rows cover only the 4 configured models per provider; most older use sat on retired ids, so a row-sum 28D baseline was about half the real one and every window read hot.
  - The fifth window label is `28D`, 28 calendar days. OpenAI 7D uses calendar days like Claude.
- Dollar cells (operator chose the Opus design, 2026-10-02): colour = pace, each provider against its own 28-day rate. `$` values are API-equivalent figures, not money paid (plans: Claude $100, ChatGPT Plus $20 a month), and OAI uses a different pricing method from ANT, so cross-provider `$` comparison is not meaningful. A ratio against the provider's own baseline has no units, so the pricing bias cancels.
  - Baseline: `d28` = that provider's 28D cell (the collector's 28-day window). `days` = min(28, `history_days[provider]`), floor 1. Expected for a window = `d28 × window_hours / (days × 24)`. Without `history_days`, `days` = 28. (Third pass: dividing by 28 when history is shorter made every window read hot.)
  - Window hours: 5H = 5. 7D = min(168, days × 24). 1D = hours since local midnight, floor 6. SESS = session duration (`cost.total_duration_ms`); a session under 5 min renders `CD` (operator, 2026-11-18; was 30 min; same `PACE_SESS_FLOOR_S`).
  - Ratio `r = value / expected`. permille = clamp(500 + 250 × log2 r, 0, 1000): r ≤ 0.25 cyan, r = 1 mid, r ≥ 4 magenta.
  - 28D cell (operator, 2026-10-02, fifth pass): pace against the lifetime rate. Expected = ALL × 28 / `history_days`; r = 28D / expected; same log mapping. When `history_days` ≤ 28 (or unknown), 28D is most of ALL: neutral `CN`.
  - ALL cell (operator, 2026-10-02, sixth pass): log share across the 3 providers' ALL values, the same mapping as model cells (max magenta, max/1000 or less cyan). Applies to Σ and `$` ALL alike; OpenAI `$` is priced by category like Claude (spec 043 T025a); price tables still differ, so the `$` comparison is rough. Zero or missing renders `CD`.
  - Noise floor (operator, 2026-10-02, fifth pass): only a zero, missing or non-numeric cell renders `CD`, or every cell of a provider whose `d28` is zero. No $1 / 1M-token cell floor; it greyed real low use (OAI 5H 498k against about 1.3M expected).
  - The OAI `$` row label is `~` (estimated pricing). Cells stay 5 wide; no per-cell marker.
- TPM (computed, not drawn since rows 3-4 became A1D/O1D; kept for a future cell): non-cache session tokens (`session.tokens_noncache`, input + output + cache write) per elapsed minute. Fixed bands: lo 2k, mid 20k, hi 200k. `—` when the session is untrusted.
- TOK (all-time tokens): neutral `CN` (operator, 2026-10-02). `CD` when the cache is unreadable.
- DOL (all-time cost): neutral `CN`. It sums three pricing methods and supports no decision.
- CLK (session length, operator 2026-10-02): hue ramp, log scale. permille = clamp(500 + 500 × log(s / 3600) / log 6, 0, 1000), s = session seconds: 10 min or less cyan, 1 h mid, 6 h or more magenta. Bold kept.
- Countdown text (`lrst`): ramp by elapsed fraction of its window (5H 18000 s, 7D 604800 s), clamped 0–1. Missing, zero, negative or non-numeric `resets_at` renders `—` in `CD`.
- Cost: cents below $0.50 (`$.01`, `$<.01`, `.40`); `—` for null, negative or non-numeric. Token text: `k`/`M` below 100M, `B` from 100M (switch points 9.95M and 9.95B round up).


**Trust rules.** Unknown is not zero.

Session counts (collector): transcript lines are deduped by message id, last line wins. `gpt-*` calls in this session's transcripts (Codex-run subagents, `msg_hook_*` ids) count toward the OpenAI SESS cells directly; the matching usage.db rows are skipped. All-time sums classify a free-backend row (`gemini mistral openrouter ollama`) as free even if its id was also logged under backend `claude`.

- `cache_ok=0` (cache unreadable): every figure renders `—`.
- `sess_ok=0` (payload `session_id` empty or different from the cache `session_id`, or cache older than 300 s): SESS and TPM render `—`, and session sums are `—`. Exception (spec 042 FR-030, operator ruling 2026-11-16 "Age in the left column"): with a readable cache that is stale, the TPM cell shows `AGE <n><unit>` (cache age) in `CD` instead of the dash, so a stored value is never taken for a live one; the AGE cell replaces row 4 (O1D, or SESS in the session layout); a fresh cache keeps O1D, an unreadable cache shows its dash, and no glyph, legend or width change is added.
- `win_stale=1` (cache older than 300 s): window cells render `CD`. No `~` prefix, so widths stay fixed.
- A model key absent from the cache renders `—`, not `0`. A sum with no known term renders `—`.

**Colour modes.** `NO_COLOR` (non-empty): no colour sequences; bars draw `█` full, `▒` edge, `░` track. `COLORTERM` set to anything except `truecolor`/`24bit`, or `STATUSLINE_COLORS=256`: 256-colour escapes (`38;5;n`). Otherwise truecolor (also when `COLORTERM` is unset). Box width is identical in every mode.

## Layout and sections

User file `~/.config/agents-inc/statusline.json` (path override: `AGENTS_INC_STATUSLINE_SECTIONS`). It is not the collector config: `AGENTS_INC_STATUSLINE_CONFIG` still names the collector's `config.json` replacement. `sections.py` reads and validates it; `agents-inc statusline set|show|list` and `sections.py set|layout|show|list|reset` write and show it. No file: no Python call from `statusline.sh`, and the output is byte for byte the default.

- `layout`: `session` or `classic`. Absent: session through `session_cache.py`, classic when `statusline.sh` runs alone (it has no cache metrics then). `classic` makes `session_cache.py` pass the payload through unchanged and `statusline.sh` ignore `_session` and `_freehand_session`.
- `sections`: 1 to 3 entries, drawn left to right after the left column. Built-ins: `anthropic` (CLAUDE), `openai` (OPENAI), `free` (OTHER, top 4 of `free_top4_d7`), `gemini` (GEMINI, the `antigravity_panel.py` projection and Antigravity quota described above). `free` and `gemini` fill the same data table, so a config shows one of them; the later one is skipped with a warning. Unknown, duplicate or malformed entries are skipped; no usable entry means the default. Default: `anthropic`, `openai`, then `gemini` when the payload has `_session` or `_freehand_session` (and `antigravity_panel.py` exists), else `free`. `gemini` without `antigravity_panel.py` draws the `free` table.
- `titles`: object mapping a built-in name to its header, for example `{"anthropic": "WORK"}`. Defaults: `anthropic` CLAUDE, `openai` OPENAI, `gemini` GEMINI, `free` OTHER. A header is printable ASCII, at most 10 characters; `sections.py` strips other characters and cuts longer text, an empty result keeps the default, and each case is a warning in `show`. The CLAUDE and OPENAI tables keep their width. A `free` or `gemini` name column grows to fit its header, so only a `free` header longer than 5 characters can widen the box. Set with `agents-inc statusline set --title SECTION=NAME` or `sections.py title SECTION NAME`.
- Custom entry: `{"title": "NAME", "command": ["argv", ...], "width": 30, "ttl_s": 60}`. Runs without a shell, stdin closed, 2 s timeout, at most once per `ttl_s` (cache `~/.cache/agents-inc/statusline-custom.json`; a failed or timed-out run keeps the last good lines). The first 6 stdout lines fill rows 1-6, printable ASCII only, cut to `width` (10-60). The header is `═ NAME ` padded with `═`. Custom cells never trip `STATUSLINE_STRICT`.
- Table widths: anthropic and openai 43, free and gemini `fnw+30`, custom its `width`. The narrow-terminal rule drops whole tables from the right in config order.
- Not ported from the sections prototype (agents-inc-statusline-sections): the `google`, `mistral` and `openrouter` per-backend tables and `google+free`. They need per-backend groups in the collector, which has since diverged; the GEMINI table covers the Antigravity models.

## All machines

Off until a usage hub is set (`usage_sync.py setup`); then the counts of every machine are one total. Design and setup: `docs/usage-hub.md`.

- `usage_sync.py sync` runs after `ingest_usage.py` in the background job (at most every 300 s), only when `~/.config/agents-inc/usage-hub.json` exists (`AGENTS_INC_USAGE_HUB_CONFIG` overrides the path). It is the only part of the status line that sends usage to a server. `collect_usage.py` still has no network access.
- Tables in `usage.db`: `codex_usage` (Codex rollouts as single calls, only for sending), `remote_usage` (every row of the other machines), `remote_rows` (what the collector reads: single rows for today and yesterday, older days summed), `sync_sent`, `sync_state`.
- Collector: a TEMP view `usage` joins local rows and `remote_rows`, so 5H, 1D, 7D, 28D, ALL, TOK and DOL cover all machines. SESS reads `main.usage` and stays local. OpenAI rows are not in the view: local OpenAI cells take the larger of two local sources, so remote OpenAI rows are added after that choice. A row id that exists locally is never taken from `remote_rows`.
- Cache key `fleet` (null = no hub): `{"machine": str, "synced_at": epoch|null, "error": str|null, "windows": {"d1"|"d7"|"d28"|"all": {"total", "new", "local", "cloud", "cloud_sessions", "other", "other_machines", "cache_read"}}}`. `new` = total without cache reads (d1 and d7 only, else null). `local` = total - cloud - other.
- Renderer: one line under the box, `ALL MACHINES  1D <total> (<new> new) = <machine> <local> + cloud <cloud> (<n> sessions)  7D ...  synced <age> ago`. Narrow terminal: session counts drop first, then 7D, then the split. Older than 30 min: the totals are dim, and `hub not reached` is added when the last sync failed. `fleet` null: no line, and the output is byte for byte the output without a hub.

## Install for other users

`agents-inc statusline install` copies `statusline.sh`, `statusline.d/` (package data `agents_inc._statusline`) and the price file into `~/.local/share/agents-inc/statusline/` (repo layout kept, so the collector finds `skills/codex-bridge/reference/prices.json` two levels up), then sets `statusLine` in `~/.claude/settings.json` to `python3 <copy>/scripts/statusline.d/session_cache.py`. It keeps a timestamped backup of settings.json and a receipt `~/.config/agents-inc/statusline-receipt.json` with the previous `statusLine`; every other key is kept. `agents-inc statusline remove` restores the previous value only when the current one is still the installed one. `agents-inc install` asks once on a TTY (default no). Needs `bash`, `jq`, `python3`.

## Open items

1. Free models run from the delegate pane are stored under backend `claude` and counted as Claude (free ALL is short by about 400k). Not approved by the operator; record only, do not implement.
2. Claude 5H ended-window fault: the collector computes the Claude 5H window start as `resets_at` minus 5 h without comparing `resets_at` with now, so a reset time already in the past keeps showing the ended window's figures. The OpenAI path was fixed in spec 043 (5H is 0 and the reset is null); the Claude path was not changed.
3. Stale quota percent: when the 5H reset time is in the past or null, the quota percent still shows the last value read for the ended window (seen 2026-11-16: Codex 69 percent with a null reset).
4. Antigravity usage that is not recorded (2026-12-20): direct `agy` calls (not through `scripts/agy_run.py` or the adapter) leave usage only in agy's own per-conversation store (`~/.gemini/antigravity-cli/conversations/*.db`, undocumented protobuf). No usage is estimated. The adapter's `antigravity_usage.record` also assumes that `input_tokens` includes cache reads and refuses a call where they are larger; not verified against agy.

## Gates
1. `bash -n` + `shellcheck -S warning` clean on any .sh touched. 2. `python3 -m pytest scripts/tests/test_collect_usage.py -q` all pass.
3. `bash scripts/tests/statusline_smoke.sh` → `smoke: N/N checks passed`. 4. `time bash scripts/statusline.sh < fixture` (warm cache): real < 0.40s in an unsandboxed terminal; inside the Claude Code sandbox the same render measures about 0.9s, so there the gate is "no slower than the recorded baseline plus 10 percent, timed the same way" (supervisor ruling 2026-11-15, spec 043). Also there: gate 1 is "no new shellcheck finding against a recorded baseline" (the renderer has existing findings), and gate 2 runs as `/opt/homebrew/bin/pytest` when `python3 -m pytest` has no pytest.
5. Missing usage.db / prices / codex sessions → nulls + exit 0, never a traceback.

## Operator rules (moved from machine AGENTS.md, 2026-11-07)

- `scripts/statusline.sh` is the only live status line (moved from DomI on 2026-10-11, operator instruction). `~/.claude/settings.json` runs `bash ~/Projects/agents-inc/scripts/statusline.sh`.
- Retired copies: `~/Projects/DomI/scripts/statusline.sh` and `~/.claude/statusline/vaporwave.sh` with its `.bak` copies. Do not edit them or point settings back at them. Do not create a second script.
- Verify every change yourself with the Gates above. Delegate reports of a working status line have been wrong before.
- Never drop the box border or the subtable separators.
- Measure width in terminal columns, not bytes or characters. Box-drawing glyphs are multi-byte; an emoji is one character but two columns.
- Errors go to `~/.claude/statusline-domi.log` when that file exists. `ingest_usage.py` feeds `~/.codex-bridge/usage.db` in the background on a time throttle and never blocks the render.
