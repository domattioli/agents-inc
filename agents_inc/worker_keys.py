"""Which API keys and tokens a worker process gets. By default none of the names below; the operator lists the ones to pass
in `worker_api_keys` in ~/.config/agents-inc/settings.json. There is no environment switch."""
from __future__ import annotations
import json, os
from pathlib import Path
from typing import Mapping

# A worker can get only its own vendor's names. Add a (vendor, name) pair to withhold another one.
VENDOR_KEYS = (("claude", "ANTHROPIC_API_KEY"), ("claude", "ANTHROPIC_AUTH_TOKEN"),
               ("codex", "OPENAI_API_KEY"), ("codex", "CODEX_API_KEY"))
WITHHELD = frozenset(name for _, name in VENDOR_KEYS)
SETTING = "worker_api_keys"
NOTE = "WB_API_KEY_NOT_PASSED"


def listed() -> frozenset:
    """Names the setting passes on. A missing or unusable settings file or value passes nothing."""
    path = Path(os.path.expanduser("~")) / ".config" / "agents-inc" / "settings.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))[SETTING]
    except (OSError, ValueError, KeyError, TypeError):  # ValueError covers bad JSON and text that is not UTF-8
        return frozenset()
    if not isinstance(value, list):
        return frozenset()
    return frozenset(item for item in value if isinstance(item, str)) & WITHHELD


def vendor_of(cmd: list) -> str | None:
    """The vendor of a worker command, from the program name; None for any other program."""
    name = Path(cmd[0]).stem.lower() if cmd else ""
    return next((vendor for vendor, _ in VENDOR_KEYS if vendor == name), None)


def env_for(vendor: str | None, base: Mapping | None = None) -> dict:
    """A copy of base without the withheld names, except the vendor's own names that the setting lists."""
    base = os.environ if base is None else base
    keep = {name for v, name in VENDOR_KEYS if v == vendor} & listed()
    return {k: v for k, v in base.items() if k not in WITHHELD or k in keep}


def withheld(vendor: str | None, base: Mapping | None = None) -> list:
    """Names of the vendor's keys that are set in base and not passed on."""
    base = os.environ if base is None else base
    passed = listed()
    return [name for v, name in VENDOR_KEYS if v == vendor and base.get(name) and name not in passed]


def note(names: list) -> str:
    """One line for a failed worker. It names the variables and never holds a value. It stays short so that
    the worker's own message still fits in a clipped detail."""
    return (f"{NOTE}: {', '.join(names)} withheld from workers; with no other login, list it in {SETTING} "
            "(~/.config/agents-inc/settings.json)")
