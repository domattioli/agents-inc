#!/usr/bin/env python3
"""Find external phase skills without copying them into the installation."""
import os
import sys
from pathlib import Path

PHASES = {
    "constitution": "constitution", "specify": "specify", "clarify": "clarify",
    "plan": "plan", "tasks": "tasks", "tasks-to-issues": "taskstoissues",
    "split": "split", "checklist": "checklist", "analyze": "analyze",
    "implement": "implement", "commit": "git-commit",
}


def resolve(phase, home=None):
    suffix = PHASES.get(phase)
    if suffix is None:
        return None
    name = "speckit-" + suffix
    home = Path(home) if home else Path.home()
    roots = [Path(p).expanduser() for p in os.environ.get("SPECKIT_SKILL_ROOTS", "").split(os.pathsep) if p]
    roots += [Path(__file__).resolve().parents[2], home / ".agents/skills", home / ".codex/skills", home / ".claude/skills"]
    for root in roots:
        candidate = root / name / "SKILL.md"
        if candidate.is_file():
            return candidate
    cache = home / ".claude/plugins/cache"
    for candidate in sorted(cache.glob("*/*/*/skills/" + name + "/SKILL.md")):
        if candidate.is_file():
            return candidate
    return None


if __name__ == "__main__":
    found = resolve(sys.argv[1]) if len(sys.argv) == 2 else None
    if found:
        print(found)
    sys.exit(0 if found else 1)
