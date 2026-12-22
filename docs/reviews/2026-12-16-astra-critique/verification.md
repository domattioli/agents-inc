# Verification of the critique, 2026-12-16

Claude Fable 5.2 checked the main code findings in [report.md](report.md) against commit `b6301dc`. The reviewer could not run any code, so the report rests on reading alone. [repro.py](repro.py) reproduces six findings offline, with no model calls and no network access:

```bash
python3 docs/reviews/2026-12-16-astra-critique/repro.py .
```

## Output

```text
## 1 gates without a sandbox
sandbox_available = False | gate_sandbox = unavailable | state = passed | rc = 0 | FAKE_TOKEN visible: True | outcome = ('green', None)
## 2 checkout supplies the checker
selected = checkout | planted code ran = True
## 3 cancel with a denied signal
printed: cancelled group 99999 | exit = 0 | killpg calls = 2
## 5 CODEX_HOME
catalog.cache_path() = /custom/codex/models_cache.json
runtime.real_codex_home() = ~/.codex
## 6 green without a review
_outcome parameters mentioning review: []
## 4 bridge with a blank output file
HTTP 200 {"response": "", "thread_id": null, "usage": null, "session_restarted": false}
```

The script also runs case 1 with a sandbox. That line is omitted here because the check ran inside another sandbox, where `sandbox-exec` cannot start.

## Limits

- Cases 1, 3 and 4 replace the sandbox probe, the signal call and the Codex process with stand-ins. They show what the code does under those conditions. They do not show how often the conditions occur.
- No run was made on Linux or Windows.
- The full test suite was not run.

## Differences from the report

- **Checkout scripts:** the report rates this high. It applies only when a dispatch runs inside a directory with the agents-inc layout, so medium is a better fit.
- **Cancellation:** macOS can return a permission error for a group whose processes have already exited. Some of these results may therefore be correct.
- **Wheel without mods:** the packaging configuration and a local 0.8.0 wheel confirm it. The current PyPI release was not checked. The operator considers the mod a work in progress, so no issue was filed.

## Issues filed

Code findings: #274 to #278. Design and adoption: #279 to #284.
