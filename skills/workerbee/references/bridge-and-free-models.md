# workerbee: the bridge programs and the free models

Load this file before you run a program under `skills/codex-bridge/scripts/` or pick a free model by hand. It replaces the old `codex-bridge` skill (D114). The programs did not move.

## Where the programs are

| You work in | Path |
|---|---|
| An installed agents-inc | `~/.local/share/agents-inc/current/skills/codex-bridge/scripts/` |
| An agents-inc checkout | `skills/codex-bridge/scripts/` |
| A cloud session that has only the skills plugin | Not there. The plugin holds text, not these programs. Use the host's own agents, or clone agents-inc |

The commands below use the checkout path.

## Which way to call a model

1. First choice: `agents-inc run` or `agents-inc dispatch`, or the `DelegateAgent` tool for a Codex model. Claude's own `Agent` tool cannot select astra, sol, terra or luna by name. It can only start one of them as a guest agent type that agents-inc has registered.
2. `agent.sh`, when you need a job number, a saved reply, or a mandate session.
3. `gask.sh` (Gemini), `mask.sh` (Mistral) or `oask.sh` (OpenRouter, free models only) for one call without a job record.
4. The Codex bridge, only from a checkout: `bridge.py` is not in an installed release. No supported route needs it, except `agent.sh --backend codex`.

Every prompt goes to the model's provider. A free provider may log it. Send no secrets, and follow the data rule of the workspace.

## Job runner: `agent.sh`

It wraps `ask.sh`, `gask.sh` and `mask.sh`. It gives each call a number, keeps the output, and reports the result to `route.sh`.

```bash
A=skills/codex-bridge/scripts/agent.sh
id=$($A submit --backend gemini "summarize these errors")   # returns the job number at once
$A wait "$id"; $A result "$id"                              # result --stderr | --json for the rest
$A submit --class review "review the parser"                # route.sh picks the provider
id=$($A submit --backend mistral --agent "research X")
$A follow-up "$id" --wait "compare the top two"
$A verify "$id" --verdict verified                          # or needs-review
```

- `--retries 1` to `3` repeats only failures that `route.sh` calls transient.
- Only Codex jobs and Mistral jobs made with `--agent` accept `follow-up`. Gemini keeps no history.
- With `CODEX_BRIDGE_MODE=ultra` the runner refuses Anthropic models and never changes to another provider by itself.
- Jobs are stored in `~/.codex-bridge/agents`. Set `CODEX_BRIDGE_AGENT_STATE_DIR` to use another folder.

### Mandate sessions

A Codex role can continue its own session inside one mandate, so you do not brief it again. Full text: `specs/010-persistent-exec-session/`.

```bash
$A submit --backend codex --model gpt-6.3-astra --mandate run-123 --role executive --wait "brief"
$A submit --backend codex --model gpt-6.3-astra --mandate run-123 --role executive --wait "next question"
$A mandate list                                    # warns about a mandate that is open for more than 7 days
$A mandate show run-123
$A mandate close run-123 --by lead --reason "done" # --by takes ceo or lead
```

`--mandate` and `--role` always go together. `--fresh` drops the stored session and starts a new one. `--force` overrides code 7, and code 10 on `mandate close`. `follow-up` takes none of these flags.

| Exit code | Meaning | What to do |
|---|---|---|
| 2 | Wrong use, for example `--by` with another name, or a state folder inside the repository | Correct the command |
| 7 | The same role is already running, or the model differs from the stored one | Wait, or add `--force` |
| 8 | The mandate is closed | Open a new mandate |
| 9 | The stored session could not be resumed | Repeat with `--fresh` |
| 10 | `mandate close` while a role is still running | Wait, or add `--force` |

## Free models

- `mask.sh --tier cheap|code|deep "…"` is one plain answer. `mask.sh --agent "…"` uses the stored Mistral agent, which can search the web and run code. It took about 26 seconds per call, so use it for research and not for quick edits. It continues its last conversation until you pass `--reset`. The agent number comes from `~/.config/devstral/agent_id` or `MISTRAL_AGENT_ID`.
- Look at past failures before you pick a model: `PYTHONPATH=. python3 -m agents_inc.free_health rate-limits` lists the models that were refused most often (error 429, and 503 counts too). Ollama calls are not in this list.
- The current pause per provider is in `~/.codex-bridge/backend-health.json`. The last full test of the free models is in `docs/BENCH.md`, "Free-model probe".
- `agents-inc dispatch` with a free model: the author of the slots writes `CLASSIFICATION` as `public` or `internal`. Do not rely on the default. A gate reads the saved reply through the token `{report}`. A run without a gate ends as `unverified`. A free run has no tools and cannot be resumed (D75).

| Call | Time limit | Default |
|---|---|---|
| Gemini, connect / whole request | `GASK_CONNECT_TIMEOUT` / `GASK_TIMEOUT` | 10 / 900 seconds |
| Mistral, plain / agent | `MASK_TIMEOUT` / `MASK_AGENT_TIMEOUT` | 180 / 900 seconds |
| OpenRouter, connect / whole request | `OASK_CONNECT_TIMEOUT` / `OASK_TIMEOUT` | 10 / 180 seconds |

`gask.sh` adds a "do not train on this" statement to the end of each prompt. `CODEX_BRIDGE_OPTOUT=0` turns it off for one call. The other programs do not add it. It is only text in the prompt: the provider's terms and your account settings decide what happens to the data.

## Codex bridge (checkout only)

A local server that keeps one Codex conversation open.

| Command | What it does |
|---|---|
| `up.sh --workdir DIR` | Starts it on port 8787, and does nothing if it already runs. Other options: `--port`, `--timeout` (300 seconds), `--sandbox` (`workspace-write`), `--model`, `--tunnel`, `--force`. Without `--workdir` it uses the current folder. A running tunnel is kept, or stopped when the port changes |
| `ask.sh "prompt"` | Sends one prompt, or text from standard input, to the shared conversation. `--reset` clears that conversation. `--fresh` and `--thread ID` leave it alone. Use only one of the two. `--raw` prints JSON |
| `status.sh` | Exit 0 when healthy, else 1 |
| `down.sh` | Stops the server and the tunnel. Exit 1 and keeps the record when it cannot verify or stop one of them |

- "codex CLI not found on PATH" can also mean that the `--workdir` folder no longer exists. Restart with a folder that exists.
- Reset when you change the task. The whole conversation is sent again with each prompt.
- It uses the ChatGPT subscription, so its rate limits apply.
- `~/.codex-bridge/token` lets its holder run commands through the bridge. Keep it private, like an SSH key, and never commit it. `--tunnel` puts the bridge on the public internet.

## When the host refuses a dispatch

Claude Code has refused a dispatch of a Principal model with automatic approval where the same dispatch of a smaller model passed. Do not repeat the call. Show the refusal to the operator and ask for approval (issue #8).
