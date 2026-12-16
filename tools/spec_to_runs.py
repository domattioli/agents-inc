"""Turn a speckit tasks.md into dispatch-shaped run directories, so tools/jev_route_replay.py can ask Jev about them.

Old specs ran before dispatch kept run directories, so there is nothing to replay. This rebuilds one record per
task: run.json (model = the ceiling, default opus, the Lead default) and slots.json (TASK = the task's text,
FILES_IN_SCOPE = paths the task names). No usage.json: the old runs recorded no tokens, so the replay reports
Jev's rung per task and no price.

  python3 tools/spec_to_runs.py <spec-dir-or-tasks.md> --out <dir> [--model opus]
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

TASK = re.compile(r"^\s*- \[[ xX]\] \*{0,2}(T\d+[a-z]?)\*{0,2}\s+(.*)$")
PATHS = re.compile(r"`([^`\s]+/[^`\s]*|[\w.-]+\.(?:md|py|sh|json|ts|yml|yaml|toml))`")


def tasks(text: str) -> list[tuple[str, str]]:
    """(id, body) per checkbox task; the body runs until the next task or heading."""
    out, cur = [], None
    for line in text.splitlines():
        m = TASK.match(line)
        if m:
            cur = [m.group(1), [m.group(2)]]
            out.append(cur)
        elif cur is not None and (line.startswith("#") or line.strip() == "---"):
            cur = None
        elif cur is not None:
            cur[1].append(line)
    return [(tid, "\n".join(body).strip()) for tid, body in out]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("spec", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", default="opus")
    a = ap.parse_args()
    path = a.spec / "tasks.md" if a.spec.is_dir() else a.spec
    spec = path.parent.name
    found = tasks(path.read_text(encoding="utf-8"))
    for tid, body in found:
        d = a.out / f"{spec}-{tid}"
        d.mkdir(parents=True, exist_ok=True)
        files = sorted(set(PATHS.findall(body)))
        (d / "run.json").write_text(json.dumps({"run_id": d.name, "model": a.model, "effort": None,
                                                "outcome": None, "source": f"{spec}/tasks.md#{tid}"}, indent=1))
        (d / "slots.json").write_text(json.dumps({"TASK": body, "FILES_IN_SCOPE": "\n".join(files)}, indent=1))
    print(f"{len(found)} tasks from {path} -> {a.out}")


if __name__ == "__main__":
    main()
