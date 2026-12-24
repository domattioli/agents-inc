"""Which API keys and tokens a worker process gets. By default none of the names below; the operator lists the ones to pass
in `worker_api_keys` in ~/.config/agents-inc/settings.json. There is no environment switch."""
from __future__ import annotations
import difflib, json, os, re, sys
from pathlib import Path
from typing import Mapping

# A worker can get only its own vendor's names. Add a (vendor, name) pair to withhold another one.
VENDOR_KEYS = (("claude", "ANTHROPIC_API_KEY"), ("claude", "ANTHROPIC_AUTH_TOKEN"),
               ("codex", "OPENAI_API_KEY"), ("codex", "CODEX_API_KEY"))
BASE_URL = {"claude": "ANTHROPIC_BASE_URL", "codex": "OPENAI_BASE_URL"}
WITHHELD = frozenset(name for _, name in VENDOR_KEYS)
SETTING = "worker_api_keys"
NOTE = "WB_API_KEY_NOT_PASSED"


class Command(list):
    """A worker argv that names its vendor. The adapter that builds it knows the vendor; a program name does not."""
    def __init__(self, vendor: str | None, argv):
        super().__init__(argv)
        self.vendor = vendor


def _settings() -> tuple:
    """(the settings object, None) or (None, why it cannot be used). No settings file is ({}, None)."""
    path = Path(os.path.expanduser("~")) / ".config" / "agents-inc" / "settings.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}, None
    except (OSError, ValueError, RecursionError):  # ValueError covers bad JSON and text that is not UTF-8
        value = None
    if not isinstance(value, dict):
        return None, "settings.json cannot be read as a JSON object"
    return value, None


def listed() -> frozenset:
    """Names the setting passes on. A missing or unusable settings file or value passes nothing."""
    value = (_settings()[0] or {}).get(SETTING)
    if not isinstance(value, list):
        return frozenset()
    return frozenset(item for item in value if isinstance(item, str)) & WITHHELD


def problems() -> list:
    """What is wrong with the setting, one short line each. A wrong list entry is given by its position. Its
    text is repeated only when it is a near miss of a known name, because it could be a pasted key."""
    data, why = _settings()
    if why:
        return [why]
    found = [f"unknown setting {key}; did you mean {SETTING}?" for key in data
             if key != SETTING and difflib.get_close_matches(key.lower(), [SETTING], 1, 0.8)]
    value = data.get(SETTING, [])
    if not isinstance(value, list):
        return found + [f"{SETTING} must be a JSON list of names"]
    for position, item in enumerate(value, 1):
        if item in WITHHELD if isinstance(item, str) else False:
            continue
        shaped = isinstance(item, str) and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", item)
        shown = f" ({item})" if shaped and difflib.get_close_matches(item, list(WITHHELD), 1, 0.85) else ""
        kind = "a name it can pass" if shaped else "a variable name"
        found.append(f"{SETTING} entry {position}{shown} is not {kind}")
    return found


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


def blocked(vendor: str | None, base: Mapping | None = None) -> list:
    """Names that stop the worker from starting: its base URL is set and it would get none of the names that are
    set, so its subscription login would go to that address."""
    base = os.environ if base is None else base
    names = withheld(vendor, base)
    passed = env_for(vendor, base)
    if names and base.get(BASE_URL[vendor]) and not any(passed.get(n) for v, n in VENDOR_KEYS if v == vendor):
        return names
    return []


def note(names: list) -> str:
    """One line for a failed worker. It names the variables and never holds a value. It stays short so that
    the worker's own message still fits in a clipped detail."""
    line = (f"{NOTE}: {', '.join(names)} withheld from workers; with no other login, list it in {SETTING} "
            "(~/.config/agents-inc/settings.json)")
    return "; ".join([line, *problems()])


def blocked_message(vendor: str, names: list) -> str:
    """What a worker that is not started says."""
    url = BASE_URL[vendor]
    line = (f"{NOTE}: {', '.join(names)} withheld from workers. Not started: {url} is set, so the subscription login "
            f"would go to that address. To use that address with your key, list the name in {SETTING} "
            f"(~/.config/agents-inc/settings.json). To use the subscription, unset {url}.")
    return "; ".join([line, *problems()])


# Words that a CLI uses when it has no usable sign-in.
_SIGN_IN = re.compile(r"not logged in|/login|log ?in|sign.?in|unauthori[sz]ed|\b401\b|authenticat|api.?key|credential|"
                      r"WB_CODEX_AUTH", re.I)


def add_note(stderr: str, line: str = "", reply: str = "") -> str:
    """stderr with the note line. A status line shows only the first line, so the note leads when the failure reads
    like a missing sign-in, or says nothing else. Without `line`, a note that stderr already holds is placed."""
    kept = []
    for each in (stderr or "").splitlines():
        if each.startswith(NOTE):
            line = line or each
        else:
            kept.append(each)
    if not line:
        return stderr
    rest = "\n".join(kept).strip("\n")
    if not rest.strip():
        return f"{line}\n"
    lead = "Not started:" in line or _SIGN_IN.search(f"{rest}\n{reply}")  # a refused start has no other reason
    return f"{line}\n{rest}\n" if lead else f"{rest}\n{line}\n"


def main(argv: list) -> int:
    """For shell scripts, which run this file by path. `drop VENDOR` prints the names to unset before the worker,
    or exits 126 when the worker must not start. `why VENDOR` prints the note for a failed worker. No values."""
    mode, vendor = argv
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(newline="\n")  # Windows would print CRLF, and a shell cannot unset "NAME\r"
    vendor = vendor if vendor in BASE_URL else None
    if mode == "why":
        names = withheld(vendor) if vendor else []
        if names:
            print(note(names))
        return 0
    stop = blocked(vendor) if vendor else []
    if stop:
        print(blocked_message(vendor, stop), file=sys.stderr)
        return 126
    env = env_for(vendor)
    for name in sorted(WITHHELD):
        if name in os.environ and name not in env:
            print(name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
