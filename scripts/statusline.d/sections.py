#!/usr/bin/env python3
"""Status line layout and sections: the user file, its validation, and a small CLI.

The status line draws a left column plus up to three tables ("slots"). The user file
~/.config/agents-inc/statusline.json (AGENTS_INC_STATUSLINE_SECTIONS overrides the path; the
collector's own AGENTS_INC_STATUSLINE_CONFIG is a different file) holds three optional keys:

    {"layout": "session", "sections": ["anthropic", "openai", "gemini"], "titles": {"anthropic": "WORK"}}

layout: "session" (cache metrics in the left column; needs the session_cache.py entry point) or
"classic" (session clock, directory and cache percentages). Absent: session through
session_cache.py, classic when statusline.sh runs alone.

sections: 1 to 3 entries, each a built-in name or a custom object
{"title": "NAME", "command": ["argv", ...], "width": 30, "ttl_s": 60}. Absent: anthropic,
openai, then gemini (session with the Gemini panel) or free. free and gemini fill the same
table, so one config shows at most one of them.

titles: table headers per built-in section, printable ASCII, at most 10 characters. Defaults:
CLAUDE, OPENAI, GEMINI and OTHER (free). A custom section carries its own "title".

This file belongs to the user. A custom command runs with the user's rights, without a shell,
with a 2 s timeout; its first 6 output lines fill the table. Only a user edit can set one.

Usage: sections.py list | show | set <a> [<b> [<c>]] | layout <session|classic>
       | title <section> [NAME] (no NAME restores the default) | reset
Internal: sections.py shell (lines for statusline.sh). Python 3 standard library only.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time

BUILTINS = ("anthropic", "openai", "free", "gemini")
LAYOUTS = ("session", "classic")
TITLES = {"anthropic": "CLAUDE", "openai": "OPENAI", "gemini": "GEMINI", "free": "OTHER"}  # default headers
TITLE_MAX = 10  # the 13-column name field of a table header, less "═ " and one space
DESCRIPTIONS = {
    "anthropic": "Claude models, 5H and 7D plan limits (header CLAUDE)",
    "openai": "Codex / GPT models, 5H and 7D plan limits (header OPENAI)",
    "free": "top free-backend models from the usage DB (header OTHER)",
    "gemini": "Antigravity models (Gemini families and Claude) with the Gemini 5H/7D quota (header GEMINI)",
}
SHARED_TABLE = ("free", "gemini")  # one data table: a config shows at most one of these
WIDTH_MIN, WIDTH_MAX, WIDTH_DEFAULT = 10, 60, 30
TTL_DEFAULT = 60
TIMEOUT_S = 2
MAX_SLOTS = 3
CUSTOM_LINES = 6
MAX_OUTPUT = 65536  # bytes read from a custom command; the rest is dropped
# Whole terminal escapes (CSI, OSC, two-byte ESC x), so "\x1b[31m" leaves nothing behind, not "[31m".
ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)?|[@-Z\\-_])")


def config_path():
    env = os.environ.get("AGENTS_INC_STATUSLINE_SECTIONS", "").strip()
    if env:
        return os.path.expanduser(env)
    return os.path.join(os.path.expanduser("~"), ".config", "agents-inc", "statusline.json")


def custom_cache_path():
    return os.path.join(os.path.expanduser("~"), ".cache", "agents-inc", "statusline-custom.json")


def _printable(text):
    return "".join(ch for ch in ESCAPE.sub("", str(text)) if 32 <= ord(ch) < 127)[:WIDTH_MAX]


def _custom(entry):
    """A normalized custom section, or None when the entry is not a valid one."""
    cmd = entry.get("command")
    if not isinstance(cmd, list) or not cmd or not all(isinstance(a, str) and a for a in cmd):
        return None
    title = _printable(entry.get("title") or "").strip() or "CUSTOM"
    width = entry.get("width", WIDTH_DEFAULT)
    ttl = entry.get("ttl_s", TTL_DEFAULT)
    width = width if isinstance(width, int) and not isinstance(width, bool) else WIDTH_DEFAULT
    width = max(WIDTH_MIN, min(WIDTH_MAX, width))
    ttl = ttl if isinstance(ttl, (int, float)) and not isinstance(ttl, bool) and ttl >= 0 else TTL_DEFAULT
    return {"kind": "custom", "title": title[: width - 4], "command": list(cmd), "width": width, "ttl_s": ttl}


def load(path=None):
    """The user file as a dict; {} when absent. Raises ValueError when present but unusable."""
    path = path or config_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ValueError("config %s unusable (%s)" % (path, exc))
    if not isinstance(data, dict):
        raise ValueError("config %s is not a JSON object" % path)
    return data


def resolve(path=None):
    """Return (layout, slots, warnings); never raises.

    layout is "session", "classic" or None (unset). slots is a list of dicts with a "kind" key,
    or None when the file sets no usable sections (the renderer then draws its default)."""
    warnings = []
    try:
        data = load(path)
    except ValueError as exc:
        return None, None, [str(exc) + "; using defaults"]
    layout = data.get("layout")
    if layout is not None and layout not in LAYOUTS:
        warnings.append("layout must be one of %s; ignored" % ", ".join(LAYOUTS))
        layout = None
    entries = data.get("sections")
    if entries is None:
        return layout, None, warnings
    if not isinstance(entries, list) or not entries:
        return layout, None, warnings + ["sections must be a non-empty list; using defaults"]
    if len(entries) > MAX_SLOTS:
        warnings.append("only the first %d sections are used" % MAX_SLOTS)
        entries = entries[:MAX_SLOTS]
    used, slots = set(), []
    for i, entry in enumerate(entries, 1):
        if isinstance(entry, dict) and "name" in entry and "command" not in entry:
            entry = entry.get("name")
        if isinstance(entry, str):
            if entry not in BUILTINS:
                warnings.append("slot %d: unknown section %r; skipped" % (i, entry))
            elif entry in used:
                warnings.append("slot %d: duplicate section %r; skipped" % (i, entry))
            elif entry in SHARED_TABLE and used & set(SHARED_TABLE):
                warnings.append("slot %d: free and gemini share one table; %r skipped" % (i, entry))
            else:
                used.add(entry)
                slots.append({"kind": entry})
        elif isinstance(entry, dict):
            slot = _custom(entry)
            if slot is None:
                warnings.append("slot %d: custom section needs a command list of non-empty strings; skipped" % i)
            else:
                slots.append(slot)
        else:
            warnings.append("slot %d: entry must be a name or an object; skipped" % i)
    if not slots:
        return layout, None, warnings + ["no usable section; using defaults"]
    return layout, slots, warnings


def clean_title(text):
    """A header as the status line draws it: printable ASCII, trimmed, at most TITLE_MAX characters."""
    return _printable(text).strip()[:TITLE_MAX].rstrip()


def titles(path=None):
    """(header overrides by built-in name, warnings); never raises. An unusable file is reported by resolve()."""
    try:
        entries = load(path).get("titles")
    except ValueError:
        return {}, []
    if entries is None:
        return {}, []
    if not isinstance(entries, dict):
        return {}, ["titles must be an object; ignored"]
    out, warnings = {}, []
    for name, value in entries.items():
        if name not in TITLES:
            warnings.append("titles: unknown section %r; ignored" % name)
            continue
        title = clean_title(value) if isinstance(value, str) else ""
        if not title:
            warnings.append("titles: %s needs a printable name; default used" % name)
            continue
        if title != value:
            warnings.append("titles: %s shortened to %r (printable ASCII, %d characters)" % (name, title, TITLE_MAX))
        out[name] = title
    return out, warnings


def title_update(assignments, path=None):
    """(new "titles" value, error) for (section, name) pairs; an empty name restores that default."""
    merged = titles(path)[0]
    for name, value in assignments:
        if name not in TITLES:
            return None, "unknown section for a title: %s (one of: %s)" % (name, ", ".join(TITLES))
        if not value:
            merged.pop(name, None)
        elif clean_title(value) != value:
            return None, "a title is 1 to %d printable ASCII characters, without outer spaces: %r" % (TITLE_MAX, value)
        else:
            merged[name] = value
    return merged or None, None


def run_custom(slot, now=None, cache_path=None):
    """Up to 6 output lines of one custom section. Cached per command for ttl_s; a failed run keeps the last good lines."""
    now = time.time() if now is None else now
    cache_path = cache_path or custom_cache_path()
    key = json.dumps(slot["command"])
    try:
        with open(cache_path, encoding="utf-8") as fh:
            cache = json.load(fh)
        if not isinstance(cache, dict):
            cache = {}
    except (OSError, ValueError):
        cache = {}
    entry = cache.get(key) if isinstance(cache.get(key), dict) else {}
    lines = entry.get("lines") if isinstance(entry.get("lines"), list) else None
    at = entry.get("at") if isinstance(entry.get("at"), (int, float)) else 0
    if (lines is not None or entry.get("failed")) and now - at < slot["ttl_s"]:
        return [_printable(x) for x in (lines or [])][:CUSTOM_LINES]
    try:
        fresh = [_printable(x) for x in _run(slot["command"]).decode("utf-8", "replace").splitlines()][:CUSTOM_LINES]
        cache[key] = {"at": now, "lines": fresh}
    except (OSError, subprocess.SubprocessError, ValueError):
        # A failed run is cached too (keeping the last good lines), so a broken command is not retried every render.
        fresh = [_printable(x) for x in (lines or [])][:CUSTOM_LINES]
        cache[key] = {"at": now, "lines": lines, "failed": True}
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".statusline-custom.", dir=os.path.dirname(cache_path))
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
        os.replace(tmp, cache_path)
    except OSError:
        pass
    return fresh


def _kill(proc):
    """Kill the whole process group (start_new_session), so a child holding stdout cannot keep read() open."""
    try:
        os.killpg(proc.pid, 9)
    except (OSError, AttributeError):  # no process groups (Windows) or already gone
        proc.kill()


def _run(command):
    """stdout of one run, at most MAX_OUTPUT bytes read; raises on a non-zero exit or after TIMEOUT_S."""
    import threading
    proc = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    timed_out = []
    timer = threading.Timer(TIMEOUT_S, lambda: (timed_out.append(1), _kill(proc)))
    timer.start()
    try:
        out = proc.stdout.read(MAX_OUTPUT)
        if len(out) >= MAX_OUTPUT:
            _kill(proc)  # more output than we keep: stop it, keep the first MAX_OUTPUT bytes
            proc.wait()
            return out
        proc.wait()
    finally:
        timer.cancel()
        proc.stdout.close()
    if timed_out:
        raise subprocess.TimeoutExpired(command, TIMEOUT_S)
    if proc.returncode != 0:
        raise OSError("exit %d" % proc.returncode)
    return out


def shell_lines(path=None):
    """Tab-separated lines for statusline.sh: LAYOUT <name>, TITLE <section> <header>,
    SLOT <kind> <width> <title>, CL <slot> <row> <text>."""
    layout, slots, _ = resolve(path)
    out = []
    if layout:
        out.append("LAYOUT\t" + layout)
    out.extend("TITLE\t%s\t%s" % item for item in titles(path)[0].items())
    for i, slot in enumerate(slots or []):
        if slot["kind"] == "custom":
            out.append("SLOT\tcustom\t%d\t%s" % (slot["width"], slot["title"]))
            for row, text in enumerate(run_custom(slot)):
                out.append("CL\t%d\t%d\t%s" % (i, row, text.replace("\t", " ")))
        else:
            out.append("SLOT\t" + slot["kind"])
    return out


def write_config(update, path=None):
    """Merge `update` into the user file (other keys kept) with an atomic write; None values remove keys."""
    path = path or config_path()
    try:
        existing = load(path)
    except ValueError:
        existing = {}
    for key, value in update.items():
        if value is None:
            existing.pop(key, None)
        else:
            existing[key] = value
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".statusline.", dir=os.path.dirname(path) or ".")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(existing, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)
    return path


def describe(path=None):
    path = path or config_path()
    layout, slots, warnings = resolve(path)
    lines = ["config: %s (%s)" % (path, "present" if os.path.exists(path) else "absent, defaults")]
    lines.append("layout: %s" % (layout or "default (session through session_cache.py, classic from statusline.sh alone)"))
    if slots is None:
        lines.append("sections: default (anthropic, openai, then gemini in session with the Gemini panel, else free)")
    for i, s in enumerate(slots or [], 1):
        if s["kind"] == "custom":
            lines.append("slot %d: custom %r width %d ttl %ss %s" % (i, s["title"], s["width"], s["ttl_s"], s["command"]))
        else:
            lines.append("slot %d: %s" % (i, s["kind"]))
    custom_titles, title_warnings = titles(path)
    lines.append("titles: %s" % ", ".join("%s=%s" % (k, custom_titles.get(k, v)) for k, v in TITLES.items()))
    lines.extend("warning: " + w for w in warnings + title_warnings)
    return lines


def listing():
    lines = ["%-10s %s" % (name, DESCRIPTIONS[name]) for name in BUILTINS]
    lines.append("custom     object with title, command (argv list, no shell), width %d-%d, ttl_s; add it to %s by hand"
                 % (WIDTH_MIN, WIDTH_MAX, config_path()))
    lines.append("layouts:   %s" % ", ".join(LAYOUTS))
    lines.append("titles:    %s (at most %d printable characters)"
                 % (", ".join("%s=%s" % item for item in TITLES.items()), TITLE_MAX))
    return lines


def validate_names(names):
    """An error message for a `set` list, or None when it is usable."""
    if not 1 <= len(names) <= MAX_SLOTS:
        return "set takes 1 to %d section names" % MAX_SLOTS
    bad = [n for n in names if n not in BUILTINS]
    if bad:
        return "unknown section: %s (see: list)" % ", ".join(bad)
    if len(set(names)) != len(names):
        return "duplicate section in: %s" % ", ".join(names)
    if all(n in names for n in SHARED_TABLE):
        return "free and gemini share one table; pick one"
    return None


def main(argv):
    cmd = argv[0] if argv else "show"
    if cmd == "list":
        print("\n".join(listing()))
        return 0
    if cmd == "show":
        print("\n".join(describe()))
        return 0
    if cmd == "shell":
        for line in shell_lines():
            print(line)
        return 0
    if cmd == "set":
        err = validate_names(argv[1:])
        if err:
            print(err, file=sys.stderr)
            return 2
        print("wrote %s: sections %s" % (write_config({"sections": argv[1:]}), ", ".join(argv[1:])))
        return 0
    if cmd == "layout":
        if len(argv) != 2 or argv[1] not in LAYOUTS:
            print("layout takes one of: %s" % ", ".join(LAYOUTS), file=sys.stderr)
            return 2
        print("wrote %s: layout %s" % (write_config({"layout": argv[1]}), argv[1]))
        return 0
    if cmd == "title":
        if len(argv) not in (2, 3):
            print("title takes a section and an optional name", file=sys.stderr)
            return 2
        value, err = title_update([(argv[1], argv[2] if len(argv) == 3 else "")])
        if err:
            print(err, file=sys.stderr)
            return 2
        print("wrote %s: titles %s" % (write_config({"titles": value}), value or "default"))
        return 0
    if cmd == "reset":
        path = config_path()
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        print("removed %s; the default layout, sections and titles apply" % path)
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
