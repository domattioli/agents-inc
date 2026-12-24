# Contributing

## Develop and test in docker

Use the docker images so your results match CI and your host stays clean.

1. Build the CI image from `docker/Dockerfile.ci` and tag it `agents-inc-ci`. Use `docker/Dockerfile.dev` for an interactive shell.
2. Run the full suite:

```bash
docker run --rm --network none -v "$PWD:/src:ro" agents-inc-ci bash -c 'cp -r /src ~/w && cd ~/w && python3 -m unittest discover -s tests -p "test_*.py"'
```

3. Run the stress check:

```bash
docker run --rm --network none -v "$PWD:/src:ro" -v "$PWD/docker/stress_check.sh:/stress.sh:ro" agents-inc-ci bash /stress.sh
```

A fix must work with no setup beyond `agents-inc install`. Without docker, run `env -u SANDBOX_RUNTIME python3 -m unittest discover -s tests -p 'test_*.py'` on Python 3.11 or later. Unset `SANDBOX_RUNTIME` so the sandbox probe tests see a normal terminal.

## Test the mods

The tests of the Claude Code mods in `mods/` are not part of the Python suite. They run inside the Claude Code CLI. Before a pull request that touches `mods/`, run both commands for the mod you changed:

```bash
claude plugin validate mods/agents-inc
claude plugin test mods/agents-inc
```

Do the same with `mods/delegate-pane`. The commands need no login, no network and no model call. The workflow `.github/workflows/mods.yml` runs them for both mods on every pull request, with the CLI version set there in `CLAUDE_CODE_VERSION`. Your own CLI can be newer: if a test fails only for you, install that version and try again. Raise the version in a pull request of its own.

A mod's code runs without Node: there is no `Buffer` and no `process`. The web APIs, such as `TextEncoder`, are there.

## Edit the checker scripts

Dispatch loads the checker scripts that `agents-inc install` put in place. It uses a checkout's copy only when you ask for it. Run the direct CLI call from the checkout, with the variable set:

```bash
AGENTS_INC_CHECKOUT_SCRIPTS=1 agents-inc dispatch --slots slots.json --model sonnet --dry-run
```

A dry run prints one line on stderr that a checkout was used, and records `scripts_source: checkout` in `run.json`. A real run also shows `lint=checkout` on the outcome line. Delegates, broker Workers and the MCP server never use the variable. A process that runs with your shell can still set it. That is a residual risk.

## Codex profile

`CODEX_HOME` is not supported. agents-inc reads the Codex profile at `~/.codex`, and `agents-inc doctor` warns when `CODEX_HOME` is set. The codex CLI still follows `CODEX_HOME` when `bridge.py` or `codex_agent_mcp.py` starts it.

## Clear the scratch directory

Run `python3 scripts/clear_scratch.py` for the pre-checks and a dry-run manifest. Nothing is deleted until you rerun it with `--delete`. See [RELEASING.md](RELEASING.md) for the keep-list.

## Path overrides

Each per-user default location has one environment override. The override is a file path; `~` expands. Set it before you start the tool. Defaults stay as listed (D99).

| Default | Override | Used by |
|---|---|---|
| Key store `~/.config/workerbees/.env` | `AGENTS_INC_KEY_STORE` | `agents_inc/keys.py`, `agents_inc/install/native_http.py` |
| Shared env file `~/Projects/.env` | `AGENTS_INC_PROJECTS_ENV` | the same two modules and `skills/codex-bridge/scripts/gask.sh`, `mask.sh`, `oask.sh` |
| Statusline config `scripts/statusline.d/config.json` | `AGENTS_INC_STATUSLINE_CONFIG` (the `--config` flag wins) | `scripts/statusline.d/collect_usage.py` |
| DelegateAgent reply files `~/.local/state/agents-inc/delegate-replies` | `AGENTS_INC_REPLY_DIR` | `skills/codex-bridge/mcp/codex_agent_mcp.py` |

Tests for the overrides use temporary files and never read a real key file: `tests/test_path_overrides.py`. Statusline details: [scripts/statusline.d/SPEC.md](../scripts/statusline.d/SPEC.md).

## Demo, submit, and bridge commands

Run the local demo without provider keys:

```bash
PYTHONPATH=. python3 tools/governance_demo.py --fake
```

Submit a Codex job after provider setup:

```bash
skills/codex-bridge/scripts/agent.sh submit --backend codex --wait "your prompt"
```

Run the HTTP bridge:

```bash
export CODEX_BRIDGE_TOKEN=$(openssl rand -hex 32)
python3 bridge.py --port 8787
```

## Pull requests

Work on a feature branch. Open the PR against `development`. Never push to `main` or force-push.
