#!/usr/bin/env bash
# chat-viewer.sh [<dir>] [--once] [--max-polls N] [--interval S]
# Group-chat view of a debate folder: prints existing messages, then follows new ones.
# Messages: <YYYYmmddTHHMMSS>-<from>.md with front matter (from, model, phase) + markdown body.
# A file is printed once its size is stable across one poll; a later change reprints it as (edited).
# <dir> defaults to $DEBATE_CHAT_DIR when omitted. PROTOTYPE for agents-inc issue #269.
set -euo pipefail
case "${1:-}" in ""|--*) [ -n "${DEBATE_CHAT_DIR:-}" ] && set -- "$DEBATE_CHAT_DIR" "$@" ;; esac
if [ $# -lt 1 ] || [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
  sed -n 2,6p "$0" | sed 's/^# \{0,1\}//'
  exit 2
fi
# No heredoc: some sandboxes cannot create its temp file. The Python is everything below the marker.
exec python3 -I -c "$(sed -n '/^#--PYTHON--$/,$p' "$0")" "$@"
#--PYTHON--
import os, re, sys, time, shutil, textwrap, hashlib

args = sys.argv[1:]
d = args[0]
once = "--once" in args
max_polls = None
interval = 2.0
if "--max-polls" in args:
    max_polls = int(args[args.index("--max-polls") + 1])
if "--interval" in args:
    interval = float(args[args.index("--interval") + 1])

tty = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
FIXED = {"chair": 33, "fable": 35, "astra": 36, "operator": 32, "opus": 34, "sol": 96, "sonnet": 94, "terra": 92}
PALETTE = [31, 32, 34, 91, 93, 95, 96, 94, 92]

def color(code, s, bold=True):
    if not tty:
        return s
    return f"\033[{'1;' if bold else ''}{code}m{s}\033[0m"

def dim(s):
    return f"\033[2m{s}\033[0m" if tty else s

def speaker_color(name):
    k = name.lower()
    if k in FIXED:
        return FIXED[k]
    return PALETTE[int(hashlib.md5(k.encode()).hexdigest(), 16) % len(PALETTE)]

CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
NAME = re.compile(r"^(\d{8}T\d{6})-(.+)\.md$")

def parse(name, text):
    m = NAME.match(name)
    ts, frm = (m.group(1), m.group(2)) if m else ("", name.rsplit(".", 1)[0])
    meta, body = {}, text
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                for ln in lines[1:i]:
                    if ":" in ln:
                        k, v = ln.split(":", 1)
                        meta[k.strip().lower()] = v.strip().strip('"').strip("'")
                body = "\n".join(lines[i + 1:])
                break
    frm = meta.get("from") or frm
    if ts:
        hhmmss = f"{ts[9:11]}:{ts[11:13]}:{ts[13:15]}"
    else:
        hhmmss = "--:--:--"
    return frm, meta, hhmmss, CTRL.sub("", body).strip("\n")

def render(name, text, edited=False):
    width = max(40, shutil.get_terminal_size((100, 24)).columns)
    frm, meta, hhmmss, body = parse(name, text)
    c = speaker_color(frm)
    head = color(c, f"● {frm}")
    tags = []
    if meta.get("model"):
        tags.append(f"[{meta['model']}]")
    if meta.get("phase"):
        tags.append(f"phase:{meta['phase']}")
    tags.append(hhmmss)
    if edited:
        tags.append("(edited)")
    extra = {k: v for k, v in meta.items() if k not in ("from", "model", "phase")}
    tags += [f"{k}:{v}" for k, v in extra.items()]
    out = [head + " " + dim(" · ".join(tags))]
    bar = color(c, "│", bold=False) + " "
    inner = width - 2
    if not body.strip():
        out.append(bar + dim("(empty)"))
    in_code = False
    for ln in body.splitlines():
        if ln.lstrip().startswith("```"):
            in_code = not in_code
        if in_code or not ln.strip():
            chunks = [ln[i:i + inner] for i in range(0, max(len(ln), 1), inner)] or [""]
        else:
            ind = re.match(r"^(\s*(?:[-*+]|\d+[.)])?\s*)", ln).group(1)
            sub = " " * len(ind)
            chunks = textwrap.wrap(ln, inner, initial_indent="", subsequent_indent=sub,
                                   break_long_words=True, break_on_hyphens=False) or [""]
        out += [bar + ch for ch in chunks]
    sys.stdout.write("\n".join(out) + "\n\n")
    sys.stdout.flush()

def listing():
    try:
        names = os.listdir(d)
    except FileNotFoundError:
        return {}
    res = {}
    for n in names:
        if not n.endswith(".md") or n.startswith("."):
            continue
        p = os.path.join(d, n)
        try:
            st = os.stat(p)
        except FileNotFoundError:
            continue
        if os.path.isfile(p):
            res[n] = (st.st_size, st.st_mtime_ns)
    return res

def read(n):
    try:
        with open(os.path.join(d, n), encoding="utf-8", errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return None

if not os.path.isdir(d):
    print(f"waiting for folder {d} ...", file=sys.stderr)

printed = {}   # name -> (size, mtime)
pending = {}   # name -> (size, mtime) seen last poll, not yet printed
polls = 0
first = True
try:
    while True:
        cur = listing()
        for n in sorted(cur):
            sig = cur[n]
            if printed.get(n) == sig or sig[0] == 0:
                continue  # unchanged, or empty (still being written)
            # print immediately on first pass (files already there), else wait one stable poll
            if first or once or pending.get(n) == sig:
                text = read(n)
                if text is None:
                    continue
                render(n, text, edited=n in printed)
                printed[n] = sig
                pending.pop(n, None)
            else:
                pending[n] = sig
        first = False
        polls += 1
        if once or (max_polls is not None and polls >= max_polls):
            break
        time.sleep(interval)
except KeyboardInterrupt:
    pass
except BrokenPipeError:
    pass
