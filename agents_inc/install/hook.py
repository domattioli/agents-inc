"""Host hook entry points. Advisory, except the FR-002 persona deny and the opt-in agent gate deny; never break a session, always exit 0."""
from __future__ import annotations
import codecs, hashlib, json, os, re, stat, sys, tempfile, time
from datetime import datetime
from pathlib import Path
from .. import role_defaults
from .. import native_names
from .budget import Budget
from .doctor import GIT_FAILED, NOT_RUN, OUT_OF_TIME,check_install, format_age
from . import rules
from .paths import InstallPaths

def nudge_text(roles: dict | None = None, *, enforce: bool = False) -> str:
    if enforce:
        return f"agents-inc agent gate is enforced. Verify permitted delegate results yourself. {role_defaults.free_diff_line(roles)}"
    return (f"agents-inc reminder: {role_defaults.gate_line(roles)} {role_defaults.free_diff_line(roles)} "
            "Use Claude Code for any required approvals.")

def route_rule(roles: dict | None = None, *, enforce: bool = False) -> str:
    return f"{role_defaults.ROUTE_LINE} {nudge_text(roles, enforce=enforce)}"

NUDGE = nudge_text()
ROUTE_RULE = route_rule()
# Spec 015 FR-002: a Codex persona name at the start of a Claude subagent description mislabels the model.
PERSONA_RE = re.compile(r"(?i)\A(?:astra|sol|terra|luna)(?=\s|:|/|\Z)")
PERSONA_DENY_REASON = ("FR-002: Agent/Task descriptions must identify the actual delegate. For Codex execution, "
                       "use the matching registered guest type or a separately authorized route. If this names a product, "
                       "repository, person, or supervised worker, put the actual Claude rung first and mention that "
                       "name later. Renaming does not change the execution model.")
AGENT_TOOLS = {"Agent", "Task"}
AGENT_GATE_ENV = "AGENTS_INC_AGENT_GATE"
AGENT_GATE_MODES = ("enforce", "advisory", "off")
GATE_ALLOW = frozenset({"Explore", "Plan", "claude-code-guide", "statusline-setup"})
# The one allowlisted type that may also run in the background: the scout for searches (it has Bash), under its exact
# name, in a call that sets nothing but these fields. A call with any other field (a tool set, a permission mode) keeps
# the foreground rule. For this type a call is in the foreground only when run_in_background is exactly false.
GATE_BACKGROUND = "Explore"
GATE_BACKGROUND_FIELDS = frozenset({"description", "prompt", "subagent_type", "run_in_background", "model", "effort"})
# Limits on reading agent files, so the gate answers within the 5 s hook limit.
AGENT_FILE_LIMIT, AGENT_FILE_BYTES, AGENT_SCAN_SECONDS = 2000, 65536, 2.0
# The agents-inc mod's native agent types run a Codex model through `agents-inc run` (spec 028): the persona name is
# the true model and the call is agents-inc's own route, so neither the FR-002 deny nor the gate applies. The relay type
# only holds `mcp__agents-inc__run`, so a description such as "Astra analyze" names the model it really runs. Exact names,
# not a prefix: a lookalike such as x-agents-inc:luna is still an outside spawn. The spike's luna-brain:* types are
# no longer exempt; the spike mod stays installable but its types now meet the gate like any other.
# Spec 038 T043 (FR-017): every guest agent type (D76, D77) comes from the one nickname list the native registry
# reads (agents_inc/native_names.py), plus the relay type; no hand-kept literal.
NATIVE_TYPES = native_names.guest_types() | {native_names.RELAY_TYPE}
GATE_DENY_REASON = ("agents-inc agent gate: this Agent/Task call is blocked (subagent_type: {subagent}; background: {background}). "
                    "Enforce mode allows {allowed} in the foreground and registered agents-inc types. "
                    "{note}Respect this denial and continue independent authorized work.")
FAN_OUT = "agents-inc: fan-out"
INFLIGHT_TTL_S = 7200  # a spawn that never reports done stops warning after 2 h
DISPATCH_RE = re.compile(r"agents-inc\s+dispatch|\b(?:gask|mask|oask|agent)\.sh\b|\bcodex\s+exec\b")
DELEGATE_RE = re.compile(r"\Amcp__.*__DelegateAgent\Z")
QUICKREF_HEADER = "agents-inc quickref (skills/workerbee/QUICKREF.md, loaded once per session):"

SESSION_START_BUDGET_S = 6.0  # the hosts stop the hook after 10 s (host_wiring.add_hooks); the rest is process start, imports and local file checks

def session_start(paths: InstallPaths, host: str) -> str:
    budget = Budget(SESSION_START_BUDGET_S)
    report = check_install(paths, budget=budget)
    status = "READY" if report.ready else (" ".join(report.codes) or "NOT READY (not tested now: " + ", ".join(report.untested) + ")")
    skill = paths.current / "skills/workerbee/QUICKREF.md"
    # Native Agent calls need a short reminder. Only governed dispatch gets the full reference.
    read = (f"the first Bash dispatch or DelegateAgent call loads the quick reference; read {skill} yourself only before a "
            "direct mcp__agents-inc__run call" if host == "claude" else f"read {skill} before the first dispatch")
    routing = (route_rule(role_defaults.load(paths.settings), enforce=agent_gate_mode(paths)[0] == "enforce")
               if host == "claude" else
               f"{role_defaults.host_route(host)} {role_defaults.free_diff_line(role_defaults.load(paths.settings))}")
    authority = (" Respect host denials. Continue independent work if a delegate is unavailable and report any unmet review. "
                 "No paid API fallback." if host == "codex" else "")
    text = (f"agents-inc is installed (doctor: {status}). {routing}{authority} "
            f"Before using agents-inc, follow this guidance: {read}. Launcher: {paths.launcher}.")
    if not report.ready and report.codes: text += " Tell the operator doctor is not READY and suggest `agents-inc repair --source <agents-inc checkout>`."
    elif not report.ready:  # FR-018: nothing failed, but a required path was not tested now
        text += (" Tell the operator doctor could not test " + ", ".join(report.untested) + ", so it did not print READY; "
                 "run `agents-inc doctor` from a normal terminal to check.")
    for item in report.items:  # FR-030: a stored value is never printed as current
        if item.tested == "record":
            text += f" {item.name}: {item.result} was read from a stored record, not verified now, {format_age(item.age or 0)}."
    # A skipped required check is named in the sentence above, except beside a failure: then it is named here.
    skipped = [item for item in report.items if item.detail in (NOT_RUN, OUT_OF_TIME, GIT_FAILED)]
    if all(item.detail == NOT_RUN for item in skipped): skipped = []  # left out by design: every session would say it
    not_run = [item.name for item in skipped if not item.required or report.codes]
    if not_run: text += f" Not tested at session start: {', '.join(not_run)}; `agents-inc doctor` tests them."
    for warning in report.warnings:
        # An install made --without-codex reports WB_CLI_NOT_FOUND as a warning; say what it means so a session
        # does not read "CLI not found" as "dispatch is broken" and avoid it.
        text += (" The Codex CLI is missing (WB_CLI_NOT_FOUND). This affects the CLI route; check native availability in the host."
                 if warning == "WB_CLI_NOT_FOUND" else f" WARNING: {warning}.")
    if host == "claude" and "WB_CLI_NOT_FOUND" not in report.warnings:
        text += codex_route_text(paths)
    if "INSTALL_STALE" in report.warnings:
        text += (" INSTALL_STALE means the installed bundle differs from the source checkout (after a clean git install:"
                 " HEAD moved to a commit with different bundle files; uncommitted edits do not count), so launcher and docs may"
                 " disagree. Run `agents-inc repair --source <agents-inc checkout>`.")
    if host == "claude" and "WB_SANDBOX_EXCLUDE_MISSING" in report.warnings:
        text += (' WB_SANDBOX_EXCLUDE_MISSING: a sandboxed Bash cannot start a dispatch. Ask the operator once, before the'
                 ' first dispatch, to run `agents-inc repair --yes`, which adds "agents-inc dispatch *" and the other narrow entries to'
                 ' sandbox.excludedCommands in ~/.claude/settings.json.')
    from .update_check import OPT_OUT, notice  # at most one PyPI request a day; silent on any failure
    update, finished = budget.call(lambda: notice(paths.state))
    if update: text += " " + update + " Tell the operator once; do not update without their go-ahead."
    elif not finished and os.environ.get(OPT_OUT, "").strip() in ("", "0"):
        text += " The update check did not finish at session start."
    if host == "claude":
        return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}})
    return text

def offered_codex_rungs(paths: InstallPaths) -> tuple[list[str], list[str]]:
    """#259: (offered, not offered) Codex rungs, as `agents-inc native status` reports them. Files only; a status error
    counts the rung as not offered, so the text never claims an agent type the mod did not register."""
    from . import native  # native imports this module
    offered, other = [], []
    for nick in native_names.CODEX_NICKS:
        try: ok = bool(native.status_one(paths, nick).get("offered"))
        except Exception: ok = False
        (offered if ok else other).append(nick)
    return offered, other

def codex_route_text(paths: InstallPaths) -> str:
    """#259: the Codex route line follows native status. Offered rungs are agent types; DelegateAgent covers the rest
    and read-only second opinions."""
    offered, other = offered_codex_rungs(paths)
    deferred = ' (deferred: load it with ToolSearch "DelegateAgent")'
    readonly = ("it is read-only (no file writes, no network, no `agents-inc dispatch`), so use `agents-inc dispatch` for"
                " Codex write work there.")
    text = ""
    if offered:
        text += (f" Codex rungs {', '.join(offered)} are offered as agent types (`agents-inc native status`): use the Agent tool"
                 f" with subagent_type {', '.join('agents-inc:' + n for n in offered)}.")
    if other:
        text += (f" Codex rungs {', '.join(other)} are not offered as agent types in this session; reach them through the"
                 f" DelegateAgent MCP tool{deferred}; {readonly}")
    else:
        text += f" Use the DelegateAgent MCP tool{deferred} only for a read-only second opinion."
    return text

def _session(payload: dict) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "", str(payload.get("session_id") or "unknown"))[:128] or "unknown"

def _tool_input(payload: dict) -> dict:
    value = payload.get("tool_input")
    return value if isinstance(value, dict) else {}

def _context(*texts: str) -> str:
    texts = [t for t in texts if t]
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "\n\n".join(texts)}}) if texts else ""

def _nudge_text(paths: InstallPaths, payload: dict) -> str:
    marker = paths.state / "nudged" / _session(payload)
    if marker.exists(): return ""
    marker.parent.mkdir(parents=True, exist_ok=True); marker.touch()
    return nudge_text(role_defaults.load(paths.settings), enforce=agent_gate_mode(paths)[0] == "enforce")

def _is_dispatch(payload: dict) -> bool:
    tool = str(payload.get("tool_name") or "")
    if tool in AGENT_TOOLS or DELEGATE_RE.match(tool): return True
    command = str(_tool_input(payload).get("command") or "")
    return tool == "Bash" and bool(DISPATCH_RE.search(command)) and not _only_mentions(command)

def _quickref_text(paths: InstallPaths, payload: dict) -> str:
    """Once per session, on the first dispatch-shaped call; a missing file yields a note, never an error."""
    marker = paths.state / "quickref" / _session(payload)
    if marker.exists(): return ""
    marker.parent.mkdir(parents=True, exist_ok=True); marker.touch()
    source = paths.current / "skills/workerbee/QUICKREF.md"
    try: return f"{QUICKREF_HEADER}\n\n{source.read_text(encoding='utf-8')}"
    except OSError: return f"agents-inc quickref missing: {source} not found; read skills/workerbee/SKILL.md before dispatching."

COMPOUND_DISPATCH_RE = re.compile(r"agents-inc\s+(?:dispatch|run|luna)\b")
COMPOUND_MARKERS = ("&&", ";", "|", "cd ", "<<", ">", "$(")
COMPOUND_DENY_REASON = ("agents-inc must be the whole Bash call. Write the slots file in one call, dispatch in the next. "
                        "Never set dangerouslyDisableSandbox. "
                        "A pipe, ;, &&, cd, $(...) or output redirect (>, >>, 2>&1) counts as compound; a single < file input is allowed.")

COMPOUND_SAFE_FORM = " Run it as: agents-inc dispatch --slots <file> --model <alias>"
_OPERATOR_CHARS = ";<>|&"
# Wrapper options that take a separate argument word (env -u VAR, nice -n 5, xargs -I {}); the argument is not the wrapped command.
_WRAP_OPT_ARG = frozenset({"-u", "-n", "-C", "-P", "-S", "-I", "-a", "-g", "-s", "-L", "-d", "-E"})
_WRAPPERS = frozenset({"env", "exec", "command", "nohup", "time", "nice", "xargs"})
_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh"})
_ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# Grammar keywords: the command after one is judged as a normal command (#152 F1, F2).
_KEYWORD_HEADS = frozenset({"{", "}", "if", "then", "do", "else", "elif", "while", "until"})
# Heads that load or rename what follows; shlex cannot see through them, so they fail closed.
_HIDING_HEADS = frozenset({"alias", "source", "."})
# Redirection operators: the next word is a file (or fd) operand, never a command word, and the command goes on
# after it (#152 B7, B8; a `> $D/out.json` target was read as an expanded command head). `<<` takes a delimiter word.
_REDIRECTS = frozenset({">", ">>", "<", ">|", "&>", "&>>", ">&", "<&", "<>", "<<", "<<-", "<<<"})

# Spec 042 FR-028: what the last _parse calls met that the hook cannot read safely ("ansi" word, "case" in a substitution).
_FLAGS: set = set()
_REDIR_TARGETS: list = []  # text of every redirection operand and heredoc delimiter seen by _parse
_HEREDOC_BODIES: list = []  # (words of the owning command, body text) for every heredoc seen by _parse
_ANSI_SIMPLE = {"a": "\a", "b": "\b", "e": "\x1b", "E": "\x1b", "f": "\f", "n": "\n", "r": "\r", "t": "\t", "v": "\v",
                "\\": "\\", "'": "'", '"': '"', "?": "?"}

def _ansi_decode(body: str) -> str:
    """Decode the body of an ANSI-C `$'...'` word: \\xHH, \\uHHHH, \\UHHHHHHHH, octal and the single-letter escapes."""
    out, k = [], 0
    while k < len(body):
        c = body[k]
        if c != "\\" or k + 1 >= len(body): out.append(c); k += 1; continue
        e = body[k + 1]
        m = re.compile({"x": r"[0-9a-fA-F]{1,2}", "u": r"[0-9a-fA-F]{1,4}", "U": r"[0-9a-fA-F]{1,8}"}.get(e, r"[0-7]{1,3}")).match(body, k + (2 if e in "xuU" else 1))
        if m and (e in "xuU" or e in "01234567"):
            try: out.append(chr(int(m.group(0), 8 if e not in "xuU" else 16)))
            except (ValueError, OverflowError): pass
            k = m.end()
        else:
            out.append(_ANSI_SIMPLE.get(e, "\\" + e)); k += 2
    return "".join(out)

def _unquote(text: str) -> str:
    """Drop quote chars and backslashes so a quoted launcher word ('agents-inc') still matches the dispatch regex."""
    return re.sub(r"['\"\\]", "", text)

class _Word:
    """One shell word. `text` has quotes and escapes removed; the flags keep what the quoting hid."""
    def __init__(self):
        self.text, self.prefix = "", ""  # prefix: leading chars that were plain (unquoted, unescaped, unexpanded)
        self.broke = self.expands = self.quoted = self.ansi = False
    def plain(self, c: str) -> None:
        self.text += c
        if not self.broke: self.prefix += c
    def lit(self, text: str) -> None:  # quoted or escaped: literal data, never an operator or an assignment
        self.text += text; self.broke = self.quoted = True
    def expand(self, text: str) -> None:  # `$`, a backtick or a substitution: the real value is unknown here
        self.text += text; self.broke = self.expands = True
    @property
    def assign(self) -> bool: return bool(_ASSIGN_RE.match(self.prefix))

def _body_subs(body: str, subs: list) -> None:
    """Substitutions inside an unquoted heredoc body run; the rest of the body is data."""
    k = 0
    while k < len(body):
        c = body[k]
        if c == "\\": k += 2
        elif c == "$" and body[k + 1:k + 2] == "(": res, k = _parse(body, k + 2, "paren"); subs.append(res)
        elif c == "`": res, k = _parse(body, k + 1, "tick"); subs.append(res)
        else: k += 1

def _heredocs(s: str, i: int, pending: list, subs: list) -> int:
    """Skip the bodies of the pending heredocs, from line start `i` to each delimiter line; return the new index."""
    for delim, strip, quoted, owner in pending:
        body = []
        while i < len(s):
            j = s.find("\n", i)
            j = len(s) if j < 0 else j
            line, i = s[i:j], min(j + 1, len(s))
            if (line.lstrip("\t") if strip else line) == delim: break
            body.append(line)
        _HEREDOC_BODIES.append((owner, "\n".join(body)))
        if not quoted: _body_subs("\n".join(body), subs)
    return i

def _parse(s: str, i: int, mode: str):
    """Split bash text into ((commands, operators, substitutions), next index). `commands` is a list of _Word lists,
    `operators` every operator seen at this level in order, `substitutions` the parsed `$( )` and backtick bodies.
    Tracks single and double quotes, backslash escapes, mid-word quoting, `#` comments at a word start, heredoc bodies
    and nested substitutions with quote-aware closing. mode is "" (top level), "paren" (after `$(`) or "tick" (after a
    backtick). Raises ValueError on an unterminated quote. A heuristic, not a full shell grammar."""
    cmds, ops, subs, cur = [], [], [], []
    word, depth, pending, delim, target, n = None, 0, [], None, False, len(s)
    herestr = newline = False  # newline: a line ended after a command or operator; it counts as `;` only when more follows
    def end_word():
        nonlocal word, delim, target, herestr
        if word is None: return
        if target:  # a redirection operand or heredoc delimiter: data, not a word of the command
            target = False; word.op = ops[-1] if mode == "" and ops else ""; _REDIR_TARGETS.append(word)
            if delim is not None: pending.append((word.text, delim, word.quoted, cur)); delim = None
            elif herestr: _HEREDOC_BODIES.append((cur, word.text))
        else: cur.append(word)
        word = None
    def end_cmd():
        nonlocal cur, target
        end_word(); target = False
        if cur and mode == "paren" and cur[0].text == "case": _FLAGS.add("case")
        if cur: cmds.append(cur)
        cur = []
    while i < n:
        c = s[i]
        if newline and c not in " \t\n#": ops.append(";"); newline = False
        if (mode == "tick" and c == "`") or (mode == "paren" and c == ")" and depth == 0):
            end_cmd(); return (cmds, ops, subs), i + 1
        if c in " \t": end_word(); i += 1
        elif c == "\n":
            end_cmd(); newline = bool(cmds or ops); i += 1
            if pending: i = _heredocs(s, i, pending, subs); pending = []
        elif c == "#" and word is None:
            i = s.find("\n", i)
            i = n if i < 0 else i
        elif c in "()":
            depth += 1 if c == "(" else -(depth > 0)
            end_cmd(); ops.append(c); i += 1
        elif c in _OPERATOR_CHARS:
            j = i
            while j < n and s[j] in _OPERATOR_CHARS: j += 1
            op = s[i:j]
            if op == "<<" and s[j:j + 1] == "-": op, j = "<<-", j + 1
            if op in _REDIRECTS:
                # `2>`: an unquoted all-digit word glued to the operator is its fd number, not a command word.
                if word is not None and word.text.isdigit() and word.prefix == word.text: word = None
                end_word(); ops.append(op); i = j; target = True
                if op in ("<<", "<<-"): delim = op == "<<-"
                herestr = op == "<<<"
                continue
            end_cmd(); ops.append(op); i = j
        else:
            if word is None: word = _Word()
            if c == "\\":
                if s[i + 1:i + 2] == "\n": i += 2
                elif i + 1 < n: word.lit(s[i + 1]); i += 2
                else: word.plain(c); i += 1
            elif c == "'":
                j = s.find("'", i + 1)
                if j < 0: raise ValueError("unterminated quote")
                word.lit(s[i + 1:j]); i = j + 1
            elif c == '"':
                word.lit(""); i += 1
                while True:
                    if i >= n: raise ValueError("unterminated quote")
                    d = s[i]
                    if d == '"': i += 1; break
                    if d == "\\" and i + 1 < n:
                        e = s[i + 1]
                        if e in '$`"\\': word.text += e
                        elif e != "\n": word.text += d + e
                        i += 2
                    elif d == "$" and s[i + 1:i + 2] == "(":
                        res, i = _parse(s, i + 2, "paren"); subs.append(res); word.expand("$()")
                    elif d == "`":
                        res, i = _parse(s, i + 1, "tick"); subs.append(res); word.expand("$()")
                    else:
                        if d == "$": word.expands = True
                        word.text += d; i += 1
            elif c == "$" and s[i + 1:i + 2] == "(":
                res, i = _parse(s, i + 2, "paren"); subs.append(res); word.expand("$()")
            elif c == "`":
                res, i = _parse(s, i + 1, "tick"); subs.append(res); word.expand("$()")
            elif c == "$" and s[i + 1:i + 2] == "'":  # ANSI-C word: decoded here, and flagged because it can hide a launcher
                j = i + 2
                while j < n and s[j] != "'": j += 2 if s[j] == "\\" else 1
                if j >= n: raise ValueError("unterminated quote")
                word.lit(_ansi_decode(s[i + 2:j])); word.ansi = True; _FLAGS.add("ansi"); i = j + 1
            elif c == "$": word.expand(c); i += 1
            else: word.plain(c); i += 1
    end_cmd()
    return (cmds, ops, subs), i

def _squash(text: str) -> str:
    """Conservative normalization: drop quotes, backticks and backslashes so split launcher names rejoin."""
    return re.sub(r"[\\'\"`]", "", text)

# Minimal allowlist rule (D88): launch text (the launcher name, not glued to a word, then dispatch, run or luna, found
# after backslash-newlines are joined and quotes and backslashes removed, outside comments) is allowed only in a lone
# launcher command or in plain grep/cat/echo style commands joined by pipes, `;`, `&&`, `||` or newlines, with no
# redirection, substitution, group, keyword, quoted executable or assignment. Everything else is denied as hook-unparsed.
_LAUNCH_RE = re.compile(r"(?<![A-Za-z0-9_])agents-inc(?!/)[\s,;:()\[\]{}+.]*\b(?:dispatch|run|luna)\b")
_DATA_ONLY = frozenset("grep egrep fgrep rg cat head tail wc echo printf ls sort uniq cut tr jq diff tee true false".split())
_DATA_OPS = frozenset({"|", ";", "&&", "||"})
_LAUNCH_DENY = "unparsed: launch text in a call that is not the lone launcher or data-only commands"

def _no_comments(text: str) -> str:
    return "\n".join(l for l in text.split("\n") if not l.lstrip().startswith("#"))

def _launch_text(text: str) -> bool:
    """The one launch-text detector: every exception path uses it."""
    text = _squash(_no_comments(re.sub(r"\\\n", "", text)))
    return bool(_LAUNCH_RE.search(re.sub(r"(?<!\S)-O(?=agents-inc\b)", "-O ", text)))

def _data_only(level, command: str) -> bool:
    """All executed heads, including substitution and heredoc owners, are read/text commands."""
    cmds, ops, subs = level
    if re.search(r"[\x00-\x08\x0b-\x1f\x7f]", command): return False
    if any(w.ansi for w in _REDIR_TARGETS): return False
    def allowed(words):
        if not words: return True
        w = words[0]
        if w.assign or w.expands or w.quoted: return False
        if _read_only_launcher(words): return True
        unsafe_options = {"--pre", "--hostname-bin", "--compress-program", "-O",
                          "--open-files-in-pager", "--exec", "--ext-diff", "--textconv"}
        if any(x.text.split("=", 1)[0] in unsafe_options or x.text.startswith("-O") for x in words[1:]): return False
        if w.text == "printf" and any(x.text.startswith("-v") for x in words[1:]): return False
        if w.text in ("gh", "git"):
            args = [x.text for x in words[1:]]
            if w.text == "git" and any(x == "-c" or x.startswith("-c") or x.startswith("--config-env") for x in args): return False
            sub = next((x for x in words[1:] if not x.text.startswith("-")), None)
            return bool(sub and not sub.quoted and not sub.expands and sub.text in
                        ("issue pr search api repo release run label".split() if w.text == "gh" else "log grep show diff status blame".split()))
        return w.text in _DATA_ONLY
    for words in cmds:
        rest = list(words)
        while rest and not rest[0].quoted and rest[0].text in _KEYWORD_HEADS | {"done", "fi"}: rest.pop(0)
        if rest and rest[0].text == "for" and not rest[0].quoted:
            if len(rest) < 2 or rest[1].quoted or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", rest[1].text): return False
            if len(rest) > 2 and (rest[2].text != "in" or rest[2].quoted): return False
            continue
        if not allowed(rest): return False
    return all(_data_only(sub, command) for sub in subs) and all(allowed(owner) for owner, _ in _HEREDOC_BODIES)

def _only_mentions(command: str) -> bool:
    """True when every command in the call only reads or prints text (grep, cat, git log) and none is the launcher."""
    _FLAGS.clear(); _HEREDOC_BODIES.clear(); _REDIR_TARGETS.clear()
    try: level, _ = _parse(command, 0, "")
    except (ValueError, RecursionError): return False
    return _data_only(level, command) and not any(_words_dispatch(words) for words in level[0])

def _read_only_launcher(words: list) -> bool:
    if len(words) != 3 or any(w.quoted or w.expands for w in words): return False
    return (os.path.basename(words[0].text) == "agents-inc" and
            ((words[1].text in ("dispatch", "run", "luna") and words[2].text in ("-h", "--help")) or
             (words[1].text == "dispatch" and words[2].text in ("--rules", "--print-template"))))

def _lone_launcher(level) -> bool:
    cmds, ops, subs = level
    return len(cmds) == 1 and not ops and not subs and os.path.basename(cmds[0][0].text) == "agents-inc"

def _words_dispatch(words: list) -> bool:
    return (len(words) >= 2 and os.path.basename(words[0].text) == "agents-inc"
            and words[1].text in ("dispatch", "run", "luna"))

def _script_runs_dispatch(script: str, could_hide: bool = True) -> str:
    """Judge a script string run by eval or sh -c: "" when it only mentions agents-inc, else the offending element.
    Any executed dispatch/run/luna inside denies, compound or not (D72). An unparsable string falls back to the
    raw-substring rule. An expanded word counts only when the call names agents-inc somewhere (could_hide)."""
    script = _unquote(script)
    try:
        level, _ = _parse(script, 0, "")
    except ValueError:
        return "unparsable script string" if COMPOUND_DISPATCH_RE.search(script) else ""
    found, ran, _ = _judge(level, could_hide)
    if found: return found
    return "executed dispatch in script string" if ran else ""

def _judge(level, could_hide: bool) -> tuple[str, bool, bool]:
    """(offending element or "", an agents-inc dispatch runs at this level or below, env prefix on it)."""
    cmds, _ops, subs = level
    dispatch = env_prefix = False
    for words in cmds:
        rest, skipped = list(words), 0
        # An assignment may also follow a keyword (`do p=$(dirname x)`): it is not the command word.
        while rest and (rest[0].assign or rest[0].text in _KEYWORD_HEADS): skipped += bool(rest.pop(0).assign)
        if not rest: continue
        if could_hide:
            if rest[0].expands or "\n" in rest[0].text: return f"expanded command word {rest[0].text!r}", False, False
            if rest[0].text in _HIDING_HEADS: return f"shell keyword {rest[0].text}", False, False
            if rest[0].text == "eval":
                if any(w.expands for w in rest[1:]): return "eval string", False, False
                inner = _script_runs_dispatch(" ".join(w.text for w in rest[1:]))
                if inner: return "eval string", False, False
        wrapped, name = rest, os.path.basename(rest[0].text)
        while name in _WRAPPERS:  # the wrapped command is the first word after the wrapper's own options
            k = 1
            while k < len(wrapped):
                t = wrapped[k].text
                if t in _WRAP_OPT_ARG: k += 2
                elif t.startswith("-") or wrapped[k].assign or t.isdigit() or t == "{}": k += 1
                else: break
            wrapped = wrapped[k:]
            if not wrapped: break
            if _words_dispatch(wrapped): return f"{os.path.basename(rest[0].text)} wrapper", False, False
            name = os.path.basename(wrapped[0].text)
        if wrapped and name in _SHELLS:
            c_at = next((k for k, w in enumerate(wrapped) if k and re.fullmatch(r"-[a-z]*c[a-z]*", w.text)), None)
            if c_at is not None and c_at + 1 < len(wrapped):  # words after the script are positional parameters, not code
                script = wrapped[c_at + 1]
                if script.expands and "agents-inc" in "".join(w.text for w in wrapped): return f"{name} -c string", False, False
                if _script_runs_dispatch(script.text, could_hide): return f"{name} -c string", False, False
        if os.path.basename(rest[0].text) == "agents-inc" and not rest[0].expands and len(rest) > 1 and rest[1].expands:
            return "unparsed: expanded subcommand word", False, False
        if _words_dispatch(rest) and not _read_only_launcher(rest):
            dispatch = True; env_prefix = env_prefix or bool(skipped)
    for sub in subs:
        found, ran, _ = _judge(sub, could_hide)
        if found: return found, False, False
        if ran: return "command substitution", False, False
    return "", dispatch, env_prefix

def _level_words(level) -> list:
    """Text of every word at this level and in its substitutions (executable words only: no comments, no heredoc data)."""
    out = [w.text for words in level[0] for w in words]
    for sub in level[2]: out += _level_words(sub)
    return out

def _mentions(text: str) -> bool:
    """`agents-inc` not followed by `/` (a directory in a path is never the launcher name)."""
    return bool(re.search(r"agents-inc(?!/)", text))

def _dispatch_shape(command: str) -> str:
    """Return the offending element when an executed `agents-inc dispatch|run|luna` shares the call with a shell
    operator, cd, command substitution or an env prefix; else "". Quoted text, comments and heredoc bodies that only
    mention the command never count, but a dispatch inside a `$(...)` or backtick substitution, a `sh -c` string, or
    behind a wrapper word (env, exec, command, nohup, time, nice, xargs) does. A form the parser cannot read (an
    unbalanced quote, an ANSI-C word, a `case` in a substitution, an expanded subcommand, a python -c route) while the
    call names agents-inc returns "unparsed: ..." (FR-028)."""
    _FLAGS.clear(); _HEREDOC_BODIES.clear(); _REDIR_TARGETS.clear()
    try:
        level, _ = _parse(command, 0, "")
    except ValueError:
        if not _launch_text(command): return ""
        found = next((m for m in COMPOUND_MARKERS if COMPOUND_DISPATCH_RE.search(command) and m in command), "")
        return found or "unparsed: unterminated quote"
    flat = re.sub(r"\\\n", "", command)
    words = " ".join(_level_words(level))
    # A comment that mentions agents-inc is not a launcher: could_hide reads executable words, not the raw text.
    could_hide = _mentions(words) or _mentions(re.sub(r"\$\{[^}]*\}|[\\'\"`]", "", words))
    if "case" in _FLAGS and _mentions(flat): return "unparsed: case in a substitution"
    text = "\n".join([" ".join(_level_words(level) + [w.text for w in _REDIR_TARGETS])] + [body for _owner, body in _HEREDOC_BODIES])
    def ansi_risk(parsed):
        cmds, _, subs = parsed
        for command_words in cmds:
            rest = list(command_words)
            while rest and (rest[0].assign or rest[0].text in _KEYWORD_HEADS): rest.pop(0)
            if rest and (rest[0].ansi or (_words_dispatch(rest) and not _read_only_launcher(rest))): return True
        return any(ansi_risk(sub) for sub in subs)
    if ("ansi" in _FLAGS and _launch_text(text)
            and (any(w.ansi for w in _REDIR_TARGETS) or ansi_risk(level))):
        return "unparsed: ANSI-C word"
    found, dispatch, env_prefix = _judge(level, could_hide)
    if found: return found
    if dispatch:
        if env_prefix: return "env prefix"
        if (len(level[0]) == 1 and level[1] == ["<"] and not level[2] and len(_REDIR_TARGETS) == 1
                and not _REDIR_TARGETS[0].quoted and not _REDIR_TARGETS[0].expands and _REDIR_TARGETS[0].text): return ""
        if level[1]: return level[1][0]
        if level[2]: return "command substitution"
    if _lone_launcher(level) and "ansi" not in _FLAGS: return ""
    if _launch_text(text) and not _data_only(level, command): return _LAUNCH_DENY
    return ""

def compound_deny(payload: object) -> str:
    """Deny a Bash call that wraps an agents-inc dispatch in a compound command. Fails open on an unexpected error
    only when the call does not name agents-inc; when it does, an error or an unreadable form denies as hook-unparsed."""
    try:
        if not isinstance(payload, dict) or payload.get("tool_name") != "Bash": return ""
        command = str(_tool_input(payload).get("command") or "")
        try:
            found = _dispatch_shape(command)
        except Exception:  # FR-028a: a parser error or a recursion limit fails closed when the call names the launcher
            found = "unparsed: parser error" if _mentions(command) or _mentions(_squash(command)) else ""
        if not found: return ""
        if found.startswith("unparsed"):
            reason = f"{COMPOUND_DENY_REASON}{COMPOUND_SAFE_FORM} (found: {found}). {rules.one_line('hook-unparsed', found)}"
            return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                      "permissionDecisionReason": reason}})
        reason = f"{COMPOUND_DENY_REASON}{COMPOUND_SAFE_FORM} (found: {found}). {rules.one_line('hook-compound', found)}"
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": reason}})
    except Exception:
        return ""

def agent_nudge(paths: InstallPaths, payload: dict) -> str:
    """Once per session, so a run of subagent spawns is not flooded with the same reminder."""
    return _context(_nudge_text(paths, payload), _guest_auto_warning(payload))

GUEST_AUTO_WARNING = ("This agent runs on a Codex or free model. In auto mode the host refuses its Bash calls (no classifier "
                      "verdict), and a retry or an allow rule does not change that. Its Write and Edit calls work inside the "
                      "session's working directories. Use it for read and review work and file writes there, and a Claude "
                      "agent for work that needs Bash.")

def _guest_auto_warning(payload: dict) -> str:
    """Warn only, never deny: the host refuses a guest agent's Bash calls in auto mode."""
    try:
        if payload.get("tool_name") not in AGENT_TOOLS or payload.get("permission_mode") != "auto": return ""
        subagent = _tool_input(payload).get("subagent_type")
        return GUEST_AUTO_WARNING if isinstance(subagent, str) and subagent in native_names.guest_types() else ""
    except Exception:
        return ""

def _is_native(tool_input: object) -> bool:
    subagent = tool_input.get("subagent_type") if isinstance(tool_input, dict) else None
    return isinstance(subagent, str) and subagent in NATIVE_TYPES

def persona_deny(payload: object) -> str:
    """Prevent a description from labeling a Claude or guest run with the wrong Codex alias."""
    try:
        if not isinstance(payload, dict) or payload.get("tool_name") not in AGENT_TOOLS: return ""
        tool_input = _tool_input(payload)
        description = tool_input.get("description")
        persona = PERSONA_RE.match(description) if isinstance(description, str) else None
        if persona is None: return ""
        if tool_input.get("subagent_type") in (f"agents-inc:{persona[0].lower()}", native_names.RELAY_TYPE): return ""
        reason = f"{PERSONA_DENY_REASON} {rules.one_line('hook-persona', description)}"
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": reason}})
    except Exception:
        return ""

def agent_gate_mode(paths: InstallPaths, env=None) -> tuple[str, str]:
    """(mode, source): env var, then settings.json 'agent_gate', then advisory. Never raises; read on every call."""
    env = os.environ if env is None else env
    value = str(env.get(AGENT_GATE_ENV) or "").strip().lower()
    if value in AGENT_GATE_MODES: return value, f"env {AGENT_GATE_ENV}"
    try:
        if not paths.settings.exists(): return "advisory", "default"
        data = json.loads(paths.settings.read_text(encoding="utf-8"))
        if not isinstance(data, dict): raise ValueError("not an object")
    except (OSError, ValueError):
        return "advisory", "default; settings unreadable"
    if data.get("agent_gate") in AGENT_GATE_MODES: return data["agent_gate"], f"settings {paths.settings}"
    return "advisory", "default"

def write_agent_gate(paths: InstallPaths, mode: str) -> None:
    """Persist 'agent_gate' in settings.json, keeping other keys; a malformed file raises rather than being clobbered."""
    if mode not in AGENT_GATE_MODES: raise ValueError(f"agent gate mode must be one of {', '.join(AGENT_GATE_MODES)}: {mode!r}")
    write_setting(paths, "agent_gate", mode)

LEGACY_ROUTES_KEY = "legacy_routes"  # spec 038 FR-016: relay type, mcp__agents-inc__run, @alias hook

def legacy_routes(paths: InstallPaths) -> bool:
    """True only when settings.json says legacy_routes is 'on' (set by install/repair --legacy-routes). Default off:
    native agent types are the one user-facing route. Never raises; an unreadable file reads as off."""
    try: data = json.loads(paths.settings.read_text(encoding="utf-8"))
    except (OSError, ValueError): return False
    return isinstance(data, dict) and data.get(LEGACY_ROUTES_KEY) == "on"

def write_legacy_routes(paths: InstallPaths, on: bool) -> None:
    write_setting(paths, LEGACY_ROUTES_KEY, "on" if on else "off")

def write_role(paths: InstallPaths, assignment: str) -> str:
    """D80: store one `KEY=VALUE` item in settings.json `roles`; VALUE `default` removes the item. Returns a one-line
    receipt. A bad key or value raises ValueError; a malformed settings file raises RuntimeError (write_setting)."""
    key, sep, raw = assignment.partition("=")
    key = key.strip()
    if not sep: raise ValueError(f"--role needs KEY=VALUE: {assignment!r}")
    if key not in role_defaults.DEFAULTS: role_defaults.parse_value(key, raw)  # raises naming the known keys
    try: data = json.loads(paths.settings.read_text(encoding="utf-8")) if paths.settings.exists() else {}
    except (OSError, ValueError) as exc: raise RuntimeError(f"{paths.settings} is not readable JSON: {exc}") from exc
    current = data.get(role_defaults.SETTINGS_KEY) if isinstance(data, dict) else None
    roles = dict(current) if isinstance(current, dict) else {}
    if raw.strip().lower() == "default":
        roles.pop(key, None); shown = f"{json.dumps(role_defaults.DEFAULTS[key])} (default)"
    else:
        roles[key] = role_defaults.parse_value(key, raw); shown = json.dumps(roles[key])
    write_setting(paths, role_defaults.SETTINGS_KEY, roles)
    return f"role {key}={shown} stored in {paths.settings}"

def write_setting(paths: InstallPaths, key: str, value: object) -> None:
    """Persist one key in settings.json atomically with mode 0600, keeping other keys; a malformed file raises."""
    data = {}
    if paths.settings.exists():
        try: data = json.loads(paths.settings.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc: raise RuntimeError(f"{paths.settings} is not readable JSON: {exc}") from exc
        if not isinstance(data, dict): raise RuntimeError(f"{paths.settings} is not a JSON object")
    data[key] = value
    paths.settings.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f".{paths.settings.name}.", dir=paths.settings.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out: json.dump(data, out, indent=2); out.write("\n")
        os.chmod(raw, 0o600)
        os.replace(raw, paths.settings)
    finally:
        if os.path.exists(raw): os.unlink(raw)

_NAME_KEY_RE = re.compile(r"""\A\s*(["']?)name\1\s*:(?=\s|\Z)(.*)""")

def _may_name(line: str, name: str) -> bool:
    """True when this frontmatter line sets `name` to the given name, or to a value that one line does not show."""
    match = _NAME_KEY_RE.match(line)
    if match is None: return False
    value = re.sub(r"(?:\A|\s)#.*", "", match.group(2)).strip()
    if not value or value[0] in ">|&*!{[" or "\\" in value: return True  # block, anchor, tag or escape
    if value[0] in "\"'" and (len(value) < 2 or value[-1] != value[0]): return True  # quote closed on a later line
    return value.strip("\"'").strip() == name

def _plain_key(text: str) -> bool:
    """False when the key of this line cannot be told from the line alone: a complex key, tag, anchor, alias or merge,
    or a quoted key that is escaped or ends on a later line."""
    if text[0] in "?!&*<{[": return False
    if text[0] not in "\"'": return True
    key = re.match(r"""(["'])(.*?)\1\s*:""", text)
    return key is not None and "\\" not in key.group(2)

def _front_matter_names(lines: list, name: str) -> bool:
    """True when the top-level `name` of this frontmatter is, or may be, the given name. Nested keys do not count.
    A frontmatter that is not a plain block mapping is not read, so it counts."""
    top = None
    for line in lines:
        if line.rstrip() == "---": break  # an indented `---` belongs to a value
        text = line.lstrip()
        if not text or text.startswith("#"): continue
        indent = len(line) - len(text)
        if top is None:
            if text[0] in "{[!&*?|>": return True
            top = indent
        if indent <= top and (not _plain_key(text) or _may_name(line, name)): return True
    return False

def _agent_files(folder: Path, deadline: float):
    """Every .md file below folder, linked subfolders included; raises OSError when a folder cannot be listed and
    TimeoutError past the deadline."""
    def failed(error: OSError):
        if not isinstance(error, (FileNotFoundError, NotADirectoryError)): raise error
    seen = set()
    for top, folders, files in os.walk(folder, onerror=failed, followlinks=True):
        real = os.path.realpath(top)
        if real in seen: folders.clear(); continue
        seen.add(real)
        if time.monotonic() > deadline: raise TimeoutError
        yield from (Path(top) / file for file in files if file.lower().endswith(".md"))

def _agent_file_cause(file: Path, name: str) -> str:
    """Why this agent file may redefine the name, else "". Only a regular file is opened, and only its start is read."""
    if not stat.S_ISREG(os.stat(file).st_mode): return f"{file} is not a regular file"
    with open(file, "rb") as handle:
        data = handle.read(AGENT_FILE_BYTES)
    cut = len(data) == AGENT_FILE_BYTES
    text = codecs.getincrementaldecoder("utf-8")().decode(data, final=not cut)  # a cut may split a character
    lines = re.split(r"\r\n?|\n", text.lstrip("\ufeff"))  # form feed and U+2028 do not end a line
    if lines[0].strip() != "---": return ""
    closed = any(line.rstrip() == "---" for line in lines[1:])
    if _front_matter_names(lines[1:], name) or (cut and not closed): return f"the agent file {file} may redefine {name}"
    return ""

def _redefined_by(paths: InstallPaths, name: str, cwd: object) -> str:
    """Why this name may not mean the built-in type, else "". A user or project agent file that may carry the name makes
    Claude Code run that definition, with its own tools. A missing working folder, or a file or folder that cannot be
    read, counts too. The gate checks user and project agent files only."""
    where = "the agent folders"
    try:
        if not isinstance(cwd, str) or not cwd or not os.path.isdir(cwd):
            return "the call names no usable working folder, so agent files cannot be checked"
        roots = [Path(os.environ.get("CLAUDE_CONFIG_DIR") or paths.home / ".claude")]
        for start in (cwd, os.environ.get("CLAUDE_PROJECT_DIR")):
            if start: roots += [folder / ".claude" for folder in (Path(start), *Path(start).parents)]
        deadline, count = time.monotonic() + AGENT_SCAN_SECONDS, 0
        for root in roots:
            where = root / "agents"
            for file in _agent_files(root / "agents", deadline):
                where, count = file, count + 1
                if count > AGENT_FILE_LIMIT: return "there are too many agent files to check"
                if time.monotonic() > deadline: raise TimeoutError
                cause = _agent_file_cause(file, name)
                if cause: return cause
        return ""
    except TimeoutError:
        return "checking the agent files took too long"
    except Exception as error:
        return f"{getattr(error, 'filename', None) or where} cannot be read"

def gate_deny(paths: InstallPaths, payload: object) -> str:
    """Second blocking path: under mode 'enforce', only foreground allowlisted subagent types pass, and the built-in
    Explore type also in the background. Fails open."""
    try:
        if not isinstance(payload, dict) or payload.get("tool_name") not in AGENT_TOOLS: return ""
        tool_input = payload.get("tool_input")
        if not isinstance(tool_input, dict) or agent_gate_mode(paths)[0] != "enforce": return ""
        subagent, flag = tool_input.get("subagent_type"), tool_input.get("run_in_background")
        background = flag is not False if subagent == GATE_BACKGROUND else flag is True
        if isinstance(subagent, str) and subagent in GATE_ALLOW and not background: return ""
        note = ""
        if subagent == GATE_BACKGROUND:
            extra = ", ".join(sorted(str(key) for key in tool_input.keys() - GATE_BACKGROUND_FIELDS))
            cause = (f"the call also sets {extra[:200]}" if extra
                     else _redefined_by(paths, subagent, payload.get("cwd")))
            if not cause: return ""
            if background: note = (f"{subagent} was refused in the background because {cause}. "
                                   "A call with run_in_background set to false is a foreground call. ")
        if _is_native(tool_input): return ""
        reason = GATE_DENY_REASON.format(subagent=subagent if isinstance(subagent, str) else "omitted", note=note,
                                         background="yes" if flag is True else "unset" if background and flag is None else "no",
                                         allowed=", ".join(sorted(GATE_ALLOW)))
        reason = f"{reason} {rules.one_line('hook-agent-gate', subagent if isinstance(subagent, str) else 'omitted')}"
        return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                  "permissionDecisionReason": reason}})
    except Exception:
        return ""

def gate_notice(paths: InstallPaths) -> str:
    mode, source = agent_gate_mode(paths)
    lines = [f"agents-inc added hooks to {paths.home / '.claude/settings.json'}: SessionStart session-start; PreToolUse agent-nudge "
             "(Agent|Task, dispatch-shaped Bash, DelegateAgent); PostToolUse agent-done; "
             + ("UserPromptSubmit at_route; " if legacy_routes(paths) else "")
             + 'sandbox.excludedCommands "agents-inc dispatch *" (runs outside the Bash sandbox; a Claude Worker started by the broker runs under '
             "sandbox-exec, a direct Claude delegate does not, and Codex uses its own sandbox, #94). agents-inc run, repair and install are run by the operator in a terminal.",
             f"agent gate: {mode} ({source}). enforce allows foreground "
             f"{', '.join(sorted(GATE_ALLOW))}, {GATE_BACKGROUND} also in the background, and registered agents-inc types."]
    if mode == "advisory":
        lines.append("Advisory: Claude Code handles Agent/Task permissions. The supervisor verifies the result.")
    lines += [f"Disable for one session: {AGENT_GATE_ENV}=off claude",
              "Switch mode: agents-inc repair --agent-gate advisory|off|enforce (stored in " + str(paths.settings) + ")",
              "Remove the hooks: agents-inc unwire"]
    return "\n".join(lines)

def task_key(payload: dict) -> str:
    def norm(value): return " ".join(str(value or "").lower().split())
    tool_input = _tool_input(payload)
    return hashlib.sha256((norm(tool_input.get("description")) + "\n" + norm(tool_input.get("prompt"))).encode("utf-8", "replace")).hexdigest()[:16]

def _inflight(paths: InstallPaths, key: str): return paths.state / "inflight" / f"{key}.json"

def _read_entry(path) -> dict | None:
    try: entry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError): return None
    return entry if isinstance(entry, dict) else None

def _write_entry(path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out: json.dump(entry, out)
        os.replace(raw, path)
    finally:
        if os.path.exists(raw): os.unlink(raw)

def duplicate_check(paths: InstallPaths, payload: dict) -> str:
    """Warn when another live session spawned the same task; then claim the task for this session."""
    if payload.get("tool_name") not in AGENT_TOOLS or FAN_OUT in str(_tool_input(payload).get("prompt") or ""): return ""
    key, session, now = task_key(payload), _session(payload), time.time()
    path, warning = _inflight(paths, key), ""
    try:
        entry = _read_entry(path)
        if entry and entry.get("expires", 0) > now and entry.get("session_id") != session:
            since = datetime.fromtimestamp(entry.get("started", now)).strftime("%Y-%m-%d %H:%M")
            warning = (f"agents-inc duplicate warning: the same task (key {key}) is in flight from session "
                       f"{entry.get('session_id')} since {since}. If this is intentional fan-out, add the line "
                       f"\"{FAN_OUT}\" to the prompt.")
        _write_entry(path, {"session_id": session, "tool_use_id": payload.get("tool_use_id"),
                            "started": now, "expires": now + INFLIGHT_TTL_S})
    except OSError as exc:
        print(f"agents-inc hook agent-nudge: in-flight registry unavailable: {exc}", file=sys.stderr)
    return warning

def agent_done(paths: InstallPaths, payload: dict) -> None:
    """Record a host-ledger dispatch row (spec 016), then release this session's claim when a foreground
    Agent/Task spawn returns; a background launch returns at once, so its claim stays until the TTL."""
    try:
        from .. import host_ledger  # lazy: a broken ledger import must not break the other hook events
        host_ledger.record_hook_dispatch(paths.state, payload)
    except Exception:
        pass
    if payload.get("tool_name") not in AGENT_TOOLS or _tool_input(payload).get("run_in_background") is True: return
    response = payload.get("tool_response")  # the host may run it in the background although the call did not ask for it
    if isinstance(response, dict) and response.get("status") == "async_launched": return
    path = _inflight(paths, task_key(payload))
    entry = _read_entry(path)
    if entry and entry.get("session_id") == _session(payload): path.unlink(missing_ok=True)

def _payload(stdin) -> dict:
    raw = stdin.read()
    try: payload = json.loads(raw) if raw.strip() else {}
    except ValueError: return {}
    return payload if isinstance(payload, dict) else {}

def run(paths: InstallPaths, event: str, host: str | None, stdin=sys.stdin) -> int:
    try:
        out = ""
        if event == "session-start": out = session_start(paths, host or "claude")
        elif event == "agent-nudge":
            payload = _payload(stdin)
            out = compound_deny(payload)
            if not out and _is_dispatch(payload):  # the Bash matcher sees every command; only dispatch-shaped calls get context
                out = persona_deny(payload) or gate_deny(paths, payload)
                if not out:
                    is_agent = payload.get("tool_name") in AGENT_TOOLS
                    guidance = _nudge_text(paths, payload) if is_agent else _quickref_text(paths, payload)
                    out = _context(guidance, _guest_auto_warning(payload) if is_agent else "", duplicate_check(paths, payload))
        elif event == "agent-done": agent_done(paths, _payload(stdin))
        elif event == "native-observed" and host == "codex":
            from .. import host_ledger
            host_ledger.record_codex_subagent(paths.state, _payload(stdin))
            out = "{}"
        if out: print(out)
    except Exception as exc:  # a broken hook must never break the host session
        print(f"agents-inc hook {event}: {exc}", file=sys.stderr)
    return 0
