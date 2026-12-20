# Read-only dispatch watch: first slice

From the repository, using Python 3.11 or later:

```bash
python3 -m agents_inc.install.freehand_watch --root .scratch/agents-inc-runs --port 8765
```

Open the printed loopback URL. Repeat `--root` for other dispatch run roots; roots contain immediate run directories, or can name one run directory directly. `--once` prints a table; `--json` prints allowlisted metadata without starting a server.

The clickable list refreshes every three seconds. Agent completion, verification outcome and acceptance are separate fields. Raw prompts, replies, reasoning and tool output are not read or served. Reads and inventory are bounded; symlinked paths are refused. No cancellation or other mutation endpoints exist. The web UI uses text nodes rather than interpolating run metadata into HTML.

## Current limits

This first slice inventories dispatch `run.json` records only. It does not yet record Freehand delegates, parse activity/usage events, or authenticate browser users. It binds only to loopback: do not expose or proxy it to a network. Do not place secrets in model/run identifier fields. Missing exit status is shown as unknown, not presumed running or stopped. There is no global run discovery, retained-content browsing, or native in-Freehand pane. There is no installed `agents-inc freehand watch` command yet; run the source module above.
