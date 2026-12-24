# agents_inc/adapters/claude.py
"""Claude Code stdin worker: logged-in -p, tool-free. --bare is excluded: it disables OAuth (probe 2026-09-05)."""
from ..worker_keys import Command

DISALLOWED = ["Bash","PowerShell","Read","Edit","Write","Glob","Grep","Task",
              "AskUserQuestion","TodoWrite","WebFetch","WebSearch","NotebookEdit"]

def build_cmd(model: str) -> list[str]:
    return Command("claude", ["claude", "-p", "--model", model, "--setting-sources", "", "--strict-mcp-config",
                              "--disallowedTools", *DISALLOWED, "--"])
