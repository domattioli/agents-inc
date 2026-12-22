# One token total for all machines

The status line counts one computer. This adds the others: Claude Code cloud sessions and any second computer.

## How it works

1. Each machine reads its own logs and makes one row per model call: a row id, the time, the backend, the model name and five counts (new input, output, cache read, cache write, reasoning).
2. It sends new rows to your hub: a Cloudflare Worker with one D1 table, in your own account.
3. Your computer fetches the rows of the other machines and keeps a copy. The status line reads only that copy, so it is as fast as before and still shows the last numbers offline.

```
ALL MACHINES  1D 412M (14.0M new) = MyMac 180M + cloud 232M   7D 2.10B (82.0M new) = MyMac 1.40B + cloud 700M  synced 2m ago
```

`new` is everything except cache reads. On a wide terminal each part also shows the number of cloud sessions.

The CLAUDE, OPENAI and OTHER tables also cover all machines. Only the `SESS` column stays with the session you are in.

## What is counted

| Source | Counted | How |
|---|---|---|
| Claude Code on your computer, subagents included | yes | its transcripts |
| Codex on your computer | yes | its thread store and rollouts |
| Calls that agents-inc delegates (Gemini, Mistral, OpenRouter, Antigravity through `agy_run.py`) | yes | the agents-inc usage log |
| Claude Code cloud sessions, subagents included | yes, with the `usage-sync` plugin | transcripts, sent after each turn and at most every 5 minutes inside a long turn |
| Codex inside a cloud session | yes, with the plugin | its rollouts, sent with the next Claude turn |
| A tool with its own counter (a CI job, a typed-answer API) | when it calls `usage_sync.py add` | one row per call |
| Claude Code's small side calls (titles, summaries of the screen) | no | they are not in a transcript |
| claude.ai chats, Cowork, the mobile app, ChatGPT chats | no | these apps give no token counts to the user |
| Claude Duet and other hosted agents that keep no transcript file | no | nothing on the machine to read |
| Direct `agy` calls | no | `agy` keeps its counts in an undocumented store |

Cloud sessions that ran before the plugin was added are not counted.

## No double counting

- The row id is the provider's message id (Claude) or the thread plus its running total (Codex). The hub and every computer keep one row per id.
- A resumed session, a subagent file that repeats a message, and a cloud session moved to your computer with `--teleport` all repeat ids, so they count once.
- A Codex fork starts with a copy of its parent. Those totals are recognised and skipped.
- OpenAI calls can sit in both the rollouts and the agents-inc log. A machine with rollouts sends only the rollouts.
- Cache reads are stored and shown apart from new input. They are most of the volume and cost about a tenth.

## Privacy and keys

- No prompt, reply, file name, path or repository name leaves a machine. The hub refuses a row with any other field, or with a model name that looks like text.
- A machine is known by its name, or in the cloud by its session id.
- Two keys. The send key can only add rows; cloud sessions use it. The read key stays on your computers. The hub stores only SHA-256 hashes of both.
- `setup` makes the keys on your computer and saves them in `~/.config/agents-inc/usage-hub.json`, readable only by you.
- In the cloud, the send key is a network secret: Anthropic's proxy adds it outside the session, so no command in the session can read it.

## Cost

Cloudflare's free plan allows 100,000 row writes and 5 million row reads a day (read 2026-12-22). One call costs two writes. A first send is capped at 20,000 calls per run and starts 28 days back. Over the limit the hub answers with an error, and the rows go out later.

## Set up

1. **Hub.** Create the database, put its id in a copy of `scripts/usage_hub/wrangler.toml`, load `schema.sql`, deploy:

   ```bash
   cd scripts/usage_hub
   npx wrangler d1 create usage-hub
   npx wrangler d1 execute usage-hub --remote --file schema.sql
   npx wrangler deploy
   ```

2. **Each computer.** Refresh the status line, then:

   ```bash
   python3 ~/.local/share/agents-inc/statusline/scripts/statusline.d/usage_sync.py setup --hub https://<your hub>
   ```

   It prints two hashes. Set them as `SEND_KEY_SHA256` and `READ_KEY_SHA256` on the hub. On a second computer, copy the config file instead, and change `machine`.

3. **Cloud environment** (claude.ai/code, environment menu, Edit):
   - Network secrets, Add secret: type Bearer, website = the hub's host, value = the send key (on a Mac, `setup` put it on the clipboard).
   - Environment variables: `AGENTS_INC_USAGE_HUB=https://<your hub>`.
4. **Plugin.** Run `python3 scripts/build_usage_plugin.py`, then at claude.ai/customize/plugins choose Add, Upload plugin, and pick `dist/usage-sync.zip`. Start a new cloud session.

Check with `usage_sync.py status`. `usage_sync.py report --days 7` prints the counts by model and place.

## Why this design

- **Hooks in a plugin, not in user settings:** a hosted cloud session does not run hooks from `~/.claude/settings.json`; it does load plugins from your claude.ai account.
- **Not OpenTelemetry:** Claude Code can export its token counts, but that export cannot carry a network secret, always includes your e-mail address, and covers Claude only.
- **One row per call, not daily sums:** sums cannot tell a repeated call from a new one.

## Undo

Delete `~/.config/agents-inc/usage-hub.json`, turn the plugin off, delete the Worker and the database. The status line then draws as before.
